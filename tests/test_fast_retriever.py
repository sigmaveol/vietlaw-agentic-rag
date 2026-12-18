"""Kiểm thử chỉ mục FTS5 bền vững, FastReranker và Retriever song song (`TASK-012`)."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from src.ingestion.index import embedding_text
from src.retrieval.fast_reranker import FastReranker, should_skip_rerank, window_long_chunk_text
from src.retrieval.fts_index import PersistentFTS5BM25Index
from src.retrieval.retriever import Retriever


def _sample_chunks() -> list[dict]:
    return [
        {
            "chunk_id": "BLLD2019_Dieu20_Khoan1",
            "law_id": "BLLD2019",
            "document": "Bộ luật Lao động 2019",
            "article": "Điều 20",
            "article_title": "Loại hợp đồng lao động",
            "clause": "Khoản 1",
            "content": "Hợp đồng lao động phải được giao kết theo một trong các loại không xác định thời hạn.",
            "effective_date": "2021-01-01",
            "expiry_date": None,
            "status": "Còn hiệu lực",
        },
        {
            "chunk_id": "BLLD2012_Dieu22_Khoan1",
            "law_id": "BLLD2012",
            "document": "Bộ luật Lao động 2012",
            "article": "Điều 22",
            "article_title": "Loại hợp đồng lao động",
            "clause": "Khoản 1",
            "content": "Hợp đồng lao động mùa vụ hoặc theo một công việc nhất định có thời hạn dưới 12 tháng.",
            "effective_date": "2013-05-01",
            "expiry_date": "2021-01-01",
            "status": "Hết hiệu lực",
        },
        {
            "chunk_id": "LUAT2027_Dieu1_Khoan1",
            "law_id": "LUAT2027",
            "document": "Luật Tương Lai 2027",
            "article": "Điều 1",
            "article_title": "Hợp đồng lao động số",
            "clause": "Khoản 1",
            "content": "Hợp đồng lao động điện tử thế hệ mới.",
            "effective_date": "2027-07-01",
            "expiry_date": None,
            "validity_status": "NOT_YET_EFFECTIVE",
        },
    ]


def test_persistent_fts5_cold_vs_warm_startup_and_temporal_filtering(tmp_path: Path) -> None:
    """FTS5 dựng lần đầu có `rebuilt=True`, mở ấm lần hai `< 50 ms` với `rebuilt=False`, lọc đúng ngày hiệu lực."""
    db_file = tmp_path / "test_fts5.db"
    chunks = _sample_chunks()
    simple_tok = lambda s: s.lower().split()

    cold = PersistentFTS5BM25Index(chunks, embedding_text, db_path=db_file, tokenize_fn=simple_tok)
    assert cold.rebuilt is True
    cold.close()

    t0 = time.perf_counter()
    warm = PersistentFTS5BM25Index(chunks, embedding_text, db_path=db_file, tokenize_fn=simple_tok)
    warm_ms = (time.perf_counter() - t0) * 1000.0
    assert warm.rebuilt is False
    assert warm_ms < 50.0

    # Hiện hành (today=2026-06-01): chỉ BLLD2019 được phép xuất hiện (BLLD2012 hết hiệu lực, LUAT2027 chưa có hiệu lực)
    hits_now = warm.search("hợp đồng lao động", k=10, date=None, today="2026-06-01")
    assert [cid for cid, _ in hits_now] == ["BLLD2019_Dieu20_Khoan1"]

    # Năm 2018: chỉ BLLD2012 có hiệu lực
    hits_2018 = warm.search("hợp đồng lao động", k=10, date="2018-06-01")
    assert [cid for cid, _ in hits_2018] == ["BLLD2012_Dieu22_Khoan1"]

    # Chế độ 'any' + từ khóa trùng toán tử FTS5 (OR / NOT / NEAR) không gây lỗi cú pháp
    hits_any = warm.search("hợp đồng OR NOT NEAR lao động", k=10, date="any")
    assert len(hits_any) == 3

    # Cập nhật gia tăng 1 chunk mới
    warm.upsert_chunks(
        [
            {
                "chunk_id": "BLDS2015_Dieu357_Khoan1",
                "law_id": "BLDS2015",
                "document": "Bộ luật Dân sự 2015",
                "article": "Điều 357",
                "article_title": "Trách nhiệm do chậm thực hiện nghĩa vụ trả tiền",
                "clause": "Khoản 1",
                "content": "Trường hợp bên có nghĩa vụ chậm trả tiền thì bên đó phải trả lãi.",
                "effective_date": "2017-01-01",
                "expiry_date": None,
                "status": "Còn hiệu lực",
            }
        ]
    )
    hits_blds = warm.search("chậm trả tiền lãi", k=5, date=None, today="2026-06-01")
    assert hits_blds and hits_blds[0][0] == "BLDS2015_Dieu357_Khoan1"
    warm.close()


def test_long_article_windowing_and_fast_reranker_pair_cache() -> None:
    """`window_long_chunk_text` giữ tiêu đề Điều + khoản cuối khớp truy vấn; `FastReranker` cache cặp điểm."""
    header = "Bộ luật Dân sự 2015 - Điều 651 - Người thừa kế theo pháp luật"
    filler = "\n".join(f"{i}. Quy định chung không liên quan {'a ' * 90}" for i in range(1, 8))
    tail_clause = "8. Hàng thừa kế thứ ba bao gồm cụ nội, cụ ngoại của người chết và chắt ruột."
    long_text = f"{header}\n{filler}\n{tail_clause}"
    assert len(long_text) > 1600

    windowed = window_long_chunk_text("hàng thừa kế thứ ba cụ nội cụ ngoại", long_text, max_chars=600)
    assert windowed.startswith(header)
    assert "Hàng thừa kế thứ ba" in windowed
    assert len(windowed) <= 600

    calls = 0

    def fake_scorer(query: str, texts: list[str]) -> list[float]:
        nonlocal calls
        calls += len(texts)
        return [1.0 if "thừa kế thứ ba" in t else 0.1 for t in texts]

    reranker = FastReranker(score_fn=fake_scorer, max_chars=600, cache_size=128)
    s1 = reranker("hàng thừa kế thứ ba cụ nội", [long_text, "Đoạn ngắn khác"])
    s2 = reranker("hàng thừa kế thứ ba cụ nội", [long_text, "Đoạn ngắn khác"])
    assert s1 == s2 == [1.0, 0.1]
    assert calls == 2
    assert reranker.cache_hits == 2


def test_parallel_retriever_and_rrf_consensus_early_exit() -> None:
    """Hai nhánh BM25 và Dense chạy song song thực sự; khi đồng thuận cao ở `early_exit=True` sẽ bỏ qua rerank."""
    barrier = threading.Barrier(2, timeout=2.0)

    class ConcurrentBranch:
        def __init__(self, ranking: list[tuple[str, float]]) -> None:
            self.ranking = ranking

        def search(self, query: str, k: int = 50, date: str | None = None) -> list[tuple[str, float]]:
            # Nếu không chạy song song trên 2 luồng khác nhau, Barrier(2) sẽ ném BrokenBarrierError!
            barrier.wait()
            return self.ranking[:k]

    chunks = _sample_chunks()
    rerank_called = 0

    def counting_rerank(query: str, texts: list[str]) -> list[float]:
        nonlocal rerank_called
        rerank_called += 1
        return [float(i) for i in range(len(texts))]

    agreed = [("BLLD2019_Dieu20_Khoan1", 10.0), ("BLLD2012_Dieu22_Khoan1", 5.0)]
    r = Retriever(
        chunks,
        ConcurrentBranch(agreed),
        ConcurrentBranch(agreed),
        rerank=counting_rerank,
        parallel=True,
        early_exit=True,
    )
    assert should_skip_rerank([c for c, _ in agreed], [c for c, _ in agreed], agreed) is True
    hits = r.search("hợp đồng lao động", k=2, mode="hybrid_rerank")
    assert [h["chunk_id"] for h in hits] == ["BLLD2019_Dieu20_Khoan1", "BLLD2012_Dieu22_Khoan1"]
    assert r.early_exits == 1
    assert rerank_called == 0
