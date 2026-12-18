# TASK-005: Thiết kế Domain Taxonomy, ORM Database Schema, Repository Kép & Migration 5 Bộ luật

- **Task ID:** `TASK-005`
- **Epic / Milestone:** `M2`
- **Assigned Agent:** `Backend Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-002 (DONE)`

---

## 1. Mục tiêu (Goal)
Xây dựng mô hình miền pháp lý chuẩn hóa (`src/domain/`) và tầng lưu trữ cơ sở dữ liệu quan hệ (`src/storage/`) trên SQLAlchemy 2.0 theo kiến trúc `ADR-001` (chạy ngay trên **SQLite WAL** và tương thích **PostgreSQL** qua `DATABASE_URL`), bao phủ trọn vẹn 4 lĩnh vực / 47 chủ đề, phân tách 4 mốc thời gian, lưu cây đơn vị pháp lý `legal_units`, `chunks`, bảng quan hệ đồ thị, nguồn thu thập và phiên hội thoại, đồng thời di chuyển không mất mát (lossless migration) toàn bộ 5 bộ luật hiện có.

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope (Chỉ được tạo/sửa các đường dẫn này):**
  - `src/domain/__init__.py` `[NEW]`
  - `src/domain/enums.py` `[NEW]`
  - `src/domain/taxonomy.py` `[NEW]`
  - `src/storage/__init__.py` `[NEW]`
  - `src/storage/database.py` `[NEW]`
  - `src/storage/models.py` `[NEW]`
  - `src/storage/repositories.py` `[NEW]`
  - `src/storage/migrate_v1.py` `[NEW]`
  - `tests/test_storage_schema.py` `[NEW]`
  - `project-management/tasks/TASK-005.md` `[MODIFY - mục 6 Execution Report]`
- **Read-Only References:**
  - `project-management/PROJECT_BRIEF.md`, `project-management/ARCHITECTURE.md`, `project-management/decisions/ADR-001-storage-and-search-stack.md`, `src/core/config.py`, `data/raw/laws.json`, `data/structured/*.json`, `data/processed/chunks.jsonl`
- **Forbidden Scope:**
  - Tuyệt đối không sửa file nào ngoài danh sách trên, không ghi đè dữ liệu trong `data/raw/`, `data/structured/`, `data/processed/`, `eval/results/*`, và không chạy lệnh `git`.

## 3. Phương án Sao lưu & Khôi phục (Backup & Rollback)
- Chỉ tạo gói mới `src/domain/`, `src/storage/` và `tests/test_storage_schema.py`. Database kiểm thử chạy trên `tmp_path` hoặc `:memory:`; khi chạy CLI `python -m src.storage.migrate_v1 --db-url ...` chỉ ghi vào đường dẫn DB được truyền rõ ràng.

## 4. Đầu vào & Đầu ra Kỳ vọng (Inputs & Outputs)
1. `src/domain/enums.py`:
   - `LegalDomain` (`CIVIL_LAW`, `LABOR_LAW`, `COMMERCIAL_LAW`, `ENTERPRISE_LAW` kèm ánh xạ hai chiều với mã v1 `dan_su`, `lao_dong`, `thuong_mai`, `doanh_nghiep`).
   - `DocumentGroup` (`VBQPPL`, `VAN_BAN_HOP_NHAT`, `HE_THONG_HOA_PHAP_DIEN`, `VAN_BAN_HANH_CHINH`, `DIEU_UOC_QUOC_TE`, `TAI_LIEU_THAM_KHAO` kèm thuộc tính `.is_normative` trong đó `VAN_BAN_HOP_NHAT.is_normative == False`).
   - `DocumentType` (`CONSTITUTION`, `CODE`, `LAW`, `ORDINANCE`, `RESOLUTION`, `DECREE`, `PM_DECISION`, `CIRCULAR`, `JOINT_CIRCULAR`, `CONSOLIDATED_DOC`, `OFFICIAL_LETTER`, `ADMIN_DECISION`, `OTHER`).
   - `ValidityStatus` (`EFFECTIVE`, `PARTIALLY_EFFECTIVE`, `NOT_YET_EFFECTIVE`, `EXPIRED`, `REPEALED`, `SUSPENDED`, `UNKNOWN` kèm nhãn tiếng Việt chuẩn).
   - `RelationType` (`AMENDS`, `SUPPLEMENTS`, `REPLACES`, `REPEALS`, `SUSPENDS`, `GUIDES`, `CONSOLIDATES`, `IMPLEMENTS`, `REFERENCES`, `RELATED_TO`).
   - `UnitLevel` (`PART`, `CHAPTER`, `SECTION`, `SUBSECTION`, `ARTICLE`, `CLAUSE`, `POINT`).
   - `PipelineStage` (`RAW`, `EXTRACTED`, `NORMALIZED`, `VALIDATED`, `INDEXED`, `NEEDS_REVIEW`, `REJECTED`).
