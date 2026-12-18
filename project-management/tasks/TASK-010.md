# TASK-010: Bộ Trích xuất 10 Loại Quan hệ Pháp lý Cấp Văn bản & Điều/Khoản

- **Task ID:** `TASK-010`
- **Epic / Milestone:** `M3`
- **Assigned Agent:** `Legal NLP Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-007 (DONE)`

---

## 1. Mục tiêu (Goal)
Xây dựng `LegalRelationExtractor` (`src/nlp/relation_extractor.py`) trích xuất chính xác cả 10 loại quan hệ pháp lý chuẩn (`AMENDS`, `SUPPLEMENTS`, `REPLACES`, `REPEALS`, `SUSPENDS`, `GUIDES`, `CONSOLIDATES`, `IMPLEMENTS`, `REFERENCES`, `RELATED_TO`) ở cả cấp Văn bản và cấp Điều/Khoản/Điểm.

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope:**
  - `project-management/backups/*_TASK-010/*` `[NEW - sao lưu src/nlp/__init__.py]`
  - `src/nlp/relation_extractor.py` `[NEW]`
  - `src/nlp/__init__.py` `[MODIFY - export LegalRelationExtractor]`
  - `tests/test_relation_extractor.py` `[NEW]`
  - `project-management/tasks/TASK-010.md` `[MODIFY]`
- **Forbidden Scope:** Không chạm file ngoài danh sách; không chạy lệnh `git`.

## 3. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [x] Nhận diện đầy đủ 10 loại quan hệ từ câu chữ pháp quy tiếng Việt, phân biệt rõ bãi bỏ toàn bộ vs bãi bỏ một phần (`is_partial=True`), phân giải tham chiếu nội bộ (*"Điều 35 của Bộ luật này"*) và liên văn bản (*"khoản 1 Điều 468 của Bộ luật Dân sự"*).
- [x] `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_relation_extractor.py -q` pass 100%.

---

## 4. Báo cáo Thực thi của Agent (Execution Report)
- Đã sao lưu `src/nlp/__init__.py` tại `project-management/backups/20261208_1626_TASK-010`.
- Đã triển khai `LegalRelationExtractor` tại `src/nlp/relation_extractor.py`, hỗ trợ đầy đủ 10 loại quan hệ ở cả cấp Văn bản và cấp Điều/Khoản/Điểm, xử lý cả câu có nhiều vế dẫn chiếu nối bằng liên từ (`và`/`hoặc`).
- Kiểm thử: `pytest tests/test_relation_extractor.py -q` pass 100%.
