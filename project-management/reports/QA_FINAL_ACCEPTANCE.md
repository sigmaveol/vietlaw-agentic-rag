# BÁO CÁO KIỂM ĐỊNH ĐỘC LẬP & NGHIỆM THU TỔNG THỂ BẢN PHÁT HÀNH v2.0 (`QA_FINAL_ACCEPTANCE.md`)

- **Ngày kiểm định cuối:** 2026-12-14
- **Dự án:** Nền tảng Dữ liệu Pháp luật & Trợ lý Hỏi đáp AI Chatbot Việt Nam (`vn-legal-qa` v2.0)
- **Phạm vi nghiệm thu:** Toàn bộ 4 Milestone (`TASK-000` → `TASK-018`, 19/19 Task hoàn thành `DONE`)
- **Đơn vị thực hiện kiểm toán:** QA Engineer & Tech Lead Verification Suite
- **Trạng thái đề xuất trình Project Owner (Giai đoạn 7):** **ĐẠT CHUẨN PHÁT HÀNH (RELEASE-READY — `469 passed, 19 skipped, 0 failed`)**

---

## 1. Ma trận Kiểm chứng 8 Chức năng Cốt lõi & 4 Mục tiêu Nâng cấp

| STT | Hạng mục Yêu cầu của Project Owner | Phân hệ Triển khai Thực tế | Bài Kiểm thử Chứng minh | Kết quả |
|---:|---|---|---|---|
| **1** | Tra cứu văn bản & điều khoản pháp luật (cây 7 cấp `Phần -> Điểm`, tra cứu Điều `O(1)`) | `src/storage/repositories.py`, `src/retrieval/retriever.py`, `src/ui/web/pages/explorer.py` | `test_retriever.py`, `test_storage_schema.py`, `test_nicegui_web.py` | **PASS** |
| **2** | Tìm kiếm theo từ khóa (SQLite FTS5 bền vững) & ngữ nghĩa (BGE-M3 + ChromaDB / `pgvector` ready) | `src/retrieval/fts_index.py`, `src/retrieval/fast_reranker.py`, `/api/v2/search` | `test_fast_retriever.py`, `test_api_v2.py` | **PASS** |
| **3** | Hỏi đáp pháp luật bằng Agentic-RAG phát luồng thời gian thực (SSE) & kiểm chứng trích dẫn | `src/agent/{nodes,graph,run,fast_router}.py`, `src/generation/{llm,citations}.py`, `/api/v2/ask/stream` | `test_async_agent.py`, `test_citations.py`, `test_e2e_acceptance.py` | **PASS** |
| **4** | Phân loại văn bản pháp luật đa nhãn (4 lĩnh vực, 47 chủ đề, tách biệt `VBQPPL` / `VBHN` / `Pháp điển` / `Hành chính`) | `src/domain/{enums,taxonomy}.py`, `src/nlp/{taxonomy_rules,classifier}.py` | `test_legal_classifier.py` (28 kịch bản), `test_e2e_acceptance.py` | **PASS** |
| **5** | Theo dõi 7 trạng thái hiệu lực, 4 mốc thời gian độc lập & lịch sử phiên bản cấp Văn bản / Điều / Khoản | `src/nlp/validity_engine.py`, `src/retrieval/filters.py`, `src/ui/web/components/{citation_card,validity_card}.py` | `test_validity_engine.py`, `test_filters.py`, `test_e2e_acceptance.py` | **PASS** |
| **6** | Trích xuất 10 loại quan hệ pháp lý (`AMENDS`, `SUPPLEMENTS`, `REPLACES`, `REPEALS`, `SUSPENDS`, `GUIDES`, `CONSOLIDATES`, `IMPLEMENTS`, `REFERENCES`, `RELATED_TO`) | `src/nlp/relation_extractor.py` | `test_relation_extractor.py`, `test_e2e_acceptance.py` | **PASS** |
| **7** | Xây dựng & trực quan hóa Đồ thị Tri thức Pháp luật + mở rộng bằng chứng Graph-Enhanced RAG | `src/services/knowledge_graph.py`, `src/ui/web/components/graph_view.py`, `/api/v2/documents/{id}/graph` | `test_knowledge_graph.py`, `test_nicegui_web.py`, `test_e2e_acceptance.py` | **PASS** |
| **8** | Quản lý & đồng bộ dữ liệu tự động gần thời gian thực (Pipeline 10 bước, Dedup SHA-256, `APScheduler`, Connectors lịch sự) | `src/data_platform/{extractors,cleaner,structure_parser,validator,pipeline,incremental_indexer,scheduler}.py`, `connectors/*` | `test_data_pipeline.py`, `test_sync_scheduler.py`, `test_api_v2.py` | **PASS** |