2. `src/domain/taxonomy.py`:
   - Khai báo đầy đủ 4 lĩnh vực và đúng **47 chủ đề chuẩn (`TOPIC_CATALOG`)** từ `PROJECT_BRIEF.md` (11 chủ đề `CIVIL_LAW`, 12 chủ đề `LABOR_LAW`, 12 chủ đề `COMMERCIAL_LAW`, 12 chủ đề `ENTERPRISE_LAW`), mỗi chủ đề có `code`, `domain`, `name_vi`, `keywords` tiếng Việt phục vụ phân loại đa nhãn ở `TASK-006`.
3. `src/storage/database.py` & `src/storage/models.py` (SQLAlchemy 2.0 Declarative `Mapped` / `mapped_column`):
   - `create_db_engine(database_url)` tự bật `PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA synchronous=NORMAL;` cho SQLite (lưu ý `:memory:` không ép WAL nếu SQLite trả memory mode, vẫn bật `foreign_keys=ON`) và tương thích PostgreSQL.
   - Bảng ORM đầy đủ:
     - `AuthorityModel` (`authorities`), `LegalDomainModel` (`legal_domains`), `LegalTopicModel` (`legal_topics`)
     - `DocumentModel` (`documents`: `doc_id` PK, `official_number`, `title`, `doc_group`, `doc_type`, `is_normative`, `authority_id`, `issued_date`, `effective_date`, `expiry_date`, `validity_status`, `pipeline_stage`, `primary_source_url`, `collected_at`, `updated_at`, `content_sha256`)
     - `DocumentSourceModel` (`document_sources`: `source_url`, `source_portal`, `published_at`, `collected_at`, `raw_sha256`, `raw_archive_path`)
     - `DocumentVersionModel` (`document_versions`: `version_id`, `doc_id`, `version_label`, `valid_from`, `valid_to`, `validity_status`, `legal_regime`, `text_sha256`, `amended_by_doc_id`)
     - `DocumentDomainModel` (`document_domains`: đa nhãn `doc_id` + `domain_code` + `confidence` + `is_primary`)
     - `DocumentTopicModel` (`document_topics`: đa nhãn `doc_id` + `topic_code` + `confidence`)
     - `LegalUnitModel` (`legal_units`: `unit_id` PK, `doc_id`, `version_id`, `parent_id`, `level`, `number`, `title`, `text`, `order_index`, `effective_from`, `effective_to`, `validity_status`, `amended_by_doc_id`, `content_sha256`)
     - `ChunkModel` (`chunks`: `chunk_id` PK, `doc_id`, `version_id`, `unit_id`, `chunk_variant`, `content`, `contextualized_content`, `official_number`, `issued_date`, `effective_date`, `expiry_date`, `validity_status`, `source_url`, `collected_at`, `updated_at`, `content_sha256`)
     - `DocumentRelationModel` (`document_relations`) & `ProvisionRelationModel` (`legal_provisions_relations`)
     - `LegalConceptModel` (`legal_concepts`) & `LegalUnitConceptModel` (`legal_unit_concepts`)
     - `SyncJobModel` (`sync_jobs`)
     - `ChatSessionModel` (`chat_sessions`) & `ChatTurnModel` (`chat_turns`)
     - `PlatformMetaModel` (`platform_meta`: lưu `corpus_version_hash` để làm mới cache nguyên tử ở M3)
4. `src/storage/repositories.py`:
   - `LegalRepository`: seed taxonomy (4 lĩnh vực, 47 chủ đề, các cơ quan ban hành chuẩn), upsert document + source + version + domains/topics + tree `legal_units` + `chunks` theo giao dịch ACID, cập nhật `corpus_version_hash`, truy vấn văn bản/điều khoản theo bộ lọc đa nhãn & mốc ngày, thêm/truy vấn cạnh quan hệ, và CRUD `ChatSession` / `ChatTurn`.
5. `src/storage/migrate_v1.py`:
   - Hàm `migrate_v1_corpus(repo, laws_path=..., structured_dir=..., chunks_path=...)` và CLI `main()`: đọc `data/raw/laws.json` + 5 file `data/structured/*.json` + `data/processed/chunks.jsonl`, nạp đầy đủ cây `Part -> Chapter -> Section -> Article -> Clause -> Point` (kể cả `parts` của `BLDS2015`!), bảo toàn `issued_date`, `official_number`, `source_url`, `collected_at`, `updated_at` xuống cả `documents` lẫn 4.853 `chunks` (`clause_header`), cộng cạnh quan hệ lịch sử thực tế `BLLD2019` `REPLACES` `BLLD2012` (hiệu lực `2021-01-01`).

