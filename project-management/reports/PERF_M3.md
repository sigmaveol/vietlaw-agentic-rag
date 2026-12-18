# BÁO CÁO ĐO HIỆU NĂNG HỆ THỐNG — SAU TỐI ƯU HÓA (AFTER)

- **Chế độ chạy (`--mode`):** `after`
- **Thời điểm thu thập (UTC):** `2026-12-13T19:43:00Z`
- **Lệnh tái lập:** `python -m eval.benchmark_perf --mode after --out project-management/reports/PERF_BASELINE.md --json-out project-management/reports/perf_baseline.json`
- **Nguyên tắc đo lường:** 100% số liệu dưới đây được đo trực tiếp trên CPU hiện tại hoặc trích xuất nguyên vẹn từ tệp kết quả thực nghiệm gốc (`eval/results/retrieval_rq1.md`, `eval/results/retrieval_rq1.csv`, `eval/results/agent_rq3_latency.jsonl`), không gọi API LLM tốn quota và không sử dụng bất kỳ con số ước đoán giả định nào.

---

## 1. Cấu hình Phần cứng, Môi trường & Tập dữ liệu Đo

| Thông số | Giá trị thực tế |
|---|---|
| **CPU** | 11th Gen Intel(R) Core(TM) i5-11400H @ 2.70GHz (12 luồng logic) |
| **RAM vật lý** | 15.78 GB |
| **Hệ điều hành** | `Windows-11-10.0.26300-SP0` |
| **Python** | `3.14.6` — CPython (64bit) |
| **Kho dữ liệu (`chunks.jsonl`)** | **4853** khoản / **1693** Điều (5 bộ luật) |
| **Mẫu câu hỏi truy vấn trực tiếp** | **30** câu phân tầng cố định (`seed=2026`) từ `eval\test_cases.json` (tổng 209 câu) |
| **Chỉ mục cục bộ `chroma_db/`** | Sẵn sàng (`legal_chunks`: 4853 vector, chiều 1024) |

---

## 2. Bảng Tổng hợp Đường cơ sở Chuẩn hóa (Master Metrics Table)

> Bảng chuẩn hóa này dùng khóa `Metric ID` cố định để công cụ `--compare` tự động đối chiếu Trước – Sau ở Milestone 3.

