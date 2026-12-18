# TASK-016: Giao diện AI Chatbot Streaming Thời gian thực & Quản lý Phiên Hội thoại Bền vững

- **Task ID:** `TASK-016`
- **Epic / Milestone:** `M4`
- **Assigned Agent:** `Frontend Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-003 (DONE)`, `TASK-015 (DONE)`

---

## 1. Mục tiêu (Goal)
Nâng cấp giao diện NiceGUI (`src/ui/web/`) thành sản phẩm AI Chatbot pháp luật chuyên nghiệp:
1. Bổ sung `LegalQAApiClient.ask_stream()` đọc luồng SSE thời gian thực từ `/api/v2/ask/stream`, cập nhật tức thì **Live Pipeline Stepper** và render token chảy mượt trong bong bóng trả lời (hỗ trợ đầy đủ Markdown, bảng biểu pháp lý, danh sách Khoản/Điểm và huy hiệu `Đã kiểm chứng trích dẫn` / `Cache`).
2. Kết nối quản lý phiên hội thoại bền vững với `/api/v2/sessions`: tự động khôi phục lịch sử khi tải lại trình duyệt (F5), hỗ trợ tạo phiên mới, đổi tên, ghim phiên quan trọng, tìm kiếm lịch sử hội thoại và xóa phiên.

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope:**
  - `project-management/backups/*_TASK-016/*` `[NEW - sao lưu trước khi sửa]`
  - `src/ui/web/api/schemas.py` `[MODIFY]`
  - `src/ui/web/api/client.py` `[MODIFY]`
  - `src/ui/web/components/agent_timeline.py` `[MODIFY]`
  - `src/ui/web/components/chat_message.py` `[MODIFY]`
  - `src/ui/web/components/sidebar.py` `[MODIFY]`
  - `src/ui/web/pages/chat.py` `[MODIFY]`
  - `src/ui/web/static/styles.css` `[MODIFY]`
  - `project-management/tasks/TASK-016.md` `[MODIFY]`
- **Forbidden Scope:** Giữ tương thích 100% toàn bộ kiểm thử hiện có trong `tests/test_nicegui_web.py`; không chạy lệnh `git`.

## 3. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [x] `LegalQAApiClient.ask_stream()` nhận và bóc tách chuẩn xác chuỗi sự kiện SSE `step` -> `token` -> `citations` -> `verification` -> `done`.
- [x] Phiên chat lưu bền vững trên CSDL qua `/api/v2/sessions` (tạo, đổi tên, ghim, tìm kiếm, xóa, khôi phục sau F5).
- [x] `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_nicegui_web.py -q` pass 100%.

---

## 4. Báo cáo Thực thi của Agent (Execution Report)
- Đã sao lưu 7 file giao diện tại `project-management/backups/20261214_0320_TASK-016`.
- Đã bổ sung `ask_stream()` và toàn bộ client v2 trong `src/ui/web/api/client.py`, mở rộng `schemas.py`, triển khai `live_pipeline_stepper` trong `agent_timeline.py`, streaming Markdown + bảng biểu pháp lý trong `chat_message.py` & `styles.css`, và đồng bộ phiên chat bền vững F5/ghim/đổi tên/tìm kiếm trong `sidebar.py` & `chat.py`.
- Kiểm thử: `pytest tests/test_nicegui_web.py -q` -> `18 passed`.
