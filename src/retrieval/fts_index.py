"""Chỉ mục từ khóa BM25 bền vững trên đĩa bằng SQLite FTS5 (`TASK-012`).

Thay thế việc tách từ lại toàn bộ 4.853 khoản bằng `underthesea` trên RAM mỗi lần bật server
(`21.541 ms` ở `PERF_BASELINE.md`) bằng cơ sở dữ liệu SQLite FTS5 chế độ WAL có đối chiếu
mã băm SHA-256 của kho dữ liệu. Khi kho không đổi, khởi tạo ấm chỉ mất vài mili-giây.
"""
from __future__ import annotations

import hashlib
import sqlite3
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from src.ingestion.index import OPEN_END
from src.retrieval.bm25 import tokenize
from src.retrieval.filters import ANY_DATE, _INVALID_STATUSES, _resolve_today, check_date


_FTS_SCHEMA_VERSION = "2"


def _date_to_int(iso_date: str | None, *, default: int) -> int:
    if not iso_date:
        return default
    return int(str(iso_date).replace("-", ""))


def _is_inactive_on_current(chunk: dict[str, Any]) -> int:
    """Đánh dấu các đoạn không được phép xuất hiện khi truy vấn hiệu lực hiện hành (`date=None`)."""
    eff = chunk.get("effective_date")
    if not eff:
        return 1
    raw_status = chunk.get("validity_status") or chunk.get("status")
    if isinstance(raw_status, str):
        norm = raw_status.strip()
        if norm in _INVALID_STATUSES or norm.upper() in _INVALID_STATUSES:
            return 1
    return 0


def compute_corpus_sha256(
    chunks: Sequence[dict[str, Any]],
    text_fn: Callable[[dict[str, Any]], str],
) -> str:
    """Tính mã băm SHA-256 tất định của danh sách chunk và cấu hình ghép văn bản."""
    digest = hashlib.sha256()
    fn_name = getattr(text_fn, "__qualname__", getattr(text_fn, "__name__", "custom"))
    digest.update(fn_name.encode("utf-8"))
    for c in chunks:
        record = (
            f"{c.get('chunk_id', '')}|"
            f"{c.get('effective_date', '')}|"
            f"{c.get('expiry_date', '')}|"
            f"{c.get('validity_status') or c.get('status', '')}|"
            f"{c.get('document', '')}|{c.get('article', '')}|"
            f"{c.get('article_title', '')}|{c.get('clause', '')}|"
            f"{c.get('content', '')}\n"
        )
        digest.update(record.encode("utf-8"))
    return digest.hexdigest()


