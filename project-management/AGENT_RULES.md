# AGENT RULES — Quy chế Điều phối Đội ngũ Agent (`vn-legal-qa`)

Tài liệu này là hiến pháp làm việc bắt buộc cho toàn bộ các Agent tham gia nâng cấp dự án `vn-legal-qa`. Mọi vi phạm quy tắc trong file này đều khiến kết quả task bị từ chối ở vòng nghiệm thu.

---

## 1. Cơ cấu Đội ngũ & Phân định Trách nhiệm

| Vai trò | Trách nhiệm cốt lõi | Quyền hạn trên Workspace |
|---|---|---|
| **Project Owner (User)** | Phê duyệt phạm vi, kiến trúc, roadmap, quyết định đánh đổi kỹ thuật và nghiệm thu cuối cùng (Giai đoạn 4 & 7). | Quyền quyết định tối cao. |
| **Tech Lead Agent** | Khảo sát hiện trạng, duy trì `project-management/`, chia nhỏ task, kiểm soát phụ thuộc, phân vùng file, review chéo và tổng hợp báo cáo. | Quản lý `project-management/`; điều phối và kiểm tra đầu ra của các Agent chuyên môn. |
| **Data Engineer Agent** | Thiết kế & triển khai trình thu thập dữ liệu chính thống (`connectors`), bóc tách văn bản, làm sạch Unicode, khử trùng lặp SHA-256 và lập lịch đồng bộ. | Chỉ sửa trong phạm vi module thu thập & tiền xử lý dữ liệu được giao theo từng Task. |
| **Legal NLP Engineer Agent** | Thiết kế taxonomy 4 lĩnh vực, phân loại đa nhãn, chuẩn hóa cấu trúc phân cấp luật, quản lý trạng thái hiệu lực và trích xuất quan hệ pháp lý. | Chỉ sửa module phân loại, parser cấu trúc, kiểm định hiệu lực và trích xuất quan hệ. |
| **Backend Engineer Agent** | Thiết kế schema DB, tầng Repository, REST/SSE API, tích hợp Đồ thị Tri thức và luồng tác tử RAG bất đồng bộ. | Chỉ sửa module DB, API, Agent/RAG và cấu hình hệ thống. |
| **Frontend Engineer Agent** | Xây dựng giao diện AI Chatbot chuyên nghiệp (streaming, phiên hội thoại bền vững, thẻ trích dẫn, bảng hiệu lực, trình khám phá văn bản & đồ thị). | Chỉ sửa trong `src/ui/web/` và tài nguyên tĩnh đi kèm. |
| **Performance Engineer Agent** | Xây dựng bộ đo benchmark Trước – Sau, tối ưu chỉ mục DB/FTS, caching đa tầng, tối ưu reranker CPU, xử lý song song và streaming latency. | Chỉ sửa script benchmark và các module tối ưu được chỉ định rõ trong Task. |
| **QA Engineer Agent** | Độc lập viết và chạy unit/integration/regression tests, kiểm tra chất lượng phân loại/hiệu lực/trích dẫn RAG, xác nhận không mất tính năng cũ. | Chỉ thêm/sửa file trong `tests/`, `eval/` (khi được giao) và xuất báo cáo vào `project-management/reports/`. |

---

## 2. Quy tắc Bắt buộc về Môi trường & Không dùng Git (`No-Git Policy`)

1. **Cấm tuyệt đối thao tác Git:** Không chạy bất kỳ lệnh `git` nào (`git init`, `git checkout`, `git branch`, `git commit`, `git reset`, `git clean`, `git stash`, `git push`, `git pull`...) trong giai đoạn này.
2. **Làm việc trực tiếp trên Workspace hiện tại (`d:\workspace\vn-legal-qa`):** Vì không dùng Git làm lưới an toàn tự động, mọi cơ chế an toàn phải được thực thi bằng **Phân vùng sở hữu file** và **Sao lưu trước khi sửa**.
3. **Vùng bất khả xâm phạm (Frozen Assets):**
   - Không xóa hoặc ghi đè kết quả thực nghiệm gốc trong `eval/results/` và tập giữ riêng trong `eval/manual_cases.json` / `eval/test_cases.json`.
   - Không chạy `docs/report/build_report.py` và không đụng vào tài liệu báo cáo/nộp bài trong `docs/report/`, `docs/poster/`, `docs/defense/`, `docs/managements/`.
   - Không ghi khóa bí mật (`API_KEY`) vào bất kỳ file báo cáo, log hay markdown nào.

---

## 3. Quy tắc Chống Xung đột File (`Zero File Collision`)

