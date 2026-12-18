# BÁO CÁO AUDIT REPOSITORY GIAI ĐOẠN 1 (`vn-legal-qa`)

- **Ngày thực hiện:** 2026-12-04
- **Thực hiện bởi:** Tech Lead Agent
- **Phạm vi khảo sát:** Toàn bộ cây thư mục `d:\workspace\vn-legal-qa` (`src/`, `data/`, `eval/`, `tests/`, `Dockerfile`, `docker-compose.yml`, `docs/HANDOFF.md`)
- **Cam kết tuân thủ:** Chưa chỉnh sửa bất kỳ file hiện có nào; không chạy bất kỳ lệnh Git nào.

---

## 1. Tóm tắt Tài sản Kỹ thuật Đã Xác minh (`[VERIFIED]`)

| Hạng mục | Hiện trạng thực tế trong Repository | Đánh giá chất lượng |
|---|---|---|
| **Kho dữ liệu pháp luật** | 5 bộ luật gốc (`BLDS2015`, `BLLD2019`, `BLLD2012`, `LDN2020`, `LTM2005`), tổng cộng **1.693 Điều** và **4.853 Khoản** trong `data/processed/`. | Dữ liệu sạch ở cấp Điều/Khoản nhưng tĩnh hoàn toàn, thiếu văn bản sửa đổi/hướng dẫn. |
| **Tác tử Agentic-RAG** | Đồ thị LangGraph 7 nút (`src/agent/`), kiểm chứng trích dẫn 2 tầng (regex + LLM). Trên 209 câu kiểm thử (`eval/results/agent_rq3_ablation209.md`): đạt **Faithfulness = 0.992**, **Citation Precision = 0.870**, chặn **96/97** mồi trích dẫn sai (`verify_attack.md`). | Lõi RAG học thuật rất chắc chắn, cần giữ nguyên tinh thần kiểm chứng khi nâng cấp. |
| **Bộ kiểm thử tự động** | 24 file test trong `tests/`. Chạy thực tế `pytest -q` trên môi trường Windows hiện tại (65,34 giây): **373 passed, 1 failed, 19 skipped**. | Độ phủ unit test cao, dùng Fake/Mock tốt không tốn quota LLM; có 1 lỗi thực tế trên Windows cần vá ngay. |
| **Giao diện người dùng** | Bản chính NiceGUI (`src/ui/web/`, 3 cột, xem toàn văn Điều tô sáng Khoản) và bản thử nghiệm cũ Streamlit (`src/ui/app.py`). | Bố cục cơ bản tốt nhưng chưa có streaming, mất sạch lịch sử khi tải lại trang và chưa có trình duyệt dữ liệu/đồ thị. |

---

## 2. Đánh giá Khoảng cách so với 8 Chức năng Cốt lõi

