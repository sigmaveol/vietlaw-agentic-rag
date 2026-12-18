# TASK-015: Nâng cấp Tầng API — Gỡ Khóa Toàn cục & Mở Nhóm Endpoint `/api/v2/*` (SSE, Search, Docs, Graph, Sessions, Sync)

- **Task ID:** `TASK-015`
- **Epic / Milestone:** `M3`
- **Assigned Agent:** `Backend Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-014`

---

## 1. Mục tiêu (Goal)
Gỡ bỏ `threading.Lock()` toàn cục trên `/api/ask` (thay bằng Semaphore giới hạn đồng thời cấu hình được `max_concurrency`), giữ tương thích 100% API v1 (`/api/ask`, `/api/article/{law_id}/{article}`, `/health`), và bổ sung trọn bộ REST + SSE API v2 (`/api/v2/ask`, `/api/v2/ask/stream`, `/api/v2/search`, `/api/v2/taxonomy`, `/api/v2/documents/*`, `/api/v2/sessions/*`, `/api/v2/admin/sync/*`).

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope:**
  - `project-management/backups/*_TASK-015/*` `[NEW - sao lưu src/api/main.py và tests/test_api.py]`
  - `src/api/main.py` `[MODIFY]`
  - `src/api/v2/__init__.py` `[NEW]`
  - `src/api/v2/schemas.py` `[NEW]`
  - `src/api/v2/router.py` `[NEW]`
  - `tests/test_api.py` `[MODIFY - cập nhật kiểm thử đồng thời không khóa cứng 1 luồng và không nhiễu trace]`
  - `tests/test_api_v2.py` `[NEW]`
  - `project-management/tasks/TASK-015.md` `[MODIFY]`
- **Forbidden Scope:** Không chạm file ngoài danh sách; không chạy lệnh `git`.

## 3. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [x] 4 client gọi đồng thời `/api/ask` chạy song song thực sự (`peak >= 2`, thông lượng tăng gấp nhiều lần so với `PERF_BASELINE.md`) mà không nhiễm bẩn `trace`.
- [x] Toàn bộ endpoint v2 (`/api/v2/ask/stream` SSE, `/api/v2/search`, `/api/v2/documents/{id}/graph`, `/api/v2/sessions`, `/api/v2/admin/sync`) hoạt động chuẩn và có kiểm thử tự động.
- [x] `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_api.py tests/test_api_v2.py -q` pass 100%.

---

## 4. Báo cáo Thực thi của Agent (Execution Report)
- Đã sao lưu `src/api/main.py` và `tests/test_api.py` tại `project-management/backups/20261208_1641_TASK-015`.
- Đã thay `threading.Lock()` toàn cục trong `src/api/main.py` bằng `threading.BoundedSemaphore(max_concurrency)`, giữ nguyên 100% giao thức API v1 và mở trọn bộ endpoint `/api/v2/*` (`src/api/v2/{__init__,schemas,router}.py`).
- Kiểm thử: `pytest tests/test_api.py tests/test_api_v2.py tests/test_async_agent.py -q` -> `20 passed`.
