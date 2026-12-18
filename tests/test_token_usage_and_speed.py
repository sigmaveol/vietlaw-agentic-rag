"""Kiểm thử cấu hình tốc độ LLM_MIN_INTERVAL và đếm token realtime."""

from __future__ import annotations

from types import SimpleNamespace

from src.agent.run import compute_token_usage, to_response
from src.core.config import Settings
from src.generation.llm import LLM, TraceCounters, llm_trace_scope
from src.ui.web.api.schemas import AskResponse


def test_default_llm_min_interval_is_half_second(monkeypatch):
    monkeypatch.delenv("LLM_MIN_INTERVAL", raising=False)
    assert Settings(_env_file=None).llm_min_interval == 0.5


def test_llm_chat_and_stream_track_tokens(tmp_path):
    class FakeCompletions:
        def create(self, **kwargs):
            if kwargs.get("stream"):
                return iter(
                    [
                        SimpleNamespace(
                            choices=[SimpleNamespace(delta=SimpleNamespace(content="Xin chào "), message=None)],
                            usage=None,
                        ),
                        SimpleNamespace(
                            choices=[],
                            usage=SimpleNamespace(prompt_tokens=120, completion_tokens=45),
                        ),
                    ]
                )
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="OK"))],
                usage=SimpleNamespace(prompt_tokens=100, completion_tokens=20),
            )

    client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
    llm = LLM(client, "fake-model", cache_dir=tmp_path)

    counters = TraceCounters()
    with llm_trace_scope(counters):
        out_chat = llm.chat([{"role": "user", "content": "hi"}])
        out_stream = "".join(llm.stream_chat([{"role": "user", "content": "stream"}]))

    assert out_chat == "OK"
    assert out_stream == "Xin chào "
    assert counters.input_tokens == 220
    assert counters.output_tokens == 65
    assert llm.input_tokens == 220
    assert llm.output_tokens == 65


def test_to_response_and_ask_response_include_token_usage():
    state = {
        "answer": "Nội dung trả lời.",
        "refused": False,
        "citations": [],
        "evidence": [],
        "trace": [
            {"node": "route", "ms": 120, "input_tokens": 50, "output_tokens": 10},
            {"node": "generate", "ms": 880, "input_tokens": 300, "output_tokens": 90},
        ],
    }
    res = to_response(state)
    assert set(res) == {"answer", "refused", "citations", "retrieved_chunks", "trace"}
    usage = compute_token_usage(res["trace"])
    assert usage == {
        "input_tokens": 350,
        "output_tokens": 100,
        "total_tokens": 450,
    }
    parsed = AskResponse.model_validate({**res, "token_usage": usage})
    assert parsed.resolved_token_usage == (350, 100, 450)
    assert parsed.total_ms == 1000


def test_rrf_skip_rerank_and_fast_situational_router(monkeypatch):
    from src.agent.fast_router import fast_pre_route
    from src.ingestion.index import detect_inference_device
    from src.retrieval.fast_reranker import should_skip_rerank
    from src.retrieval.retriever import rrf
    from tests.agent_fakes import LAWS

    # BM25 và Dense cùng chọn A ở hạng 1, hạng 2 lệch nhau (B và C) -> điểm RRF k=60 vẫn thoát sớm hợp lệ
    bm25_ids = ["A", "B", "C"]
    dense_ids = ["A", "C", "D"]
    fused = rrf([bm25_ids, dense_ids])
    assert should_skip_rerank(bm25_ids, dense_ids, fused) is True

    # Câu tình huống phổ thông thuộc 4 lĩnh vực -> 0 LLM
    routed = fast_pre_route("Người lao động làm việc đủ 12 tháng được nghỉ hằng năm bao nhiêu ngày?", LAWS)
    assert routed == {"route_type": "situational", "event_date": None, "direct_ref": None}

    # Câu có mốc thời gian mơ hồ theo năm -> nhường cho LLM phân tích
    assert fast_pre_route("Hợp đồng lao động ký đầu năm 2019 chấm dứt thế nào?", LAWS) is None
    # Câu chitchat ngoài lĩnh vực không rõ -> nhường cho LLM phân tích
    assert fast_pre_route("Hôm nay thời tiết thế nào?", LAWS) is None

    monkeypatch.setenv("LEGAL_QA_DEVICE", "cpu")
    assert detect_inference_device() == "cpu"