| Chức năng cốt lõi | Trạng thái hiện tại | Khoảng cách cần nâng cấp |
|---|---|---|
| **1. Tra cứu văn bản & điều khoản** | Chỉ có `GET /api/article/{law_id}/{article}` lấy 1 Điều rời rạc. | Thiếu API & UI duyệt cây mục lục (`Phần -> Chương -> Mục -> Điều -> Khoản -> Điểm`) và danh mục lọc văn bản. |
| **2. Tìm kiếm từ khóa & ngữ nghĩa** | Đã có `BM25Index` + `DenseIndex` + `RRF` + `CrossEncoder` bên trong `Retriever`. | Chưa tách thành endpoint tìm kiếm độc lập (`/api/v2/search`); BM25 chưa lưu bền vững xuống đĩa. |
| **3. Hỏi đáp RAG có trích dẫn** | Hoạt động tốt trên 5 bộ luật gốc. | Chưa hỗ trợ streaming token; regex trích dẫn đang khóa cứng định dạng `BLDS2015`; chưa cảnh báo điều khoản bị sửa đổi bởi văn bản khác. |
| **4. Phân loại văn bản đa nhãn** | Chỉ gắn tay 1 trường chuỗi đơn `domain` trong `data/raw/laws.json`. | Thiếu hoàn toàn taxonomy 4 lĩnh vực / 47 chủ đề, tách biệt `Document Group` (VBQPPL vs VBHN vs Hành chính) và bộ phân loại đa nhãn tự động. |
| **5. Theo dõi hiệu lực & lịch sử** | Chỉ xét 2 trạng thái cấp văn bản (`Còn hiệu lực`, `Hết hiệu lực`) bằng `effective_date <= d < expiry_date`. | Thiếu 7 trạng thái chuẩn (`EFFECTIVE`, `PARTIALLY_EFFECTIVE`, `NOT_YET_EFFECTIVE`, `EXPIRED`, `REPEALED`, `SUSPENDED`, `UNKNOWN`) và hiệu lực riêng cấp Điều/Khoản. |
| **6. Trích xuất quan hệ văn bản** | **Chưa có (0%).** | Cần xây dựng bộ trích xuất 10 loại quan hệ (`AMENDS`, `SUPPLEMENTS`, `REPLACES`, `REPEALS`, `SUSPENDS`, `GUIDES`, `CONSOLIDATES`...) ở cả cấp văn bản và điều khoản. |
| **7. Đồ thị tri thức pháp luật** | **Chưa có (0%).** | Cần bảng cạnh đồ thị, dịch vụ truy vấn mở rộng ngữ cảnh theo quan hệ hiệu lực và giao diện trực quan hóa. |
| **8. Đồng bộ dữ liệu tự động** | **Chưa có (0%).** Tải file `.doc` và chạy `mineru` thủ công ngoài repo. | Cần pipeline tự động 10 bước, lập lịch kiểm tra văn bản mới/thay đổi, lưu `source_url`, `collected_at`, `sha256` và cổng kiểm định `VALIDATED`. |

---

## 3. Phân tích Hiệu năng & Nút thắt Cổ chai từ Số liệu Đo thật (`[VERIFIED]`)

Tổng hợp từ `eval/results/retrieval_rq1.md`, `eval/results/agent_rq3_latency.md` và phân tích 96 bản ghi trong `eval/results/agent_rq3_latency.jsonl` (cấu hình `full`):

1. **Nút thắt số 1 — Cross-Encoder Reranker trên CPU (`~6.528 ms/lượt`, chiếm ~38–40% thời gian tính toán):**
   - Trong `retrieval_rq1.md`: `BM25` mất **13 ms**, `Dense` mất **195 ms**, `Hybrid RRF` chỉ mất **154 ms**, nhưng `hybrid_rerank` vọt lên **6.656 ms** vì chạy `BAAI/bge-reranker-v2-m3` FP32 tuần tự trên CPU cho 10 ứng viên. Nếu nút `grade` viết lại truy vấn 2 lần, riêng bước `retrieve` tiêu tốn tới **~19,5 giây**.
2. **Nút thắt số 2 — Chuỗi 4 lượt gọi LLM tuần tự + Ngủ giãn cách RPM (`~9.600 ms` mạng/LLM + `12.600 ms` ngủ throttle):**
   - Trung bình 1 câu hỏi ở cấu hình `full` gọi **3,98 lượt LLM** (`route`: `2.723 ms` → `grade`: `2.517 ms` → `generate`: `2.296 ms` → `verify`: `3.062 ms`).
   - Do `.env.example` đặt `LLM_MIN_INTERVAL=4.2` giây, hàm `LLM._throttle()` (`src/generation/llm.py:38-44`) bắt hệ thống ngủ thêm `3 × 4,2s = 12,6 giây` ngay trong cùng một câu hỏi, đẩy tổng thời gian phản hồi thực tế lên **~28–43 giây/câu**.
   - Đặc biệt, bảng đối chứng 209 câu (`agent_rq3_ablation209.md`) chứng minh cấu hình `no_grading` giảm độ trễ trung vị từ **15,86 s xuống 8,84 s** mà chênh lệch `correctness` so với `full` bằng đúng **`0.000`** — tức nút `grade` đang bị gọi thừa cho cả những câu mà kết quả truy xuất đã đạt độ tin cậy rất cao (`score > 0.95`).
