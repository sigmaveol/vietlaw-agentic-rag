"""Khu vực hiệu lực văn bản v2.0: đầy đủ 4 mốc thời gian, 7 trạng thái hiệu lực, nhóm văn bản & cảnh báo sửa đổi."""
from __future__ import annotations

from nicegui import ui

from src.ui.web.api.client import parse_chunk_id
from src.ui.web.api.schemas import AskResponse, CitationItem
from src.ui.web.components.citation_card import DOC_GROUP_BADGES, VALIDITY_LABELS
from src.ui.web.config import LAWS_CATALOG


def _fmt(date: str | None) -> str:
    """'2021-01-01' -> '01/01/2021'; cắt giờ ISO nếu có; None -> '—'."""
    if not date:
        return "—"
    clean = str(date).strip()
    if "T" in clean:
        clean = clean.split("T", 1)[0]
    y, m, d = (clean.split("-") + ["", ""])[:3]
    return f"{d}/{m}/{y}" if d and len(y) == 4 else clean


def cited_laws(resp: AskResponse) -> list[str]:
    """Mã văn bản xuất hiện trong citations, giữ thứ tự, bỏ trùng."""
    seen: list[str] = []
    for c in resp.citations:
        law_id = c.doc_id
        if not law_id:
            parsed = parse_chunk_id(c.chunk_id)
            law_id = parsed[0] if parsed else None
        if law_id and law_id not in seen:
            seen.append(law_id)
    return seen


