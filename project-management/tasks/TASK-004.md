# TASK-004: Vá lỗi Lọc Hiệu lực `date=None`, Chặn `"any"`, Sửa `Dieu50A` & Nâng cấp Xử lý Trích dẫn

- **Task ID:** `TASK-004`
- **Epic / Milestone:** `M1`
- **Assigned Agent:** `Legal NLP Engineer`
- **Status:** `DONE`
- **Dependencies:** `TASK-002`

---

## 1. Mục tiêu (Goal)
Xử lý triệt để các lỗi nghiệp vụ pháp lý và NLP đã phát hiện trong Giai đoạn 1:
- `BUG-02`: `is_valid_at(chunk, None)` và `chroma_where(None)` bỏ qua `effective_date` và trạng thái đình chỉ/chưa hiệu lực, dẫn đến nguy cơ tư vấn nhầm văn bản `NOT_YET_EFFECTIVE` như luật đang có hiệu lực.
- `BUG-03`: `_safe_date` trong `nodes.py` cho phép LLM trả `"event_date": "any"` làm vô hiệu hóa bộ lọc hiệu lực.
- `BUG-04`: `Retriever.get_article` phân biệt hoa/thường sai trên Điều bổ sung (`Dieu50A` vs `Dieu50a`) và quét tuyến tính `O(N)`.
- `BUG-05`: `citations.py` (và `_ID_RE` trong `chat_message.py`) khóa cứng định dạng `[A-Z]+\d{4}_Dieu\w+`, tách câu sai sau chữ viết tắt pháp lý (`Đ.`, `Tp.`, `NĐ-CP.`), làm mất chữ thường chung ngoặc trong `drop_citations` và lệch vị trí trong `lost_sentences`.

## 2. Phạm vi Cho phép & Ràng buộc (Scope & Constraints)
- **Allowed Scope (Chỉ được tạo/sửa các đường dẫn này):**
  - `project-management/backups/*_TASK-004/*` `[NEW - sao lưu bằng src.core.backup]`
  - `src/retrieval/filters.py` `[MODIFY]`
  - `src/retrieval/retriever.py` `[MODIFY]`
  - `src/agent/nodes.py` `[MODIFY]`
  - `src/generation/citations.py` `[MODIFY]`
  - `src/ui/web/components/chat_message.py` `[MODIFY - cập nhật _ID_RE khớp mã trích dẫn mở rộng]`
  - `tests/test_filters.py` `[MODIFY]`
  - `tests/test_retriever.py` `[MODIFY]`
  - `tests/test_agent_nodes.py` `[MODIFY]`
  - `tests/test_citations.py` `[MODIFY]`
  - `project-management/tasks/TASK-004.md` `[MODIFY - mục 6 Execution Report]`
- **Forbidden Scope:**
  - Không sửa `src/generation/prompts.py`, `eval/results/*`, `docs/*` hay bất kỳ file nào ngoài danh sách trên.
  - Tuyệt đối không chạy lệnh `git`.

## 3. Phương án Sao lưu & Khôi phục (Backup & Rollback)
- Gọi `from src.core.backup import backup_files` để sao lưu toàn bộ 9 file hiện có trước khi sửa vào `project-management/backups/<YYYYMMDD_HHMM>_TASK-004/`.

## 4. Đầu vào & Đầu ra Kỳ vọng (Inputs & Outputs)
1. `src/retrieval/filters.py`:
   - `is_valid_at(chunk, date=None, *, today=None)`: khi `date=None`, dùng `ref = check_date(today or _date.today().isoformat())`, kiểm tra trạng thái không hiệu lực (`NOT_YET_EFFECTIVE`, `EXPIRED`, `REPEALED`, `SUSPENDED`, `"Hết hiệu lực"`, `"Chưa có hiệu lực"`, `"Ngưng hiệu lực"`) **VÀ** `chunk["effective_date"] <= ref and (expiry is None or ref < expiry)`.
   - `chroma_where(date=None, *, today=None)`: khi `date=None`, trả `{"$and": [{"effective_from": {"$lte": d}}, {"effective_to": {"$gt": d}}]}` với `d` tính từ `today` (mặc định ngày hiện tại), ngăn chặn tuyệt đối văn bản `effective_from > d` (chưa có hiệu lực) lọt qua ChromaDB!
2. `src/agent/nodes.py`:
   - `_safe_date(value)`: nếu `value == ANY_DATE` (hoặc chuỗi `"any"` không phân biệt hoa/thường), trả `None`.
3. `src/retrieval/retriever.py`:
   - Trong `Retriever.__init__`, dựng sẵn bảng tra cứu `O(1)` không phân biệt hoa/thường theo khóa Điều `article_key(cid).upper()` giữ thứ tự chunk gốc, để `get_article(law_id, number)` tìm được cả `Dieu50A` lẫn `Dieu50a` tức thì và vẫn trả `None` cho biến thể `fixed` (không có `_Dieu`).
