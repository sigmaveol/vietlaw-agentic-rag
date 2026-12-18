# ROADMAP — Lộ trình Nâng cấp Hệ thống `vn-legal-qa` v2.0

Lộ trình được thiết kế theo nguyên tắc **Tăng trưởng An toàn (Incremental & Test-Driven Upgrade)**: đo benchmark gốc trước khi tối ưu, vá dứt điểm các lỗi nền tảng, xây dựng tầng dữ liệu & hiệu lực chuẩn pháp lý, sau đó nâng cấp tốc độ suy luận và giao diện người dùng cuối.

---

## Tổng quan 5 Chặng (Milestones)

```mermaid
flowchart LR
    M0["M0: Khảo sát, Kiến trúc & Phê duyệt (Giai đoạn 1-4)"] --> M1["M1: Benchmark Gốc, Clean Core & Vá Lỗi Nền tảng"]
    M1 --> M2["M2: Data Platform 10 Bước, Taxonomy Đa nhãn & Hiệu lực"]
    M2 --> M3["M3: Đồ thị Tri thức Pháp luật & Tối ưu Tốc độ/RAG Streaming"]
    M3 --> M4["M4: Giao diện AI Chatbot Chuyên nghiệp & Nghiệm thu Tổng thể"]
```

---

## Chi tiết Từng Chặng & Tiêu chí Hoàn thành (Exit Criteria)

### Milestone 0 (M0): Audit, Kiến trúc, Phân rã Task & Phê duyệt Kế hoạch *(Hiện tại)*
- **Phụ trách:** Tech Lead Agent → Trình **Project Owner** phê duyệt (Gate 1 / Giai đoạn 4).
- **Hạng mục bàn giao:**
  - Bộ hồ sơ quản trị đầy đủ trong `project-management/` (`PROJECT_BRIEF.md`, `ARCHITECTURE.md`, `ROADMAP.md`, `TASK_BOARD.md`, `AGENT_RULES.md`, `tasks/TASK_TEMPLATE.md`, `reports/PHASE1_AUDIT_REPORT.md`, `decisions/ADR-001`).
- **Tiêu chí qua cổng (Exit Criteria):** Project Owner phê duyệt kiến trúc, danh mục ưu tiên và cho phép bước sang Giai đoạn 5 (Triển khai).

---

### Milestone 1 (M1): Đo Benchmark Gốc, Tái cấu trúc Lõi Sạch & Vá 6 Lỗi Hiện hữu
- **Phụ trách:** `Performance Engineer`, `Backend Engineer`, `Legal NLP Engineer`, `QA Engineer`.
- **Mục tiêu:**
  1. Thiết lập bộ đo hiệu năng chuẩn Trước – Sau (`TASK-001`) ghi nhận đường cơ sở trên phần cứng hiện tại trước khi tối ưu.
  2. Thống nhất quản lý cấu hình an toàn (`src/core/config.py`), structured logging, phân cấp ngoại lệ và dọn dẹp mã nguồn trùng lặp/file rác có sao lưu trước (`TASK-002`).
  3. Vá triệt để 6 lỗi đã xác minh (`BUG-01` ConnectTimeout Windows, `BUG-02` lọc hiệu lực `date=None` với văn bản chưa hiệu lực, `BUG-03` lỗ hổng `"any"` trong `_safe_date`, `BUG-04` phân biệt hoa/thường `Dieu50A`, `BUG-05` mở rộng regex mã trích dẫn & tách câu pháp lý, loại bỏ hack `__closure__`) (`TASK-003`, `TASK-004`).
- **Tiêu chí hoàn thành:** `pytest -q` đạt **100% pass trên Windows** (không còn lỗi test fallback); báo cáo benchmark đường cơ sở được lưu vào `project-management/reports/`.

---

