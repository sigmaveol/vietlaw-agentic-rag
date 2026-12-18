# ARCHITECTURE — Bản đồ Kiến trúc Hiện tại & Thiết kế Mục tiêu v2.0

Tài liệu này gồm hai phần tách biệt rõ ràng:
- **Phần A (`[VERIFIED]`):** Kiến trúc hiện có được xác minh trực tiếp từ mã nguồn `d:\workspace\vn-legal-qa`.
- **Phần B (`[PROPOSED — CHỜ PHÊ DUYỆT]`):** Kiến trúc mục tiêu nâng cấp v2.0 đáp ứng 8 chức năng cốt lõi.

---

## Phần A. Bản đồ Kiến trúc Hiện tại (`[VERIFIED]`)

### 1. Sơ đồ Phân tầng & Phụ thuộc Module Hiện hữu

```mermaid
flowchart TD
    subgraph UI["Tầng Giao diện (src/ui/)"]
        WEB_MAIN["src/ui/web/main.py (NiceGUI cổng 8080)"]
        WEB_PAGES["src/ui/web/pages/chat.py"]
        WEB_COMP["src/ui/web/components/* (chat, citation, validity, timeline, sidebar)"]
        WEB_CLIENT["src/ui/web/api/client.py (httpx AsyncClient)"]
        WEB_FALLBACK["src/ui/web/api/local_fallback.py (ASGITransport dự phòng)"]
        ST_APP["src/ui/app.py (Streamlit bản cũ)"]
    end

    subgraph API["Tầng Phục vụ HTTP (src/api/)"]
        FASTAPI["src/api/main.py (create_app + threading.Lock)"]
    end

    subgraph AGENT["Tầng Tác tử Suy luận (src/agent/)"]
        RUN["src/agent/run.py (Agent, load_agent)"]
        GRAPH["src/agent/graph.py (LangGraph StateGraph + _traced)"]
        NODES["src/agent/nodes.py (route, lookup_article, retrieve, grade, generate, verify, refuse)"]
        STATE["src/agent/state.py (AgentState, CONFIGS, DATE_POLICIES)"]
    end

    subgraph GEN["Tầng LLM & Kiểm chứng (src/generation/)"]
        LLM_CLI["src/generation/llm.py (OpenAI SDK + SHA256 Disk Cache + Throttle)"]
        PROMPTS["src/generation/prompts.py (ROUTE, GRADE, GENERATE, VERIFY)"]
        CITES["src/generation/citations.py (normalize_ids, strip_unknown, cited_sentences)"]
    end

    subgraph RET["Tầng Truy xuất (src/retrieval/)"]
        RETRIEVER["src/retrieval/retriever.py (Retriever: RRF + CrossEncoder + get_article)"]
        BM25["src/retrieval/bm25.py (underthesea + BM25Okapi trên RAM)"]
        DENSE["src/retrieval/dense.py (ChromaDB cosine query)"]
        FILTERS["src/retrieval/filters.py (check_date, is_valid_at, chroma_where)"]
    end

    subgraph DATA["Tầng Dữ liệu & Nạp chỉ mục (data/ & src/ingestion/)"]
        RAW_LAWS["data/raw/laws.json + *.doc (5 bộ luật)"]
        STRUCT_PARSER["data/legal_structure_parser.py -> data/structured/*.json"]
        CHUNKER["src/ingestion/legal_chunker.py -> data/processed/chunks*.jsonl"]
        INDEXER["src/ingestion/index.py -> chroma_db/ (BGE-M3)"]
        DEAD_CHUNKER["data/legal_chunker.py -> data/chunks/ (Mã dư thừa không được src/ gọi)"]
    end

    WEB_MAIN --> WEB_PAGES --> WEB_COMP
    WEB_PAGES --> WEB_CLIENT --> FASTAPI
    WEB_CLIENT -.-> WEB_FALLBACK --> FASTAPI
    ST_APP --> FASTAPI
    FASTAPI --> RUN --> GRAPH --> NODES --> STATE
    NODES --> LLM_CLI
    NODES --> PROMPTS
    NODES --> CITES
    NODES --> RETRIEVER
    RETRIEVER --> BM25 --> FILTERS
    RETRIEVER --> DENSE --> FILTERS
    INDEXER --> CHUNKER --> STRUCT_PARSER --> RAW_LAWS
    RETRIEVER --> INDEXER
```