4. `src/generation/citations.py` & `src/ui/web/components/chat_message.py`:
   - Mở rộng `ID_RE` nhận cả mã luật hiện tại và mã nhiều thành phần (`ND145_2020_NDCP_Dieu14_Khoan1_DiemA`), hỗ trợ hậu tố `_Diem\w+`; cập nhật `article_key` nếu có `_Diem\w+` (hoặc đảm bảo `normalize_ids` rút từ Điểm/Khoản về Điều khi ngữ cảnh chỉ có cấp Điều).
   - Sửa `_SPLIT_RE` không cắt câu sau các chữ viết tắt thông dụng (`Tp.`, `TP.`, `Đ.`, `ThS.`, `TS.`, `PGS.`, `GS.`, `Stt.`, `STT.`, `NĐ-CP.`).
   - Sửa `drop_citations`: nếu trong ngoặc có phần văn bản không phải mã trích dẫn (ví dụ `[xem thêm, BLDS2015_Dieu999]`), khi gỡ mã xấu vẫn bảo toàn phần chữ thường hoặc chỉ gỡ đúng token mã xấu mà không nuốt mất chữ thường.
   - Đảm bảo `lost_sentences` hoạt động chính xác.

## 5. Tiêu chí Nghiệm thu (Acceptance Criteria)
- [x] Đã sao lưu đầy đủ trước khi sửa qua `src.core.backup`.
- [x] Mọi bài test cũ và bài test mới cho cả 4 nhóm lỗi đều xanh: `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_filters.py tests/test_retriever.py tests/test_agent_nodes.py tests/test_citations.py -q`.

---

## 6. Báo cáo Thực thi của Agent (Execution Report)

### 6.1. Danh sách File đã Tác động & Bản Sao lưu
- **`[BACKUP]`:** `project-management/backups/20261207_0557_TASK-004/` (9 file gốc + `MANIFEST.json` đối chiếu SHA-256 hai chiều qua `src.core.backup.backup_files`).
- **`[CREATED]`:** Không tạo file mã nguồn mới (ngoài thư mục sao lưu ở trên).
- **`[MODIFIED]`:**
  1. `src/retrieval/filters.py`
  2. `src/retrieval/retriever.py`
  3. `src/agent/nodes.py`
  4. `src/generation/citations.py`
  5. `src/ui/web/components/chat_message.py`
  6. `tests/test_filters.py`
  7. `tests/test_retriever.py`
  8. `tests/test_agent_nodes.py`
  9. `tests/test_citations.py`
  10. `project-management/tasks/TASK-004.md`
- **`[DELETED]`:** Không có.

### 6.2. Tóm tắt Thay đổi Kỹ thuật & Lý do Pháp lý (WHY)
1. **`BUG-02` — Kiểm định chặt hiệu lực hiện hành (`date=None`) tại `src/retrieval/filters.py`:**
   - Bổ sung tham số từ khóa tùy chọn `today=None` cho cả `is_valid_at(chunk, date=None, *, today=None)` và `chroma_where(date=None, *, today=None)` (mặc định dùng `_date.today().isoformat()`, từ chối `today == ANY_DATE`).
   - Khi tra cứu pháp luật hiện hành (`date=None`), kiểm tra đồng thời trạng thái `validity_status` / `status` (loại bỏ ngay `"Hết hiệu lực"`, `"Chưa có hiệu lực"`, `"Ngưng hiệu lực"`, `"NOT_YET_EFFECTIVE"`, `"EXPIRED"`, `"REPEALED"`, `"SUSPENDED"`) **và** khoảng ngày `effective_date <= ref` kèm `(expiry is None or ref < expiry)`. Khi tra cứu lùi theo mốc sự việc quá khứ (`date` cụ thể), chỉ xét khoảng `[effective_date, expiry_date)` để văn bản hết hiệu lực nay vẫn được truy xuất đúng cho sự việc thời kỳ trước.
   - Đổi `chroma_where(None)` sang biểu thức `{"$and": [{"effective_from": {"$lte": d}}, {"effective_to": {"$gt": d}}]}` theo ngày hiện hành, chặn tuyệt đối văn bản `NOT_YET_EFFECTIVE` (`effective_from > today`) lọt qua tầng vector ChromaDB.
2. **`BUG-03` — Chặn lỗ hổng vượt bộ lọc hiệu lực qua chuỗi `"any"` tại `src/agent/nodes.py`:**
   - Trong `_safe_date(value)`, chặn sớm mọi chuỗi bằng `"any"` không phân biệt hoa/thường (`value.strip().lower() == ANY_DATE.lower()`) và trả về `None`, đảm bảo LLM ở nút `route` không thể tự ý tắt bộ lọc hiệu lực; chính sách thí nghiệm `date_policy="any"` của RQ4 vẫn đi qua `_search_date(state)` bình thường.