## 5. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [x] Seed đủ 4 lĩnh vực và 47 chủ đề không trùng lặp.
- [x] Migration thật trên `tmp_path` SQLite DB nạp đủ **5 bộ luật**, **1.693 Điều** (`UnitLevel.ARTICLE`), **4.853 chunk** `clause_header` có đủ `issued_date`, `official_number`, `source_url`, và chạy lại lần 2 lũy đẳng (idempotent, không nhân đôi bản ghi).
- [x] `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_storage_schema.py -q` pass 100%.

---

## 6. Báo cáo Thực thi của Agent (Execution Report)

### 6.1. Danh sách Chính xác các File đã Tác động & Bản Sao lưu
- **`[BACKUP]`:** Không áp dụng (toàn bộ 9 file mã nguồn và kiểm thử đều được tạo mới `[NEW]`; không sửa hoặc xóa bất kỳ file mã nguồn hay dữ liệu hiện có nào theo đúng Mục 3 của thẻ `TASK-005`).
- **`[CREATED]` (9 file mới):**
  1. `src/domain/__init__.py`
  2. `src/domain/enums.py`
  3. `src/domain/taxonomy.py`
  4. `src/storage/__init__.py`
  5. `src/storage/database.py`
  6. `src/storage/models.py`
  7. `src/storage/repositories.py`
  8. `src/storage/migrate_v1.py`
  9. `tests/test_storage_schema.py`
- **`[MODIFIED]` (1 file):**
  1. `project-management/tasks/TASK-005.md` (chuyển `Status` sang `REVIEW` và cập nhật báo cáo thực thi Mục 6)
- **`[DELETED]`:** Không có.

### 6.2. Tóm tắt Thay đổi Kỹ thuật & Lý do Pháp lý (WHY)
1. **Mô hình Miền Pháp lý Chuẩn hóa (`src/domain/enums.py` & `src/domain/taxonomy.py`):**
   - Tách biệt rõ `DocumentGroup` (xác định tính quy phạm qua thuộc tính `.is_normative`, đảm bảo bất biến `DocumentGroup.VAN_BAN_HOP_NHAT.is_normative == False`) khỏi `DocumentType` (13 thể thức văn bản), 7 trạng thái hiệu lực `ValidityStatus` (kèm `.from_source_label()` không suy đoán khi dữ liệu rỗng), 10 loại cạnh `RelationType`, 7 cấp cấu trúc `UnitLevel` và 7 bước vòng đời `PipelineStage`.
   - Cung cấp ánh xạ hai chiều giữa `LegalDomain` (`CIVIL_LAW`, `LABOR_LAW`, `COMMERCIAL_LAW`, `ENTERPRISE_LAW`) và mã v1 (`dan_su`, `lao_dong`, `thuong_mai`, `doanh_nghiep`).
   - Xây dựng `DOMAIN_CATALOG` (4 lĩnh vực), `TOPIC_CATALOG` (đúng **47 chủ đề chuẩn** khớp 100% `PROJECT_BRIEF.md`: `CIVIL_LAW` 11, `LABOR_LAW` 12, `COMMERCIAL_LAW` 12, `ENTERPRISE_LAW` 12 kèm từ khóa pháp lý tiếng Việt chọn lọc) và `AUTHORITY_CATALOG` (16 cơ quan/chủ thể kèm cờ thẩm quyền `can_issue_normative`, trong đó `VAN_PHONG_QUOC_HOI.can_issue_normative == False` đối với văn bản hợp nhất).
