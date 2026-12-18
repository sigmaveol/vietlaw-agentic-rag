"""Trang Kho Văn bản & Đồ thị Tri thức Pháp luật (`/explorer` & `/graph`):
- Chế độ 1 (`overview`): **Đồ thị Tri thức Tổng quan cho TOÀN BỘ văn bản trong kho** (PyVis tương tác, 4 trụ cột Lĩnh vực,
  cấu trúc phân cấp tùy chọn, kiểm tra hiệu lực theo ngày `as_of_date`, Xuất/Nhập JSON & Đồng bộ Neo4j).
- Chế độ 2 (`detail`): Hồ sơ chi tiết từng văn bản (4 mốc thời gian, Đồ thị con phân cấp, Cây Điều khoản 7 cấp & Lịch sử Phiên bản).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from nicegui import ui

from src.ui.web.api.client import ApiClientError, LegalQAApiClient
from src.ui.web.api.schemas import (
    CitationItem,
    DocumentGraphResponse,
    DocumentItem,
    DocumentVersionItem,
    LegalUnitItem,
    Neo4jStatusResponse,
    TaxonomyResponse,
)
from src.ui.web.components.citation_card import DOC_GROUP_BADGES, VALIDITY_LABELS
from src.ui.web.components.graph_view import render_knowledge_graph
from src.ui.web.config import STATIC_DIR

DOMAIN_FILTER_OPTIONS: dict[str, str] = {
    "": "Tất cả 4 lĩnh vực",
    "CIVIL_LAW": "Pháp luật Dân sự",
    "LABOR_LAW": "Pháp luật Lao động",
    "COMMERCIAL_LAW": "Pháp luật Thương mại",
    "ENTERPRISE_LAW": "Pháp luật Doanh nghiệp",
}

GROUP_FILTER_OPTIONS: dict[str, str] = {
    "": "Mọi nhóm văn bản",
    "VBQPPL": "VBQPPL chính thức",
    "VAN_BAN_HOP_NHAT": "Văn bản hợp nhất",
    "HE_THONG_HOA_PHAP_DIEN": "Pháp điển / Hệ thống hóa",
    "VAN_BAN_HANH_CHINH": "Văn bản hành chính",
}

STATUS_FILTER_OPTIONS: dict[str, str] = {
    "": "Mọi trạng thái hiệu lực",
    "EFFECTIVE": "Còn hiệu lực",
    "PARTIALLY_EFFECTIVE": "Hiệu lực một phần",
    "NOT_YET_EFFECTIVE": "Chưa có hiệu lực",
    "EXPIRED": "Hết hiệu lực",
    "REPEALED": "Đã bị bãi bỏ",
    "SUSPENDED": "Đang ngưng hiệu lực",
    "UNKNOWN": "Chưa xác định",
}


@dataclass
class ExplorerState:
    view_mode: str = "overview"  # "overview" (Đồ thị Tổng quan Toàn kho) | "detail" (Hồ sơ từng văn bản)
    domain: str = ""
    topic: str = ""
    doc_group: str = ""
    validity_status: str = ""
    effective_at: str = ""
    only_effective_at_date: bool = False
    include_domains: bool = True
    include_hierarchy: bool = False
    doc_include_hierarchy: bool = False
    search_query: str = ""
    taxonomy: TaxonomyResponse = field(default_factory=TaxonomyResponse)
    neo4j_status: Neo4jStatusResponse = field(default_factory=Neo4jStatusResponse)
    documents: list[DocumentItem] = field(default_factory=list)
    overview_graph: DocumentGraphResponse | None = None
    imported_graph: DocumentGraphResponse | None = None
    selected_doc: DocumentItem | None = None
    units: list[LegalUnitItem] = field(default_factory=list)
    versions: list[DocumentVersionItem] = field(default_factory=list)
    graph: DocumentGraphResponse | None = None
    search_results: list[CitationItem] = field(default_factory=list)
    loading: bool = False


async def explorer_page(
    api: LegalQAApiClient,
    *,
    initial_doc_id: str | None = None,
    initial_mode: str | None = None,
) -> None:
    """Trang khám phá kho dữ liệu pháp luật đa nhãn, Đồ thị Tri thức Tổng quan Toàn kho & Cây điều khoản 7 cấp."""
    start_mode = initial_mode or ("detail" if initial_doc_id else "overview")
    state = ExplorerState(view_mode=start_mode)
    ui.add_css((STATIC_DIR / "styles.css").read_text(encoding="utf-8"))
    ui.colors(primary="#1e3a8a")
    ui.page_title("Kho Văn bản & Đồ thị Tri thức Pháp luật · VietLaw Agentic-RAG")

    async def load_overview_graph() -> None:
        state.overview_graph = await api.get_corpus_overview_graph(
            domain=state.domain or None,
            doc_group=state.doc_group or None,
            validity_status=state.validity_status or None,
            as_of_date=state.effective_at.strip() or None,
            only_effective_at_date=state.only_effective_at_date,
            include_domains=state.include_domains,
            include_hierarchy=state.include_hierarchy,
        )

    async def select_document(doc_id: str) -> None:
        detail = await api.get_document(doc_id, as_of_date=state.effective_at.strip() or None)
        if detail is None:
            ui.notify(f"Không tìm thấy văn bản {doc_id} trong CSDL hiện tại.", type="warning")
            return
        state.selected_doc = detail
        state.view_mode = "detail"
        state.units = await api.get_document_units(doc_id)
        state.versions = await api.get_document_versions(doc_id)
        state.graph = await api.get_document_graph(
            doc_id,
            depth=2,
            as_of_date=state.effective_at.strip() or None,
            include_hierarchy=state.doc_include_hierarchy,
        )
        list_pane_view.refresh()
        detail_pane_view.refresh()

    async def switch_to_overview(*, clear_imported: bool = False) -> None:
        state.view_mode = "overview"
        if clear_imported:
            state.imported_graph = None
        if state.overview_graph is None or clear_imported:
            await load_overview_graph()
        list_pane_view.refresh()
        detail_pane_view.refresh()

    async def reload_documents(target_doc_id: str | None = None) -> None:
        state.loading = True
        state.imported_graph = None
        state.documents = await api.list_documents(
            domain=state.domain or None,
            topic=state.topic or None,
            doc_group=state.doc_group or None,
            validity_status=state.validity_status or None,
            effective_at=(state.effective_at.strip() if state.only_effective_at_date else None) or None,
        )
        await load_overview_graph()
        state.loading = False
        list_pane_view.refresh()

        if target_doc_id:
            await select_document(target_doc_id)
            return

        if state.view_mode == "detail":
            chosen = (
                state.selected_doc.doc_id
                if (state.selected_doc and any(d.doc_id == state.selected_doc.doc_id for d in state.documents))
                else (state.documents[0].doc_id if state.documents else None)
            )
            if chosen:
                await select_document(chosen)
            else:
                state.selected_doc = None
                detail_pane_view.refresh()
        else:
            if state.selected_doc is None and state.documents:
                state.selected_doc = state.documents[0]
            detail_pane_view.refresh()

    async def handle_export_json(doc_id: str | None = None) -> None:
        today_tag = datetime.now().strftime("%Y-%m-%d")
        if doc_id is None and state.imported_graph is not None:
            from src.services.graph_io import graph_to_json

            raw_str = graph_to_json(state.imported_graph.model_dump())
            ui.download(raw_str.encode("utf-8"), filename=f"vietlaw_imported_graph_{today_tag}.json", media_type="application/json")
            ui.notify("Đã xuất tệp JSON đồ thị.", type="positive")
            return

        json_text = await api.export_graph_json(
            doc_id=doc_id,
            depth=2,
            domain=state.domain or None,
            doc_group=state.doc_group or None,
            validity_status=state.validity_status or None,
            as_of_date=state.effective_at.strip() or None,
            include_domains=state.include_domains if doc_id is None else False,
            include_hierarchy=state.doc_include_hierarchy if doc_id else state.include_hierarchy,
        )
        if not json_text:
            ui.notify("Không thể xuất JSON đồ thị từ máy chủ.", type="negative")
            return
        stem = f"vietlaw_{doc_id.lower()}" if doc_id else "vietlaw_overview_all_laws"
        ui.download(json_text.encode("utf-8"), filename=f"{stem}_{today_tag}.json", media_type="application/json")
        ui.notify("Đã tải xuống tệp JSON Đồ thị Tri thức.", type="positive")

    async def handle_import_json(raw_json: str) -> None:
        try:
            loaded_graph = await api.import_graph_json(raw_json)
        except ApiClientError as exc:
            ui.notify(exc.message, type="negative")
            return
        state.imported_graph = loaded_graph
        state.view_mode = "overview"
        ui.notify(
            f"Đã khôi phục đồ thị từ JSON ({loaded_graph.node_count} đỉnh, {loaded_graph.edge_count} cạnh).",
            type="positive",
        )
        detail_pane_view.refresh()

    async def handle_sync_neo4j(doc_id: str | None = None) -> None:
        payload = None
        if doc_id is None and state.imported_graph is not None:
            from src.services.graph_io import graph_to_export_dict

            payload = graph_to_export_dict(state.imported_graph.model_dump())
        try:
            res = await api.sync_graph_to_neo4j(
                doc_id=doc_id,
                depth=2,
                include_domains=state.include_domains if doc_id is None else False,
                include_hierarchy=state.doc_include_hierarchy if doc_id else state.include_hierarchy,
                as_of_date=state.effective_at.strip() or None,
                graph_payload=payload,
            )
        except ApiClientError as exc:
            ui.notify(exc.message, type="warning")
            return
        ui.notify(
            f"Đã đồng bộ sang Neo4j ({res.get('nodes_synced', 0)} đỉnh, {res.get('edges_synced', 0)} cạnh).",
            type="positive",
        )

    async def toggle_doc_hierarchy(val: bool) -> None:
        state.doc_include_hierarchy = val
        if state.selected_doc is not None:
            state.graph = await api.get_document_graph(
                state.selected_doc.doc_id,
                depth=2,
                as_of_date=state.effective_at.strip() or None,
                include_hierarchy=state.doc_include_hierarchy,
            )
            detail_pane_view.refresh()

    async def run_quick_search() -> None:
        q = state.search_query.strip()
        if not q:
            state.search_results = []
            detail_pane_view.refresh()
            return
        res = await api.search_v2(
            q,
            k=12,
            date=state.effective_at.strip() or None,
            domain=state.domain or None,
            doc_group=state.doc_group or None,
            validity_status=state.validity_status or None,
        )
        state.search_results = res.results
        detail_pane_view.refresh()

    async def boot() -> None:
        state.taxonomy = await api.get_taxonomy()
        state.neo4j_status = await api.get_neo4j_status()
        topic_filter_view.refresh()
        await reload_documents(target_doc_id=initial_doc_id)

    with ui.element("div").classes("explorer-shell"):
        # Header điều hướng thống nhất với trang Hỏi đáp AI
        with ui.element("div").classes("chat-header"):
            ui.icon("balance", color="primary", size="sm")
            ui.label("Nền tảng Pháp luật Việt Nam").classes("text-sm md:text-base font-bold text-slate-800 truncate")
            with ui.row().classes("items-center gap-1 ml-1"):
                ui.link("💬 Hỏi đáp AI", "/").classes("nav-pill")
                ui.link("📚 Kho luật & Đồ thị", "/explorer").classes("nav-pill nav-pill-active")
            ui.space()
            search_box = (
                ui.input(placeholder="Tìm nhanh điều khoản (0 LLM)...")
                .bind_value(state, "search_query")
                .props("dense outlined clearable prepend-icon=search")
                .classes("w-56 md:w-72 text-xs bg-white")
            )
            search_box.on("keydown.enter", run_quick_search)
            ui.button("Tìm", on_click=run_quick_search).props("unelevated dense no-caps color=primary size=sm").classes(
                "px-3"
            )

        # Thanh bộ lọc đa nhãn (4 Lĩnh vực · 47 Chủ đề · Nhóm văn bản · 7 Trạng thái hiệu lực · Kiểm tra hiệu lực tại ngày)
        with ui.row().classes("w-full items-center gap-2 px-4 py-2 bg-white border-b border-slate-200 flex-wrap"):
            ui.button(
                "🌐 Đồ thị Tổng quan Toàn kho",
                on_click=lambda: switch_to_overview(clear_imported=False),
            ).props("unelevated dense no-caps color=indigo-9 size=sm").classes("px-3")

            ui.select(
                DOMAIN_FILTER_OPTIONS,
                value="",
                label="Lĩnh vực",
                on_change=lambda _: reload_documents(),
            ).bind_value(state, "domain").props("dense outlined options-dense").classes("w-44 text-xs")

            @ui.refreshable
            def topic_filter_view() -> None:
                opts = {"": "Tất cả 47 chủ đề"}
                for t in state.taxonomy.topics:
                    if not state.domain or t.get("domain_code") == state.domain:
                        opts[str(t.get("topic_code"))] = str(t.get("name_vi"))
                ui.select(opts, value="", label="Chủ đề pháp lý", on_change=lambda _: reload_documents()).bind_value(
                    state, "topic"
                ).props("dense outlined options-dense").classes("w-48 text-xs")

            topic_filter_view()

            ui.select(
                GROUP_FILTER_OPTIONS,
                value="",
                label="Nhóm văn bản",
                on_change=lambda _: reload_documents(),
            ).bind_value(state, "doc_group").props("dense outlined options-dense").classes("w-40 text-xs")

            ui.select(
                STATUS_FILTER_OPTIONS,
                value="",
                label="Trạng thái hiệu lực",
                on_change=lambda _: reload_documents(),
            ).bind_value(state, "validity_status").props("dense outlined options-dense").classes("w-40 text-xs")

            eff_inp = (
                ui.input(label="Xét hiệu lực tại ngày", placeholder="YYYY-MM-DD")
                .bind_value(state, "effective_at")
                .props("dense outlined clearable")
                .classes("w-40 text-xs")
            )
            eff_inp.on("keydown.enter", lambda _: reload_documents())
            ui.button("Áp dụng", icon="filter_alt", on_click=lambda: reload_documents()).props(
                "outline dense no-caps color=primary size=sm"
            ).classes("px-2.5")

        # Khung 2 cột responsive (Danh mục toàn bộ văn bản bên trái + Không gian Đồ thị Tổng quan / Hồ sơ Chi tiết bên phải)
        with ui.element("div").classes("explorer-body"):
            with ui.element("aside").classes("explorer-list-pane"):
                @ui.refreshable
                def list_pane_view() -> None:
                    is_ov = state.view_mode == "overview"
                    ov_cls = "border-indigo-700 bg-indigo-50" if is_ov else "border-slate-200 bg-white"
                    with ui.card().classes(
                        f"w-full p-2.5 mb-2.5 cursor-pointer shadow-none border {ov_cls}"
                    ).on("click", lambda: switch_to_overview(clear_imported=False)):
                        with ui.row().classes("items-center justify-between w-full"):
                            with ui.row().classes("items-center gap-1.5"):
                                ui.icon("hub", color="primary", size="xs")
                                ui.label("Đồ thị Tổng quan Toàn kho").classes("text-xs font-bold text-indigo-950")
                            ui.badge(f"{len(state.documents)} VB", color="indigo-2", text_color="indigo-10").classes(
                                "text-[10px]"
                            )
                        ui.label("Bản đồ tương tác PyVis nối toàn bộ văn bản & 4 lĩnh vực").classes(
                            "text-[11px] text-slate-600 mt-0.5"
                        )

                    ui.label(f"Danh mục văn bản ({len(state.documents)})").classes(
                        "text-xs font-bold text-slate-600 uppercase tracking-wider mb-2"
                    )
                    if not state.documents:
                        ui.label("Chưa có văn bản khớp bộ lọc hiện tại.").classes(
                            "text-xs text-slate-400 italic py-4 block"
                        )
                        return
                    with ui.column().classes("w-full gap-2"):
                        for doc in state.documents:
                            is_sel = (
                                state.view_mode == "detail"
                                and state.selected_doc is not None
                                and state.selected_doc.doc_id == doc.doc_id
                            )
                            st_lbl, st_col = VALIDITY_LABELS.get(doc.validity_status, (doc.validity_status, "grey-7"))
                            grp_lbl, grp_bg, grp_fg = DOC_GROUP_BADGES.get(
                                doc.doc_group, (doc.doc_group, "slate-100", "slate-800")
                            )
                            border_cls = "border-blue-600 bg-blue-50/50" if is_sel else "border-slate-200 bg-white"
                            with ui.card().classes(
                                f"w-full p-2.5 cursor-pointer shadow-none border {border_cls}"
                            ).on("click", lambda d=doc.doc_id: select_document(d)):
                                with ui.row().classes("items-center justify-between w-full gap-1 flex-wrap"):
                                    ui.badge(doc.doc_id, color="indigo-1", text_color="indigo-9").classes(
                                        "font-mono text-[10px]"
                                    )
                                    ui.badge(st_lbl, color=st_col).classes("text-[10px]")
                                ui.label(doc.title).classes("text-xs font-bold text-slate-800 mt-1 leading-snug")
                                with ui.row().classes("items-center justify-between w-full text-[11px] text-slate-500 mt-1"):
                                    ui.label(f"Số: {doc.official_number or '—'}").classes("font-mono")
                                    ui.badge(grp_lbl, color=grp_bg, text_color=grp_fg).classes("text-[10px]")

                list_pane_view()

            with ui.element("main").classes("explorer-detail-pane"):
                @ui.refreshable
                def detail_pane_view() -> None:
                    if state.search_results:
                        with ui.card().classes("w-full p-3 mb-4 bg-indigo-50/50 border border-indigo-200 shadow-none"):
                            with ui.row().classes("items-center justify-between w-full mb-2"):
                                ui.label(
                                    f"Kết quả tìm kiếm nhanh cho “{state.search_query}” ({len(state.search_results)} đoạn)"
                                ).classes("text-xs font-bold text-indigo-950")
                                ui.button(
                                    "Đóng kết quả tìm kiếm",
                                    icon="close",
                                    on_click=lambda: (
                                        setattr(state, "search_results", []),
                                        detail_pane_view.refresh(),
                                    ),
                                ).props("flat dense no-caps size=xs color=primary")
                            with ui.column().classes("w-full gap-2"):
                                for hit in state.search_results[:6]:
                                    with ui.card().classes("w-full p-2.5 bg-white border border-slate-200 shadow-none"):
                                        ui.label(f"{hit.document} – {hit.article} {hit.clause or ''} [{hit.chunk_id}]").classes(
                                            "text-xs font-bold text-primary"
                                        )
                                        ui.label(hit.content).classes("text-xs text-slate-700 line-clamp-3 mt-0.5")

                    # =========================================================
                    # CHẾ ĐỘ 1: ĐỒ THỊ TRI THỨC TỔNG QUAN CHO TOÀN BỘ VĂN BẢN
                    # =========================================================
                    if state.view_mode == "overview":
                        active_graph = state.imported_graph or state.overview_graph
                        with ui.card().classes("w-full p-4 bg-white border border-slate-200 shadow-sm"):
                            with ui.row().classes("items-center justify-between w-full flex-wrap gap-2 mb-2 pb-2 border-b border-slate-100"):
                                with ui.row().classes("items-center gap-3 flex-wrap"):
                                    ui.switch(
                                        "Nhóm theo 4 trụ cột Lĩnh vực",
                                        value=state.include_domains,
                                        on_change=lambda e: (
                                            setattr(state, "include_domains", bool(e.value)),
                                            reload_documents(),
                                        ),
                                    ).props("dense color=primary").classes("text-xs")
                                    ui.switch(
                                        "Mở rộng cấu trúc phân cấp (Chương / Điều)",
                                        value=state.include_hierarchy,
                                        on_change=lambda e: (
                                            setattr(state, "include_hierarchy", bool(e.value)),
                                            reload_documents(),
                                        ),
                                    ).props("dense color=indigo").classes("text-xs")
                                    ui.switch(
                                        "Chỉ giữ văn bản đang có hiệu lực tại ngày xét",
                                        value=state.only_effective_at_date,
                                        on_change=lambda e: (
                                            setattr(state, "only_effective_at_date", bool(e.value)),
                                            reload_documents(),
                                        ),
                                    ).props("dense color=emerald").classes("text-xs")
                                if state.imported_graph is not None:
                                    ui.button(
                                        "Khôi phục Đồ thị Toàn kho từ CSDL",
                                        icon="restart_alt",
                                        on_click=lambda: switch_to_overview(clear_imported=True),
                                    ).props("outline dense no-caps size=sm color=warning")

                            ov_title = (
                                f"Đồ thị JSON đã nhập ({state.imported_graph.center_id})"
                                if state.imported_graph is not None
                                else "Đồ thị Tri thức Tổng quan Toàn kho Văn bản Pháp luật"
                            )
                            render_knowledge_graph(
                                active_graph,
                                on_select_doc=select_document,
                                title=ov_title,
                                canvas_height=560,
                                neo4j_status=state.neo4j_status,
                                on_export_json=lambda: handle_export_json(None),
                                on_import_json=handle_import_json,
                                on_sync_neo4j=lambda: handle_sync_neo4j(None),
                            )
                        return

                    # =========================================================
                    # CHẾ ĐỘ 2: HỒ SƠ CHI TIẾT & ĐỒ THỊ PHÂN CẤP TỪNG VĂN BẢN
                    # =========================================================
                    doc = state.selected_doc
                    if doc is None:
                        ui.label("Chọn một văn bản ở cột bên trái hoặc bấm 'Đồ thị Tổng quan Toàn kho'.").classes(
                            "text-sm text-slate-500 italic mt-8 block"
                        )
                        return

                    st_lbl, st_col = VALIDITY_LABELS.get(doc.validity_status, (doc.validity_status, "grey-7"))
                    grp_lbl, grp_bg, grp_fg = DOC_GROUP_BADGES.get(doc.doc_group, (doc.doc_group, "slate-100", "slate-800"))

                    with ui.card().classes("w-full p-4 bg-white border border-slate-200 shadow-sm mb-3"):
                        with ui.row().classes("items-center justify-between w-full gap-2 flex-wrap"):
                            with ui.row().classes("items-center gap-2 flex-wrap"):
                                ui.badge(doc.doc_id, color="indigo-1", text_color="indigo-9").classes("font-mono text-xs")
                                ui.badge(grp_lbl, color=grp_bg, text_color=grp_fg).classes("text-xs font-semibold")
                                ui.badge(st_lbl, color=st_col).classes("text-xs")
                                for dom in doc.domains:
                                    ui.badge(dom.get("domain_code", ""), color="blue-grey-1", text_color="blue-grey-9").classes(
                                        "text-[11px]"
                                    )
                            ui.button(
                                "← Quay lại Đồ thị Tổng quan Toàn kho",
                                icon="hub",
                                on_click=lambda: switch_to_overview(clear_imported=False),
                            ).props("flat dense no-caps size=sm color=primary")

                        ui.label(doc.title).classes("text-lg font-bold text-slate-900 mt-1.5")
                        ui.label(f"Số hiệu chính thức: {doc.official_number or '—'} · Loại: {doc.doc_type}").classes(
                            "text-xs text-slate-600"
                        )

                        # Lưới 4 mốc thời gian chuẩn mực
                        with ui.element("div").classes("provenance-grid mt-3"):
                            for lbl, val in [
                                ("1. Ngày ban hành", doc.issued_date or "—"),
                                ("2. Ngày có hiệu lực", doc.effective_date or "—"),
                                ("3. Ngày hết hiệu lực", doc.expiry_date or "Đang mở"),
                                ("4. Thu thập / Cập nhật", (doc.updated_at or doc.collected_at or "—")[:19]),
                            ]:
                                with ui.element("div").classes("provenance-cell"):
                                    ui.label(lbl).classes("text-[10px] text-slate-500 uppercase font-semibold")
                                    ui.label(val).classes("text-xs font-mono font-bold text-slate-800 mt-0.5")

                        val_eval = doc.validity_evaluation or {}
                        if val_eval.get("notice"):
                            with ui.row().classes(
                                "w-full items-start gap-2 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2 text-xs text-amber-950 mt-3"
                            ):
                                ui.icon("policy", color="warning", size="xs").classes("mt-0.5")
                                ui.label(str(val_eval["notice"])).classes("leading-relaxed")

                        if doc.primary_source_url:
                            with ui.row().classes("mt-2"):
                                ui.link("Mở nguồn văn bản chính thống ↗", doc.primary_source_url, new_tab=True).classes(
                                    "text-xs font-semibold text-blue-800 hover:underline"
                                )

                    with ui.tabs().classes("w-full bg-white border border-slate-200 rounded-t-xl text-xs") as tabs:
                        tab_graph = ui.tab("Đồ thị Tri thức Văn bản")
                        tab_tree = ui.tab(f"Cây Điều khoản ({len(state.units)})")
                        tab_ver = ui.tab(f"Lịch sử Phiên bản ({len(state.versions)})")

                    with ui.tab_panels(tabs, value=tab_graph).classes(
                        "w-full bg-white border-x border-b border-slate-200 rounded-b-xl p-4"
                    ):
                        with ui.tab_panel(tab_graph):
                            with ui.row().classes("items-center justify-between w-full mb-2 pb-2 border-b border-slate-100"):
                                ui.switch(
                                    "Hiển thị cây phân cấp Chương / Điều / Khoản và cạnh dẫn chiếu điều khoản",
                                    value=state.doc_include_hierarchy,
                                    on_change=lambda e: toggle_doc_hierarchy(bool(e.value)),
                                ).props("dense color=primary").classes("text-xs")
                            render_knowledge_graph(
                                state.graph,
                                on_select_doc=select_document,
                                canvas_height=460,
                                neo4j_status=state.neo4j_status,
                                on_export_json=lambda d=doc.doc_id: handle_export_json(d),
                                on_import_json=handle_import_json,
                                on_sync_neo4j=lambda d=doc.doc_id: handle_sync_neo4j(d),
                            )

                        with ui.tab_panel(tab_tree):
                            if not state.units:
                                ui.label("Văn bản chưa có đơn vị điều khoản nào được tách.").classes(
                                    "text-xs text-slate-500 italic"
                                )
                            else:
                                with ui.column().classes("w-full gap-2"):
                                    for u in state.units[:120]:
                                        indent = {
                                            "PART": "ml-0",
                                            "CHAPTER": "ml-1",
                                            "SECTION": "ml-3",
                                            "SUBSECTION": "ml-4",
                                            "ARTICLE": "ml-2",
                                            "CLAUSE": "ml-6",
                                            "POINT": "ml-10",
                                        }.get(u.level, "ml-2")
                                        with ui.card().classes(
                                            f"w-full p-2.5 bg-slate-50 border border-slate-200 shadow-none {indent}"
                                        ):
                                            with ui.row().classes("items-center justify-between w-full gap-2"):
                                                ui.label(
                                                    f"[{u.level}] {u.number}" + (f" – {u.title}" if u.title else "")
                                                ).classes("text-xs font-bold text-slate-800")
                                                u_lbl, u_col = VALIDITY_LABELS.get(
                                                    u.validity_status, (u.validity_status, "grey-7")
                                                )
                                                ui.badge(u_lbl, color=u_col).classes("text-[10px]")
                                            if u.text:
                                                ui.label(u.text).classes(
                                                    "text-xs text-slate-700 whitespace-pre-line mt-1 leading-relaxed"
                                                )

                        with ui.tab_panel(tab_ver):
                            if not state.versions:
                                ui.label("Chưa có bản ghi phiên bản cho văn bản này.").classes(
                                    "text-xs text-slate-500 italic"
                                )
                            else:
                                with ui.column().classes("w-full gap-2"):
                                    for v in state.versions:
                                        with ui.card().classes(
                                            "w-full p-3 bg-slate-50 border border-slate-200 shadow-none"
                                        ):
                                            with ui.row().classes("items-center justify-between w-full"):
                                                ui.label(f"{v.version_id} ({v.version_label})").classes(
                                                    "text-xs font-bold text-slate-800"
                                                )
                                                ui.badge(v.validity_status, color="primary").classes("text-[10px]")
                                            ui.label(
                                                f"Hiệu lực phiên bản: {v.valid_from or '—'} → {v.valid_to or 'Đang mở'}"
                                                + (f" · Sửa đổi bởi: {v.amended_by_doc_id}" if v.amended_by_doc_id else "")
                                            ).classes("text-xs text-slate-600 mt-1")

                detail_pane_view()

    ui.timer(0.1, boot, once=True)
