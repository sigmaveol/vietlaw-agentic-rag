"""Một lượt hỏi đáp phong cách ChatGPT / Gemini: User Pill có nút Sửa, Thinking Pill thu gọn & Borderless AI Canvas."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
import re
from typing import Any

from nicegui import ui

from src.generation.citations import ID_RE
from src.ui.web.api.schemas import AskResponse, CitationItem, TraceStep
from src.ui.web.components.agent_timeline import agent_timeline, live_pipeline_stepper
from src.ui.web.components.citation_card import citation_label, citation_list, copy_text
from src.ui.web.components.validity_card import validity_card
from src.ui.web.config import MAX_QUESTION, NO_BASIS, NODE_LABELS, REASONS

_ID_RE = re.compile(rf"\[({ID_RE.pattern}(?:\s*[,;]\s*{ID_RE.pattern})*)\]")


@dataclass
class Turn:
    question: str
    config: str
    asked_at: datetime = field(default_factory=datetime.now)
    response: AskResponse | None = None
    error: str | None = None
    error_hint: str = ""
    feedback: str | None = None  # "up" | "down" | None
    fallback: bool = False
    streaming: bool = False
    stream_text: str = ""
    live_steps: list[TraceStep] = field(default_factory=list)
    active_node: str | None = None
    verified_badge: bool = False
    cache_hit: bool = False
    event_date_override: str | None = None
    # Trạng thái tương tác giao diện v2 kiểu ChatGPT / Gemini
    editing: bool = False
    edit_draft: str = ""
    thinking_open: bool = False
    sources_open: bool = False
    _live_md_el: Any = field(default=None, repr=False, compare=False)

    @property
    def pending(self) -> bool:
        return self.response is None and self.error is None and not self.streaming and not self.stream_text


def answer_markdown(answer: str) -> str:
    """Mã [chunk_id] thành `code` (tránh markdown hiểu dấu _ là in nghiêng); nhãn chưa có căn cứ in đậm."""
    text = _ID_RE.sub(r"`[\1]`", answer or "")
    return text.replace(NO_BASIS, f"**⚠ {NO_BASIS}**")


def format_turn_for_copy(turn: Turn) -> str:
    """Định dạng nội dung câu trả lời kèm danh sách căn cứ để sao chép."""
    if turn.response is None:
        return turn.question
    lines = [
        f"Câu hỏi: {turn.question}",
        "",
        f"Trả lời:\n{turn.response.answer}",
    ]
    if turn.response.citations:
        lines.append("\nCăn cứ pháp lý:")
        for c in turn.response.citations:
            lines.append(f"- {citation_label(c)} [{c.chunk_id}]: {c.content}")
    return "\n".join(lines)


def _render_user_message(
    turn: Turn,
    *,
    busy: bool,
    on_edit_submit: Callable[[Turn, str], Awaitable[None]] | None,
    on_refresh: Callable[[], None] | None,
) -> None:
    """Bong bóng câu hỏi bo tròn nhẹ nhàng bên phải kiểu ChatGPT kèm nút Sửa nhanh / Sao chép khi rê chuột."""
    with ui.element("div").classes("user-turn-wrap"):
        if turn.editing and on_edit_submit is not None:
            with ui.element("div").classes("user-edit-box"):
                edit_inp = (
                    ui.textarea(value=turn.edit_draft or turn.question)
                    .props(f"autogrow borderless autofocus maxlength={MAX_QUESTION}")
                    .classes("w-full text-sm")
                )

                def _cancel() -> None:
                    turn.editing = False
                    if on_refresh:
                        on_refresh()

                async def _submit_edit() -> None:
                    new_q = (edit_inp.value or "").strip()
                    if not new_q:
                        return
                    turn.editing = False
                    await on_edit_submit(turn, new_q)

                with ui.row().classes("w-full justify-end gap-2 pt-2"):
                    ui.button("Hủy", on_click=_cancel).props("flat dense no-caps size=sm")
                    ui.button("Gửi lại", icon="send", on_click=_submit_edit).props(
                        "unelevated dense no-caps size=sm color=primary"
                    ).classes("px-3 rounded-full")
            return

        with ui.element("div").classes("user-pill"):
            ui.label(turn.question).classes("whitespace-pre-line")
            if turn.event_date_override:
                ui.label(f"📅 Mốc sự việc: {turn.event_date_override}").classes("text-[11px] opacity-65 mt-1")

        with ui.row().classes("items-center gap-0.5 user-turn-actions pr-1"):
            ui.button(
                icon="content_copy",
                on_click=lambda q=turn.question: copy_text(q, "Đã sao chép câu hỏi"),
            ).props('flat round dense size=xs color=grey-6 title="Sao chép câu hỏi"')
            if on_edit_submit is not None and not busy:
                def _start_edit(t: Turn = turn) -> None:
                    t.editing = True
                    t.edit_draft = t.question
                    if on_refresh:
                        on_refresh()

                ui.button(icon="edit", on_click=_start_edit).props(
                    'flat round dense size=xs color=grey-6 title="Sửa câu hỏi"'
                )


def _render_thinking_pill(
    turn: Turn,
    resp: AskResponse | None,
    elapsed_source: object,
    on_refresh: Callable[[], None] | None,
) -> None:
    """Pill thu gọn quá trình suy luận giống ChatGPT o1 / Gemini Thinking."""
    if turn.pending or (turn.streaming and resp is None):
        node_label = NODE_LABELS.get(turn.active_node or "route", "Đang suy luận")
        with ui.element("div").classes("thinking-pill agent-pulse").on(
            "click",
            lambda: (setattr(turn, "thinking_open", not turn.thinking_open), on_refresh() if on_refresh else None),
        ):
            ui.spinner(size="14px", color="primary")
            ui.label(f"{node_label}…")
            ui.label().bind_text_from(elapsed_source, "elapsed", backward=lambda s: f"· {s:.1f}s").classes(
                "font-mono opacity-75"
            )
            ui.icon("expand_more" if not turn.thinking_open else "expand_less", size="16px").classes("opacity-70")
        if turn.thinking_open:
            with ui.element("div").classes("thinking-drawer"):
                live_pipeline_stepper(turn.live_steps, turn.active_node, elapsed_source)
        return

    if resp is None:
        return

    is_cached = turn.cache_hit or resp.cache_hit
    step_count = len(resp.trace)
    sec = (resp.latency_ms / 1000.0) if (is_cached and resp.latency_ms is not None) else (resp.total_ms / 1000.0)
    if is_cached:
        summary_txt = f"Phản hồi tức thì từ Cache · {sec:.1f}s"
        lead_icon = "bolt"
    elif turn.verified_badge and not resp.refused:
        summary_txt = f"Đã suy luận & kiểm chứng ({step_count} bước · {sec:.1f}s)"
        lead_icon = "verified"
    else:
        summary_txt = f"Quá trình suy luận ({step_count} bước · {sec:.1f}s)"
        lead_icon = "psychology"

    def _toggle_thinking(t: Turn = turn) -> None:
        t.thinking_open = not t.thinking_open
        if on_refresh:
            on_refresh()

    with ui.element("div").classes("thinking-pill").on("click", _toggle_thinking):
        ui.icon(lead_icon, size="15px", color="positive" if lead_icon == "verified" else "primary")
        ui.label(summary_txt)
        ui.icon("expand_more" if not turn.thinking_open else "expand_less", size="16px").classes("opacity-70")

    if turn.thinking_open and resp.trace:
        with ui.element("div").classes("thinking-drawer"):
            agent_timeline(resp)


def render_turn(
    turn: Turn,
    on_open: Callable[[CitationItem], Awaitable[None]],
    elapsed_source: object,
    on_retry: Callable[[Turn], Awaitable[None]] | None = None,
    on_feedback: Callable[[Turn, str], None] | None = None,
    on_edit: Callable[[Turn, str], Awaitable[None]] | None = None,
    on_refresh: Callable[[], None] | None = None,
) -> None:
    turn._live_md_el = None
    busy = bool(getattr(elapsed_source, "busy", False))

    with ui.column().classes("w-full gap-4 turn-animate"):
        # 1. Lượt hỏi của người dùng (User Pill + Quick Edit)
        _render_user_message(turn, busy=busy, on_edit_submit=on_edit, on_refresh=on_refresh)

        # 2. Lượt trả lời của Trợ lý AI (Borderless Canvas chuẩn ChatGPT / Gemini)
        with ui.element("div").classes("ai-turn-row"):
            with ui.element("div").classes("ai-avatar"):
                ui.icon("balance", size="16px")

            with ui.element("div").classes("ai-content-col"):
                # 2a. Trạng thái lỗi
                if turn.error is not None:
                    with ui.element("div").classes(
                        "w-full rounded-2xl bg-red-500/10 border border-red-500/30 p-3.5 text-sm"
                    ):
                        with ui.row().classes("items-start gap-2.5 w-full no-wrap"):
                            ui.icon("error_outline", color="negative", size="sm").classes("mt-0.5")
                            with ui.column().classes("gap-1 grow"):
                                ui.label("Không thể hoàn tất yêu cầu").classes("font-semibold text-red-600")
                                ui.label(turn.error).classes("text-sm opacity-90")
                                if turn.error_hint:
                                    ui.label(turn.error_hint).classes("text-xs opacity-75")
                        if on_retry is not None:
                            with ui.row().classes("mt-2 justify-end"):
                                ui.button(
                                    "Thử lại",
                                    icon="refresh",
                                    on_click=lambda t=turn: on_retry(t),
                                ).props("unelevated dense no-caps color=negative size=sm").classes("px-3 rounded-full")
                    return

                # 2b. Pill quá trình suy luận thu gọn (Live hoặc Hoàn tất)
                _render_thinking_pill(turn, turn.response, elapsed_source, on_refresh)

                if turn.pending:
                    return

                if turn.streaming and turn.response is None:
                    turn._live_md_el = ui.markdown(answer_markdown(turn.stream_text)).classes(
                        "answer-text streaming-cursor w-full"
                    )
                    return

                resp = turn.response
                if resp is None:
                    return

                # 2c. Nội dung câu trả lời (hoặc thông báo từ chối)
                if resp.refused:
                    with ui.element("div").classes(
                        "w-full rounded-2xl bg-amber-500/10 border border-amber-500/30 p-3.5"
                    ):
                        with ui.row().classes("items-start gap-2.5"):
                            ui.icon("info_outline", color="warning", size="sm").classes("mt-0.5")
                            with ui.column().classes("gap-1"):
                                ui.label(resp.answer).classes("text-sm font-medium")
                                if resp.refuse_reason:
                                    ui.label(
                                        f"Chi tiết: {REASONS.get(resp.refuse_reason, resp.refuse_reason)}"
                                    ).classes("text-xs opacity-75")
                else:
                    ui.markdown(answer_markdown(resp.answer)).classes("answer-text w-full")
                    if resp.status == "partial":
                        with ui.row().classes(
                            "items-center gap-2 rounded-xl bg-amber-500/10 border border-amber-500/30 px-3 py-2 text-xs"
                        ):
                            ui.icon("warning_amber", color="warning", size="xs")
                            ui.label(
                                "Một số mệnh đề chưa được đoạn luật hỗ trợ đầy đủ sau kiểm chứng; hãy bấm xem nguyên văn Điều luật bên dưới."
                            )

                # Cảnh báo hiệu lực pháp lý (nếu có)
                for notice in resp.validity_notices:
                    if notice.notice:
                        with ui.row().classes(
                            "w-full items-start gap-2 rounded-xl bg-blue-500/10 border border-blue-500/25 px-3 py-2 text-xs"
                        ):
                            ui.icon("policy", color="primary", size="xs").classes("mt-0.5 shrink-0")
                            ui.label(notice.notice).classes("leading-relaxed")

                # 2d. Grounding Source Pills (bấm mở ngay Canvas Điều luật bên phải)
                if resp.citations:
                    with ui.row().classes("items-center gap-1.5 flex-wrap pt-0.5"):
                        for c in resp.citations:
                            with ui.element("button").classes("source-pill").on(
                                "click", lambda _, c=c: on_open(c)
                            ):
                                ui.icon("gavel", size="13px")
                                ui.label(citation_label(c))

                # 2e. Thanh hành động tối giản + Token & Thời gian (có tooltip Input/Output)
                with ui.row().classes("w-full items-center gap-1 pt-0.5 flex-wrap text-xs opacity-80"):
                    ui.button(
                        icon="content_copy",
                        on_click=lambda t=turn: copy_text(
                            format_turn_for_copy(t), "Đã sao chép câu trả lời và căn cứ pháp lý"
                        ),
                    ).props('flat round dense size=sm color=grey-6 title="Sao chép câu trả lời"')

                    if on_retry is not None:
                        ui.button(
                            icon="refresh",
                            on_click=lambda t=turn: on_retry(t),
                        ).props('flat round dense size=sm color=grey-6 title="Tạo lại câu trả lời"')

                    up_color = "positive" if turn.feedback == "up" else "grey-6"
                    down_color = "negative" if turn.feedback == "down" else "grey-6"
                    ui.button(
                        icon="thumb_up_off_alt" if turn.feedback != "up" else "thumb_up",
                        on_click=lambda t=turn: on_feedback(t, "up") if on_feedback else None,
                    ).props(f'flat round dense size=sm color={up_color} title="Hữu ích"')
                    ui.button(
                        icon="thumb_down_off_alt" if turn.feedback != "down" else "thumb_down",
                        on_click=lambda t=turn: on_feedback(t, "down") if on_feedback else None,
                    ).props(f'flat round dense size=sm color={down_color} title="Chưa chuẩn"')

                    if resp.citations or not resp.refused or resp.event_date:
                        def _toggle_sources(t: Turn = turn) -> None:
                            t.sources_open = not t.sources_open
                            if on_refresh:
                                on_refresh()

                        src_lbl = f"Chi tiết căn cứ ({len(resp.citations)})" if resp.citations else "Hiệu lực"
                        ui.button(
                            src_lbl,
                            icon="menu_book",
                            on_click=_toggle_sources,
                        ).props("flat dense no-caps size=sm color=grey-7").classes("px-2 rounded-full")

                    in_tok, out_tok, total_tok = resp.resolved_token_usage
                    display_ms = (
                        float(resp.latency_ms)
                        if resp.latency_ms is not None and resp.latency_ms >= 0
                        else float(resp.total_ms)
                    )
                    if total_tok > 0 or display_ms > 0 or resp.cache_hit:
                        lat_str = f"{display_ms / 1000:.1f}s"
                        tok_str = f"{total_tok:,} tokens"
                        tip_str = f"Input: {in_tok:,} tokens · Output: {out_tok:,} tokens"
                        ui.label("·").classes("opacity-40 mx-0.5")
                        meta_lbl = (
                            ui.label(f"{tok_str} · {lat_str}")
                            .classes("token-usage-meta text-xs opacity-65 cursor-help select-none font-mono")
                            .props(f'title="{tip_str}"')
                        )
                        meta_lbl.tooltip(tip_str).props('anchor="top left" self="bottom left" :offset="[0, 6]"')

                # 2f. Ngăn mở rộng Chi tiết Trích dẫn & Hiệu lực văn bản (chỉ hiện khi bấm "Chi tiết căn cứ")
                if turn.sources_open:
                    with ui.element("div").classes("sources-drawer w-full"):
                        if resp.citations:
                            ui.label(f"Trích đoạn căn cứ ({len(resp.citations)})").classes(
                                "text-xs font-bold uppercase tracking-wider opacity-70 mb-2"
                            )
                            citation_list(resp.citations, on_open)
                        if not resp.refused or resp.event_date:
                            ui.separator().classes("my-2.5")
                            ui.label(
                                "Hiệu lực văn bản"
                                + (f" · mốc {resp.event_date}" if resp.event_date else " · hiện hành")
                            ).classes("text-xs font-bold uppercase tracking-wider opacity-70 mb-1.5")
                            validity_card(resp)
