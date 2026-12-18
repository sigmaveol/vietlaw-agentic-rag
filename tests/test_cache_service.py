"""Kiểm thử Bộ nhớ đệm đa tầng `EmbeddingLRUCache` và `VersionedResponseCache` (`TASK-013`)."""
from __future__ import annotations

import time
from pathlib import Path

from src.services import EmbeddingLRUCache, VersionedResponseCache
from src.storage.repositories import LegalRepository


def test_embedding_lru_cache_deduplicates_within_batch_and_across_calls() -> None:
    """`EmbeddingLRUCache` không gọi lại model cho câu hỏi lặp lại cả trong cùng lô lẫn khác lượt."""
    model_inputs: list[list[str]] = []

    def fake_embed(texts: list[str]) -> list[list[float]]:
        model_inputs.append(list(texts))
        return [[float(len(t)), 1.0] for t in texts]

    cache = EmbeddingLRUCache(fake_embed, maxsize=4)
    vecs_1 = cache(["Điều 357 BLDS", "Điều 357 BLDS", "Hợp đồng lao động"])
    assert len(vecs_1) == 3
    assert vecs_1[0] == vecs_1[1]
    assert model_inputs == [["Điều 357 BLDS", "Hợp đồng lao động"]]

    vecs_2 = cache(["  Điều 357 BLDS  "])
    assert vecs_2[0] == vecs_1[0]
    assert len(model_inputs) == 1
    assert cache.stats()["hits"] == 2


def test_versioned_response_cache_l1_l2_speed_and_atomic_corpus_invalidation(tmp_path: Path) -> None:
    """Trúng cache L1 & L2 trong `< 10 ms` và tự động miss ngay khi `rotate_corpus_version_hash()`."""
    repo = LegalRepository.from_url(f"sqlite:///{(tmp_path / 'meta.db').as_posix()}")
    repo.seed_reference_data()
    cache_db = tmp_path / "resp_cache.sqlite3"

    c1 = VersionedResponseCache(db_path=cache_db, repo=repo, max_ram_entries=32)
    payload = {"answer": "Lãi suất chậm trả không quá 20%/năm [BLDS2015_Dieu357_Khoan2].", "citations": ["BLDS2015_Dieu357_Khoan2"]}

    assert c1.get("Chậm trả tiền bị tính lãi thế nào?") is None
    c1.set("Chậm trả tiền bị tính lãi thế nào?", payload)

    # 1. L1 RAM hit (< 10 ms, chuẩn hóa khoảng trắng/hoa thường)
    t0 = time.perf_counter()
    hit_l1 = c1.get("  chậm trả   tiền bị tính lãi thế nào? ")
    l1_ms = (time.perf_counter() - t0) * 1000.0
    assert hit_l1 == payload
    assert l1_ms < 10.0
    assert c1.l1_hits == 1

    # 2. Mô phỏng khởi động lại tiến trình mới (RAM trống) -> đọc ấm từ L2 SQLite WAL trong < 10 ms
    c2 = VersionedResponseCache(db_path=cache_db, repo=repo, max_ram_entries=32)
    t1 = time.perf_counter()
    hit_l2 = c2.get("Chậm trả tiền bị tính lãi thế nào?")
    l2_ms = (time.perf_counter() - t1) * 1000.0
    assert hit_l2 == payload
    assert l2_ms < 10.0
    assert c2.l2_hits == 1

    # 3. Khi đồng bộ văn bản mới xoay corpus_version_hash -> cả c1 lẫn c2 tự động vô hiệu hóa kết quả cũ!
    repo.rotate_corpus_version_hash(reason="new_amendment_law_synced")
    assert c2.get("Chậm trả tiền bị tính lãi thế nào?") is None
    c1.close()
    c2.close()
