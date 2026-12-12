"""Dịch vụ bộ nhớ đệm đa tầng (`TASK-013`):

1. `EmbeddingLRUCache`: tái sử dụng vector nhúng câu hỏi (BGE-M3 / OpenAI), khử trùng lặp cả trong lô
   và xuyên truy vấn một cách an toàn đa luồng.
2. `VersionedResponseCache`: bộ nhớ đệm câu trả lời 2 tầng (L1 RAM LRU + L2 SQLite WAL) gắn trực tiếp
   với `corpus_version_hash` của `LegalRepository` để tự động vô hiệu hóa nguyên tử `O(1)` ngay khi
   có văn bản pháp luật mới hoặc thay đổi trạng thái hiệu lực.
"""
from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
import threading
import time
import unicodedata
import uuid
from collections import OrderedDict
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any


def normalize_cache_query(text: str) -> str:
    """Chuẩn hóa NFC, chữ thường và gộp khoảng trắng để tăng tỷ lệ trúng cache mà không đổi nghĩa."""
    return " ".join(unicodedata.normalize("NFC", text or "").strip().lower().split())


class EmbeddingLRUCache:
    """Bộ bọc hàm embedding có cache LRU an toàn đa luồng, tương thích trực tiếp với `DenseIndex`."""

    def __init__(
        self,
        embed_fn: Callable[[list[str]], list[list[float]]],
        *,
        maxsize: int = 2048,
    ) -> None:
        self.embed_fn = embed_fn
        self.maxsize = max(1, int(maxsize))
        self._lock = threading.Lock()
        self._cache: OrderedDict[str, list[float]] = OrderedDict()
        self.hits = 0
        self.misses = 0

    def __call__(self, texts: Sequence[str]) -> list[list[float]]:
        """Nhận danh sách văn bản cần nhúng, chỉ gọi model cho các chuỗi chưa có trong LRU."""
        if not texts:
            return []

        norm_keys = [unicodedata.normalize("NFC", t or "").strip() for t in texts]
        results: list[list[float] | None] = [None] * len(texts)
        missing_map: dict[str, list[int]] = {}
        missing_inputs: dict[str, str] = {}

        with self._lock:
            for idx, key in enumerate(norm_keys):
                vec = self._cache.get(key)
                if vec is not None:
                    self._cache.move_to_end(key)
                    results[idx] = list(vec)
                    self.hits += 1
                elif key in missing_map:
                    # Khử trùng lặp ngay trong cùng một lô: chỉ tính model 1 lần, phần tử trùng được tính là hit
                    missing_map[key].append(idx)
                    self.hits += 1
                else:
                    self.misses += 1
                    missing_map[key] = [idx]
                    missing_inputs[key] = texts[idx]

        if missing_inputs:
            ordered_keys = list(missing_inputs.keys())
            ordered_raw = [missing_inputs[k] for k in ordered_keys]
            computed = self.embed_fn(ordered_raw)
            with self._lock:
                for key, vec in zip(ordered_keys, computed):
                    clean_vec = [float(x) for x in vec]
                    self._cache[key] = clean_vec
                    self._cache.move_to_end(key)
                    while len(self._cache) > self.maxsize:
                        self._cache.popitem(last=False)
                    for idx in missing_map[key]:
                        results[idx] = list(clean_vec)

        return [r if r is not None else [] for r in results]

    def clear(self) -> None:
        """Xóa toàn bộ vector đang lưu trên RAM."""
        with self._lock:
            self._cache.clear()

    def stats(self) -> dict[str, Any]:
        """Thống kê hiệu quả bộ nhớ đệm vector."""
        with self._lock:
            total = self.hits + self.misses
            return {
                "size": len(self._cache),
                "maxsize": self.maxsize,
                "hits": self.hits,
                "misses": self.misses,
                "hit_rate": round(self.hits / total, 4) if total else 0.0,
            }


