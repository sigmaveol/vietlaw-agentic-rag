"""Thẻ căn cứ pháp luật v2.0: đủ 4 mốc thời gian, huy hiệu Nhóm văn bản (VBQPPL vs VBHN), 7 trạng thái hiệu lực & xem toàn văn Điều."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
import json
from typing import Any

from nicegui import ui

from src.ui.article_view import clause_number, split_clauses
from src.ui.web.api.client import parse_chunk_id
from src.ui.web.api.schemas import ArticleResponse, CitationItem
from src.ui.web.config import LAWS_CATALOG

VALIDITY_LABELS: dict[str, tuple[str, str]] = {
    "EFFECTIVE": ("Còn hiệu lực", "positive"),
    "Còn hiệu lực": ("Còn hiệu lực", "positive"),
    "PARTIALLY_EFFECTIVE": ("Hiệu lực một phần", "amber-8"),
    "Hiệu lực một phần": ("Hiệu lực một phần", "amber-8"),
    "NOT_YET_EFFECTIVE": ("Chưa có hiệu lực", "blue-7"),
    "Chưa có hiệu lực": ("Chưa có hiệu lực", "blue-7"),
    "EXPIRED": ("Hết hiệu lực", "negative"),
    "Hết hiệu lực": ("Hết hiệu lực", "negative"),
    "REPEALED": ("Đã bị bãi bỏ", "negative"),
    "SUSPENDED": ("Đang ngưng hiệu lực", "orange-8"),
    "UNKNOWN": ("Chưa xác định hiệu lực", "grey-7"),
}

DOC_GROUP_BADGES: dict[str, tuple[str, str, str]] = {
    "VBQPPL": ("VBQPPL chính thức", "indigo-1", "indigo-9"),
    "VAN_BAN_HOP_NHAT": ("Văn bản hợp nhất · Tham chiếu", "purple-1", "purple-9"),
    "HE_THONG_HOA_PHAP_DIEN": ("Pháp điển / Hệ thống hóa", "cyan-1", "cyan-9"),
    "VAN_BAN_HANH_CHINH": ("Văn bản hành chính", "slate-200", "slate-800"),
}


def citation_label(c: CitationItem) -> str:
    return f"{c.document} – {c.article}" + (f", {c.clause}" if c.clause else "")


def law_of(chunk_id: str) -> dict:
    """Mục laws.json của văn bản chứa chunk_id ({} nếu không có)."""
    parsed = parse_chunk_id(chunk_id)
    return LAWS_CATALOG.get(parsed[0], {}) if parsed else {}


def _fmt_date(value: str | None, fallback: str = "—") -> str:
    if not value:
        return fallback
    clean = str(value).strip()
    if "T" in clean:
        clean = clean.split("T", 1)[0]
    parts = clean.split("-")
    if len(parts) == 3 and len(parts[0]) == 4:
        return f"{parts[2]}/{parts[1]}/{parts[0]}"
    return clean


def resolve_citation_metadata(c: CitationItem) -> dict[str, Any]:
    """Hợp nhất siêu dữ liệu v2 trên `CitationItem` với fallback từ `LAWS_CATALOG` để luôn đủ 4 mốc thời gian."""
    law = law_of(c.chunk_id)
    parsed = parse_chunk_id(c.chunk_id)
    doc_id = c.doc_id or (parsed[0] if parsed else "")
    raw_status = c.validity_status or law.get("status") or ""
    status_label, status_color = VALIDITY_LABELS.get(raw_status, (raw_status or "Chưa rõ", "grey-7"))
    doc_group = c.doc_group or "VBQPPL"
    grp_label, grp_bg, grp_fg = DOC_GROUP_BADGES.get(doc_group, (doc_group, "slate-100", "slate-800"))
    return {
        "doc_id": doc_id,
        "official_number": c.official_number or law.get("number") or "—",
        "doc_group": doc_group,
        "group_label": grp_label,
        "group_bg": grp_bg,
        "group_fg": grp_fg,
        "is_normative": c.is_normative and doc_group == "VBQPPL",
        "status_raw": raw_status,
        "status_label": status_label,
        "status_color": status_color,
        "issued_date": _fmt_date(c.issued_date or law.get("issued_date")),
        "effective_date": _fmt_date(c.effective_date or law.get("effective_date")),
        "expiry_date": _fmt_date(c.expiry_date or law.get("expiry_date"), fallback="Đang mở"),
        "synced_at": _fmt_date(c.updated_at or c.collected_at or law.get("collected_at"), fallback="Kho chuẩn"),
        "source_url": c.source_url or law.get("source"),
        "normative_citations": list(c.normative_citations or []),
    }


def copy_text(text: str, label: str = "Đã sao chép vào bộ nhớ tạm") -> None:
    """Sao chép chuỗi vào clipboard trình duyệt và hiện thông báo."""
    payload = json.dumps(text, ensure_ascii=False)
    ui.run_javascript(f"navigator.clipboard && navigator.clipboard.writeText({payload});")
    ui.notify(label, type="positive", position="bottom-right", timeout=1800)


def _render_four_timestamps_grid(meta: dict[str, Any]) -> None:
    with ui.element("div").classes("provenance-grid mt-1"):
        for title, val, icon_name in [
            ("1. Ngày ban hành", meta["issued_date"], "edit_calendar"),
            ("2. Ngày có hiệu lực", meta["effective_date"], "event_available"),
            ("3. Ngày hết hiệu lực", meta["expiry_date"], "event_busy"),
            ("4. Thu thập / Cập nhật", meta["synced_at"], "sync"),
        ]:
            with ui.element("div").classes("provenance-cell"):
                with ui.row().classes("items-center gap-1 text-[10px] opacity-65 uppercase font-semibold"):
                    ui.icon(icon_name, size="0.8rem").classes("opacity-75")
                    ui.label(title)
                ui.label(val).classes("text-xs font-mono font-semibold mt-0.5")


def citation_list(citations: list[CitationItem], on_open: Callable[[CitationItem], Awaitable[None]]) -> None:
    """Danh sách căn cứ: hiển thị nhóm văn bản, 7 trạng thái hiệu lực, 4 mốc thời gian, quy chiếu VBHN và link gốc."""
    with ui.column().classes("w-full gap-2.5 py-1"):
        for idx, c in enumerate(citations, start=1):
            meta = resolve_citation_metadata(c)
            with ui.expansion(f"{idx}. {citation_label(c)}", icon="gavel", value=(idx == 1)).classes(
                "w-full citation-card"
            ).props("dense"):
                with ui.column().classes("w-full gap-2 pt-1 pb-2 px-1"):
                    with ui.row().classes("items-center gap-1.5 flex-wrap text-xs opacity-85"):
                        ui.badge(c.chunk_id, color="indigo-1", text_color="indigo-9").classes("font-mono px-2 py-0.5")
                        ui.badge(meta["group_label"], color=meta["group_bg"], text_color=meta["group_fg"]).classes(
                            "px-2 py-0.5 font-semibold"
                        )
                        ui.label(f"Số hiệu: {meta['official_number']}").classes("font-medium")
                        if meta["status_raw"]:
                            ui.badge(meta["status_label"], color=meta["status_color"]).props("outline")

                    # Nếu là Văn bản hợp nhất -> hiển thị hộp quy chiếu bắt buộc về VBQPPL gốc + sửa đổi
                    if not meta["is_normative"]:
                        with ui.row().classes(
                            "w-full items-start gap-2 bg-purple-50 border border-purple-200 rounded-lg px-2.5 py-1.5 text-xs text-purple-950"
                        ):
                            ui.icon("account_tree", color="purple-8", size="xs").classes("mt-0.5")
                            if meta["normative_citations"]:
                                refs = ", ".join(
                                    (
                                        f"{n.get('title', n.get('doc_id'))} ({n.get('official_number', '')})"
                                        if isinstance(n, dict)
                                        else str(n)
                                    )
                                    for n in meta["normative_citations"]
                                )
                                ui.label(f"Văn bản hợp nhất dùng để tra cứu thuận tiện. Căn cứ VBQPPL chính thức: {refs}.")
                            else:
                                ui.label("Văn bản hợp nhất không phải VBQPPL độc lập; cần dẫn chiếu về Luật/Nghị định gốc.")

                    ui.label(c.content or "(API không trả nội dung đoạn trích)").classes(
                        "citation-excerpt whitespace-pre-line text-sm"
                    )

                    _render_four_timestamps_grid(meta)

                    with ui.row().classes("items-center gap-2 mt-1 flex-wrap"):
                        ui.button(
                            "Xem toàn văn Điều",
                            icon="menu_book",
                            on_click=lambda c=c: on_open(c),
                        ).props("unelevated dense no-caps color=primary size=sm").classes("px-3")
                        ui.button(
                            "Sao chép trích dẫn",
                            icon="content_copy",
                            on_click=lambda c=c: copy_text(
                                f"{citation_label(c)} [{c.chunk_id}]:\n{c.content}",
                                f"Đã sao chép {c.chunk_id}",
                            ),
                        ).props("outline dense no-caps color=primary size=sm").classes("px-2.5")
                        if meta["doc_id"]:
                            ui.link("Xem Đồ thị & Hồ sơ ↗", f"/explorer?doc={meta['doc_id']}").classes(
                                "text-xs font-medium theme-link hover:underline self-center"
                            )
                        if meta["source_url"]:
                            ui.link("Nguồn gốc VBPL ↗", meta["source_url"], new_tab=True).classes(
                                "text-xs font-medium theme-link hover:underline ml-auto self-center"
                            )


def article_panel(
    citation: CitationItem | None,
    article: ArticleResponse | None,
    loading: bool,
    recent_citations: list[CitationItem] | None = None,
    on_open: Callable[[CitationItem], Awaitable[None]] | None = None,
) -> None:
    """Nội dung ngăn phải: toàn văn Điều từ GET /api/article kèm 4 mốc thời gian và Khoản được tô sáng."""
    if citation is None:
        with ui.column().classes("w-full items-center text-center text-slate-500 gap-2 mt-8 px-3"):
            ui.icon("menu_book", size="2.8rem", color="primary").classes("opacity-80")
            ui.label("Chưa chọn điều luật").classes("text-base font-semibold text-slate-700")
            ui.label(
                "Bấm vào thẻ trích dẫn trong câu trả lời để đối chiếu nguyên văn toàn Điều luật và các Khoản liên quan."
            ).classes("text-xs text-slate-500 leading-relaxed")
            if recent_citations and on_open is not None:
                ui.separator().classes("my-2")
                ui.label("Trích dẫn trong cuộc hội thoại hiện tại:").classes(
                    "text-xs font-semibold text-slate-600 self-start"
                )
                with ui.column().classes("w-full gap-1.5"):
                    for c in recent_citations:
                        with ui.card().classes("w-full p-2.5 cursor-pointer sample-card text-left").on(
                            "click", lambda c=c: on_open(c)
                        ):
                            with ui.row().classes("items-center justify-between w-full no-wrap"):
                                ui.label(citation_label(c)).classes("text-xs font-semibold text-primary truncate")
                                ui.icon("chevron_right", size="xs", color="primary")
                            ui.label(c.chunk_id).classes("text-[11px] font-mono text-slate-400")
        return

    if loading:
        with ui.column().classes("w-full items-center justify-center gap-3 mt-12 py-8"):
            ui.spinner(size="lg", color="primary")
            ui.label(f"Đang tải nguyên văn {citation.chunk_id}...").classes("text-sm text-slate-600 font-medium")
        return

    if article is None:
        with ui.card().classes("w-full bg-amber-50 border border-amber-200 shadow-none p-3 mt-2"):
            with ui.row().classes("items-center gap-2 text-amber-900"):
                ui.icon("warning_amber", color="warning")
                ui.label(f"Không tìm thấy toàn văn của {citation.chunk_id}").classes("font-semibold text-sm")
            ui.label("Hiển thị đoạn trích lưu trong câu trả lời:").classes("text-xs text-amber-700 mt-1")
            ui.label(citation.content or "(Không có nội dung)").classes(
                "whitespace-pre-line text-sm text-slate-800 bg-white p-2.5 rounded border border-amber-100 mt-1"
            )
        return

    meta = resolve_citation_metadata(citation)
    with ui.element("div").classes("w-full legal-meta-card p-3 mt-1"):
        with ui.row().classes("items-center justify-between w-full gap-2 flex-wrap"):
            ui.badge(article.chunk_id, color="indigo-1", text_color="indigo-9").classes("font-mono text-xs")
            ui.badge(meta["group_label"], color=meta["group_bg"], text_color=meta["group_fg"]).classes("text-[11px]")
            if meta["status_raw"]:
                ui.badge(meta["status_label"], color=meta["status_color"])
        ui.label(f"{article.document} – {article.article}").classes("text-base font-bold mt-1.5")
        if article.article_title:
            ui.label(article.article_title).classes("text-sm font-medium theme-link")
        ui.label(f"Số hiệu: {article.number or meta['official_number']}").classes("text-xs opacity-70 mt-0.5 mb-2")
        _render_four_timestamps_grid(meta)
        with ui.row().classes("items-center gap-2 mt-2.5 pt-2.5 border-t border-slate-500/20 w-full flex-wrap"):
            ui.button(
                "Sao chép toàn văn",
                icon="content_copy",
                on_click=lambda: copy_text(
                    f"{article.document} - {article.article}"
                    + (f": {article.article_title}\n" if article.article_title else "\n")
                    + article.content,
                    f"Đã sao chép toàn văn {article.article}",
                ),
            ).props("outline dense no-caps color=primary size=sm").classes("px-2.5")
            if meta["source_url"]:
                ui.link("Mở văn bản gốc ↗", meta["source_url"], new_tab=True).classes(
                    "text-xs font-medium theme-link hover:underline ml-auto"
                )

    target = clause_number(citation.clause)
    clauses = split_clauses(article.content)
    with ui.column().classes("w-full gap-2.5 mt-3 pb-6"):
        for num, text in clauses:
            if num is not None and num == target:
                with ui.column().classes("w-full clause-highlight gap-1"):
                    with ui.row().classes("items-center justify-between w-full"):
                        ui.badge(f"Đang trích dẫn · Khoản {num}", color="positive").classes("text-[11px]")
                        ui.button(
                            icon="content_copy",
                            on_click=lambda t=text, n=num: copy_text(t, f"Đã sao chép Khoản {n}"),
                        ).props('flat round dense size=xs color=positive title="Sao chép khoản này"')
                    ui.label(text).classes("whitespace-pre-line text-sm leading-relaxed")
            else:
                with ui.column().classes("w-full clause-normal gap-1"):
                    if num is not None:
                        ui.label(f"Khoản {num}").classes("text-[11px] font-semibold opacity-60 uppercase")
                    ui.label(text).classes("whitespace-pre-line text-sm leading-relaxed")