| Metric ID | Hạng mục đo | n | Mean (ms) | p50 (ms) | p90 (ms) | p99 (ms) | Throughput (RPS) |
|---|---|---:|---:|---:|---:|---:|---:|
| `bm25_init_clause_header` | Khởi tạo BM25Index (4853 khoản, underthesea) | 3 | 38.55 | 33.64 | 49.24 | 52.76 | 25.94 |
| `bm25_search_top50` | Truy vấn BM25Index.search top-50 (30 câu thực tế) | 30 | 38.42 | 40.57 | 48.50 | 53.58 | 26.02 |
| `retriever_get_article` | Tra cứu trực tiếp Retriever.get_article (50 lượt) | 50 | 0.01 | 0.01 | 0.03 | 0.03 | 65427.90 |
| `chroma_hnsw_search_top50` | Truy vấn HNSW ChromaDB trực tiếp (legal_chunks, k=50) | 30 | 56.20 | 53.01 | 63.73 | 107.57 | 17.77 |
| `api_ask_single_client` | POST /api/ask 1 client tuần tự (SlowAgent 100 ms) | 8 | 103.70 | 103.22 | 105.02 | 107.64 | 9.64 |
| `api_ask_concurrent_4_clients` | POST /api/ask 4 clients đồng thời (khóa threading.Lock) | 20 | 108.13 | 107.20 | 112.15 | 112.96 | 35.17 |
| `api_ask_concurrent_4_queue_wait` | Thời gian chờ khóa threading.Lock (4 clients đồng thời) | 20 | 5.34 | 4.38 | 9.52 | 9.78 | 187.37 |
| `api_article_http_get` | GET /api/article qua TestClient (50 lượt, không khóa) | 50 | 2.18 | 2.06 | 2.90 | 3.24 | 457.90 |
| `fast_pre_route_tier1` | Two-Tier Fast Pre-Router Tier 1 (30 câu, 0 LLM) | 30 | 0.02 | 0.01 | 0.03 | 0.14 | 42668.18 |
| `response_cache_l1_hit` | VersionedResponseCache L1 RAM Hit (30 câu) | 30 | 0.02 | 0.02 | 0.03 | 0.11 | 40021.35 |
| `response_cache_l2_hit` | VersionedResponseCache L2 SQLite WAL Hit (30 câu) | 30 | 0.08 | 0.04 | 0.07 | 0.88 | 11798.95 |
| `rq1_bm25` | Thực nghiệm RQ1: clause_header/bm25 (k=30) | 157 | 12.95 | 12.00 | 17.00 | 21.44 | 77.23 |
| `rq1_dense` | Thực nghiệm RQ1: clause_header/dense (BGE-M3 + Chroma) | 157 | 195.47 | 150.00 | 299.80 | 598.92 | 5.12 |
| `rq1_hybrid` | Thực nghiệm RQ1: clause_header/hybrid (BM25 + Dense + RRF) | 157 | 154.04 | 149.00 | 187.40 | 207.44 | 6.49 |
| `rq1_hybrid_rerank` | Thực nghiệm RQ1: clause_header/hybrid_rerank (+ CrossEncoder CPU) | 157 | 6656.18 | 5826.00 | 11407.80 | 15324.64 | 0.15 |
| `agent_full_node_route` | Nút tác tử full/route (mỗi lượt gọi, không cache) | 18 | 2672.83 | 1878.50 | 5522.60 | 6219.62 | 0.37 |
| `agent_full_node_lookup_article` | Nút tác tử full/lookup_article (mỗi lượt gọi, không cache) | 2 | 2.00 | 2.00 | 2.00 | 2.00 | 500.00 |
| `agent_full_node_retrieve` | Nút tác tử full/retrieve (mỗi lượt gọi, không cache) | 16 | 6632.19 | 5466.50 | 10210.00 | 13914.00 | 0.15 |
| `agent_full_node_grade` | Nút tác tử full/grade (mỗi lượt gọi, không cache) | 16 | 2613.19 | 1415.50 | 4923.00 | 9959.20 | 0.38 |
| `agent_full_node_generate` | Nút tác tử full/generate (mỗi lượt gọi, không cache) | 17 | 2402.82 | 2253.00 | 4472.80 | 5313.28 | 0.42 |
| `agent_full_node_verify` | Nút tác tử full/verify (mỗi lượt gọi, không cache) | 17 | 3364.82 | 2151.00 | 7853.40 | 12669.72 | 0.30 |
| `agent_full_node_refuse` | Nút tác tử full/refuse (mỗi lượt gọi, không cache) | 1 | 0.00 | 0.00 | 0.00 | 0.00 | – |
| `agent_full_total_compute` | Tổng thời gian tính toán tác tử full (đã trừ ngủ RPM) | 18 | 16338.39 | 15862.00 | 26257.60 | 37083.00 | 0.06 |
| `agent_full_rpm_throttle_exact` | Thời gian ngủ giãn cách RPM 4.2s tái dựng (câu đơn lẻ) | 18 | 3850.78 | 3768.00 | 6410.80 | 6866.50 | 0.26 |
| `agent_full_total_with_exact_throttle` | Tổng độ trễ thực tế full kèm ngủ RPM (câu đơn lẻ) | 18 | 20189.17 | 19608.50 | 30031.60 | 37413.99 | 0.05 |
| `agent_full_total_with_upper_throttle` | Tổng độ trễ full kèm ngủ RPM cận trên ((calls-1)*4.2s) | 18 | 28005.06 | 28462.00 | 39637.60 | 51453.00 | 0.04 |

---

## 3. Chi tiết Đo Trực tiếp trên CPU (Live Local Benchmarks)

### 3.1. Khởi tạo & Tìm kiếm Từ khóa `BM25Index` (`underthesea`) và `Retriever.get_article`

