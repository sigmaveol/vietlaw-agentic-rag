"""Chạy tác tử: `Agent.run(question, config)` (Phụ lục A.5) & `Agent.stream(...)` phát SSE thời gian thực.

CLI: python -m src.agent.run "câu hỏi" [--config full] [--variant clause_header] [--json]
"""
from __future__ import annotations

import argparse
from collections.abc import Iterator
from functools import partial
import json
import threading
from typing import Any

from src.agent import nodes
from src.agent.graph import _traced, build_graph
from src.agent.nodes import Deps, generate_messages_for
from src.agent.state import CONFIGS, DATE_POLICIES, MODES, initial_state
from src.generation import prompts
from src.generation.llm import TraceCounters, llm_trace_scope
from src.ingestion.legal_chunker import LAWS_PATH


def _apply_step_update(state: dict[str, Any], update: dict[str, Any]) -> None:
    for key, value in update.items():
        if key == "trace":
            state["trace"] = state.get("trace", []) + list(value)
        else:
            state[key] = value


def _cache_config(config: str, mode: str) -> str:
    """Khóa cache: chế độ tư vấn tách khỏi benchmark để hai kiểu câu trả lời không lẫn nhau."""
    return config if mode == "benchmark" else f"{config}+{mode}"


class Agent:
    """Tác tử hỏi đáp đa luồng: giữ `deps`, đồ thị đã compile cho từng cấu hình và tùy chọn `response_cache`."""

    def __init__(self, deps, *, response_cache: Any | None = None):
        self.deps = deps
        self.response_cache = response_cache
        self._graphs: dict[str, Any] = {}  # mỗi cấu hình compile một lần, dùng lại cho mọi câu hỏi
        self._graph_lock = threading.Lock()

    @staticmethod
    def _validate_inputs(question: str, config: str, date_policy: str, mode: str = "benchmark") -> str:
        if config not in CONFIGS:
            raise ValueError(f"config phải thuộc {tuple(CONFIGS)}, nhận {config!r}")
        if date_policy not in DATE_POLICIES:
            raise ValueError(f"date_policy phải thuộc {DATE_POLICIES}, nhận {date_policy!r}")
        if mode not in MODES:
            raise ValueError(f"mode phải thuộc {MODES}, nhận {mode!r}")
        if not question or not question.strip():
            raise ValueError("câu hỏi rỗng")
        return question.strip()

    def _get_graph(self, config: str):
        graph = self._graphs.get(config)
        if graph is not None:
            return graph
        with self._graph_lock:
            if config not in self._graphs:
                self._graphs[config] = build_graph(self.deps, config)
            return self._graphs[config]

    def run(self, question, config="full", date_policy="event", mode="benchmark"):
        """Trả lời một câu hỏi.

        Args:
            question: câu hỏi pháp luật (tự bỏ khoảng trắng đầu cuối).
            config: một khóa của CONFIGS.
            date_policy: chính sách lọc hiệu lực (DATE_POLICIES); mặc định "event" = theo ngày của tình huống.

        Returns:
            dict theo Phụ lục A.5: answer, refused, citations, retrieved_chunks, trace.

        Raises:
            ValueError: config hoặc date_policy lạ, hoặc câu hỏi rỗng.
        """
        clean_q = self._validate_inputs(question, config, date_policy, mode)
        cache_config = _cache_config(config, mode)
        if self.response_cache is not None:
            cached = self.response_cache.get(clean_q, config=cache_config, date_policy=date_policy)
            if cached is not None:
                return cached
        out = to_response(self._get_graph(config).invoke(initial_state(clean_q, date_policy, mode)))
        if self.response_cache is not None:
            self.response_cache.set(clean_q, out, config=cache_config, date_policy=date_policy)
        return out

    def _stream_generate_node(self, state: dict[str, Any], *, emit_tokens: bool) -> Iterator[dict[str, Any]]:
        """Thực thi nút `generate` ở chế độ phát token thời gian thực, vẫn ghi nhận đúng `trace`."""
        import time

        messages = generate_messages_for(state)

        start = time.perf_counter()
        pieces: list[str] = []
        prefix_checked = False
        suppress_stream = False

        ctx = TraceCounters()
        if hasattr(self.deps.llm, "stream_chat"):
            stream_iter = iter(self.deps.llm.stream_chat(messages))
        else:
            with llm_trace_scope(ctx):
                single = self.deps.llm.chat(messages)
            stream_iter = iter([single])

        # Mở/đóng llm_trace_scope quanh từng bước next() và yield ở BÊN NGOÀI scope để tương thích
        # với Starlette iterate_in_threadpool (mỗi lượt next chạy trong một bản sao Context mới)
        while True:
            with llm_trace_scope(ctx):
                try:
                    chunk_text = next(stream_iter)
                except StopIteration:
                    break
            pieces.append(chunk_text)
            joined = "".join(pieces)
            if not prefix_checked and len(joined) >= 24:
                prefix_checked = True
                if prompts.INSUFFICIENT in joined:
                    suppress_stream = True
                elif emit_tokens:
                    cleaned_prefix = joined.lstrip().removeprefix("Trả lời:").lstrip()
                    if cleaned_prefix:
                        yield {"event": "token", "delta": cleaned_prefix}
            elif prefix_checked and not suppress_stream and emit_tokens:
                if prompts.INSUFFICIENT in joined:
                    suppress_stream = True
                else:
                    yield {"event": "token", "delta": chunk_text}

        full_raw = "".join(pieces).strip().removeprefix("Trả lời:").strip()
        if not prefix_checked and emit_tokens and full_raw and prompts.INSUFFICIENT not in full_raw:
            yield {"event": "token", "delta": full_raw}

        elapsed = time.perf_counter() - start - ctx.waited
        n_gen = state["n_generations"] + 1
        insufficient = (not full_raw) or (prompts.INSUFFICIENT in full_raw)
        update = {
            "answer": "" if insufficient else full_raw,
            "insufficient": insufficient,
            "n_generations": n_gen,
        }
        record = {
            "node": "generate",
            "output": {"insufficient": insufficient, "n_generations": n_gen},
            "ms": max(0, round(elapsed * 1000)),
            "llm_calls": ctx.requests,
            "api_calls": ctx.calls,
            "input_tokens": ctx.input_tokens,
            "output_tokens": ctx.output_tokens,
        }
        _apply_step_update(state, {**update, "trace": [record]})

    def stream(self, question: str, config: str = "full", date_policy: str = "event", mode: str = "benchmark") -> Iterator[dict[str, Any]]:
        """Thực thi tác tử và phát chuỗi sự kiện thời gian thực (`step`, `token`, `citations`, `verification`, `done`)."""
        clean_q = self._validate_inputs(question, config, date_policy, mode)
        cache_config = _cache_config(config, mode)
        if self.response_cache is not None:
            cached = self.response_cache.get(clean_q, config=cache_config, date_policy=date_policy)
            if cached is not None:
                yield {"event": "step", "node": "cache", "status": "hit", "ms": 0}
                ans = cached.get("answer", "")
                for i in range(0, len(ans), 32):
                    yield {"event": "token", "delta": ans[i : i + 32]}
                yield {"event": "citations", "citations": cached.get("citations", [])}
                yield {
                    "event": "verification",
                    "verified": True,
                    "cache_hit": True,
                    "regenerated": False,
                    "removed": [],
                    "final_answer": ans,
                }
                yield {"event": "done", "cache_hit": True, "response": cached}
                return

        flags = CONFIGS[config]
        state: dict[str, Any] = dict(initial_state(clean_q, date_policy, mode))

        def run_traced_node(node_name: str, fn) -> dict[str, Any]:
            wrapped = _traced(node_name, fn, self.deps)
            upd = wrapped(state)
            _apply_step_update(state, upd)
            return state["trace"][-1]

        # 1. Định tuyến (route)
        if flags["use_router"]:
            yield {"event": "step", "node": "route", "status": "running"}
            rec = run_traced_node("route", nodes.route)
            yield {"event": "step", "node": "route", "status": "done", **rec}
            if state["route_type"] == "out_of_scope":
                rec_ref = run_traced_node("refuse", nodes.refuse)
                yield {"event": "step", "node": "refuse", "status": "done", **rec_ref}
                yield {"event": "token", "delta": state["answer"]}
                final = to_response(state)
                yield {"event": "citations", "citations": []}
                yield {
                    "event": "verification",
                    "verified": True,
                    "cache_hit": False,
                    "regenerated": False,
                    "removed": [],
                    "final_answer": state["answer"],
                }
                if self.response_cache is not None:
                    self.response_cache.set(clean_q, final, config=cache_config, date_policy=date_policy)
                yield {"event": "done", "cache_hit": False, "response": final}
                return

        # 2. Tra cứu trực tiếp Điều hoặc Truy xuất + Đánh giá lặp
        need_retrieve = True
        if flags["use_router"] and state["route_type"] == "direct" and state["direct_ref"]:
            yield {"event": "step", "node": "lookup_article", "status": "running"}
            rec_lu = run_traced_node("lookup_article", nodes.lookup_article)
            yield {"event": "step", "node": "lookup_article", "status": "done", **rec_lu}
            if state["evidence"]:
                need_retrieve = False

        if need_retrieve:
            while True:
                yield {"event": "step", "node": "retrieve", "status": "running"}
                rec_ret = run_traced_node("retrieve", nodes.retrieve)
                yield {"event": "step", "node": "retrieve", "status": "done", **rec_ret}
                if not state["evidence"]:
                    rec_ref = run_traced_node("refuse", nodes.refuse)
                    yield {"event": "step", "node": "refuse", "status": "done", **rec_ref}
                    yield {"event": "token", "delta": state["answer"]}
                    final = to_response(state)
                    yield {"event": "citations", "citations": []}
                    yield {
                        "event": "verification",
                        "verified": True,
                        "cache_hit": False,
                        "regenerated": False,
                        "removed": [],
                        "final_answer": state["answer"],
                    }
                    if self.response_cache is not None:
                        self.response_cache.set(clean_q, final, config=cache_config, date_policy=date_policy)
                    yield {"event": "done", "cache_hit": False, "response": final}
                    return
                if not flags["use_grading"]:
                    break
                yield {"event": "step", "node": "grade", "status": "running"}
                rec_gr = run_traced_node("grade", nodes.grade)
                yield {"event": "step", "node": "grade", "status": "done", **rec_gr}
                if state["sufficient"]:
                    break
                if not state["rewrite"]:
                    rec_ref = run_traced_node("refuse", nodes.refuse)
                    yield {"event": "step", "node": "refuse", "status": "done", **rec_ref}
                    yield {"event": "token", "delta": state["answer"]}
                    final = to_response(state)
                    yield {"event": "citations", "citations": []}
                    yield {
                        "event": "verification",
                        "verified": True,
                        "cache_hit": False,
                        "regenerated": False,
                        "removed": [],
                        "final_answer": state["answer"],
                    }
                    if self.response_cache is not None:
                        self.response_cache.set(clean_q, final, config=cache_config, date_policy=date_policy)
                    yield {"event": "done", "cache_hit": False, "response": final}
                    return

        # 3. Sinh câu trả lời phát luồng + Kiểm chứng trích dẫn (tối đa 1 lần regenerate nếu mất căn cứ)
        regenerated = False
        verify_fn = partial(nodes.verify, use_llm=flags["use_verify"])
        while True:
            yield {"event": "step", "node": "generate", "status": "running"}
            # Phát token trực tiếp ở lượt đầu; nếu phải regenerate do sai trích dẫn thì cập nhật qua sự kiện verification
            yield from self._stream_generate_node(state, emit_tokens=not regenerated)
            yield {"event": "step", "node": "generate", "status": "done", **state["trace"][-1]}

            if state["insufficient"]:
                rec_ref = run_traced_node("refuse", nodes.refuse)
                yield {"event": "step", "node": "refuse", "status": "done", **rec_ref}
                if not regenerated:
                    yield {"event": "token", "delta": state["answer"]}
                final = to_response(state)
                yield {"event": "citations", "citations": []}
                yield {
                    "event": "verification",
                    "verified": True,
                    "cache_hit": False,
                    "regenerated": regenerated,
                    "removed": state.get("removed", []),
                    "final_answer": state["answer"],
                }
                if self.response_cache is not None:
                    self.response_cache.set(clean_q, final, config=cache_config, date_policy=date_policy)
                yield {"event": "done", "cache_hit": False, "response": final}
                return

            yield {"event": "step", "node": "verify", "status": "running"}
            rec_ver = run_traced_node("verify", verify_fn)
            yield {"event": "step", "node": "verify", "status": "done", **rec_ver}
            if state["regenerate"]:
                regenerated = True
                continue
            break

        final = to_response(state)
        if self.response_cache is not None:
            self.response_cache.set(clean_q, final, config=cache_config, date_policy=date_policy)
        yield {"event": "citations", "citations": final["citations"]}
        yield {
            "event": "verification",
            "verified": True,
            "cache_hit": False,
            "regenerated": regenerated,
            "removed": state.get("removed", []),
            "final_answer": final["answer"],
        }
        yield {"event": "done", "cache_hit": False, "response": final}