### Milestone 2 (M2): Nền tảng Dữ liệu Tự động 10 Bước, Phân loại Đa nhãn & Hiệu lực Đa tầng
- **Phụ trách:** `Backend Engineer`, `Legal NLP Engineer`, `Data Engineer`, `QA Engineer`.
- **Mục tiêu:**
  1. Triển khai schema cơ sở dữ liệu chuẩn hóa (`documents`, `document_versions`, `legal_units`, `chunks`, `document_sources`, taxonomy 4 lĩnh vực / 47 chủ đề) và nạp chuyển đổi toàn bộ dữ liệu hiện có không mất mát (`TASK-005`).
  2. Xây dựng bộ phân loại đa chiều tách biệt `Document Group` (VBQPPL vs VBHN vs Hệ thống hóa vs Hành chính), `Document Type`, `Authority` và gán đa nhãn lĩnh vực/chủ đề (`TASK-006`).
  3. Xây dựng công cụ quản lý 7 trạng thái hiệu lực (`EFFECTIVE`, `PARTIALLY_EFFECTIVE`, `NOT_YET_EFFECTIVE`, `EXPIRED`, `REPEALED`, `SUSPENDED`, `UNKNOWN`) ở cả cấp văn bản và cấp Điều/Khoản, tuân thủ nghiêm quy chế không coi VBHN là VBQPPL độc lập (`TASK-007`).
  4. Xây dựng pipeline thu thập, bóc tách, chuẩn hóa Unicode NFC, khử trùng SHA-256, cổng kiểm định `VALIDATED` và bộ lập lịch đồng bộ gần thời gian thực từ nguồn chính thống (`TASK-008`, `TASK-009`).
- **Tiêu chí hoàn thành:** Vận hành trơn tru máy trạng thái `RAW -> EXTRACTED -> NORMALIZED -> VALIDATED -> INDEXED`; truy vết đầy đủ `source_url`, `issued_date`, `effective_date`, `collected_at`, `updated_at`; độ chính xác kiểm thử trạng thái hiệu lực trên bộ test chuẩn đạt 100%.

---

### Milestone 3 (M3): Đồ thị Tri thức Pháp luật, Tối ưu Hiệu năng & Async Streaming RAG
- **Phụ trách:** `Legal NLP Engineer`, `Performance Engineer`, `Backend Engineer`, `QA Engineer`.
- **Mục tiêu:**
  1. Trích xuất 10 loại quan hệ pháp lý (`AMENDS`, `SUPPLEMENTS`, `REPLACES`, `REPEALS`, `SUSPENDS`, `GUIDES`, `CONSOLIDATES`...) và xây dựng dịch vụ truy vấn Đồ thị Tri thức Pháp luật (`TASK-010`, `TASK-011`).
  2. Thay thế `BM25Index` khởi tạo lại trên RAM bằng chỉ mục bền vững trên đĩa (`FTS5`/PostgreSQL FTS), tối ưu Reranker CPU (ONNX INT8 + Early-Exit), tái sử dụng embedding câu hỏi và bổ sung Multi-tier Response Cache gắn mã băm phiên bản kho luật (`TASK-012`, `TASK-013`).
  3. Gỡ bỏ `threading.Lock()` toàn cục trên API, chuyển sang `AsyncLLM` + `ContextVar`, bổ sung Fast Pre-Router + Confidence-Gated Grading và mở API v2 đầy đủ (`/api/v2/ask/stream` SSE, `/api/v2/search`, `/api/v2/documents`, `/api/v2/graph`) vẫn tương thích ngược 100% với v1 (`TASK-014`, `TASK-015`).
- **Tiêu chí hoàn thành:** Báo cáo benchmark Trước – Sau chứng minh rõ hệ số tăng tốc ở từng kịch bản (Cache Hit, Tra cứu trực tiếp, Tìm kiếm lai, TTFT Streaming và Thông lượng đồng thời đa người dùng) mà không làm giảm `Faithfulness` và `Citation Precision`.

---

### Milestone 4 (M4): Giao diện AI Chatbot Chuyên nghiệp & Nghiệm thu Cuối cùng
- **Phụ trách:** `Frontend Engineer`, `QA Engineer`, `Tech Lead` → Trình **Project Owner** nghiệm thu (Gate 2 / Giai đoạn 7).
- **Mục tiêu:**
  1. Nâng cấp giao diện Chatbot hiện đại: hiển thị câu trả lời streaming thời gian thực, hỗ trợ bảng biểu Markdown & định dạng điều khoản chuẩn pháp quy, quản lý phiên hội thoại lưu DB bền vững (`TASK-016`).
  2. Xây dựng khu vực Tra cứu văn bản theo cây mục lục, bộ lọc đa nhãn, thẻ trích dẫn hiển thị đủ 4 mốc ngày + đường dẫn gốc và khung trực quan hóa quan hệ văn bản / Đồ thị Tri thức responsive trên cả Desktop và Mobile (`TASK-017`).
  3. Thực hiện kiểm thử hồi quy, bảo mật cấu hình, đóng gói Docker và kiểm toán nghiệm thu độc lập toàn hệ thống (`TASK-018`).
- **Tiêu chí hoàn thành:** Toàn bộ bộ test tự động xanh 100%; báo cáo đánh giá chất lượng & hiệu năng cuối cùng hoàn tất để bàn giao cho Project Owner nghiệm thu.