### 2. Bảng Chi tiết Trách nhiệm Từng Module Hiện tại (`[VERIFIED]`)

| Đường dẫn Module | Chức năng thực tế đã xác minh | Đầu vào / Phụ thuộc | Đầu ra / Ai gọi tới |
|---|---|---|---|
| `data/raw/laws.json` | Từ điển tĩnh khai báo 5 bộ luật (`BLDS2015`, `BLLD2012`, `BLLD2019`, `LDN2020`, `LTM2005`). | Chỉnh sửa tay. | `src/ingestion/legal_chunker.py`, `src/agent/run.py`, `src/ui/web/config.py`, `eval/import_cases.py`. |
| `data/legal_structure_parser.py` | Đọc `data/normalized/*.md` (sinh từ `mineru` ngoài repo) thành cây JSON `Law -> Part -> Chapter -> Section -> Article -> Clause -> Point`. | `data/normalized/*.md`. | Xuất `data/structured/*.json`. |
| `data/legal_chunker.py` | Bản chunker thử nghiệm ban đầu xuất `data/chunks/*.chunks.jsonl` (chỉ có 4/5 văn bản). | `data/structured/*.json`. | **Không có bất kỳ module nào trong `src/` hay `tests/` gọi tới.** |
| `src/ingestion/legal_chunker.py` | Đọc `data/structured/*.json` + `laws.json`, dựng lại chuỗi văn bản (`render_text`) rồi tách thành 3 file: `chunks.jsonl` (4.853 khoản), `chunks_article.jsonl` (1.693 điều), `chunks_fixed.jsonl` (1.679 cửa sổ). | `data/structured/*.json`, `data/raw/laws.json`. | `src/ingestion/index.py`, `src/retrieval/retriever.py`, `eval/*`. |
| `src/ingestion/index.py` | Tính vector nhúng (`BAAI/bge-m3`, `max_seq_length=2048`), đổi ngày hiệu lực sang số nguyên `YYYYMMDD` (`effective_from`, `effective_to`, mở = `99991231`) và `upsert` vào ChromaDB. | `data/processed/*.jsonl`, `sentence-transformers`, `chromadb`. | Tạo `chroma_db/` (4 collections ứng với 4 biến thể RQ2). |
| `src/retrieval/bm25.py` | Khi khởi tạo, tách từ toàn bộ kho bằng `underthesea` và dựng `BM25Okapi` trên RAM; lọc hiệu lực bằng `is_valid_at`. | `underthesea`, `rank_bm25`, `filters.py`. | `Retriever`, `local_fallback.py`. |
| `src/retrieval/dense.py` | Gọi `collection.query` trên ChromaDB với điều kiện lọc `chroma_where(date)`. | `chromadb`, `filters.py`. | `Retriever`. |
| `src/retrieval/retriever.py` | Gộp 50 ứng viên BM25 + 50 ứng viên Dense bằng `RRF(k=60)`, chấm lại top-10 bằng `CrossEncoder(BAAI/bge-reranker-v2-m3)`, cung cấp `get_article(law_id, number)`. | `bm25.py`, `dense.py`, `sentence-transformers`. | `src/agent/nodes.py`, `src/api/main.py`, `eval/evaluate.py`. |
| `src/generation/llm.py` | Bọc `openai.OpenAI`, cache kết quả theo mã băm SHA-256 xuống `.cache/llm/*.json` (ghi nguyên tử qua `.tmp`), ngủ giãn cách `_throttle()` theo `MIN_INTERVAL`, tự thử lại JSON hỏng 1 lần (`chat_json`). | `openai`, `.env`. | `src/agent/run.py`, `eval/judge.py`. |
| `src/agent/graph.py` & `nodes.py` | Đồ thị LangGraph 7 nút (`route`, `lookup_article`, `retrieve`, `grade`, `generate`, `verify`, `refuse`), dùng chung cho 5 cấu hình thí nghiệm RQ3; ghi thời gian và số lượt LLM vào `trace`. | `langgraph`, `prompts.py`, `citations.py`, `Retriever`, `LLM`. | `Agent.run()` trong `src/agent/run.py`. |
| `src/api/main.py` | Ứng dụng FastAPI gồm `POST /api/ask`, `GET /api/article/{law_id}/{article}`, `GET /health`; dùng `threading.Lock()` tuần tự hóa mọi request `/api/ask`. | `fastapi`, `pydantic`, `src/agent/run.py`. | `LegalQAApiClient` (NiceGUI) và `src/ui/app.py` (Streamlit). |
| `src/ui/web/*` | Giao diện chính bằng NiceGUI bố cục 3 cột (Sidebar lịch sử phiên trên RAM, khung Chat, Panel nguyên văn Điều luật có tô sáng Khoản). | `nicegui`, `httpx`, `data/raw/laws.json`. | Người dùng cuối trên trình duyệt cổng `8080`. |

