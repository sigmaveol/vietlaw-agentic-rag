# TASK-XXX: [Tên ngắn gọn, rõ hành động của Task]

- **Task ID:** `TASK-XXX`
- **Epic / Milestone:** `M1 | M2 | M3 | M4`
- **Assigned Agent:** `Data Engineer | Legal NLP Engineer | Backend Engineer | Frontend Engineer | Performance Engineer | QA Engineer`
- **Status:** `TODO | IN PROGRESS | REVIEW | BLOCKED | DONE`
- **Dependencies:** `Không có` hoặc danh sách `TASK-YYY` phải đạt `DONE` trước khi bắt đầu

---

## 1. Mục tiêu (Goal)
Mô tả ngắn gọn vấn đề cần giải quyết và giá trị mang lại sau khi hoàn thành task này.

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope (Chỉ được tạo/sửa các đường dẫn này):**
  - `src/...`
  - `tests/...`
- **Read-Only References (Các file cần đọc để hiểu hợp đồng giao tiếp):**
  - `src/...`
- **Forbidden Scope (Tuyệt đối không chạm vào):**
  - Mọi file ngoài `Allowed Scope`, đặc biệt `eval/results/*`, `docs/report/*`, và không chạy bất kỳ lệnh `git` nào.

## 3. Phương án Sao lưu & Khôi phục (Backup & Rollback)
- Đường dẫn lưu bản sao trước khi sửa: `project-management/backups/<YYYYMMDD_HHMM>_TASK-XXX/`
- Cách khôi phục nếu kiểm thử thất bại: chép đè lại từ thư mục sao lưu.

## 4. Đầu vào & Đầu ra Kỳ vọng (Inputs & Outputs)
- **Inputs:** Dữ liệu, schema hoặc module tiền đề.
- **Outputs:** Các lớp, hàm, endpoint, bảng dữ liệu hoặc báo cáo cụ thể phải tạo ra.

## 5. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [ ] Tiêu chí chức năng / nghiệp vụ pháp lý 1.
- [ ] Tiêu chí chất lượng code (Clean Code, docstring tiếng Việt, xử lý ngoại lệ rõ ràng).
- [ ] Tiêu chí kiểm thử: lệnh `pytest ...` pass 100%, không làm hỏng test hiện có.

---

## 6. Báo cáo Thực thi của Agent (Execution Report — Điền khi chuyển sang `REVIEW`)
- **Files Created:**
- **Files Modified:**
- **Files Deleted:**
- **Backup Location:**
- **Test Commands & Measured Output:**
- **Notes / Open Issues:**
