# TASK-017: Trình Khám phá Văn bản, Thẻ Trích dẫn 4 Mốc Thời gian & Đồ thị Tri thức Tương tác

- **Task ID:** `TASK-017`
- **Epic / Milestone:** `M4`
- **Assigned Agent:** `Frontend Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-016`

---

## 1. Mục tiêu (Goal)
1. Nâng cấp `citation_card.py` & `validity_card.py`: hiển thị rõ huy hiệu Nhóm văn bản (`VBQPPL` vs `Văn bản hợp nhất - Tham chiếu` kèm quy chiếu về VBQPPL gốc), 7 trạng thái hiệu lực, đầy đủ **4 mốc thời gian** (`Ngày ban hành`, `Ngày có hiệu lực`, `Ngày hết hiệu lực`, `Thu thập / Cập nhật lúc`), cảnh báo sửa đổi/bổ sung và đường dẫn gốc.
2. Xây dựng trang `/explorer` (`src/ui/web/pages/explorer.py`) và thành phần trực quan hóa Đồ thị Tri thức (`src/ui/web/components/graph_view.py`), gắn điều hướng trên `src/ui/web/main.py`: tìm kiếm đa nhãn không tốn LLM, lọc 4 lĩnh vực / 47 chủ đề / trạng thái hiệu lực, duyệt cây `Phần -> Chương -> Mục -> Điều -> Khoản -> Điểm` và sơ đồ quan hệ tương tác responsive Desktop/Mobile.

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope:**
  - `project-management/backups/*_TASK-017/*` `[NEW - sao lưu trước khi sửa]`
  - `src/ui/web/components/citation_card.py` `[MODIFY]`
  - `src/ui/web/components/validity_card.py` `[MODIFY]`
  - `src/ui/web/components/graph_view.py` `[NEW]`
  - `src/ui/web/pages/explorer.py` `[NEW]`
  - `src/ui/web/main.py` `[MODIFY]`
  - `tests/test_nicegui_web.py` `[MODIFY - bổ sung test SSE streaming, persistent sessions, 4 timestamps & explorer/graph]`
  - `project-management/tasks/TASK-017.md` `[MODIFY]`
- **Forbidden Scope:** Không chạm vùng dữ liệu đóng băng; không chạy lệnh `git`.

## 3. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [x] Thẻ trích dẫn và bảng hiệu lực hiển thị đầy đủ 4 nhóm mốc thời gian, nhãn `VBQPPL` vs `Văn bản hợp nhất` (kèm căn cứ VBQPPL gốc) và cảnh báo hiệu lực.
- [x] Trang `/explorer` và `graph_view.py` hoạt động đầy đủ trên cả Desktop & Mobile responsive.
- [x] `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_nicegui_web.py -q` pass 100%.

---

## 4. Báo cáo Thực thi của Agent (Execution Report)
- Đã sao lưu 4 file tại `project-management/backups/20261214_0326_TASK-017`.
- Đã nâng cấp `citation_card.py` và `validity_card.py` hiển thị đủ 4 mốc thời gian, 7 trạng thái hiệu lực và quy chiếu `VAN_BAN_HOP_NHAT`, xây dựng mới `graph_view.py`, `explorer.py` và gắn route `/explorer` trên `main.py`.
- Kiểm thử: `pytest tests/test_nicegui_web.py -q` -> `19 passed`.