3. **Nút thắt số 3 — Không có Streaming (`generate`) & Không có Query Cache cấp API:**
   - Người dùng phải đợi hoàn tất cả 5 bước (16–40 giây) mới nhìn thấy ký tự đầu tiên (`Time-To-First-Token == Total Latency`).
4. **Nút thắt số 4 — Khóa cứng toàn máy chủ (`threading.Lock()` tại `src/api/main.py:49`):**
   - Mọi request `/api/ask` bị xếp hàng nối đuôi nhau chỉ vì các biến đếm `self.requests`, `self.calls`, `self.waited` được gắn trực tiếp làm thuộc tính dùng chung trên singleton `LLM` (`src/generation/llm.py:28-31`).
5. **Nút thắt khởi động — `BM25Index` tách từ lại từ đầu mỗi lần bật process (`src/retrieval/bm25.py:20-23`):**
   - Gọi `underthesea.word_tokenize` trên toàn bộ 4.853 khoản trong RAM mỗi khi khởi động; nếu kho mở rộng lên 50.000–100.000 khoản, thời gian khởi động sẽ kéo dài nhiều phút và tốn hàng GB RAM.

> **Nhận định kỹ thuật về mục tiêu tăng tốc 50 lần:**
> - **Khả thi đạt và vượt 50 lần (`< 50 ms`, tức 300x–500x):** Với truy vấn trúng bộ nhớ đệm thông minh (Exact/Normalized/Semantic Cache gắn phiên bản dữ liệu) và các thao tác tra cứu trực tiếp Điều khoản / tìm kiếm lai qua FTS5 + HNSW không gọi LLM.
> - **Khả thi đạt 25–45 lần cho bước Truy xuất (`6.656 ms -> 150–250 ms`) và Thời gian hiển thị chữ đầu tiên TTFT (`~28.500 ms -> 600–900 ms` nhờ Fast Pre-Router + SSE Streaming).**
> - **Giới hạn vật lý cần minh bạch:** Tổng thời gian sinh trọn vẹn câu trả lời mới hoàn toàn qua LLM đám mây (Cold Full Generation + Verification) chịu giới hạn tốc độ sinh token mạng ngoài (~2,5 – 4,5 giây, tức nhanh hơn ~6–11 lần so với 28,5 giây hiện tại). Mọi con số cụ thể sẽ được chứng minh bằng script benchmark Trước – Sau ở Giai đoạn 5 & 6.

---

## 4. Danh mục Lỗi Hiện hữu (`BUG`) & Nợ Kỹ thuật (`DEBT`) Cần Xử lý

### Nhóm Lỗi Thực tế Đã Phát hiện (`[VERIFIED]`)
- **`BUG-01` (Đang làm fail `pytest` trên Windows):** `src/ui/web/api/client.py:76` chỉ bắt `httpx.ConnectError` khi chuyển sang `local_fallback`. Trên Windows, kết nối tới cổng đóng vượt ngưỡng `connect=1.5s` và ném `httpx.ConnectTimeout`, khiến cơ chế fallback chết hoàn toàn và làm fail test `tests/test_nicegui_web.py::test_client_reports_fallback_and_recovers`.
- **`BUG-02` (Sai hiệu lực với văn bản chưa có hiệu lực):** `src/retrieval/filters.py:20-33` khi `date=None` chỉ kiểm tra `expiry_date is None` (`effective_to == 99991231`) mà bỏ qua `effective_date <= today`. Văn bản mới ban hành thuộc trạng thái `NOT_YET_EFFECTIVE` sẽ bị truy xuất nhầm như văn bản đang có hiệu lực thi hành.
- **`BUG-03` (Lỗ hổng vượt bộ lọc ngày qua chuỗi `"any"`):** `src/retrieval/filters.py:11` chấp nhận chuỗi `"any"` (`ANY_DATE`) trong `check_date()`. Nếu LLM ở nút `route` trả về `"event_date": "any"`, hàm `_safe_date()` (`src/agent/nodes.py:28-33`) giữ nguyên `"any"` và vô hiệu hóa toàn bộ việc lọc hiệu lực dù đang chạy chính sách `date_policy="event"`.
- **`BUG-04` (Lỗi phân biệt hoa/thường số Điều có chữ cái & quét `O(N)`):** `src/retrieval/retriever.py:103-105` đổi `number` sang chữ thường (`Dieu50a`), lệch với `chunk_id` giữ chữ hoa (`Dieu50A`) trong `legal_chunker.py:45`, làm `get_article` trả `None` cho các điều bổ sung kiểu `Điều 50A`.
- **`BUG-05` (Khóa cứng định dạng mã trích dẫn & lỗi tách câu pháp lý):**
  - `ID_RE = re.compile(r"[A-Z]+\d{4}_Dieu\w+")` tại `src/generation/citations.py:7` (và regex tương tự ở `client.py:31`, `chat_message.py:17`) từ chối mọi mã Nghị định, Thông tư, Luật sửa đổi không có dạng `<CHỮ><4 SỐ>`.
  - `_SPLIT_RE` tại `src/generation/citations.py:10` cắt câu sai sau các chữ viết tắt có dấu chấm (`Đ.`, `Tp.`, `NĐ-CP.`); `lost_sentences` (`citations.py:82-86`) dùng chỉ số câu ghép theo vị trí nên dễ lệch khi câu trả lời thay đổi số câu; `drop_citations` làm rơi chữ thường nằm chung ngoặc vuông với mã trích dẫn.