def validity_card(resp: AskResponse) -> None:
    with ui.column().classes("w-full gap-3 py-1"):
        with ui.card().classes("w-full bg-blue-50/70 border border-blue-200 shadow-none p-3"):
            with ui.row().classes("items-center gap-2 flex-wrap"):
                ui.icon("event_available", color="primary", size="sm")
                if resp.event_date:
                    ui.label("Thời điểm pháp lý của tình huống:").classes("text-sm font-medium text-slate-700")
                    ui.badge(_fmt(resp.event_date), color="primary").classes("text-xs font-semibold px-2 py-0.5")
                    ui.badge("Lọc theo mốc thời gian sự việc", color="indigo-2", text_color="indigo-9").classes("text-xs")
                elif resp.route_type is None:
                    ui.label("Chế độ chạy không qua bước định tuyến:").classes("text-sm font-medium text-slate-700")
                    ui.badge("Mặc định lọc văn bản đang có hiệu lực", color="blue-grey-2", text_color="blue-grey-9").classes(
                        "text-xs"
                    )
                else:
                    ui.label("Thời điểm pháp lý áp dụng:").classes("text-sm font-medium text-slate-700")
                    ui.badge("Hiện hành (văn bản đang còn hiệu lực)", color="positive").classes(
                        "text-xs font-semibold px-2 py-0.5"
                    )

            if resp.event_date:
                ui.label(
                    f"Hệ thống đối chiếu ngày sự việc ({_fmt(resp.event_date)}) với khoảng hiệu lực [effective_date, expiry_date) "
                    "và các cạnh sửa đổi/bãi bỏ trên Đồ thị Tri thức Pháp luật trước khi sinh câu trả lời."
                ).classes("text-xs text-slate-600 mt-1")
            else:
                ui.label(
                    "Câu hỏi không nêu ngày sự việc cụ thể; hệ thống tự động loại bỏ các văn bản 'Chưa có hiệu lực', "
                    "'Hết hiệu lực', 'Đã bị bãi bỏ' hoặc 'Đang ngưng hiệu lực'."
                ).classes("text-xs text-slate-600 mt-1")

        for notice in resp.validity_notices:
            if notice.notice:
                with ui.card().classes("w-full bg-amber-50 border border-amber-200 shadow-none p-2.5"):
                    with ui.row().classes("items-start gap-2 text-xs text-amber-950"):
                        ui.icon("gpp_maybe", color="warning", size="xs").classes("mt-0.5")
                        ui.label(notice.notice).classes("leading-relaxed")

        laws = cited_laws(resp)
        if not laws:
            ui.label("Câu trả lời không có văn bản được trích dẫn.").classes("text-sm text-slate-500 italic")
            return

        first_cit_by_doc: dict[str, CitationItem] = {}
        for c in resp.citations:
            parsed = parse_chunk_id(c.chunk_id)
            did = c.doc_id or (parsed[0] if parsed else "")
            if did and did not in first_cit_by_doc:
                first_cit_by_doc[did] = c

        columns = [
            {"name": "doc", "label": "Văn bản pháp luật", "field": "doc", "align": "left"},
            {"name": "group", "label": "Nhóm", "field": "group", "align": "center"},
            {"name": "number", "label": "Số hiệu", "field": "number", "align": "left"},
            {"name": "issued", "label": "Ban hành", "field": "issued", "align": "center"},
            {"name": "effective", "label": "Có hiệu lực", "field": "effective", "align": "center"},
            {"name": "expiry", "label": "Hết hiệu lực", "field": "expiry", "align": "center"},
            {"name": "synced", "label": "Thu thập/Cập nhật", "field": "synced", "align": "center"},
            {"name": "status", "label": "Trạng thái hiệu lực", "field": "status", "align": "center"},
        ]
        rows = []
        for law_id in laws:
            info = LAWS_CATALOG.get(law_id, {})
            cit = first_cit_by_doc.get(law_id)
            raw_status = (cit.validity_status if cit and cit.validity_status else None) or info.get("status") or "UNKNOWN"
            status_label, _ = VALIDITY_LABELS.get(raw_status, (raw_status, "grey-7"))
            grp_code = (cit.doc_group if cit and cit.doc_group else None) or "VBQPPL"
            grp_label, _, _ = DOC_GROUP_BADGES.get(grp_code, (grp_code, "", ""))
            exp_val = (cit.expiry_date if cit and cit.expiry_date else None) or info.get("expiry_date")
            sync_val = (cit.updated_at or cit.collected_at) if cit else None
            rows.append(
                {
                    "doc": (cit.document if cit and cit.document else None) or info.get("document", law_id),
                    "group": grp_label,
                    "number": (cit.official_number if cit and cit.official_number else None) or info.get("number") or "—",
                    "issued": _fmt((cit.issued_date if cit and cit.issued_date else None) or info.get("issued_date")),
                    "effective": _fmt(
                        (cit.effective_date if cit and cit.effective_date else None) or info.get("effective_date")
                    ),
                    "expiry": _fmt(exp_val) if exp_val else "Đang mở",
                    "synced": _fmt(sync_val) if sync_val else "Kho chuẩn",
                    "status": status_label,
                }
            )

        table = ui.table(columns=columns, rows=rows, row_key="doc").props("dense flat bordered").classes(
            "w-full validity-table"
        )
        table.add_slot(
            "body-cell-status",
            """
            <q-td :props="props">
              <q-badge :color="props.value === 'Còn hiệu lực' ? 'positive'
                               : (props.value === 'Hiệu lực một phần' ? 'amber-8'
                               : (props.value === 'Chưa có hiệu lực' ? 'blue-7'
                               : (props.value === 'Hết hiệu lực' || props.value === 'Đã bị bãi bỏ' ? 'negative' : 'grey-7')))"
                       class="px-2 py-0.5 text-weight-medium">
                {{ props.value }}
              </q-badge>
            </q-td>""",
        )
        ui.label(
            "Nguyên tắc pháp lý: Phân biệt độc lập 4 mốc thời gian (Ban hành, Có hiệu lực, Hết hiệu lực, Thu thập/Cập nhật); "
            "không tự suy đoán hiệu lực chỉ từ ngày ban hành và không coi Văn bản hợp nhất là một VBQPPL độc lập."
        ).classes("text-xs text-slate-500 leading-relaxed")
