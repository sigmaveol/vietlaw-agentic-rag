"""Kiểm thử chế độ trả lời "Tư vấn chuyên sâu" (consulting) và việc benchmark giữ nguyên."""
from types import SimpleNamespace

from src.agent import nodes
from src.agent.run import _cache_config
from src.agent.state import MODES, TOP_K, TOP_K_CONSULTING, initial_state, max_evidence_for, top_k_for
from src.generation import consulting, prompts

EVIDENCE = [{
    "chunk_id": "BLDS2015_Dieu621_Khoan1", "document": "Bộ luật Dân sự 2015", "article": "Điều 621",
    "article_title": "Người không được quyền hưởng di sản", "clause": "Khoản 1", "content": "Người bị kết án...",
}]


def _state(mode):
    s = initial_state("Anh trai đốt di chúc thì sao?", "event", mode)
    s["evidence"] = EVIDENCE
    return s


def test_modes_and_defaults():
    assert MODES == ("benchmark", "consulting")
    assert initial_state("q")["mode"] == "benchmark"  # mặc định giữ nguyên hành vi đánh giá RQ3/RQ4


def test_top_k_and_evidence_limit_by_mode():
    assert top_k_for("benchmark") == TOP_K
    assert top_k_for("consulting") == TOP_K_CONSULTING > TOP_K
    assert max_evidence_for("consulting") > max_evidence_for("benchmark")


def test_consulting_prompt_has_required_sections():
    system = consulting.generate_messages("q", EVIDENCE)[0]["content"]
    for part in ("Kết luận ngắn", "Căn cứ pháp lý", "Phân tích và áp dụng", "Chứng cứ", "khuyến nghị",
                 "Các câu hỏi có thể bạn quan tâm", prompts.INSUFFICIENT):
        assert part in system


def test_generate_messages_follow_mode():
    bench = nodes.generate_messages_for(_state("benchmark"))
    deep = nodes.generate_messages_for(_state("consulting"))
    assert bench == prompts.generate_messages("Anh trai đốt di chúc thì sao?", EVIDENCE, None, [])
    assert deep[0]["content"] != bench[0]["content"]
    assert "[BLDS2015_Dieu621_Khoan1]" in deep[1]["content"]


def test_retrieve_uses_larger_k_in_consulting():
    calls = []
    retriever = SimpleNamespace(search=lambda q, k, date: calls.append(k) or [])
    deps = SimpleNamespace(retriever=retriever, kg_service=None)
    nodes.retrieve(_state("benchmark"), deps)
    nodes.retrieve(_state("consulting"), deps)
    assert calls == [TOP_K, TOP_K_CONSULTING]


def test_cache_key_separates_modes():
    assert _cache_config("full", "benchmark") == "full"
    assert _cache_config("full", "consulting") != "full"