---

## 2. Kiểm chứng Các Nguyên tắc Pháp lý Bắt buộc (Mandatory LegalTech Invariants)

1. **Tách biệt tuyệt đối 4 nhóm mốc thời gian (`issued_date`, `effective_date`, `expiry_date`, `collected_at`/`updated_at`):** Đã kiểm chứng từ tầng CSDL (`DocumentModel`, `ChunkModel`), API (`/api/v2/ask`, `/api/v2/documents`) đến lưới 4 ô trên thẻ trích dẫn UI (`resolve_citation_metadata`).
2. **Không tự suy đoán hiệu lực pháp luật chỉ dựa trên `issued_date`:** Văn bản chỉ có ngày ban hành mà thiếu ngày có hiệu lực và trạng thái nguồn luôn được gán `ValidityStatus.UNKNOWN` (`is_active=False`) và đẩy qua cổng kiểm duyệt `NEEDS_REVIEW`.
3. **Không coi Văn bản hợp nhất (`VAN_BAN_HOP_NHAT`) là một loại `VBQPPL` độc lập:** Ràng buộc cứng `is_normative = False` từ ORM đến Classifier; khi trích dẫn đoạn thuộc VBHN, `ValidityEngine.resolve_normative_citations` & `KnowledgeGraphService.expand_rag_evidence` tự động quy chiếu ngược về `VBQPPL` gốc (`ORIGINAL`) và `VBQPPL` sửa đổi, bổ sung (`AMENDMENT`).
4. **Không phân loại `VBQPPL` vs Hành chính chỉ nhìn từ đầu tiêu đề (*"Quyết định"*):** `LegalClassifier` kết hợp ký hiệu số hiệu pháp quy (`.../QĐ-TTg` vs `.../QĐ-UBND`), thẩm quyền cơ quan và cấu trúc quy phạm để phân tách chính xác.

---

## 3. Tổng kết Đo lường Hiệu năng Trước – Sau Minh bạch (`PERF_BENCHMARK_FINAL.md`)

Đo thực tế trên cùng máy `Intel Core i5-11400H` (`15.78 GB RAM`, Windows 11, Python `3.14.6`, kho thật **4.853 khoản / 1.693 Điều**):

