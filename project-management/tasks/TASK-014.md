# TASK-014: Tác tử Đa luồng An toàn (`ContextVar`), Two-Tier Fast Router, Confidence-Gated Grade & Streaming

- **Task ID:** `TASK-014`
- **Epic / Milestone:** `M3`
- **Assigned Agent:** `Backend Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-011`, `TASK-013`

---

## 1. Mục tiêu (Goal)
Nâng cấp tầng LLM và LangGraph Agent để phục vụ song song đa người dùng không nghẽn cổ chai và phát token thời gian thực:
1. Tách bộ đếm `requests`, `calls`, `waited` trong `LLM` sang `contextvars.ContextVar` theo từng lượt chạy (`trace` không bị lẫn giữa các luồng đồng thời) và bổ sung `stream_chat()`.
2. Xây dựng `src/agent/fast_router.py` (Two-Tier Router: Tier 1 bắt ngay câu hỏi `direct` / `out_of_scope` rõ ràng và trích ngày tiếng Việt trong `< 1 ms` không tốn LLM; Tier 2 lọc top văn bản ứng viên trước khi gọi `prompts.route_messages` để xóa bỏ Prompt Stuffing `DEBT-02` mà **không cần sửa file đóng băng `src/generation/prompts.py`**).
3. Bổ sung Confidence-Gated Grading (`grade_skip_threshold`) và `Agent.stream()` phát sự kiện thời gian thực (`step`, `token`, `citations`, `verification`, `done`).

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope:**
  - `project-management/backups/*_TASK-014/*` `[NEW - sao lưu trước khi sửa]`
  - `src/generation/llm.py` `[MODIFY]`
  - `src/agent/fast_router.py` `[NEW]`
  - `src/agent/nodes.py` `[MODIFY]`
  - `src/agent/graph.py` `[MODIFY]`
  - `src/agent/run.py` `[MODIFY]`
  - `tests/test_async_agent.py` `[NEW]`
  - `project-management/tasks/TASK-014.md` `[MODIFY]`
- **Forbidden Scope:** **TUYỆT ĐỐI KHÔNG sửa `src/generation/prompts.py`**; giữ tương thích 100% với toàn bộ `tests/test_llm.py`, `tests/test_agent_nodes.py`, `tests/test_agent_graph.py`, `tests/test_agent_run.py`; không chạy lệnh `git`.

## 3. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [x] Chạy 4 luồng `Agent.run` đồng thời trên cùng 1 instance `Agent` không bị nhiễu số đếm `llm_calls` / `api_calls` trong `trace`.
- [x] `Agent.stream()` phát đầy đủ chuỗi sự kiện `step` -> `token` -> `citations` -> `verification` -> `done` kèm kiểm chứng trích dẫn chuẩn xác.
- [x] `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_async_agent.py tests/test_llm.py tests/test_agent_nodes.py tests/test_agent_graph.py tests/test_agent_run.py -q` pass 100%.

---

## 4. Báo cáo Thực thi của Agent (Execution Report)
- Đã sao lưu `src/generation/llm.py`, `src/agent/nodes.py`, `src/agent/graph.py`, `src/agent/run.py` tại `project-management/backups/20261208_1638_TASK-014`.
- Đã triển khai `ContextVar` trace isolation và `stream_chat` trong `src/generation/llm.py`, tạo `src/agent/fast_router.py` (không sửa file đóng băng `src/generation/prompts.py`), bổ sung `grade_skip_threshold`, `kg_service`, `VersionedResponseCache` và `Agent.stream()` trong `src/agent/`.
- Kiểm thử: `pytest tests/test_async_agent.py tests/test_llm.py tests/test_agent_nodes.py tests/test_agent_graph.py tests/test_agent_run.py -q` -> `117 passed`.
