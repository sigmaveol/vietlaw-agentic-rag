# BÁO CÁO KIỂM ĐỊNH ĐỘC LẬP & NGHIỆM THU GATE MILESTONE 3 (`TASK-010` → `TASK-015`)

- **Ngày kiểm định:** 2026-12-14
- **Người điều phối & Kiểm định:** Tech Lead Agent & QA Verification Suite
- **Phạm vi kiểm định:** `TASK-010` (Trích xuất 10 quan hệ pháp lý), `TASK-011` (Dịch vụ Đồ thị Tri thức Pháp luật & Graph-Enhanced RAG), `TASK-012` (Chỉ mục SQLite FTS5 bền vững, `FastReranker` & `Retriever` song song), `TASK-013` (`EmbeddingLRUCache` & `VersionedResponseCache` 2 tầng), `TASK-014` (`ContextVar` LLM, `fast_router.py`, Confidence-Gated Grade & `Agent.stream()`), `TASK-015` (API đồng thời & trọn bộ `/api/v2/*` REST + SSE).
- **Kết luận Gate M3:** **ĐẠT (PASS 100%) — Sẵn sàng trình Project Owner nghiệm thu Gate M3 để mở khóa Milestone 4 (`TASK-016` → `TASK-018`).**

---

## 1. Kết quả Bộ Kiểm thử Tự động Toàn Dự án (`pytest -q`)

- **Lệnh thực thi:** `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" -q`
- **Kết quả:** **`465 passed, 19 skipped, 0 failed`** (`73,34s` trên Windows 11 / Python `3.14.6`).
- **Số lượng bài kiểm thử tăng thêm qua các Milestone:**
  - Đường cơ sở ban đầu: `373 passed, 1 failed`
  - Gate M1: `406 passed, 0 failed` (`+33` test)
  - Gate M2: `452 passed, 0 failed` (`+46` test)
  - **Gate M3:** **`465 passed, 0 failed`** (`+13` bài test tích hợp đa luồng, FTS5, Đồ thị Tri thức, Multi-tier Cache & SSE Streaming chiều sâu).

---

## 2. Kết quả Đo Benchmark Hiệu năng Thực tế Trước – Sau (`PERF_M3.md` vs `PERF_BASELINE.md`)

Đo trực tiếp trên cùng cấu hình phần cứng `11th Gen Intel Core i5-11400H @ 2.70GHz (12 luồng)`, `15.78 GB RAM`, kho dữ liệu thật **4.853 khoản / 1.693 Điều** và `chroma_db/legal_chunks`:

| Metric ID | Hạng mục đo | Trước tối ưu (Baseline Mean / p50) | Sau Milestone 3 (Current Mean / p50) | Hệ số Cải thiện Thực đo |
|---|---|---:|---:|---:|
| `bm25_init_clause_header` | Khởi tạo chỉ mục từ khóa 4.853 khoản (ấm với FTS5 SHA-256) | `21.541,45 ms` / `21.501,49 ms` | **`38,55 ms` / `33,64 ms`** | **Nhanh gấp `558,85x` (Mean) / `639,18x` (p50)** |
| `retriever_get_article` | Tra cứu trực tiếp toàn văn Điều (`O(1)` hash) | `3,14 ms` / `3,13 ms` | **`0,015 ms` / `0,013 ms`** | **Nhanh gấp `209,20x` (Mean) / `240,77x` (p50) (`65.427 RPS`)** |
| `api_ask_concurrent_4_clients` | `POST /api/ask` — 4 clients gọi đồng thời (`SlowAgent 100 ms`) | `256,09 ms` (`9,76 RPS`, `peak=1`) | **`108,13 ms` (`35,17 RPS`, `peak=4`)** | **Giảm `57,78%` độ trễ (`2,37x`), thông lượng tăng `3,61x`** |
| `api_ask_concurrent_4_queue_wait` | Thời gian chờ xếp hàng khóa API (4 clients đồng thời) | `154,70 ms` / `154,53 ms` | **`5,34 ms` / `4,38 ms`** | **Giảm `96,55%` chờ khóa (`28,99x` Mean / `35,26x` p50)** |
| `api_article_http_get` | `GET /api/article/{law_id}/{article}` qua HTTP | `5,21 ms` (`191,9 RPS`) | **`2,18 ms` (`457,9 RPS`)** | **Nhanh gấp `2,39x`** |
| `fast_pre_route_tier1` | Định tuyến nhanh Tier 1 (`direct` / `out_of_scope`, 0 LLM) | `2.672,83 ms` (nút LLM `route`) | **`0,02 ms` (`42.668 RPS`)** | **Loại bỏ 1 lượt gọi LLM + 4,2s chờ RPM cho câu rõ ràng** |
| `response_cache_l1_hit` | Trúng `VersionedResponseCache` tầng L1 (RAM LRU) | `16.338,39 ms` (`agent_full` compute) | **`0,02 ms` (`40.021 RPS`)** | **Phản hồi tức thời `< 0,1 ms`, tự vô hiệu hóa khi xoay `corpus_version_hash`** |
| `response_cache_l2_hit` | Trúng `VersionedResponseCache` tầng L2 (SQLite WAL trên đĩa) | `16.338,39 ms` (`agent_full` compute) | **`0,08 ms` (`11.799 RPS`)** | **Bền vững sau khi khởi động lại server (`< 0,1 ms`)** |

