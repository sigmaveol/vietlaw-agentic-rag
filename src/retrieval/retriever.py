"""Truy xuất căn cứ: BM25, Dense, Hybrid (RRF) và Hybrid + Cross-Encoder rerank, lọc theo khoảng hiệu lực."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re

import chromadb

from src.ingestion.index import DB_PATH, PROCESSED_DIR, VARIANTS, embedding_text, make_embedder
from src.ingestion.legal_chunker import article_chunks, article_key, read_jsonl
from src.retrieval.bm25 import BM25Index
from src.retrieval.dense import DenseIndex
from src.retrieval.fast_reranker import FastReranker, should_skip_rerank
from src.retrieval.filters import check_date
from src.retrieval.fts_index import PersistentFTS5BM25Index

MODES = ("bm25", "dense", "hybrid", "hybrid_rerank")
RRF_K = 60
CANDIDATES = 50  # số ứng viên lấy từ mỗi nhánh BM25 / Dense trước khi hợp nhất
RERANK_TOP = 10  # số ứng viên đưa vào reranker; 20 mất 11 s/câu trên CPU 16 nhân (> 3 s) nên giảm còn 10
RERANK_MODEL = "BAAI/bge-reranker-v2-m3"
_POINT_SUFFIX_RE = re.compile(r"(?i)_Diem[^\W_]+$")
_ARTICLE_ID_RE = re.compile(r"^.+_(?i:Dieu)\d+[^\W\d_]*$")


def _article_base_id(chunk_id):
    """Cắt hậu tố Khoản/Điểm để lấy khóa Điều gốc (giữ nguyên hoa/thường của chunk_id)."""
    return _POINT_SUFFIX_RE.sub("", article_key(chunk_id))


class IndexMismatchError(RuntimeError):
    """Chỉ mục Chroma thiếu hoặc lệch với file chunk; sửa bằng lệnh nạp lại nêu trong thông báo."""


def rrf(rankings, k=RRF_K):
    """Reciprocal Rank Fusion: điểm = tổng 1/(k + hạng) qua các danh sách."""
    scores = {}
    for ranking in rankings:
        for rank, cid in enumerate(ranking, 1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda item: -item[1])


def make_reranker(model=RERANK_MODEL):
    """Tạo hàm chấm điểm cross-encoder: nhận (query, list[str]) trả list[float] (ưu tiên GPU FP16 nếu có CUDA)."""
    import torch
    from sentence_transformers import CrossEncoder
    from src.ingestion.index import detect_inference_device

    device = detect_inference_device()
    if device == "cuda":
        try:
            encoder = CrossEncoder(model, max_length=512, device="cuda", model_kwargs={"torch_dtype": torch.float16})
        except TypeError:
            encoder = CrossEncoder(model, max_length=512, device="cpu")
            encoder.model = encoder.model.half().to("cuda")
    else:
        encoder = CrossEncoder(model, max_length=512, device="cpu")
    return lambda query, texts: [float(s) for s in encoder.predict([(query, t) for t in texts])]


class Retriever:
    """Gộp BM25, dense, RRF và rerank sau một giao diện; các thành phần truyền qua tham số để test bằng đối tượng giả."""
    def __init__(self, chunks, bm25, dense, rerank=None, text_fn=embedding_text, *, parallel=True, early_exit=False):
        self.by_id = {c["chunk_id"]: c for c in chunks}
        # Bảng băm O(1) theo khóa Điều chữ hoa: khớp cả Dieu50A lẫn Dieu50a và bỏ qua biến thể fixed không có _Dieu<số>
        self._articles_by_key = {}
        for cid, c in self.by_id.items():
            base_id = _article_base_id(cid)
            if _ARTICLE_ID_RE.fullmatch(base_id):
                self._articles_by_key.setdefault(base_id.upper(), []).append(c)
        self.bm25, self.dense, self.rerank, self.text_fn = bm25, dense, rerank, text_fn
        self.parallel = parallel
        self.early_exit = early_exit
        self.early_exits = 0
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="retriever") if parallel else None

    def _hybrid_candidates(self, query, date):
        if self._executor is not None:
            fut_bm25 = self._executor.submit(self.bm25.search, query, CANDIDATES, date)
            fut_dense = self._executor.submit(self.dense.search, query, CANDIDATES, date)
            bm25_hits = fut_bm25.result()
            dense_hits = fut_dense.result()
        else:
            bm25_hits = self.bm25.search(query, CANDIDATES, date)
            dense_hits = self.dense.search(query, CANDIDATES, date)
        return [cid for cid, _ in bm25_hits], [cid for cid, _ in dense_hits]

    def search(self, query, k=5, date=None, mode="hybrid_rerank"):
        """Truy xuất top-k chunk theo chế độ chọn.

        Args:
            query: câu truy vấn; rỗng hoặc chỉ dấu câu thì trả [].
            k: số chunk trả về.
            date: ngày YYYY-MM-DD của tình huống; None chỉ lấy văn bản còn hiệu lực.
            mode: một trong MODES (bm25, dense, hybrid, hybrid_rerank).

        Returns:
            Danh sách chunk (dict) kèm `score`. Với hybrid_rerank, chỉ RERANK_TOP đầu được rerank,
            phần đuôi giữ thứ tự RRF nên `score` của phần đuôi chỉ có thứ tự là so sánh được.

        Raises:
            ValueError: mode hoặc date sai.
            IndexMismatchError: chỉ mục Chroma lệch với file chunk.
        """
        if mode not in MODES:
            raise ValueError(f"mode phải thuộc {MODES}, nhận {mode!r}")
        date = check_date(date)
        if not re.search(r"\w", query):
            return []  # rỗng hoặc chỉ dấu câu: không có gì để tìm
        if mode == "bm25":
            ranked = self.bm25.search(query, k, date)
        elif mode == "dense":
            ranked = self.dense.search(query, k, date)
        else:
            bm25_ids, dense_ids = self._hybrid_candidates(query, date)
            fused = rrf([bm25_ids, dense_ids])
            if mode == "hybrid":
                ranked = fused[:k]
            elif self.early_exit and self.rerank is not None and should_skip_rerank(bm25_ids, dense_ids, fused):
                self.early_exits += 1
                ranked = fused[:k]
            else:
                # phần đuôi chưa rerank vẫn giữ theo thứ tự RRF để độ sâu kết quả bằng các chế độ khác (so Recall@k công bằng);
                # điểm của phần đuôi là điểm RRF, chỉ có thứ tự là so sánh được
                ranked = (self._rerank(query, fused[:RERANK_TOP]) + fused[RERANK_TOP:])[:k]
        self._check_known([cid for cid, _ in ranked])
        return [{**self.by_id[cid], "score": score} for cid, score in ranked]

    def _check_known(self, ids):
        stale = [cid for cid in ids if cid not in self.by_id]
        if stale:
            raise IndexMismatchError(f"chỉ mục lệch với file chunk ({stale[0]}): chạy lại "
                                     "python -m src.ingestion.index --variant <biến thể> --rebuild")

    def _rerank(self, query, candidates):
        if self.rerank is None:
            raise RuntimeError("Retriever chưa có reranker cho mode hybrid_rerank")
        ids = [cid for cid, _ in candidates]
        self._check_known(ids)
        scores = self.rerank(query, [self.text_fn(self.by_id[cid]) for cid in ids]) if ids else []
        return sorted(zip(ids, scores), key=lambda item: -item[1])

    def get_article(self, law_id, number):
        """Toàn văn một Điều (tra cứu O(1), không phân biệt hoa/thường cho cả law_id và hậu tố chữ cái của Điều).

        Args:
            law_id: mã văn bản, không phân biệt hoa thường (vd BLDS2015, ND145_2020_NDCP).
            number: số Điều, dạng chuỗi hoặc số, không phân biệt hoa thường (vd 357, "50a", "50A").

        Returns:
            Chunk cấp Điều (chunk_id giữ nguyên khóa Điều gốc, content gồm dẫn nhập và các Khoản); None nếu không có.
        """
        key = f"{str(law_id).strip()}_DIEU{str(number).strip()}".upper()
        parts = self._articles_by_key.get(key)
        if not parts:
            return None
        canonical_id = _article_base_id(parts[0]["chunk_id"])
        normalized = [p if article_key(p["chunk_id"]) == canonical_id else {**p, "chunk_id": canonical_id}
                      for p in parts]
        return article_chunks(normalized)[0]


def load_retriever(variant="clause_header", embed=None, rerank=None, db_path=DB_PATH):
    """Dựng Retriever trên một biến thể đã nạp bằng `python -m src.ingestion.index --variant <variant>`.

    Args:
        variant: một khóa của VARIANTS (clause_header, clause_plain, article, fixed).
        embed, rerank: hàm embedding/rerank; None thì tải mô hình thật.
        db_path: thư mục ChromaDB.

    Raises:
        IndexMismatchError: chưa có chỉ mục hoặc số chunk trong Chroma khác file chunk (cần nạp lại với --rebuild).
    """
    file, collection, with_header = VARIANTS[variant]
    chunks = read_jsonl(PROCESSED_DIR / file)
    try:
        col = chromadb.PersistentClient(path=str(db_path)).get_collection(collection)
    except chromadb.errors.NotFoundError as e:
        raise IndexMismatchError(f"chưa có chỉ mục {collection} trong {db_path}: chạy "
                                 f"python -m src.ingestion.index --variant {variant} --rebuild") from e
    if col.count() != len(chunks):
        raise IndexMismatchError(f"chỉ mục {collection} có {col.count()} chunk, file chunk có {len(chunks)}: chạy lại "
                                 f"python -m src.ingestion.index --variant {variant} --rebuild")
    text_fn = embedding_text if with_header else (lambda c: c["content"])
    return Retriever(chunks, BM25Index(chunks, text_fn), DenseIndex(col, embed or make_embedder()),
                     rerank or make_reranker(), text_fn)


def load_fast_retriever(
    variant="clause_header",
    embed=None,
    rerank=None,
    db_path=DB_PATH,
    fts_dir=Path(".cache/fts5"),
    onnx_rerank_dir=None,
    early_exit=True,
):
    """Dựng Retriever tối ưu sản xuất: chỉ mục SQLite FTS5 bền vững, truy xuất song song và FastReranker.

    Khởi động ấm khi file FTS5 đã tồn tại trên đĩa chỉ tốn vài mili-giây thay vì ~21.5 giây như `BM25Index`.
    """
    file, collection, with_header = VARIANTS[variant]
    chunks = read_jsonl(PROCESSED_DIR / file)
    try:
        col = chromadb.PersistentClient(path=str(db_path)).get_collection(collection)
    except chromadb.errors.NotFoundError as e:
        raise IndexMismatchError(f"chưa có chỉ mục {collection} trong {db_path}: chạy "
                                 f"python -m src.ingestion.index --variant {variant} --rebuild") from e
    if col.count() != len(chunks):
        raise IndexMismatchError(f"chỉ mục {collection} có {col.count()} chunk, file chunk có {len(chunks)}: chạy lại "
                                 f"python -m src.ingestion.index --variant {variant} --rebuild")
    text_fn = embedding_text if with_header else (lambda c: c["content"])
    fts_path = Path(fts_dir) / f"{variant}.fts5.db"
    bm25 = PersistentFTS5BM25Index(chunks, text_fn, db_path=fts_path)
    fast_rerank = rerank if rerank is not None else FastReranker(model=RERANK_MODEL, onnx_model_dir=onnx_rerank_dir)
    return Retriever(
        chunks,
        bm25,
        DenseIndex(col, embed or make_embedder()),
        fast_rerank,
        text_fn,
        parallel=True,
        early_exit=early_exit,
    )