def compute_token_usage(trace: list[dict[str, Any]] | None) -> dict[str, int]:
    """Tổng hợp số lượng token đầu vào/đầu ra từ danh sách bước `trace`."""
    steps = trace or []
    in_tok = sum(int(t.get("input_tokens") or 0) for t in steps if isinstance(t, dict))
    out_tok = sum(int(t.get("output_tokens") or 0) for t in steps if isinstance(t, dict))
    return {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "total_tokens": in_tok + out_tok,
    }


def to_response(state):
    """Đổi state cuối của đồ thị sang phản hồi Phụ lục A.5."""
    return {
        "answer": state["answer"],
        "refused": state["refused"],
        "citations": state["citations"],
        "retrieved_chunks": [{"chunk_id": c["chunk_id"], "score": c.get("score")} for c in state["evidence"]],
        "trace": state["trace"],
    }


def load_agent(variant="clause_header", cache_dir=None, max_retries=None, timeout=None):
    """Dựng Agent chuẩn v1: LLM từ .env (LLM_*), Retriever trên biến thể đã nạp Chroma."""
    from src.generation.llm import CACHE_DIR, from_env
    from src.retrieval.retriever import load_retriever

    laws = json.loads(LAWS_PATH.read_text(encoding="utf-8"))
    return Agent(
        Deps(
            from_env("LLM", cache_dir or CACHE_DIR, max_retries=max_retries, timeout=timeout),
            load_retriever(variant),
            laws,
        )
    )


