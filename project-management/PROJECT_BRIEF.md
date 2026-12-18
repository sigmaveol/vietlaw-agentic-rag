# PROJECT BRIEF — Nền tảng Dữ liệu & Hỏi đáp Pháp luật Việt Nam (`vn-legal-qa` v2.0)

- **Phiên bản tài liệu:** 1.0 (Giai đoạn Khảo sát & Lập kế hoạch)
- **Ngày cập nhật:** 2026-12-04
- **Quản trị:** Project Owner (Người dùng) & Tech Lead Agent

---

## 1. Tầm nhìn & Bối cảnh Dự án

Dự án khởi đầu từ hệ thống nghiên cứu **Agentic-RAG hỏi đáp pháp luật Việt Nam** (`vn-legal-qa` v1.0, quy mô tĩnh 5 bộ luật, 1.693 Điều, 4.853 Khoản). Mục tiêu nâng cấp là phát triển hệ thống thành một **Nền tảng Dữ liệu Pháp luật & Trợ lý Hỏi đáp AI cấp độ sản phẩm (Release-Grade LegalTech Platform)** có khả năng:
1. Tự động thu thập, chuẩn hóa, phân loại đa nhãn và quản lý vòng đời hiệu lực pháp lý của văn bản gần thời gian thực.
2. Mô hình hóa quan hệ sửa đổi, bổ sung, thay thế, bãi bỏ, hướng dẫn và hợp nhất thành **Đồ thị Tri thức Pháp luật (Legal Knowledge Graph)**.
3. Phản hồi nhanh vượt trội (hướng tới cải thiện tốc độ tới 50 lần ở các luồng có benchmark chứng minh), phục vụ đa người dùng bất đồng bộ và hiển thị câu trả lời streaming theo thời gian thực kèm trích dẫn nguồn kiểm chứng được.

---

## 2. Phạm vi 4 Lĩnh vực Pháp luật Thống nhất

Toàn bộ 4 lĩnh vực dùng chung **một cơ sở dữ liệu, một hệ phân loại (taxonomy) đa nhãn và một data pipeline thống nhất**, hỗ trợ các tình huống pháp lý giao thoa liên lĩnh vực:

| Mã lĩnh vực | Tên lĩnh vực | Văn bản hạt nhân tiêu biểu | Các chủ đề con (Sub-topics) trong Taxonomy |
|---|---|---|---|
| `CIVIL_LAW` | Pháp luật Dân sự | Bộ luật Dân sự 2015 (`91/2015/QH13`) & văn bản hướng dẫn | `CIVIL_GENERAL`, `PERSON`, `LEGAL_ENTITY`, `PROPERTY`, `CIVIL_TRANSACTION`, `CONTRACT`, `OBLIGATION`, `COMPENSATION`, `INHERITANCE`, `CIVIL_REPRESENTATION`, `CIVIL_LIMITATION` |
| `LABOR_LAW` | Pháp luật Lao động | Bộ luật Lao động 2019 (`45/2019/QH14`), BLLĐ 2012 (`10/2012/QH13` - đối chiếu lịch sử), Luật Việc làm, BHXH, ATVSLĐ & Nghị định hướng dẫn | `LABOR_GENERAL`, `LABOR_CONTRACT`, `RECRUITMENT`, `WAGES`, `WORKING_TIME`, `REST_TIME`, `DISCIPLINE`, `TERMINATION`, `LABOR_SAFETY`, `COLLECTIVE_BARGAINING`, `LABOR_DISPUTE`, `FOREIGN_WORKER` |
| `COMMERCIAL_LAW` | Pháp luật Thương mại | Luật Thương mại 2005 (`36/2005/QH11`), Luật Quản lý ngoại thương & Nghị định hướng dẫn | `COMMERCIAL_GENERAL`, `GOODS_SALE`, `SERVICE_PROVISION`, `COMMERCIAL_AGENCY`, `COMMERCIAL_BROKERAGE`, `PROMOTION`, `COMMERCIAL_AUCTION`, `LOGISTICS`, `INTERNATIONAL_TRADE`, `COMMERCIAL_CONTRACT`, `COMMERCIAL_PENALTY`, `COMMERCIAL_DISPUTE` |
| `ENTERPRISE_LAW` | Pháp luật Doanh nghiệp | Luật Doanh nghiệp 2020 (`59/2020/QH14`), các Luật sửa đổi bổ sung & Nghị định đăng ký doanh nghiệp | `ENTERPRISE_GENERAL`, `BUSINESS_REGISTRATION`, `ENTERPRISE_TYPES`, `CHARTER_CAPITAL`, `SHAREHOLDER`, `MEMBER`, `CORPORATE_GOVERNANCE`, `LEGAL_REPRESENTATIVE`, `ENTERPRISE_RESTRUCTURING`, `MERGER_ACQUISITION`, `DISSOLUTION`, `BANKRUPTCY` |

---

## 3. 8 Chức năng Cốt lõi

