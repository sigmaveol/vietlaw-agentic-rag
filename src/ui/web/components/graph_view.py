"""Khung trực quan hóa Đồ thị Tri thức Pháp luật tương tác: PyVis In-Memory + SVG + Xuất/Nhập JSON + Neo4j (`TASK-017` & `TASK-020`)."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
import html
import math
from typing import Any

from nicegui import events, ui

from src.ui.web.api.schemas import DocumentGraphResponse, Neo4jStatusResponse
from src.ui.web.components.pyvis_graph import VALIDITY_STATUS_VI, build_pyvis_html

RELATION_LABELS: dict[str, tuple[str, str]] = {
    "AMENDS": ("Sửa đổi", "#d97706"),
    "SUPPLEMENTS": ("Bổ sung", "#0284c7"),
    "REPLACES": ("Thay thế", "#dc2626"),
    "REPEALS": ("Bãi bỏ", "#991b1b"),
    "SUSPENDS": ("Đình chỉ", "#ea580c"),
    "GUIDES": ("Hướng dẫn", "#059669"),
    "CONSOLIDATES": ("Hợp nhất", "#7c3aed"),
    "IMPLEMENTS": ("Quy định chi tiết", "#2563eb"),
    "REFERENCES": ("Dẫn chiếu", "#64748b"),
    "RELATED_TO": ("Liên quan", "#475569"),
    "HAS_UNIT": ("Phân cấp", "#94a3b8"),
    "BELONGS_TO_DOMAIN": ("Thuộc lĩnh vực", "#94a3b8"),
}


def build_graph_svg(graph: DocumentGraphResponse, *, width: int = 760, height: int = 380) -> str:
    """Sinh sơ đồ SVG đồ thị tri thức pháp luật đặt đỉnh trung tâm ở giữa và các đỉnh liên quan trên quỹ đạo."""
    if not graph.nodes:
        return (
            f'<svg viewBox="0 0 {width} 120" class="w-full h-28 bg-slate-50 rounded-xl border border-slate-200">'
            f'<text x="{width // 2}" y="64" text-anchor="middle" fill="#64748b" font-size="13">'
            "Chưa có cạnh quan hệ pháp lý nào được ghi nhận cho văn bản này."
            "</text></svg>"
        )

    cx, cy = width / 2.0, height / 2.0
    rx, ry = min(width * 0.36, 265.0), min(height * 0.35, 132.0)

    positions: dict[str, tuple[float, float]] = {}
    has_center = any(n.id == graph.center_id for n in graph.nodes)
    others = [n for n in graph.nodes if n.id != graph.center_id] if has_center else list(graph.nodes)
    if has_center:
        positions[graph.center_id] = (cx, cy)
    count = max(1, len(others))
    for idx, node in enumerate(others):
        angle = (2.0 * math.pi * idx / count) - (math.pi / 2.0)
        positions[node.id] = (cx + rx * math.cos(angle), cy + ry * math.sin(angle))

    parts = [
        f'<svg viewBox="0 0 {width} {height}" class="w-full bg-white rounded-xl border border-slate-200 shadow-inner" '
        'style="max-height: 410px;">',
        "<defs>",
        '<marker id="kg-arrow" viewBox="0 0 10 10" refX="26" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">',
        '<path d="M 0 1 L 10 5 L 0 9 z" fill="#64748b" />',
        "</marker>",
        "</defs>",
    ]

    for edge in graph.edges:
        if edge.source not in positions or edge.target not in positions:
            continue
        x1, y1 = positions[edge.source]
        x2, y2 = positions[edge.target]
        rel_vi, color = RELATION_LABELS.get(edge.relation_type, (edge.relation_type, "#64748b"))
        mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        parts.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="{color}" stroke-width="2" marker-end="url(#kg-arrow)" opacity="0.85" />'
        )
        if edge.relation_type not in {"BELONGS_TO_DOMAIN", "HAS_UNIT"}:
            lbl = html.escape(rel_vi + (f" ({edge.effective_date})" if edge.effective_date else ""))
            parts.append(
                f'<rect x="{mx - 54:.1f}" y="{my - 10:.1f}" width="108" height="18" rx="9" fill="#ffffff" '
                f'stroke="{color}" stroke-width="1" />'
                f'<text x="{mx:.1f}" y="{my + 3:.1f}" text-anchor="middle" fill="{color}" font-size="10" font-weight="700">{lbl}</text>'
            )

    for node in graph.nodes:
        nx_p, ny_p = positions.get(node.id, (cx, cy))
        is_center = node.id == graph.center_id
        is_vbhn = not node.is_normative or node.doc_group == "VAN_BAN_HOP_NHAT"
        if node.node_kind == "DOMAIN":
            fill, stroke, dash = "#eef2ff", "#3730a3", ""
        elif is_vbhn:
            fill, stroke, dash = "#faf5ff", "#7c3aed", 'stroke-dasharray="4 3"'
        elif node.validity_status in ("EXPIRED", "REPEALED"):
            fill, stroke, dash = "#fef2f2", "#dc2626", ""
        elif node.validity_status in ("PARTIALLY_EFFECTIVE", "NOT_YET_EFFECTIVE"):
            fill, stroke, dash = "#fffbeb", "#d97706", ""
        else:
            fill, stroke, dash = ("#eff6ff" if is_center else "#f0fdf4"), ("#1e3a8a" if is_center else "#059669"), ""

        bw = 152 if is_center else 138
        bh = 48 if is_center else 42
        short_title = node.label if len(node.label) <= 22 else node.label[:21] + "…"
        sub = node.official_number or node.id
        sub_short = sub if len(sub) <= 20 else sub[:19] + "…"
        sw = "2.6" if is_center else "1.6"
        parts.append(
            f'<g transform="translate({nx_p - bw / 2:.1f}, {ny_p - bh / 2:.1f})">'
            f'<rect width="{bw}" height="{bh}" rx="10" fill="{fill}" stroke="{stroke}" stroke-width="{sw}" {dash} />'
            f'<text x="{bw / 2:.1f}" y="18" text-anchor="middle" fill="#0f172a" font-size="11" font-weight="700">'
            f"{html.escape(short_title)}</text>"
            f'<text x="{bw / 2:.1f}" y="33" text-anchor="middle" fill="#475569" font-size="9.5" font-family="monospace">'
            f"{html.escape(sub_short)}</text>"
            "</g>"
        )

    parts.append("</svg>")
    return "".join(parts)


def render_knowledge_graph(
    graph: DocumentGraphResponse | None,
    on_select_doc: Callable[[str], Awaitable[None]] | None = None,
    *,
    title: str | None = None,
    canvas_height: int = 520,
    neo4j_status: Neo4jStatusResponse | None = None,
    on_export_json: Callable[[], Awaitable[None]] | None = None,
    on_import_json: Callable[[str], Awaitable[None]] | None = None,
    on_sync_neo4j: Callable[[], Awaitable[None]] | None = None,
) -> None:
    """Hiển thị không gian Đồ thị Tri thức tương tác PyVis / SVG kèm Thống kê, Xuất/Nhập JSON và Đồng bộ Neo4j."""
    if graph is None:
        ui.label("Chưa tải được dữ liệu Đồ thị Tri thức.").classes("text-sm text-slate-500 italic")
        return

    view_cfg: dict[str, Any] = {"renderer": "pyvis", "theme": "light"}

    doc_nodes = [n for n in graph.nodes if n.node_kind == "DOCUMENT"]
    prov_nodes = [n for n in graph.nodes if n.node_kind == "PROVISION"]
    dom_nodes = [n for n in graph.nodes if n.node_kind == "DOMAIN"]
    legal_edges = [e for e in graph.edges if e.relation_type not in {"BELONGS_TO_DOMAIN", "HAS_UNIT"}]

    # Hộp thoại tải tệp JSON Đồ thị lên để khôi phục & trực quan hóa ngay trên PyVis
    import_dialog = ui.dialog()
    if on_import_json is not None:
        with import_dialog, ui.card().classes("w-96 p-4"):
            ui.label("Nhập tệp JSON Đồ thị Tri thức").classes("text-sm font-bold text-slate-800")
            ui.label(
                "Hỗ trợ tệp JSON xuất từ VietLaw hoặc từ graph-rag-knowledge-visualizer (version = 1)."
            ).classes("text-xs text-slate-500 mb-2")

            async def _handle_upload(e: events.UploadEventArguments) -> None:
                raw_text = await e.file.text()
                import_dialog.close()
                await on_import_json(raw_text)

            ui.upload(
                label="Chọn tệp .json",
                auto_upload=True,
                on_upload=_handle_upload,
            ).props("accept=.json flat bordered").classes("w-full")
            with ui.row().classes("w-full justify-end mt-2"):
                ui.button("Đóng", on_click=import_dialog.close).props("flat dense no-caps")

    with ui.column().classes("w-full gap-3"):
        # 1. Thanh tiêu đề, chuyển đổi PyVis/SVG/Theme & Xuất-Nhập JSON / Neo4j
        with ui.row().classes("items-center justify-between w-full flex-wrap gap-2"):
            with ui.row().classes("items-center gap-2 flex-wrap"):
                ui.icon("hub", color="primary", size="sm")
                heading = title or (
                    "Đồ thị Tri thức Tổng quan Toàn kho"
                    if graph.center_id == "CORPUS_OVERVIEW"
                    else f"Đồ thị quan hệ quanh {graph.center_id}"
                )
                ui.label(heading).classes("text-sm md:text-base font-bold text-slate-800")
                if graph.as_of_date:
                    ui.badge(f"Hiệu lực tại: {graph.as_of_date}", color="amber-2", text_color="amber-10").classes(
                        "text-[11px] font-semibold"
                    )

            with ui.row().classes("items-center gap-1.5 flex-wrap"):
                ui.button(
                    "PyVis Tương tác",
                    icon="grain",
                    on_click=lambda: (view_cfg.update(renderer="pyvis"), canvas_area.refresh()),
                ).props("dense outline no-caps size=sm color=primary")
                ui.button(
                    "SVG Tĩnh",
                    icon="schema",
                    on_click=lambda: (view_cfg.update(renderer="svg"), canvas_area.refresh()),
                ).props("dense flat no-caps size=sm color=slate-7")
                ui.button(
                    "Sáng / Tối",
                    icon="contrast",
                    on_click=lambda: (
                        view_cfg.update(theme="dark" if view_cfg["theme"] == "light" else "light"),
                        canvas_area.refresh(),
                    ),
                ).props("dense flat no-caps size=sm color=slate-7")

                if on_export_json is not None:
                    ui.button("Xuất JSON", icon="download", on_click=on_export_json).props(
                        "dense outline no-caps size=sm color=indigo"
                    )
                if on_import_json is not None:
                    ui.button("Nhập JSON", icon="upload_file", on_click=import_dialog.open).props(
                        "dense outline no-caps size=sm color=teal"
                    )
                if on_sync_neo4j is not None:
                    neo_ready = bool(neo4j_status and neo4j_status.configured)
                    btn = ui.button(
                        "Lưu sang Neo4j" if neo_ready else "Neo4j (Chưa cấu hình .env)",
                        icon="cloud_upload",
                        on_click=on_sync_neo4j,
                    ).props(
                        f"dense {'unelevated color=emerald' if neo_ready else 'outline color=grey-7'} no-caps size=sm"
                    )
                    if not neo_ready:
                        btn.tooltip("Khai báo NEO4J_URI, NEO4J_USERNAME, NEO4J_PASSWORD trong .env để đồng bộ Neo4j")

        # 2. Thẻ chỉ số thống kê nhanh (Metric Cards theo mẫu graph-rag-knowledge-visualizer)
        with ui.row().classes("w-full gap-2 flex-wrap"):
            for m_label, m_val, m_sub in [
                ("Tổng số đỉnh", str(len(graph.nodes)), f"{len(graph.edges)} tổng cạnh kết nối"),
                ("Văn bản pháp luật", str(len(doc_nodes)), f"{len(dom_nodes)} trụ cột lĩnh vực"),
                ("Đơn vị điều khoản", str(len(prov_nodes)), "Cấu trúc phân cấp (Chương/Điều)"),
                ("Quan hệ pháp lý", str(len(legal_edges)), "Sửa đổi · Thay thế · Bãi bỏ · Hướng dẫn"),
            ]:
                with ui.card().classes("px-3 py-2 bg-slate-50 border border-slate-200 shadow-none flex-1 min-w-[140px]"):
                    ui.label(m_label).classes("text-[10px] uppercase font-semibold text-slate-500")
                    ui.label(m_val).classes("text-base font-bold text-slate-900")
                    ui.label(m_sub).classes("text-[11px] text-slate-500")

        # 3. Thanh chú giải màu & viền ngữ nghĩa pháp lý
        with ui.row().classes("items-center gap-2 text-[11px] text-slate-600 flex-wrap px-1"):
            ui.badge("◆ Trụ cột Lĩnh vực", color="indigo-1", text_color="indigo-9")
            ui.badge("● Còn hiệu lực", color="emerald-1", text_color="emerald-9")
            ui.badge("◌ Chưa có hiệu lực", color="amber-1", text_color="amber-9")
            ui.badge("● Hết hiệu lực / Bãi bỏ", color="red-1", text_color="red-9")
            ui.badge("◌ Văn bản hợp nhất (Tham chiếu)", color="purple-1", text_color="purple-9")
            if prov_nodes:
                ui.badge("▲/● Chương · Điều · Khoản", color="light-blue-1", text_color="light-blue-9")

        # 4. Vùng vẽ Đồ thị PyVis In-Memory (<iframe srcdoc>) hoặc SVG Tĩnh
        @ui.refreshable
        def canvas_area() -> None:
            if view_cfg["renderer"] == "svg":
                ui.html(build_graph_svg(graph), sanitize=False).classes("w-full")
                return
            html_doc = build_pyvis_html(graph, theme=view_cfg["theme"], height=canvas_height)
            bg = "#0B1220" if view_cfg["theme"] == "dark" else "#F8FAFC"
            frame = (
                ui.element("iframe")
                .classes("w-full rounded-xl border border-slate-200 shadow-inner")
                .style(f"height: {canvas_height}px; background: {bg};")
            )
            frame._props["srcdoc"] = html_doc

        canvas_area()

        # 5. Bảng tra cứu Thực thể Văn bản & Cạnh Quan hệ Pháp lý bên dưới đồ thị
        with ui.tabs().classes("w-full bg-slate-50 border border-slate-200 rounded-t-lg text-xs mt-1") as sub_tabs:
            t_rels = ui.tab(f"Quan hệ pháp lý ({len(legal_edges)})")
            t_entities = ui.tab(f"Danh sách Văn bản trên đồ thị ({len(doc_nodes)})")

        with ui.tab_panels(sub_tabs, value=t_rels if legal_edges else t_entities).classes(
            "w-full bg-white border-x border-b border-slate-200 rounded-b-lg p-3"
        ):
            with ui.tab_panel(t_rels):
                if not legal_edges:
                    ui.label("Chưa có cạnh quan hệ sửa đổi/thay thế/hướng dẫn trực tiếp giữa tập đỉnh hiện tại.").classes(
                        "text-xs text-slate-500 italic"
                    )
                else:
                    with ui.column().classes("w-full gap-1.5"):
                        for edge in legal_edges[:60]:
                            rel_vi, _ = RELATION_LABELS.get(edge.relation_type, (edge.relation_type, "#64748b"))
                            target_jump = edge.target if edge.source == graph.center_id else edge.source
                            with ui.card().classes("w-full p-2 bg-slate-50 border border-slate-200 shadow-none"):
                                with ui.row().classes("items-center justify-between w-full gap-2 flex-wrap"):
                                    with ui.row().classes("items-center gap-1.5 text-xs flex-wrap"):
                                        ui.badge(edge.source, color="blue-grey-1", text_color="blue-grey-9").classes(
                                            "font-mono"
                                        )
                                        ui.icon("east", size="xs", color="primary")
                                        ui.badge(rel_vi, color="primary").classes("px-2")
                                        ui.icon("east", size="xs", color="primary")
                                        ui.badge(edge.target, color="indigo-1", text_color="indigo-9").classes(
                                            "font-mono"
                                        )
                                        if edge.effective_date:
                                            ui.label(f"(hiệu lực: {edge.effective_date})").classes("text-slate-500")
                                    if on_select_doc is not None:
                                        doc_ids_set = {d.id for d in doc_nodes}
                                        jump_id = (
                                            target_jump
                                            if target_jump in doc_ids_set
                                            else (edge.target if edge.target in doc_ids_set else None)
                                        )
                                        if jump_id:
                                            ui.button(
                                                f"Mở {jump_id}",
                                                icon="open_in_new",
                                                on_click=lambda d=jump_id: on_select_doc(d),
                                            ).props("flat dense no-caps size=sm color=primary")

            with ui.tab_panel(t_entities):
                if not doc_nodes:
                    ui.label("Không có đỉnh văn bản nào trong đồ thị hiện tại.").classes("text-xs text-slate-500 italic")
                else:
                    with ui.column().classes("w-full gap-1.5"):
                        for dnode in sorted(doc_nodes, key=lambda item: item.id):
                            st_vi = VALIDITY_STATUS_VI.get(dnode.validity_status, dnode.validity_status)
                            with ui.card().classes("w-full p-2 bg-slate-50 border border-slate-200 shadow-none"):
                                with ui.row().classes("items-center justify-between w-full gap-2 flex-wrap"):
                                    with ui.column().classes("gap-0.5"):
                                        with ui.row().classes("items-center gap-1.5 flex-wrap"):
                                            ui.badge(dnode.id, color="indigo-1", text_color="indigo-9").classes(
                                                "font-mono text-[11px]"
                                            )
                                            if dnode.official_number:
                                                ui.label(f"Số: {dnode.official_number}").classes(
                                                    "text-[11px] font-mono text-slate-600"
                                                )
                                            ui.badge(st_vi, color="emerald-7" if dnode.validity_status == "EFFECTIVE" else "amber-8").classes(
                                                "text-[10px]"
                                            )
                                        ui.label(dnode.label).classes("text-xs font-semibold text-slate-800")
                                    if on_select_doc is not None:
                                        ui.button(
                                            "Xem hồ sơ & Điều khoản",
                                            icon="article",
                                            on_click=lambda d=dnode.id: on_select_doc(d),
                                        ).props("outline dense no-caps size=sm color=primary")
