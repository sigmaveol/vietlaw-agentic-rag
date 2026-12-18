# Hướng dẫn Quản lý Báo cáo Kỹ thuật (`project-management/reports/`)

Thư mục này lưu trữ toàn bộ bằng chứng kiểm toán, đo lường hiệu năng và nghiệm thu độc lập trong quá trình nâng cấp `vn-legal-qa`.

## Quy ước Đặt tên & Phân loại Báo cáo

1. **Báo cáo Khảo sát & Kiểm toán Hiện trạng (`PHASE1_AUDIT_REPORT.md`):**
   - Ghi nhận hiện trạng kiến trúc, khoảng cách tính năng, lỗi thiết kế và nợ kỹ thuật được xác minh trực tiếp từ mã nguồn.
2. **Báo cáo Benchmark Hiệu năng (`PERF_BENCHMARK_<YYYYMMDD>_<GIAI_DOAN>.md`):**
   - Bắt buộc ghi rõ cấu hình phần cứng (CPU, RAM, OS), kích thước dữ liệu (số văn bản, số điều/khoản), chế độ cache (Cold vs Warm) và bảng phân vị `p50`, `p90`, `p99`, `TTFT`, `Throughput (RPS)` Trước – Sau tối ưu.
   - Tuyệt đối không kết luận hệ số tăng tốc nếu hai phép đo khác điều kiện dữ liệu hoặc phần cứng.
3. **Báo cáo Kiểm thử & Nghiệm thu QA (`QA_REPORT_<TASK_ID_OR_MILESTONE>.md`):**
   - Do **QA Engineer Agent** lập độc lập sau khi kiểm tra code, chạy `pytest`, kiểm định độ chính xác phân loại đa nhãn, trạng thái hiệu lực và chất lượng trích dẫn RAG.

## Nguyên tắc Minh bạch
- Luôn tách biệt rõ thông tin **`[ĐÃ XÁC MINH]`** (có đường dẫn file, dòng code, log chạy thật) và thông tin **`[GIẢ THUYẾT / CHỜ ĐO ĐẠC]`**.
- Không sao chép khóa bí mật (`API_KEY`) vào bất kỳ báo cáo nào.
