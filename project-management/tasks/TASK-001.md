# TASK-001: Xây dựng Bộ đo Benchmark Hiệu năng Đường cơ sở (Baseline Performance Suite)

- **Task ID:** `TASK-001`
- **Epic / Milestone:** `M1`
- **Assigned Agent:** `Performance Engineer`
- **Status:** `DONE`
- **Dependencies:** `Gate 1 (Approved)`

---

## 1. Mục tiêu (Goal)
Xây dựng công cụ đo hiệu năng tự động `eval/benchmark_perf.py` và chạy thu thập đường cơ sở (`PERF_BASELINE.md`) **trước khi** thực hiện bất kỳ tối ưu hóa tốc độ nào ở Milestone 3, tuân thủ nguyên tắc trung thực kỹ thuật: mọi tuyên bố tăng tốc sau này đều phải so sánh Trước – Sau trên cùng phần cứng và tập dữ liệu.

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope (Chỉ được tạo/sửa các đường dẫn này):**
  - `eval/benchmark_perf.py` `[NEW]`
  - `tests/test_benchmark_perf.py` `[NEW]`
  - `project-management/reports/PERF_BASELINE.md` `[NEW]`
  - `project-management/tasks/TASK-001.md` `[MODIFY - chỉ mục 6 Execution Report]`
- **Read-Only References:**
  - `src/retrieval/bm25.py`, `src/retrieval/retriever.py`, `src/api/main.py`, `eval/results/retrieval_rq1.md`, `eval/results/agent_rq3_latency.jsonl`, `data/processed/chunks.jsonl`
- **Forbidden Scope:**
  - Tuyệt đối không sửa bất kỳ file nào trong `src/`, `data/`, `eval/results/*`, `docs/report/*`.
  - Tuyệt đối không chạy bất kỳ lệnh `git` nào.
  - Không gọi LLM thật tốn quota trong chế độ mặc định (`--offline` / dùng Fake LLM có độ trễ mô phỏng hoặc đọc log latency đo thật sẵn có + đo thật trực tiếp trên CPU cho BM25 init, BM25 search, get_article, API concurrency serialization). Nếu máy có sẵn `chroma_db/`, đo thêm Dense / Hybrid; nếu chưa giải nén `chroma_db/`, ghi nhận rõ trong báo cáo và tổng hợp kèm số đo thật đã lưu trong `eval/results/retrieval_rq1.md` và `eval/results/agent_rq3_latency.jsonl`.

## 3. Phương án Sao lưu & Khôi phục (Backup & Rollback)
- Chỉ tạo file mới, không sửa hay xóa file cũ. Nếu cần rollback, xóa `eval/benchmark_perf.py`, `tests/test_benchmark_perf.py`, `project-management/reports/PERF_BASELINE.md`.

## 4. Đầu vào & Đầu ra Kỳ vọng (Inputs & Outputs)
- **Inputs:** `data/processed/chunks.jsonl` (4.853 khoản), `eval/test_cases.json` (mẫu 30 câu), `eval/results/agent_rq3_latency.jsonl`, `eval/results/retrieval_rq1.md`.
- **Outputs:**
  1. `eval/benchmark_perf.py`: hỗ trợ CLI `--mode baseline|after`, `--compare <baseline_json_or_md>`, `--out <report.md>`, `--json-out <report.json>`. Đo và tính `mean`, `p50`, `p90`, `p99`, `throughput (RPS)` cho:
     - Thời gian khởi tạo `BM25Index` trên 4.853 khoản (`underthesea`).
     - Thời gian truy vấn `BM25Index.search` trên 30 câu hỏi thực tế.
     - Thời gian `Retriever.get_article` trên 50 lượt tra cứu trực tiếp.
     - Thông lượng API `/api/ask` khi 4 client gọi đồng thời (đo hiệu ứng nghẽn cổ chai của `threading.Lock()`).
     - Tổng hợp bảng độ trễ thực tế từng nút (`route`, `retrieve`, `grade`, `generate`, `verify`, tổng cộng + throttle RPM) từ `eval/results/agent_rq3_latency.jsonl` và `retrieval_rq1.md` (kiểm tra thêm `chroma_db` trực tiếp nếu thư mục tồn tại).
  2. `project-management/reports/PERF_BASELINE.md` (và `project-management/reports/perf_baseline.json` nếu cần để `--compare` đọc máy): báo cáo đầy đủ thông số CPU/OS/Python, kết quả đo thật và xác định bottleneck.
  3. `tests/test_benchmark_perf.py`: kiểm thử các hàm tính phân vị, chạy thử benchmark trên tập nhỏ và chức năng so sánh `--compare`.

## 5. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [ ] `eval/benchmark_perf.py` chạy thành công bằng `"C:\Users\hungm\miniconda3\python.exe" -m eval.benchmark_perf --mode baseline --out project-management/reports/PERF_BASELINE.md`.
- [ ] `PERF_BASELINE.md` có đầy đủ thông tin phần cứng, Python 3.14.6, bảng số liệu `mean / p50 / p90 / p99` đo thật không bịa đặt.
- [ ] `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_benchmark_perf.py -q` pass 100%.

---

## 6. Báo cáo Thực thi của Agent (Execution Report)
- **Files Created:**
  - `eval/benchmark_perf.py`
  - `tests/test_benchmark_perf.py`
  - `project-management/reports/PERF_BASELINE.md`
  - `project-management/reports/perf_baseline.json`
- **Files Modified:** `project-management/tasks/TASK-001.md`
- **Files Deleted:** Không có
- **Backup Location:** Không áp dụng (chỉ tạo file mới, không sửa file hiện có)
- **Test Commands & Measured Output:**
  - `"C:\Users\hungm\miniconda3\python.exe" -m eval.benchmark_perf --mode baseline --out project-management/reports/PERF_BASELINE.md --json-out project-management/reports/perf_baseline.json` -> Xuất báo cáo chuẩn trên Intel Core i5-11400H (`bm25_init`: `21.541,45 ms`, `bm25_search_top50`: `28,53 ms`, `chroma_hnsw_search_top50`: `75,92 ms`, `retriever_get_article`: `3,14 ms`, `api_ask_concurrent_4_clients`: `256,09 ms` mean / `406,56 ms` p90).
  - `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_benchmark_perf.py -q` -> `3 passed`.
