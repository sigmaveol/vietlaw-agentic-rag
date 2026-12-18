"""Điểm vào giao diện NiceGUI v2.0 (`/` Trợ lý Hỏi đáp AI, `/explorer` Kho Văn bản & `/graph` Đồ thị Tri thức Tổng quan).

Chạy (từ thư mục gốc dự án):
    uvicorn src.api.main:app --port 8000              # terminal 1: backend
    python -m src.ui.web.main                         # terminal 2: giao diện, mở http://127.0.0.1:8080
Biến môi trường: API_URL (mặc định http://localhost:8000), FRONTEND_HOST, FRONTEND_PORT, API_TIMEOUT,
UI_LOCAL_FALLBACK (đặt 0 để tắt dữ liệu dự phòng khi không nối được API; docker-compose.yml đặt sẵn).
"""
import os

from nicegui import ui

from src.ui.web.api.client import LegalQAApiClient
from src.ui.web.config import FRONTEND_HOST, FRONTEND_PORT
from src.ui.web.pages.chat import chat_page
from src.ui.web.pages.explorer import explorer_page


def _make_api_client() -> LegalQAApiClient:
    return LegalQAApiClient(enable_local_fallback=os.environ.get("UI_LOCAL_FALLBACK", "1") != "0")


@ui.page("/")
async def index() -> None:
    await chat_page(_make_api_client())


@ui.page("/explorer")
async def explorer(doc: str | None = None, mode: str | None = None) -> None:
    await explorer_page(_make_api_client(), initial_doc_id=doc, initial_mode=mode)


@ui.page("/graph")
async def global_graph() -> None:
    await explorer_page(_make_api_client(), initial_mode="overview")


def main() -> None:
    ui.run(
        title="Hỏi đáp pháp luật Việt Nam",
        host=FRONTEND_HOST,
        port=FRONTEND_PORT,
        reload=False,
        show=False,
        favicon="⚖️",
        language="vi",
    )


if __name__ in {"__main__", "__mp_main__"}:
    main()
