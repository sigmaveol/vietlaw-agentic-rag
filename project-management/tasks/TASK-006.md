# TASK-006: Bộ Phân loại Đa nhãn Văn bản Pháp luật (Nhóm, Loại hình, Thẩm quyền, Đa Lĩnh vực & 47 Chủ đề)

- **Task ID:** `TASK-006`
- **Epic / Milestone:** `M2`
- **Assigned Agent:** `Legal NLP Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-004 (DONE)`, `TASK-005`

---

## 1. Mục tiêu (Goal)
Xây dựng hệ thống phân loại văn bản pháp luật đa chiều (`src/nlp/taxonomy_rules.py`, `src/nlp/classifier.py`), tách biệt nghiêm ngặt `DocumentGroup` (VBQPPL vs Văn bản hợp nhất vs Hệ thống hóa vs Văn bản hành chính), `DocumentType`, `IssuingAuthority` và gán đa nhãn `LegalDomain` (4 lĩnh vực) + `LegalTopic` (47 chủ đề) có điểm tin cậy.

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope:**
  - `src/nlp/__init__.py` `[NEW]`
  - `src/nlp/taxonomy_rules.py` `[NEW]`
  - `src/nlp/classifier.py` `[NEW]`
  - `tests/test_legal_classifier.py` `[NEW]`
  - `project-management/tasks/TASK-006.md` `[MODIFY - mục 6 Execution Report]`
- **Forbidden Scope:** Không sửa bất kỳ file nào ngoài danh sách trên (ngoại trừ `TASK-007` nếu được Tech Lead giao cùng phiên cho `Legal NLP Engineer`); tuyệt đối không chạy lệnh `git`.

## 3. Các Quy tắc Pháp lý Bắt buộc
1. **Không coi Văn bản hợp nhất (`VAN_BAN_HOP_NHAT`) là một loại VBQPPL độc lập:** Văn bản có ký hiệu `.../VBHN-...` hoặc kết cấu hợp nhất phải được xếp `doc_group = DocumentGroup.VAN_BAN_HOP_NHAT`, `doc_type = DocumentType.CONSOLIDATED_DOC`, `is_normative = False`.
2. **Không phân loại VBQPPL vs Văn bản hành chính chỉ dựa vào từ đầu tiêu đề:** Ví dụ cùng bắt đầu bằng chữ *"Quyết định"*, hệ thống phải đối chiếu đồng thời:
   - Thể thức số hiệu (`.../2024/QĐ-TTg` có năm ban hành ở giữa theo thể thức QPPL vs `.../QĐ-TTg` hoặc `.../QĐ-UBND` số cá biệt không có `/năm/`),
   - Cơ quan ban hành có thẩm quyền ban hành VBQPPL hay không (theo Luật Ban hành VBQPPL),
   - Tín hiệu nội dung quy phạm (căn cứ Luật Tổ chức..., kết cấu `Điều 1. Phạm vi điều chỉnh / Đối tượng áp dụng` quy tắc xử sự chung vs quyết định bổ nhiệm/khen thưởng/cá biệt hoặc Công văn `.../BCT-...`).
3. **Phân loại Đa nhãn Lĩnh vực & Chủ đề:** Hỗ trợ văn bản giao thoa nhiều lĩnh vực (ví dụ Nghị định về lao động và quản trị trong doanh nghiệp nhận cả `LABOR_LAW` lẫn `ENTERPRISE_LAW`), kết hợp chấm điểm từ khóa pháp điển trọng số và tùy chọn hàm tính độ tương đồng vector nhúng (`embed_fn`) nếu truyền vào.

## 4. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [ ] Đạt độ chính xác 100% trên bộ mẫu kiểm thử phân biệt `VBQPPL` vs `VAN_BAN_HOP_NHAT` vs `HE_THONG_HOA_PHAP_DIEN` vs `VAN_BAN_HANH_CHINH` (kể cả bẫy tiêu đề *"Quyết định"* QPPL vs *"Quyết định"* hành chính cá biệt!).
- [ ] Phân loại đa nhãn chính xác cả văn bản đơn lĩnh vực và giao thoa liên lĩnh vực trong 4 lĩnh vực / 47 chủ đề.
- [ ] `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_legal_classifier.py -q` pass 100%.

---

## 5. Báo cáo Thực thi của Agent (Execution Report)
- **Files Created:** `src/nlp/__init__.py`, `src/nlp/taxonomy_rules.py`, `src/nlp/classifier.py`, `tests/test_legal_classifier.py`
- **Files Modified:** `project-management/tasks/TASK-006.md`
- **Files Deleted:** Không có
- **Backup Location:** `project-management/backups/20261207_1426_TASK-006/`
- **Test Commands & Measured Output:**
  - `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_legal_classifier.py -q` -> `28 passed in 3.33s`.