class VersionedResponseCache:
    """Bộ nhớ đệm phản hồi 2 tầng (L1 RAM + L2 SQLite WAL) tự động vô hiệu hóa theo `corpus_version_hash`."""

    def __init__(
        self,
        *,
        db_path: str | Path | None = Path(".cache/response_cache.sqlite3"),
        repo: Any | None = None,
        version_provider: Callable[[], str] | None = None,
        max_ram_entries: int = 512,
        ttl_seconds: float = 86400.0,
    ) -> None:
        self.db_path = Path(db_path) if db_path is not None else None
        if self.db_path is not None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.repo = repo
        self._version_provider = version_provider
        self._local_version = "static_v1"
        self.max_ram_entries = max(1, int(max_ram_entries))
        self.ttl_seconds = float(ttl_seconds)

        self._ram_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._local = threading.local()
        self._l1: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
        self.l1_hits = 0
        self.l2_hits = 0
        self.misses = 0

        if self.db_path is not None:
            with self._write_conn() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS response_cache (
                        cache_key TEXT PRIMARY KEY,
                        corpus_version TEXT NOT NULL,
                        expires_at REAL NOT NULL,
                        created_at REAL NOT NULL,
                        payload_json TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS ix_response_cache_ver_exp
                        ON response_cache(corpus_version, expires_at);
                    """
                )

    def _write_conn(self) -> sqlite3.Connection:
        assert self.db_path is not None
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _read_conn(self) -> sqlite3.Connection:
        assert self.db_path is not None
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
            conn.execute("PRAGMA query_only=ON;")
            self._local.conn = conn
        return conn

    def current_corpus_version(self) -> str:
        """Lấy mã phiên bản kho dữ liệu hiện hành từ `version_provider` hoặc `LegalRepository`."""
        if self._version_provider is not None:
            return str(self._version_provider())
        if self.repo is not None and hasattr(self.repo, "get_corpus_version_hash"):
            return str(self.repo.get_corpus_version_hash())
        return self._local_version

    def make_key(
        self,
        question: str,
        *,
        config: str = "full",
        date_policy: str = "event",
        event_date: str | None = None,
        domain_filter: str | None = None,
        corpus_version: str | None = None,
    ) -> str:
        """Tạo khóa SHA-256 gắn chặt với ngữ cảnh truy vấn và phiên bản kho luật."""
        ver = corpus_version or self.current_corpus_version()
        norm_q = normalize_cache_query(question)
        raw = f"{norm_q}|{config}|{date_policy}|{event_date or ''}|{domain_filter or ''}|{ver}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(
        self,
        question: str,
        *,
        config: str = "full",
        date_policy: str = "event",
        event_date: str | None = None,
        domain_filter: str | None = None,
    ) -> dict[str, Any] | None:
        """Đọc câu trả lời đã lưu từ L1 RAM hoặc L2 SQLite; trả `None` nếu chưa có hoặc đã hết hạn/đổi phiên bản."""
        ver = self.current_corpus_version()
        key = self.make_key(
            question,
            config=config,
            date_policy=date_policy,
            event_date=event_date,
            domain_filter=domain_filter,
            corpus_version=ver,
        )
        now = time.time()

        with self._ram_lock:
            entry = self._l1.get(key)
            if entry is not None:
                expires_at, payload = entry
                if expires_at > now:
                    self._l1.move_to_end(key)
                    self.l1_hits += 1
                    return copy.deepcopy(payload)
                self._l1.pop(key, None)

        if self.db_path is not None:
            row = self._read_conn().execute(
                "SELECT expires_at, payload_json FROM response_cache WHERE cache_key = ? AND expires_at > ?",
                (key, now),
            ).fetchone()
            if row is not None:
                expires_at = float(row[0])
                payload = json.loads(row[1])
                with self._ram_lock:
                    self._l1[key] = (expires_at, payload)
                    self._l1.move_to_end(key)
                    while len(self._l1) > self.max_ram_entries:
                        self._l1.popitem(last=False)
                    self.l2_hits += 1
                return copy.deepcopy(payload)

        with self._ram_lock:
            self.misses += 1
        return None

    def set(
        self,
        question: str,
        payload: dict[str, Any],
        *,
        config: str = "full",
        date_policy: str = "event",
        event_date: str | None = None,
        domain_filter: str | None = None,
    ) -> str:
        """Ghi câu trả lời vào đồng thời L1 RAM và L2 SQLite WAL."""
        ver = self.current_corpus_version()
        key = self.make_key(
            question,
            config=config,
            date_policy=date_policy,
            event_date=event_date,
            domain_filter=domain_filter,
            corpus_version=ver,
        )
        now = time.time()
        expires_at = now + self.ttl_seconds
        stored = copy.deepcopy(payload)

        with self._ram_lock:
            self._l1[key] = (expires_at, stored)
            self._l1.move_to_end(key)
            while len(self._l1) > self.max_ram_entries:
                self._l1.popitem(last=False)

        if self.db_path is not None:
            serialized = json.dumps(stored, ensure_ascii=False)
            with self._write_lock, self._write_conn() as conn:
                with conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO response_cache"
                        "(cache_key, corpus_version, expires_at, created_at, payload_json) "
                        "VALUES (?, ?, ?, ?, ?);",
                        (key, ver, expires_at, now, serialized),
                    )
        return key

    def invalidate_all(self, *, reason: str = "manual_invalidate") -> str:
        """Vô hiệu hóa nguyên tử toàn bộ cache hiện tại bằng cách xoay phiên bản kho dữ liệu."""
        with self._ram_lock:
            self._l1.clear()
        if self.repo is not None and hasattr(self.repo, "rotate_corpus_version_hash"):
            return str(self.repo.rotate_corpus_version_hash(reason=reason))
        self._local_version = f"v_{uuid.uuid4().hex}"
        return self._local_version

    def stats(self) -> dict[str, Any]:
        """Thống kê tỷ lệ trúng L1/L2 và phiên bản kho dữ liệu hiện tại."""
        with self._ram_lock:
            total = self.l1_hits + self.l2_hits + self.misses
            hits = self.l1_hits + self.l2_hits
            return {
                "corpus_version": self.current_corpus_version(),
                "l1_size": len(self._l1),
                "l1_hits": self.l1_hits,
                "l2_hits": self.l2_hits,
                "misses": self.misses,
                "hit_rate": round(hits / total, 4) if total else 0.0,
            }

    def close(self) -> None:
        """Đóng kết nối SQLite đọc trên luồng hiện tại."""
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None
