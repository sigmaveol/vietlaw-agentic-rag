# TASK-002: Thiết lập `src/core/` (Config, Logging, Exceptions, Backup) & Dọn Mã Dư thừa

- **Task ID:** `TASK-002`
- **Epic / Milestone:** `M1`
- **Assigned Agent:** `Backend Engineer`
- **Status:** `DONE`
- **Dependencies:** `Gate 1 (Approved)`

---

## 1. Mục tiêu (Goal)
Xây dựng gói nền tảng dùng chung `src/core/` theo chuẩn Clean Architecture (quản lý cấu hình an toàn bằng `pydantic-settings`, structured logging, phân cấp ngoại lệ nghiệp vụ, tiện ích sao lưu kèm SHA-256 manifest), cập nhật `requirements.txt` và dọn dẹp an toàn các file mã nguồn chết/file tạm sau khi đã sao lưu đầy đủ.

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope (Chỉ được tạo/sửa/xóa các đường dẫn này):**
  - `src/core/__init__.py` `[NEW]`
  - `src/core/config.py` `[NEW]`
  - `src/core/logging.py` `[NEW]`
  - `src/core/exceptions.py` `[NEW]`
  - `src/core/backup.py` `[NEW]`
  - `requirements.txt` `[MODIFY]`
  - `tests/test_core.py` `[NEW]`
  - `project-management/backups/*` `[NEW - lưu bản sao trước khi sửa/xóa]`
  - Các file dư thừa/tạm được phép xóa **SAU KHI ĐÃ SAO LƯU**:
    - `data/legal_chunker.py` `[DELETE]`
    - `src/ingestion/t.txt` `[DELETE]`
    - `src/retrieval/t.txt` `[DELETE]`
    - `src/generation/t.txt` `[DELETE]`
    - `data/processed/test.txt` `[DELETE]`
  - `project-management/tasks/TASK-002.md` `[MODIFY - mục 6 Execution Report]`
- **Forbidden Scope:**
  - Không xóa `readme.txt` ở gốc nếu có tài liệu tham chiếu gói nộp ELIT, không chạm `data/chunks/` (giữ dữ liệu cũ an toàn), không chạm `eval/results/*`, `docs/*`, không chạm các file khác trong `src/`.
  - Tuyệt đối không chạy bất kỳ lệnh `git` nào.

## 3. Phương án Sao lưu & Khôi phục (Backup & Rollback)
- Viết `src/core/backup.py` trước, sau đó gọi `backup_files("TASK-002", [...])` để sao lưu nguyên trạng `requirements.txt`, `data/legal_chunker.py`, `src/ingestion/t.txt`, `src/retrieval/t.txt`, `src/generation/t.txt`, `data/processed/test.txt` vào `project-management/backups/<YYYYMMDD_HHMM>_TASK-002/` kèm `MANIFEST.json` (chứa đường dẫn tương đối, kích thước, SHA-256) và hàm `restore_backup(backup_dir)`.

## 4. Đầu vào & Đầu ra Kỳ vọng (Inputs & Outputs)
- **Outputs:**
  1. `src/core/config.py`: Lớp `Settings(BaseSettings)` (`pydantic-settings`) đọc `.env` ở gốc dự án (với `extra="ignore"`), có các trường chuẩn cho cả v1 & v2 (`project_root`, `database_url` mặc định `sqlite:///data/legal_platform.db`, `chroma_dir`, `cache_dir`, `llm_base_url`, `llm_api_key`, `llm_model`, `llm_min_interval`, `llm_max_retries`, `judge_base_url`, `judge_api_key`, `judge_model`, `judge_min_interval`, `api_url`, `frontend_host`, `frontend_port`, `api_timeout`, `ui_local_fallback`, `sync_interval_minutes`, `grade_skip_threshold`), kèm hàm `get_settings()`. Không làm lỗi khi `LLM_API_KEY` trống (để `pytest` và UI fallback vẫn chạy không cần key; thêm phương thức `require_llm_credentials(prefix="LLM")` khi thực sự gọi LLM).
  2. `src/core/logging.py`: Hàm `setup_logging(level="INFO")` và `ContextVar` `request_id_var` tự động gắn `request_id` vào bản ghi log mà không lộ `API_KEY`.
  3. `src/core/exceptions.py`: Phân cấp `LegalPlatformError` → `ConfigurationError`, `CorpusNotReadyError`, `InvalidLegalDateError`, `UpstreamLLMError`, `ValidationGateError`, `SyncConnectorError`.
  4. `src/core/backup.py`: `backup_files(task_id, paths, root=...)` và `restore_backup(backup_dir, root=...)` có kiểm tra toàn vẹn SHA-256.
  5. Cập nhật `requirements.txt` bổ sung `pydantic-settings`, `sqlalchemy`, `apscheduler`, `beautifulsoup4`, `python-docx`, `pymupdf`, `onnxruntime`.
  6. `tests/test_core.py`: Kiểm thử toàn diện `Settings`, masking/logging `request_id`, cây ngoại lệ và chu trình `backup_files` → xóa/sửa → `restore_backup` khớp SHA-256 trên `tmp_path`.

## 5. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [ ] Đã tạo thư mục sao lưu thật cho `TASK-002` kèm `MANIFEST.json` hợp lệ trước khi sửa `requirements.txt` và xóa 5 file dư thừa.
- [ ] Docstring và comment tiếng Việt rõ ràng theo quy ước dự án.
- [ ] `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_core.py -q` pass 100%.

---

## 6. Báo cáo Thực thi của Agent (Execution Report)
- **Files Created:**
  - `src/core/__init__.py`
  - `src/core/config.py`
  - `src/core/logging.py`
  - `src/core/exceptions.py`
  - `src/core/backup.py`
  - `tests/test_core.py`
- **Files Modified:** `requirements.txt`, `project-management/tasks/TASK-002.md`
- **Files Deleted:** `data/legal_chunker.py`, `src/ingestion/t.txt`, `src/retrieval/t.txt`, `src/generation/t.txt`, `data/processed/test.txt`
- **Backup Location:** `project-management/backups/20261207_0551_TASK-002/` (kèm `MANIFEST.json` SHA-256 cho cả 6 file trước khi sửa/xóa)
- **Test Commands & Measured Output:**
  - `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_core.py -q` -> `5 passed`.