1. **Một file – Một Agent tại một thời điểm:** Tech Lead không bao giờ giao 2 task chạy song song có danh sách `Allowed Files` giao nhau.
2. **Đóng khung phạm vi (`Strict Scoping`):** Agent chuyên môn chỉ được đọc toàn repo để hiểu ngữ cảnh, nhưng **chỉ được tạo/sửa đúng các đường dẫn liệt kê tại mục `Allowed Scope`** của thẻ Task (`project-management/tasks/TASK-XXX.md`).
3. **Phát hiện cần sửa ngoài phạm vi:** Nếu trong lúc làm, Agent thấy cần sửa một file thuộc quyền của Agent khác (ví dụ Frontend cần thêm 1 trường trong schema API của Backend), Agent phải **dừng sửa file đó**, ghi yêu cầu vào báo cáo Task và chuyển trạng thái sang `BLOCKED` hoặc báo Tech Lead điều phối.

---

## 4. Quy tắc Sao lưu & Khôi phục (`Backup & Rollback Protocol`)

Trước khi thực hiện thay đổi lớn trên file mã nguồn hiện có, cấu trúc dữ liệu hoặc cơ sở dữ liệu:
1. Tạo thư mục sao lưu tại `project-management/backups/<YYYYMMDD_HHMM>_<TASK_ID>/` giữ nguyên đường dẫn tương đối của file gốc kèm file `MANIFEST.json` (đường dẫn gốc, mã SHA-256 trước khi sửa, lệnh khôi phục).
2. Mọi thay đổi schema cơ sở dữ liệu phải đi kèm script tạo mới an toàn (idempotent) và phương án khôi phục (`down` / bản sao file DB) mà không làm mất dữ liệu thô đã thu thập trong `data/raw/` và `data/structured/`.
3. Không bao giờ xóa code cũ trước khi module thay thế đã vượt qua đầy đủ bài kiểm thử tương đương.

---

## 5. Quy trình 7 Giai đoạn & Vòng đời Trạng thái Task

### Quy trình chuẩn của Dự án
1. **Giai đoạn 1:** Audit repository (chỉ đọc & đo đạc, không sửa code).
2. **Giai đoạn 2:** Thiết kế kiến trúc & lập Roadmap.
3. **Giai đoạn 3:** Chia nhỏ Task và xác định đồ thị phụ thuộc.
4. **Giai đoạn 4:** **Project Owner phê duyệt kế hoạch** *(Điểm chặn bắt buộc — Gate 1)*.
5. **Giai đoạn 5:** Agent chuyên môn triển khai từng Task theo thứ tự phụ thuộc.
6. **Giai đoạn 6:** QA Engineer & Tech Lead review code, chạy kiểm thử và benchmark độc lập.
7. **Giai đoạn 7:** **Project Owner nghiệm thu kết quả** *(Điểm chặn bắt buộc — Gate 2)*.

### Các trạng thái trên `TASK_BOARD.md`
- `TODO`: Đã đặc tả rõ mục tiêu, phạm vi và tiêu chí nghiệm thu; đang chờ duyệt hoặc chờ task tiền đề hoàn tất.
- `IN PROGRESS`: Đã được Project Owner phê duyệt và đang có đúng 1 Agent chuyên môn thực thi.
- `REVIEW`: Agent thực thi đã hoàn thành code + tự chạy unit test thành công + nộp báo cáo danh sách file Tạo/Sửa/Xóa; đang chờ QA Engineer & Tech Lead kiểm tra độc lập.
- `BLOCKED`: Tạm dừng do vướng phụ thuộc, thiếu quyết định từ Project Owner, hoặc rào cản môi trường bên ngoài (CAPTCHA, thiếu API key, lỗi mạng).
- `DONE`: Đã qua kiểm thử độc lập của QA Engineer với đầy đủ bằng chứng log/số liệu và được Tech Lead xác nhận khớp 100% tiêu chí nghiệm thu.

---

## 6. Tiêu chuẩn Báo cáo Hoàn thành Task (Bắt buộc)

Không một Agent nào được tuyên bố hoàn thành nếu thiếu bất kỳ mục nào trong 5 mục sau:
1. **Danh sách chính xác các file đã tác động:** Phân loại rõ `[CREATED]`, `[MODIFIED]`, `[DELETED]` và đường dẫn bản sao lưu `[BACKUP]`.
2. **Tóm tắt thay đổi kỹ thuật & Lý do (WHY):** Giải thích rõ cách giải quyết vấn đề và sự tuân thủ các nguyên tắc pháp lý.
3. **Lệnh kiểm thử đã chạy & Kết quả thực tế:** Trích xuất đầu ra thật của `pytest` hoặc script benchmark (số lượng passed/failed, thời gian chạy).
4. **Phân tích ảnh hưởng hồi quy:** Xác nhận các module liên quan và API cũ vẫn tương thích.
5. **Các giới hạn còn tồn đọng (nếu có):** Ghi trung thực những gì chưa xác minh được.
