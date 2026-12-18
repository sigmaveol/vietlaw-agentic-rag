# TASK-021: Chuỗi Pháp điển → VBPL → Hiệu lực Thời gian & Nguồn Mở rộng Án lệ / Thủ tục Hành chính

- **Task ID:** `TASK-021`
- **Epic / Milestone:** `M4+ (Mở rộng theo kiến trúc 5 nguồn của Project Owner)`
- **Assigned Agent:** `Data Engineer` + `Legal NLP Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-019 (DONE)`, `TASK-020 (DONE)`

---

## 1. Mục tiêu (Goal)
1. **Chuỗi Pháp điển → VBPL → Hiệu lực (`phapdien.moj.gov.vn` → `vbpl.vn`):**
   - Nâng cấp `PhapDienConnector` để quét **Chủ đề → Đề mục**, bóc tách cây cấu trúc và trích xuất danh sách liên kết `vbpl.vn` (`ItemID=` / `/van-ban/chi-tiet/...`) của từng văn bản pháp điển & văn bản liên quan.
   - Khi đồng bộ, tự động chuyển các liên kết `vbpl.vn` sang `VBPLConnector` để tải toàn văn Luật, Nghị định, Thông tư, Quyết định mới nhất và kiểm tra trạng thái hiệu lực + 4 mốc thời gian từ `vbpl.vn`.
2. **Nguồn mở rộng Án lệ & Bản án (`anle.toaan.gov.vn` / `congbobanan.toaan.gov.vn`):**
   - Xây dựng `AnLeConnector` kế thừa `PoliteHttpConnector`, gắn nhóm `TAI_LIEU_THAM_KHAO` (`is_normative=False`) phục vụ bổ sung tư duy xét xử thực tế.
3. **Nguồn mở rộng Thủ tục Hành chính (`dichvucong.gov.vn`):**
   - Xây dựng `DichVuCongConnector` kế thừa `PoliteHttpConnector` để bóc tách thành phần hồ sơ, trình tự thực hiện, thời hạn, lệ phí phục vụ câu hỏi về giấy tờ, thủ tục.
4. **An toàn:** Tuân thủ nghiêm `robots.txt`, dừng ngay nếu gặp anti-bot/CAPTCHA, không tắt xác thực SSL.

## 2. Phạm vi & Sao lưu (Scope & Backups)
- **Backup SHA-256:** `project-management/backups/*_TASK-021/`
- **New Files:** `src/data_platform/connectors/anle.py`, `src/data_platform/connectors/dichvucong.py`, `tests/test_phapdien_anle_dvc_connectors.py`
- **Modified Files:** `src/data_platform/connectors/phapdien.py`, `src/data_platform/connectors/__init__.py`, `src/data_platform/scheduler.py`, `src/data_platform/__init__.py`