---

## Phần B. Kiến trúc Mục tiêu Đề xuất v2.0 (`[PROPOSED — CHỜ PHÊ DUYỆT]`)

### 1. Kiến trúc Phân tầng Sạch (Clean Layered Architecture)

Hệ thống v2.0 tách biệt nghiêm ngặt 5 tầng theo nguyên tắc **SOLID** và **Dependency Inversion** (tầng nghiệp vụ chỉ phụ thuộc vào giao diện `Repository` / `Gateway`, không phụ thuộc cứng vào SQLite, PostgreSQL hay nhà cung cấp LLM cụ thể):

```mermaid
flowchart TB
    subgraph L1["1. Presentation Layer (src/ui/web/)"]
        UI_CHAT["AI Chatbot UI (SSE Streaming, Session History, Markdown/Table, Citation Chips)"]
        UI_BROWSE["Legal Explorer & Knowledge Graph Viewer (Cây điều khoản, Dòng thời gian hiệu lực)"]
    end

    subgraph L2["2. API & Transport Layer (src/api/)"]
        V1_API["REST v1 (/api/ask, /api/article, /health) - Tương thích ngược 100%"]
        V2_SSE["Streaming API v2 (POST /api/v2/ask/stream - SSE real-time events)"]
        V2_REST["Platform API v2 (/api/v2/documents, /search, /relations, /graph, /sessions, /sync)"]
    end

    subgraph L3["3. Application & Agent Services Layer (src/services/ & src/agent/)"]
        CACHE_SVC["Multi-Tier Cache Service (Response Cache + Query Embedding LRU + LLM Cache)"]
        HYBRID_ROUTER["Two-Tier Router (Deterministic Regex/Catalog 0.2ms -> Async LLM Router)"]
        RAG_AGENT["Async Agentic-RAG Engine (Confidence-Gated Grade + Stream Generate + Verify)"]
        SEARCH_SVC["Unified Hybrid Search Service (Keyword + Semantic + KG Expansion + ONNX Rerank)"]
    end

    subgraph L4["4. Domain & Legal NLP Layer (src/domain/ & src/nlp/)"]
        TAXONOMY["Unified Taxonomy (4 Domains, 47 Topics, Document Groups/Types, Authorities)"]
        CLASSIFIER["Multi-Label Classifier (Normative Rule Engine + Embedding/ML Topic Classifier)"]
        VALIDITY["Temporal Validity Engine (7 Statuses, Document & Provision-Level Versioning)"]
        REL_KG["Relation Extractor & Legal Knowledge Graph (10 Relation Types)"]
    end

    subgraph L5["5. Data Platform & Infrastructure Layer (src/data_platform/ & src/storage/)"]
        PIPELINE["10-Step Automated Sync Pipeline & Scheduler (VBPL, Pháp điển, Công báo)"]
        REL_STORE[("Relational & Graph Store: PostgreSQL + pgvector HOẶC SQLite WAL + FTS5")]
        VEC_STORE[("Vector Store Adapter: pgvector / ChromaDB HNSW")]
        RAW_ARCHIVE[("Immutable Raw Archive: HTML/DOC/PDF + SHA-256 + Provenance")]
    end

    L1 --> L2 --> L3 --> L4 --> L5
```

### 2. Pipeline Dữ liệu Tự động 10 Bước & Máy trạng thái Kiểm định

Mọi văn bản đi vào nền tảng đều trải qua đúng 10 bước và được theo dõi trạng thái vòng đời (`RAW -> EXTRACTED -> NORMALIZED -> VALIDATED -> INDEXED`; lỗi chuyển sang `NEEDS_REVIEW` hoặc `REJECTED`, không bao giờ âm thầm nạp dữ liệu hỏng vào chỉ mục):

