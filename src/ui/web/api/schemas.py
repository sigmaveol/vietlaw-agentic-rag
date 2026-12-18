"""Schema phản hồi của backend v1 (`/api/*`, Phụ lục A.5) & v2 (`/api/v2/*`).

Mọi trường mở rộng v2 đều có giá trị mặc định an toàn để tương thích ngược 100% với payload v1.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from src.ui.web.config import NO_BASIS


class _Base(BaseModel):
    model_config = ConfigDict(extra="ignore")


class HealthResponse(_Base):
    """GET /health."""

    status: str = "ok"
    model: str = ""


class CitationItem(_Base):
    """Một phần tử `citations` kèm đầy đủ 4 mốc thời gian, nhóm văn bản và quy chiếu VBQPPL gốc."""

    chunk_id: str
    document: str = ""
    article: str = ""
    clause: str | None = None
    content: str = ""
    # Siêu dữ liệu mở rộng v2
    doc_id: str | None = None
    official_number: str | None = None
    doc_group: str | None = None
    doc_type: str | None = None
    is_normative: bool = True
    issued_date: str | None = None
    effective_date: str | None = None
    expiry_date: str | None = None
    collected_at: str | None = None
    updated_at: str | None = None
    source_url: str | None = None
    validity_status: str | None = None
    normative_citations: list[dict[str, Any] | str] = Field(default_factory=list)


class ValidityNoticeItem(_Base):
    """Cảnh báo hiệu lực pháp lý của văn bản được trích dẫn tại thời điểm sự việc."""

    doc_id: str = ""
    title: str = ""
    status: str = ""
    is_normative: bool = True
    notice: str = ""
    amending_doc_ids: list[str] = Field(default_factory=list)
    replacing_doc_id: str | None = None


class RetrievedChunk(_Base):
    chunk_id: str
    score: float | None = None


class TraceStep(_Base):
    """Một bước trace (src/agent/graph.py: _traced)."""

    node: str
    output: dict[str, Any] = Field(default_factory=dict)
    ms: int = 0
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class AskResponse(_Base):
    """POST /api/ask và POST /api/v2/ask."""

    answer: str = ""
    refused: bool = False
    citations: list[CitationItem] = Field(default_factory=list)
    retrieved_chunks: list[RetrievedChunk] = Field(default_factory=list)
    trace: list[TraceStep] = Field(default_factory=list)
    validity_notices: list[ValidityNoticeItem] = Field(default_factory=list)
    cache_hit: bool = False
    latency_ms: float | None = None
    corpus_version: str | None = None
    token_usage: dict[str, int] = Field(default_factory=dict)

    def step(self, node: str) -> dict[str, Any]:
        """Output của bước đầu tiên tên `node`; {} nếu không có."""
        return next((s.output or {} for s in self.trace if s.node == node), {})

    @property
    def route_type(self) -> str | None:
        return self.step("route").get("route_type")

    @property
    def event_date(self) -> str | None:
        """Ngày sự việc do nút route trích ra (backend đã chuẩn hóa YYYY-MM-DD hoặc None)."""
        value = self.step("route").get("event_date")
        return str(value) if value else None

    @property
    def resolved_token_usage(self) -> tuple[int, int, int]:
        """Trả về `(input_tokens, output_tokens, total_tokens)` từ `token_usage` hoặc cộng lại từ `trace`."""
        in_tok = int((self.token_usage or {}).get("input_tokens") or 0)
        out_tok = int((self.token_usage or {}).get("output_tokens") or 0)
        if in_tok <= 0 and out_tok <= 0 and self.trace:
            in_tok = sum(max(0, s.input_tokens) for s in self.trace)
            out_tok = sum(max(0, s.output_tokens) for s in self.trace)
        total_tok = int((self.token_usage or {}).get("total_tokens") or (in_tok + out_tok))
        return in_tok, out_tok, total_tok

    @property
    def refuse_reason(self) -> str | None:
        return self.step("refuse").get("refuse_reason")

    @property
    def status(self) -> str:
        """answered | partial | refused — chỉ đọc cờ và nhãn backend đã gắn, không tự đánh giá."""
        if self.refused:
            return "refused"
        return "partial" if NO_BASIS in self.answer or not self.citations else "answered"

    @property
    def total_ms(self) -> int:
        return sum(max(0, s.ms) for s in self.trace)

    @property
    def total_llm_calls(self) -> int:
        return sum(max(0, s.llm_calls) for s in self.trace)


class ArticleResponse(_Base):
    """GET /api/article/{law_id}/{article}: một chunk cấp Điều."""

    chunk_id: str
    law_id: str | None = None
    document: str = ""
    number: str | None = None
    status: str | None = None
    effective_from: int | None = None
    effective_to: int | None = None
    article: str = ""
    article_title: str | None = None
    content: str = ""


class StreamEvent(_Base):
    """Một gói tin SSE từ `POST /api/v2/ask/stream`."""

    event: str
    data: dict[str, Any] = Field(default_factory=dict)


class SessionSummary(_Base):
    """Thông tin tóm tắt một phiên hội thoại lưu trên CSDL."""

    session_id: str
    title: str = "Phiên tư vấn mới"
    is_pinned: bool = False
    domain_filter: str | None = None
    event_date_default: str | None = None
    created_at: str = ""
    updated_at: str = ""


class SessionTurnItem(_Base):
    """Một lượt tin nhắn lưu bền vững trong phiên hội thoại."""

    turn_id: str
    turn_index: int = 0
    role: str = "user"
    content: str = ""
    event_date: str | None = None
    citations: list[CitationItem] = Field(default_factory=list)
    validity_notices: list[ValidityNoticeItem] = Field(default_factory=list)
    trace: dict[str, Any] = Field(default_factory=dict)
    latency_ms: float | None = None
    created_at: str = ""


class SessionDetail(SessionSummary):
    """Chi tiết phiên hội thoại kèm toàn bộ lịch sử lượt hỏi/đáp."""

    turns: list[SessionTurnItem] = Field(default_factory=list)


class DocumentItem(_Base):
    """Hồ sơ văn bản pháp luật từ `/api/v2/documents`."""

    doc_id: str
    official_number: str = ""
    title: str = ""
    doc_group: str = "VBQPPL"
    doc_type: str = "LAW"
    is_normative: bool = True
    authority_id: str | None = None
    signer_name: str | None = None
    issued_date: str | None = None
    effective_date: str | None = None
    expiry_date: str | None = None
    validity_status: str = "EFFECTIVE"
    pipeline_stage: str = "INDEXED"
    primary_source_url: str | None = None
    collected_at: str | None = None
    updated_at: str | None = None
    content_sha256: str = ""
    domains: list[dict[str, Any]] = Field(default_factory=list)
    topics: list[dict[str, Any]] = Field(default_factory=list)
    sources: list[dict[str, Any]] = Field(default_factory=list)
    validity_evaluation: dict[str, Any] = Field(default_factory=dict)


class LegalUnitItem(_Base):
    """Một nút đơn vị cấu trúc (`Phần -> Chương -> Mục -> Điều -> Khoản -> Điểm`)."""

    unit_id: str
    parent_id: str | None = None
    level: str = "ARTICLE"
    number: str = ""
    title: str | None = None
    text: str = ""
    order_index: int = 0
    effective_from: str | None = None
    effective_to: str | None = None
    validity_status: str = "EFFECTIVE"
    amended_by_doc_id: str | None = None


class DocumentVersionItem(_Base):
    """Một phiên bản lịch sử của văn bản pháp luật."""

    version_id: str
    version_label: str = "v1"
    valid_from: str | None = None
    valid_to: str | None = None
    validity_status: str = "EFFECTIVE"
    legal_regime: str | None = None
    amended_by_doc_id: str | None = None
    text_sha256: str = ""


class GraphNodeItem(_Base):
    id: str
    label: str = ""
    node_kind: str = "DOCUMENT"
    official_number: str = ""
    doc_group: str = "VBQPPL"
    doc_type: str = "LAW"
    is_normative: bool = True
    validity_status: str = "EFFECTIVE"
    issued_date: str | None = None
    effective_date: str | None = None
    expiry_date: str | None = None
    is_center: bool = False
    unit_level: str | None = None
    parent_doc_id: str | None = None
    primary_domain: str | None = None


class GraphEdgeItem(_Base):
    source: str
    target: str
    relation_type: str
    effective_date: str | None = None
    description: str | None = None
    confidence: float = 1.0


class DocumentGraphResponse(_Base):
    center_id: str
    depth: int = 1
    as_of_date: str | None = None
    node_count: int = 0
    edge_count: int = 0
    nodes: list[GraphNodeItem] = Field(default_factory=list)
    edges: list[GraphEdgeItem] = Field(default_factory=list)
    stats: dict[str, Any] = Field(default_factory=dict)
    source_meta: dict[str, Any] = Field(default_factory=dict)


class Neo4jStatusResponse(_Base):
    configured: bool = False
    driver_installed: bool = False
    uri: str | None = None
    database: str = "neo4j"


class TaxonomyResponse(_Base):
    domains: list[dict[str, Any]] = Field(default_factory=list)
    topics: list[dict[str, Any]] = Field(default_factory=list)
    authorities: list[dict[str, Any]] = Field(default_factory=list)


class SearchResponse(_Base):
    query: str
    count: int = 0
    results: list[CitationItem] = Field(default_factory=list)