- **`BM25Index` khởi tạo (`4853` khoản, biến thể `clause_header`):** chạy `3` lượt độc lập, ghi nhận từng lượt lần lượt là `[53.145, 28.856, 33.639]` ms (lượt đầu nguội `53.15` ms, trung bình các lượt ấm `31.25` ms; tốc độ tách từ trung bình đạt **125901.5 khoản/giây**).
- **`BM25Index.search` (`k=50`, lọc hiệu lực theo ngày sự việc):** chạy trên `30` câu hỏi phân tầng từ `eval/test_cases.json`, trả trung bình `50.0` ứng viên/câu (`min=22.98` ms, `max=54.37` ms, `stdev=8.44` ms).
- **`Retriever.get_article` (tra cứu trực tiếp toàn văn Điều):** chạy trên `50` Điều trải đều 5 bộ luật (khớp `50/50` Điều), `min=0.004` ms, `max=0.032` ms.
- **Truy vấn trực tiếp chỉ mục `chroma_db` (`legal_chunks`, 4853 vector 1024 chiều):** mở `PersistentClient` mất `1106.46` ms; chạy `30` truy vấn HNSW `n_results=50` kèm bộ lọc hiệu lực `chroma_where(event_date)` đạt `mean=56.20` ms, `p50=53.01` ms, `p90=63.73` ms (`17.77` RPS — riêng tầng HNSW ChromaDB, chưa tính thời gian chạy mô hình nhúng BGE-M3 trên CPU).

### 3.2. Hiệu ứng Nghẽn Cổ chai Khóa Đồng thời trên FastAPI (`POST /api/ask`)

> **Phương pháp đo minh bạch:** Dùng `fastapi.testclient.TestClient(create_app(...))` kết hợp `SimulatedSlowAgent` giả lập thời gian chờ I/O cố định **`100.0 ms`/request** (không gọi LLM thật để không tốn quota). Ở bài đo đồng thời, **4 luồng client** được đồng bộ bằng `threading.Barrier` để bắn request vào `/api/ask` cùng một thời điểm qua `5` đợt liên tiếp (`n = 20` request).

| Kịch bản gọi API | n | Số luồng chạy thực song song (`peak_concurrency`) | Mean (ms) | p50 (ms) | p90 (ms) | p99 (ms) | Throughput Hệ thống (RPS) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `POST /api/ask` — 1 client tuần tự | 8 | `1` | 103.70 | 103.22 | 105.02 | 107.64 | 9.64 |
| `POST /api/ask` — 4 threads đồng thời | 20 | **`4`** | 108.13 | 107.20 | 112.15 | 112.96 | 35.17 |
| Thời gian xếp hàng chờ `threading.Lock()` (4 threads) | 20 | – | 5.34 | 4.38 | 9.52 | 9.78 | – |
| `GET /api/article/{law_id}/{article}` (không qua khóa) | 50 | Không khóa | 2.18 | 2.06 | 2.90 | 3.24 | 457.90 |

- **Nhận xét định lượng:** Do `lock = threading.Lock()` bao trọn `state['agent'].run(...)` tại `src/api/main.py:67-68`, số luồng thực thi đồng thời tối đa bị khóa cứng ở **`peak_concurrency = 4`**. Khi 4 người dùng gửi câu hỏi cùng lúc, độ trễ trung bình phình gấp **`1.043x`** (client thứ 4 chịu độ trễ gần gấp 4 lần ở p90/p99), trong khi thông lượng toàn máy chủ chỉ đạt hệ số mở rộng **`3.647x`**. Nếu quy chiếu sang độ trễ thực của cấu hình `full` (~16,3 – 28,0 giây/câu), người dùng thứ 4 đến đồng thời sẽ phải chờ **~65 – 112 giây**.

---

## 4. Phân tích Số đo Thực nghiệm Đã Lưu (`retrieval_rq1` & `agent_rq3_latency`)

### 4.1. Độ trễ Truy xuất theo Phương pháp trên 157 Câu hỏi Situational (`eval/results/retrieval_rq1.md` & `.csv`)

| Cấu hình (`variant/mode`) | n | Mean (ms) | p50 (ms) | p90 (ms) | p99 (ms) | Min (ms) | Max (ms) | Throughput (RPS) | Hit@5 (all) | MRR@10 (all) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `clause_header/bm25` | 157 | 12.95 | 12.00 | 17.00 | 21.44 | 7.00 | 24.00 | 77.23 | 0.860 | 0.779 |
| `clause_header/dense` | 157 | 195.47 | 150.00 | 299.80 | 598.92 | 104.00 | 1370.00 | 5.12 | 0.917 | 0.849 |
| `clause_header/hybrid` | 157 | 154.04 | 149.00 | 187.40 | 207.44 | 110.00 | 210.00 | 6.49 | 0.898 | 0.835 |
| `clause_header/hybrid_rerank` | 157 | 6656.18 | 5826.00 | 11407.80 | 15324.64 | 2423.00 | 15478.00 | 0.15 | 0.924 | 0.896 |

