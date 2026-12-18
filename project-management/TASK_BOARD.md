# TASK BOARD — Bảng Điều phối Công việc & Phụ thuộc (`vn-legal-qa`)

- **Cập nhật lần cuối:** 2026-12-14
- **Giai đoạn hiện tại:** **Hoàn tất toàn bộ 4 Milestone + Tự động Khám phá Đa nguồn + Đồ thị Tri thức Tổng quan PyVis / JSON / Neo4j (`TASK-000` → `TASK-020` đạt `DONE`, `475 passed / 0 failed`)**.
- **Quy tắc chống đụng độ file:** Các task có thể chạy song song chỉ khi cột `Phạm vi Module sở hữu` hoàn toàn tách rời nhau và đã thỏa mãn cột `Phụ thuộc`.

---

## 1. Sơ đồ Phụ thuộc Giữa các Task (Dependency DAG)

```mermaid
flowchart TD
    T000["TASK-000 (DONE): Audit, Kiến trúc & Lập kế hoạch"] --> GATE1{{"GATE 1: Project Owner Phê duyệt"}}
    GATE1 --> T001["TASK-001: Bộ đo Benchmark Gốc (Perf)"]
    GATE1 --> T002["TASK-002: Clean Config, Logging & Backup/Dọn rác (Backend)"]
    GATE1 --> T003["TASK-003: Vá lỗi Client Windows & Gỡ hack closure (Frontend)"]
    T002 --> T004["TASK-004: Vá lỗi Lọc hiệu lực, Dieu50A & Citations (Legal NLP)"]
    T002 --> T005["TASK-005: Schema DB, Taxonomy & Migration 5 bộ luật (Backend)"]
    T004 --> T006["TASK-006: Phân loại Đa nhãn & Nhóm văn bản (Legal NLP)"]
    T005 --> T006
    T005 --> T007["TASK-007: Động cơ 7 Trạng thái Hiệu lực & Phiên bản (Legal NLP)"]
    T005 --> T008["TASK-008: Pipeline 10 bước, Parser trực tiếp & Dedup (Data)"]
    T006 --> T009["TASK-009: Connectors nguồn chính thống & Scheduler (Data)"]
    T007 --> T009
    T008 --> T009
    T007 --> T010["TASK-010: Trích xuất 10 Quan hệ Pháp lý (Legal NLP)"]
    T010 --> T011["TASK-011: Dịch vụ Đồ thị Tri thức Pháp luật (Backend)"]
    T001 --> T012["TASK-012: Chỉ mục FTS5 bền vững & Tối ưu Reranker CPU (Perf)"]
    T005 --> T012
    T012 --> T013["TASK-013: Multi-tier Cache & Tái sử dụng Embedding (Perf)"]
    T011 --> T014["TASK-014: Async LLM, Fast Router & Confidence-Gated Agent (Backend)"]
    T013 --> T014
    T014 --> T015["TASK-015: API v2 Streaming SSE, Search, Docs, Graph & Sessions (Backend)"]
    T003 --> T016["TASK-016: Giao diện Chatbot Streaming & Quản lý Phiên (Frontend)"]
    T015 --> T016
    T016 --> T017["TASK-017: Trình duyệt Văn bản, Hiệu lực 4 mốc & Đồ thị UI (Frontend)"]
    T009 --> T018["TASK-018: Kiểm thử Độc lập, Benchmark Cuối & Nghiệm thu (QA)"]
    T015 --> T018
    T017 --> T018
```

---

## 2. Danh sách Task Chi tiết

