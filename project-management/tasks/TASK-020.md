# TASK-020: Trực quan hóa Đồ thị Tri thức PyVis (Tổng quan Toàn kho & Phân cấp/Hiệu lực), Xuất/Nhập JSON & Kết nối Neo4j Tùy chọn

- **Task ID:** `TASK-020`
- **Epic / Milestone:** `M4+ (Tái sử dụng & Nâng cấp theo mcikalmerdeka/graph-rag-knowledge-visualizer)`
- **Assigned Agent:** `Backend Engineer` + `Frontend Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-011 (DONE)`, `TASK-015 (DONE)`, `TASK-017 (DONE)`, `TASK-019 (DONE)`

---

## 1. Mục tiêu (Goal)
Tái sử dụng và nâng cấp kiến trúc từ `mcikalmerdeka/graph-rag-knowledge-visualizer` (`graphrag/visualization.py`, `graphrag/graph.py`, `graphrag/neo4j_store.py`, `graphrag/views/graph_view.py`) cho dự án **VietLaw Agentic-RAG**:
1. **Đồ thị Tri thức Tổng quan Toàn kho (`get_corpus_overview_graph`)**: Hiển thị toàn bộ các văn bản pháp luật trong kho trên một đồ thị tổng quan thống nhất (kết nối cả các cạnh quan hệ pháp lý liên văn bản, các nút trụ cột 4 Lĩnh vực `DOMAIN`, các cạnh cấp Điều/Khoản tiêu biểu và đánh giá động trạng thái hiệu lực theo mốc ngày `as_of_date`).
2. **Đồ thị Chi tiết Văn bản có Cấu trúc Phân cấp (`get_document_subgraph` mở rộng)**: Hỗ trợ tùy chọn `include_hierarchy=True` để hiển thị cấu trúc phân cấp (`Văn bản → Phần/Chương/Mục → Điều → Khoản`) kèm các cạnh dẫn chiếu/sửa đổi/bãi bỏ cấp Điều/Khoản và lọc hiệu lực tại ngày `as_of_date`.
3. **Trực quan hóa Tương tác PyVis In-Memory (`src/ui/web/components/pyvis_graph.py`)**: Sinh HTML PyVis `forceAtlas2Based` ngay trong bộ nhớ (hỗ trợ giao diện Sáng/Tối, phân biệt màu & kiểu viền theo Nhóm văn bản `VBQPPL` vs `VAN_BAN_HOP_NHAT`, 7 trạng thái hiệu lực, kích thước đỉnh theo bậc kết nối) nhúng mượt qua `<iframe srcdoc>` trong NiceGUI kèm chế độ chuyển đổi nhanh sang SVG tĩnh.
4. **Xuất / Nhập JSON Đồ thị (`src/services/graph_io.py`)**: Tương thích ngược với định dạng `GRAPH_JSON_VERSION = 1` của `graph-rag-knowledge-visualizer` (`version`, `nodes`, `relationships`, `source_meta`) đồng thời bảo toàn trọn vẹn siêu dữ liệu pháp luật Việt Nam (`doc_group`, `is_normative`, `official_number`, `validity_status`, `issued_date`, `effective_date`, `expiry_date`, `node_kind`).
5. **Kết nối Neo4j Tùy chọn (`src/services/neo4j_store.py`)**: Nạp lười qua driver `neo4j` chính thức khi có `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD` trong `.env` (không bao giờ chặn khởi động ứng dụng khi chưa cấu hình), đồng bộ lũy đẳng bằng Cypher `MERGE` cho cả đồ thị tổng quan lẫn đồ thị phân cấp.

## 2. Phạm vi & Sao lưu (Scope & Backups)
- **Backup SHA-256:** `project-management/backups/20261214_1149_TASK-020/`
- **New Files:** `src/services/graph_io.py`, `src/services/neo4j_store.py`, `src/ui/web/components/pyvis_graph.py`, `tests/test_pyvis_json_neo4j.py`
- **Modified Files:** `requirements.txt`, `.env.example`, `src/core/config.py`, `src/services/knowledge_graph.py`, `src/api/v2/schemas.py`, `src/api/v2/router.py`, `src/ui/web/api/schemas.py`, `src/ui/web/api/client.py`, `src/ui/web/components/graph_view.py`, `src/ui/web/pages/explorer.py`, `src/ui/web/main.py`

## 3. Bằng chứng Kiểm thử (Verification Evidence)
- [x] `get_corpus_overview_graph()` kết nối toàn bộ văn bản trong kho + 4 trụ cột Lĩnh vực + cạnh quan hệ pháp lý + cấu trúc phân cấp tùy chọn + đánh giá hiệu lực động theo ngày `as_of_date`.
- [x] `build_pyvis_html()` sinh HTML tương tác `forceAtlas2Based` ngay trong bộ nhớ cho cả giao diện Sáng/Tối, mã hóa màu & kiểu viền theo nhóm văn bản (`VBQPPL` vs `VAN_BAN_HOP_NHAT`) và 7 trạng thái hiệu lực.
- [x] `graph_to_json()` / `graph_from_json()` khôi phục trọn vẹn siêu dữ liệu pháp luật Việt Nam và đọc được tệp JSON `version = 1` từ `mcikalmerdeka/graph-rag-knowledge-visualizer`.
- [x] `save_subgraph_to_neo4j()` đồng bộ Cypher `MERGE` lũy đẳng khi cấu hình `.env`, che mật khẩu an toàn và luôn đóng driver trong `finally`.
- [x] Toàn bộ `pytest -q` pass 100% (`475 passed, 19 skipped, 0 failed`).
