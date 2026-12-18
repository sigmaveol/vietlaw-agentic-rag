# TASK-008: Xây dựng Data Pipeline 10 Bước, Parser Cây Trực tiếp, Dedup SHA-256 & Validation Gate

- **Task ID:** `TASK-008`
- **Epic / Milestone:** `M2`
- **Assigned Agent:** `Data Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-005`

---

## 1. Mục tiêu (Goal)
Xây dựng Data Pipeline 10 bước chuẩn hóa (`src/data_platform/`) vận hành máy trạng thái `RAW -> EXTRACTED -> NORMALIZED -> VALIDATED -> INDEXED` (lỗi đẩy sang `NEEDS_REVIEW` / `REJECTED`), xóa bỏ hoàn toàn nợ kỹ thuật `DEBT-01` (không ép phẳng JSON cấu trúc ra text rồi regex lại mà sinh trực tiếp cây `legal_units` + `chunks` bảo toàn trọn vẹn siêu dữ liệu).

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope:**
  - `src/data_platform/__init__.py` `[NEW]`
  - `src/data_platform/extractors.py` `[NEW]`
  - `src/data_platform/cleaner.py` `[NEW]`
  - `src/data_platform/structure_parser.py` `[NEW]`
  - `src/data_platform/validator.py` `[NEW]`
  - `src/data_platform/pipeline.py` `[NEW]`
  - `tests/test_data_pipeline.py` `[NEW]`
  - `project-management/tasks/TASK-008.md` `[MODIFY - mục 6 Execution Report]`
- **Forbidden Scope:** Không sửa file trong `data/`, `eval/`, `docs/`; không chạy lệnh `git`; dùng `import pymupdf` (không dùng `import fitz` đã bị cảnh báo deprecated).

## 3. Đầu vào & Đầu ra Kỳ vọng (Inputs & Outputs)
1. `extractors.py`: Bóc tách nội dung + bảng biểu từ `.html`/`.htm` (`BeautifulSoup4`), `.docx` (`python-docx`), `.pdf` (`pymupdf`), `.md`/`.txt`/`.json` (structured). Lưu nguyên bản dữ liệu thô tách biệt với dữ liệu đã xử lý.
2. `cleaner.py`: Chuẩn hóa Unicode `NFC`, loại bỏ ký tự rác/số trang nhưng bảo toàn nguyên vẹn dấu hiệu phân cấp pháp quy (`Phần`, `Chương`, `Mục`, `Tiểu mục`, `Điều`, `Khoản`, `Điểm`) và đoạn trích dẫn sửa đổi nằm trong ngoặc kép `“...”`.
3. `structure_parser.py`:
   - Parse văn bản chuẩn hóa thành cây AST `ParsedLaw` (`Part -> Chapter -> Section -> Subsection -> Article -> Clause -> Point`, xử lý chính xác điều lồng điều trong ngoặc kép `“...”` và cắt phần chữ ký cuối văn bản).
   - Duyệt trực tiếp cây AST để xuất danh sách `LegalUnit` và `Chunk` (hỗ trợ cả cấp Khoản `clause_header` và cấp Điều `article`), bảo toàn 100% metadata (`doc_id`, `official_number`, `doc_group`, `domains`, `issued_date`, `effective_date`, `expiry_date`, `validity_status`, `source_url`, `collected_at`, `updated_at`) và tương thích ngược `chunk_id` (`<DOC_ID>_Dieu<N>[_Khoan<M>]`).
4. `validator.py`: `ValidationGate` kiểm tra cây đơn vị không rỗng, không trùng `unit_id`/`chunk_id`, không nhảy cóc/lặp số Điều bất thường, tính hợp lý giữa `issued_date`, `effective_date`, `expiry_date`, có thông tin nguồn gốc (`source_url`); phân loại kết quả thành `VALIDATED`, `NEEDS_REVIEW` (cảnh báo cần rà soát) hoặc `REJECTED` (dữ liệu hỏng, chặn nạp DB/chỉ mục).
5. `pipeline.py`: Lớp `LegalDataPipeline` điều phối trọn vẹn 10 bước, kết nối `LegalClassifier`, `ValidityEngine` và `LegalRepository`, thực hiện khử trùng lặp qua `raw_sha256` & `normalized_text_hash` (chỉ tạo `DocumentVersion` mới khi nội dung hoặc hiệu lực thực sự thay đổi).

## 4. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [ ] Kiểm thử bóc tách đa định dạng (HTML, DOCX, PDF tạo động trong `tmp_path`, Markdown), bảo toàn điều lồng trong `“...”`, khử trùng lặp SHA-256 và chặn văn bản lỗi tại `ValidationGate` (`REJECTED` / `NEEDS_REVIEW`).
- [ ] `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_data_pipeline.py -q` pass 100%.

---

## 5. Báo cáo Thực thi của Agent (Execution Report)
- **Files Created:**
  - `src/data_platform/__init__.py`
  - `src/data_platform/cleaner.py`
  - `src/data_platform/extractors.py`
  - `src/data_platform/structure_parser.py`
  - `src/data_platform/validator.py`
  - `src/data_platform/pipeline.py`
  - `tests/test_data_pipeline.py`
- **Files Modified:** `project-management/tasks/TASK-008.md`
- **Files Deleted:** Không có
- **Backup Location:** Không áp dụng (tạo mới hoàn toàn gói `src/data_platform/` và file test)
- **Test Commands & Measured Output:**
  - `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_data_pipeline.py -q` -> `3 passed` (kiểm chứng bóc tách HTML/DOCX/PDF, bảo toàn điều lồng `“...”`, lưu giữ 4 mốc thời gian + `official_number` + `source_url` trên mọi chunk, khử trùng lặp SHA-256, tạo `v2` khi thay đổi và chặn văn bản lỗi tại `ValidationGate`).
