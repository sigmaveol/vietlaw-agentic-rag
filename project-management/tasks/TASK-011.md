# TASK-011: Dịch vụ Đồ thị Tri thức Pháp luật & Mở rộng Ngữ cảnh Graph-Enhanced RAG

- **Task ID:** `TASK-011`
- **Epic / Milestone:** `M3`
- **Assigned Agent:** `Backend Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-010`

---

## 1. Mục tiêu (Goal)
Xây dựng `KnowledgeGraphService` (`src/services/knowledge_graph.py`) quản lý lưu trữ, truy vấn đồ thị con đa bước (`get_document_subgraph`, `get_provision_neighborhood`) và mở rộng ngữ cảnh RAG theo hiệu lực thời gian (`expand_rag_evidence`: tự động đính kèm điều khoản sửa đổi/hướng dẫn, cảnh báo điều khoản bị bãi bỏ/ngưng hiệu lực và quy chiếu Văn bản hợp nhất về VBQPPL gốc).

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope:**
  - `src/services/__init__.py` `[NEW]`
  - `src/services/knowledge_graph.py` `[NEW]`
  - `tests/test_knowledge_graph.py` `[NEW]`
  - `project-management/tasks/TASK-011.md` `[MODIFY]`
- **Forbidden Scope:** Không chạm file ngoài danh sách; không chạy lệnh `git`.

## 3. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [x] Truy vấn đồ thị con nhiều bước (`depth=1..3`) không bị vòng lặp vô hạn khi có tham chiếu chéo hai chiều.
- [x] Mở rộng ngữ cảnh RAG chính xác theo mốc `event_date` và quy chiếu VBHN về VBQPPL gốc + sửa đổi.
- [x] `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_knowledge_graph.py -q` pass 100%.

---

## 4. Báo cáo Thực thi của Agent (Execution Report)
- Đã triển khai `KnowledgeGraphService` tại `src/services/knowledge_graph.py` và export qua `src/services/__init__.py`.
- Hỗ trợ BFS an toàn chu trình (`get_document_subgraph`), lân cận điều khoản (`get_provision_neighborhood`), trích xuất & lưu cạnh tự động (`extract_and_persist`) và mở rộng bằng chứng RAG theo thời gian (`expand_rag_evidence`) kèm quy chiếu Văn bản hợp nhất về VBQPPL gốc.
- Kiểm thử: `pytest tests/test_knowledge_graph.py -q` pass 100%.