2. **Hạ tầng ORM Kép SQLite WAL & PostgreSQL (`src/storage/database.py` & `src/storage/models.py`):**
   - Triển khai `create_db_engine(database_url)` theo `ADR-001`: tự động bật `PRAGMA foreign_keys=ON`, `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, `PRAGMA busy_timeout=5000` cho file SQLite; dùng `StaticPool` + `PRAGMA foreign_keys=ON` cho `:memory:` mà không ép WAL; giữ nhánh PostgreSQL thuần (`pool_pre_ping=True`) không dính câu lệnh đặc thù SQLite.
   - Xây dựng đầy đủ 18 lớp ORM SQLAlchemy 2.0 (`Mapped` / `mapped_column`): `AuthorityModel`, `LegalDomainModel`, `LegalTopicModel`, `DocumentModel`, `DocumentSourceModel`, `DocumentVersionModel`, `DocumentDomainModel`, `DocumentTopicModel`, `LegalUnitModel`, `ChunkModel`, `DocumentRelationModel`, `ProvisionRelationModel`, `LegalConceptModel`, `LegalUnitConceptModel`, `SyncJobModel`, `ChatSessionModel`, `ChatTurnModel`, `PlatformMetaModel`.
   - Phân tách tường minh 4 mốc thời gian pháp lý độc lập (`issued_date`, `effective_date`, `expiry_date`, `collected_at`/`updated_at`) trên cả `documents` và `chunks`.
3. **Tầng Giao dịch `LegalRepository` (`src/storage/repositories.py`):**
   - Cung cấp giao dịch nguyên tử ACID `upsert_document_bundle(...)` (batch-lookup tránh truy vấn N+1 trên hàng nghìn đơn vị pháp lý, kiểm định ngày ISO `YYYY-MM-DD` qua `InvalidLegalDateError`, chặn gán `is_normative=True` cho `VAN_BAN_HOP_NHAT`, tự động xoay `corpus_version_hash` trong `platform_meta`).
   - Hỗ trợ đầy đủ truy vấn lọc đa nhãn & thời gian (`list_documents` lọc theo `domain`, `topic`, `doc_group`, `doc_type`, `validity_status`, `effective_at` theo khoảng `[effective_date, expiry_date)`), tra cứu cây điều khoản (`get_document_units`, `get_unit_by_article` không phân biệt hoa/thường hỗ trợ cả `Dieu50A`), đồ thị quan hệ (`add_document_relation`, `add_provision_relation`, `get_document_relations`, `get_provision_relations`), nhật ký đồng bộ (`record_sync_job`) và CRUD bền vững cho `ChatSession` / `ChatTurn`.
4. **Di chuyển Không mất mát & Lũy đẳng 5 Bộ luật v1 (`src/storage/migrate_v1.py`):**
   - Duyệt trọn vẹn cây cấu trúc 5 file `data/structured/*.json` khớp `data/raw/laws.json` (bao gồm 6 Phần `parts` của `BLDS2015` và xử lý định danh tất định cho các Mục/Tiểu mục đồng cấp trong `BLDS2015`), nạp tổng cộng **5 bộ luật**, **8.007 đơn vị pháp lý** (`6` Phần, `80` Chương, `144` Mục, **1.693 Điều**, `4.309` Khoản, `1.775` Điểm), **4.853 chunk** `clause_header` từ `data/processed/chunks.jsonl` (100% neo khóa ngoại `unit_id` và bảo toàn `official_number`, `issued_date`, `effective_date`, `expiry_date`, `source_url`, `collected_at`, `updated_at`), cùng cạnh đồ thị lịch sử `BLLD2019` `REPLACES` `BLLD2012` (`effective_date="2021-01-01"`).

### 6.3. Lệnh Kiểm thử đã Chạy & Kết quả Thực tế
- `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_storage_schema.py -q` → **`9 passed in 8.97s`** (bao gồm kiểm thử migration thật 5 bộ luật chạy lặp 3 lần liên tiếp trên `tmp_path / "test_legal.db"`).
- Kiểm thử hồi quy các module nền tảng liên quan:
  `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_core.py tests/test_filters.py tests/test_citations.py -q` → **`44 passed, 1 warning in 5.62s`**.
- Xác nhận không sinh bất kỳ file `.db` rác nào trên thư mục gốc dự án hay trong `data/`.

### 6.4. Phân tích Ảnh hưởng Hồi quy
- Toàn bộ mã nguồn mới nằm độc lập trong hai gói mới `src/domain/` và `src/storage/`, hoàn toàn không can thiệp vào luồng v1 hiện hữu (`src/retrieval/`, `src/agent/`, `src/api/`, `eval/`) và không chạm vào bất kỳ tài nguyên đóng băng nào trong `data/` hay `eval/results/`.
- Đã sẵn sàng 100% giao diện dữ liệu và danh mục chuẩn cho các tác vụ song song kế tiếp (`TASK-006`, `TASK-007`, `TASK-008`, `TASK-009`).

### 6.5. Các Giới hạn Còn Tồn đọng
- Trong 5 file JSON `data/structured/*.json` của bản v1, bộ parser cũ từng xếp các `Tiểu mục` của Bộ luật Dân sự 2015 nằm ngang hàng trong mảng `chapter.sections` với `type="section"`; `migrate_v1.py` giữ nguyên trung thực cấp `UnitLevel.SECTION` với khóa `unit_id` tất định theo thứ tự xuất hiện để không tự ý suy diễn cấu trúc gốc, đồng thời đã hỗ trợ sẵn nhánh `subsections` (`UnitLevel.SUBSECTION`) cho bộ parser AST trực tiếp ở `TASK-008`.
- Nhánh kết nối PostgreSQL thực tế chưa chạy integration test trực tiếp với máy chủ PostgreSQL thật trong môi trường `pytest` cục bộ (theo `ADR-001`, mọi kiểu cột ORM đều dùng chuẩn SQLAlchemy 2.0 đa hệ quản trị và kiểm thử ngoại tuyến trên SQLite WAL / `:memory:`).
