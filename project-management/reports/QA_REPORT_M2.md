# BÁO CÁO KIỂM TOÁN & NGHIỆM THU — MILESTONE 2 (`QA_REPORT_M2`)

- **Milestone:** `M2` (`TASK-005` → `TASK-009`)
- **Ngày hoàn tất:** `2026-12-08T16:15+07:00`
- **Môi trường kiểm thử:** `Windows-11-10.0.26300-SP0` · `Python 3.14.6` (`C:\Users\hungm\miniconda3\python.exe`) · `pytest 9.1.1`
- **Tuân thủ No-Git & Frozen Assets:** `0` lệnh `git` được gọi; `0 / 93` file dữ liệu/kết quả/báo cáo đóng băng bị sửa đổi; `0` rò rỉ khóa bí mật.

---

## 1. Bảng Kết luận Nghiệm thu Từng Task (`TASK-005` → `TASK-009`)

| Mã Task | Hạng mục Bàn giao | Kiểm thử Đơn vị & Tích hợp | Kết luận |
|---|---|---|---|
| **`TASK-005`** | `src/domain/` (7 Enums, 4 Lĩnh vực, 47 Chủ đề, 16 Cơ quan) & `src/storage/` (18 bảng ORM SQLAlchemy 2.0 kép SQLite WAL / PostgreSQL + `migrate_v1_corpus` nạp 5 bộ luật, 8.007 `legal_units`, 1.693 Điều, 4.853 chunk) | `9 passed` (`test_storage_schema.py`) | **`PASS`** |
| **`TASK-006`** | `src/nlp/taxonomy_rules.py` & `classifier.py` (Tách biệt `VBQPPL` vs `VAN_BAN_HOP_NHAT` vs `HE_THONG_HOA_PHAP_DIEN` vs `VAN_BAN_HANH_CHINH` không đoán theo từ đầu tiêu đề; phân loại đa nhãn 4 lĩnh vực / 47 chủ đề) | `28 passed` (`test_legal_classifier.py`) | **`PASS`** |
| **`TASK-007`** | `src/nlp/validity_engine.py` (7 trạng thái hiệu lực, không suy đoán từ `issued_date`, phân giải lịch sử phiên bản Điều/Khoản theo `event_date`, quy chiếu `VBHN` về `VBQPPL` gốc + sửa đổi, cảnh báo hiệu lực tiếng Việt) | `3 passed` (`test_validity_engine.py`) | **`PASS`** |
| **`TASK-008`** | `src/data_platform/` (`extractors.py` HTML/DOCX/PDF/MD/JSON, `cleaner.py` Unicode NFC, `structure_parser.py` duyệt cây AST trực tiếp bảo toàn điều lồng `“...”` & 4 mốc ngày, `validator.py` cổng `ValidationGate`, `pipeline.py` 10 bước) | `3 passed` (`test_data_pipeline.py`) | **`PASS`** |
| **`TASK-009`** | `src/data_platform/connectors/` (`vbpl.py` Toàn văn + Thuộc tính + Lược đồ, `congbao.py`, `phapdien.py`, `local_files.py`, tuân thủ `robots.txt` & dừng ngay khi gặp CAPTCHA/anti-bot), `incremental_indexer.py`, `scheduler.py` (`APScheduler`) | `3 passed` (`test_sync_scheduler.py`) | **`PASS`** |

---

## 2. Kết quả Chạy Toàn bộ Bộ Kiểm thử Tự động Toàn Dự án (`pytest -q`)

```text
Command: & "C:\Users\hungm\miniconda3\Scripts\pytest.exe" -q
Exit code: 0
Result: 452 passed, 19 skipped, 0 failed, 1 warning in 68.71s (0:01:08)
```

- Số bài kiểm thử tăng từ `406 passed` (cuối Milestone 1) lên **`452 passed`** (`+46` bài test chuyên sâu cho Database ORM, Migration 5 bộ luật, Phân loại đa nhãn, Động cơ hiệu lực 7 trạng thái, Pipeline 10 bước đa định dạng và Scheduler đồng bộ).
- Mọi nguyên tắc pháp lý bất biến trong `PROJECT_BRIEF.md` (phân tách 4 mốc ngày, không coi VBHN là VBQPPL độc lập, không suy đoán hiệu lực chỉ từ ngày ban hành, không phân loại chỉ theo tiêu đề, không vượt rào anti-bot/CAPTCHA) đều có bài kiểm thử tự động chốt chặn.
