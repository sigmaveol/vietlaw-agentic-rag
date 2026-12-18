# ADR-001: Lựa chọn Kiến trúc Lưu trữ Cơ sở Dữ liệu, Tìm kiếm Từ khóa và Vector

- **Trạng thái:** `ACCEPTED` *(Đã được Project Owner phê duyệt ngày 2026-12-07)*
- **Ngày đề xuất:** 2026-12-04
- **Người đề xuất:** Tech Lead Agent

---

## 1. Bối cảnh (Context)

Hệ thống nâng cấp `vn-legal-qa` cần lưu trữ đồng thời:
1. Dữ liệu có cấu trúc phức tạp (văn bản, lịch sử phiên bản, phân loại đa nhãn 4 lĩnh vực / 47 chủ đề, cây điều khoản `legal_units`, phiên hội thoại chat).
2. Đồ thị quan hệ pháp lý (`document_relations`, `legal_provisions_relations`).
3. Chỉ mục tìm kiếm từ khóa tiếng Việt tốc độ cao (thay thế `BM25Index` trên RAM hiện mất ~10 giây nạp lại mỗi khi bật máy chủ).
4. Chỉ mục tìm kiếm vector ngữ nghĩa (`BAAI/bge-m3` 1024 chiều) có lọc theo thời điểm hiệu lực.

Đồng thời, dự án là một sản phẩm khóa luận đại học cần chạy mượt cả trên máy cá nhân (Windows/Linux không yêu cầu cụm hạ tầng đám mây đắt đỏ) lẫn dễ dàng đóng gói bằng `docker compose up`.

---

## 2. Các Phương án Cân nhắc (Options Considered)

### Phương án 1: Thuần PostgreSQL 16 + `pgvector` + PostgreSQL Full-Text Search (qua Docker)
- **Ưu điểm:** Gom toàn bộ dữ liệu quan hệ, lịch sử phiên bản, bảng cạnh đồ thị và vector vào **một hệ quản trị CSDL duy nhất** đảm bảo toàn vẹn giao dịch ACID; lọc kết hợp metadata + thời gian + vector ngay trong một truy vấn SQL.
- **Nhược điểm:** Bắt buộc phải bật Docker hoặc cài PostgreSQL + tiện ích mở rộng `pgvector` trên Windows mỗi khi chạy dev hoặc `pytest`.

### Phương án 2: Thuần SQLite (WAL mode + FTS5) + ChromaDB hiện hữu
- **Ưu điểm:** Không cần cài thêm bất kỳ dịch vụ máy chủ nào ngoài Python; chạy trực tiếp trên Windows/Linux trong 1 giây; tái sử dụng ngay chỉ mục `chroma_db/` sẵn có; `SQLite FTS5` tích hợp sẵn thuật toán BM25 viết bằng C cực nhanh.
- **Nhược điểm:** Dữ liệu quan hệ (SQLite) và vector (ChromaDB) nằm ở 2 kho file khác nhau, cần cơ chế đồng bộ giao dịch ở tầng ứng dụng.

### Phương án 3 (Đề xuất): Tầng `StorageRepository` trừu tượng dùng SQLAlchemy 2.0 — hỗ trợ PostgreSQL + `pgvector` cho triển khai chuẩn và SQLite WAL + FTS5 + ChromaDB cho chạy cục bộ / kiểm thử nhanh
- **Ưu điểm:**
  - Áp dụng đúng nguyên lý **Dependency Inversion (SOLID)**: toàn bộ nghiệp vụ, NLP, Agent và UI làm việc qua interface `LegalRepository` và `VectorStore`.
  - Khi chạy `pytest` hoặc chạy nhanh trên máy cá nhân Windows không cần bật Docker DB: tự động dùng SQLite WAL + FTS5 + ChromaDB.
  - Khi chạy `docker compose up` ở chế độ sản phẩm: cấu hình `DATABASE_URL=postgresql+psycopg://...` dùng PostgreSQL + `pgvector`.
- **Nhược điểm:** Tốn thêm khoảng 150–200 dòng code adapter ở tầng `src/storage/`, hoàn toàn nằm trong tầm kiểm soát của Backend Engineer Agent.

---

## 3. Quyết định Đề xuất (Decision)

Đề xuất chọn **Phương án 3** (mặc định triển khai schema SQLAlchemy 2.0 tương thích cả PostgreSQL lẫn SQLite, ưu tiên hoàn thiện adapter SQLite WAL + FTS5 + ChromaDB/pgvector tùy theo lựa chọn xác nhận của Project Owner).

---

## 4. Hệ quả (Consequences)

- **Tích cực:** Mọi bài kiểm thử của QA Engineer chạy độc lập trong vài giây không phụ thuộc Docker daemon; hệ thống vẫn đạt kiến trúc chuẩn công nghiệp khi đóng gói sản phẩm với PostgreSQL + `pgvector`.
- **Cần kiểm soát:** Mọi truy vấn ORM phải viết bằng cú pháp chuẩn SQLAlchemy 2.0, tách riêng phần truy vấn đặc thù FTS/Vector vào lớp Adapter cụ thể.