def load_fast_agent(
    variant="clause_header",
    *,
    cache_dir=None,
    repo=None,
    response_cache=None,
    enable_response_cache: bool = True,
    max_retries=None,
    timeout=None,
    grade_skip_threshold: float | None = 0.85,
):
    """Dựng Agent hiệu năng cao v2: FTS5 bền vững, EmbeddingLRUCache, FastRouter, KG expansion và ResponseCache."""
    from src.generation.llm import CACHE_DIR, from_env
    from src.ingestion.index import make_embedder
    from src.retrieval.retriever import load_fast_retriever
    from src.services.cache_service import EmbeddingLRUCache, VersionedResponseCache
    from src.services.knowledge_graph import KnowledgeGraphService

    laws = json.loads(LAWS_PATH.read_text(encoding="utf-8"))
    cached_embed = EmbeddingLRUCache(make_embedder(), maxsize=2048)
    retriever = load_fast_retriever(variant, embed=cached_embed)
    kg_service = KnowledgeGraphService(repo) if repo is not None else None
    if not enable_response_cache:
        resp_cache = None
    else:
        resp_cache = response_cache if response_cache is not None else VersionedResponseCache(repo=repo)
    deps = Deps(
        llm=from_env("LLM", cache_dir or CACHE_DIR, max_retries=max_retries, timeout=timeout),
        retriever=retriever,
        laws=laws,
        use_fast_router=True,
        max_route_laws=15,
        grade_skip_threshold=grade_skip_threshold,
        kg_service=kg_service,
    )
    return Agent(deps, response_cache=resp_cache)


def print_result(out):
    """In câu trả lời, danh sách trích dẫn và các bước trace ra màn hình."""
    print(out["answer"])
    for c in out["citations"]:
        print(f"  [{c['chunk_id']}] {c['document']}, {c['article']}" + (f", {c['clause']}" if c["clause"] else ""))
    print("\nCác bước:")
    for step in out["trace"]:
        print(
            f"  {step['node']:<15}{step['ms']:>7} ms  {step['llm_calls']} LLM  "
            f"{json.dumps(step['output'], ensure_ascii=False)}"
        )


def main(argv=None):
    """Điểm vào CLI."""
    parser = argparse.ArgumentParser(description="Hỏi tác tử pháp luật")
    parser.add_argument("question")
    parser.add_argument("--config", default="full", choices=list(CONFIGS))
    parser.add_argument("--variant", default="clause_header")
    parser.add_argument("--json", action="store_true", help="in nguyên phản hồi JSON (Phụ lục A.5)")
    args = parser.parse_args(argv)
    out = load_agent(args.variant).run(args.question, args.config)
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print_result(out)


if __name__ == "__main__":
    main()
