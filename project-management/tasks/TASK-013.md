# TASK-013: Multi-Tier Caching (Versioned Response Cache + Query Embedding LRU Cache)

- **Task ID:** `TASK-013`
- **Epic / Milestone:** `M3`
- **Assigned Agent:** `Performance Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-012`

---

## 1. Mục tiêu (Goal)
Xây dựng `src/services/cache_service.py` gồm `EmbeddingLRUCache` (tái sử dụng vector nhúng câu hỏi, tránh tính lại BGE-M3) và `VersionedResponseCache` 2 tầng (L1 RAM LRU + L2 SQLite WAL) tự động vô hiệu hóa nguyên tử khi `corpus_version_hash` thay đổi sau mỗi đợt đồng bộ dữ liệu pháp luật mới.

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope:**
  - `src/services/cache_service.py` `[NEW]`
  - `src/services/__init__.py` `[MODIFY]`
  - `tests/test_cache_service.py` `[NEW]`
  - `project-management/tasks/TASK-013.md` `[MODIFY]`
- **Forbidden Scope:** Không chạm file ngoài danh sách; không chạy lệnh `git`.

## 3. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [x] Trúng cache phản hồi trong `< 10 ms`; xoay `corpus_version_hash` tự động làm miss bản ghi cũ mà không trả kết quả lỗi thời hiệu lực.
- [x] `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_cache_service.py -q` pass 100%.

---

## 4. Báo cáo Thực thi của Agent (Execution Report)
- Đã triển khai `EmbeddingLRUCache` và `VersionedResponseCache` (L1 RAM + L2 SQLite WAL gắn với `corpus_version_hash`) tại `src/services/cache_service.py` và export qua `src/services/__init__.py`.
- Kiểm thử: `pytest tests/test_cache_service.py -q` -> `2 passed`.
