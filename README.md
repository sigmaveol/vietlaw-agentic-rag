# VietLaw Agentic-RAG

![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/Agent-LangGraph-1C3C3C)
![NiceGUI](https://img.shields.io/badge/UI-NiceGUI-5898D4)

**Hệ thống hỏi đáp pháp luật Việt Nam dựa trên Agentic-RAG**, tập trung truy xuất đúng căn cứ theo thời điểm sự việc và kiểm chứng trích dẫn trước khi trả lời. Dự án gồm pipeline dữ liệu pháp luật, tìm kiếm lai, tác tử hỏi đáp, API và giao diện web.

> **Lưu ý:** Nội dung do hệ thống cung cấp chỉ có tính tham khảo, không thay thế tư vấn pháp lý. Hãy đối chiếu văn bản gốc và tình trạng hiệu lực tại nguồn chính thức trước khi áp dụng.

### Giao diện

![Giao diện hỏi đáp VietLaw AI](docs/demo/chat-assistant.png)

Ảnh minh họa giao diện hỏi đáp trên bộ luật nghiên cứu ban đầu; số Điều/Khoản trong ảnh không phải quy mô của CSDL pháp luật hiện tại.

Ví dụ câu hỏi gợi ý: **“Bên mua trả tiền chậm có phải trả lãi không?”**. Hệ thống đối chiếu căn cứ tại Điều 357 Bộ luật Dân sự 2015 và hiển thị trích dẫn theo Khoản.

### Kiến trúc tổng quan

![Sơ đồ kiến trúc VietLaw Agentic-RAG](docs/demo/architecture.svg)

## Tính năng

- **Hỏi đáp có căn cứ:** LangGraph điều phối định tuyến câu hỏi, tra cứu Điều luật hoặc truy xuất bằng chứng, đánh giá độ đủ căn cứ, sinh câu trả lời và kiểm chứng trích dẫn.
- **Hiệu lực theo thời điểm:** lọc văn bản theo khoảng `effective_date ≤ ngày sự việc < expiry_date`; văn bản chưa xác định ngày hết hiệu lực được xem là còn mở ở đầu cuối.
- **Tìm kiếm lai:** BM25/FTS5 và tìm kiếm dense bằng BGE-M3, hợp nhất thứ hạng bằng RRF, sau đó xếp hạng lại bằng reranker.
- **Dữ liệu có cấu trúc:** bóc tách HTML, DOCX, PDF và JSON; chuẩn hóa, phân loại, phân tích cấu trúc Điều/Khoản, kiểm định và lưu phiên bản.
- **Đồ thị tri thức pháp luật:** biểu diễn quan hệ giữa văn bản và điều khoản, hỗ trợ mở rộng bằng chứng và khám phá kho văn bản.
- **API và giao diện:** FastAPI cung cấp REST/SSE; NiceGUI cung cấp trợ lý hỏi đáp, kho văn bản và trang đồ thị.
- **Đánh giá có thể lặp lại:** các kịch bản RQ1–RQ4 đo truy xuất, phân đoạn, cấu hình tác tử và xử lý hiệu lực theo thời gian.

## Dữ liệu

CSDL pháp luật hiện tại trong workspace, đo từ snapshot `data/legal_platform.db` ngày **18/12/2026**, có:

| Thống kê | Số lượng |
|---|---:|
| Văn bản | 183 |
| Phiên bản văn bản | 187 |
| Chunk | 77.571 |
| Đơn vị cấu trúc pháp lý | 107.236 |

Trong 183 văn bản, CSDL ghi nhận 154 VBQPPL, 19 văn bản hệ thống hóa/pháp điển, 8 văn bản hành chính và 2 văn bản hợp nhất. Số liệu CSDL thay đổi khi đồng bộ thêm dữ liệu. Đơn vị cấu trúc gồm nhiều cấp như Chương, Điều, Khoản và Điểm.

Tệp CSDL runtime không được đẩy lên repository; các con số trên mô tả snapshot phát triển tại thời điểm ghi nhận, không bảo đảm có sẵn nguyên trạng sau khi clone.

Các kịch bản truy xuất và đánh giá ban đầu dùng bốn bộ luật cốt lõi: Bộ luật Dân sự 2015, Bộ luật Lao động 2019, Luật Doanh nghiệp 2020 và Luật Thương mại 2005. Bộ luật Lao động 2012 được giữ riêng để đối chiếu tình huống lịch sử, không tính là bộ luật cốt lõi. Các tệp `data/processed/` của bộ dữ liệu nghiên cứu này có **1.693 chunk cấp Điều**, **4.853 chunk cấp Khoản** và **1.679 chunk fixed-size**; đây không phải tổng số liệu của CSDL hiện tại.

Đây vẫn là dữ liệu nghiên cứu, chưa phải cơ sở dữ liệu pháp luật đầy đủ hoặc bản hợp nhất mọi sửa đổi. Cần kiểm tra nguồn gốc, ngày hiệu lực và quan hệ sửa đổi tại nguồn chính thức trước khi áp dụng.

## Kiến trúc

```text
Nguồn văn bản
    ↓
Bóc tách → Chuẩn hóa → Phân loại → Phân tích cấu trúc → Kiểm định
    ↓
CSDL văn bản, phiên bản, Điều/Khoản và quan hệ pháp lý
    ↓
FTS5/BM25 + Dense (BGE-M3) → RRF → Reranker → Lọc hiệu lực
    ↓
Route / Tra cứu / Grade / Generate / Verify
    ↓
FastAPI (REST/SSE) → NiceGUI
```

Các thành phần chính:

- **Lưu trữ:** SQLAlchemy với SQLite mặc định; có thể cấu hình các dialect cơ sở dữ liệu được SQLAlchemy hỗ trợ. ChromaDB lưu vector; FTS5 cung cấp chỉ mục từ khóa bền vững.
- **Embedding:** BGE-M3 chạy cục bộ theo mặc định. Có thể cấu hình embedding OpenAI-compatible bằng biến `EMBED_MODEL` và thông tin xác thực tương ứng.
- **LLM:** tác tử và bộ chấm dùng cấu hình nhà cung cấp riêng trong `.env`; giá trị mẫu nằm trong `.env.example`.
- **Đồng bộ nguồn:** connector có cho VBPL, Công báo, Pháp điển và file cục bộ. Connector HTTP tôn trọng `robots.txt`, giãn cách yêu cầu và dừng khi gặp CAPTCHA/anti-bot.

## Bắt đầu nhanh

### 1. Yêu cầu

- Python **3.11 trở lên**; Docker Compose là tùy chọn.
- Kết nối Internet ở lần đầu tải thư viện/mô hình.
- Khóa LLM để dùng chế độ hỏi đáp sinh câu trả lời. Tra cứu, kiểm thử ngoại tuyến và một số dữ liệu dự phòng có thể chạy không cần khóa.

### 2. Cài đặt môi trường

PowerShell trên Windows:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip

# Cài PyTorch CPU trước để tránh tải bản CUDA lớn nếu không dùng GPU
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements.txt

Copy-Item .env.example .env
```

Mở `.env`, điền `LLM_API_KEY` cho tác tử. `JUDGE_API_KEY` chỉ cần khi chạy bộ chấm LLM; Neo4j là tùy chọn. Không commit `.env` hoặc đưa khóa vào log.

### 3. Chuẩn bị chỉ mục

Nếu cần tái tạo dữ liệu phân đoạn và chỉ mục:

```powershell
python -m src.ingestion.legal_chunker
python -m src.ingestion.index --variant clause_header --rebuild
```

Lệnh nạp chỉ mục cần corpus trong `data/processed/`. BGE-M3 và reranker có thể tải mô hình về máy trong lần chạy đầu.

### 4. Chạy ứng dụng

Mở hai terminal tại thư mục gốc dự án.

Terminal 1 — API:

```powershell
uvicorn src.api.main:app --host 127.0.0.1 --port 8000
```

Terminal 2 — giao diện:

```powershell
python -m src.ui.web.main
```

- Giao diện: <http://127.0.0.1:8080>
- API health: <http://127.0.0.1:8000/health>
- Tài liệu API: <http://127.0.0.1:8000/docs>
- Trang kho văn bản và đồ thị: <http://127.0.0.1:8080/explorer> và <http://127.0.0.1:8080/graph>

### Chạy bằng Docker Compose

Tạo `.env`, chuẩn bị `chroma_db/` đã nạp chỉ mục, sau đó chạy:

```powershell
docker compose up --build
```

Compose chỉ bind cổng trên máy cục bộ (`127.0.0.1`). Lần build/chạy đầu có thể tải mô hình lớn; không đưa `.env`, cache hoặc `chroma_db/` vào image hay repository.

## API

| Phương thức | Endpoint | Mô tả |
|---|---|---|
| `GET` | `/health` | Kiểm tra trạng thái API và model |
| `POST` | `/api/ask` | Hỏi đáp đồng bộ |
| `GET` | `/api/article/{law_id}/{article}` | Tra cứu toàn văn Điều luật |
| `POST` | `/api/v2/ask/stream` | Hỏi đáp dạng Server-Sent Events |
| `GET` | `/docs` | Swagger UI |

API còn có các endpoint bổ sung cho tìm kiếm, hồ sơ văn bản, đồ thị tri thức, phiên hội thoại và đồng bộ dữ liệu. Xem chi tiết tại Swagger UI khi API đang chạy.

## Nạp tài liệu và đánh giá

Để nạp tài liệu từ một thư mục cục bộ:

```powershell
New-Item -ItemType Directory -Force data\sync_inbox
# Đặt các tài liệu cần nạp vào thư mục trên
python -m src.data_platform.scheduler --once --local-dir data/sync_inbox
```

Connector file hỗ trợ HTML, DOCX, PDF, Markdown, TXT và JSON. Có thể đặt file metadata cạnh tài liệu với hậu tố `.meta.json`.

Chạy kiểm thử:

```powershell
pytest -q
```

Một số lệnh đánh giá:

```powershell
# RQ1/RQ2: truy xuất và phân đoạn
python -m eval.evaluate --rq rq1
python -m eval.evaluate --rq rq2

# RQ3: cấu hình tác tử
python -m eval.agent_eval run --rq rq3 --configs full
python -m eval.agent_eval judge --rq rq3
python -m eval.agent_eval report --rq rq3 --common --ci --out eval/results/rq3-report.md

# RQ4: ba chính sách hiệu lực event/current/any
python -m eval.agent_eval run --rq rq4
python -m eval.agent_eval judge --rq rq4
python -m eval.agent_eval report --rq rq4 --common --ci --out eval/results/rq4-report.md
```

RQ3/RQ4 có thể gọi dịch vụ LLM và tiêu thụ hạn mức API. Xem hướng dẫn tham số trong `eval/agent_eval.py`; kết quả và báo cáo đã lưu nằm trong `eval/results/`.

## Cấu trúc dự án

```text
src/
├── agent/          # Đồ thị tác tử và các bước xử lý câu hỏi
├── api/            # FastAPI REST/SSE và schema
├── core/           # Cấu hình, lỗi, logging, backup
├── data_platform/  # Connector, trích xuất, pipeline và lập lịch đồng bộ
├── domain/         # Enum, taxonomy lĩnh vực và chủ đề
├── generation/     # LLM và sinh câu trả lời
├── ingestion/      # Chunk văn bản và nạp vector index
├── nlp/            # Phân loại, quan hệ và động cơ hiệu lực
├── retrieval/      # BM25, dense, hybrid, filter và reranker
├── services/       # Cache và đồ thị tri thức
├── storage/        # ORM, repository và migration
└── ui/web/         # Giao diện NiceGUI
data/               # Corpus thô và dữ liệu đã xử lý
eval/               # Kịch bản, runner, metric và kết quả đánh giá
tests/              # Kiểm thử tự động
project-management/ # Đề bài, kiến trúc, roadmap và theo dõi công việc
```

## Ghi chú sử dụng

- Khi hỏi về sự việc trong quá khứ, cung cấp rõ ngày/thời điểm để hệ thống chọn căn cứ phù hợp.
- Luật có thể được sửa đổi, thay thế hoặc bãi bỏ sau khi corpus được cập nhật; kết quả không thay thế việc xác minh tại cơ sở dữ liệu chính thức.
- Không mở API ra mạng công cộng nếu chưa bổ sung xác thực, giới hạn truy cập và cơ chế bảo vệ khóa LLM.
- Chỉ mục ChromaDB và cache là dữ liệu sinh tại máy, không được commit.
