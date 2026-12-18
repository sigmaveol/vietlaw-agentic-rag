"""Lược đồ dữ liệu Pydantic v2 cho nhóm API `/api/v2/*` (`TASK-015`, nâng cấp `TASK-019` & `TASK-020`)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from src.agent.state import CONFIGS, DATE_POLICIES, MODES

MAX_QUESTION_LEN = 1000


class AskV2Request(BaseModel):
    """Yêu cầu hỏi đáp pháp luật v2 (hỗ trợ lọc hiệu lực, bộ nhớ đệm phiên bản và lưu phiên hội thoại)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    question: str = Field(min_length=1, max_length=MAX_QUESTION_LEN)
    config: Literal[tuple(CONFIGS)] = "full"
    date_policy: Literal[DATE_POLICIES] = "event"
    mode: Literal[MODES] = "consulting"  # tư vấn chuyên sâu là mặc định của giao diện; "benchmark" = trả lời ngắn như khi đánh giá
    event_date: str | None = None
    domain_filter: str | None = None
    session_id: str | None = None
    use_cache: bool = True


class SessionCreateRequest(BaseModel):
    """Yêu cầu khởi tạo phiên hội thoại bền vững trên CSDL."""

    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(default="Phiên tư vấn mới", min_length=1, max_length=200)
    domain_filter: str | None = None
    event_date_default: str | None = None


class SessionPatchRequest(BaseModel):
    """Yêu cầu đổi tên hoặc ghim/bỏ ghim phiên hội thoại."""

    model_config = ConfigDict(str_strip_whitespace=True)

    title: str | None = Field(default=None, min_length=1, max_length=200)
    is_pinned: bool | None = None


class AdminSyncRequest(BaseModel):
    """Yêu cầu kích hoạt đồng bộ dữ liệu pháp luật (cục bộ hoặc tự động khám phá & sàng lọc đa nguồn)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    local_dir: str | None = None
    connector: str = "local_files"
    auto_discover: bool = False
    sources: list[str] | None = None
    max_per_source: int = Field(default=5, ge=1, le=50)
    max_discover: int = Field(default=40, ge=1, le=200)
    discovery_dir: str = "data/discovery"


class GraphImportRequest(BaseModel):
    """Yêu cầu nhập và kiểm định tệp JSON Đồ thị Tri thức (`GRAPH_JSON_VERSION = 1`)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    payload: dict[str, Any] | str


class Neo4jSyncRequest(BaseModel):
    """Yêu cầu đồng bộ Đồ thị Tri thức (Tổng quan toàn kho, một văn bản hoặc JSON đã nhập) lên Neo4j."""

    model_config = ConfigDict(str_strip_whitespace=True)

    doc_id: str | None = None
    depth: int = Field(default=2, ge=1, le=4)
    include_domains: bool = True
    include_hierarchy: bool = False
    as_of_date: str | None = None
    graph_payload: dict[str, Any] | None = None