### 4.2. Phân rã Độ trễ Thực tế Từng Nút của Tác tử `full` (`eval\results\agent_rq3_latency.jsonl`)

- **Nguồn dữ liệu:** `96` dòng thô trong `eval\results\agent_rq3_latency.jsonl` (`2` dòng lỗi API tạm thời đã loại, còn `94` cặp `(id, run)` hợp lệ). Ở cấu hình `full`, giữ **`18/19`** câu mà mọi lượt gọi LLM đều đi qua mạng thật (`api_calls == llm_calls`, loại `1` câu có lượt sinh lại trúng cache).

#### a) Phân vị theo từng lượt gọi nút (`per-invocation`) và tính trên mỗi câu hỏi có đi qua nút (`per-question`)

| Nút đồ thị (`node`) | Số lượt gọi (`n`) | Mean/lượt (ms) | p50/lượt (ms) | p90/lượt (ms) | p99/lượt (ms) | Min (ms) | Max (ms) | Số câu có nút | Mean/câu (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `route` | 18 | 2672.83 | 1878.50 | 5522.60 | 6219.62 | 627.00 | 6256.00 | 18 | 2672.83 |
| `lookup_article` | 2 | 2.00 | 2.00 | 2.00 | 2.00 | 2.00 | 2.00 | 2 | 2.00 |
| `retrieve` | 16 | 6632.19 | 5466.50 | 10210.00 | 13914.00 | 4375.00 | 14523.00 | 15 | 7074.33 |
| `grade` | 16 | 2613.19 | 1415.50 | 4923.00 | 9959.20 | 774.00 | 10576.00 | 15 | 2787.40 |
| `generate` | 17 | 2402.82 | 2253.00 | 4472.80 | 5313.28 | 814.00 | 5364.00 | 17 | 2402.82 |
| `verify` | 17 | 3364.82 | 2151.00 | 7853.40 | 12669.72 | 874.00 | 12839.00 | 17 | 3364.82 |
| `refuse` | 1 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 1 | 0.00 |

#### b) Tổng độ trễ toàn trình qua 5 cấu hình RQ3 và tác động của ngủ giãn cách RPM (`LLM_MIN_INTERVAL = 4.2s`)

| Cấu hình (`run`) | n (không cache) | Bỏ (trúng cache) | LLM calls/câu | Mean tính toán (ms) | p50 tính toán (ms) | p90 tính toán (ms) | p99 tính toán (ms) | Mean kèm throttle thực (ms) | Mean kèm throttle cận trên (ms) | Throughput tính toán (RPS) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `full` | 18 | 1 | 3.78 | 16338.39 | 15862.00 | 26257.60 | 37083.00 | 20189.17 | 28005.06 | 0.061 |
| `baseline` | 19 | 0 | 1.00 | 8108.32 | 6870.00 | 11953.80 | 16669.38 | 8108.32 | 8108.32 | 0.123 |
| `no_router` | 18 | 1 | 3.22 | 19726.61 | 12741.00 | 25353.10 | 95236.84 | 24695.50 | 29059.94 | 0.051 |
| `no_grading` | 18 | 1 | 2.89 | 11009.78 | 8842.50 | 21210.60 | 26302.90 | 13523.89 | 18943.11 | 0.091 |
| `no_verify` | 18 | 0 | 2.83 | 16575.39 | 10947.50 | 30017.30 | 83285.66 | 18661.67 | 24275.39 | 0.060 |

> **Giải thích hai cột Throttle RPM (`4.200 ms`):** Trong `src/agent/graph.py:28`, `trace.ms` đã trừ `deps.llm.waited` để đo hiệu năng thuật toán thuần. Khi vận hành thực với `LLM_MIN_INTERVAL=4.2` giây (`src/generation/llm.py:38-44`), do `self._last_call` được đóng dấu *trước* lúc gọi mạng, thời gian thực thi của bước trước được khấu trừ vào 4,2 giây chờ của bước sau — tạo ra **Mean kèm throttle thực** cho một câu đơn lẻ. Tuy nhiên, khi mạng phản hồi nhanh hoặc nhiều câu xếp hàng liên tiếp chạm trần 15 RPM, tổng thời gian chờ tiệm cận **Mean kèm throttle cận trên** (`compute_ms + (api_calls - 1) × 4.200 ms`).

---

## 5. Xác định Nút thắt Cổ chai (Bottleneck Ranking) cho Milestone 3

### Hạng 1: Cross-Encoder Reranker chạy FP32 tuần tự trên CPU (`BAAI/bge-reranker-v2-m3`)
- **Bằng chứng đo thực tế:** `clause_header/hybrid` chỉ mất mean 154.0 ms (p50 149.0 ms), nhưng `clause_header/hybrid_rerank` vọt lên mean 6656.2 ms (p50 5826.0 ms, p90 11407.8 ms) — riêng bước rerank top-10 tiêu tốn ~6502.1 ms/câu (tăng gấp 43.2x).
- **Hướng xử lý ở Milestone 3:** Lượng tử hóa/ONNX INT8 cho Cross-Encoder, rút gọn ứng viên động khi điểm RRF/BM25 chênh lệch lớn và cache kết quả truy xuất.

### Hạng 2: Chuỗi ~3,8–4 lượt gọi LLM tuần tự + ngủ giãn cách RPM (`LLM_MIN_INTERVAL=4.2s`) + thiếu Streaming
- **Bằng chứng đo thực tế:** Cấu hình `full` mất mean 16338.4 ms (p50 15862.0 ms, p90 26257.6 ms) thời gian tính toán thuần; khi tính cả ngủ giãn cách 4,2 s/lượt, độ trễ thực tế câu đơn lẻ lên tới mean 20189.2 ms (cận trên hàng đợi liên tiếp: mean 28005.1 ms). Không có SSE streaming nên TTFT bằng đúng tổng độ trễ cuối. Bỏ `grade` (`no_grading`) kéo p50 tính toán xuống 8842.5 ms.
- **Hướng xử lý ở Milestone 3:** Fast Pre-Router không dùng LLM cho câu tra cứu trực tiếp/ngoài phạm vi, bỏ qua `grade` có điều kiện khi độ tự tin truy xuất cao, và bổ sung SSE Streaming + Semantic/Exact Cache.

### Hạng 3: Khởi tạo lại `BM25Index` bằng `underthesea.word_tokenize` trong RAM mỗi lần bật tiến trình
- **Bằng chứng đo thực tế:** Dựng chỉ mục BM25 trên 4853 khoản mất mean 38.5 ms (~0.04 s; lượt đầu nguội 53.1 ms). Nếu mở rộng kho gấp 10–20 lần (50.000–100.000 khoản), thời gian khởi động nguội sẽ kéo dài ~4–10 phút.
- **Hướng xử lý ở Milestone 3:** Lưu bền vững token/chỉ mục FTS5 (SQLite) hoặc serialize BM25 ra đĩa gắn mã băm phiên bản dữ liệu.

### Hạng 4: Khóa cứng toàn cục `threading.Lock()` trên endpoint `POST /api/ask` (`src/api/main.py:49`)
- **Bằng chứng đo thực tế:** Khi 4 client gọi đồng thời (mô phỏng I/O 100 ms/lượt), `peak_active_concurrency` bị ghim bằng `4`. Độ trễ trung bình tăng từ 103.7 ms lên 108.1 ms (p90 = 112.1 ms, gấp 1.043x), trong khi thông lượng giữ nguyên (35.17 vs 9.64 RPS, hệ số mở rộng = 3.647x).
- **Hướng xử lý ở Milestone 3:** Tách bộ đếm trace sang ngữ cảnh từng request (`contextvars` / đối tượng phiên cục bộ), dùng khóa tinh vi chỉ quanh bộ điều tiết RPM và chuyển sang pipeline bất đồng bộ.

### Hạng 5: Quét tuyến tính `O(N)` kèm regex trong `Retriever.get_article` (`src/retrieval/retriever.py:103-105`)
- **Bằng chứng đo thực tế:** Mỗi lần tra cứu trực tiếp 1 Điều phải duyệt toàn bộ 4853 phần tử trong `self.by_id` và gọi regex `article_key`, mất mean 0.015 ms (p90 0.026 ms) ngay trong RAM; chi phí này tăng tuyến tính theo quy mô kho.
- **Hướng xử lý ở Milestone 3:** Đánh chỉ mục bảng băm `by_article_key` O(1) hoặc truy vấn khóa chính SQLite trong tầng Repository mới.

---

## 6. Bảng Đối chiếu Trước – Sau (So với `project-management/reports/perf_baseline.json`)

| Metric ID | Baseline Mean (ms) | Hiện tại Mean (ms) | Thay đổi Mean (%) | Tăng tốc Mean (`x`) | Baseline p50 (ms) | Hiện tại p50 (ms) | Tăng tốc p50 (`x`) | Tăng RPS (`x`) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `bm25_init_clause_header` | 21541.45 | 38.55 | -99.82% | **558.85x** | 21501.49 | 33.64 | 639.18x | 563.83x |
| `bm25_search_top50` | 28.53 | 38.42 | +34.69% | **0.74x** | 24.55 | 40.57 | 0.61x | 0.74x |
| `retriever_get_article` | 3.14 | 0.01 | -99.52% | **209.20x** | 3.13 | 0.01 | 240.77x | 205.43x |
| `chroma_hnsw_search_top50` | 75.92 | 56.20 | -25.98% | **1.35x** | 44.05 | 53.01 | 0.83x | 1.35x |
| `api_ask_single_client` | 103.58 | 103.70 | +0.11% | **1.00x** | 103.43 | 103.22 | 1.00x | 1.00x |
| `api_ask_concurrent_4_clients` | 256.09 | 108.13 | -57.78% | **2.37x** | 256.28 | 107.20 | 2.39x | 3.61x |
| `api_ask_concurrent_4_queue_wait` | 154.70 | 5.34 | -96.55% | **28.99x** | 154.53 | 4.38 | 35.26x | 28.99x |
| `api_article_http_get` | 5.21 | 2.18 | -58.11% | **2.39x** | 5.15 | 2.06 | 2.50x | 2.39x |
| `rq1_bm25` | 12.95 | 12.95 | +0.00% | **1.00x** | 12.00 | 12.00 | 1.00x | 1.00x |
| `rq1_dense` | 195.47 | 195.47 | +0.00% | **1.00x** | 150.00 | 150.00 | 1.00x | 1.00x |
| `rq1_hybrid` | 154.04 | 154.04 | +0.00% | **1.00x** | 149.00 | 149.00 | 1.00x | 1.00x |
| `rq1_hybrid_rerank` | 6656.18 | 6656.18 | +0.00% | **1.00x** | 5826.00 | 5826.00 | 1.00x | 1.00x |
| `agent_full_node_route` | 2672.83 | 2672.83 | +0.00% | **1.00x** | 1878.50 | 1878.50 | 1.00x | 1.00x |
| `agent_full_node_lookup_article` | 2.00 | 2.00 | +0.00% | **1.00x** | 2.00 | 2.00 | 1.00x | 1.00x |
| `agent_full_node_retrieve` | 6632.19 | 6632.19 | +0.00% | **1.00x** | 5466.50 | 5466.50 | 1.00x | 1.00x |
| `agent_full_node_grade` | 2613.19 | 2613.19 | +0.00% | **1.00x** | 1415.50 | 1415.50 | 1.00x | 1.00x |
| `agent_full_node_generate` | 2402.82 | 2402.82 | +0.00% | **1.00x** | 2253.00 | 2253.00 | 1.00x | 1.00x |
| `agent_full_node_verify` | 3364.82 | 3364.82 | +0.00% | **1.00x** | 2151.00 | 2151.00 | 1.00x | 1.00x |
| `agent_full_node_refuse` | 0.00 | 0.00 | – | **–** | 0.00 | 0.00 | – | – |
| `agent_full_total_compute` | 16338.39 | 16338.39 | +0.00% | **1.00x** | 15862.00 | 15862.00 | 1.00x | 1.00x |
| `agent_full_rpm_throttle_exact` | 3850.78 | 3850.78 | +0.00% | **1.00x** | 3768.00 | 3768.00 | 1.00x | 1.00x |
| `agent_full_total_with_exact_throttle` | 20189.17 | 20189.17 | +0.00% | **1.00x** | 19608.50 | 19608.50 | 1.00x | 1.00x |
| `agent_full_total_with_upper_throttle` | 28005.06 | 28005.06 | +0.00% | **1.00x** | 28462.00 | 28462.00 | 1.00x | 1.00x |
