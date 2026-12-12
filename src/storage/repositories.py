"""Tầng Repository thống nhất cho lưu trữ quan hệ, cây đơn vị pháp lý, đồ thị quan hệ và phiên chat.

Áp dụng nguyên lý Dependency Inversion (SOLID) theo `ADR-001`: toàn bộ tầng NLP, Data Pipeline,
Agentic-RAG, REST/SSE API và giao diện NiceGUI tương tác qua `LegalRepository` bằng cú pháp chuẩn
SQLAlchemy 2.0 mà không phụ thuộc cứng vào SQLite hay PostgreSQL.
"""
from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import Engine, delete, exists, func, or_, select
from sqlalchemy.orm import Session, sessionmaker

from src.core.exceptions import InvalidLegalDateError
from src.domain.enums import (
    DocumentGroup,
    DocumentType,
    LegalDomain,
    PipelineStage,
    RelationType,
    UnitLevel,
    ValidityStatus,
)
from src.domain.taxonomy import (
    AUTHORITY_LIST,
    DOMAIN_CATALOG,
    TOPIC_LIST,
    resolve_authority_from_number,
)
from src.storage.database import (
    create_db_engine,
    create_session_factory,
    init_db,
    session_scope,
)
from src.storage.models import (
    AuthorityModel,
    ChatSessionModel,
    ChatTurnModel,
    ChunkModel,
    DocumentDomainModel,
    DocumentModel,
    DocumentRelationModel,
    DocumentSourceModel,
    DocumentTopicModel,
    DocumentVersionModel,
    LegalConceptModel,
    LegalDomainModel,
    LegalTopicModel,
    LegalUnitConceptModel,
    LegalUnitModel,
    PlatformMetaModel,
    ProvisionRelationModel,
    SyncJobModel,
)

CORPUS_VERSION_META_KEY: str = "corpus_version_hash"
_UNSET: Any = object()
_ARTICLE_PREFIX_RE = re.compile(r"^điều\s+", re.IGNORECASE)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def utc_now_iso() -> str:
    """Trả về chuỗi thời gian hiện hành chuẩn ISO-8601 theo múi giờ UTC."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def sha256_text(value: str) -> str:
    """Tính mã băm SHA-256 hex cho chuỗi văn bản UTF-8."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def validate_iso_date(value: str | None, *, field_name: str = "date") -> str | None:
    """Kiểm tra chặt định dạng ngày pháp lý chuẩn ISO `YYYY-MM-DD`.

    Args:
        value: Chuỗi ngày cần kiểm tra hoặc `None`.
        field_name: Tên trường để đính kèm vào thông báo lỗi khi không hợp lệ.

    Returns:
        Chuỗi ngày `YYYY-MM-DD` đã cắt khoảng trắng, hoặc `None` nếu đầu vào rỗng/`None`.

    Raises:
        InvalidLegalDateError: Nếu chuỗi ngày sai định dạng hoặc không tồn tại trên lịch.
    """
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if not _ISO_DATE_RE.match(cleaned):
        raise InvalidLegalDateError(
            f"Trường {field_name}={value!r} phải theo định dạng chuẩn ISO YYYY-MM-DD.",
            details={"field": field_name, "value": value},
        )
    try:
        date.fromisoformat(cleaned)
    except ValueError as exc:
        raise InvalidLegalDateError(
            f"Trường {field_name}={value!r} không phải ngày lịch hợp lệ.",
            details={"field": field_name, "value": value},
        ) from exc
    return cleaned


@dataclass(frozen=True)
class SourceRecord:
    """Dữ liệu nguồn gốc thu thập của văn bản để nạp qua `upsert_document_bundle`."""

    source_url: str
    source_portal: str = "vbpl.vn"
    published_at: str | None = None
    collected_at: str | None = None
    raw_sha256: str = ""
    raw_archive_path: str | None = None


@dataclass(frozen=True)
class VersionRecord:
    """Dữ liệu phiên bản hiệu lực của văn bản để nạp qua `upsert_document_bundle`."""

    version_id: str
    version_label: str = "v1"
    valid_from: str | None = None
    valid_to: str | None = None
    validity_status: ValidityStatus | str = ValidityStatus.EFFECTIVE
    legal_regime: str | None = None
    text_sha256: str = ""
    amended_by_doc_id: str | None = None


@dataclass(frozen=True)
class DomainAssignment:
    """Nhãn lĩnh vực pháp luật gán cho một văn bản kèm độ tin cậy."""

    domain_code: LegalDomain | str
    confidence: float = 1.0
    is_primary: bool = False


@dataclass(frozen=True)
class TopicAssignment:
    """Nhãn chủ đề pháp lý (thuộc 47 chủ đề chuẩn) gán cho một văn bản kèm độ tin cậy."""

    topic_code: str
    confidence: float = 1.0


@dataclass(frozen=True)
class UnitRecord:
    """Một nút đơn vị pháp lý trong cây cấu trúc (`Phần -> Chương -> Mục -> Tiểu mục -> Điều -> Khoản -> Điểm`)."""

    unit_id: str
    level: UnitLevel | str
    number: str
    title: str | None = None
    text: str = ""
    parent_id: str | None = None
    version_id: str | None = None
    order_index: int = 0
    effective_from: str | None = None
    effective_to: str | None = None
    validity_status: ValidityStatus | str = ValidityStatus.EFFECTIVE
    amended_by_doc_id: str | None = None
    content_sha256: str | None = None


@dataclass(frozen=True)
class ChunkRecord:
    """Một đơn vị phân đoạn truy xuất (`clause_header` / `article`) neo vào `LegalUnitModel`."""

    chunk_id: str
    content: str
    contextualized_content: str | None = None
    unit_id: str | None = None
    version_id: str | None = None
    chunk_variant: str = "clause_header"
    chapter_label: str | None = None
    section_label: str | None = None
    article_label: str | None = None
    article_title: str | None = None
    clause_label: str | None = None
    point_label: str | None = None
    official_number: str = ""
    issued_date: str | None = None
    effective_date: str | None = None
    expiry_date: str | None = None
    validity_status: ValidityStatus | str = ValidityStatus.EFFECTIVE
    source_url: str | None = None
    collected_at: str | None = None
    updated_at: str | None = None
    content_sha256: str | None = None


@dataclass(frozen=True)
class DocumentBundle:
    """Gói dữ liệu hoàn chỉnh của một văn bản pháp luật dùng cho giao dịch nạp nguyên tử ACID."""

    doc_id: str
    official_number: str
    title: str
    doc_group: DocumentGroup | str = DocumentGroup.VBQPPL
    doc_type: DocumentType | str = DocumentType.LAW
    is_normative: bool | None = None
    authority_id: str | None = None
    signer_name: str | None = None
    issued_date: str | None = None
    effective_date: str | None = None
    expiry_date: str | None = None
    validity_status: ValidityStatus | str = ValidityStatus.UNKNOWN
    pipeline_stage: PipelineStage | str = PipelineStage.INDEXED
    primary_source_url: str | None = None
    collected_at: str | None = None
    updated_at: str | None = None
    content_sha256: str | None = None
    extra_metadata: dict[str, Any] = field(default_factory=dict)
    sources: Sequence[SourceRecord | dict[str, Any]] = ()
    version: VersionRecord | dict[str, Any] | None = None
    domains: Sequence[DomainAssignment | tuple[str, float, bool] | str | dict[str, Any]] = ()
    topics: Sequence[TopicAssignment | tuple[str, float] | str | dict[str, Any]] = ()
    units: Sequence[UnitRecord | dict[str, Any]] = ()
    chunks: Sequence[ChunkRecord | dict[str, Any]] = ()