1. **Collection (Thu thập có kiểm chứng):** Trình thu thập lịch sự (`APScheduler`) kiểm tra nguồn chính thống, lưu nguyên bản file gốc tách biệt khỏi dữ liệu chế biến kèm `source_url`, `collected_at`, `raw_sha256`.
2. **Extraction (Bóc tách đa định dạng):** Trích xuất văn bản từ HTML (`BeautifulSoup`), Word (`python-docx`), PDF (`PyMuPDF`), bảo toàn bảng biểu.
3. **Cleaning (Làm sạch chuẩn pháp quy):** Chuẩn hóa Unicode `NFC`, khử nhiễu trình bày nhưng giữ nguyên tuyệt đối ký hiệu phân cấp (`Phần`, `Chương`, `Mục`, `Tiểu mục`, `Điều`, `Khoản`, `Điểm`) và cặp ngoặc kép trích dẫn sửa đổi `“...”`.
4. **Metadata Extraction (Bóc tách siêu dữ liệu):** Trích số hiệu, cơ quan ban hành, người ký, `issued_date`, `effective_date`, `expiry_date`, nguồn Công báo.
5. **Multi-label Classification (Phân loại đa chiều):** Xác định tách biệt `document_group` (VBQPPL / Văn bản hợp nhất / Hệ thống hóa / Hành chính...), `document_type`, `authority` và gán đa nhãn `legal_domains` + `legal_topics`.
6. **Legal Structure Parsing (Phân tích cây cấu trúc):** Dựng cây đơn vị pháp lý `legal_units` trực tiếp từ văn bản chuẩn hóa, cấp định danh ổn định cho từng Điều/Khoản/Điểm.
7. **Deduplication & Change Detection (Khử trùng & Phát hiện cập nhật):** Đối chiếu `raw_sha256` và `normalized_text_hash` để tạo phiên bản mới (`document_versions`) khi có thay đổi nội dung hoặc trạng thái hiệu lực.
8. **Relation Extraction (Trích xuất quan hệ pháp lý):** Phát hiện các cạnh `AMENDS`, `SUPPLEMENTS`, `REPLACES`, `REPEALS`, `SUSPENDS`, `GUIDES`, `CONSOLIDATES`, `IMPLEMENTS`, `REFERENCES`, `RELATED_TO` ở cả cấp văn bản và cấp Điều/Khoản.
9. **Legal-Unit Chunking & Embedding (Phân đoạn neo theo đơn vị luật & Nhúng vector):** Sinh `chunks` neo chặt vào `legal_units` và `document_versions`, chỉ tính lại vector cho các đơn vị thay đổi (incremental embedding).
10. **Validation Gate (Cổng kiểm định chất lượng):** Kiểm tra tính toàn vẹn cây cấu trúc, hợp lệ ngày tháng, không trùng mã và đối chiếu chéo trạng thái hiệu lực trước khi chuyển sang `INDEXED`.

### 3. Thiết kế Schema Dữ liệu Logic Cốt lõi

Hệ thống cơ sở dữ liệu bao phủ các nhóm bảng logic sau:
- **Danh mục & Phân loại:** `document_groups`, `document_types`, `authorities`, `legal_domains` (4 lĩnh vực), `legal_topics` (47 chủ đề), `document_domains`, `document_topics`, `document_classifications`.
- **Văn bản, Nguồn gốc & Phiên bản:** `documents`, `document_sources` (`source_url`, `published_at`, `collected_at`, `checksum`), `document_versions` (`valid_from`, `valid_to`, `validity_status`, `legal_regime`).
- **Đơn vị Pháp lý & Truy xuất:** `legal_units` (`Phần/Chương/Mục/Tiểu mục/Điều/Khoản/Điểm`, hiệu lực riêng từng đơn vị), `chunks`, `embeddings`.
- **Đồ thị Tri thức Pháp luật:** `document_relations` (quan hệ cấp văn bản), `legal_provisions_relations` / `legal_relations` (quan hệ cấp Điều/Khoản), `legal_concepts`, `legal_unit_concepts`.
- **Ứng dụng & Người dùng:** `chat_sessions`, `chat_turns`, `sync_jobs`.