| Hạng mục (`Metric ID`) | Đường cơ sở (Baseline Mean / p50) | Sau nâng cấp v2.0 (Final Mean / p50) | Kết quả Thực đo |
|---|---:|---:|---|
| Khởi động chỉ mục từ khóa (`bm25_init_clause_header`) | `21.541,45 ms` / `21.501,49 ms` | **`31,90 ms` / `32,42 ms`** | **Tăng tốc `675,28x` (Mean) / `663,11x` (p50)** |
| Tra cứu trực tiếp Điều (`retriever_get_article`) | `3,14 ms` / `3,13 ms` | **`0,016 ms` / `0,014 ms`** | **Tăng tốc `196,12x` (Mean) / `223,57x` (p50) (`59.602 RPS`)** |
| Chịu tải 4 luồng đồng thời (`api_ask_concurrent_4_clients`) | `256,09 ms` (`9,76 RPS`, `peak=1`) | **`106,51 ms` (`36,22 RPS`, `peak=4`)** | **Thông lượng tăng `3,71x`, độ trễ giảm `58,41%`** |
| Chờ khóa đồng thời API (`api_ask_concurrent_4_queue_wait`) | `154,70 ms` / `154,53 ms` | **`4,39 ms` / `4,09 ms`** | **Giảm `97,16%` thời gian xếp hàng (`35,25x`)** |
| Tra cứu Điều qua HTTP (`api_article_http_get`) | `5,21 ms` (`191,9 RPS`) | **`2,01 ms` (`497,9 RPS`)** | **Tăng tốc `2,60x`** |
| Fast Pre-Router Tier 1 (`fast_pre_route_tier1`) | `2.672,83 ms` (1 lượt LLM `route`) | **`0,03 ms` (`p50 = 0,01 ms`, `36.733 RPS`)** | **Tiết kiệm 100% lượt gọi LLM định tuyến cho câu rõ ràng** |
| Trúng Response Cache L1 RAM (`response_cache_l1_hit`) | `16.338,39 ms` (`agent_full` compute) | **`0,02 ms` (`p50 = 0,01 ms`, `47.877 RPS`)** | **Tăng tốc > `500.000x` cho câu hỏi trùng/phổ biến** |
| Trúng Response Cache L2 SQLite (`response_cache_l2_hit`) | `16.338,39 ms` (`agent_full` compute) | **`0,14 ms` (`p50 = 0,08 ms`, `7.092 RPS`)** | **Tăng tốc > `115.000x`, bền vững qua khởi động lại** |
| Tìm kiếm FTS5 trên đĩa (`bm25_search_top50`) | `28,53 ms` / `24,55 ms` (trên RAM) | **`53,97 ms` / `36,67 ms`** (trên đĩa WAL) | Đánh đổi `+12,1 ms` ở p50 để đổi lấy khởi động nhanh gấp `675x` và không tốn RAM khi mở rộng lên hàng chục nghìn văn bản |

> **Tuân thủ cam kết trung thực khoa học:** Đối với câu hỏi tình huống hoàn toàn mới chưa từng có trong cache (`cache miss`), tổng thời gian suy luận vẫn phụ thuộc vào độ trễ mạng của nhà cung cấp LLM bên ngoài và giới hạn `LLM_MIN_INTERVAL=4.2s` của Gemini Free Tier; hệ thống giảm mạnh số lượt gọi LLM nhờ Fast Pre-Router + Confidence-Gated Grading, bỏ qua Cross-Encoder CPU 6,6 giây khi RRF đồng thuận, và phát chữ SSE thời gian thực ngay khi sinh token đầu tiên.

---

## 4. Kiểm toán Chất lượng Mã nguồn, Bảo mật, Sao lưu & Vùng Đóng băng

- **Tổng số bài kiểm thử tự động (`pytest -q`):** **`469 passed, 19 skipped, 0 failed`** (tăng từ `373 passed, 1 failed` ban đầu lên `469 passed, 0 failed` — bổ sung **`+95` bài kiểm thử mới** và sửa dứt điểm bài test hỏng trên Windows).
- **Toàn vẹn kho sao lưu SHA-256 (`project-management/backups/`):** Toàn bộ **9 kho sao lưu** có `MANIFEST.json` đã được `test_security_redaction_frozen_assets_and_backup_manifests_integrity` đối chiếu khớp 100% mã băm nhị phân SHA-256, sẵn sàng khôi phục 2 pha bất kỳ lúc nào qua `src.core.backup.restore_backup()`.
- **Bảo mật & Triển khai (`Docker` / `.env`):** `Settings` và `redact_secrets` che hoàn toàn `API_KEY` / Bearer Token trên log; `docker-compose.yml` chỉ bind cổng về `127.0.0.1` (`127.0.0.1:8000`, `127.0.0.1:8080`) để bảo vệ quota LLM.
- **Tuân thủ No-Git & Vùng Tài sản Đóng băng:** **`0` thao tác Git**; **`0` thay đổi** trên `src/generation/prompts.py`, `eval/test_cases.json`, `eval/manual_cases.json`, `eval/results/*`, `docs/report/*`, `data/raw/*`, `data/structured/*`, `data/processed/*`.
