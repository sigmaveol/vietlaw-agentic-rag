"""Bộ xếp hạng lại tối ưu CPU (`FastReranker`), cắt cửa sổ Điều dài & thoát sớm RRF (`TASK-012`).

Giải quyết hai vấn đề cốt lõi:
1. `BUG-06`: 56 Điều dài vượt ngưỡng `max_length=512` bị cắt cụt phần đuôi khi qua Cross-Encoder.
   `window_long_chunk_text` luôn giữ dòng tiêu đề phân cấp + dẫn nhập và chọn các khoản khớp từ khóa
   truy vấn nhất theo đúng thứ tự gốc.
2. Độ trễ CPU `6.656 ms`: bộ nhớ đệm LRU cho cặp `(query, chunk)`, hỗ trợ nạp phiên `onnxruntime` INT8
   khi có thư mục model ONNX, và `should_skip_rerank` thoát sớm khi BM25 + Dense đồng thuận rõ rệt.
"""
from __future__ import annotations

import hashlib
import re
import threading
from collections import OrderedDict
from collections.abc import Callable, Sequence
from pathlib import Path

_WORD_RE = re.compile(r"\w+", re.UNICODE)
DEFAULT_RERANK_MODEL = "BAAI/bge-reranker-v2-m3"


def _query_terms(query: str) -> set[str]:
    return {w.lower() for w in _WORD_RE.findall(query or "") if len(w) > 1}


def window_long_chunk_text(query: str, text: str, *, max_chars: int = 1600) -> str:
    """Rút gọn thông minh văn bản Điều/Khoản dài vượt ngưỡng 512 token mà vẫn giữ tiêu đề và khoản khớp.

    Args:
        query: Câu truy vấn của người dùng.
        text: Văn bản ứng viên (thường gồm dòng tiêu đề phân cấp ở dòng đầu và nội dung ở các dòng sau).
        max_chars: Giới hạn ký tự xấp xỉ 512 token tiếng Việt (~1.600 ký tự).

    Returns:
        Văn bản nguyên vẹn nếu ngắn hơn `max_chars`; ngược lại trả về tiêu đề + các đoạn có độ phủ từ khóa cao nhất.
    """
    if len(text) <= max_chars:
        return text

    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) <= 1:
        return text[:max_chars]

    header = lines[0]
    body = lines[1:]
    budget = max(max_chars - len(header) - 1, 120)
    terms = _query_terms(query)

    scored: list[tuple[int, int, str]] = []
    for idx, line in enumerate(body):
        line_words = {w.lower() for w in _WORD_RE.findall(line)}
        overlap = len(terms & line_words) if terms else 0
        # Ưu tiên giữ dòng dẫn nhập đầu Điều nếu điểm ngang nhau để không mất chủ ngữ pháp lý
        intro_bonus = 1 if idx == 0 else 0
        scored.append((overlap * 10 + intro_bonus, idx, line))

    # Chọn các đoạn điểm cao nhất trong ngân sách ký tự, sau đó khôi phục thứ tự xuất hiện gốc
    chosen_indices: list[int] = []
    used = 0
    for _, idx, line in sorted(scored, key=lambda item: (-item[0], item[1])):
        piece_len = len(line) + 1
        if used + piece_len <= budget:
            chosen_indices.append(idx)
            used += piece_len
        elif not chosen_indices:
            chosen_indices.append(idx)
            break

    chosen_indices.sort()
    assembled_body = "\n".join(body[i] for i in chosen_indices)
    result = f"{header}\n{assembled_body}"
    return result[:max_chars] if len(result) > max_chars else result


def should_skip_rerank(
    bm25_ids: Sequence[str],
    dense_ids: Sequence[str],
    fused: Sequence[tuple[str, float]],
    *,
    min_score_ratio: float = 1.02,
) -> bool:
    """Kiểm tra điều kiện thoát sớm (RRF Consensus Early-Exit) để bỏ qua bước Cross-Encoder nặng trên CPU.

    Thoát sớm khi cả BM25 lẫn Dense đều có kết quả và đồng thuận tuyệt đối ở vị trí top-1
    (kèm tỷ lệ điểm RRF vượt ngưỡng `min_score_ratio` hoặc đồng thuận cả top-2).
    """
    if not bm25_ids or not dense_ids or not fused:
        return False
    if bm25_ids[0] != dense_ids[0] or fused[0][0] != bm25_ids[0]:
        return False
    if len(fused) == 1:
        return True
    if len(bm25_ids) >= 2 and len(dense_ids) >= 2 and bm25_ids[1] == dense_ids[1]:
        return True
    second_score = fused[1][1]
    return second_score <= 0.0 or (fused[0][1] / second_score) >= min_score_ratio