class PersistentFTS5BM25Index:
    """Chỉ mục từ khóa BM25 lưu bền vững bằng SQLite FTS5, an toàn đa luồng và lọc ngày hiệu lực ngay trong SQL."""

    def __init__(
        self,
        chunks: Sequence[dict[str, Any]],
        text_fn: Callable[[dict[str, Any]], str] = lambda c: c["content"],
        *,
        db_path: str | Path = Path(".cache/fts5/clause_header.fts5.db"),
        rebuild: bool = False,
        tokenize_fn: Callable[[str], list[str]] = tokenize,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.text_fn = text_fn
        self.tokenize_fn = tokenize_fn
        self._local = threading.local()
        self._write_lock = threading.Lock()
        self.corpus_sha256 = compute_corpus_sha256(chunks, text_fn)
        self.rebuilt = False

        # Đường nhanh khi mở ấm: chỉ mở kết nối đọc nhẹ kiểm tra 2 dòng index_meta (tránh PRAGMA ghi + DDL fsync trên Windows NTFS)
        if not rebuild and self.db_path.exists() and self.db_path.stat().st_size > 0:
            try:
                rconn = self._read_connection()
                rows = dict(
                    rconn.execute(
                        "SELECT key, value FROM index_meta "
                        "WHERE key IN ('corpus_sha256', 'chunk_count', 'schema_version');"
                    ).fetchall()
                )
                if (
                    rows.get("schema_version") == _FTS_SCHEMA_VERSION
                    and rows.get("corpus_sha256") == self.corpus_sha256
                    and rows.get("chunk_count") == str(len(chunks))
                ):
                    return
            except sqlite3.Error:
                self.close()

        self.close()
        with self._write_connection() as conn:
            self._ensure_schema(conn)
            stored_ver = self._get_meta(conn, "schema_version")
            stored_hash = self._get_meta(conn, "corpus_sha256")
            stored_count = self._get_meta(conn, "chunk_count")
            if (
                rebuild
                or stored_ver != _FTS_SCHEMA_VERSION
                or stored_hash != self.corpus_sha256
                or stored_count != str(len(chunks))
            ):
                if stored_ver != _FTS_SCHEMA_VERSION:
                    conn.execute("DROP TABLE IF EXISTS fts_chunks;")
                    self._ensure_schema(conn)
                self._rebuild_all(conn, chunks)
                self.rebuilt = True

    @classmethod
    def open_incremental(
        cls,
        db_path: str | Path = Path(".cache/fts5/synced_v2.fts5.db"),
        *,
        text_fn: Callable[[dict[str, Any]], str] = lambda c: c["content"],
        tokenize_fn: Callable[[str], list[str]] = tokenize,
    ) -> PersistentFTS5BM25Index:
        """Mở (hoặc khởi tạo rỗng) chỉ mục FTS5 gia tăng để `upsert_chunks` mà không xóa dữ liệu đã nạp."""
        obj = cls.__new__(cls)
        obj.db_path = Path(db_path)
        obj.db_path.parent.mkdir(parents=True, exist_ok=True)
        obj.text_fn = text_fn
        obj.tokenize_fn = tokenize_fn
        obj._local = threading.local()
        obj._write_lock = threading.Lock()
        obj.corpus_sha256 = "incremental"
        obj.rebuilt = False
        with obj._write_connection() as conn:
            obj._ensure_schema(conn)
            stored_ver = obj._get_meta(conn, "schema_version")
            if stored_ver != _FTS_SCHEMA_VERSION:
                conn.execute("DROP TABLE IF EXISTS fts_chunks;")
                obj._ensure_schema(conn)
                conn.execute(
                    "INSERT OR REPLACE INTO index_meta(key, value) VALUES "
                    "('schema_version', ?), ('corpus_sha256', 'incremental');",
                    (_FTS_SCHEMA_VERSION,),
                )
        return obj

    def _write_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _read_connection(self) -> sqlite3.Connection:
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
            conn.execute("PRAGMA query_only=ON;")
            self._local.conn = conn
        return conn

    @staticmethod
    def _ensure_schema(conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS index_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS chunk_meta (
                rowid INTEGER PRIMARY KEY,
                chunk_id TEXT NOT NULL UNIQUE,
                effective_from INTEGER NOT NULL,
                effective_to INTEGER NOT NULL,
                inactive_on_current INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS ix_chunk_meta_validity
                ON chunk_meta(inactive_on_current, effective_from, effective_to);
            CREATE VIRTUAL TABLE IF NOT EXISTS fts_chunks USING fts5(
                chunk_id UNINDEXED,
                tokens,
                tokenize="unicode61 tokenchars '_'"
            );
            """
        )

    @staticmethod
    def _get_meta(conn: sqlite3.Connection, key: str) -> str | None:
        row = conn.execute("SELECT value FROM index_meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def _rebuild_all(self, conn: sqlite3.Connection, chunks: Sequence[dict[str, Any]]) -> None:
        meta_rows: list[tuple[int, str, int, int, int]] = []
        fts_rows: list[tuple[int, str, str]] = []
        for idx, chunk in enumerate(chunks, start=1):
            cid = chunk["chunk_id"]
            eff_from = _date_to_int(chunk.get("effective_date"), default=0)
            eff_to = _date_to_int(chunk.get("expiry_date"), default=OPEN_END)
            inactive = _is_inactive_on_current(chunk)
            tok_str = " ".join(self.tokenize_fn(self.text_fn(chunk)))
            meta_rows.append((idx, cid, eff_from, eff_to, inactive))
            fts_rows.append((idx, cid, tok_str))

        with conn:
            conn.execute("DELETE FROM chunk_meta;")
            conn.execute("DELETE FROM fts_chunks;")
            conn.executemany(
                "INSERT INTO chunk_meta(rowid, chunk_id, effective_from, effective_to, inactive_on_current) "
                "VALUES (?, ?, ?, ?, ?);",
                meta_rows,
            )
            conn.executemany(
                "INSERT INTO fts_chunks(rowid, chunk_id, tokens) VALUES (?, ?, ?);",
                fts_rows,
            )
            conn.execute(
                "INSERT OR REPLACE INTO index_meta(key, value) VALUES "
                "('schema_version', ?), ('corpus_sha256', ?), ('chunk_count', ?);",
                (_FTS_SCHEMA_VERSION, self.corpus_sha256, str(len(chunks))),
            )

    def upsert_chunks(self, chunks: Sequence[dict[str, Any]]) -> int:
        """Cập nhật gia tăng một lô chunk vào chỉ mục FTS5 mà không phải tách từ lại toàn bộ kho."""
        if not chunks:
            return 0
        with self._write_lock, self._write_connection() as conn:
            with conn:
                for chunk in chunks:
                    cid = chunk["chunk_id"]
                    existing = conn.execute("SELECT rowid FROM chunk_meta WHERE chunk_id = ?", (cid,)).fetchone()
                    if existing:
                        rowid = int(existing[0])
                        conn.execute("DELETE FROM fts_chunks WHERE rowid = ?", (rowid,))
                        conn.execute("DELETE FROM chunk_meta WHERE rowid = ?", (rowid,))
                    eff_from = _date_to_int(chunk.get("effective_date"), default=0)
                    eff_to = _date_to_int(chunk.get("expiry_date"), default=OPEN_END)
                    inactive = _is_inactive_on_current(chunk)
                    tok_str = " ".join(self.tokenize_fn(self.text_fn(chunk)))
                    cur = conn.execute(
                        "INSERT INTO chunk_meta(chunk_id, effective_from, effective_to, inactive_on_current) "
                        "VALUES (?, ?, ?, ?);",
                        (cid, eff_from, eff_to, inactive),
                    )
                    conn.execute(
                        "INSERT INTO fts_chunks(rowid, chunk_id, tokens) VALUES (?, ?, ?);",
                        (cur.lastrowid, cid, tok_str),
                    )
                total = conn.execute("SELECT COUNT(*) FROM chunk_meta").fetchone()[0]
                conn.execute(
                    "INSERT OR REPLACE INTO index_meta(key, value) VALUES ('chunk_count', ?);",
                    (str(total),),
                )
        return len(chunks)

    def search(self, query: str, k: int = 50, date: str | None = None, *, today: str | None = None) -> list[tuple[str, float]]:
        """Tìm kiếm BM25 trên FTS5 kết hợp lọc khoảng hiệu lực tại `date`.

        Args:
            query: Câu truy vấn tiếng Việt.
            k: Số lượng ứng viên tối đa cần lấy.
            date: Ngày `YYYY-MM-DD` của sự việc; `None` chỉ lấy văn bản đang có hiệu lực; `'any'` lấy mọi phiên bản.
            today: Ngày tham chiếu tùy chọn cho kiểm thử tất định khi `date=None`.

        Returns:
            Danh sách `(chunk_id, bm25_score)` sắp giảm dần theo điểm dương.
        """
        date = check_date(date)
        tokens = self.tokenize_fn(query)
        if not tokens or k <= 0:
            return []

        # Bọc từng token trong dấu nháy kép để từ khóa trùng toán tử FTS5 (AND/OR/NOT/NEAR) không gây lỗi cú pháp
        unique_terms = list(dict.fromkeys(t.replace('"', "") for t in tokens if t.replace('"', "")))
        if not unique_terms:
            return []
        match_expr = " OR ".join(f'"{term}"' for term in unique_terms)

        conn = self._read_connection()
        if date == ANY_DATE:
            rows = conn.execute(
                """
                SELECT fts_chunks.chunk_id, -bm25(fts_chunks) AS score
                FROM fts_chunks
                WHERE fts_chunks MATCH ?
                ORDER BY score DESC
                LIMIT ?;
                """,
                (match_expr, k),
            ).fetchall()
        elif date is None:
            ref_int = _date_to_int(_resolve_today(today), default=0)
            # Dùng CTE MATERIALIZED + CROSS JOIN để ép SQLite chạy FTS5 MATCH đúng 1 lần làm vòng ngoài,
            # sau đó tra khóa chính integer rowid sang chunk_meta trong O(1) thay vì quét ngược bảng chunk_meta
            rows = conn.execute(
                """
                WITH matched AS MATERIALIZED (
                    SELECT rowid, chunk_id, -bm25(fts_chunks) AS score
                    FROM fts_chunks
                    WHERE fts_chunks MATCH ?
                )
                SELECT matched.chunk_id, matched.score
                FROM matched
                CROSS JOIN chunk_meta AS m ON m.rowid = matched.rowid
                WHERE m.inactive_on_current = 0
                  AND m.effective_from <= ?
                  AND m.effective_to > ?
                ORDER BY matched.score DESC
                LIMIT ?;
                """,
                (match_expr, ref_int, ref_int, k),
            ).fetchall()
        else:
            ref_int = _date_to_int(date, default=0)
            rows = conn.execute(
                """
                WITH matched AS MATERIALIZED (
                    SELECT rowid, chunk_id, -bm25(fts_chunks) AS score
                    FROM fts_chunks
                    WHERE fts_chunks MATCH ?
                )
                SELECT matched.chunk_id, matched.score
                FROM matched
                CROSS JOIN chunk_meta AS m ON m.rowid = matched.rowid
                WHERE m.effective_from > 0
                  AND m.effective_from <= ?
                  AND m.effective_to > ?
                ORDER BY matched.score DESC
                LIMIT ?;
                """,
                (match_expr, ref_int, ref_int, k),
            ).fetchall()

        return [(str(cid), float(score)) for cid, score in rows if float(score) > 0.0]

    def close(self) -> None:
        """Đóng kết nối đọc trên luồng hiện tại (hữu ích khi dọn file tạm trên Windows)."""
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None
