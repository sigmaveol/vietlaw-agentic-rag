"""Lược đồ ORM SQLAlchemy 2.0 cho Nền tảng Dữ liệu & Đồ thị Tri thức Pháp luật `vn-legal-qa`.

Thiết kế tuân thủ 4 nguyên tắc bất biến từ `PROJECT_BRIEF.md`:
1. Phân tách 4 mốc thời gian độc lập: `issued_date`, `effective_date`, `expiry_date`,
   `collected_at`/`updated_at`.
2. Phân biệt tính quy phạm (`doc_group`, `is_normative`) ngay ở cấp bảng `documents` để bảo đảm
   Văn bản hợp nhất (`VAN_BAN_HOP_NHAT`) không bao giờ bị đồng nhất với VBQPPL gốc.
3. Quản lý hiệu lực và lịch sử phiên bản ở cả cấp Văn bản (`document_versions`) lẫn cấp
   Đơn vị pháp lý (`legal_units`: Phần/Chương/Mục/Tiểu mục/Điều/Khoản/Điểm).
4. Sử dụng kiểu dữ liệu chuẩn SQLAlchemy 2.0 (`Mapped`, `mapped_column`, `JSON`, `String`,
   `Text`, `Boolean`, `Integer`, `Float`) tương thích 100% giữa SQLite WAL và PostgreSQL.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.domain.enums import (
    DocumentGroup,
    DocumentType,
    PipelineStage,
    ValidityStatus,
)
from src.storage.database import Base


class AuthorityModel(Base):
    """Danh mục cơ quan/chủ thể nhà nước kèm thẩm quyền ban hành VBQPPL."""

    __tablename__ = "authorities"

    authority_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name_vi: Mapped[str] = mapped_column(String(255), nullable=False)
    short_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    level: Mapped[str] = mapped_column(String(32), nullable=False, default="CENTRAL")
    can_issue_normative: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    description_vi: Mapped[str | None] = mapped_column(Text, nullable=True)


class LegalDomainModel(Base):
    """Danh mục 4 lĩnh vực pháp luật cốt lõi (`CIVIL_LAW`, `LABOR_LAW`, `COMMERCIAL_LAW`, `ENTERPRISE_LAW`)."""

    __tablename__ = "legal_domains"

    domain_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    v1_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    name_vi: Mapped[str] = mapped_column(String(255), nullable=False)
    description_vi: Mapped[str | None] = mapped_column(Text, nullable=True)
    keywords_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)


class LegalTopicModel(Base):
    """Danh mục 47 chủ đề pháp lý chuẩn thuộc 4 lĩnh vực phục vụ phân loại đa nhãn."""

    __tablename__ = "legal_topics"

    topic_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    domain_code: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("legal_domains.domain_code", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name_vi: Mapped[str] = mapped_column(String(255), nullable=False)
    description_vi: Mapped[str | None] = mapped_column(Text, nullable=True)
    keywords_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)


class DocumentModel(Base):
    """Hồ sơ văn bản pháp luật trung tâm với đầy đủ 4 mốc thời gian và trạng thái kiểm định."""

    __tablename__ = "documents"
    __table_args__ = (
        Index("ix_documents_validity_dates", "validity_status", "effective_date", "expiry_date"),
        Index("ix_documents_group_type", "doc_group", "doc_type"),
    )

    doc_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    official_number: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    doc_group: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=DocumentGroup.VBQPPL.value,
        index=True,
    )
    doc_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=DocumentType.LAW.value,
        index=True,
    )
    is_normative: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    authority_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("authorities.authority_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    signer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Bốn mốc thời gian độc lập: ban hành / hiệu lực / hết hiệu lực / thu thập & cập nhật
    issued_date: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    effective_date: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    expiry_date: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)

    validity_status: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=ValidityStatus.UNKNOWN.value,
        index=True,
    )
    pipeline_stage: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=PipelineStage.RAW.value,
        index=True,
    )
    primary_source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    collected_at: Mapped[str] = mapped_column(String(32), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(32), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    extra_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class DocumentSourceModel(Base):
    """Lưu vết xuất xứ thu thập (`provenance`) và đường dẫn lưu trữ bản thô bất biến."""

    __tablename__ = "document_sources"
    __table_args__ = (
        UniqueConstraint("doc_id", "source_url", "raw_sha256", name="uq_doc_source_sha"),
    )

    source_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    doc_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("documents.doc_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    source_portal: Mapped[str] = mapped_column(String(128), nullable=False, default="vbpl.vn", index=True)
    published_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    collected_at: Mapped[str] = mapped_column(String(32), nullable=False)
    raw_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    raw_archive_path: Mapped[str | None] = mapped_column(Text, nullable=True)


class DocumentVersionModel(Base):
    """Lịch sử phiên bản hiệu lực của văn bản qua các lần sửa đổi, bổ sung, thay thế."""

    __tablename__ = "document_versions"
    __table_args__ = (
        Index("ix_doc_versions_doc_dates", "doc_id", "valid_from", "valid_to"),
    )

    version_id: Mapped[str] = mapped_column(String(160), primary_key=True)
    doc_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("documents.doc_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version_label: Mapped[str] = mapped_column(String(128), nullable=False, default="v1")
    valid_from: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    valid_to: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    validity_status: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=ValidityStatus.UNKNOWN.value,
        index=True,
    )
    legal_regime: Mapped[str | None] = mapped_column(String(255), nullable=True)
    text_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    amended_by_doc_id: Mapped[str | None] = mapped_column(
        String(128),
        ForeignKey("documents.doc_id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)


class DocumentDomainModel(Base):
    """Bảng liên kết đa nhãn giữa văn bản và 4 lĩnh vực pháp luật kèm độ tin cậy."""

    __tablename__ = "document_domains"

    doc_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("documents.doc_id", ondelete="CASCADE"),
        primary_key=True,
    )
    domain_code: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("legal_domains.domain_code", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class DocumentTopicModel(Base):
    """Bảng liên kết đa nhãn giữa văn bản và 47 chủ đề pháp lý kèm độ tin cậy."""

    __tablename__ = "document_topics"

    doc_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("documents.doc_id", ondelete="CASCADE"),
        primary_key=True,
    )
    topic_code: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("legal_topics.topic_code", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)


class LegalUnitModel(Base):
    """Cây đơn vị cấu trúc pháp lý (`Phần -> Chương -> Mục -> Tiểu mục -> Điều -> Khoản -> Điểm`)."""

    __tablename__ = "legal_units"
    __table_args__ = (
        Index("ix_legal_units_doc_level_num", "doc_id", "level", "number"),
        Index("ix_legal_units_doc_order", "doc_id", "order_index"),
    )

    unit_id: Mapped[str] = mapped_column(String(192), primary_key=True)
    doc_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("documents.doc_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version_id: Mapped[str | None] = mapped_column(
        String(160),
        ForeignKey("document_versions.version_id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    parent_id: Mapped[str | None] = mapped_column(
        String(192),
        ForeignKey("legal_units.unit_id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    level: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    number: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    order_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)
    effective_from: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    effective_to: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    validity_status: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=ValidityStatus.EFFECTIVE.value,
        index=True,
    )
    amended_by_doc_id: Mapped[str | None] = mapped_column(
        String(128),
        ForeignKey("documents.doc_id", ondelete="SET NULL"),
        nullable=True,
    )
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)


class ChunkModel(Base):
    """Đơn vị phân đoạn phục vụ truy xuất lai (FTS/BM25 + Vector), neo chặt vào `legal_units`."""

    __tablename__ = "chunks"
    __table_args__ = (
        Index("ix_chunks_variant_dates", "chunk_variant", "effective_date", "expiry_date"),
        Index("ix_chunks_doc_variant", "doc_id", "chunk_variant"),
    )

    chunk_id: Mapped[str] = mapped_column(String(192), primary_key=True)
    doc_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("documents.doc_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    version_id: Mapped[str | None] = mapped_column(
        String(160),
        ForeignKey("document_versions.version_id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    unit_id: Mapped[str | None] = mapped_column(
        String(192),
        ForeignKey("legal_units.unit_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    chunk_variant: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="clause_header",
        index=True,
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    contextualized_content: Mapped[str] = mapped_column(Text, nullable=False)
    chapter_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    section_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    article_label: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    article_title: Mapped[str | None] = mapped_column(Text, nullable=True)
    clause_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    point_label: Mapped[str | None] = mapped_column(String(64), nullable=True)

    official_number: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    issued_date: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    effective_date: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    expiry_date: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    validity_status: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=ValidityStatus.EFFECTIVE.value,
        index=True,
    )
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    collected_at: Mapped[str] = mapped_column(String(32), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(32), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)


class DocumentRelationModel(Base):
    """Cạnh quan hệ pháp lý có hướng ở cấp Văn bản trong Đồ thị Tri thức Pháp luật."""

    __tablename__ = "document_relations"
    __table_args__ = (
        UniqueConstraint(
            "source_doc_id",
            "target_doc_id",
            "relation_type",
            name="uq_document_relation_edge",
        ),
    )

    relation_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_doc_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("documents.doc_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_doc_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("documents.doc_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    relation_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    effective_date: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    end_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)


class ProvisionRelationModel(Base):
    """Cạnh quan hệ pháp lý có hướng ở cấp Điều/Khoản/Điểm trong Đồ thị Tri thức Pháp luật."""

    __tablename__ = "legal_provisions_relations"
    __table_args__ = (
        UniqueConstraint(
            "source_unit_id",
            "target_unit_id",
            "relation_type",
            name="uq_provision_relation_edge",
        ),
    )

    relation_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_unit_id: Mapped[str] = mapped_column(
        String(192),
        ForeignKey("legal_units.unit_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_unit_id: Mapped[str] = mapped_column(
        String(192),
        ForeignKey("legal_units.unit_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    relation_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    effective_date: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    end_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False)


class LegalConceptModel(Base):
    """Khái niệm/thuật ngữ pháp lý chuẩn được định nghĩa hoặc giải thích từ ngữ trong luật."""

    __tablename__ = "legal_concepts"

    concept_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    name_vi: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    domain_code: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("legal_domains.domain_code", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    definition_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    defining_unit_id: Mapped[str | None] = mapped_column(
        String(192),
        ForeignKey("legal_units.unit_id", ondelete="SET NULL"),
        nullable=True,
    )
    aliases_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)


class LegalUnitConceptModel(Base):
    """Bảng liên kết giữa đơn vị điều khoản và khái niệm pháp lý trong Đồ thị Tri thức."""

    __tablename__ = "legal_unit_concepts"

    unit_id: Mapped[str] = mapped_column(
        String(192),
        ForeignKey("legal_units.unit_id", ondelete="CASCADE"),
        primary_key=True,
    )
    concept_id: Mapped[str] = mapped_column(
        String(128),
        ForeignKey("legal_concepts.concept_id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    weight: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)


class SyncJobModel(Base):
    """Nhật ký các phiên đồng bộ và cập nhật dữ liệu tự động từ các cổng pháp luật chính thống."""

    __tablename__ = "sync_jobs"

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    connector_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    started_at: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    finished_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    scanned_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    inserted_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class ChatSessionModel(Base):
    """Phiên hội thoại tư vấn pháp luật bền vững trên cơ sở dữ liệu (thay thế RAM ở v1)."""

    __tablename__ = "chat_sessions"

    session_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="Phiên tư vấn mới")
    is_pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    domain_filter: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_date_default: Mapped[str | None] = mapped_column(String(10), nullable=True)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    updated_at: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class ChatTurnModel(Base):
    """Lượt hỏi đáp chi tiết trong một phiên hội thoại kèm danh sách trích dẫn và cảnh báo hiệu lực."""

    __tablename__ = "chat_turns"
    __table_args__ = (
        Index("ix_chat_turns_session_order", "session_id", "turn_index"),
    )

    turn_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("chat_sessions.session_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    turn_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    event_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    citations_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    validity_notices_json: Mapped[list[Any]] = mapped_column(JSON, nullable=False, default=list)
    trace_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[str] = mapped_column(String(32), nullable=False, index=True)


class PlatformMetaModel(Base):
    """Siêu dữ liệu trạng thái toàn nền tảng (ví dụ `corpus_version_hash` cho cache đa tầng)."""

    __tablename__ = "platform_meta"

    meta_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    meta_value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(String(32), nullable=False)


__all__ = [
    "AuthorityModel",
    "Base",
    "ChatSessionModel",
    "ChatTurnModel",
    "ChunkModel",
    "DocumentDomainModel",
    "DocumentModel",
    "DocumentRelationModel",
    "DocumentSourceModel",
    "DocumentTopicModel",
    "DocumentVersionModel",
    "LegalConceptModel",
    "LegalDomainModel",
    "LegalTopicModel",
    "LegalUnitConceptModel",
    "LegalUnitModel",
    "PlatformMetaModel",
    "ProvisionRelationModel",
    "SyncJobModel",
]