def _load_onnx_scorer(onnx_dir: Path) -> Callable[[str, list[str]], list[float]] | None:
    """Tải phiên suy luận ONNX Runtime CPU nếu thư mục chứa `model.onnx` và `tokenizer.json`."""
    model_file = onnx_dir / "model.onnx"
    if not model_file.exists():
        return None
    try:
        import numpy as np
        import onnxruntime as ort
        from transformers import AutoTokenizer

        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        session = ort.InferenceSession(str(model_file), sess_options=opts, providers=["CPUExecutionProvider"])
        tokenizer = AutoTokenizer.from_pretrained(str(onnx_dir))
        input_names = {inp.name for inp in session.get_inputs()}

        def _score(query: str, texts: list[str]) -> list[float]:
            enc = tokenizer(
                [query] * len(texts),
                texts,
                padding=True,
                truncation=True,
                max_length=512,
                return_tensors="np",
            )
            feed = {k: v for k, v in enc.items() if k in input_names}
            logits = session.run(None, feed)[0]
            flat = np.asarray(logits).reshape(len(texts), -1)[:, 0]
            return [float(x) for x in flat]

        return _score
    except Exception:
        return None


class FastReranker:
    """Bộ bọc Cross-Encoder có cắt cửa sổ Điều dài, cache LRU cặp `(query, chunk)` và hỗ trợ ONNX CPU."""

    def __init__(
        self,
        score_fn: Callable[[str, list[str]], list[float]] | None = None,
        *,
        model: str = DEFAULT_RERANK_MODEL,
        onnx_model_dir: str | Path | None = None,
        max_chars: int = 1600,
        cache_size: int = 8192,
    ) -> None:
        self.model = model
        self.onnx_model_dir = Path(onnx_model_dir) if onnx_model_dir else None
        self.max_chars = max_chars
        self.cache_size = max(0, cache_size)
        self._score_fn = score_fn
        self._init_lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._cache: OrderedDict[str, float] = OrderedDict()
        self.cache_hits = 0
        self.cache_misses = 0

    def _ensure_scorer(self) -> Callable[[str, list[str]], list[float]]:
        if self._score_fn is not None:
            return self._score_fn
        with self._init_lock:
            if self._score_fn is not None:
                return self._score_fn
            if self.onnx_model_dir is not None:
                onnx_fn = _load_onnx_scorer(self.onnx_model_dir)
                if onnx_fn is not None:
                    self._score_fn = onnx_fn
                    return self._score_fn
            import torch
            from sentence_transformers import CrossEncoder
            from src.ingestion.index import detect_inference_device

            device = detect_inference_device()
            if device == "cuda":
                try:
                    encoder = CrossEncoder(
                        self.model,
                        max_length=512,
                        device="cuda",
                        model_kwargs={"torch_dtype": torch.float16},
                    )
                except TypeError:
                    encoder = CrossEncoder(self.model, max_length=512, device="cpu")
                    encoder.model = encoder.model.half().to("cuda")
            else:
                encoder = CrossEncoder(self.model, max_length=512, device="cpu")
            self._score_fn = lambda q, ts: [float(s) for s in encoder.predict([(q, t) for t in ts])]
            return self._score_fn

    @staticmethod
    def _pair_key(norm_query: str, windowed_text: str) -> str:
        return hashlib.sha1(f"{norm_query}\0{windowed_text}".encode("utf-8")).hexdigest()

    def __call__(self, query: str, texts: list[str]) -> list[float]:
        """Chấm điểm danh sách ứng viên cho `query`, tận dụng cache cặp và cửa sổ hóa Điều dài."""
        if not texts:
            return []
        norm_query = " ".join((query or "").strip().lower().split())
        windowed = [window_long_chunk_text(query, t, max_chars=self.max_chars) for t in texts]
        keys = [self._pair_key(norm_query, w) for w in windowed]

        results: list[float | None] = [None] * len(texts)
        missing_indices: list[int] = []
        missing_texts: list[str] = []

        if self.cache_size > 0:
            with self._cache_lock:
                for idx, key in enumerate(keys):
                    cached = self._cache.get(key)
                    if cached is not None:
                        self._cache.move_to_end(key)
                        results[idx] = cached
                        self.cache_hits += 1
                    else:
                        missing_indices.append(idx)
                        missing_texts.append(windowed[idx])
                        self.cache_misses += 1
        else:
            missing_indices = list(range(len(texts)))
            missing_texts = windowed
            self.cache_misses += len(texts)

        if missing_texts:
            scorer = self._ensure_scorer()
            computed = scorer(query, missing_texts)
            if self.cache_size > 0:
                with self._cache_lock:
                    for idx, score in zip(missing_indices, computed):
                        val = float(score)
                        results[idx] = val
                        key = keys[idx]
                        self._cache[key] = val
                        self._cache.move_to_end(key)
                        while len(self._cache) > self.cache_size:
                            self._cache.popitem(last=False)
            else:
                for idx, score in zip(missing_indices, computed):
                    results[idx] = float(score)

        return [float(r) if r is not None else 0.0 for r in results]
