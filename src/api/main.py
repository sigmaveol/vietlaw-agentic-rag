"""API hỏi đáp pháp luật (Phụ lục A.5 + Nền tảng v2 `/api/v2/*`):

- Tương thích 100% API v1: `POST /api/ask`, `GET /api/article/{law_id}/{article}`, `GET /health`.
- Phục vụ đồng thời đa luồng qua `BoundedSemaphore(max_concurrency)` (thay cho `threading.Lock()` toàn cục cũ)
  nhờ tầng `LLM` đã cách ly số đếm `trace` bằng `ContextVar` (`TASK-014`).
- Mở trọn bộ endpoint `/api/v2/*` (hỏi đáp có cache, SSE streaming, tìm kiếm đa nhãn, hồ sơ văn bản,
  đồ thị tri thức, phiên chat bền vững và đồng bộ dữ liệu pháp luật).
"""
from __future__ import annotations

from contextlib import asynccontextmanager
import logging
import threading
from typing import Any, Literal

import openai
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from src.agent.state import CONFIGS
from src.api.v2 import create_v2_router
from src.retrieval.retriever import IndexMismatchError, Retriever

log = logging.getLogger("vn_legal_qa.api")
MAX_QUESTION = 1000
# người dùng đang chờ trên giao diện: thà báo lỗi sớm còn hơn treo 3 phút; eval chạy nền vẫn thử lại 8 lần
API_LLM_MAX_RETRIES = 2
# Gemini quá tải đôi khi trả lời rất chậm thay vì báo 503: chặn mỗi lượt gọi ở 30 s để không giữ tài nguyên quá lâu
API_LLM_TIMEOUT = 30
DEFAULT_MAX_CONCURRENCY = 16
LLM_ERROR = "Dịch vụ mô hình ngôn ngữ đang quá tải hoặc tạm thời không khả dụng. Vui lòng thử lại sau ít phút."
INDEX_ERROR = "Chỉ mục dữ liệu chưa sẵn sàng hoặc lệch với dữ liệu. Liên hệ quản trị để nạp lại chỉ mục."


class AskRequest(BaseModel):
    """Thân request của POST /api/ask; khoảng trắng đầu cuối bị bỏ trước khi kiểm tra độ dài."""

    model_config = ConfigDict(str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=MAX_QUESTION)
    config: Literal[tuple(CONFIGS)] = "full"


def _load_real_agent():
    from src.agent.run import load_fast_agent
    from src.core.config import get_settings

    settings = get_settings()
    return load_fast_agent(
        max_retries=API_LLM_MAX_RETRIES,
        timeout=API_LLM_TIMEOUT,
        grade_skip_threshold=settings.grade_skip_threshold,
        enable_response_cache=False,
    )


def create_app(
    load=_load_real_agent,
    *,
    repo: Any | None = None,
    response_cache: Any | None = None,
    max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
):
    """Tạo app FastAPI hỗ trợ cả giao thức v1 (Phụ lục A.5) lẫn v2 (`/api/v2/*`).

    Args:
        load: hàm không tham số trả Agent; gọi một lần khi app khởi động hoặc ở lượt truy cập đầu tiên.
        repo: `LegalRepository` tùy chọn; nếu `None` sẽ khởi tạo lười theo `Settings.database_url` khi gọi `/api/v2/*`.
        response_cache: `VersionedResponseCache` tùy chọn; nếu `None` sẽ khởi tạo lười gắn với `repo`.
        max_concurrency: số lượng truy vấn suy luận chạy song song tối đa (mặc định 16).
    """
    state: dict[str, Any] = {}
    if repo is not None:
        state["repo"] = repo
    if response_cache is not None:
        state["cache"] = response_cache

    init_lock = threading.Lock()
    semaphore = threading.BoundedSemaphore(max(1, int(max_concurrency)))

    def _get_agent():
        """Trả về Agent đã nạp; khởi tạo lười an toàn nếu chạy qua ASGITransport không kích hoạt lifespan."""
        if "agent" not in state:
            with init_lock:
                if "agent" not in state:
                    state["agent"] = load()
        return state["agent"]

    def _get_repo():
        """Khởi tạo lười `LegalRepository` để các unit test v1 nhẹ không tốn chi phí mở CSDL khi không gọi v2."""
        if "repo" not in state:
            with init_lock:
                if "repo" not in state:
                    from src.core.config import get_settings
                    from src.storage.repositories import LegalRepository

                    settings = get_settings()
                    inst = LegalRepository.from_url(settings.database_url)
                    inst.seed_reference_data()
                    state["repo"] = inst
        return state["repo"]

    def _get_cache():
        if "cache" not in state:
            with init_lock:
                if "cache" not in state:
                    from src.core.config import get_settings
                    from src.services.cache_service import VersionedResponseCache

                    settings = get_settings()
                    state["cache"] = VersionedResponseCache(
                        db_path=settings.cache_dir / "response_cache.sqlite3",
                        repo=_get_repo(),
                    )
        return state["cache"]

    @asynccontextmanager
    async def lifespan(app):
        ag = _get_agent()
        retriever = getattr(getattr(ag, "deps", None), "retriever", None)
        rerank = getattr(retriever, "rerank", None)
        if hasattr(rerank, "_ensure_scorer"):
            rerank._ensure_scorer()
        if isinstance(retriever, Retriever):
            try:
                # Truy vấn mồi để nạp sẵn underthesea CRF, đồ thị HNSW ChromaDB và kernel GPU/CPU trước câu hỏi đầu tiên
                retriever.search("hợp đồng lao động thử việc", k=1)
                if callable(rerank):
                    rerank("thử việc", ["Thời gian thử việc không quá 60 ngày."])
            except Exception:
                log.debug("Bỏ qua lỗi warm-up truy xuất khi khởi động", exc_info=True)
        yield

    app = FastAPI(title="Hỏi đáp pháp luật Việt Nam", version="2.0.0", lifespan=lifespan)

    @app.exception_handler(IndexMismatchError)
    def index_error(request, exc):
        log.error("Lỗi chỉ mục khi xử lý %s", request.url.path, exc_info=exc)
        return JSONResponse(status_code=500, content={"detail": INDEX_ERROR})

    @app.post("/api/ask")
    def ask(req: AskRequest):
        """Trả lời một câu hỏi theo Phụ lục A.5; hỗ trợ đa luồng đồng thời an toàn."""
        try:
            agent = _get_agent()
            with semaphore:
                return agent.run(req.question, req.config)
        except openai.APIError:
            log.exception("LLM lỗi khi trả lời câu hỏi: %.100s", req.question)
            raise HTTPException(status_code=503, detail=LLM_ERROR)

    @app.get("/api/article/{law_id}/{article}")
    def article(law_id: str, article: str):
        """Toàn văn một Điều (chunk cấp Điều); 404 nếu không có."""
        found = _get_agent().deps.retriever.get_article(law_id, article)
        if found is None:
            raise HTTPException(status_code=404, detail=f"Không có {law_id} Điều {article}")
        return found

    @app.get("/health")
    def health():
        """Trạng thái dịch vụ và tên model LLM của tác tử."""
        return {"status": "ok", "model": _get_agent().deps.llm.model}

    app.include_router(
        create_v2_router(
            get_agent=_get_agent,
            get_repo=_get_repo,
            get_cache=_get_cache,
            semaphore=semaphore,
        )
    )
    return app


app = create_app()
