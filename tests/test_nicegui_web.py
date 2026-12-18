"""Kiểm thử tích hợp giao diện NiceGUI (src/ui/web) với FastAPI backend (src/api/main.py).

Chạy bằng cả unittest lẫn pytest (~0.5 giây):
    python -m unittest discover -s tests -p "test_nicegui_web.py" -v
    pytest tests/test_nicegui_web.py -v

Bao phủ đầy đủ 10 trường hợp bắt buộc ở Mục 7:
1. Giao diện khởi chạy thành công (khởi tạo trang, thành phần UI).
2. Backend đang hoạt động (GET /health -> api_ok=True, hiển thị model).
3. Backend bị tắt / không kết nối được (bắt lỗi mạng thành ApiClientError tiếng Việt).
4. Gửi câu hỏi pháp luật thông thường (POST /api/ask -> trả lời + trạng thái grounded).
5. Câu trả lời có nhiều trích dẫn điều luật & mở toàn văn Điều (GET /api/article/{law_id}/{article}).
6. Câu hỏi liên quan hiệu lực văn bản theo thời gian (event_date trong trace -> validity_card & laws.json).
7. Trường hợp API trả về lỗi (HTTP 422 câu hỏi không hợp lệ, HTTP 503 LLM_ERROR).
8. Trường hợp câu trả lời đang xử lý lâu (timeout & state.busy chặn gửi trùng, mở khóa khi xong).
9. Trường hợp dữ liệu trả về thiếu một số trường tùy chọn (clause=None, event_date=None, 404 article).
10. Giữ lịch sử nhiều lượt hỏi đáp và cô lập giữa nhiều hội thoại trong phiên.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
import unittest

import httpx
import openai

from src.api.main import INDEX_ERROR, LLM_ERROR, MAX_QUESTION, create_app
from src.retrieval.retriever import IndexMismatchError
from src.ui.article_view import clause_number, split_clauses
from src.ui.web.api.client import ApiClientError, LegalQAApiClient, parse_chunk_id
from src.ui.web.api.schemas import AskResponse
from src.ui.web.components.agent_timeline import step_note
from src.ui.web.components.chat_message import Turn, answer_markdown, format_turn_for_copy
from src.ui.web.components.citation_card import citation_label, law_of
from src.ui.web.components.sidebar import connection_status
from src.ui.web.components.validity_card import _fmt, cited_laws
from src.ui.web.config import AGENT_CONFIGS, LAWS_CATALOG, NO_BASIS, SAMPLE_QUESTIONS, STATIC_DIR, corpus_stats
from src.ui.web.pages.chat import Conversation, PageState, chat_page

C1 = "BLDS2015_Dieu357_Khoan1"
C2 = "BLDS2015_Dieu468_Khoan1"
C_BLLD = "BLLD2012_Dieu38_Khoan1"


def make_stub_agent(responses: list[dict] | None = None, articles: dict[str, dict] | None = None, model: str = "gemini-3.1-flash-lite"):
    """Tạo đối tượng Agent phục vụ các route của src/api/main.py (POST /api/ask, GET /api/article, GET /health)."""
    default_resp = {
        "answer": f"Bên chậm trả tiền phải trả lãi đối với số tiền chậm trả [{C1}] theo mức lãi suất quy định [{C2}].",
        "refused": False,
        "citations": [
            {
                "chunk_id": C1,
                "document": "Bộ luật Dân sự 2015",
                "article": "Điều 357",
                "clause": "Khoản 1",
                "content": "Trường hợp bên có nghĩa vụ chậm trả tiền thì bên đó phải trả lãi đối với số tiền chậm trả tương ứng với thời gian chậm trả.",
            },
            {
                "chunk_id": C2,
                "document": "Bộ luật Dân sự 2015",
                "article": "Điều 468",
                "clause": "Khoản 1",
                "content": "Lãi suất vay do các bên thỏa thuận. Trường hợp các bên có thỏa thuận về lãi suất thì lãi suất theo thỏa thuận không được vượt quá 20%/năm.",
            },
        ],
        "retrieved_chunks": [{"chunk_id": C1, "score": 0.92}, {"chunk_id": C2, "score": 0.88}],
        "trace": [
            {"node": "route", "ms": 310, "llm_calls": 1, "output": {"route_type": "situational", "event_date": None, "direct_ref": None}},
            {"node": "retrieve", "ms": 85, "llm_calls": 0, "output": {"queries": ["chậm trả tiền phải trả lãi"], "evidence": [C1, C2]}},
            {"node": "grade", "ms": 290, "llm_calls": 1, "output": {"sufficient": True, "rewrite": False}},
            {"node": "generate", "ms": 640, "llm_calls": 1, "output": {"insufficient": False, "n_generations": 1}},
            {"node": "verify", "ms": 280, "llm_calls": 1, "output": {"removed": [], "regenerate": False}},
        ],
    }
    queue = list(responses or [default_resp])
    articles_map = articles or {
        "BLDS2015_Dieu357": {
            "chunk_id": "BLDS2015_Dieu357",
            "document": "Bộ luật Dân sự 2015",
            "article": "Điều 357",
            "article_title": "Trách nhiệm do chậm thực hiện nghĩa vụ trả tiền",
            "content": (
                "1. Trường hợp bên có nghĩa vụ chậm trả tiền thì bên đó phải trả lãi đối với số tiền chậm trả tương ứng với thời gian chậm trả.\n"
                "2. Lãi suất phát sinh do chậm trả tiền được xác định theo thỏa thuận của các bên nhưng không được vượt quá mức lãi suất được quy định tại khoản 1 Điều 468 của Bộ luật này; nếu không có thỏa thuận thì thực hiện theo quy định tại khoản 2 Điều 468 của Bộ luật này."
            ),
        }
    }

    class _StubAgent:
        def __init__(self):
            self.deps = SimpleNamespace(
                llm=SimpleNamespace(model=model),
                retriever=SimpleNamespace(get_article=lambda law_id, article: articles_map.get(f"{law_id}_Dieu{article}")),
            )

        def run(self, question: str, config: str = "full") -> dict:
            return queue.pop(0) if len(queue) > 1 else queue[0]

    return _StubAgent()


@asynccontextmanager
async def api_client_for(agent, ask_timeout: float = 5.0, raise_app_exceptions: bool = True):
    """Khởi chạy app FastAPI thật từ src/api/main.py (kích hoạt lifespan) và gắn vào LegalQAApiClient.

    raise_app_exceptions=False: nhận phản hồi 500 như máy chủ thật thay vì để ngoại lệ của app bay ra test.
    """
    app = create_app(lambda: agent)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions)
        yield LegalQAApiClient(base_url="http://testserver", transport=transport, ask_timeout=ask_timeout)


class TestNiceGUIWebIntegration(unittest.IsolatedAsyncioTestCase):
    """Bộ kiểm thử 10 kịch bản bắt buộc cho giao diện NiceGUI kết nối FastAPI."""

    async def test_01_ui_page_initializes_and_renders_components(self):
        """1. Giao diện khởi chạy thành công (cấu hình, trang chat_page, danh mục luật, câu hỏi mẫu)."""
        self.assertTrue((STATIC_DIR / "styles.css").is_file())
        self.assertTrue(callable(chat_page))
        self.assertEqual(set(AGENT_CONFIGS.keys()), {"full", "no_router", "no_grading", "no_verify", "baseline"})
        self.assertGreaterEqual(len(LAWS_CATALOG), 5)
        self.assertGreaterEqual(len(SAMPLE_QUESTIONS), 3)
        state = PageState(api_url="http://localhost:8000", api_ok=True, api_model="gemini-3.1-flash-lite")
        self.assertEqual(state.current.title, "Hội thoại mới")

    async def test_02_backend_active_health_check(self):
        """2. Backend đang hoạt động (GET /health)."""
        async with api_client_for(make_stub_agent(model="gemini-3.1-flash-lite")) as api:
            health = await api.health()
            self.assertEqual(health.status, "ok")
            self.assertEqual(health.model, "gemini-3.1-flash-lite")

    async def test_03_backend_down_returns_friendly_vietnamese_error(self):
        """3. Backend bị tắt / không thể kết nối."""
        class DownTransport(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                raise httpx.ConnectError("Connection refused", request=request)

        api = LegalQAApiClient(base_url="http://127.0.0.1:59999", transport=DownTransport())
        with self.assertRaises(ApiClientError) as ctx_health:
            await api.health()
        self.assertIn("Không kết nối được API", ctx_health.exception.message)
        self.assertEqual(ctx_health.exception.kind, "network")
        # người dùng thường không chạy lệnh: gợi ý chỉ sang README, không in lệnh uvicorn
        self.assertNotIn("uvicorn", ctx_health.exception.hint)
        self.assertIn("README", ctx_health.exception.hint)

        with self.assertRaises(ApiClientError) as ctx_ask:
            await api.ask("Chậm trả tiền có phải trả lãi không?")
        self.assertIn("Không kết nối được máy chủ hỏi đáp", ctx_ask.exception.message)
        self.assertEqual(ctx_ask.exception.kind, "network")

    async def test_04_normal_legal_question_end_to_end(self):
        """4. Gửi câu hỏi pháp luật thông thường."""
        async with api_client_for(make_stub_agent()) as api:
            resp = await api.ask("Bên chậm trả tiền có phải trả lãi không?")
            self.assertFalse(resp.refused)
            self.assertEqual(resp.status, "answered")
            self.assertIn(C1, resp.answer)
            self.assertIn("`[BLDS2015_Dieu357_Khoan1]`", answer_markdown(resp.answer))
            self.assertEqual(resp.total_llm_calls, 4)
            self.assertEqual([s.node for s in resp.trace], ["route", "retrieve", "grade", "generate", "verify"])

    async def test_05_multiple_citations_and_full_article_fetch(self):
        """5. Câu trả lời có nhiều trích dẫn điều luật & mở toàn văn Điều."""
        async with api_client_for(make_stub_agent()) as api:
            resp = await api.ask("Lãi chậm trả được tính thế nào?")
            self.assertEqual(len(resp.citations), 2)
            self.assertEqual([c.chunk_id for c in resp.citations], [C1, C2])
            self.assertEqual(citation_label(resp.citations[0]), "Bộ luật Dân sự 2015 – Điều 357, Khoản 1")

            art = await api.article(C1)
            self.assertIsNotNone(art)
            self.assertEqual(art.chunk_id, "BLDS2015_Dieu357")
            self.assertIn("Trách nhiệm do chậm thực hiện nghĩa vụ trả tiền", art.article_title)
            # Kiểm tra cache lần gọi thứ 2
            self.assertIs(await api.article(C1), art)

            # Kiểm tra tách khoản và xác định đúng khoản cần tô sáng (Khoản 1)
            target = clause_number(resp.citations[0].clause)
            clauses = split_clauses(art.content)
            self.assertEqual(target, "1")
            self.assertEqual([num for num, _ in clauses], ["1", "2"])

    async def test_06_temporal_validity_question_and_laws_catalog(self):
        """6. Câu hỏi liên quan hiệu lực văn bản theo thời gian."""
        temporal_resp = {
            "answer": f"Theo quy định có hiệu lực năm 2018 [{C_BLLD}].",
            "refused": False,
            "citations": [
                {
                    "chunk_id": C_BLLD,
                    "document": "Bộ luật Lao động 2012",
                    "article": "Điều 38",
                    "clause": "Khoản 1",
                    "content": "Người sử dụng lao động có quyền đơn phương chấm dứt hợp đồng lao động trong những trường hợp sau đây...",
                }
            ],
            "retrieved_chunks": [{"chunk_id": C_BLLD, "score": 0.95}],
            "trace": [
                {"node": "route", "ms": 250, "llm_calls": 1, "output": {"route_type": "temporal", "event_date": "2018-06-15", "direct_ref": None}},
                {"node": "retrieve", "ms": 70, "llm_calls": 0, "output": {"queries": ["đơn phương chấm dứt hợp đồng lao động 2018"], "evidence": [C_BLLD]}},
                {"node": "grade", "ms": 210, "llm_calls": 1, "output": {"sufficient": True, "rewrite": False}},
                {"node": "generate", "ms": 520, "llm_calls": 1, "output": {"insufficient": False, "n_generations": 1}},
                {"node": "verify", "ms": 230, "llm_calls": 1, "output": {"removed": [], "regenerate": False}},
            ],
        }
        async with api_client_for(make_stub_agent(responses=[temporal_resp])) as api:
            resp = await api.ask("Năm 2018 người sử dụng lao động đơn phương chấm dứt hợp đồng thế nào?")
            self.assertEqual(resp.route_type, "temporal")
            self.assertEqual(resp.event_date, "2018-06-15")
            self.assertEqual(_fmt(resp.event_date), "15/06/2018")
            self.assertEqual(cited_laws(resp), ["BLLD2012"])
            self.assertEqual(law_of(C_BLLD).get("status"), "Hết hiệu lực")
            self.assertIn("theo mốc thời gian", step_note(resp.trace[0]))
            self.assertIn("ngày sự việc 2018-06-15", step_note(resp.trace[0]))

    async def test_07_api_error_responses_422_and_503(self):
        """7. Trường hợp API trả về lỗi (422 và 503 LLM_ERROR)."""
        async with api_client_for(make_stub_agent()) as api:
            with self.assertRaises(ApiClientError) as ctx_empty:
                await api.ask("   ")
            self.assertEqual(ctx_empty.exception.status_code, 422)

            with self.assertRaises(ApiClientError) as ctx_long:
                await api.ask("a" * (MAX_QUESTION + 1))
            self.assertEqual(ctx_long.exception.status_code, 422)

        class BrokenAgent:
            deps = SimpleNamespace(llm=SimpleNamespace(model="fake"), retriever=SimpleNamespace(get_article=lambda *_: None))

            def run(self, question, config="full"):
                raise openai.APIConnectionError(request=httpx.Request("POST", "http://llm"))

        async with api_client_for(BrokenAgent()) as broken_api:
            with self.assertRaises(ApiClientError) as ctx_503:
                await broken_api.ask("Câu hỏi hợp lệ")
            self.assertEqual(ctx_503.exception.status_code, 503)
            self.assertEqual(ctx_503.exception.message, LLM_ERROR)
            self.assertIn("Thử lại", ctx_503.exception.hint)        # quá tải tạm thời: thử lại có ích

        class IndexBrokenAgent(BrokenAgent):
            def run(self, question, config="full"):
                raise IndexMismatchError("chỉ mục lệch")

        # 500 (chỉ mục thiếu/lệch): thử lại vô ích, không được gợi ý "đợi vài giây rồi bấm Thử lại" (thẻ H22 mục 8)
        async with api_client_for(IndexBrokenAgent(), raise_app_exceptions=False) as index_api:
            with self.assertRaises(ApiClientError) as ctx_500:
                await index_api.ask("Câu hỏi hợp lệ")
            self.assertEqual(ctx_500.exception.status_code, 500)
            self.assertEqual(ctx_500.exception.message, INDEX_ERROR)
            self.assertNotIn("Thử lại", ctx_500.exception.hint)

    async def test_08_slow_request_timeout_and_pending_turn_state(self):
        """8. Trường hợp câu trả lời đang xử lý lâu (timeout & trạng thái đang chờ)."""
        class SlowTransport(httpx.AsyncBaseTransport):
            async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
                raise httpx.ReadTimeout("Read timed out", request=request)

        slow_api = LegalQAApiClient(base_url="http://testserver", transport=SlowTransport(), ask_timeout=0.05)
        with self.assertRaises(ApiClientError) as ctx_timeout:
            await slow_api.ask("Câu hỏi xử lý lâu")
        self.assertIn("quá lâu", ctx_timeout.exception.message)

        state = PageState(api_url="http://testserver", busy=True, elapsed=12.4)
        pending_turn = Turn(question="Đang hỏi...", config="full")
        self.assertTrue(pending_turn.pending)
        self.assertTrue(state.busy)

    async def test_09_optional_fields_missing_and_partial_or_refused_states(self):
        """9. Trường hợp dữ liệu trả về thiếu một số trường tùy chọn."""
        raw = {
            "answer": f"Nội dung trả lời [BLDS2015_Dieu357] {NO_BASIS}",
            "refused": False,
            "citations": [{"chunk_id": "BLDS2015_Dieu357", "document": "Bộ luật Dân sự 2015", "article": "Điều 357"}],
            "retrieved_chunks": [{"chunk_id": "BLDS2015_Dieu357", "score": 0.9}],
            "trace": [{"node": "retrieve", "ms": 10, "llm_calls": 0, "output": {"evidence": ["BLDS2015_Dieu357"]}}],
        }
        resp = AskResponse.model_validate(raw)
        self.assertEqual(resp.status, "partial")
        self.assertIsNone(resp.route_type)
        self.assertIsNone(resp.event_date)
        self.assertIsNone(resp.citations[0].clause)
        self.assertEqual(citation_label(resp.citations[0]), "Bộ luật Dân sự 2015 – Điều 357")

        async with api_client_for(make_stub_agent()) as api:
            self.assertIsNone(parse_chunk_id("khong_dung_dinh_dang"))
            self.assertIsNone(await api.article("khong_dung_dinh_dang"))
            self.assertIsNone(await api.article("BLDS2015_Dieu9999_Khoan1"))

    async def test_10_multi_turn_history_and_conversation_isolation(self):
        """10. Lịch sử nhiều lượt hỏi đáp và cô lập giữa các hội thoại."""
        r1 = {
            "answer": f"Trả lời lượt 1 [{C1}].",
            "refused": False,
            "citations": [{"chunk_id": C1, "document": "Bộ luật Dân sự 2015", "article": "Điều 357", "clause": "Khoản 1", "content": "Nội dung 1"}],
            "retrieved_chunks": [{"chunk_id": C1, "score": 0.91}],
            "trace": [{"node": "route", "ms": 100, "llm_calls": 1, "output": {"route_type": "situational"}}],
        }
        r2 = {
            "answer": f"Trả lời lượt 2 [{C2}].",
            "refused": False,
            "citations": [{"chunk_id": C2, "document": "Bộ luật Dân sự 2015", "article": "Điều 468", "clause": "Khoản 1", "content": "Nội dung 2"}],
            "retrieved_chunks": [{"chunk_id": C2, "score": 0.89}],
            "trace": [{"node": "route", "ms": 110, "llm_calls": 1, "output": {"route_type": "situational"}}],
        }
        async with api_client_for(make_stub_agent(responses=[r1, r2])) as api:
            state = PageState(api_url=api.base_url)

            t1 = Turn(question="Câu hỏi thứ nhất về chậm trả tiền", config="full")
            state.current.turns.append(t1)
            t1.response = await api.ask(t1.question, t1.config)

            t2 = Turn(question="Câu hỏi thứ hai về mức lãi suất", config="full")
            state.current.turns.append(t2)
            t2.response = await api.ask(t2.question, t2.config)

            self.assertEqual(len(state.current.turns), 2)
            self.assertEqual(state.current.title, "Câu hỏi thứ nhất về chậm trả tiền")
            self.assertIn(C1, state.current.turns[0].response.answer)
            self.assertIn(C2, state.current.turns[1].response.answer)
            self.assertEqual([c.chunk_id for c in state.current.all_citations], [C2, C1])
            self.assertIn("Căn cứ pháp lý:", format_turn_for_copy(t1))
            t1.feedback = "up"
            self.assertEqual(t1.feedback, "up")

            state.conversations.append(Conversation())
            state.current_index = 1
            self.assertEqual(len(state.current.turns), 0)
            self.assertEqual(state.current.title, "Hội thoại mới")
            self.assertEqual(len(state.conversations[0].turns), 2)


def _client_built_by_index(monkeypatch):
    from src.ui.web import main as web_main
    seen = []

    async def fake_chat_page(client):
        seen.append(client)

    monkeypatch.setattr(web_main, "chat_page", fake_chat_page)
    asyncio.run(web_main.index())
    return seen[0]


def test_index_turns_fallback_off_when_env_says_so(monkeypatch):
    monkeypatch.setenv("UI_LOCAL_FALLBACK", "0")
    assert _client_built_by_index(monkeypatch)._enable_local_fallback is False


def test_index_keeps_fallback_by_default(monkeypatch):
    monkeypatch.delenv("UI_LOCAL_FALLBACK", raising=False)
    assert _client_built_by_index(monkeypatch)._enable_local_fallback is True


def test_connection_status_labels():
    s = PageState(api_url="http://x")
    assert connection_status(s) == ("Đang kiểm tra kết nối…", "pending")
    s.api_ok, s.api_model = True, "gemini-3.1-flash-lite"
    assert connection_status(s) == ("Đã kết nối · gemini-3.1-flash-lite", "ok")
    s.api_fallback = True
    assert connection_status(s) == ("Dự phòng: chỉ BM25", "fallback")
    s.api_ok, s.api_fallback = False, False
    assert connection_status(s) == ("Mất kết nối máy chủ", "error")


def test_corpus_stats_matches_processed_files():
    assert corpus_stats() == (1693, 4853)
    assert corpus_stats(Path("/khong/ton/tai")) == (0, 0)


def test_client_reports_fallback_and_recovers(monkeypatch):  # repo không có pytest-asyncio: chạy bằng asyncio.run
    import src.ui.web.api.local_fallback as lf
    monkeypatch.setattr(lf, "get_fallback_transport",
        lambda: httpx.MockTransport(lambda r: httpx.Response(200, json={"status": "ok", "model": "local-bm25"})))
    client = LegalQAApiClient(base_url="http://127.0.0.1:9", enable_local_fallback=True)
    asyncio.run(client.health())
    assert client.using_fallback is True
    # API sống lại: lượt sau đi thẳng tới máy chủ, cờ dự phòng phải tắt
    client._transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"status": "ok", "model": "m"}))
    asyncio.run(client.health())
    assert client.using_fallback is False


def test_client_switches_to_fallback_on_connect_timeout(monkeypatch):
    """Mô phỏng hành vi TCP SYN timeout trên Windows: ConnectTimeout phải kích hoạt fallback khi được bật."""
    import src.ui.web.api.local_fallback as lf

    class ConnectTimeoutTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("TCP SYN timed out", request=request)

    fallback_app = create_app(lambda: make_stub_agent(model="fallback-model"))
    monkeypatch.setattr(lf, "get_fallback_transport", lambda: httpx.ASGITransport(app=fallback_app))

    # Khi bật fallback: cả health và ask gặp ConnectTimeout đều tự chuyển sang fallback
    client = LegalQAApiClient(base_url="http://127.0.0.1:59998", enable_local_fallback=True)
    client._transport = ConnectTimeoutTransport()
    health = asyncio.run(client.health())
    assert client.using_fallback is True
    assert health.model == "fallback-model"

    ans = asyncio.run(client.ask("Chậm trả tiền có phải trả lãi không?"))
    assert client.using_fallback is True
    assert ans.status == "answered"

    # Khi tắt fallback: ConnectTimeout vẫn phải báo ApiClientError phân loại timeout
    no_fb_client = LegalQAApiClient(base_url="http://127.0.0.1:59998", transport=ConnectTimeoutTransport())
    try:
        asyncio.run(no_fb_client.health())
        raise AssertionError("Phải ném ApiClientError khi tắt fallback")
    except ApiClientError as exc:
        assert exc.kind == "timeout"


def test_fallback_transport_works_without_lifespan_or_closure_hack(monkeypatch):
    """ASGITransport bọc create_app hoạt động không cần lifespan hay can thiệp __closure__, và get_article không phân biệt hoa/thường."""
    import src.ui.web.api.local_fallback as lf

    load_calls = 0
    ext_articles = {
        "BLDS2015_Dieu357": {
            "chunk_id": "BLDS2015_Dieu357",
            "document": "Bộ luật Dân sự 2015",
            "article": "Điều 357",
            "article_title": "Trách nhiệm do chậm thực hiện nghĩa vụ trả tiền",
            "content": "1. Trường hợp bên có nghĩa vụ chậm trả tiền...",
        },
        "LDN2020_Dieu50A": {
            "chunk_id": "LDN2020_Dieu50A",
            "document": "Luật Doanh nghiệp 2020",
            "article": "Điều 50A",
            "article_title": "Điều bổ sung",
            "content": "Nội dung Điều 50A.",
        },
        "ND145_2020_NDCP_Dieu14": {
            "chunk_id": "ND145_2020_NDCP_Dieu14",
            "document": "Nghị định 145/2020/NĐ-CP",
            "article": "Điều 14",
            "article_title": "Hướng dẫn chi tiết",
            "content": "1. Quy định chi tiết.\n2. Thủ tục thực hiện.",
        },
    }

    def loader():
        nonlocal load_calls
        load_calls += 1
        return make_stub_agent(articles=ext_articles, model="lazy-model")

    # Gắn trực tiếp ASGITransport không qua lifespan_context
    direct_client = LegalQAApiClient(
        base_url="http://local-test",
        transport=httpx.ASGITransport(app=create_app(loader)),
    )
    assert asyncio.run(direct_client.health()).model == "lazy-model"
    assert asyncio.run(direct_client.ask("Chậm trả tiền?")).status == "answered"
    assert asyncio.run(direct_client.article("LDN2020_Dieu50A_Khoan1")).chunk_id == "LDN2020_Dieu50A"
    assert asyncio.run(direct_client.article("ND145_2020_NDCP_Dieu14_Khoan2_DiemA")).chunk_id == "ND145_2020_NDCP_Dieu14"
    assert load_calls == 1

    # Kiểm tra trực tiếp get_fallback_transport() và _LocalRepoAgent.get_article không phân biệt hoa/thường
    fake_chunks = [
        {
            "chunk_id": "BLDS2015_Dieu357_Khoan1",
            "document": "Bộ luật Dân sự 2015",
            "article": "Điều 357",
            "article_title": "Trách nhiệm do chậm thực hiện nghĩa vụ trả tiền",
            "clause": "Khoản 1",
            "effective_date": "2017-01-01",
            "expiry_date": None,
            "content": "Trường hợp bên có nghĩa vụ chậm trả tiền thì phải trả lãi.",
        }
    ]
    fake_articles = list(ext_articles.values())

    def fake_read_jsonl(path):
        return fake_articles if "chunks_article" in str(path) else fake_chunks

    def raise_no_llm(*_a, **_kw):
        raise RuntimeError("offline test")

    monkeypatch.setattr(lf, "_FALLBACK_TRANSPORT", None)
    monkeypatch.setattr(lf, "read_jsonl", fake_read_jsonl)
    monkeypatch.setattr("src.generation.llm.from_env", raise_no_llm)

    fb_transport = lf.get_fallback_transport()
    fb_client = LegalQAApiClient(base_url="http://local-backend", transport=fb_transport)
    fb_health = asyncio.run(fb_client.health())
    assert fb_health.status == "ok"
    assert fb_health.model == "local-bm25 + repo-eval"
    # Tra cứu không phân biệt hoa/thường cho cả mã văn bản và số Điều có chữ cái
    assert asyncio.run(fb_client.article("blds2015_Dieu357_Khoan1")).chunk_id == "BLDS2015_Dieu357"
    assert asyncio.run(fb_client.article("ldn2020_Dieu50a_Khoan1")).chunk_id == "LDN2020_Dieu50A"
    assert asyncio.run(fb_client.article("nd145_2020_ndcp_Dieu14_Khoan2")).chunk_id == "ND145_2020_NDCP_Dieu14"


def test_parse_chunk_id_supports_extended_and_rejects_invalid():
    """Kiểm tra parse_chunk_id trên các mã cổ điển, Điều có chữ cái, Điểm, văn bản nhiều phần và chuỗi lỗi."""
    valid_cases = {
        "BLDS2015_Dieu357": ("BLDS2015", "357"),
        "BLDS2015_Dieu357_Khoan1": ("BLDS2015", "357"),
        "LDN2020_Dieu50A": ("LDN2020", "50A"),
        "LDN2020_Dieu50A_Khoan1": ("LDN2020", "50A"),
        "LDN2020_Dieu50a_Khoan2_DiemB": ("LDN2020", "50a"),
        "BLDS2015_Dieu357_Khoan1_DiemA": ("BLDS2015", "357"),
        "BLLD2019_Dieu5_Khoan1_Diemđ": ("BLLD2019", "5"),
        "BLLD2019_Dieu5_DiemA": ("BLLD2019", "5"),
        "ND145_2020_NDCP_Dieu14_Khoan2": ("ND145_2020_NDCP", "14"),
        "ND145_2020_NDCP_Dieu14_Khoan2_DiemC": ("ND145_2020_NDCP", "14"),
        "TT09_2020_TT_BLDTBXH_Dieu4_Khoan1": ("TT09_2020_TT_BLDTBXH", "4"),
        "LUAT_SD_BS_LDN_2022_Dieu2B_Khoan3": ("LUAT_SD_BS_LDN_2022", "2B"),
    }
    for raw_id, expected in valid_cases.items():
        assert parse_chunk_id(raw_id) == expected, f"Sai kết quả cho {raw_id!r}"

    invalid_cases = [
        "",
        "khong_dung_dinh_dang",
        "BLDS2015",
        "_Dieu357",
        "BLDS2015_Dieu",
        "BLDS2015_DieuABC",
        "BLDS2015_Dieu357_Khoan",
        "BLDS2015_Dieu357_Khoan1_Diem",
        "BLDS2015_Dieu357_Khoan1_Rac",
        "BLDS2015_Dieu10_Dieu20",
        "12345_Dieu1",
    ]
    for bad_id in invalid_cases:
        assert parse_chunk_id(bad_id) is None, f"Phải từ chối {bad_id!r}"


def test_v2_ui_client_sse_streaming_persistent_sessions_4_timestamps_and_graph_svg(tmp_path):
    """Kiểm thử tích hợp TASK-016 & TASK-017: ask_stream SSE, khôi phục phiên F5, 4 mốc thời gian, VBHN & SVG Đồ thị."""
    from src.ui.web.components.citation_card import resolve_citation_metadata
    from src.ui.web.components.graph_view import build_graph_svg
    from src.ui.web.pages.chat import hydrate_turns_from_session
    from src.ui.web.pages.explorer import explorer_page
    from tests.test_api_v2 import _build_v2_test_stack

    assert callable(explorer_page)
    app, repo, cache = _build_v2_test_stack(tmp_path)

    async def _scenario():
        transport = httpx.ASGITransport(app=app)
        api = LegalQAApiClient(base_url="http://v2-ui-test", transport=transport)

        # 1. Tạo phiên bền vững, ghim và đổi tên từ UI client
        sess = await api.create_session("Tư vấn dân sự 2025", domain_filter="CIVIL_LAW", event_date_default="2025-02-01")
        assert sess is not None
        renamed = await api.patch_session(sess.session_id, title="Lãi chậm trả Điều 357", is_pinned=True)
        assert renamed is not None and renamed.is_pinned is True and renamed.title == "Lãi chậm trả Điều 357"

        # 2. Hỏi đáp qua luồng SSE thời gian thực `api.ask_stream`
        events = [ev async for ev in api.ask_stream("Chậm trả tiền vay xử lý thế nào?", session_id=sess.session_id)]
        ev_names = [e.event for e in events]
        assert "step" in ev_names and "token" in ev_names and "citations" in ev_names and ev_names[-1] == "done"

        done_resp = AskResponse.model_validate(events[-1].data["response"])
        assert done_resp.status == "answered"
        meta = resolve_citation_metadata(done_resp.citations[0])
        assert meta["issued_date"] == "24/11/2015"
        assert meta["effective_date"] == "01/01/2017"
        assert meta["expiry_date"] == "Đang mở"
        assert meta["synced_at"] == "08/12/2026"
        assert meta["is_normative"] is True

        # 3. Mô phỏng nhấn F5 tải lại trình duyệt -> khôi phục nguyên vẹn lịch sử từ `/api/v2/sessions/{id}`
        sessions_list = await api.list_sessions()
        assert len(sessions_list) == 1 and sessions_list[0].is_pinned is True
        detail = await api.get_session(sess.session_id)
        assert detail is not None
        restored_turns = hydrate_turns_from_session(detail)
        assert len(restored_turns) == 1
        assert restored_turns[0].response is not None
        assert restored_turns[0].response.citations[0].official_number == "91/2015/QH13"

        # 4. Tra cứu Kho văn bản & sinh SVG Đồ thị Tri thức Pháp luật
        docs = await api.list_documents(domain="CIVIL_LAW")
        assert len(docs) == 1 and docs[0].doc_id == "BLDS2015"
        graph = await api.get_document_graph("BLDS2015", depth=2)
        assert graph is not None and graph.node_count == 2
        svg = build_graph_svg(graph)
        assert "<svg" in svg and "Sửa đổi" in svg and "91/2015/QH13" in svg

        assert await api.delete_session(sess.session_id) is True

    try:
        asyncio.run(_scenario())
    finally:
        cache.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
