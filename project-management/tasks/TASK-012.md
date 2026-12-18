# TASK-012: Chỉ mục Từ khóa FTS5 Bền vững, Tối ưu Reranker CPU & Truy xuất Song song

- **Task ID:** `TASK-012`
- **Epic / Milestone:** `M3`
- **Assigned Agent:** `Performance Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-001 (DONE)`, `TASK-005 (DONE)`

---

## 1. Mục tiêu (Goal)
Giải quyết hai nút thắt truy xuất lớn nhất đã đo tại `PERF_BASELINE.md`:
1. Thay thế việc tách từ lại toàn bộ 4.853 khoản trên RAM mỗi lần bật server (`21.541 ms`) bằng chỉ mục **SQLite FTS5 bền vững trên đĩa** gắn mã băm SHA-256 của kho dữ liệu (khởi động ấm `< 10 ms`, tìm kiếm BM25 + lọc ngày hiệu lực ngay trong C).
2. Xây dựng `FastReranker` hỗ trợ cắt cửa sổ thông minh không làm mất nội dung 56 Điều dài (`BUG-06`), hỗ trợ `onnxruntime` CPU / cache điểm cặp `(query, chunk)` và cơ chế **RRF Consensus Early-Exit** khi kết quả đồng thuận cao, kết hợp chạy song song nhánh BM25 + Dense trong `Retriever`.

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope:**
  - `project-management/backups/*_TASK-012/*` `[NEW - sao lưu src/retrieval/retriever.py]`
  - `src/retrieval/fts_index.py` `[NEW]`
  - `src/retrieval/fast_reranker.py` `[NEW]`
  - `src/retrieval/retriever.py` `[MODIFY]`
  - `tests/test_fast_retriever.py` `[NEW]`
  - `project-management/tasks/TASK-012.md` `[MODIFY]`
- **Forbidden Scope:** Giữ tương thích 100% toàn bộ test hiện có trong `tests/test_retriever.py`; không chạy lệnh `git`.

## 3. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [x] Khởi tạo ấm `PersistentFTS5BM25Index` trên 4.853 khoản đạt `< 50 ms` (so với `21.541 ms` của `BM25Index` trên RAM).
- [x] `FastReranker` bảo toàn tiêu đề Điều + đoạn khớp cho Điều dài > 512 token, hỗ trợ Early-Exit và cache điểm cặp.
- [x] `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_fast_retriever.py tests/test_retriever.py -q` pass 100%.

---

## 4. Báo cáo Thực thi của Agent (Execution Report)
- Đã sao lưu `src/retrieval/retriever.py` tại `project-management/backups/20261208_1628_TASK-012`.
- Đã tạo `src/retrieval/fts_index.py` (`PersistentFTS5BM25Index` với SQLite FTS5 WAL + kiểm tra SHA-256 kho dữ liệu + `upsert_chunks`), `src/retrieval/fast_reranker.py` (`window_long_chunk_text`, `FastReranker`, `should_skip_rerank`) và nâng cấp `src/retrieval/retriever.py` chạy song song BM25 + Dense kèm `load_fast_retriever`.
- Kiểm thử: `pytest tests/test_fast_retriever.py tests/test_retriever.py -q` -> `22 passed`.