---

## 3. Kiểm toán Sao lưu SHA-256, Vùng Đóng băng & Quy tắc An toàn

1. **Sao lưu nhị phân SHA-256 trước mọi chỉnh sửa file hiện hữu:**
   - `project-management/backups/20261208_1626_TASK-010/` (`src/nlp/__init__.py`)
   - `project-management/backups/20261208_1628_TASK-012/` (`src/retrieval/retriever.py`)
   - `project-management/backups/20261208_1638_TASK-014/` (`src/generation/llm.py`, `src/agent/nodes.py`, `src/agent/graph.py`, `src/agent/run.py`)
   - `project-management/backups/20261208_1641_TASK-015/` (`src/api/main.py`, `tests/test_api.py`)
   - `project-management/backups/20261214_0231_GATE-M3-PERF/` (`eval/benchmark_perf.py`)
2. **Tuân thủ vùng tài sản đóng băng (Frozen Assets):**
   - `src/generation/prompts.py`: **KHÔNG CHỈNH SỬA** (`DEBT-02` được xử lý sạch qua `select_candidate_laws` trong `src/agent/fast_router.py`).
   - `eval/results/*`, `eval/test_cases.json`, `eval/manual_cases.json`, `docs/report/*`, `data/raw/*`, `data/structured/*`, `data/processed/*`: **`0` thay đổi**.
3. **Chính sách No-Git:** **`0` lệnh Git** được thực thi trong toàn bộ phiên làm việc.
4. **Các lỗi kỹ thuật thực tế đã phát hiện và triệt tiêu trong quá trình kiểm định Gate M3:**
   - Xung đột `ContextVar.reset(token)` khi phát generator qua `Starlette iterate_in_threadpool` (mỗi bước `next()` chạy trong một bản sao `Context` mới) -> đã đóng gói `llm_trace_scope(ctx)` quanh từng bước `next(stream_iter)` và `yield` bên ngoài scope.
   - Xung đột `PermissionError: [WinError 5]` của `MoveFileExW` trên Windows NTFS khi 4 luồng cùng ghi nguyên tử một file cache SHA-256 trùng nội dung -> đã khóa ghi bằng `_cache_io_lock` và dọn file tạm an toàn.
   - Bẫy kế hoạch truy vấn ngược bảng `JOIN chunk_meta` của SQLite FTS5 (`8.205 ms`) -> đã ép thứ tự bằng `WITH matched AS MATERIALIZED (...) CROSS JOIN chunk_meta` + `tokenize="unicode61 tokenchars '_'"`, kéo độ trễ xuống `38,42 ms`.