class LegalRepository:
    """Kho lưu trữ giao dịch trung tâm cho dữ liệu pháp luật, đồ thị quan hệ và phiên hội thoại."""

    def __init__(
        self,
        engine: Engine,
        session_factory: sessionmaker[Session] | None = None,
    ) -> None:
        """Khởi tạo Repository gắn với một SQLAlchemy `Engine` và `sessionmaker`."""
        self.engine: Engine = engine
        self.session_factory: sessionmaker[Session] = session_factory or create_session_factory(engine)

    @classmethod
    def from_url(
        cls,
        database_url: str | None = None,
        *,
        init_schema: bool = True,
        echo: bool = False,
    ) -> LegalRepository:
        """Khởi tạo nhanh `LegalRepository` từ chuỗi `database_url` và tùy chọn dựng sẵn bảng."""
        engine = create_db_engine(database_url, echo=echo)
        if init_schema:
            init_db(engine)
        return cls(engine)

    def session(self):
        """Mở ngữ cảnh phiên giao dịch ACID (`with repo.session() as s:`)."""
        return session_scope(self.session_factory)

    # =========================================================================
    # 1. KHỞI TẠO DANH MỤC THAM CHIẾU CHUẨN (TAXONOMY & CƠ QUAN BAN HÀNH)
    # =========================================================================

    def seed_reference_data(self) -> dict[str, int]:
        """Nạp lũy đẳng (idempotent) 4 lĩnh vực, 47 chủ đề chuẩn và danh mục cơ quan ban hành.

        Returns:
            Từ điển thống kê số lượng bản ghi tham chiếu hiện có sau khi seed.
        """
        now = utc_now_iso()
        with self.session() as session:
            existing_domains = {
                row.domain_code: row for row in session.scalars(select(LegalDomainModel)).all()
            }
            for domain_spec in DOMAIN_CATALOG.values():
                code = domain_spec.code.value
                model = existing_domains.get(code)
                if model is None:
                    session.add(
                        LegalDomainModel(
                            domain_code=code,
                            v1_code=domain_spec.v1_code,
                            name_vi=domain_spec.name_vi,
                            description_vi=domain_spec.description_vi,
                            keywords_json=list(domain_spec.keywords),
                        )
                    )
                else:
                    model.v1_code = domain_spec.v1_code
                    model.name_vi = domain_spec.name_vi
                    model.description_vi = domain_spec.description_vi
                    model.keywords_json = list(domain_spec.keywords)
            session.flush()

            existing_topics = {
                row.topic_code: row for row in session.scalars(select(LegalTopicModel)).all()
            }
            for topic_spec in TOPIC_LIST:
                t_model = existing_topics.get(topic_spec.code)
                if t_model is None:
                    session.add(
                        LegalTopicModel(
                            topic_code=topic_spec.code,
                            domain_code=topic_spec.domain.value,
                            name_vi=topic_spec.name_vi,
                            description_vi=topic_spec.description_vi,
                            keywords_json=list(topic_spec.keywords),
                        )
                    )
                else:
                    t_model.domain_code = topic_spec.domain.value
                    t_model.name_vi = topic_spec.name_vi
                    t_model.description_vi = topic_spec.description_vi
                    t_model.keywords_json = list(topic_spec.keywords)

            existing_authorities = {
                row.authority_id: row for row in session.scalars(select(AuthorityModel)).all()
            }
            for auth_spec in AUTHORITY_LIST:
                a_model = existing_authorities.get(auth_spec.authority_id)
                if a_model is None:
                    session.add(
                        AuthorityModel(
                            authority_id=auth_spec.authority_id,
                            name_vi=auth_spec.name_vi,
                            short_code=auth_spec.short_code,
                            level=auth_spec.level,
                            can_issue_normative=auth_spec.can_issue_normative,
                            description_vi=auth_spec.description_vi,
                        )
                    )
                else:
                    a_model.name_vi = auth_spec.name_vi
                    a_model.short_code = auth_spec.short_code
                    a_model.level = auth_spec.level
                    a_model.can_issue_normative = auth_spec.can_issue_normative
                    a_model.description_vi = auth_spec.description_vi

            meta = session.get(PlatformMetaModel, CORPUS_VERSION_META_KEY)
            if meta is None:
                session.add(
                    PlatformMetaModel(
                        meta_key=CORPUS_VERSION_META_KEY,
                        meta_value=sha256_text("seed_initial_v2"),
                        updated_at=now,
                    )
                )

            session.flush()
            domain_cnt = session.scalar(select(func.count()).select_from(LegalDomainModel)) or 0
            topic_cnt = session.scalar(select(func.count()).select_from(LegalTopicModel)) or 0
            auth_cnt = session.scalar(select(func.count()).select_from(AuthorityModel)) or 0

        return {
            "domains": int(domain_cnt),
            "topics": int(topic_cnt),
            "authorities": int(auth_cnt),
        }

    def list_domains(self) -> list[LegalDomainModel]:
        """Lấy toàn bộ danh mục lĩnh vực pháp luật đã nạp trong cơ sở dữ liệu."""
        with self.session() as session:
            stmt = select(LegalDomainModel).order_by(LegalDomainModel.domain_code.asc())
            return list(session.scalars(stmt).all())

    def list_topics(self, *, domain: LegalDomain | str | None = None) -> list[LegalTopicModel]:
        """Lấy danh mục chủ đề chuẩn, tùy chọn lọc theo một lĩnh vực cụ thể."""
        with self.session() as session:
            stmt = select(LegalTopicModel)
            if domain is not None:
                resolved = LegalDomain.from_v1(str(domain))
                stmt = stmt.where(LegalTopicModel.domain_code == resolved.value)
            stmt = stmt.order_by(LegalTopicModel.domain_code.asc(), LegalTopicModel.topic_code.asc())
            return list(session.scalars(stmt).all())

    def list_authorities(self) -> list[AuthorityModel]:
        """Lấy danh mục các cơ quan ban hành văn bản."""
        with self.session() as session:
            stmt = select(AuthorityModel).order_by(AuthorityModel.authority_id.asc())
            return list(session.scalars(stmt).all())

    # =========================================================================
    # 2. GIAO DỊCH NẠP/CẬP NHẬT VĂN BẢN, CÂY ĐIỀU KHOẢN & CHUNKS (ACID UPSERT)
    # =========================================================================

    def upsert_document_bundle(
        self,
        bundle: DocumentBundle | None = None,
        *,
        doc_id: str | None = None,
        official_number: str | None = None,
        title: str | None = None,
        doc_group: DocumentGroup | str = DocumentGroup.VBQPPL,
        doc_type: DocumentType | str = DocumentType.LAW,
        is_normative: bool | None = None,
        authority_id: str | None = None,
        signer_name: str | None = None,
        issued_date: str | None = None,
        effective_date: str | None = None,
        expiry_date: str | None = None,
        validity_status: ValidityStatus | str = ValidityStatus.UNKNOWN,
        pipeline_stage: PipelineStage | str = PipelineStage.INDEXED,
        primary_source_url: str | None = None,
        collected_at: str | None = None,
        updated_at: str | None = None,
        content_sha256: str | None = None,
        extra_metadata: dict[str, Any] | None = None,
        sources: Sequence[SourceRecord | dict[str, Any]] = (),
        version: VersionRecord | dict[str, Any] | None = None,
        domains: Sequence[DomainAssignment | tuple[str, float, bool] | str | dict[str, Any]] = (),
        topics: Sequence[TopicAssignment | tuple[str, float] | str | dict[str, Any]] = (),
        units: Sequence[UnitRecord | dict[str, Any]] = (),
        chunks: Sequence[ChunkRecord | dict[str, Any]] = (),
        rotate_hash: bool = True,
    ) -> DocumentModel:
        """Nạp hoặc cập nhật trọn gói một văn bản pháp luật theo một giao dịch ACID duy nhất.

        Hỗ trợ truyền qua đối tượng `DocumentBundle` hoặc truyền trực tiếp các đối số từ khóa.
        Thực thi nghiêm ngặt quy chế Văn bản hợp nhất (`VAN_BAN_HOP_NHAT` bắt buộc `is_normative=False`)
        và kiểm định tính hợp lệ của 4 mốc thời gian trước khi chạm xuống CSDL.

        Raises:
            ValueError: Nếu thiếu `doc_id`, `official_number`, `title` hoặc vi phạm quy chế `is_normative`.
            InvalidLegalDateError: Nếu `issued_date`, `effective_date`, `expiry_date` sai định dạng hoặc mâu thuẫn.
        """
        if bundle is not None:
            b = bundle
        else:
            if not doc_id or not official_number or not title:
                raise ValueError("Cần cung cấp đầy đủ doc_id, official_number và title.")
            b = DocumentBundle(
                doc_id=doc_id,
                official_number=official_number,
                title=title,
                doc_group=doc_group,
                doc_type=doc_type,
                is_normative=is_normative,
                authority_id=authority_id,
                signer_name=signer_name,
                issued_date=issued_date,
                effective_date=effective_date,
                expiry_date=expiry_date,
                validity_status=validity_status,
                pipeline_stage=pipeline_stage,
                primary_source_url=primary_source_url,
                collected_at=collected_at,
                updated_at=updated_at,
                content_sha256=content_sha256,
                extra_metadata=extra_metadata or {},
                sources=sources,
                version=version,
                domains=domains,
                topics=topics,
                units=units,
                chunks=chunks,
            )

        resolved_group = DocumentGroup(str(b.doc_group))
        resolved_type = DocumentType(str(b.doc_type))
        resolved_status = ValidityStatus(str(b.validity_status))
        resolved_stage = PipelineStage(str(b.pipeline_stage))

        if b.is_normative is None:
            resolved_normative = resolved_group.is_normative
        else:
            if not resolved_group.is_normative and b.is_normative:
                raise ValueError(
                    f"Nhóm văn bản {resolved_group.value} không được đánh dấu is_normative=True."
                )
            resolved_normative = bool(b.is_normative)

        clean_issued = validate_iso_date(b.issued_date, field_name="issued_date")
        clean_effective = validate_iso_date(b.effective_date, field_name="effective_date")
        clean_expiry = validate_iso_date(b.expiry_date, field_name="expiry_date")
        if clean_effective and clean_expiry and clean_expiry < clean_effective:
            raise InvalidLegalDateError(
                f"Ngày hết hiệu lực ({clean_expiry}) nhỏ hơn ngày bắt đầu hiệu lực ({clean_effective}).",
                details={"effective_date": clean_effective, "expiry_date": clean_expiry},
            )

        now = utc_now_iso()
        resolved_updated_at = (b.updated_at or "").strip() or now
        resolved_collected_at = (b.collected_at or "").strip() or resolved_updated_at
        resolved_sha = (b.content_sha256 or "").strip() or sha256_text(
            f"{b.doc_id}|{b.official_number}|{b.title}"
        )

        resolved_authority_id = b.authority_id
        if resolved_authority_id is None:
            inferred_auth = resolve_authority_from_number(b.official_number)
            if inferred_auth is not None:
                resolved_authority_id = inferred_auth.authority_id

        with self.session() as session:
            # Đảm bảo khóa ngoại authority_id tồn tại nếu suy ra từ số hiệu trước khi seed
            if resolved_authority_id and session.get(AuthorityModel, resolved_authority_id) is None:
                auth_map = {a.authority_id: a for a in AUTHORITY_LIST}
                if resolved_authority_id in auth_map:
                    spec = auth_map[resolved_authority_id]
                    session.add(
                        AuthorityModel(
                            authority_id=spec.authority_id,
                            name_vi=spec.name_vi,
                            short_code=spec.short_code,
                            level=spec.level,
                            can_issue_normative=spec.can_issue_normative,
                            description_vi=spec.description_vi,
                        )
                    )
                    session.flush()

            doc = session.get(DocumentModel, b.doc_id)
            if doc is None:
                doc = DocumentModel(
                    doc_id=b.doc_id,
                    official_number=b.official_number.strip(),
                    title=b.title.strip(),
                    doc_group=resolved_group.value,
                    doc_type=resolved_type.value,
                    is_normative=resolved_normative,
                    authority_id=resolved_authority_id,
                    signer_name=b.signer_name,
                    issued_date=clean_issued,
                    effective_date=clean_effective,
                    expiry_date=clean_expiry,
                    validity_status=resolved_status.value,
                    pipeline_stage=resolved_stage.value,
                    primary_source_url=b.primary_source_url,
                    collected_at=resolved_collected_at,
                    updated_at=resolved_updated_at,
                    content_sha256=resolved_sha,
                    extra_metadata=dict(b.extra_metadata),
                )
                session.add(doc)
            else:
                doc.official_number = b.official_number.strip()
                doc.title = b.title.strip()
                doc.doc_group = resolved_group.value
                doc.doc_type = resolved_type.value
                doc.is_normative = resolved_normative
                doc.authority_id = resolved_authority_id
                doc.signer_name = b.signer_name
                doc.issued_date = clean_issued
                doc.effective_date = clean_effective
                doc.expiry_date = clean_expiry
                doc.validity_status = resolved_status.value
                doc.pipeline_stage = resolved_stage.value
                doc.primary_source_url = b.primary_source_url
                if b.collected_at:
                    doc.collected_at = resolved_collected_at
                doc.updated_at = resolved_updated_at
                doc.content_sha256 = resolved_sha
                if b.extra_metadata:
                    doc.extra_metadata = dict(b.extra_metadata)
            session.flush()

            # 2.1. Upsert nguồn xuất xứ (DocumentSourceModel)
            if b.sources:
                existing_sources = {
                    (s.source_url, s.raw_sha256): s
                    for s in session.scalars(
                        select(DocumentSourceModel).where(DocumentSourceModel.doc_id == b.doc_id)
                    ).all()
                }
                for raw_src in b.sources:
                    src = (
                        raw_src
                        if isinstance(raw_src, SourceRecord)
                        else SourceRecord(**raw_src)
                    )
                    src_sha = src.raw_sha256 or resolved_sha
                    src_collected = src.collected_at or resolved_collected_at
                    key = (src.source_url, src_sha)
                    s_model = existing_sources.get(key)
                    if s_model is None:
                        s_model = DocumentSourceModel(
                            doc_id=b.doc_id,
                            source_url=src.source_url,
                            source_portal=src.source_portal,
                            published_at=src.published_at,
                            collected_at=src_collected,
                            raw_sha256=src_sha,
                            raw_archive_path=src.raw_archive_path,
                        )
                        session.add(s_model)
                        existing_sources[key] = s_model
                    else:
                        s_model.source_portal = src.source_portal
                        s_model.published_at = src.published_at
                        s_model.raw_archive_path = src.raw_archive_path

            # 2.2. Upsert phiên bản văn bản (DocumentVersionModel)
            active_version_id: str | None = None
            if b.version is not None:
                ver = (
                    b.version
                    if isinstance(b.version, VersionRecord)
                    else VersionRecord(**b.version)
                )
                active_version_id = ver.version_id
                v_from = validate_iso_date(ver.valid_from, field_name="version.valid_from")
                v_to = validate_iso_date(ver.valid_to, field_name="version.valid_to")
                v_status = ValidityStatus(str(ver.validity_status)).value
                v_sha = ver.text_sha256 or resolved_sha
                # Chỉ gán amended_by_doc_id ngay nếu văn bản sửa đổi đã có mặt trong DB
                amended_by = ver.amended_by_doc_id
                if amended_by and session.get(DocumentModel, amended_by) is None:
                    amended_by = None

                v_model = session.get(DocumentVersionModel, ver.version_id)
                if v_model is None:
                    session.add(
                        DocumentVersionModel(
                            version_id=ver.version_id,
                            doc_id=b.doc_id,
                            version_label=ver.version_label,
                            valid_from=v_from,
                            valid_to=v_to,
                            validity_status=v_status,
                            legal_regime=ver.legal_regime,
                            text_sha256=v_sha,
                            amended_by_doc_id=amended_by,
                            created_at=now,
                        )
                    )
                else:
                    v_model.version_label = ver.version_label
                    v_model.valid_from = v_from
                    v_model.valid_to = v_to
                    v_model.validity_status = v_status
                    v_model.legal_regime = ver.legal_regime
                    v_model.text_sha256 = v_sha
                    if amended_by is not None:
                        v_model.amended_by_doc_id = amended_by
                session.flush()

            # 2.3. Đồng bộ phân loại đa nhãn Lĩnh vực (DocumentDomainModel)
            if b.domains:
                normalized_domains = self._normalize_domain_assignments(b.domains)
                existing_doc_domains = {
                    d.domain_code: d
                    for d in session.scalars(
                        select(DocumentDomainModel).where(DocumentDomainModel.doc_id == b.doc_id)
                    ).all()
                }
                incoming_codes = set(normalized_domains.keys())
                for stale_code in set(existing_doc_domains.keys()) - incoming_codes:
                    session.delete(existing_doc_domains[stale_code])
                for code, d_assign in normalized_domains.items():
                    d_model = existing_doc_domains.get(code)
                    if d_model is None:
                        session.add(
                            DocumentDomainModel(
                                doc_id=b.doc_id,
                                domain_code=code,
                                confidence=float(d_assign.confidence),
                                is_primary=bool(d_assign.is_primary),
                            )
                        )
                    else:
                        d_model.confidence = float(d_assign.confidence)
                        d_model.is_primary = bool(d_assign.is_primary)

            # 2.4. Đồng bộ phân loại đa nhãn Chủ đề (DocumentTopicModel)
            if b.topics:
                normalized_topics = self._normalize_topic_assignments(b.topics)
                existing_doc_topics = {
                    t.topic_code: t
                    for t in session.scalars(
                        select(DocumentTopicModel).where(DocumentTopicModel.doc_id == b.doc_id)
                    ).all()
                }
                incoming_topic_codes = set(normalized_topics.keys())
                for stale_tcode in set(existing_doc_topics.keys()) - incoming_topic_codes:
                    session.delete(existing_doc_topics[stale_tcode])
                for tcode, t_assign in normalized_topics.items():
                    t_model = existing_doc_topics.get(tcode)
                    if t_model is None:
                        session.add(
                            DocumentTopicModel(
                                doc_id=b.doc_id,
                                topic_code=tcode,
                                confidence=float(t_assign.confidence),
                            )
                        )
                    else:
                        t_model.confidence = float(t_assign.confidence)

            # 2.5. Upsert cây đơn vị pháp lý (LegalUnitModel) bằng batch lookup tránh N+1
            if b.units:
                existing_units = {
                    u.unit_id: u
                    for u in session.scalars(
                        select(LegalUnitModel).where(LegalUnitModel.doc_id == b.doc_id)
                    ).all()
                }
                parsed_units = [
                    u if isinstance(u, UnitRecord) else UnitRecord(**u) for u in b.units
                ]
                parsed_units.sort(key=lambda item: item.order_index)
                new_unit_models: list[LegalUnitModel] = []
                for u in parsed_units:
                    u_level = UnitLevel(str(u.level)).value
                    u_status = ValidityStatus(str(u.validity_status)).value
                    u_eff_from = validate_iso_date(
                        u.effective_from if u.effective_from is not None else clean_effective,
                        field_name="unit.effective_from",
                    )
                    u_eff_to = validate_iso_date(
                        u.effective_to if u.effective_to is not None else clean_expiry,
                        field_name="unit.effective_to",
                    )
                    u_version_id = u.version_id or active_version_id
                    u_sha = u.content_sha256 or sha256_text(
                        f"{u_level}|{u.number}|{u.title or ''}|{u.text}"
                    )
                    u_amended = u.amended_by_doc_id
                    if u_amended and session.get(DocumentModel, u_amended) is None:
                        u_amended = None

                    u_model = existing_units.get(u.unit_id)
                    if u_model is None:
                        u_model = LegalUnitModel(
                            unit_id=u.unit_id,
                            doc_id=b.doc_id,
                            version_id=u_version_id,
                            parent_id=u.parent_id,
                            level=u_level,
                            number=str(u.number),
                            title=u.title,
                            text=u.text,
                            order_index=int(u.order_index),
                            effective_from=u_eff_from,
                            effective_to=u_eff_to,
                            validity_status=u_status,
                            amended_by_doc_id=u_amended,
                            content_sha256=u_sha,
                        )
                        new_unit_models.append(u_model)
                        existing_units[u.unit_id] = u_model
                    else:
                        u_model.version_id = u_version_id
                        u_model.parent_id = u.parent_id
                        u_model.level = u_level
                        u_model.number = str(u.number)
                        u_model.title = u.title
                        u_model.text = u.text
                        u_model.order_index = int(u.order_index)
                        u_model.effective_from = u_eff_from
                        u_model.effective_to = u_eff_to
                        u_model.validity_status = u_status
                        if u_amended is not None:
                            u_model.amended_by_doc_id = u_amended
                        u_model.content_sha256 = u_sha
                if new_unit_models:
                    session.add_all(new_unit_models)
                session.flush()

            # 2.6. Upsert các phân đoạn truy xuất (ChunkModel) bằng batch lookup tránh N+1
            if b.chunks:
                existing_chunks = {
                    c.chunk_id: c
                    for c in session.scalars(
                        select(ChunkModel).where(ChunkModel.doc_id == b.doc_id)
                    ).all()
                }
                new_chunk_models: list[ChunkModel] = []
                for raw_chunk in b.chunks:
                    ch = (
                        raw_chunk
                        if isinstance(raw_chunk, ChunkRecord)
                        else ChunkRecord(**raw_chunk)
                    )
                    c_ctx = ch.contextualized_content or ch.content
                    c_official = (ch.official_number or b.official_number).strip()
                    c_issued = validate_iso_date(
                        ch.issued_date if ch.issued_date is not None else clean_issued,
                        field_name="chunk.issued_date",
                    )
                    c_eff = validate_iso_date(
                        ch.effective_date if ch.effective_date is not None else clean_effective,
                        field_name="chunk.effective_date",
                    )
                    c_exp = validate_iso_date(
                        ch.expiry_date if ch.expiry_date is not None else clean_expiry,
                        field_name="chunk.expiry_date",
                    )
                    c_status = ValidityStatus(str(ch.validity_status)).value
                    c_source = ch.source_url if ch.source_url is not None else b.primary_source_url
                    c_collected = ch.collected_at or doc.collected_at
                    c_updated = ch.updated_at or resolved_updated_at
                    c_version_id = ch.version_id or active_version_id
                    c_sha = ch.content_sha256 or sha256_text(c_ctx)

                    c_model = existing_chunks.get(ch.chunk_id)
                    if c_model is None:
                        c_model = ChunkModel(
                            chunk_id=ch.chunk_id,
                            doc_id=b.doc_id,
                            version_id=c_version_id,
                            unit_id=ch.unit_id,
                            chunk_variant=ch.chunk_variant,
                            content=ch.content,
                            contextualized_content=c_ctx,
                            chapter_label=ch.chapter_label,
                            section_label=ch.section_label,
                            article_label=ch.article_label,
                            article_title=ch.article_title,
                            clause_label=ch.clause_label,
                            point_label=ch.point_label,
                            official_number=c_official,
                            issued_date=c_issued,
                            effective_date=c_eff,
                            expiry_date=c_exp,
                            validity_status=c_status,
                            source_url=c_source,
                            collected_at=c_collected,
                            updated_at=c_updated,
                            content_sha256=c_sha,
                        )
                        new_chunk_models.append(c_model)
                        existing_chunks[ch.chunk_id] = c_model
                    else:
                        c_model.version_id = c_version_id
                        c_model.unit_id = ch.unit_id
                        c_model.chunk_variant = ch.chunk_variant
                        c_model.content = ch.content
                        c_model.contextualized_content = c_ctx
                        c_model.chapter_label = ch.chapter_label
                        c_model.section_label = ch.section_label
                        c_model.article_label = ch.article_label
                        c_model.article_title = ch.article_title
                        c_model.clause_label = ch.clause_label
                        c_model.point_label = ch.point_label
                        c_model.official_number = c_official
                        c_model.issued_date = c_issued
                        c_model.effective_date = c_eff
                        c_model.expiry_date = c_exp
                        c_model.validity_status = c_status
                        c_model.source_url = c_source
                        c_model.updated_at = c_updated
                        c_model.content_sha256 = c_sha
                if new_chunk_models:
                    session.add_all(new_chunk_models)

            if rotate_hash:
                self._rotate_hash_in_session(session, reason=f"upsert:{b.doc_id}")

            session.flush()
            return doc

    @staticmethod
    def _normalize_domain_assignments(
        items: Sequence[DomainAssignment | tuple[str, float, bool] | str | dict[str, Any]],
    ) -> dict[str, DomainAssignment]:
        out: dict[str, DomainAssignment] = {}
        for idx, item in enumerate(items):
            if isinstance(item, DomainAssignment):
                code = LegalDomain.from_v1(str(item.domain_code)).value
                out[code] = DomainAssignment(code, item.confidence, item.is_primary)
            elif isinstance(item, str):
                code = LegalDomain.from_v1(item).value
                out[code] = DomainAssignment(code, 1.0, idx == 0)
            elif isinstance(item, tuple):
                code = LegalDomain.from_v1(str(item[0])).value
                conf = float(item[1]) if len(item) > 1 else 1.0
                prim = bool(item[2]) if len(item) > 2 else (idx == 0)
                out[code] = DomainAssignment(code, conf, prim)
            elif isinstance(item, dict):
                code = LegalDomain.from_v1(str(item["domain_code"])).value
                out[code] = DomainAssignment(
                    code,
                    float(item.get("confidence", 1.0)),
                    bool(item.get("is_primary", idx == 0)),
                )
            else:
                raise TypeError(f"Định dạng nhãn lĩnh vực không được hỗ trợ: {item!r}")
        return out

    @staticmethod
    def _normalize_topic_assignments(
        items: Sequence[TopicAssignment | tuple[str, float] | str | dict[str, Any]],
    ) -> dict[str, TopicAssignment]:
        out: dict[str, TopicAssignment] = {}
        for item in items:
            if isinstance(item, TopicAssignment):
                tcode = item.topic_code.strip().upper()
                out[tcode] = TopicAssignment(tcode, item.confidence)
            elif isinstance(item, str):
                tcode = item.strip().upper()
                out[tcode] = TopicAssignment(tcode, 1.0)
            elif isinstance(item, tuple):
                tcode = str(item[0]).strip().upper()
                conf = float(item[1]) if len(item) > 1 else 1.0
                out[tcode] = TopicAssignment(tcode, conf)
            elif isinstance(item, dict):
                tcode = str(item["topic_code"]).strip().upper()
                out[tcode] = TopicAssignment(tcode, float(item.get("confidence", 1.0)))
            else:
                raise TypeError(f"Định dạng nhãn chủ đề không được hỗ trợ: {item!r}")
        return out

    # =========================================================================
    # 3. TRUY VẤN VĂN BẢN, ĐƠN VỊ ĐIỀU KHOẢN & CHUNKS
    # =========================================================================

    def get_document(self, doc_id: str) -> DocumentModel | None:
        """Tra cứu hồ sơ văn bản theo `doc_id` (hỗ trợ khớp không phân biệt hoa/thường)."""
        cleaned = (doc_id or "").strip()
        if not cleaned:
            return None
        with self.session() as session:
            exact = session.get(DocumentModel, cleaned)
            if exact is not None:
                return exact
            stmt = select(DocumentModel).where(func.upper(DocumentModel.doc_id) == cleaned.upper())
            return session.scalars(stmt).first()

    def list_documents(
        self,
        *,
        domain: LegalDomain | str | None = None,
        topic: str | None = None,
        doc_group: DocumentGroup | str | None = None,
        doc_type: DocumentType | str | None = None,
        validity_status: ValidityStatus | str | None = None,
        effective_at: str | None = None,
        is_normative: bool | None = None,
    ) -> list[DocumentModel]:
        """Liệt kê văn bản theo bộ lọc đa nhãn (lĩnh vực, chủ đề, nhóm, trạng thái, mốc ngày hiệu lực).

        Khi truyền `effective_at` (`YYYY-MM-DD`), truy vấn áp dụng khoảng hiệu lực chuẩn
        `effective_date <= effective_at < expiry_date` (với `expiry_date IS NULL` là mở) để phục vụ
        tra cứu lùi thời điểm sự việc (ví dụ tìm đúng BLLĐ 2012 cho sự việc năm 2018).
        """
        with self.session() as session:
            stmt = select(DocumentModel)

            if domain is not None:
                resolved_domain = LegalDomain.from_v1(str(domain)).value
                stmt = stmt.where(
                    exists(
                        select(DocumentDomainModel.doc_id).where(
                            DocumentDomainModel.doc_id == DocumentModel.doc_id,
                            DocumentDomainModel.domain_code == resolved_domain,
                        )
                    )
                )

            if topic is not None:
                clean_topic = topic.strip().upper()
                stmt = stmt.where(
                    exists(
                        select(DocumentTopicModel.doc_id).where(
                            DocumentTopicModel.doc_id == DocumentModel.doc_id,
                            DocumentTopicModel.topic_code == clean_topic,
                        )
                    )
                )

            if doc_group is not None:
                stmt = stmt.where(DocumentModel.doc_group == str(doc_group))

            if doc_type is not None:
                stmt = stmt.where(DocumentModel.doc_type == str(doc_type))

            if is_normative is not None:
                stmt = stmt.where(DocumentModel.is_normative.is_(bool(is_normative)))

            if validity_status is not None:
                stmt = stmt.where(DocumentModel.validity_status == str(validity_status))

            if effective_at is not None:
                ref_date = validate_iso_date(effective_at, field_name="effective_at")
                stmt = stmt.where(
                    DocumentModel.effective_date.is_not(None),
                    DocumentModel.effective_date <= ref_date,
                    or_(
                        DocumentModel.expiry_date.is_(None),
                        DocumentModel.expiry_date > ref_date,
                    ),
                )

            stmt = stmt.order_by(DocumentModel.doc_id.asc())
            return list(session.scalars(stmt).all())

    def get_document_domains(self, doc_id: str) -> list[DocumentDomainModel]:
        """Lấy danh sách nhãn lĩnh vực đã gán cho một văn bản."""
        with self.session() as session:
            stmt = (
                select(DocumentDomainModel)
                .where(DocumentDomainModel.doc_id == doc_id)
                .order_by(DocumentDomainModel.is_primary.desc(), DocumentDomainModel.confidence.desc())
            )
            return list(session.scalars(stmt).all())

    def get_document_topics(self, doc_id: str) -> list[DocumentTopicModel]:
        """Lấy danh sách nhãn chủ đề đã gán cho một văn bản."""
        with self.session() as session:
            stmt = (
                select(DocumentTopicModel)
                .where(DocumentTopicModel.doc_id == doc_id)
                .order_by(DocumentTopicModel.confidence.desc(), DocumentTopicModel.topic_code.asc())
            )
            return list(session.scalars(stmt).all())

    def get_document_versions(self, doc_id: str) -> list[DocumentVersionModel]:
        """Lấy lịch sử các phiên bản của một văn bản theo thứ tự thời gian."""
        with self.session() as session:
            stmt = (
                select(DocumentVersionModel)
                .where(DocumentVersionModel.doc_id == doc_id)
                .order_by(DocumentVersionModel.valid_from.asc(), DocumentVersionModel.version_id.asc())
            )
            return list(session.scalars(stmt).all())

    def get_document_sources(self, doc_id: str) -> list[DocumentSourceModel]:
        """Lấy danh sách bản ghi nguồn thu thập của một văn bản."""
        with self.session() as session:
            stmt = (
                select(DocumentSourceModel)
                .where(DocumentSourceModel.doc_id == doc_id)
                .order_by(DocumentSourceModel.source_id.asc())
            )
            return list(session.scalars(stmt).all())

    def get_document_units(
        self,
        doc_id: str,
        *,
        level: UnitLevel | str | None = None,
        parent_id: str | None = _UNSET,
        version_id: str | None = None,
    ) -> list[LegalUnitModel]:
        """Truy vấn danh sách đơn vị pháp lý của một văn bản theo đúng thứ tự cấu trúc `order_index`."""
        with self.session() as session:
            stmt = select(LegalUnitModel).where(LegalUnitModel.doc_id == doc_id)
            if level is not None:
                stmt = stmt.where(LegalUnitModel.level == UnitLevel(str(level)).value)
            if parent_id is not _UNSET:
                if parent_id is None:
                    stmt = stmt.where(LegalUnitModel.parent_id.is_(None))
                else:
                    stmt = stmt.where(LegalUnitModel.parent_id == parent_id)
            if version_id is not None:
                stmt = stmt.where(LegalUnitModel.version_id == version_id)
            stmt = stmt.order_by(LegalUnitModel.order_index.asc())
            return list(session.scalars(stmt).all())

    def get_unit(self, unit_id: str) -> LegalUnitModel | None:
        """Tra cứu trực tiếp một đơn vị pháp lý theo khóa chính `unit_id`."""
        with self.session() as session:
            return session.get(LegalUnitModel, unit_id)

    def get_unit_by_article(
        self,
        doc_id: str,
        article_number: str,
        *,
        version_id: str | None = None,
    ) -> LegalUnitModel | None:
        """Tra cứu đơn vị cấp `ARTICLE` theo mã văn bản và số hiệu Điều (không phân biệt hoa/thường).

        Hỗ trợ số Điều có hậu tố chữ cái bổ sung (ví dụ `50A` / `50a`) và tự cắt tiền tố `Điều ` nếu có.
        """
        clean_doc = (doc_id or "").strip()
        raw_num = (article_number or "").strip()
        clean_num = _ARTICLE_PREFIX_RE.sub("", raw_num).strip()
        if not clean_doc or not clean_num:
            return None

        with self.session() as session:
            stmt = select(LegalUnitModel).where(
                func.upper(LegalUnitModel.doc_id) == clean_doc.upper(),
                LegalUnitModel.level == UnitLevel.ARTICLE.value,
                func.upper(LegalUnitModel.number) == clean_num.upper(),
            )
            if version_id is not None:
                stmt = stmt.where(LegalUnitModel.version_id == version_id)
            stmt = stmt.order_by(LegalUnitModel.order_index.asc())
            return session.scalars(stmt).first()

    def get_document_chunks(
        self,
        doc_id: str,
        *,
        chunk_variant: str | None = "clause_header",
    ) -> list[ChunkModel]:
        """Lấy danh sách chunk của một văn bản phục vụ kiểm định và đồng bộ tăng trưởng."""
        with self.session() as session:
            stmt = select(ChunkModel).where(ChunkModel.doc_id == doc_id)
            if chunk_variant is not None:
                stmt = stmt.where(ChunkModel.chunk_variant == chunk_variant)
            stmt = stmt.order_by(ChunkModel.chunk_id.asc())
            return list(session.scalars(stmt).all())

    def count_units(
        self,
        *,
        doc_id: str | None = None,
        level: UnitLevel | str | None = None,
    ) -> int:
        """Đếm tổng số đơn vị pháp lý trong cơ sở dữ liệu theo văn bản và/hoặc cấp cấu trúc."""
        with self.session() as session:
            stmt = select(func.count()).select_from(LegalUnitModel)
            if doc_id is not None:
                stmt = stmt.where(LegalUnitModel.doc_id == doc_id)
            if level is not None:
                stmt = stmt.where(LegalUnitModel.level == UnitLevel(str(level)).value)
            return int(session.scalar(stmt) or 0)

    def count_chunks(
        self,
        *,
        doc_id: str | None = None,
        chunk_variant: str | None = None,
    ) -> int:
        """Đếm tổng số chunk hiện lưu trong bảng `chunks`."""
        with self.session() as session:
            stmt = select(func.count()).select_from(ChunkModel)
            if doc_id is not None:
                stmt = stmt.where(ChunkModel.doc_id == doc_id)
            if chunk_variant is not None:
                stmt = stmt.where(ChunkModel.chunk_variant == chunk_variant)
            return int(session.scalar(stmt) or 0)

    # =========================================================================
    # 4. ĐỒ THỊ QUAN HỆ PHÁP LÝ (DOCUMENT & PROVISION KNOWLEDGE GRAPH)
    # =========================================================================

    def add_document_relation(
        self,
        source_doc_id: str,
        target_doc_id: str,
        relation_type: RelationType | str,
        *,
        effective_date: str | None = None,
        end_date: str | None = None,
        description: str | None = None,
        evidence_text: str | None = None,
        confidence: float = 1.0,
    ) -> DocumentRelationModel:
        """Thêm hoặc cập nhật lũy đẳng một cạnh quan hệ pháp lý ở cấp Văn bản."""
        rel_code = RelationType(str(relation_type)).value
        clean_eff = validate_iso_date(effective_date, field_name="relation.effective_date")
        clean_end = validate_iso_date(end_date, field_name="relation.end_date")
        now = utc_now_iso()

        with self.session() as session:
            stmt = select(DocumentRelationModel).where(
                DocumentRelationModel.source_doc_id == source_doc_id,
                DocumentRelationModel.target_doc_id == target_doc_id,
                DocumentRelationModel.relation_type == rel_code,
            )
            rel = session.scalars(stmt).first()
            if rel is None:
                rel = DocumentRelationModel(
                    source_doc_id=source_doc_id,
                    target_doc_id=target_doc_id,
                    relation_type=rel_code,
                    effective_date=clean_eff,
                    end_date=clean_end,
                    description=description,
                    evidence_text=evidence_text,
                    confidence=float(confidence),
                    created_at=now,
                )
                session.add(rel)
            else:
                rel.effective_date = clean_eff
                rel.end_date = clean_end
                rel.description = description
                rel.evidence_text = evidence_text
                rel.confidence = float(confidence)
            session.flush()
            return rel

    def add_provision_relation(
        self,
        source_unit_id: str,
        target_unit_id: str,
        relation_type: RelationType | str,
        *,
        effective_date: str | None = None,
        end_date: str | None = None,
        description: str | None = None,
        evidence_text: str | None = None,
        confidence: float = 1.0,
    ) -> ProvisionRelationModel:
        """Thêm hoặc cập nhật lũy đẳng một cạnh quan hệ pháp lý ở cấp Điều/Khoản/Điểm."""
        rel_code = RelationType(str(relation_type)).value
        clean_eff = validate_iso_date(effective_date, field_name="provision_relation.effective_date")
        clean_end = validate_iso_date(end_date, field_name="provision_relation.end_date")
        now = utc_now_iso()

        with self.session() as session:
            stmt = select(ProvisionRelationModel).where(
                ProvisionRelationModel.source_unit_id == source_unit_id,
                ProvisionRelationModel.target_unit_id == target_unit_id,
                ProvisionRelationModel.relation_type == rel_code,
            )
            rel = session.scalars(stmt).first()
            if rel is None:
                rel = ProvisionRelationModel(
                    source_unit_id=source_unit_id,
                    target_unit_id=target_unit_id,
                    relation_type=rel_code,
                    effective_date=clean_eff,
                    end_date=clean_end,
                    description=description,
                    evidence_text=evidence_text,
                    confidence=float(confidence),
                    created_at=now,
                )
                session.add(rel)
            else:
                rel.effective_date = clean_eff
                rel.end_date = clean_end
                rel.description = description
                rel.evidence_text = evidence_text
                rel.confidence = float(confidence)
            session.flush()
            return rel

    def get_document_relations(
        self,
        doc_id: str,
        *,
        direction: str = "both",
        relation_type: RelationType | str | None = None,
    ) -> list[DocumentRelationModel]:
        """Truy vấn các cạnh quan hệ cấp Văn bản (`outgoing`, `incoming`, hoặc `both`)."""
        norm_dir = direction.strip().lower()
        if norm_dir not in {"outgoing", "incoming", "both"}:
            raise ValueError(f"direction phải thuộc {{'outgoing', 'incoming', 'both'}}, nhận {direction!r}")

        with self.session() as session:
            stmt = select(DocumentRelationModel)
            if norm_dir == "outgoing":
                stmt = stmt.where(DocumentRelationModel.source_doc_id == doc_id)
            elif norm_dir == "incoming":
                stmt = stmt.where(DocumentRelationModel.target_doc_id == doc_id)
            else:
                stmt = stmt.where(
                    or_(
                        DocumentRelationModel.source_doc_id == doc_id,
                        DocumentRelationModel.target_doc_id == doc_id,
                    )
                )
            if relation_type is not None:
                rel_code = RelationType(str(relation_type)).value
                stmt = stmt.where(DocumentRelationModel.relation_type == rel_code)
            stmt = stmt.order_by(DocumentRelationModel.relation_id.asc())
            return list(session.scalars(stmt).all())

    def get_provision_relations(
        self,
        unit_id: str,
        *,
        direction: str = "both",
        relation_type: RelationType | str | None = None,
    ) -> list[ProvisionRelationModel]:
        """Truy vấn các cạnh quan hệ cấp Điều/Khoản/Điểm (`outgoing`, `incoming`, hoặc `both`)."""
        norm_dir = direction.strip().lower()
        if norm_dir not in {"outgoing", "incoming", "both"}:
            raise ValueError(f"direction phải thuộc {{'outgoing', 'incoming', 'both'}}, nhận {direction!r}")

        with self.session() as session:
            stmt = select(ProvisionRelationModel)
            if norm_dir == "outgoing":
                stmt = stmt.where(ProvisionRelationModel.source_unit_id == unit_id)
            elif norm_dir == "incoming":
                stmt = stmt.where(ProvisionRelationModel.target_unit_id == unit_id)
            else:
                stmt = stmt.where(
                    or_(
                        ProvisionRelationModel.source_unit_id == unit_id,
                        ProvisionRelationModel.target_unit_id == unit_id,
                    )
                )
            if relation_type is not None:
                rel_code = RelationType(str(relation_type)).value
                stmt = stmt.where(ProvisionRelationModel.relation_type == rel_code)
            stmt = stmt.order_by(ProvisionRelationModel.relation_id.asc())
            return list(session.scalars(stmt).all())

    def upsert_legal_concept(
        self,
        concept_id: str,
        name_vi: str,
        *,
        domain_code: LegalDomain | str | None = None,
        definition_text: str | None = None,
        defining_unit_id: str | None = None,
        aliases: Sequence[str] = (),
        linked_unit_ids: Sequence[tuple[str, float] | str] = (),
    ) -> LegalConceptModel:
        """Thêm hoặc cập nhật khái niệm pháp lý chuẩn kèm liên kết tới các điều khoản liên quan."""
        resolved_domain = LegalDomain.from_v1(str(domain_code)).value if domain_code else None
        with self.session() as session:
            concept = session.get(LegalConceptModel, concept_id)
            if concept is None:
                concept = LegalConceptModel(
                    concept_id=concept_id,
                    name_vi=name_vi.strip(),
                    domain_code=resolved_domain,
                    definition_text=definition_text,
                    defining_unit_id=defining_unit_id,
                    aliases_json=list(aliases),
                )
                session.add(concept)
            else:
                concept.name_vi = name_vi.strip()
                concept.domain_code = resolved_domain
                concept.definition_text = definition_text
                concept.defining_unit_id = defining_unit_id
                concept.aliases_json = list(aliases)
            session.flush()

            for item in linked_unit_ids:
                uid, weight = (item[0], float(item[1])) if isinstance(item, tuple) else (str(item), 1.0)
                link = session.get(LegalUnitConceptModel, (uid, concept_id))
                if link is None:
                    session.add(LegalUnitConceptModel(unit_id=uid, concept_id=concept_id, weight=weight))
                else:
                    link.weight = weight
            session.flush()
            return concept

    # =========================================================================
    # 5. ĐỒNG BỘ DỮ LIỆU & QUẢN LÝ MÃ PHIÊN BẢN KHO NGỮ LIỆU (CACHE INVALIDATION)
    # =========================================================================

    def record_sync_job(
        self,
        connector_name: str,
        status: str,
        *,
        job_id: str | None = None,
        started_at: str | None = None,
        finished_at: str | None = None,
        scanned_count: int = 0,
        inserted_count: int = 0,
        updated_count: int = 0,
        skipped_count: int = 0,
        failed_count: int = 0,
        error_message: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> SyncJobModel:
        """Ghi nhận hoặc cập nhật nhật ký một phiên đồng bộ dữ liệu tự động."""
        resolved_id = (job_id or "").strip() or uuid.uuid4().hex
        now = utc_now_iso()
        resolved_started = (started_at or "").strip() or now

        with self.session() as session:
            job = session.get(SyncJobModel, resolved_id)
            if job is None:
                job = SyncJobModel(
                    job_id=resolved_id,
                    connector_name=connector_name.strip(),
                    status=status.strip(),
                    started_at=resolved_started,
                    finished_at=finished_at,
                    scanned_count=int(scanned_count),
                    inserted_count=int(inserted_count),
                    updated_count=int(updated_count),
                    skipped_count=int(skipped_count),
                    failed_count=int(failed_count),
                    error_message=error_message,
                    details_json=dict(details) if details else {},
                )
                session.add(job)
            else:
                job.connector_name = connector_name.strip()
                job.status = status.strip()
                if started_at:
                    job.started_at = resolved_started
                job.finished_at = finished_at
                job.scanned_count = int(scanned_count)
                job.inserted_count = int(inserted_count)
                job.updated_count = int(updated_count)
                job.skipped_count = int(skipped_count)
                job.failed_count = int(failed_count)
                job.error_message = error_message
                if details is not None:
                    job.details_json = dict(details)
            session.flush()
            return job

    def list_sync_jobs(
        self,
        *,
        connector_name: str | None = None,
        limit: int = 50,
    ) -> list[SyncJobModel]:
        """Lấy lịch sử các phiên đồng bộ dữ liệu từ mới nhất đến cũ nhất."""
        with self.session() as session:
            stmt = select(SyncJobModel)
            if connector_name is not None:
                stmt = stmt.where(SyncJobModel.connector_name == connector_name)
            stmt = stmt.order_by(SyncJobModel.started_at.desc(), SyncJobModel.job_id.desc()).limit(limit)
            return list(session.scalars(stmt).all())

    def get_corpus_version_hash(self) -> str:
        """Đọc mã phiên bản kho dữ liệu hiện tại phục vụ vô hiệu hóa cache nguyên tử `O(1)`."""
        with self.session() as session:
            meta = session.get(PlatformMetaModel, CORPUS_VERSION_META_KEY)
            if meta is None:
                initial = sha256_text("empty_corpus_v2")
                session.add(
                    PlatformMetaModel(
                        meta_key=CORPUS_VERSION_META_KEY,
                        meta_value=initial,
                        updated_at=utc_now_iso(),
                    )
                )
                session.flush()
                return initial
            return meta.meta_value

    def rotate_corpus_version_hash(self, *, reason: str = "manual_rotate") -> str:
        """Xoay mới `corpus_version_hash` khi kho văn bản hoặc trạng thái hiệu lực có thay đổi."""
        with self.session() as session:
            return self._rotate_hash_in_session(session, reason=reason)

    @staticmethod
    def _rotate_hash_in_session(session: Session, *, reason: str = "") -> str:
        now = utc_now_iso()
        meta = session.get(PlatformMetaModel, CORPUS_VERSION_META_KEY)
        prev = meta.meta_value if meta is not None else ""
        new_hash = sha256_text(f"{prev}|{now}|{reason}|{uuid.uuid4().hex}")
        if meta is None:
            session.add(
                PlatformMetaModel(
                    meta_key=CORPUS_VERSION_META_KEY,
                    meta_value=new_hash,
                    updated_at=now,
                )
            )
        else:
            meta.meta_value = new_hash
            meta.updated_at = now
        session.flush()
        return new_hash

    # =========================================================================
    # 6. QUẢN LÝ PHIÊN HỘI THOẠI BỀN VỮNG (CHAT SESSION & CHAT TURN CRUD)
    # =========================================================================

    def create_session(
        self,
        title: str = "Phiên tư vấn mới",
        *,
        session_id: str | None = None,
        domain_filter: LegalDomain | str | None = None,
        event_date_default: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ChatSessionModel:
        """Tạo mới một phiên hội thoại tư vấn pháp luật bền vững trên CSDL."""
        resolved_id = (session_id or "").strip() or uuid.uuid4().hex
        clean_title = (title or "").strip() or "Phiên tư vấn mới"
        clean_domain = LegalDomain.from_v1(str(domain_filter)).value if domain_filter else None
        clean_date = validate_iso_date(event_date_default, field_name="event_date_default")
        now = utc_now_iso()

        with self.session() as session:
            chat_session = ChatSessionModel(
                session_id=resolved_id,
                title=clean_title,
                is_pinned=False,
                domain_filter=clean_domain,
                event_date_default=clean_date,
                created_at=now,
                updated_at=now,
                metadata_json=dict(metadata) if metadata else {},
            )
            session.add(chat_session)
            session.flush()
            return chat_session

    def list_sessions(
        self,
        *,
        pinned_first: bool = True,
        limit: int = 100,
    ) -> list[ChatSessionModel]:
        """Liệt kê danh sách phiên hội thoại (ưu tiên phiên đã ghim và cập nhật gần nhất)."""
        with self.session() as session:
            stmt = select(ChatSessionModel)
            if pinned_first:
                stmt = stmt.order_by(
                    ChatSessionModel.is_pinned.desc(),
                    ChatSessionModel.updated_at.desc(),
                    ChatSessionModel.session_id.asc(),
                )
            else:
                stmt = stmt.order_by(
                    ChatSessionModel.updated_at.desc(),
                    ChatSessionModel.session_id.asc(),
                )
            stmt = stmt.limit(limit)
            return list(session.scalars(stmt).all())

    def get_session(self, session_id: str) -> ChatSessionModel | None:
        """Lấy thông tin một phiên hội thoại theo `session_id`."""
        with self.session() as session:
            return session.get(ChatSessionModel, session_id)

    def rename_session(self, session_id: str, title: str) -> ChatSessionModel:
        """Đổi tiêu đề phiên hội thoại và cập nhật mốc `updated_at`.

        Raises:
            KeyError: Nếu `session_id` không tồn tại.
            ValueError: Nếu tiêu đề mới để trống.
        """
        clean_title = (title or "").strip()
        if not clean_title:
            raise ValueError("Tiêu đề phiên hội thoại không được để trống.")
        with self.session() as session:
            chat_session = session.get(ChatSessionModel, session_id)
            if chat_session is None:
                raise KeyError(f"Không tìm thấy phiên hội thoại: {session_id!r}")
            chat_session.title = clean_title
            chat_session.updated_at = utc_now_iso()
            session.flush()
            return chat_session

    def toggle_pin_session(
        self,
        session_id: str,
        *,
        pinned: bool | None = None,
    ) -> ChatSessionModel:
        """Đảo trạng thái ghim (hoặc đặt giá trị cụ thể `pinned`) cho phiên hội thoại.

        Raises:
            KeyError: Nếu `session_id` không tồn tại.
        """
        with self.session() as session:
            chat_session = session.get(ChatSessionModel, session_id)
            if chat_session is None:
                raise KeyError(f"Không tìm thấy phiên hội thoại: {session_id!r}")
            chat_session.is_pinned = (not chat_session.is_pinned) if pinned is None else bool(pinned)
            chat_session.updated_at = utc_now_iso()
            session.flush()
            return chat_session

    def delete_session(self, session_id: str) -> bool:
        """Xóa phiên hội thoại và toàn bộ lượt chat trực thuộc (`ON DELETE CASCADE`).

        Returns:
            `True` nếu phiên tồn tại và đã xóa, `False` nếu không tìm thấy.
        """
        with self.session() as session:
            chat_session = session.get(ChatSessionModel, session_id)
            if chat_session is None:
                return False
            # Xóa tường minh lượt chat đảm bảo dọn sạch cả trên môi trường RDBMS tắt cascade
            session.execute(delete(ChatTurnModel).where(ChatTurnModel.session_id == session_id))
            session.delete(chat_session)
            session.flush()
            return True

    def add_turn(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        turn_id: str | None = None,
        event_date: str | None = None,
        citations: list[Any] | None = None,
        validity_notices: list[Any] | None = None,
        trace: dict[str, Any] | None = None,
        latency_ms: float | None = None,
    ) -> ChatTurnModel:
        """Thêm một lượt hỏi/đáp vào phiên hội thoại, tự đánh số thứ tự `turn_index` tuần tự.

        Raises:
            KeyError: Nếu `session_id` không tồn tại.
        """
        clean_date = validate_iso_date(event_date, field_name="turn.event_date")
        resolved_turn_id = (turn_id or "").strip() or uuid.uuid4().hex
        now = utc_now_iso()

        with self.session() as session:
            chat_session = session.get(ChatSessionModel, session_id)
            if chat_session is None:
                raise KeyError(f"Không tìm thấy phiên hội thoại: {session_id!r}")

            max_idx = session.scalar(
                select(func.max(ChatTurnModel.turn_index)).where(
                    ChatTurnModel.session_id == session_id
                )
            )
            next_idx = 0 if max_idx is None else int(max_idx) + 1

            turn = ChatTurnModel(
                turn_id=resolved_turn_id,
                session_id=session_id,
                turn_index=next_idx,
                role=role.strip(),
                content=content,
                event_date=clean_date,
                citations_json=list(citations) if citations else [],
                validity_notices_json=list(validity_notices) if validity_notices else [],
                trace_json=dict(trace) if trace else {},
                latency_ms=float(latency_ms) if latency_ms is not None else None,
                created_at=now,
            )
            session.add(turn)
            chat_session.updated_at = now
            session.flush()
            return turn

    def list_turns(self, session_id: str) -> list[ChatTurnModel]:
        """Lấy toàn bộ lịch sử lượt hỏi/đáp của một phiên theo thứ tự thời gian `turn_index`."""
        with self.session() as session:
            stmt = (
                select(ChatTurnModel)
                .where(ChatTurnModel.session_id == session_id)
                .order_by(ChatTurnModel.turn_index.asc())
            )
            return list(session.scalars(stmt).all())


__all__ = [
    "CORPUS_VERSION_META_KEY",
    "ChunkRecord",
    "DocumentBundle",
    "DomainAssignment",
    "LegalRepository",
    "SourceRecord",
    "TopicAssignment",
    "UnitRecord",
    "VersionRecord",
    "sha256_text",
    "utc_now_iso",
    "validate_iso_date",
]
