"""Trang hỏi đáp AI Chatbot v2.0 phong cách ChatGPT / Gemini: Hero Composer, Dark Mode, Quick Edit & SSE Streaming."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import time

from nicegui import ui

from src.ui.web.api.client import ApiClientError, LegalQAApiClient
from src.ui.web.api.schemas import ArticleResponse, AskResponse, CitationItem, SessionDetail, TraceStep
from src.ui.web.components import sidebar
from src.ui.web.components.chat_message import Turn, answer_markdown, format_turn_for_copy, render_turn
from src.ui.web.components.citation_card import article_panel, copy_text
from src.ui.web.config import CORPUS_STATS, DISCLAIMER, MAX_QUESTION, SAMPLE_QUESTIONS, STATIC_DIR

SAMPLE_ICONS: dict[str, str] = {
    "Tra cứu trực tiếp": "menu_book",
    "Tình huống thực tế": "gavel",
    "Hiệu lực theo thời gian": "history",
    "Ngoài phạm vi": "shield",
}

DOMAIN_OPTIONS: dict[str, str] = {
    "": "Tất cả lĩnh vực",
    "CIVIL_LAW": "Dân sự",
    "LABOR_LAW": "Lao động",
    "COMMERCIAL_LAW": "Thương mại",
    "ENTERPRISE_LAW": "Doanh nghiệp",
}


def _vn_int(n: int) -> str:
    return f"{n:,}".replace(",", ".")


CORPUS_LABEL = f"{_vn_int(CORPUS_STATS[0])} Điều · {_vn_int(CORPUS_STATS[1])} Khoản"


def _parse_iso_dt(value: str | None) -> datetime:
    if not value:
        return datetime.now()
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
    except ValueError:
        return datetime.now()


def hydrate_turns_from_session(detail: SessionDetail, default_config: str = "full") -> list[Turn]:
    """Khôi phục danh sách đối tượng `Turn` từ lịch sử lượt hỏi/đáp bền vững trên CSDL (`/api/v2/sessions/{id}`)."""
    turns: list[Turn] = []
    current_turn: Turn | None = None
    for item in detail.turns:
        if item.role == "user":
            current_turn = Turn(
                question=item.content,
                config=default_config,
                asked_at=_parse_iso_dt(item.created_at),
                event_date_override=item.event_date,
            )
            turns.append(current_turn)
        elif item.role == "assistant":
            if current_turn is None:
                current_turn = Turn(question="(Câu hỏi trước)", config=default_config)
                turns.append(current_turn)
            raw_steps = item.trace.get("steps", []) if isinstance(item.trace, dict) else []
            trace_steps = [TraceStep.model_validate(s) for s in raw_steps if isinstance(s, dict)]
            current_turn.response = AskResponse(
                answer=item.content,
                refused=not bool(item.citations) and "ngoài phạm vi" in item.content.lower(),
                citations=item.citations,
                validity_notices=item.validity_notices,
                trace=trace_steps,
                latency_ms=item.latency_ms,
            )
            current_turn.verified_badge = True
            current_turn = None
    return turns


@dataclass
class Conversation:
    turns: list[Turn] = field(default_factory=list)
    updated_at: datetime = field(default_factory=datetime.now)
    session_id: str | None = None
    custom_title: str | None = None
    is_pinned: bool = False
    domain_filter: str | None = None
    event_date_default: str | None = None
    hydrated: bool = True
    persisted_turn_count: int = 0

    @property
    def title(self) -> str:
        if self.custom_title and self.custom_title.strip():
            return self.custom_title.strip()
        if not self.turns:
            return "Hội thoại mới"
        q = self.turns[0].question
        return q if len(q) <= 42 else q[:42] + "…"

    @property
    def all_citations(self) -> list[CitationItem]:
        """Tất cả trích dẫn trong cuộc hội thoại (bỏ trùng theo chunk_id)."""
        seen: set[str] = set()
        items: list[CitationItem] = []
        for t in reversed(self.turns):
            if t.response:
                for c in t.response.citations:
                    if c.chunk_id not in seen:
                        seen.add(c.chunk_id)
                        items.append(c)
        return items


@dataclass
class PageState:
    """Trạng thái của một tab trình duyệt."""

    api_url: str
    conversations: list[Conversation] = field(default_factory=lambda: [Conversation()])
    current_index: int = 0
    config: str = "full"
    mode: str = "consulting"  # consulting = tư vấn chuyên sâu (mặc định); benchmark = trả lời ngắn
    domain_filter: str = ""
    event_date_override: str = ""
    history_query: str = ""
    draft: str = ""
    busy: bool = False
    started: float = 0.0
    elapsed: float = 0.0
    api_ok: bool | None = None
    api_fallback: bool = False
    api_model: str = ""
    api_error: str = ""
    api_hint: str = ""
    sidebar_open: bool = True
    history_expanded: bool = True
    panel_open: bool = False
    dark_mode: bool = False
    selected: CitationItem | None = None
    article: ArticleResponse | None = None
    article_loading: bool = False

    @property
    def current(self) -> Conversation:
        return self.conversations[self.current_index]

    @property
    def can_send(self) -> bool:
        return (not self.busy) and bool((self.draft or "").strip()) and len((self.draft or "").strip()) <= MAX_QUESTION


async def chat_page(api: LegalQAApiClient) -> None:
    state = PageState(api_url=api.base_url)
    ui.add_css((STATIC_DIR / "styles.css").read_text(encoding="utf-8"))
    ui.colors(primary="#1d4ed8")
    ui.page_title("VietLaw AI · Trợ lý Pháp luật Việt Nam")
    dark_ctrl = ui.dark_mode(value=False)

    def sync_stage_mode() -> None:
        if state.current.turns:
            chat_area_el.classes(remove="is-empty-chat", add="has-turns")
        else:
            chat_area_el.classes(remove="has-turns", add="is-empty-chat")

    def sync_panels() -> None:
        if state.sidebar_open:
            sidebar_el.classes(remove="sidebar-closed")
        else:
            sidebar_el.classes(add="sidebar-closed")
        if state.panel_open:
            legal_panel_el.classes(remove="panel-closed")
        else:
            legal_panel_el.classes(add="panel-closed")
        header_left_view.refresh()

    def toggle_sidebar() -> None:
        state.sidebar_open = not state.sidebar_open
        sync_panels()

    def toggle_panel() -> None:
        state.panel_open = not state.panel_open
        sync_panels()

    def close_panel() -> None:
        state.panel_open = False
        sync_panels()

    def set_dark_mode(enabled: bool) -> None:
        state.dark_mode = bool(enabled)
        if state.dark_mode:
            dark_ctrl.enable()
            shell_el.classes(add="theme-dark")
        else:
            dark_ctrl.disable()
            shell_el.classes(remove="theme-dark")
        theme_btn_view.refresh()
        try:
            flag = "1" if state.dark_mode else "0"
            js_bool = "true" if state.dark_mode else "false"
            ui.run_javascript(
                f"""
                document.body.classList.toggle('theme-dark', {js_bool});
                document.body.classList.toggle('body--dark', {js_bool});
                try {{ localStorage.setItem('vietlaw_dark_mode', '{flag}'); }} catch (e) {{}}
                """
            )
        except Exception:
            pass

    def toggle_dark_mode() -> None:
        set_dark_mode(not state.dark_mode)

    def scroll_messages(force: bool = False) -> None:
        if not state.current.turns:
            return
        try:
            js_force = "true" if force else "false"
            ui.run_javascript(
                f"""
                setTimeout(() => {{
                    const box = document.getElementById('chat-messages');
                    if (!box) return;
                    if ({js_force} || window.__chatNearBottom !== false) {{
                        box.scrollTo({{ top: box.scrollHeight, behavior: 'smooth' }});
                        window.__chatNearBottom = true;
                    }}
                }}, 60);
                """
            )
        except Exception:
            pass

    def sync_composer_state() -> None:
        text = (box.value or "").strip()
        state.draft = box.value or ""
        if len(state.draft) > int(MAX_QUESTION * 0.8):
            char_count_label.set_text(f"{len(state.draft)}/{MAX_QUESTION}")
            char_count_label.classes(remove="hidden")
        else:
            char_count_label.classes(add="hidden")

        if state.busy:
            send_btn.props("loading")
            send_btn.disable()
            box.disable()
        else:
            send_btn.props(remove="loading")
            box.enable()
            send_btn.enable()
            if text and len(text) <= MAX_QUESTION:
                send_btn.props("color=primary")
            else:
                send_btn.props("color=grey-5")

    def _sort_conversations() -> None:
        active_conv = state.current
        state.conversations.sort(
            key=lambda c: (1 if c.is_pinned else 0, c.updated_at.timestamp()),
            reverse=True,
        )
        if active_conv in state.conversations:
            state.current_index = state.conversations.index(active_conv)

    async def hydrate_sessions_from_db() -> None:
        """Đồng bộ danh sách phiên hội thoại đã lưu từ CSDL khi trang vừa mở hoặc tải lại (F5)."""
        sessions = await api.list_sessions(limit=50)
        if not sessions:
            return
        loaded: list[Conversation] = [Conversation()]
        for s in sessions:
            loaded.append(
                Conversation(
                    session_id=s.session_id,
                    custom_title=None if s.title == "Phiên tư vấn mới" else s.title,
                    is_pinned=s.is_pinned,
                    domain_filter=s.domain_filter,
                    event_date_default=s.event_date_default,
                    updated_at=_parse_iso_dt(s.updated_at),
                    hydrated=False,
                )
            )
        if len(state.conversations) == 1 and not state.conversations[0].turns:
            state.conversations = loaded
            state.current_index = 0
            sidebar_actions_view.refresh()
            sidebar_history_view.refresh()

    async def check_api() -> None:
        state.api_ok = None
        sidebar_footer_view.refresh()
        banner_view.refresh()
        try:
            health = await api.health()
            state.api_ok, state.api_model, state.api_error, state.api_hint = True, health.model, "", ""
            await hydrate_sessions_from_db()
        except ApiClientError as e:
            state.api_ok, state.api_error, state.api_hint = False, e.message, e.hint
        state.api_fallback = api.using_fallback
        sidebar_footer_view.refresh()
        banner_view.refresh()

    async def open_article(c: CitationItem) -> None:
        state.selected, state.article, state.article_loading = c, None, True
        state.panel_open = True
        sync_panels()
        article_view.refresh()
        art = await api.article(c.chunk_id)
        if state.selected is c:
            state.article, state.article_loading = art, False
            article_view.refresh()
            ui.run_javascript(
                """
                setTimeout(() => {
                    const panel = document.getElementById('legal-panel-body');
                    const el = panel ? panel.querySelector('.clause-highlight') : null;
                    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
                }, 100);
                """
            )

    async def _ensure_persisted_session(conv: Conversation, first_question: str) -> str | None:
        if conv.session_id:
            return conv.session_id
        title = first_question if len(first_question) <= 48 else first_question[:48] + "…"
        created = await api.create_session(
            title=title,
            domain_filter=state.domain_filter or None,
            event_date_default=state.event_date_override.strip() or None,
        )
        if created is not None:
            conv.session_id = created.session_id
            conv.custom_title = created.title
        return conv.session_id

    async def _execute_turn(turn: Turn) -> None:
        conv = state.current
        turn.response = None
        turn.error = None
        turn.error_hint = ""
        turn.streaming = True
        turn.stream_text = ""
        turn.live_steps = []
        turn.active_node = "route"
        turn.verified_badge = False
        turn.cache_hit = False

        conv.updated_at = datetime.now()
        state.busy, state.started, state.elapsed = True, time.monotonic(), 0.0
        sync_stage_mode()
        sync_composer_state()
        chat_view.refresh()
        empty_suggestions_view.refresh()
        sidebar_actions_view.refresh()
        sidebar_history_view.refresh()
        scroll_messages(force=True)

        try:
            sid = await _ensure_persisted_session(conv, turn.question)
            ev_date = turn.event_date_override or (state.event_date_override.strip() or None)
            dom = state.domain_filter or None

            async for ev in api.ask_stream(
                turn.question,
                turn.config,
                mode=state.mode,
                event_date=ev_date,
                domain_filter=dom,
                session_id=sid,
            ):
                if ev.event == "step":
                    st = ev.data.get("status")
                    node_name = str(ev.data.get("node") or "")
                    if st == "running":
                        turn.active_node = node_name
                        chat_view.refresh()
                    elif st in ("done", "hit"):
                        turn.active_node = None
                        turn.live_steps.append(
                            TraceStep(
                                node=node_name,
                                output=ev.data.get("output") or {},
                                ms=int(ev.data.get("ms") or 0),
                                llm_calls=int(ev.data.get("llm_calls") or 0),
                                input_tokens=int(ev.data.get("input_tokens") or 0),
                                output_tokens=int(ev.data.get("output_tokens") or 0),
                            )
                        )
                        chat_view.refresh()
                elif ev.event == "token":
                    delta = str(ev.data.get("delta") or "")
                    if delta:
                        turn.stream_text += delta
                        if turn._live_md_el is not None:
                            turn._live_md_el.set_content(answer_markdown(turn.stream_text))
                        else:
                            chat_view.refresh()
                        scroll_messages(force=False)
                elif ev.event == "verification":
                    turn.verified_badge = bool(ev.data.get("verified", True))
                    turn.cache_hit = bool(ev.data.get("cache_hit", False))
                    if ev.data.get("final_answer"):
                        turn.stream_text = str(ev.data["final_answer"])
                elif ev.event == "done":
                    turn.cache_hit = bool(ev.data.get("cache_hit", False))
                    turn.response = AskResponse.model_validate(ev.data.get("response") or {})

            turn.fallback = api.using_fallback
            if state.api_ok is not True:
                state.api_ok, state.api_error, state.api_hint = True, "", ""
                banner_view.refresh()
        except ApiClientError as e:
            turn.error = e.message
            turn.error_hint = e.hint
            if e.kind == "network":
                state.api_ok, state.api_error, state.api_hint = False, e.message, e.hint
                banner_view.refresh()
        finally:
            turn.streaming = False
            turn.active_node = None
            state.busy = False
            state.api_fallback = api.using_fallback
            sidebar_footer_view.refresh()
            conv.updated_at = datetime.now()
            conv.persisted_turn_count = len(conv.turns)
            sync_stage_mode()
            sync_composer_state()
            chat_view.refresh()
            empty_suggestions_view.refresh()
            sidebar_actions_view.refresh()
            sidebar_history_view.refresh()
            article_view.refresh()
            scroll_messages(force=False)

    async def send() -> None:
        if state.busy:
            return
        question = (box.value or "").strip()
        if not question:
            try:
                raw_dom = await ui.run_javascript(
                    "document.querySelector('.composer-textarea textarea')?.value || ''",
                    timeout=1.5,
                )
                question = str(raw_dom or "").strip()
            except Exception:
                question = ""
        if not question:
            return
        if len(question) > MAX_QUESTION:
            ui.notify(f"Câu hỏi dài {len(question)} ký tự, tối đa {MAX_QUESTION}.", type="warning", position="top")
            return
        turn = Turn(
            question=question,
            config=state.config,
            event_date_override=state.event_date_override.strip() or None,
        )
        state.current.turns.append(turn)
        box.value = ""
        state.draft = ""
        await _execute_turn(turn)

    async def retry_turn(turn: Turn) -> None:
        if state.busy:
            return
        await _execute_turn(turn)

    async def edit_turn(turn: Turn, new_question: str) -> None:
        """Sửa câu hỏi đã gửi và chạy lại từ lượt đó (tương tự tính năng Edit message của ChatGPT)."""
        if state.busy:
            return
        clean = (new_question or "").strip()
        if not clean:
            return
        if len(clean) > MAX_QUESTION:
            ui.notify(f"Câu hỏi dài {len(clean)} ký tự, tối đa {MAX_QUESTION}.", type="warning", position="top")
            return
        turns = state.current.turns
        if turn in turns:
            idx = turns.index(turn)
            del turns[idx + 1 :]
        turn.question = clean
        turn.config = state.config
        await _execute_turn(turn)

    def set_feedback(turn: Turn, value: str) -> None:
        turn.feedback = None if turn.feedback == value else value
        chat_view.refresh()
        if turn.feedback == "up":
            ui.notify("Đã ghi nhận phản hồi hữu ích", type="positive", position="bottom-right", timeout=1400)
        elif turn.feedback == "down":
            ui.notify("Đã ghi nhận góp ý để cải thiện câu trả lời", type="info", position="bottom-right", timeout=1600)

    def new_conversation() -> None:
        if state.busy:
            return
        empty_idx = next((idx for idx, c in enumerate(state.conversations) if not c.turns and not c.session_id), None)
        if empty_idx is not None:
            state.current_index = empty_idx
        else:
            state.conversations.insert(0, Conversation())
            state.current_index = 0
        state.selected = state.article = None
        sync_stage_mode()
        chat_view.refresh()
        empty_suggestions_view.refresh()
        sidebar_actions_view.refresh()
        sidebar_history_view.refresh()
        article_view.refresh()
        box.run_method("focus")

    async def select_conversation(i: int) -> None:
        if state.busy or i < 0 or i >= len(state.conversations):
            return
        state.current_index = i
        conv = state.current
        if conv.session_id and not conv.hydrated:
            detail = await api.get_session(conv.session_id)
            if detail is not None:
                conv.turns = hydrate_turns_from_session(detail, default_config=state.config)
                conv.persisted_turn_count = len(conv.turns)
            conv.hydrated = True
        sync_stage_mode()
        chat_view.refresh()
        empty_suggestions_view.refresh()
        sidebar_actions_view.refresh()
        sidebar_history_view.refresh()
        article_view.refresh()
        scroll_messages(force=True)

    async def delete_conversation(i: int) -> None:
        if i < 0 or i >= len(state.conversations):
            return
        conv = state.conversations[i]
        if conv.session_id:
            await api.delete_session(conv.session_id)
        if len(state.conversations) <= 1:
            state.conversations = [Conversation()]
            state.current_index = 0
        else:
            state.conversations.pop(i)
            state.current_index = min(
                state.current_index if state.current_index < i else state.current_index - 1,
                len(state.conversations) - 1,
            )
        sync_stage_mode()
        chat_view.refresh()
        empty_suggestions_view.refresh()
        sidebar_actions_view.refresh()
        sidebar_history_view.refresh()
        article_view.refresh()

    async def toggle_pin_conversation(i: int) -> None:
        if i < 0 or i >= len(state.conversations):
            return
        conv = state.conversations[i]
        new_pin = not conv.is_pinned
        conv.is_pinned = new_pin
        if conv.session_id:
            await api.patch_session(conv.session_id, is_pinned=new_pin)
        _sort_conversations()
        sidebar_history_view.refresh()

    def open_rename_dialog(i: int) -> None:
        if i < 0 or i >= len(state.conversations):
            return
        conv = state.conversations[i]
        with ui.dialog() as dlg, ui.card().classes("w-96 max-w-full p-4 rounded-2xl"):
            ui.label("Đổi tên cuộc trò chuyện").classes("text-sm font-bold")
            name_inp = (
                ui.input("Tiêu đề", value=conv.title).props("outlined dense autofocus").classes("w-full my-2")
            )

            async def _save() -> None:
                clean = (name_inp.value or "").strip()
                if not clean:
                    return
                conv.custom_title = clean
                if conv.session_id:
                    await api.patch_session(conv.session_id, title=clean)
                dlg.close()
                sidebar_history_view.refresh()

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Hủy", on_click=dlg.close).props("flat dense no-caps")
                ui.button("Lưu", on_click=_save).props("unelevated dense no-caps color=primary").classes("px-3")
        dlg.open()

    def on_history_search(q: str) -> None:
        state.history_query = q
        sidebar_history_view.refresh()

    async def clear_all_conversations() -> None:
        for conv in list(state.conversations):
            if conv.session_id:
                await api.delete_session(conv.session_id)
        state.conversations = [Conversation()]
        state.current_index = 0
        state.selected = state.article = None
        sync_stage_mode()
        chat_view.refresh()
        empty_suggestions_view.refresh()
        sidebar_actions_view.refresh()
        sidebar_history_view.refresh()
        article_view.refresh()
        ui.notify("Đã xóa toàn bộ lịch sử trò chuyện.", type="info", position="bottom-right")

    def export_conversation_md() -> None:
        if not state.current.turns:
            ui.notify("Chưa có nội dung hội thoại để sao chép.", type="warning", position="bottom-right")
            return
        blocks = [f"# {state.current.title}\n"]
        for idx, t in enumerate(state.current.turns, start=1):
            blocks.append(f"## Lượt {idx}\n{format_turn_for_copy(t)}\n")
        copy_text("\n".join(blocks), "Đã sao chép toàn bộ hội thoại (Markdown)")

    def show_settings() -> None:
        sidebar.open_settings_dialog(
            state,
            on_check_api=check_api,
            on_export_md=export_conversation_md,
            on_clear_all=clear_all_conversations,
            on_config_changed=sidebar_footer_view.refresh,
        )

    def open_event_date_dialog() -> None:
        with ui.dialog() as dlg, ui.card().classes("w-80 max-w-full p-4 rounded-2xl gap-2"):
            ui.label("Mốc thời gian sự việc").classes("text-sm font-bold")
            ui.label(
                "Nhập ngày xảy ra sự việc (YYYY-MM-DD) để hệ thống chỉ truy xuất văn bản có hiệu lực tại thời điểm đó."
            ).classes("text-xs opacity-70 leading-relaxed")
            dt_inp = (
                ui.input(placeholder="Ví dụ: 2018-06-15", value=state.event_date_override)
                .props("outlined dense clearable autofocus")
                .classes("w-full my-1")
            )

            def _apply_date() -> None:
                state.event_date_override = (dt_inp.value or "").strip()
                date_pill_view.refresh()
                dlg.close()

            def _clear_date() -> None:
                state.event_date_override = ""
                date_pill_view.refresh()
                dlg.close()

            with ui.row().classes("w-full justify-between pt-1"):
                ui.button("Hiện hành (Mặc định)", on_click=_clear_date).props("flat dense no-caps size=sm")
                ui.button("Áp dụng", on_click=_apply_date).props(
                    "unelevated dense no-caps size=sm color=primary"
                ).classes("px-3 rounded-full")
        dlg.open()

    def use_sample(q: str) -> None:
        box.value = q
        state.draft = q
        sync_composer_state()
        box.run_method("focus")

    def tick() -> None:
        if state.busy:
            state.elapsed = time.monotonic() - state.started

    # ==========================================================================
    # APP SHELL PHONG CÁCH CHATGPT / GEMINI (100dvh)
    # ==========================================================================
    with ui.element("div").classes("app-shell") as shell_el:
        # 1. SIDEBAR TRÁI TỐI GIẢN (LỊCH SỬ TRỌN CHIỀU CAO + THANH ĐÁY CÀI ĐẶT)
        with ui.element("aside").classes("app-sidebar sidebar") as sidebar_el:
            with ui.element("div").classes("sidebar-header"):
                sidebar.brand(on_close_sidebar=toggle_sidebar, on_new=new_conversation)

            with ui.element("div").classes("sidebar-actions"):
                @ui.refreshable
                def sidebar_actions_view() -> None:
                    sidebar.new_chat_actions(state, new_conversation, on_search_change=on_history_search)

                sidebar_actions_view()

            with ui.element("div").classes("sidebar-history-host"):
                @ui.refreshable
                def sidebar_history_view() -> None:
                    sidebar.conversations(
                        state,
                        select_conversation,
                        delete_conversation,
                        on_toggle_pin=toggle_pin_conversation,
                        on_rename=open_rename_dialog,
                    )

                sidebar_history_view()

            with ui.element("div").classes("sidebar-footer"):
                @ui.refreshable
                def sidebar_footer_view() -> None:
                    sidebar.footer_status_bar(state, on_open_settings=show_settings)

                sidebar_footer_view()

        # 2. VÙNG CHÍNH (HEADER TỐI GIẢN + CHAT STAGE + CANVAS ĐIỀU LUẬT PHẢI)
        with ui.element("main").classes("app-main"):
            with ui.element("section").classes("chat-area is-empty-chat") as chat_area_el:
                # Top Header tối giản
                with ui.element("div").classes("chat-header"):
                    @ui.refreshable
                    def header_left_view() -> None:
                        with ui.row().classes("items-center gap-1 no-wrap"):
                            if not state.sidebar_open:
                                ui.button(icon="dock_to_right", on_click=toggle_sidebar).props(
                                    'id=sidebar-toggle-btn flat round dense size=sm title="Mở thanh bên"'
                                )
                                ui.button(icon="edit_square", on_click=new_conversation).props(
                                    'flat round dense size=sm title="Cuộc trò chuyện mới"'
                                )
                            ui.label("VietLaw AI").classes("text-sm font-semibold px-1.5")

                    header_left_view()

                    with ui.row().classes("items-center gap-1 ml-1"):
                        ui.link("Trợ lý AI", "/").classes("nav-pill nav-pill-active")
                        ui.link("Kho luật & Đồ thị", "/explorer").classes("nav-pill")

                    ui.space()

                    @ui.refreshable
                    def theme_btn_view() -> None:
                        icon_name = "light_mode" if state.dark_mode else "dark_mode"
                        tip = "Chuyển sang giao diện Sáng" if state.dark_mode else "Chuyển sang giao diện Tối"
                        ui.button(icon=icon_name, on_click=toggle_dark_mode).props(
                            f'id=theme-toggle-btn flat round dense size=sm title="{tip}"'
                        )

                    theme_btn_view()

                    ui.button(icon="tune", on_click=show_settings).props(
                        'id=header-settings-btn flat round dense size=sm title="Cài đặt & Hệ thống"'
                    )

                    ui.button("Điều luật", icon="menu_book", on_click=toggle_panel).props(
                        "flat dense no-caps size=sm"
                    ).classes("px-2.5 rounded-full")

                # CHAT STAGE (Căn giữa Hero khi trống, mở rộng luồng chat khi có tin nhắn)
                with ui.element("div").classes("chat-stage"):
                    with ui.element("div").props("id=chat-messages").classes("chat-messages"):
                        with ui.element("div").classes("chat-messages-inner"):
                            @ui.refreshable
                            def banner_view() -> None:
                                if state.api_ok is False:
                                    with ui.element("div").classes(
                                        "w-full rounded-2xl bg-red-500/10 border border-red-500/30 p-3 turn-animate"
                                    ):
                                        with ui.row().classes("items-center justify-between w-full gap-2 flex-wrap"):
                                            with ui.row().classes("items-center gap-2"):
                                                ui.icon("cloud_off", color="negative", size="sm")
                                                with ui.column().classes("gap-0"):
                                                    ui.label("Chưa kết nối được máy chủ AI").classes(
                                                        "text-xs font-semibold text-red-600"
                                                    )
                                                    ui.label(
                                                        state.api_error or f"Không kết nối được {state.api_url}"
                                                    ).classes("text-xs opacity-75")
                                            ui.button("Kết nối lại", icon="refresh", on_click=check_api).props(
                                                "unelevated dense no-caps color=negative size=sm"
                                            ).classes("px-3 rounded-full")

                            banner_view()

                            @ui.refreshable
                            def chat_view() -> None:
                                conv = state.current
                                if not conv.turns:
                                    with ui.element("div").classes("hero-greeting turn-animate"):
                                        ui.label("Tôi có thể hỗ trợ tra cứu vấn đề pháp lý nào?").classes("hero-title")
                                        ui.label(
                                            f"Dân sự · Lao động · Thương mại · Doanh nghiệp ({CORPUS_LABEL}, kiểm chứng trích dẫn & hiệu lực)"
                                        ).classes("hero-subtitle")
                                    return

                                with ui.column().classes("w-full gap-7 pb-3"):
                                    for turn in conv.turns:
                                        render_turn(
                                            turn,
                                            open_article,
                                            state,
                                            on_retry=retry_turn,
                                            on_feedback=set_feedback,
                                            on_edit=edit_turn,
                                            on_refresh=chat_view.refresh,
                                        )

                            chat_view()

                    # FLOATING PILL COMPOSER (dùng chung 1 instance cho cả Hero lẫn Bottom Dock)
                    with ui.element("div").classes("chat-composer"):
                        with ui.element("div").classes("composer-inner"):
                            with ui.element("div").classes("composer-pill-box"):
                                box = (
                                    ui.textarea(
                                        placeholder="Hỏi bất kỳ tình huống hoặc điều luật nào...",
                                        on_change=lambda _: sync_composer_state(),
                                    )
                                    .props(f"id=composer-box autogrow borderless maxlength={MAX_QUESTION}")
                                    .classes("w-full composer-textarea")
                                )
                                box.on("keydown.ctrl.enter", send)

                                with ui.row().classes("w-full items-center gap-2 pt-1 flex-wrap"):
                                    ui.select(DOMAIN_OPTIONS, value="").bind_value(state, "domain_filter").props(
                                        "dense borderless options-dense"
                                    ).classes("text-xs opacity-75 w-32")

                                    @ui.refreshable
                                    def date_pill_view() -> None:
                                        has_dt = bool(state.event_date_override.strip())
                                        lbl = (
                                            f"Mốc: {state.event_date_override.strip()}"
                                            if has_dt
                                            else "Ngày sự việc"
                                        )
                                        with ui.element("button").classes("composer-tool-pill").on(
                                            "click", open_event_date_dialog
                                        ):
                                            ui.icon("event", size="14px", color="primary" if has_dt else None)
                                            ui.label(lbl)

                                    date_pill_view()

                                    @ui.refreshable
                                    def mode_pill_view() -> None:
                                        deep = state.mode == "consulting"

                                        def toggle_mode() -> None:
                                            state.mode = "benchmark" if deep else "consulting"
                                            mode_pill_view.refresh()

                                        with ui.element("button").classes("composer-tool-pill mode-pill").props(
                                            "id=mode-toggle"
                                        ).on("click", toggle_mode):
                                            ui.icon("balance" if deep else "bolt", size="14px", color="primary" if deep else None)
                                            ui.label("Tư vấn chuyên sâu" if deep else "Trả lời nhanh")
                                            ui.tooltip(
                                                "Phân tích đầy đủ: căn cứ, áp dụng, chứng cứ, khuyến nghị (chậm hơn)"
                                                if deep
                                                else "Trả lời ngắn gọn có trích dẫn (nhanh hơn)"
                                            )

                                    mode_pill_view()

                                    ui.space()

                                    char_count_label = ui.label(f"0/{MAX_QUESTION}").classes(
                                        "text-[11px] font-mono opacity-50 mr-1 hidden"
                                    )
                                    send_btn = (
                                        ui.button(icon="arrow_upward", on_click=send)
                                        .props("id=composer-send-btn unelevated round dense color=grey-5")
                                        .classes("composer-send-circle")
                                    )

                            ui.label(DISCLAIMER).classes(
                                "text-[11px] opacity-50 text-center w-full mt-2 block select-none"
                            )

                    # GỢI Ý NHANH TRÊN MÀN HÌNH CHÀO (Tự ẩn khi đã vào luồng hội thoại)
                    with ui.element("div").classes("empty-suggestions-host"):
                        @ui.refreshable
                        def empty_suggestions_view() -> None:
                            if state.current.turns:
                                return
                            with ui.element("div").classes("suggestion-chips-grid turn-animate"):
                                for kind, q in SAMPLE_QUESTIONS:
                                    short_q = q if len(q) <= 56 else q[:56] + "…"
                                    with ui.element("button").classes("suggestion-pill").props(
                                        f'title="{q}"'
                                    ).on("click", lambda _, q=q: use_sample(q)):
                                        ui.icon(SAMPLE_ICONS.get(kind, "auto_awesome"), size="15px", color="primary")
                                        ui.label(short_q).classes("truncate")

                        empty_suggestions_view()

            # 3. CANVAS NGUYÊN VĂN ĐIỀU LUẬT TRƯỢT BÊN PHẢI
            with ui.element("aside").classes("legal-panel panel-closed") as legal_panel_el:
                with ui.element("div").classes("legal-panel-header"):
                    ui.icon("menu_book", color="primary", size="xs")
                    ui.label("Nguyên văn điều luật").classes("text-xs font-bold uppercase tracking-wider opacity-80")
                    ui.space()
                    ui.button(icon="close", on_click=close_panel).props(
                        'flat round dense size=sm title="Đóng ngăn điều luật"'
                    )

                with ui.element("div").props("id=legal-panel-body").classes("legal-panel-body"):
                    @ui.refreshable
                    def article_view() -> None:
                        article_panel(
                            state.selected,
                            state.article,
                            state.article_loading,
                            recent_citations=state.current.all_citations,
                            on_open=open_article,
                        )

                    article_view()

    sync_stage_mode()
    sync_composer_state()

    async def _init_client_bindings() -> None:
        try:
            saved_dark = await ui.run_javascript(
                """
                (function() {
                    const msgBox = document.getElementById('chat-messages');
                    if (msgBox && !msgBox.__scrollBound) {
                        msgBox.__scrollBound = true;
                        window.__chatNearBottom = true;
                        msgBox.addEventListener('scroll', () => {
                            const dist = msgBox.scrollHeight - msgBox.scrollTop - msgBox.clientHeight;
                            window.__chatNearBottom = dist < 120;
                        });
                    }
                    const ta = document.querySelector('.composer-textarea textarea');
                    if (ta && !ta.__enterBound) {
                        ta.__enterBound = true;
                        ta.addEventListener('keydown', (e) => {
                            if (e.key === 'Enter' && !e.shiftKey) {
                                e.preventDefault();
                                const btn = document.getElementById('composer-send-btn');
                                if (btn && !btn.disabled) btn.click();
                            }
                        });
                    }
                    try {
                        return localStorage.getItem('vietlaw_dark_mode') || '0';
                    } catch (e) {
                        return '0';
                    }
                })();
                """,
                timeout=2.0,
            )
            if str(saved_dark) == "1":
                set_dark_mode(True)
        except Exception:
            pass

    ui.timer(0.15, _init_client_bindings, once=True)
    ui.timer(0.5, tick)
    ui.timer(0.1, check_api, once=True)