3. **`BUG-04` — Tra cứu Điều `O(1)` không phân biệt hoa/thường tại `src/retrieval/retriever.py`:**
   - Dựng sẵn bảng băm `self._articles_by_key` trong `Retriever.__init__` theo khóa Điều chuẩn hóa chữ hoa, chỉ thu nhận các chunk có cấu trúc `..._Dieu<số>...` (bỏ qua hoàn toàn biến thể cửa sổ trượt `fixed` như `BLDS2015_fixed0` hay `LUAT_DIEU_UOC_2016_fixed0`).
   - `get_article(law_id, number)` tra cứu `O(1)`, khớp cả `Dieu50A` lẫn `Dieu50a` dù đầu vào là `"50a"` hay `"50A"`, và bảo toàn nguyên vẹn `chunk_id` gốc (ví dụ `LDN2020_Dieu50A`).
4. **`BUG-05` — Nâng cấp xử lý mã trích dẫn mở rộng & tách câu pháp lý tại `src/generation/citations.py` và `src/ui/web/components/chat_message.py`:**
   - Mở rộng `ID_RE` khớp mã cổ điển (`BLDS2015_Dieu357_Khoan1`), Điều bổ sung (`LDN2020_Dieu50A`), cấp Điểm (`..._Khoan1_DiemA`, `..._Diemđ`) và mã văn bản nhiều phần (`ND145_2020_NDCP_Dieu14_Khoan2`, `TT10_2020_TT-BLDTBXH_Dieu4_Khoan1`), đồng thời từ chối mã `fixed` (`BLDS2015_fixed0`), mã thiếu chữ cái ở `law_id` (`12345_Dieu1`) và mã lặp `_Dieu` (`BLDS2015_Dieu10_Dieu20`). Đồng bộ `_ID_RE` trong `chat_message.py` dùng chung `ID_RE.pattern` để hiển thị code-span nhất quán.
   - Nâng cấp `normalize_ids` rút gọn cả hậu tố `_Diem...` và `_Khoan...` về Khoản hoặc Điều có trong `known` (kể cả khác hoa/thường hậu tố chữ cái của Điều).
   - Cập nhật `_SPLIT_RE` dùng negative lookbehind cho các chữ viết tắt pháp lý / học hàm thông dụng (`Tp.`, `TP.`, `Đ.`, `ThS.`, `TS.`, `PGS.`, `GS.`, `Stt.`, `STT.`, `NĐ-CP.`), bảo toàn bất biến `"".join(sentences(text)) == text` và cấu trúc chẵn/lẻ.
   - Cập nhật `drop_citations` bảo toàn phần chữ thường nằm chung ngoặc vuông với mã xấu (ví dụ `[xem thêm, BLDS2015_Dieu999]` → `[xem thêm]`), và bổ sung căn chỉnh câu theo khung văn bản (`difflib.SequenceMatcher`) trong `lost_sentences` khi số câu lệch giữa bản nháp và bản hậu kiểm.

### 6.3. Lệnh Kiểm thử đã Chạy & Kết quả Thực tế
- `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_filters.py tests/test_retriever.py tests/test_agent_nodes.py tests/test_citations.py -q` → **`118 passed, 1 warning in 20.23s`**.
- `"C:\Users\hungm\miniconda3\Scripts\pytest.exe" tests/test_filters.py tests/test_retriever.py tests/test_agent_nodes.py tests/test_citations.py tests/test_nicegui_web.py -q` → **`136 passed, 1 warning in 23.71s`**.
- Kiểm thử hồi quy mở rộng (`tests/test_bm25.py tests/test_dense.py tests/test_index.py tests/test_agent_graph.py tests/test_agent_run.py tests/test_api.py tests/test_verify_attack.py tests/test_core.py -q`) → **`68 passed, 1 warning in 24.49s`**.

### 6.4. Phân tích Ảnh hưởng Hồi quy
- Các chữ ký hàm công khai (`is_valid_at`, `chroma_where`, `Retriever.get_article`, `citations.*`, `answer_markdown`) giữ tương thích ngược 100% nhờ tham số mới `today=None` là keyword-only có giá trị mặc định.
- Không sửa bất kỳ prompt nào trong `src/generation/prompts.py` và không đụng tới kết quả thực nghiệm trong `eval/results/` hay tập kiểm thử đóng băng.

### 6.5. Giới hạn Còn Tồn đọng
- `article_key()` trong `src/ingestion/legal_chunker.py` vẫn giữ `_CLAUSE_SUFFIX_RE = re.compile(r"_Khoan\w+$")` vì `legal_chunker.py` nằm ngoài `Allowed Scope` của `TASK-004`; các luồng trong `retriever.py` và `citations.py` đã chủ động cắt cả `_Diem[^\W_]+$` và `_Khoan[^\W_]+$` nên xử lý trọn vẹn cả trường hợp Điều đi thẳng tới Điểm (`..._Dieu5_DiemA`).