- **`BUG-06` (Cắt cụt điều luật dài khi Rerank):** `make_reranker` (`src/retrieval/retriever.py:35`) đặt `max_length=512`, làm cắt cụt nội dung của các Điều dài (56/1.693 Điều trong kho hiện tại).

### Nhóm Nợ Kỹ thuật & Mã nguồn Dư thừa (`[VERIFIED]`)
- **`DEBT-01` (Ép phẳng JSON cấu trúc rồi parse lại bằng regex & rơi rớt metadata):** `src/ingestion/legal_chunker.py:26-39, 179-220` biến cây JSON trong `data/structured/*.json` về text phẳng rồi dùng regex cắt lại, làm mất `Part`, mất tiêu đề `Chapter`/`Section`, không tách cấp `Point`, và bỏ rơi `issued_date`, `number`, `domain`, `source` khỏi `chunks.jsonl`.
- **`DEBT-02` (Prompt Stuffing trong nút `route`):** `src/generation/prompts.py:103-111` chèn toàn bộ danh sách văn bản vào system prompt của `route`, không thể mở rộng khi số lượng văn bản tăng lên hàng trăm/nghìn.
- **`DEBT-03` (Mã nguồn trùng lặp & không còn sử dụng):**
  - `data/legal_chunker.py` (341 dòng) và `data/chunks/*.chunks.jsonl` hoàn toàn không được sử dụng.
  - Hàm `article_key()` viết lặp ở `src/ingestion/legal_chunker.py:190` và `src/ui/article_view.py:7`.
  - Hàm `_load_env_file()` tự viết ở `src/generation/llm.py:116` trùng chức năng với `python-dotenv` đã cài trong `requirements.txt`.
  - Giao diện cũ `src/ui/app.py` (Streamlit) lặp lại các hằng số và hàm diễn giải trace của `src/ui/web/` (NiceGUI).
  - Các file tạm trống/rác: `src/ingestion/t.txt`, `src/retrieval/t.txt`, `src/generation/t.txt`, `data/processed/test.txt`, `readme.txt`.
- **`DEBT-04` (Hack `__closure__` nội bộ FastAPI):** `src/ui/web/api/local_fallback.py:182-187` can thiệp trực tiếp vào `route.endpoint.__closure__` của FastAPI để gán `agent`, rất dễ vỡ khi nâng cấp FastAPI hoặc thêm middleware.
- **`DEBT-05` (Mất lịch sử hội thoại khi tải lại trang):** `PageState.conversations` trong `src/ui/web/pages/chat.py:67` chỉ nằm trong RAM của tiến trình phiên tab hiện tại, chưa được lưu xuống cơ sở dữ liệu.
