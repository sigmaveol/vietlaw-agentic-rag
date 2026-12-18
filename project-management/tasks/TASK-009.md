# TASK-009: Connectors Nguồn Chính thống, Chỉ mục Tăng trưởng & Lập lịch Đồng bộ `APScheduler`

- **Task ID:** `TASK-009`
- **Epic / Milestone:** `M2`
- **Assigned Agent:** `Data Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-006`, `TASK-007`, `TASK-008`

---

## 1. Mục tiêu (Goal)
Xây dựng bộ trình kết nối thu thập dữ liệu pháp luật có kiểm soát từ các cổng chính thống (`vbpl.vn`, `phapdien.moj.gov.vn`, `congbao.chinhphu.vn`) và thư mục cục bộ (`local_files`), kết hợp bộ cập nhật tăng trưởng theo `sha256` (`incremental_indexer.py`) và bộ lập lịch đồng bộ gần thời gian thực (`scheduler.py`).

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope:**
  - `src/data_platform/connectors/__init__.py` `[NEW]`
  - `src/data_platform/connectors/base.py` `[NEW]`
  - `src/data_platform/connectors/vbpl.py` `[NEW]`
  - `src/data_platform/connectors/phapdien.py` `[NEW]`
  - `src/data_platform/connectors/congbao.py` `[NEW]`
  - `src/data_platform/connectors/local_files.py` `[NEW]`
  - `src/data_platform/incremental_indexer.py` `[NEW]`
  - `src/data_platform/scheduler.py` `[NEW]`
  - `tests/test_sync_scheduler.py` `[NEW]`
  - `project-management/tasks/TASK-009.md` `[MODIFY - mục 6 Execution Report]`
- **Forbidden Scope:** Không vượt CAPTCHA/anti-bot dưới mọi hình thức; không gọi mạng thật trong `pytest` (dùng `httpx.MockTransport` với mẫu HTML chuẩn của VBPL/Công báo/Pháp điển); không chạy lệnh `git`.

## 3. Đầu vào & Đầu ra Kỳ vọng (Inputs & Outputs)
1. `connectors/base.py`: Giao diện `LegalSourceConnector`, kiểm tra `urllib.robotparser.RobotFileParser`, giãn cách lịch sự tối thiểu giữa các request, phát hiện trang chặn anti-bot/CAPTCHA (nếu phát hiện challenge như Cloudflare/reCAPTCHA/Turnstile thì dừng ngay lập tức và ném `AntiBotBlockedError(SyncConnectorError)` để job ghi trạng thái `BLOCKED_ANTIBOT` mà không cố thử vượt rào!).
2. `connectors/vbpl.py`, `phapdien.py`, `congbao.py`, `local_files.py`:
   - `VBPLConnector`: Bóc tách trang *"Toàn văn"*, trang *"Thuộc tính"* (số hiệu, loại văn bản, cơ quan ban hành, người ký, ngày ban hành, ngày hiệu lực, tình trạng hiệu lực, nguồn Công báo) và trang *"Lược đồ"* (quan hệ văn bản sửa đổi, bổ sung, thay thế, bãi bỏ, hướng dẫn, hợp nhất).
   - `CongBaoConnector`: Quét danh mục văn bản mới đăng Công báo để phát hiện văn bản mới ban hành gần thời gian thực trong 4 lĩnh vực mục tiêu.
   - `PhapDienConnector`: Đọc đề mục / chủ đề hệ thống hóa pháp điển đối chiếu cấu trúc điều khoản.
   - `LocalFileConnector`: Quét thư mục đầu vào cục bộ nạp các file `.html`, `.docx`, `.pdf`, `.md`, `.json` kèm manifest metadata tùy chọn.
3. `incremental_indexer.py`:
   - So sánh `content_sha256` và `validity_status` của từng `chunk` / `legal_unit` mới với bản đang lưu trong DB: chỉ tính embedding và cập nhật cho các chunk **thêm mới**, **sửa nội dung**, hoặc **đổi khoảng hiệu lực**, bỏ qua các chunk không đổi (tránh tốn hàng giờ CPU nhúng lại từ đầu!), và xoay mã `corpus_version_hash` trong `platform_meta`.
4. `scheduler.py`:
   - `LegalSyncScheduler` dùng `APScheduler` (`BackgroundScheduler`), ghi lịch sử từng đợt chạy vào bảng `sync_jobs` (số văn bản quét, mới, cập nhật, bỏ qua do trùng hash, bị chặn/lỗi), hỗ trợ cả chạy định kỳ `start()`/`shutdown()` lẫn chạy 1 lượt `run_sync_once()` và CLI `python -m src.data_platform.scheduler --once`.

## 4. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [ ] Kiểm thử đầy đủ bằng `httpx.MockTransport`: parse chuẩn HTML Toàn văn + Thuộc tính + Lược đồ của VBPL, phát hiện văn bản mới trên Công báo, tuân thủ `robots.txt`, dừng an toàn khi gặp trang CAPTCHA/anti-bot, chỉ re-embed đúng chunk thay đổi trong `IncrementalIndexer`, và lưu vết `SyncJob` trong `LegalSyncScheduler`.
- [ ] `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_sync_scheduler.py -q` pass 100%.

---

## 5. Báo cáo Thực thi của Agent (Execution Report)
- **Files Created:**
  - `src/data_platform/connectors/__init__.py`
  - `src/data_platform/connectors/base.py`
  - `src/data_platform/connectors/vbpl.py`
  - `src/data_platform/connectors/congbao.py`
  - `src/data_platform/connectors/phapdien.py`
  - `src/data_platform/connectors/local_files.py`
  - `src/data_platform/incremental_indexer.py`
  - `src/data_platform/scheduler.py`
  - `tests/test_sync_scheduler.py`
- **Files Modified:** `project-management/tasks/TASK-009.md`
- **Files Deleted:** Không có
- **Backup Location:** Không áp dụng (tạo mới hoàn toàn gói `connectors/`, `incremental_indexer.py`, `scheduler.py` và file test)
- **Test Commands & Measured Output:**
  - `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_sync_scheduler.py -q` -> `3 passed` (kiểm chứng `VBPLConnector` bóc tách Toàn văn + Thuộc tính + Lược đồ nối cạnh `AMENDS`, `IncrementalIndexer` 0 lượt re-embed khi không đổi, dừng an toàn khi gặp CAPTCHA/anti-bot hoặc `robots.txt` cấm kèm ghi vết `sync_jobs`, `LocalFileConnector` + `APScheduler` vòng đời bật/tắt).
