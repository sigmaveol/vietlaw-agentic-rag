"""Thanh bên (Sidebar) phong cách ChatGPT / Gemini: Lịch sử phân nhóm theo thời gian & Hộp thoại Cài đặt gọn."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

from nicegui import ui

from src.ui.web.config import AGENT_CONFIGS, APP_TITLE, DISCLAIMER, LAWS_CATALOG


def connection_status(state) -> tuple[str, str]:
    """Nhãn trạng thái máy chủ và tông màu ("pending" | "ok" | "fallback" | "error") theo PageState."""
    if state.api_ok is None:
        return ("Đang kiểm tra kết nối…", "pending")
    if not state.api_ok:
        return ("Mất kết nối máy chủ", "error")
    if state.api_fallback:
        return ("Dự phòng: chỉ BM25", "fallback")
    return ("Đã kết nối" + (f" · {state.api_model}" if state.api_model else ""), "ok")


def brand(
    on_close_sidebar: Callable[[], None] | None = None,
    on_new: Callable[[], Any] | None = None,
) -> None:
    """Thanh tiêu đề gọn trên đỉnh Sidebar kèm nút thu gọn và tạo nhanh cuộc trò chuyện mới."""
    with ui.row().classes("items-center justify-between w-full no-wrap gap-2"):
        with ui.row().classes("items-center gap-2 flex-1 min-w-0 overflow-hidden no-wrap"):
            with ui.element("div").classes(
                "w-7 h-7 rounded-lg bg-blue-700 text-white flex items-center justify-center shrink-0 shadow-xs"
            ):
                ui.icon("balance", size="1rem")
            ui.label("VietLaw AI").classes("text-sm font-semibold truncate")
        with ui.row().classes("items-center gap-0.5 shrink-0 no-wrap"):
            if on_new is not None:
                ui.button(icon="edit_square", on_click=on_new).props(
                    'flat round dense size=sm title="Cuộc trò chuyện mới"'
                )
            if on_close_sidebar is not None:
                ui.button(icon="dock_to_left", on_click=on_close_sidebar).props(
                    'id=sidebar-close-btn flat round dense size=sm title="Thu gọn thanh bên"'
                )


def new_chat_actions(
    state,
    on_new: Callable[[], Any],
    on_search_change: Callable[[str], None] | None = None,
) -> None:
    """Nút Cuộc trò chuyện mới + Ô lọc lịch sử tối giản."""
    query = getattr(state, "history_query", "")
    with ui.column().classes("w-full gap-2"):
        btn = (
            ui.button("Cuộc trò chuyện mới", icon="add", on_click=on_new)
            .props("unelevated no-caps dense color=primary")
            .classes("w-full py-1.5 rounded-xl text-xs font-semibold")
        )
        if getattr(state, "busy", False):
            btn.disable()

        if len(state.conversations) > 1 or query:
            with ui.element("div").classes("sidebar-search-box w-full"):
                search_inp = (
                    ui.input(
                        placeholder="Tìm cuộc trò chuyện...",
                        value=query,
                        on_change=lambda e: on_search_change(e.value or "") if on_search_change else None,
                    )
                    .props("dense borderless clearable prepend-icon=search")
                    .classes("w-full text-xs")
                )
                if getattr(state, "busy", False):
                    search_inp.disable()


def _matches_history_query(conv, query: str) -> bool:
    q = (query or "").strip().lower()
    if not q:
        return True
    if q in conv.title.lower():
        return True
    return any(q in (t.question or "").lower() for t in conv.turns)


def _group_bucket(conv, today: date) -> str:
    if bool(getattr(conv, "is_pinned", False)):
        return "Đã ghim"
    conv_date = getattr(conv, "updated_at", None)
    if conv_date is not None and hasattr(conv_date, "date") and conv_date.date() == today:
        return "Hôm nay"
    return "Trước đó"


def conversations(
    state,
    on_select,
    on_delete,
    on_toggle_pin=None,
    on_rename=None,
) -> None:
    """Danh sách lịch sử hội thoại chiếm trọn chiều cao Sidebar, phân nhóm Đã ghim / Hôm nay / Trước đó."""
    query = getattr(state, "history_query", "")
    today = date.today()
    buckets: dict[str, list[tuple[int, Any]]] = {"Đã ghim": [], "Hôm nay": [], "Trước đó": []}

    for i, conv in enumerate(state.conversations):
        if not _matches_history_query(conv, query):
            continue
        # Ẩn tab nháp rỗng nếu không phải tab đang mở và có nhiều phiên đã lưu
        is_empty_draft = not conv.turns and not getattr(conv, "session_id", None)
        if is_empty_draft and i != state.current_index and len(state.conversations) > 1:
            continue
        buckets[_group_bucket(conv, today)].append((i, conv))

    total_visible = sum(len(items) for items in buckets.values())
    if total_visible == 0:
        ui.label("Không tìm thấy cuộc trò chuyện nào.").classes(
            "text-xs opacity-60 italic px-3 py-6 text-center w-full"
        )
        return

    with ui.column().classes("w-full no-wrap gap-0.5 min-w-0"):
        for group_name in ("Đã ghim", "Hôm nay", "Trước đó"):
            items = buckets[group_name]
            if not items:
                continue
            ui.label(group_name).classes("sidebar-group-label")
            for i, conv in items:
                active = i == state.current_index
                pinned = bool(getattr(conv, "is_pinned", False))
                with ui.row().classes(
                    "w-full items-center no-wrap conv-item" + (" conv-active" if active else "")
                ):
                    with ui.row().classes("items-center gap-2 flex-1 min-w-0 overflow-hidden no-wrap").on(
                        "click", lambda _, idx=i: on_select(idx)
                    ):
                        if pinned:
                            ui.icon("push_pin", size="13px", color="amber-7").classes("shrink-0")
                        ui.label(conv.title).classes(
                            "w-full text-[13px] truncate " + ("font-semibold" if active else "font-normal")
                        )
                    with ui.row().classes("items-center gap-0 shrink-0 no-wrap conv-actions"):
                        if on_toggle_pin is not None:
                            pin_tip = "Bỏ ghim" if pinned else "Ghim"
                            ui.button(icon="push_pin").props(
                                f'flat round dense size=xs color={"amber-7" if pinned else "grey-6"} @click.stop title="{pin_tip}"'
                            ).on("click", lambda _, idx=i: on_toggle_pin(idx))
                        if on_rename is not None:
                            ui.button(icon="edit").props(
                                'flat round dense size=xs color=grey-6 @click.stop title="Đổi tên"'
                            ).on("click", lambda _, idx=i: on_rename(idx))
                        if len(state.conversations) > 1 or getattr(conv, "session_id", None):
                            ui.button(icon="delete_outline").props(
                                'flat round dense size=xs color=grey-6 @click.stop title="Xóa"'
                            ).on("click", lambda _, idx=i: on_delete(idx))


def footer_status_bar(
    state,
    on_open_settings: Callable[[], None],
) -> None:
    """Thanh đáy gọn kiểu ChatGPT: chấm trạng thái mô hình + nút mở hộp thoại Cài đặt & Kho luật."""
    label, tone = connection_status(state)
    dot_color = {
        "ok": "positive",
        "fallback": "warning",
        "error": "negative",
        "pending": "grey-5",
    }.get(tone, "grey-5")
    short_model = state.api_model or ("Offline BM25" if state.api_fallback else "Chưa kết nối")
    if state.api_ok is None:
        short_model = "Đang kết nối…"

    with ui.row().classes("items-center justify-between w-full no-wrap sidebar-footer-btn").on(
        "click", on_open_settings
    ):
        with ui.row().classes("items-center gap-2 min-w-0 no-wrap"):
            ui.icon("circle", size="9px", color=dot_color).classes("shrink-0")
            with ui.column().classes("gap-0 min-w-0"):
                ui.label(short_model).classes("text-xs font-medium truncate")
                ui.label(f"Chế độ: {AGENT_CONFIGS.get(state.config, state.config)}").classes(
                    "text-[10px] opacity-60 truncate"
                )
        ui.icon("tune", size="18px").classes("opacity-70 shrink-0")


def open_settings_dialog(
    state,
    *,
    on_check_api: Callable[[], Awaitable[None]],
    on_export_md: Callable[[], None],
    on_clear_all: Callable[[], Awaitable[None]],
    on_config_changed: Callable[[], None] | None = None,
) -> None:
    """Hộp thoại Cài đặt & Thông tin Hệ thống (gom gọn Ablation, Kết nối API, 5 Bộ luật gốc & Thao tác phiên)."""
    label, tone = connection_status(state)
    tone_badge = {"ok": "positive", "fallback": "warning", "error": "negative"}.get(tone, "grey-6")

    with ui.dialog() as dlg, ui.card().classes("w-[480px] max-w-[94vw] p-5 rounded-2xl gap-3"):
        with ui.row().classes("items-center justify-between w-full"):
            with ui.row().classes("items-center gap-2"):
                ui.icon("tune", color="primary", size="sm")
                ui.label("Cài đặt & Hệ thống").classes("text-base font-bold")
            ui.button(icon="close", on_click=dlg.close).props("flat round dense size=sm")

        ui.separator()

        # 1. Cấu hình tác tử
        ui.label("Chế độ suy luận của Tác tử (Ablation)").classes("text-xs font-semibold opacity-75")
        sel = (
            ui.select(AGENT_CONFIGS)
            .bind_value(state, "config")
            .props("dense outlined options-dense")
            .classes("w-full text-xs")
        )
        if on_config_changed is not None:
            sel.on_value_change(lambda _: on_config_changed())

        # 2. Trạng thái kết nối Backend
        ui.label("Kết nối máy chủ AI").classes("text-xs font-semibold opacity-75 mt-1")
        with ui.row().classes("items-center justify-between w-full p-2.5 rounded-xl border border-slate-200/60 gap-2"):
            with ui.column().classes("gap-0.5 min-w-0"):
                ui.badge(label, color=tone_badge).classes("text-xs px-2 py-0.5 w-fit")
                ui.label(state.api_url).classes("text-[11px] font-mono opacity-60 truncate")
            async def _recheck() -> None:
                await on_check_api()
                dlg.close()

            ui.button("Kiểm tra lại", icon="refresh", on_click=_recheck).props(
                "outline dense no-caps size=sm color=primary"
            ).classes("px-2.5")

        # 3. Phạm vi văn bản cốt lõi
        with ui.expansion("Phạm vi văn bản pháp luật cốt lõi", icon="library_books", value=False).props(
            "dense"
        ).classes("w-full rounded-xl border border-slate-200/60 px-2"):
            with ui.column().classes("w-full gap-1.5 py-1.5"):
                for law in LAWS_CATALOG.values():
                    active = law.get("status") == "Còn hiệu lực"
                    with ui.row().classes("items-center justify-between w-full text-xs gap-2"):
                        ui.label(f"{law.get('document')} ({law.get('number', '—')})").classes("truncate font-medium")
                        ui.badge(
                            law.get("status", ""),
                            color="positive" if active else "warning",
                        ).classes("text-[10px] px-1.5")

        # 4. Thao tác dữ liệu hội thoại
        with ui.row().classes("items-center justify-between w-full pt-2 gap-2 flex-wrap"):
            ui.button(
                "Sao chép hội thoại (.md)",
                icon="ios_share",
                on_click=lambda: (on_export_md(), dlg.close()),
            ).props("outline dense no-caps size=sm color=primary").classes("px-3")

            async def _wipe() -> None:
                await on_clear_all()
                dlg.close()

            ui.button("Xóa toàn bộ lịch sử", icon="delete_sweep", on_click=_wipe).props(
                "flat dense no-caps size=sm color=negative"
            ).classes("px-2.5")

        ui.label(DISCLAIMER).classes("text-[11px] opacity-55 leading-snug pt-1")

    dlg.open()
