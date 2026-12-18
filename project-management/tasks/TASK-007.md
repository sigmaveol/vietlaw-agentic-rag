# TASK-007: Động cơ Quản lý Hiệu lực Thời gian 7 Trạng thái & Lịch sử Phiên bản Điều/Khoản

- **Task ID:** `TASK-007`
- **Epic / Milestone:** `M2`
- **Assigned Agent:** `Legal NLP Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-005`

---

## 1. Mục tiêu (Goal)
Xây dựng `ValidityEngine` (`src/nlp/validity_engine.py`) quản lý chính xác 7 trạng thái hiệu lực (`EFFECTIVE`, `PARTIALLY_EFFECTIVE`, `NOT_YET_EFFECTIVE`, `EXPIRED`, `REPEALED`, `SUSPENDED`, `UNKNOWN`), lịch sử phiên bản cấp Văn bản & Điều/Khoản, quy chiếu trích dẫn từ Văn bản hợp nhất về VBQPPL gốc + VBQPPL sửa đổi, và sinh thông điệp cảnh báo hiệu lực rõ ràng (`QA_REPORT_M1` §7.2).

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope:**
  - `src/nlp/__init__.py` `[MODIFY - export ValidityEngine]`
  - `src/nlp/validity_engine.py` `[NEW]`
  - `tests/test_validity_engine.py` `[NEW]`
  - `project-management/tasks/TASK-007.md` `[MODIFY - mục 6 Execution Report]`
- **Forbidden Scope:** Không chạm file ngoài phạm vi `src/nlp/` và `tests/test_validity_engine.py`; không chạy lệnh `git`.

## 3. Các Quy tắc Pháp lý Bắt buộc
1. **Phân biệt nghiêm ngặt 4 mốc thời gian:** `issued_date`, `effective_date`, `expiry_date`, `collected_at`/`updated_at`.
2. **Không suy đoán hiệu lực giản đơn:**
   - Tuyệt đối không suy đoán hiệu lực chỉ từ `issued_date`.
   - Không kết luận `EFFECTIVE` chỉ bằng phép so sánh `effective_date <= ref_date` nếu chưa xét: (a) trạng thái nguồn chính thức (`source_status`), (b) các cạnh tác động có hiệu lực <= `ref_date` (`REPEALS`, `REPLACES` toàn bộ -> `REPEALED`/`EXPIRED`; `SUSPENDS` trong khoảng đình chỉ -> `SUSPENDED`; `AMENDS` hoặc `REPEALS` một số điều khoản -> `PARTIALLY_EFFECTIVE`), và (c) trường hợp thiếu `effective_date` / mâu thuẫn dữ liệu -> `UNKNOWN`.
3. **Truy vấn Phiên bản Điều/Khoản theo Thời điểm Sự việc (`resolve_unit_at_date`):**
   - Cho một Điều/Khoản có nhiều phiên bản (bản gốc hiệu lực từ `2021-01-01`, bị sửa đổi bởi Luật sửa đổi từ `2022-03-01`, hoặc bị bãi bỏ một phần từ `2025-07-01`), trả về đúng bản văn có hiệu lực tại `event_date` kèm siêu dữ liệu văn bản sửa đổi.
4. **Quy chiếu Văn bản hợp nhất (`resolve_normative_citations`):**
   - Nếu ứng viên truy xuất thuộc `DocumentGroup.VAN_BAN_HOP_NHAT`, tự động truy vết cạnh `CONSOLIDATES` để trả về danh sách căn cứ pháp lý chuẩn gồm **VBQPPL gốc** và **VBQPPL sửa đổi, bổ sung** (không bao giờ xóa VBQPPL gốc hay dẫn VBHN làm căn cứ độc lập).
5. **Cảnh báo hiệu lực (`build_validity_notice`):** Sinh nhãn cảnh báo tiếng Việt rõ ràng khi người dùng tra cứu trực tiếp điều khoản `NOT_YET_EFFECTIVE`, `PARTIALLY_EFFECTIVE`, `SUSPENDED`, `REPEALED`, `EXPIRED`.

## 4. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [ ] Kiểm thử đầy đủ cả **7 trạng thái hiệu lực**, truy vấn lịch sử phiên bản trước/sau ngày sửa đổi cấp Điều/Khoản, quy chiếu VBHN về VBQPPL gốc + sửa đổi, và cảnh báo văn bản `NOT_YET_EFFECTIVE`.
- [ ] `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_validity_engine.py -q` pass 100%.

---

## 5. Báo cáo Thực thi của Agent (Execution Report)
- **Files Created:** `src/nlp/validity_engine.py`, `tests/test_validity_engine.py`
- **Files Modified:** `src/nlp/__init__.py`, `project-management/tasks/TASK-007.md`
- **Files Deleted:** Không có
- **Backup Location:** `project-management/backups/20261207_1448_TASK-007/`
- **Test Commands & Measured Output:**
  - `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_validity_engine.py -q` -> `3 passed` (kiểm chứng đủ 7 trạng thái hiệu lực, không suy đoán từ `issued_date`, lịch sử phiên bản Điều trước/sau sửa đổi trên SQLite WAL và quy chiếu VBHN về VBQPPL gốc + sửa đổi).
