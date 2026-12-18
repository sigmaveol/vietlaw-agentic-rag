# TASK-019: Tự động Khám phá Đa nguồn (Auto-Discovery), Lưu Manifest `ItemID`, Sàng lọc 4 Lĩnh vực & Đồng bộ Toàn trình

- **Task ID:** `TASK-019`
- **Epic / Milestone:** `M4+ (Nâng cấp theo yêu cầu bổ sung của Project Owner)`
- **Assigned Agent:** `Data Engineer` + `Legal NLP Engineer` + `Backend Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-008 (DONE)`, `TASK-009 (DONE)`, `TASK-010 (DONE)`, `TASK-012 (DONE)`, `TASK-015 (DONE)`

---

## 1. Mục tiêu (Goal)
Cải tiến **toàn bộ 4 nguồn dữ liệu** (`vbpl.vn`, `congbao.chinhphu.vn`, `phapdien.moj.gov.vn`, `local_directory`) theo kiến trúc 5 chặng tự động hóa hoàn chỉnh:
1. **Auto-Discovery (`discover`)**: Tự động quét Sitemap/chuyên mục công khai của từng nguồn để bóc tách danh sách `ItemID`, số hiệu, tiêu đề, URL chi tiết (tuân thủ nghiêm `robots.txt` và dừng an toàn nếu gặp CAPTCHA/anti-bot).
2. **Manifest Staging (`data/discovery/<nguồn>/`)**: Lưu bền vững danh sách `discovered_items.json`, `accepted_queue.json`, `rejected_items.json`, các tệp thô tải về `raw/` và báo cáo tổng hợp `latest_discovery_summary.json` vào thư mục riêng `data/discovery/` (không xâm phạm vùng đóng băng `data/raw/`).
3. **Screening & Filtering (`LegalDiscoveryScreener`)**: Tự động chấm điểm & sàng lọc bằng `LegalDocumentClassifier` để chỉ giữ các văn bản thuộc 4 lĩnh vực mục tiêu, loại bỏ quyết định hành chính cá biệt và bỏ qua các `ItemID` đã nạp không đổi.
4. **Full-Text + Attributes + Attachment Download (`fetch_single`)**: Tải toàn văn (giải mã Next.js App Router SSR `__next_f` + Schema.org `Legislation` JSON-LD trên `vbpl.vn`, tải tệp `.docx`/`.pdf` gốc trên `congbao.chinhphu.vn`) cho danh sách đã qua sàng lọc.
5. **End-to-End Pipeline + Knowledge Graph + FTS5 Sync**: Chạy 10 bước `LegalDataPipeline` (nâng cấp liên kết Đồ thị Tri thức qua `LegalRelationExtractor` + phân giải `official_number` & `unit_id`, hỗ trợ Thông tư/Nghị định có *Quy chế/Phụ lục* đính kèm), cập nhật chỉ mục từ khóa bền vững `.cache/fts5/synced_v2.fts5.db`, xoay `corpus_version_hash` và mở CLI `--auto-discover` + API `POST /api/v2/admin/sync` & `GET /api/v2/admin/sync/discovery`.

## 2. Phạm vi Đã Thực thi (Scope & Backups)
- **Backups SHA-256 trước mọi chỉnh sửa:**
  - `project-management/backups/20261214_0437_TASK-019/`
  - `project-management/backups/20261214_1055_TASK-019/`
  - `project-management/backups/20261214_1059_TASK-019/`
  - `project-management/backups/20261214_1110_TASK-019-db/`
  - `project-management/backups/20261214_1112_TASK-019/`
- **Created:**
  - `src/data_platform/discovery.py`
  - `tests/test_auto_discovery_pipeline.py`
- **Modified:**
  - `src/data_platform/connectors/base.py`
  - `src/data_platform/connectors/vbpl.py`
  - `src/data_platform/connectors/congbao.py`
  - `src/data_platform/connectors/phapdien.py`
  - `src/data_platform/connectors/local_files.py`
  - `src/data_platform/connectors/__init__.py`
  - `src/data_platform/__init__.py`
  - `src/data_platform/structure_parser.py`
  - `src/data_platform/pipeline.py`
  - `src/data_platform/scheduler.py`
  - `src/retrieval/fts_index.py`
  - `src/api/v2/schemas.py`
  - `src/api/v2/router.py`

## 3. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [x] Cả 4 connector đều hỗ trợ `discover()` -> lưu `discovered_items.json`, `accepted_queue.json`, `rejected_items.json` vào thư mục `data/discovery/<portal>/` -> sàng lọc 4 lĩnh vực -> tải toàn văn vào `raw/` -> chạy 10 bước pipeline + gắn cạnh Đồ thị Tri thức + cập nhật FTS5 gia tăng.
- [x] CLI `python -m src.data_platform.scheduler --once --auto-discover` và API `POST /api/v2/admin/sync` (`auto_discover: true`) hoạt động mượt mà với 0 cảnh báo `RuntimeWarning`.
- [x] Toàn bộ bộ kiểm thử dự án pass 100% (`471 passed, 19 skipped, 0 failed`) và đã chạy cào thực tế nâng kho `data/legal_platform.db` lên **15 văn bản**, **8.494 đơn vị pháp lý** và **5.211 phân đoạn**.
