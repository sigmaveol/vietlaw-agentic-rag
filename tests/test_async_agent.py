"""Kiểm thử tác tử đa luồng (`ContextVar`), Fast Router, Confidence-Gated Grade & Streaming (`TASK-014`)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace

from src.agent.fast_router import extract_vietnamese_event_date, fast_pre_route, select_candidate_laws
from src.agent.nodes import Deps
from src.agent.run import Agent
from src.generation.llm import LLM
from src.generation.prompts import ROLES
from src.services.cache_service import VersionedResponseCache
from tests.agent_fakes import LAWS, FakeRetriever, chunk


class ConcurrentFakeClient:
    """Client giả lập hỗ trợ đồng thời nhiều luồng (có `sleep` xen kẽ) và hỗ trợ cả `stream=True`."""

    def __init__(self, delay_s: float = 0.025) -> None:
        self.delay_s = delay_s
        self._lock = threading.Lock()
        self.active = 0
        self.peak_active = 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, model: str, messages: list[dict], stream: bool = False, **params):
        with self._lock:
            self.active += 1
            self.peak_active = max(self.peak_active, self.active)
        try:
            time.sleep(self.delay_s)
            sys_prompt = messages[0]["content"]
            node = next(name for name, role in ROLES.items() if sys_prompt.startswith(role))
            if node == "route":
                payload = json.dumps({"type": "situational", "event_date": None, "law_id": None, "article": None})
            elif node == "grade":
                payload = json.dumps({"sufficient": True, "new_query": None})
            elif node == "generate":
                payload = "Trả lời: Bên chậm trả tiền phải trả lãi [BLDS2015_Dieu357_Khoan1]."
            else:
                payload = json.dumps({"unsupported": []})

            if stream:
                parts = [payload[:20], payload[20:45], payload[45:]]
                return iter(
                    [SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=p))]) for p in parts if p]
                )
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=payload))])
        finally:
            with self._lock:
                self.active -= 1


class ThreadSafeRetriever:
    """Retriever giả lập an toàn đa luồng (không dùng `.pop(0)` trên list dùng chung)."""

    def search(self, query: str, k: int = 5, date: str | None = None, mode: str = "hybrid_rerank") -> list[dict]:
        return [{**chunk("BLDS2015_Dieu357_Khoan1", "Nghĩa vụ trả lãi chậm trả."), "score": 0.91}]

    def get_article(self, law_id: str, number: str):
        if law_id == "BLDS2015" and str(number) == "357":
            return {
                **chunk("BLDS2015_Dieu357", "Toàn văn Điều 357."),
                "effective_date": "2017-01-01",
                "expiry_date": None,
            }
        return None


def test_four_concurrent_agent_runs_have_zero_trace_crosstalk(tmp_path: Path) -> None:
    """Chạy 4 luồng `Agent.run` đồng thời trên cùng 1 `Agent`: `llm_calls` từng nút phải chuẩn tuyệt đối (0 hoặc 1)."""
    client = ConcurrentFakeClient(delay_s=0.03)
    llm = LLM(client, "fake-concurrent", tmp_path / "llm_cache")
    agent = Agent(Deps(llm=llm, retriever=ThreadSafeRetriever(), laws=LAWS))

    questions = [f"Tình huống chậm trả tiền số {i} xử lý thế nào?" for i in range(4)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda q: agent.run(q, "full"), questions))

    assert client.peak_active >= 2
    for res in results:
        by_node = {step["node"]: step for step in res["trace"]}
        assert by_node["route"]["llm_calls"] == 1
        assert by_node["retrieve"]["llm_calls"] == 0
        assert by_node["grade"]["llm_calls"] == 1
        assert by_node["generate"]["llm_calls"] == 1
        assert by_node["verify"]["llm_calls"] == 1


def test_fast_pre_route_candidate_law_filtering_and_confidence_gated_grade(tmp_path: Path) -> None:
    """Fast Pre-Router xử lý `direct`/`out_of_scope` trong `< 1 ms` (0 LLM); `grade_skip_threshold` bỏ qua LLM grade."""
    assert extract_vietnamese_event_date("Sự việc ngày 15/5/2020 tại công ty") == "2020-05-15"

    t0 = time.perf_counter()
    direct = fast_pre_route("Điều 357 Bộ luật Dân sự 2015 quy định gì?", LAWS)
    out_scope = fast_pre_route("Vượt đèn đỏ phạt bao nhiêu theo Luật Giao thông đường bộ?", LAWS)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 5.0
    assert direct == {
        "route_type": "direct",
        "event_date": None,
        "direct_ref": {"law_id": "BLDS2015", "article": "357"},
    }
    assert out_scope == {"route_type": "out_of_scope", "event_date": None, "direct_ref": None}

    big_catalog = {**LAWS, **{f"ND_{i:03d}_2024": {"document": f"Nghị định chuyên ngành {i}"} for i in range(40)}}
    big_catalog["ND_145_2020"] = {"document": "Nghị định 145 hướng dẫn tiền lương hợp đồng lao động"}
    filtered = select_candidate_laws("tiền lương hợp đồng lao động", big_catalog, max_laws=10)
    assert len(filtered) == 10
    assert "BLLD2019" in filtered and "ND_145_2020" in filtered

    # Bật use_fast_router + grade_skip_threshold=0.85: câu hỏi out_of_scope tốn đúng 0 lượt LLM,
    # câu hỏi tình huống có điểm retrieval 0.91 bỏ qua lượt LLM ở nút grade!
    client = ConcurrentFakeClient(delay_s=0.0)
    llm = LLM(client, "fake-fast", tmp_path / "fast_cache")
    fast_agent = Agent(
        Deps(
            llm=llm,
            retriever=ThreadSafeRetriever(),
            laws=LAWS,
            use_fast_router=True,
            grade_skip_threshold=0.85,
        )
    )
    refused = fast_agent.run("Vượt đèn đỏ phạt bao nhiêu theo Luật Giao thông đường bộ?")
    assert refused["refused"] is True
    assert sum(s["llm_calls"] for s in refused["trace"]) == 0

    answered = fast_agent.run("Bên vay chậm trả tiền theo hợp đồng phải chịu lãi ra sao?")
    by_node = {s["node"]: s for s in answered["trace"]}
    assert by_node["grade"]["llm_calls"] == 0


def test_agent_stream_emits_realtime_tokens_verifies_citations_and_hits_cache(tmp_path: Path) -> None:
    """`Agent.stream()` phát đủ sự kiện `step`, `token`, `citations`, `verification`, `done` và tích hợp ResponseCache."""
    client = ConcurrentFakeClient(delay_s=0.0)
    llm = LLM(client, "fake-stream", tmp_path / "stream_cache")
    resp_cache = VersionedResponseCache(db_path=tmp_path / "resp.sqlite3")
    agent = Agent(
        Deps(llm=llm, retriever=ThreadSafeRetriever(), laws=LAWS, use_fast_router=True, grade_skip_threshold=0.85),
        response_cache=resp_cache,
    )

    events_1 = list(agent.stream("Nghĩa vụ chậm trả tiền xử lý thế nào?"))
    event_types = [e["event"] for e in events_1]
    assert "step" in event_types
    assert "token" in event_types
    assert "citations" in event_types
    assert "verification" in event_types
    assert event_types[-1] == "done"

    streamed_text = "".join(e["delta"] for e in events_1 if e["event"] == "token")
    done_1 = events_1[-1]
    assert done_1["cache_hit"] is False
    assert "Bên chậm trả tiền phải trả lãi [BLDS2015_Dieu357_Khoan1]." == done_1["response"]["answer"]
    assert "Bên chậm trả tiền phải trả lãi" in streamed_text

    # Lượt gọi thứ hai trúng VersionedResponseCache ngay lập tức
    events_2 = list(agent.stream("  nghĩa vụ chậm trả tiền xử lý thế nào? "))
    assert events_2[-1]["cache_hit"] is True
    assert events_2[0]["node"] == "cache"
    resp_cache.close()