1. **Tra cứu văn bản và điều khoản pháp luật** theo cây cấu trúc chuẩn (`Phần -> Chương -> Mục -> Tiểu mục -> Điều -> Khoản -> Điểm`).
2. **Tìm kiếm kết hợp từ khóa (BM25/FTS) và ngữ nghĩa (Vector + Reranker)** có lọc siêu dữ liệu.
3. **Hỏi đáp pháp luật bằng Agentic-RAG**, xét đúng phiên bản hiệu lực tại thời điểm sự việc và kiểm chứng trích dẫn 2 tầng.
4. **Phân loại văn bản pháp luật đa nhãn** (Nhóm văn bản, Loại hình văn bản, Cơ quan ban hành, Đa lĩnh vực, Đa chủ đề).
5. **Theo dõi hiệu lực và lịch sử thay đổi văn bản** ở cả cấp văn bản và cấp Điều/Khoản (`EFFECTIVE`, `PARTIALLY_EFFECTIVE`, `NOT_YET_EFFECTIVE`, `EXPIRED`, `REPEALED`, `SUSPENDED`, `UNKNOWN`).
6. **Trích xuất quan hệ pháp lý giữa các văn bản và điều khoản** (`AMENDS`, `SUPPLEMENTS`, `REPLACES`, `REPEALS`, `SUSPENDS`, `GUIDES`, `CONSOLIDATES`, `IMPLEMENTS`, `REFERENCES`, `RELATED_TO`).
7. **Xây dựng và truy vấn Đồ thị Tri thức Pháp luật (Legal Knowledge Graph)** hỗ trợ cảnh báo điều khoản bị sửa đổi/bãi bỏ và mở rộng ngữ cảnh RAG.
8. **Quản lý và đồng bộ dữ liệu tự động gần thời gian thực** từ nguồn chính thống kèm lưu vết nguồn gốc (`source_url`, `issued_date`, `effective_date`, `collected_at`, `updated_at`, `sha256`).

---

## 4. Các Nguyên tắc Nghiệp vụ & Kỹ thuật Bất biến

1. **Tính chính danh của dữ liệu pháp luật:** Tuyệt đối không tự bịa nội dung điều luật, trạng thái hiệu lực hoặc nguồn trích dẫn. Ưu tiên nguồn chính thức của Nhà nước (`vbpl.vn`, `phapdien.moj.gov.vn`, `congbao.chinhphu.vn`).
2. **Phân biệt 4 mốc thời gian độc lập:** `issued_date` (ngày ban hành), `effective_date` (ngày bắt đầu có hiệu lực), `expiry_date` (ngày hết hiệu lực toàn bộ/từng phần) và `collected_at` / `updated_at` (thời điểm hệ thống thu thập/cập nhật).
3. **Không suy đoán hiệu lực giản đơn:** Không tự suy diễn trạng thái hiệu lực chỉ từ ngày ban hành hoặc chỉ so sánh `effective_date` với ngày hiện tại mà bỏ qua văn bản sửa đổi, bãi bỏ, đình chỉ hoặc điều khoản chuyển tiếp.
4. **Quy chế Văn bản hợp nhất (VBHN):** Không coi Văn bản hợp nhất là một loại Văn bản quy phạm pháp luật (VBQPPL) độc lập và không bao giờ xóa VBQPPL gốc khi nạp VBHN. Khi trích dẫn căn cứ pháp lý, hệ thống phải quy chiếu về VBQPPL gốc và VBQPPL sửa đổi, bổ sung.
5. **Phân loại VBQPPL và Văn bản hành chính:** Không phân loại chỉ dựa vào từ đầu tiêu đề (ví dụ *"Quyết định"*, *"Chỉ thị"*), mà phải xét đồng thời thẩm quyền cơ quan ban hành, thể thức số hiệu và tính quy phạm.
6. **Trung thực về Hiệu năng:** Mọi tuyên bố tăng tốc (bao gồm mục tiêu hướng tới 50x) bắt buộc phải có số liệu benchmark Trước – Sau trên cùng dữ liệu và phần cứng; không cam kết khống khi chưa có kết quả đo.

---

## 5. Ngăn xếp Công nghệ

### Đã xác minh trong Repository hiện tại (`[VERIFIED]`)
- **Ngôn ngữ & Runtime:** Python 3.14, PyTorch CPU (`2.14.1`).
- **NLP & Truy xuất:** `underthesea==9.5.0`, `rank-bm25==0.2.2`, `sentence-transformers==6.1.0` (`BAAI/bge-m3`, `BAAI/bge-reranker-v2-m3`), `chromadb==1.5.9`.
- **Tác tử & LLM:** `langgraph==1.2.15`, `openai==3.26.1` (kết nối Gemini `gemini-3.1-flash-lite` cho tác tử và Groq `openai/gpt-oss-120b` cho bộ chấm).
- **Backend & Frontend:** `fastapi==0.143.0`, `uvicorn==0.54.0`, `nicegui==3.18.0` (chính), `streamlit==1.65.0` (bản nháp cũ), `httpx`.
- **Kiểm thử & Đóng gói:** `pytest==9.1.1`, Docker & Docker Compose.

### Đề xuất bổ sung cho bản nâng cấp v2.0 (`[PROPOSED — CHỜ PHÊ DUYỆT]`)
- **Lưu trữ quan hệ & Tìm kiếm toàn văn:** SQLAlchemy 2.0 hỗ trợ **PostgreSQL + `pgvector`** (môi trường chuẩn sản phẩm) và **SQLite WAL + FTS5** (chế độ chạy cục bộ gọn nhẹ không cần cài server ngoài cho sinh viên phát triển/chấm khóa luận).
- **Đồng bộ & Bóc tách tài liệu:** `APScheduler` (lập lịch near real-time), `BeautifulSoup4` / `lxml`, `python-docx`, `PyMuPDF` (`fitz`).
- **Tăng tốc Suy luận & Streaming:** `onnxruntime` (lượng tử hóa INT8 cho Cross-Encoder Reranker trên CPU), `pydantic-settings`, Server-Sent Events (SSE) qua FastAPI `StreamingResponse`.