| Task ID | Milestone | Tên Task | Agent phụ trách | Phụ thuộc | Phạm vi Module sở hữu (Allowed Scope) | Trạng thái |
|---|---|---|---|---|---|---|
| `TASK-000` | M0 | Khảo sát repository, lập bản đồ kiến trúc, kiểm toán lỗi/bottleneck và khởi tạo `project-management/` | **Tech Lead** | — | `project-management/*` | **DONE** |
| `TASK-001` | M1 | Xây dựng bộ đo Benchmark hiệu năng đường cơ sở (Latency từng nút, Retrieval, TTFT, Concurrent RPS) | **Performance Engineer** | Gate 1 | `eval/benchmark_perf.py`, `project-management/reports/PERF_BASELINE.md` | **DONE** |
| `TASK-002` | M1 | Thiết lập `src/core/` (Settings an toàn, Structured Logging, Exceptions), tạo bản sao lưu và dọn file rác/code chết | **Backend Engineer** | Gate 1 | `src/core/*`, `project-management/backups/*` (xóa có sao lưu: `data/legal_chunker.py`, `src/*/t.txt`, `readme.txt`) | **DONE** |
| `TASK-003` | M1 | Vá lỗi `ConnectTimeout` trên Windows trong `LegalQAApiClient` và thay thế hack `__closure__` bằng DI chuẩn | **Frontend Engineer** | Gate 1 | `src/ui/web/api/client.py`, `src/ui/web/api/local_fallback.py`, `tests/test_nicegui_web.py` | **DONE** |
| `TASK-004` | M1 | Vá lỗi lọc ngày `date=None`, chặn lỗ hổng `"any"`, sửa lỗi hoa/thường `Dieu50A` và nâng cấp regex trích dẫn/tách câu pháp lý | **Legal NLP Engineer** | `TASK-002` | `src/retrieval/filters.py`, `src/generation/citations.py`, `src/agent/nodes.py` (hàm `_safe_date`), `tests/test_filters.py`, `tests/test_citations.py` | **DONE** |
| `TASK-005` | M2 | Thiết kế ORM Database Schema, Repository layer, Taxonomy 4 lĩnh vực / 47 chủ đề và nạp chuyển đổi 5 bộ luật hiện hữu | **Backend Engineer** | `TASK-002` | `src/storage/*`, `src/domain/*`, `tests/test_storage_schema.py` | **DONE** |
| `TASK-006` | M2 | Triển khai bộ phân loại đa nhãn văn bản (tách biệt Nhóm VBQPPL/VBHN/Hành chính, Loại văn bản, Thẩm quyền, Đa lĩnh vực & Chủ đề) | **Legal NLP Engineer** | `TASK-004`, `TASK-005` | `src/nlp/classifier.py`, `src/nlp/taxonomy_rules.py`, `tests/test_legal_classifier.py` | **DONE** |
| `TASK-007` | M2 | Xây dựng Động cơ Hiệu lực Thời gian 7 trạng thái & Lịch sử phiên bản cấp Văn bản và Điều/Khoản (xử lý chuẩn VBHN) | **Legal NLP Engineer** | `TASK-005` | `src/nlp/validity_engine.py`, `tests/test_validity_engine.py` | **DONE** |
| `TASK-008` | M2 | Xây dựng Data Pipeline 10 bước: Extraction đa định dạng, chuẩn hóa NFC, Parser cây trực tiếp không ép phẳng text, Dedup SHA-256 & Validation Gate | **Data Engineer** | `TASK-005` | `src/data_platform/pipeline.py`, `src/data_platform/extractors.py`, `src/data_platform/cleaner.py`, `src/data_platform/structure_parser.py`, `src/data_platform/validator.py`, `tests/test_data_pipeline.py` | **DONE** |
| `TASK-009` | M2 | Xây dựng Connectors nguồn chính thống (`vbpl.vn`, Pháp điển, Công báo), lưu vết `document_sources` và lập lịch đồng bộ `APScheduler` | **Data Engineer** | `TASK-006`, `TASK-007`, `TASK-008` | `src/data_platform/connectors/*`, `src/data_platform/scheduler.py`, `src/data_platform/incremental_indexer.py`, `tests/test_sync_scheduler.py` | **DONE** |
| `TASK-010` | M3 | Xây dựng bộ trích xuất 10 loại quan hệ pháp lý cấp Văn bản & Điều/Khoản (`AMENDS`, `REPLACES`, `REPEALS`, `GUIDES`, `CONSOLIDATES`...) | **Legal NLP Engineer** | `TASK-007` | `src/nlp/relation_extractor.py`, `tests/test_relation_extractor.py` | **DONE** |
| `TASK-011` | M3 | Xây dựng Dịch vụ Đồ thị Tri thức Pháp luật (truy vấn lân cận, phát hiện điều khoản bị sửa đổi/bãi bỏ và mở rộng ngữ cảnh RAG) | **Backend Engineer** | `TASK-010` | `src/services/knowledge_graph.py`, `tests/test_knowledge_graph.py` | **DONE** |
| `TASK-012` | M3 | Tối ưu Truy xuất: chuyển BM25 sang chỉ mục FTS5 bền vững trên đĩa, tối ưu Reranker CPU (ONNX INT8 + Early-Exit), bảng băm Điều `O(1)` và tìm kiếm song song | **Performance Engineer** | `TASK-001`, `TASK-005` | `src/retrieval/fts_index.py`, `src/retrieval/fast_reranker.py`, `src/retrieval/retriever.py`, `tests/test_fast_retriever.py` | **DONE** |
| `TASK-013` | M3 | Triển khai Multi-tier Caching (Response Cache gắn mã băm phiên bản kho dữ liệu + Query Embedding LRU Cache) | **Performance Engineer** | `TASK-012` | `src/services/cache_service.py`, `tests/test_cache_service.py` | **DONE** |
| `TASK-014` | M3 | Nâng cấp Tác tử Async: gỡ bỏ trạng thái dùng chung trên `LLM` (`ContextVar`), Fast Pre-Router không nhồi danh sách luật, Confidence-Gated Grade & Streaming Generate | **Backend Engineer** | `TASK-011`, `TASK-013` | `src/generation/llm.py`, `src/agent/fast_router.py`, `src/agent/nodes.py`, `src/agent/graph.py`, `src/agent/run.py`, `tests/test_async_agent.py` (bảo toàn nguyên vẹn `prompts.py`) | **DONE** |
| `TASK-015` | M3 | Nâng cấp Tầng API: bỏ khóa toàn cục `threading.Lock()`, thêm `/api/v2/ask/stream` (SSE), `/api/v2/search`, `/api/v2/documents`, `/api/v2/graph`, `/api/v2/sessions` (giữ nguyên `/api/ask` v1) | **Backend Engineer** | `TASK-014` | `src/api/*`, `tests/test_api.py`, `tests/test_api_v2.py` | **DONE** |
| `TASK-016` | M4 | Nâng cấp Giao diện Chatbot Chuyên nghiệp: hiển thị chữ streaming thời gian thực, bảng biểu/định dạng điều khoản Markdown, lưu trữ & quản lý phiên chat bền vững | **Frontend Engineer** | `TASK-003`, `TASK-015` | `src/ui/web/pages/chat.py`, `src/ui/web/components/chat_message.py`, `src/ui/web/components/sidebar.py`, `src/ui/web/api/schemas.py`, `src/ui/web/static/styles.css` | **DONE** |
| `TASK-017` | M4 | Xây dựng Trình khám phá Văn bản, Thẻ trích dẫn đủ 4 mốc ngày + link gốc và Khung trực quan hóa Đồ thị Tri thức responsive Desktop/Mobile | **Frontend Engineer** | `TASK-016` | `src/ui/web/pages/explorer.py`, `src/ui/web/components/citation_card.py`, `src/ui/web/components/validity_card.py`, `src/ui/web/components/graph_view.py`, `src/ui/web/main.py` | **DONE** |
| `TASK-018` | M4 | Kiểm thử Nghiệm thu Độc lập Toàn diện: Benchmark Trước – Sau, độ chính xác Phân loại/Hiệu lực/RAG/Trích dẫn, kiểm tra Docker & Lập báo cáo nghiệm thu trình Project Owner | **QA Engineer** | `TASK-009`, `TASK-015`, `TASK-017` | `tests/test_e2e_acceptance.py`, `project-management/reports/PERF_BENCHMARK_FINAL.md`, `project-management/reports/QA_FINAL_ACCEPTANCE.md` | **DONE** |
| `TASK-019` | M4+ | Tự động khám phá `ItemID` đa nguồn (`vbpl.vn`, `congbao.chinhphu.vn`, `phapdien.moj.gov.vn`, `local_directory`) vào `data/discovery/`, sàng lọc 4 lĩnh vực, tải toàn văn, nối Đồ thị Tri thức & FTS5 gia tăng | **Data + Legal NLP + Backend** | `TASK-009`, `TASK-010`, `TASK-012`, `TASK-015` | `src/data_platform/discovery.py`, `src/data_platform/connectors/*`, `src/data_platform/pipeline.py`, `src/data_platform/scheduler.py`, `src/retrieval/fts_index.py`, `src/api/v2/*`, `tests/test_auto_discovery_pipeline.py` | **DONE** |
| `TASK-020` | M4+ | Trực quan hóa Đồ thị Tri thức PyVis (Tổng quan Toàn kho & Phân cấp/Hiệu lực theo ngày), Xuất/Nhập JSON `version=1` & Kết nối Neo4j Tùy chọn | **Backend + Frontend** | `TASK-011`, `TASK-015`, `TASK-017` | `src/services/graph_io.py`, `src/services/neo4j_store.py`, `src/services/knowledge_graph.py`, `src/ui/web/components/pyvis_graph.py`, `src/ui/web/components/graph_view.py`, `src/ui/web/pages/explorer.py`, `src/api/v2/*`, `tests/test_pyvis_json_neo4j.py` | **DONE** |
| `TASK-021` | M4+ | Chuỗi Pháp điển → VBPL → Hiệu lực Thời gian & Nguồn mở rộng Án lệ (`AnLeConnector`), Thủ tục Hành chính (`DichVuCongConnector`) | **Data + Legal NLP** | `TASK-019`, `TASK-020` | `src/data_platform/connectors/phapdien.py`, `src/data_platform/connectors/anle.py`, `src/data_platform/connectors/dichvucong.py`, `src/data_platform/scheduler.py`, `src/data_platform/discovery.py`, `tests/test_phapdien_anle_dvc_connectors.py` | **DONE** |
