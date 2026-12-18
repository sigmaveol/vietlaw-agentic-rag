# TASK-003: Vá lỗi `ConnectTimeout` trên Windows, Mở rộng `parse_chunk_id` & Gỡ Hack `__closure__`

- **Task ID:** `TASK-003`
- **Epic / Milestone:** `M1`
- **Assigned Agent:** `Frontend Engineer`
- **Status:** `DONE`
- **Dependencies:** `Gate 1 (Approved)`

---

## 1. Mục tiêu (Goal)
Sửa dứt điểm lỗi thực tế `BUG-01` đang làm fail `tests/test_nicegui_web.py::test_client_reports_fallback_and_recovers` trên Windows (`httpx.ConnectTimeout`), mở rộng `parse_chunk_id` hỗ trợ mã văn bản mới (Nghị định, Thông tư, Luật sửa đổi, Điều có chữ cái `50A`), và loại bỏ đoạn hack `route.endpoint.__closure__` nguy hiểm trong `local_fallback.py` bằng cơ chế nạp lười an toàn trong `create_app`.

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope (Chỉ được tạo/sửa các đường dẫn này):**
  - `project-management/backups/*_TASK-003/*` `[NEW - sao lưu trước khi sửa]`
  - `src/api/main.py` `[MODIFY]`
  - `src/ui/web/api/client.py` `[MODIFY]`
  - `src/ui/web/api/local_fallback.py` `[MODIFY]`
  - `tests/test_nicegui_web.py` `[MODIFY]`
  - `project-management/tasks/TASK-003.md` `[MODIFY - mục 6 Execution Report]`
- **Forbidden Scope:**
  - Không sửa bất kỳ file nào ngoài danh sách trên.
  - Tuyệt đối không chạy bất kỳ lệnh `git` nào.

## 3. Phương án Sao lưu & Khôi phục (Backup & Rollback)
- Trước khi chỉnh sửa, tạo bản sao nguyên trạng của 4 file `src/api/main.py`, `src/ui/web/api/client.py`, `src/ui/web/api/local_fallback.py`, `tests/test_nicegui_web.py` vào `project-management/backups/<YYYYMMDD_HHMM>_TASK-003/` kèm `MANIFEST.json` ghi SHA-256 từng file.

## 4. Đầu vào & Đầu ra Kỳ vọng (Inputs & Outputs)
- **Chi tiết kỹ thuật cần thực hiện:**
  1. `src/api/main.py`: Trong `create_app(load=_load_real_agent)`, bổ sung hàm nội bộ `_get_agent()` nạp lười an toàn với khóa bảo vệ khởi tạo (`init_lock = threading.Lock()`) nếu `"agent"` chưa có trong `state`; gọi `_get_agent()` trong `lifespan` (để khi chạy `uvicorn` vẫn nạp ngay lúc khởi động như cũ) và dùng `_get_agent()` trong `ask`, `article`, `health` (để khi bọc qua `httpx.ASGITransport` không chạy `lifespan` vẫn hoạt động chuẩn mà không cần chọc vào `__closure__`). Giữ nguyên toàn bộ hành vi hiện tại của `tests/test_api.py`.
  2. `src/ui/web/api/local_fallback.py`: Xóa vòng lặp can thiệp `route.endpoint.__closure__` trong `get_fallback_transport()`, chỉ cần `app = create_app(lambda: agent)` và `httpx.ASGITransport(app=app)`. Đồng thời trong `_LocalRepoAgent`, sửa `get_article` tra cứu không phân biệt hoa/thường cho mã văn bản & số Điều.
  3. `src/ui/web/api/client.py`:
     - Tại `_request`, bắt `except (httpx.ConnectError, httpx.ConnectTimeout):` để kích hoạt fallback cả trên Linux (`ConnectError`) lẫn Windows (`ConnectTimeout` khi TCP SYN tới cổng đóng vượt 1,5s).
     - Tại `parse_chunk_id(chunk_id)`, nâng cấp biểu thức chính quy để khớp cả mã cổ điển (`BLDS2015_Dieu357_Khoan1` → `('BLDS2015', '357')`), Điều có chữ cái (`LDN2020_Dieu50A_Khoan1` → `('LDN2020', '50A')`), Điểm (`..._Khoan1_DiemA`) và mã văn bản nhiều thành phần (`ND145_2020_NDCP_Dieu14_Khoan2` → `('ND145_2020_NDCP', '14')`), vẫn từ chối chuỗi sai định dạng (`None`).
  4. `tests/test_nicegui_web.py`: Bổ sung unit test cho `ConnectTimeout` chuyển sang fallback thành công, `get_fallback_transport()` hoạt động không cần closure hack, và `parse_chunk_id` với các dạng mã mở rộng.

## 5. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [ ] Bản sao lưu 4 file gốc kèm `MANIFEST.json` tồn tại trong `project-management/backups/`.
- [ ] `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_nicegui_web.py tests/test_api.py -q` pass 100% trên Windows.

---

## 6. Báo cáo Thực thi của Agent (Execution Report)
- **Files Created:** Không có (ngoài bản sao lưu)
- **Files Modified:**
  - `src/api/main.py` (thêm `_get_agent` khởi tạo lười an toàn với `init_lock`)
  - `src/ui/web/api/client.py` (bắt `(httpx.ConnectError, httpx.ConnectTimeout)` trên Windows và mở rộng `parse_chunk_id`)
  - `src/ui/web/api/local_fallback.py` (gỡ vòng lặp can thiệp `route.endpoint.__closure__`, hỗ trợ `get_article` không phân biệt hoa/thường)
  - `tests/test_nicegui_web.py` (bổ sung kiểm thử `ConnectTimeout`, `ASGITransport` không closure hack và `parse_chunk_id` mở rộng)
  - `project-management/tasks/TASK-003.md`
- **Files Deleted:** Không có
- **Backup Location:** `project-management/backups/20261207_0034_TASK-003/` (kèm `MANIFEST.json` SHA-256 cho cả 4 file gốc)
- **Test Commands & Measured Output:**
  - `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_nicegui_web.py tests/test_api.py -q` -> `32 passed` (vá dứt điểm lỗi Windows `test_client_reports_fallback_and_recovers`).
