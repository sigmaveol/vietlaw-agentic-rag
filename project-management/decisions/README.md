# Hồ sơ Quyết định Kiến trúc (`project-management/decisions/`)

Thư mục này lưu các **Architecture Decision Records (ADR)** ghi lại những quyết định thiết kế quan trọng của dự án để mọi Agent chuyên môn và Project Owner cùng tuân thủ nhất quán.

## Cấu trúc mỗi file ADR (`ADR-XXX-<ten-ngan>.md`)

1. **Trạng thái (`Status`):** `PROPOSED` (Đề xuất chờ Project Owner duyệt) | `ACCEPTED` (Đã duyệt) | `SUPERSEDED` (Đã thay thế bởi ADR mới).
2. **Bối cảnh (`Context`):** Vấn đề kỹ thuật hoặc pháp lý cần giải quyết kèm ràng buộc nguồn lực thực tế.
3. **Các phương án cân nhắc (`Options Considered`):** Ưu, nhược điểm của từng lựa chọn.
4. **Quyết định đề xuất (`Decision`):** Lựa chọn tối ưu và lý do (WHY).
5. **Hệ quả (`Consequences`):** Những module bị ảnh hưởng và cách kiểm chứng.

## Danh mục ADR hiện tại
- `ADR-001-storage-and-search-stack.md`: Lựa chọn kiến trúc lưu trữ cơ sở dữ liệu quan hệ, tìm kiếm từ khóa và vector (Hỗ trợ kép SQLite WAL + FTS5 + ChromaDB cho môi trường phát triển cục bộ và PostgreSQL + `pgvector` cho môi trường triển khai mở rộng).
