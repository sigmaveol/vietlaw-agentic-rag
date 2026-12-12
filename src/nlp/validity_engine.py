"""Động cơ quản lý hiệu lực thời gian 7 trạng thái, lịch sử phiên bản Điều/Khoản và quy chiếu VBHN (`TASK-007`).

Thực thi nghiêm ngặt các nguyên tắc pháp lý bất biến của nền tảng `vn-legal-qa`:
1. Phân tách độc lập 4 mốc thời gian: `issued_date` (ngày ban hành), `effective_date` (ngày có hiệu lực),
   `expiry_date` (ngày hết hiệu lực) và `collected_at` / `updated_at` (thời điểm thu thập / cập nhật).
2. Tuyệt đối không suy đoán hiệu lực chỉ từ `issued_date`; thiếu cả `effective_date` lẫn `source_status`
   xác thực hoặc có mâu thuẫn khoảng ngày sẽ trả về `ValidityStatus.UNKNOWN`.
3. Xét đồng thời cả 7 trạng thái (`EFFECTIVE`, `PARTIALLY_EFFECTIVE`, `NOT_YET_EFFECTIVE`, `EXPIRED`,
   `REPEALED`, `SUSPENDED`, `UNKNOWN`) trên cơ sở kết hợp trạng thái cổng chính thức, khoảng nửa mở
   `[effective_date, expiry_date)`, các cạnh tác động (`REPEALS`, `REPLACES`, `SUSPENDS`, `AMENDS`,
   `SUPPLEMENTS`) và tình trạng điều khoản con.
4. Truy vấn lịch sử phiên bản Điều/Khoản theo ngày sự việc (`resolve_unit_at_date`).
5. Truy ngược cạnh `CONSOLIDATES` từ Văn bản hợp nhất (`VAN_BAN_HOP_NHAT`) về các `VBQPPL` gốc và
   `VBQPPL` sửa đổi, bổ sung (`resolve_normative_citations`), không bao giờ coi VBHN là căn cứ độc lập.
6. Sinh thông báo cảnh báo hiệu lực tiếng Việt chuẩn xác (`build_validity_notice`, xử lý `QA_REPORT_M1` §7.2).
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import select

from src.core.exceptions import InvalidLegalDateError
from src.domain.enums import (
    DocumentGroup,
    DocumentType,
    RelationType,
    UnitLevel,
    ValidityStatus,
)
from src.storage.models import (
    DocumentModel,
    DocumentRelationModel,
    LegalUnitModel,
    ProvisionRelationModel,
)
from src.storage.repositories import LegalRepository, validate_iso_date

_UNIT_ID_STRUCT_RE = re.compile(
    r"^(?P<doc>[A-Za-z0-9_\-]+?)(?:_v\d+)?_Dieu(?P<article>[0-9]+[A-Za-zđĐ]?)"
    r"(?:_Khoan(?P<clause>[0-9]+[A-Za-zđĐ]?))?"
    r"(?:_Diem(?P<point>[0-9A-Za-zÀ-ỹđĐ]+))?$",
    re.IGNORECASE,
)
_ARTICLE_CLEAN_RE = re.compile(r"^(?:điều|khoản|điểm)\s+", re.IGNORECASE)
_PARTIAL_REPEAL_HINTS = (
    "một phần",
    "bãi bỏ điều",
    "bãi bỏ khoản",
    "bãi bỏ điểm",
    "bãi bỏ một số điều",
    "bãi bỏ chương",
    "bãi bỏ mục",
)


def _normalize_iso_date(value: str | date | None, *, field_name: str = "date") -> str | None:
    """Chuẩn hóa đối tượng `date` hoặc chuỗi ISO `YYYY-MM-DD` sang chuỗi `YYYY-MM-DD` hợp lệ."""
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    return validate_iso_date(str(value), field_name=field_name)


def _format_vi_date(iso_date: str | None) -> str:
    """Định dạng ngày hiển thị song song `DD/MM/YYYY (YYYY-MM-DD)` phục vụ người đọc và đối chiếu máy."""
    if not iso_date:
        return "chưa xác định"
    parts = iso_date.split("-")
    if len(parts) == 3:
        return f"{parts[2]}/{parts[1]}/{parts[0]} ({iso_date})"
    return iso_date


def _get_attr_or_key(obj: Any, *names: str, default: Any = None) -> Any:
    """Đọc thuộc tính từ ORM model / dataclass hoặc khóa từ `dict` một cách đồng nhất."""
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        for name in names:
            if name in obj and obj[name] is not None:
                return obj[name]
        return default
    for name in names:
        if hasattr(obj, name):
            val = getattr(obj, name)
            if val is not None:
                return val
    return default


def _is_partial_repeal_relation(rel_obj: Any) -> bool:
    """Kiểm tra cạnh `REPEALS` ở cấp văn bản có phải chỉ bãi bỏ một phần điều khoản hay không."""
    scope = str(_get_attr_or_key(rel_obj, "scope", default="") or "").strip().lower()
    if scope == "partial":
        return True
    desc = str(_get_attr_or_key(rel_obj, "description", "evidence_text", default="") or "").lower()
    return any(hint in desc for hint in _PARTIAL_REPEAL_HINTS)


@dataclass(frozen=True)
class TemporalMetadata:
    """Bốn mốc thời gian pháp lý độc lập của một văn bản hoặc đơn vị điều khoản."""

    issued_date: str | None = None
    effective_date: str | None = None
    expiry_date: str | None = None
    collected_at: str | None = None
    updated_at: str | None = None


@dataclass(frozen=True)
class AffectingRelationInfo:
    """Thông tin tóm tắt về một cạnh quan hệ làm biến đổi hiệu lực tại ngày tham chiếu."""

    source_id: str
    target_id: str
    relation_type: RelationType
    effective_date: str | None = None
    end_date: str | None = None
    source_official_number: str | None = None
    source_title: str | None = None
    description: str | None = None
    is_partial: bool = False


@dataclass(frozen=True)
class ValidityAssessment:
    """Kết quả đánh giá trạng thái hiệu lực toàn diện tại thời điểm tham chiếu."""

    target_id: str
    status: ValidityStatus
    is_active: bool
    reference_date: str
    is_current_lookup: bool
    temporal: TemporalMetadata
    source_status: ValidityStatus = ValidityStatus.UNKNOWN
    affecting_relations: list[AffectingRelationInfo] = field(default_factory=list)
    affected_unit_ids: list[str] = field(default_factory=list)
    has_conflict: bool = False
    notice: str | None = None
    reasoning: str = ""

    @property
    def issued_date(self) -> str | None:
        """Ngày ban hành văn bản/điều khoản."""
        return self.temporal.issued_date

    @property
    def effective_date(self) -> str | None:
        """Ngày bắt đầu có hiệu lực."""
        return self.temporal.effective_date

    @property
    def expiry_date(self) -> str | None:
        """Ngày hết hiệu lực."""
        return self.temporal.expiry_date

    @property
    def collected_at(self) -> str | None:
        """Thời điểm thu thập bản ghi vào hệ thống."""
        return self.temporal.collected_at

    @property
    def updated_at(self) -> str | None:
        """Thời điểm cập nhật bản ghi gần nhất trên hệ thống."""
        return self.temporal.updated_at

    def to_dict(self) -> dict[str, Any]:
        """Tuần tự hóa kết quả đánh giá sang từ điển JSON chuẩn."""
        payload = asdict(self)
        payload["status"] = self.status.value
        payload["source_status"] = self.source_status.value
        payload["affecting_relations"] = [
            {
                **asdict(r),
                "relation_type": r.relation_type.value,
            }
            for r in self.affecting_relations
        ]
        return payload


@dataclass(frozen=True)
class ResolvedUnitVersion:
    """Phiên bản điều khoản (Điều/Khoản/Điểm) được phân giải tại một mốc thời gian sự việc."""

    unit_id: str
    canonical_unit_key: str
    doc_id: str
    version_id: str | None
    level: UnitLevel
    number: str
    title: str | None
    text: str
    status: ValidityStatus
    is_active: bool
    event_date: str
    effective_from: str | None = None
    effective_to: str | None = None
    amended_by_doc_id: str | None = None
    amended_by_official_number: str | None = None
    amended_by_title: str | None = None
    affecting_doc_id: str | None = None
    affecting_official_number: str | None = None
    affecting_relations: list[AffectingRelationInfo] = field(default_factory=list)
    notice: str | None = None
    reasoning: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Tuần tự hóa phiên bản điều khoản sang từ điển JSON."""
        payload = asdict(self)
        payload["level"] = self.level.value
        payload["status"] = self.status.value
        payload["affecting_relations"] = [
            {
                **asdict(r),
                "relation_type": r.relation_type.value,
            }
            for r in self.affecting_relations
        ]
        return payload


@dataclass(frozen=True)
class NormativeCitation:
    """Căn cứ VBQPPL chính thức (gốc hoặc sửa đổi, bổ sung) dùng cho trích dẫn pháp lý chuẩn."""

    doc_id: str
    official_number: str
    title: str
    doc_group: DocumentGroup
    doc_type: DocumentType
    is_normative: bool
    citation_role: str  # "ORIGINAL" hoặc "AMENDMENT"
    issued_date: str | None = None
    effective_date: str | None = None
    expiry_date: str | None = None
    validity_status: ValidityStatus = ValidityStatus.UNKNOWN
    resolved_from_vbh_id: str | None = None
    citation_label: str = ""

    @property
    def is_original(self) -> bool:
        """Trả về `True` nếu đây là VBQPPL gốc được sửa đổi/hợp nhất."""
        return self.citation_role == "ORIGINAL"

    def to_dict(self) -> dict[str, Any]:
        """Tuần tự hóa căn cứ trích dẫn sang từ điển JSON."""
        payload = asdict(self)
        payload["doc_group"] = self.doc_group.value
        payload["doc_type"] = self.doc_type.value
        payload["validity_status"] = self.validity_status.value
        return payload


def extract_temporal_metadata(record: Any) -> TemporalMetadata:
    """Trích xuất và kiểm tra định dạng 4 mốc thời gian pháp lý độc lập từ bản ghi bất kỳ.

    Tuyệt đối không gán chéo `collected_at`/`updated_at` hay `issued_date` sang `effective_date`.
    """
    raw_issued = _get_attr_or_key(record, "issued_date")
    raw_effective = _get_attr_or_key(record, "effective_date", "effective_from", "valid_from")
    raw_expiry = _get_attr_or_key(record, "expiry_date", "effective_to", "valid_to")
    raw_collected = _get_attr_or_key(record, "collected_at")
    raw_updated = _get_attr_or_key(record, "updated_at")

    return TemporalMetadata(
        issued_date=_normalize_iso_date(raw_issued, field_name="issued_date"),
        effective_date=_normalize_iso_date(raw_effective, field_name="effective_date"),
        expiry_date=_normalize_iso_date(raw_expiry, field_name="expiry_date"),
        collected_at=str(raw_collected).strip() if raw_collected else None,
        updated_at=str(raw_updated).strip() if raw_updated else None,
    )


class ValidityEngine:
    """Động cơ kiểm định hiệu lực thời gian 7 trạng thái, phiên bản Điều/Khoản và quy chiếu VBHN.

    Hoạt động linh hoạt ở cả hai chế độ:
    - Độc lập trên bộ nhớ (truyền trực tiếp `dict`, dataclass hoặc ORM instance).
    - Kết nối trực tiếp `LegalRepository` (tự động truy vấn bảng `documents`, `legal_units`,
      `document_relations` và `legal_provisions_relations`).
    """

    def __init__(
        self,
        repository: LegalRepository | None = None,
        *,
        repo: LegalRepository | None = None,
        default_today: str | date | None = None,
    ) -> None:
        """Khởi tạo `ValidityEngine`.

        Args:
            repository: Thể hiện `LegalRepository` tùy chọn để tự động tra cứu CSDL.
            repo: Bí danh từ khóa tương đương `repository`.
            default_today: Ngày tham chiếu mặc định `YYYY-MM-DD` dùng thay `date.today()` khi kiểm thử.
        """
        self.repository: LegalRepository | None = repository or repo
        self.default_today: str | None = _normalize_iso_date(
            default_today, field_name="default_today"
        )

    def _resolve_ref_date(
        self,
        explicit_date: str | date | None,
        today: str | date | None,
    ) -> tuple[str, bool]:
        """Xác định ngày tham chiếu `YYYY-MM-DD` và cờ `is_current_lookup`."""
        if explicit_date is not None:
            cleaned = _normalize_iso_date(explicit_date, field_name="ref_date")
            if cleaned is not None:
                return cleaned, False
        if today is not None:
            resolved_today = _normalize_iso_date(today, field_name="today")
            if resolved_today is not None:
                return resolved_today, True
        if self.default_today is not None:
            return self.default_today, True
        return date.today().isoformat(), True

    def _fetch_document(
        self,
        doc_or_id: Any,
        documents_map: Mapping[str, Any] | None = None,
    ) -> Any:
        """Lấy đối tượng văn bản từ tham số truyền vào, bản đồ trên RAM hoặc `LegalRepository`."""
        if not isinstance(doc_or_id, str):
            return doc_or_id
        if documents_map and doc_or_id in documents_map:
            return documents_map[doc_or_id]
        if self.repository is not None:
            doc = self.repository.get_document(doc_or_id)
            if doc is not None:
                return doc
        raise KeyError(f"Không tìm thấy văn bản pháp luật với doc_id={doc_or_id!r}.")

    def _fetch_doc_incoming_relations(self, doc_id: str) -> list[DocumentRelationModel]:
        """Lấy toàn bộ cạnh quan hệ hướng vào `doc_id` từ `LegalRepository`."""
        if self.repository is None or not doc_id:
            return []
        return self.repository.get_document_relations(doc_id, direction="incoming")

    def _fetch_doc_unit_impacts_from_repo(
        self,
        doc_id: str,
        ref_date: str,
    ) -> tuple[list[LegalUnitModel], list[ProvisionRelationModel]]:
        """Truy vấn 1 lượt danh sách đơn vị điều khoản và cạnh quan hệ cấp điều khoản của văn bản."""
        if self.repository is None or not doc_id:
            return [], []
        units = self.repository.get_document_units(doc_id)
        if not units:
            return [], []
        with self.repository.session() as session:
            stmt = (
                select(ProvisionRelationModel)
                .join(
                    LegalUnitModel,
                    ProvisionRelationModel.target_unit_id == LegalUnitModel.unit_id,
                )
                .where(LegalUnitModel.doc_id == doc_id)
                .order_by(ProvisionRelationModel.relation_id.asc())
            )
            prov_rels = list(session.scalars(stmt).all())
        return units, prov_rels

    def _enrich_relation_info(
        self,
        raw_rel: Any,
        *,
        default_target_id: str = "",
        documents_map: Mapping[str, Any] | None = None,
    ) -> AffectingRelationInfo | None:
        """Chuẩn hóa bản ghi quan hệ sang `AffectingRelationInfo` kèm số hiệu văn bản tác động."""
        raw_type = _get_attr_or_key(raw_rel, "relation_type")
        if not raw_type:
            return None
        try:
            rel_type = RelationType(str(raw_type))
        except ValueError:
            return None

        source_id = str(
            _get_attr_or_key(raw_rel, "source_doc_id", "source_unit_id", "source_id", default="")
        ).strip()
        target_id = str(
            _get_attr_or_key(
                raw_rel,
                "target_doc_id",
                "target_unit_id",
                "target_id",
                default=default_target_id,
            )
        ).strip()
        eff = _normalize_iso_date(
            _get_attr_or_key(raw_rel, "effective_date"),
            field_name="relation.effective_date",
        )
        end = _normalize_iso_date(
            _get_attr_or_key(raw_rel, "end_date"),
            field_name="relation.end_date",
        )
        desc = _get_attr_or_key(raw_rel, "description", "evidence_text")

        src_official = _get_attr_or_key(raw_rel, "source_official_number")
        src_title = _get_attr_or_key(raw_rel, "source_title")
        if (not src_official or not src_title) and source_id:
            # Suy ra doc_id từ source_id (nếu source_id là unit_id có dạng DOC_Dieu...)
            m_unit = _UNIT_ID_STRUCT_RE.match(source_id)
            candidate_doc_id = m_unit.group("doc") if m_unit else source_id
            src_doc = None
            if documents_map and candidate_doc_id in documents_map:
                src_doc = documents_map[candidate_doc_id]
            elif self.repository is not None:
                src_doc = self.repository.get_document(candidate_doc_id)
            if src_doc is not None:
                src_official = src_official or _get_attr_or_key(src_doc, "official_number")
                src_title = src_title or _get_attr_or_key(src_doc, "title")

        return AffectingRelationInfo(
            source_id=source_id,
            target_id=target_id,
            relation_type=rel_type,
            effective_date=eff,
            end_date=end,
            source_official_number=str(src_official) if src_official else None,
            source_title=str(src_title) if src_title else None,
            description=str(desc) if desc else None,
            is_partial=(rel_type is RelationType.REPEALS and _is_partial_repeal_relation(raw_rel)),
        )

    @staticmethod
    def _is_relation_active_at(
        rel: AffectingRelationInfo,
        ref_date: str,
        *,
        is_current_lookup: bool,
    ) -> bool:
        """Kiểm tra cạnh quan hệ pháp lý đã phát sinh hiệu lực tại `ref_date` hay chưa."""
        if not rel.relation_type.affects_validity:
            return False

        if rel.relation_type is RelationType.SUSPENDS:
            if rel.effective_date is None and not is_current_lookup:
                return False
            starts_ok = rel.effective_date is None or rel.effective_date <= ref_date
            ends_ok = rel.end_date is None or ref_date < rel.end_date
            return starts_ok and ends_ok

        # Đối với REPEALS, REPLACES, AMENDS, SUPPLEMENTS:
        if rel.effective_date is not None:
            return rel.effective_date <= ref_date
        # Nếu cạnh không ghi ngày hiệu lực cụ thể, chỉ áp dụng khi tra cứu hiện hành
        return is_current_lookup

    # =========================================================================
    # 1. ĐÁNH GIÁ HIỆU LỰC 7 TRẠNG THÁI (CẤP VĂN BẢN & CẤP ĐƠN VỊ ĐIỀU KHOẢN)
    # =========================================================================

    def evaluate_validity(
        self,
        target: str | DocumentModel | LegalUnitModel | Mapping[str, Any],
        *,
        ref_date: str | date | None = None,
        at_date: str | date | None = None,
        event_date: str | date | None = None,
        today: str | date | None = None,
        relations: Sequence[Any] | None = None,
        child_units: Sequence[Any] | None = None,
        documents: Mapping[str, Any] | None = None,
    ) -> ValidityAssessment:
        """Đánh giá trạng thái hiệu lực (1 trong 7 giá trị `ValidityStatus`) của văn bản hoặc điều khoản.

        Args:
            target: `doc_id`/`unit_id`, ORM model hoặc `dict` mô tả văn bản/điều khoản.
            ref_date: Ngày tham chiếu ISO `YYYY-MM-DD` (`None` = tra cứu hiệu lực hiện hành).
            at_date: Bí danh tương đương `ref_date`.
            event_date: Bí danh tương đương `ref_date`.
            today: Ngày hiện tại giả lập `YYYY-MM-DD` phục vụ kiểm thử tất định khi `ref_date=None`.
            relations: Danh sách cạnh quan hệ hướng vào đối tượng (nếu chạy chế độ độc lập ngoài DB).
            child_units: Danh sách điều khoản con của văn bản (để phát hiện `PARTIALLY_EFFECTIVE`).
            documents: Bản đồ văn bản phụ trợ trên bộ nhớ.

        Returns:
            Đối tượng `ValidityAssessment` chứa trạng thái, cờ `is_active`, cảnh báo và giải thích.
        """
        chosen_date = ref_date if ref_date is not None else (at_date if at_date is not None else event_date)
        if isinstance(target, LegalUnitModel) or (
            isinstance(target, Mapping) and "unit_id" in target and "doc_id" in target and "level" in target
        ):
            return self.evaluate_unit_validity(
                target,
                ref_date=chosen_date,
                today=today,
                relations=relations,
                documents=documents,
            )
        if isinstance(target, str) and self.repository is not None:
            doc = self.repository.get_document(target)
            if doc is not None:
                return self.evaluate_document_validity(
                    doc,
                    ref_date=chosen_date,
                    today=today,
                    relations=relations,
                    child_units=child_units,
                    documents=documents,
                )
            unit = self.repository.get_unit(target)
            if unit is not None:
                return self.evaluate_unit_validity(
                    unit,
                    ref_date=chosen_date,
                    today=today,
                    relations=relations,
                    documents=documents,
                )
        return self.evaluate_document_validity(
            target,
            ref_date=chosen_date,
            today=today,
            relations=relations,
            child_units=child_units,
            documents=documents,
        )

    def evaluate_document_validity(
        self,
        doc_or_id: str | DocumentModel | Mapping[str, Any],
        *,
        ref_date: str | date | None = None,
        at_date: str | date | None = None,
        event_date: str | date | None = None,
        today: str | date | None = None,
        relations: Sequence[Any] | None = None,
        child_units: Sequence[Any] | None = None,
        documents: Mapping[str, Any] | None = None,
    ) -> ValidityAssessment:
        """Đánh giá hiệu lực cấp Văn bản theo 7 trạng thái chuẩn tại thời điểm tham chiếu."""
        chosen_date = ref_date if ref_date is not None else (at_date if at_date is not None else event_date)
        resolved_ref, is_current = self._resolve_ref_date(chosen_date, today)

        doc = self._fetch_document(doc_or_id, documents)
        doc_id = str(_get_attr_or_key(doc, "doc_id", "id", default="UNKNOWN_DOC"))
        title = str(_get_attr_or_key(doc, "title", "document", default=doc_id))
        official_number = str(_get_attr_or_key(doc, "official_number", "number", default=""))
        raw_group = _get_attr_or_key(doc, "doc_group", default=DocumentGroup.VBQPPL.value)
        is_consolidated = str(raw_group) == DocumentGroup.VAN_BAN_HOP_NHAT.value

        temporal = extract_temporal_metadata(doc)
        raw_status = _get_attr_or_key(doc, "source_status", "validity_status", "status")
        source_status = ValidityStatus.from_source_label(str(raw_status) if raw_status is not None else None)

        # 1. Thu thập các cạnh tác động cấp văn bản
        raw_rels = (
            list(relations)
            if relations is not None
            else self._fetch_doc_incoming_relations(doc_id)
        )
        parsed_rels = [
            r
            for r in (
                self._enrich_relation_info(item, default_target_id=doc_id, documents_map=documents)
                for item in raw_rels
            )
            if r is not None
        ]
        active_rels = [
            r
            for r in parsed_rels
            if self._is_relation_active_at(r, resolved_ref, is_current_lookup=is_current)
        ]

        # 2. Thu thập biến động ở cấp điều khoản con (nếu có)
        prov_rels: list[ProvisionRelationModel] = []
        if child_units is not None:
            units_list = list(child_units)
        else:
            units_list, prov_rels = self._fetch_doc_unit_impacts_from_repo(doc_id, resolved_ref)

        affected_units: list[str] = []
        repealed_units_count = 0
        total_leaf_or_article_units = 0

        for u in units_list:
            u_id = str(_get_attr_or_key(u, "unit_id", default=""))
            u_level = str(_get_attr_or_key(u, "level", default=""))
            if u_level in {UnitLevel.ARTICLE.value, UnitLevel.CLAUSE.value}:
                total_leaf_or_article_units += 1
            u_status = ValidityStatus.from_source_label(
                str(_get_attr_or_key(u, "validity_status", "status", default=""))
            )
            u_eff_from = _normalize_iso_date(
                _get_attr_or_key(u, "effective_from", "effective_date"),
                field_name="unit.effective_from",
            )
            u_eff_to = _normalize_iso_date(
                _get_attr_or_key(u, "effective_to", "expiry_date"),
                field_name="unit.effective_to",
            )
            u_amended_by = _get_attr_or_key(u, "amended_by_doc_id")

            is_u_repealed_or_expired = False
            if u_eff_to is not None and u_eff_to <= resolved_ref:
                if temporal.expiry_date is None or u_eff_to < temporal.expiry_date:
                    is_u_repealed_or_expired = True
            elif is_current and u_status in {ValidityStatus.REPEALED, ValidityStatus.EXPIRED}:
                is_u_repealed_or_expired = True

            is_u_amended = False
            if u_amended_by and (u_eff_from is None or u_eff_from <= resolved_ref):
                # Bỏ qua trường hợp toàn văn bản bị thay thế đồng bộ cùng ngày hết hiệu lực
                if temporal.expiry_date is None or resolved_ref < temporal.expiry_date:
                    if is_current or (u_eff_to is not None and u_eff_to <= resolved_ref):
                        is_u_amended = True

            if is_u_repealed_or_expired:
                if u_level in {UnitLevel.ARTICLE.value, UnitLevel.CLAUSE.value}:
                    repealed_units_count += 1
                if u_id and u_id not in affected_units:
                    affected_units.append(u_id)
            elif is_u_amended or (is_current and u_status is ValidityStatus.PARTIALLY_EFFECTIVE):
                if u_id and u_id not in affected_units:
                    affected_units.append(u_id)

        for pr in prov_rels:
            pr_info = self._enrich_relation_info(pr, documents_map=documents)
            if pr_info is not None and self._is_relation_active_at(
                pr_info, resolved_ref, is_current_lookup=is_current
            ):
                if pr_info.target_id and pr_info.target_id not in affected_units:
                    affected_units.append(pr_info.target_id)
                if pr_info not in active_rels:
                    active_rels.append(pr_info)

        # 3. Kiểm tra mâu thuẫn dữ liệu ngày tháng -> UNKNOWN
        if (
            temporal.effective_date is not None
            and temporal.expiry_date is not None
            and temporal.expiry_date < temporal.effective_date
        ):
            reason = (
                f"Mâu thuẫn dữ liệu thời gian của {doc_id}: expiry_date ({temporal.expiry_date}) "
                f"< effective_date ({temporal.effective_date}) -> UNKNOWN."
            )
            return self._finalize_assessment(
                target_id=doc_id,
                title=title,
                official_number=official_number,
                status=ValidityStatus.UNKNOWN,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                affected_unit_ids=affected_units,
                has_conflict=True,
                is_consolidated=is_consolidated,
                reasoning=reason,
            )

        if (
            temporal.issued_date is not None
            and temporal.expiry_date is not None
            and temporal.expiry_date < temporal.issued_date
        ):
            reason = (
                f"Mâu thuẫn dữ liệu thời gian của {doc_id}: expiry_date ({temporal.expiry_date}) "
                f"< issued_date ({temporal.issued_date}) -> UNKNOWN."
            )
            return self._finalize_assessment(
                target_id=doc_id,
                title=title,
                official_number=official_number,
                status=ValidityStatus.UNKNOWN,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                affected_unit_ids=affected_units,
                has_conflict=True,
                is_consolidated=is_consolidated,
                reasoning=reason,
            )

        # 4. Xét cạnh bãi bỏ toàn bộ (REPEALS) hoặc thay thế toàn bộ (REPLACES) cấp văn bản
        doc_level_whole_repeals = [
            r
            for r in active_rels
            if r.target_id == doc_id and r.relation_type is RelationType.REPEALS and not r.is_partial
        ]
        doc_level_replaces = [
            r
            for r in active_rels
            if r.target_id == doc_id and r.relation_type is RelationType.REPLACES
        ]

        if doc_level_whole_repeals:
            by_str = ", ".join(r.source_official_number or r.source_id for r in doc_level_whole_repeals)
            return self._finalize_assessment(
                target_id=doc_id,
                title=title,
                official_number=official_number,
                status=ValidityStatus.REPEALED,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                affected_unit_ids=affected_units,
                is_consolidated=is_consolidated,
                reasoning=f"Văn bản {doc_id} đã bị bãi bỏ toàn bộ tại ngày {resolved_ref} bởi {by_str}.",
            )

        # 5. Xét trường hợp chưa tới ngày có hiệu lực (NOT_YET_EFFECTIVE)
        if temporal.effective_date is not None and resolved_ref < temporal.effective_date:
            return self._finalize_assessment(
                target_id=doc_id,
                title=title,
                official_number=official_number,
                status=ValidityStatus.NOT_YET_EFFECTIVE,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                affected_unit_ids=affected_units,
                is_consolidated=is_consolidated,
                reasoning=(
                    f"Tại mốc {resolved_ref}, văn bản {doc_id} chưa tới ngày có hiệu lực "
                    f"(effective_date={temporal.effective_date})."
                ),
            )

        if temporal.effective_date is None and is_current and source_status is ValidityStatus.NOT_YET_EFFECTIVE:
            return self._finalize_assessment(
                target_id=doc_id,
                title=title,
                official_number=official_number,
                status=ValidityStatus.NOT_YET_EFFECTIVE,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                affected_unit_ids=affected_units,
                is_consolidated=is_consolidated,
                reasoning=f"Nguồn chính thức ghi nhận {doc_id} ở trạng thái Chưa có hiệu lực.",
            )

        # 6. Xét hết hiệu lực theo expiry_date hoặc bị thay thế bởi văn bản mới (REPLACES)
        if doc_level_replaces:
            by_str = ", ".join(r.source_official_number or r.source_id for r in doc_level_replaces)
            return self._finalize_assessment(
                target_id=doc_id,
                title=title,
                official_number=official_number,
                status=ValidityStatus.EXPIRED,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                affected_unit_ids=affected_units,
                is_consolidated=is_consolidated,
                reasoning=f"Văn bản {doc_id} đã hết hiệu lực do bị thay thế bởi {by_str} tại mốc {resolved_ref}.",
            )

        if temporal.expiry_date is not None and temporal.expiry_date <= resolved_ref:
            end_status = (
                ValidityStatus.REPEALED
                if source_status is ValidityStatus.REPEALED
                else ValidityStatus.EXPIRED
            )
            return self._finalize_assessment(
                target_id=doc_id,
                title=title,
                official_number=official_number,
                status=end_status,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                affected_unit_ids=affected_units,
                is_consolidated=is_consolidated,
                reasoning=(
                    f"Tại mốc {resolved_ref}, văn bản {doc_id} đã vượt qua mốc kết thúc hiệu lực "
                    f"(expiry_date={temporal.expiry_date}) -> {end_status.value}."
                ),
            )

        # 7. Xét trạng thái REPEALED / EXPIRED từ nguồn chính thức khi thiếu ngày hết hiệu lực tường minh
        if source_status in {ValidityStatus.REPEALED, ValidityStatus.EXPIRED} and temporal.expiry_date is None:
            if is_current:
                return self._finalize_assessment(
                    target_id=doc_id,
                    title=title,
                    official_number=official_number,
                    status=source_status,
                    reference_date=resolved_ref,
                    is_current_lookup=is_current,
                    temporal=temporal,
                    source_status=source_status,
                    affecting_relations=active_rels,
                    affected_unit_ids=affected_units,
                    is_consolidated=is_consolidated,
                    reasoning=(
                        f"Nguồn chính thức xác nhận {doc_id} mang trạng thái {source_status.value} "
                        "khi tra cứu hiện hành."
                    ),
                )
            # Khi tra cứu lùi ngày quá khứ nhưng văn bản đã hết hiệu lực/bãi bỏ mà không rõ ngày kết thúc -> UNKNOWN
            return self._finalize_assessment(
                target_id=doc_id,
                title=title,
                official_number=official_number,
                status=ValidityStatus.UNKNOWN,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                affected_unit_ids=affected_units,
                is_consolidated=is_consolidated,
                reasoning=(
                    f"Văn bản {doc_id} có source_status={source_status.value} nhưng thiếu expiry_date "
                    f"và cạnh quan hệ có ngày hiệu lực nên không thể suy đoán trạng thái tại ngày lịch sử {resolved_ref}."
                ),
            )

        # 8. Xét trạng thái tạm ngưng / đình chỉ hiệu lực (SUSPENDED)
        doc_level_suspends = [
            r
            for r in active_rels
            if r.target_id == doc_id and r.relation_type is RelationType.SUSPENDS
        ]
        if doc_level_suspends or (is_current and source_status is ValidityStatus.SUSPENDED):
            return self._finalize_assessment(
                target_id=doc_id,
                title=title,
                official_number=official_number,
                status=ValidityStatus.SUSPENDED,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                affected_unit_ids=affected_units,
                is_consolidated=is_consolidated,
                reasoning=f"Văn bản {doc_id} đang trong thời gian ngưng/đình chỉ hiệu lực tại mốc {resolved_ref}.",
            )

        # 9. Không suy đoán hiệu lực chỉ từ issued_date khi thiếu effective_date
        if temporal.effective_date is None:
            if not is_current:
                return self._finalize_assessment(
                    target_id=doc_id,
                    title=title,
                    official_number=official_number,
                    status=ValidityStatus.UNKNOWN,
                    reference_date=resolved_ref,
                    is_current_lookup=is_current,
                    temporal=temporal,
                    source_status=source_status,
                    affecting_relations=active_rels,
                    affected_unit_ids=affected_units,
                    is_consolidated=is_consolidated,
                    reasoning=(
                        f"Thiếu effective_date cho {doc_id}; tuyệt đối không suy đoán hiệu lực lịch sử "
                        f"tại {resolved_ref} chỉ từ issued_date ({temporal.issued_date})."
                    ),
                )
            if source_status is ValidityStatus.UNKNOWN:
                return self._finalize_assessment(
                    target_id=doc_id,
                    title=title,
                    official_number=official_number,
                    status=ValidityStatus.UNKNOWN,
                    reference_date=resolved_ref,
                    is_current_lookup=is_current,
                    temporal=temporal,
                    source_status=source_status,
                    affecting_relations=active_rels,
                    affected_unit_ids=affected_units,
                    is_consolidated=is_consolidated,
                    reasoning=(
                        f"Văn bản {doc_id} chỉ có issued_date={temporal.issued_date}, thiếu cả "
                        "effective_date lẫn source_status rõ ràng -> trả UNKNOWN (không suy đoán)."
                    ),
                )
            if temporal.issued_date is not None and temporal.issued_date > resolved_ref:
                return self._finalize_assessment(
                    target_id=doc_id,
                    title=title,
                    official_number=official_number,
                    status=ValidityStatus.UNKNOWN,
                    reference_date=resolved_ref,
                    is_current_lookup=is_current,
                    temporal=temporal,
                    source_status=source_status,
                    affecting_relations=active_rels,
                    affected_unit_ids=affected_units,
                    has_conflict=True,
                    is_consolidated=is_consolidated,
                    reasoning=(
                        f"Mâu thuẫn dữ liệu của {doc_id}: source_status={source_status.value} nhưng "
                        f"issued_date ({temporal.issued_date}) > ngày tham chiếu ({resolved_ref}) và thiếu effective_date."
                    ),
                )

        # 10. Xét trường hợp toàn bộ các điều khoản con đều đã bị bãi bỏ
        if total_leaf_or_article_units > 0 and repealed_units_count >= total_leaf_or_article_units:
            return self._finalize_assessment(
                target_id=doc_id,
                title=title,
                official_number=official_number,
                status=ValidityStatus.REPEALED,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                affected_unit_ids=affected_units,
                is_consolidated=is_consolidated,
                reasoning=f"Toàn bộ {repealed_units_count} đơn vị điều khoản của {doc_id} đã bị bãi bỏ.",
            )

        # 11. Xét hiệu lực một phần (PARTIALLY_EFFECTIVE): có cạnh AMENDS / SUPPLEMENTS / REPEALS một phần
        # hoặc có điều khoản con bị sửa đổi/bãi bỏ một phần, hoặc nguồn chính thức báo PARTIALLY_EFFECTIVE
        partial_rels = [
            r
            for r in active_rels
            if r.relation_type in {RelationType.AMENDS, RelationType.SUPPLEMENTS}
            or (r.relation_type is RelationType.REPEALS and r.is_partial)
        ]
        if (
            partial_rels
            or bool(affected_units)
            or (is_current and source_status is ValidityStatus.PARTIALLY_EFFECTIVE)
        ):
            reasons_detail: list[str] = []
            if partial_rels:
                by_docs = ", ".join(
                    dict.fromkeys(r.source_official_number or r.source_id for r in partial_rels)
                )
                reasons_detail.append(f"cạnh sửa đổi/bổ sung/bãi bỏ một phần từ {by_docs}")
            if affected_units:
                reasons_detail.append(f"{len(affected_units)} đơn vị điều khoản con biến động")
            if is_current and source_status is ValidityStatus.PARTIALLY_EFFECTIVE and not reasons_detail:
                reasons_detail.append("trạng thái nguồn chính thức PARTIALLY_EFFECTIVE")

            return self._finalize_assessment(
                target_id=doc_id,
                title=title,
                official_number=official_number,
                status=ValidityStatus.PARTIALLY_EFFECTIVE,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                affected_unit_ids=affected_units,
                is_consolidated=is_consolidated,
                reasoning=(
                    f"Văn bản {doc_id} còn hiệu lực một phần tại mốc {resolved_ref} do "
                    + ", ".join(reasons_detail)
                    + "."
                ),
            )

        # 12. Còn hiệu lực toàn vẹn (EFFECTIVE)
        return self._finalize_assessment(
            target_id=doc_id,
            title=title,
            official_number=official_number,
            status=ValidityStatus.EFFECTIVE,
            reference_date=resolved_ref,
            is_current_lookup=is_current,
            temporal=temporal,
            source_status=source_status,
            affecting_relations=active_rels,
            affected_unit_ids=affected_units,
            is_consolidated=is_consolidated,
            reasoning=(
                f"Văn bản {doc_id} đang có hiệu lực toàn bộ tại mốc {resolved_ref} "
                f"(effective_date={temporal.effective_date}, expiry_date={temporal.expiry_date})."
            ),
        )

    def evaluate_unit_validity(
        self,
        unit_or_id: str | LegalUnitModel | Mapping[str, Any],
        *,
        ref_date: str | date | None = None,
        at_date: str | date | None = None,
        event_date: str | date | None = None,
        today: str | date | None = None,
        relations: Sequence[Any] | None = None,
        parent_doc: Any = None,
        documents: Mapping[str, Any] | None = None,
    ) -> ValidityAssessment:
        """Đánh giá hiệu lực của một đơn vị điều khoản (Điều/Khoản/Điểm) tại mốc tham chiếu."""
        chosen_date = ref_date if ref_date is not None else (at_date if at_date is not None else event_date)
        resolved_ref, is_current = self._resolve_ref_date(chosen_date, today)

        if isinstance(unit_or_id, str):
            if self.repository is None:
                raise KeyError(
                    f"Cần cung cấp LegalRepository hoặc đối tượng đơn vị điều khoản cho unit_id={unit_or_id!r}."
                )
            unit = self.repository.get_unit(unit_or_id)
            if unit is None:
                raise KeyError(f"Không tìm thấy đơn vị pháp lý với unit_id={unit_or_id!r}.")
        else:
            unit = unit_or_id

        unit_id = str(_get_attr_or_key(unit, "unit_id", default="UNKNOWN_UNIT"))
        doc_id = str(_get_attr_or_key(unit, "doc_id", default=""))
        p_doc = parent_doc
        if p_doc is None and doc_id:
            try:
                p_doc = self._fetch_document(doc_id, documents)
            except KeyError:
                p_doc = None

        unit_temporal = extract_temporal_metadata(unit)
        doc_temporal = extract_temporal_metadata(p_doc) if p_doc is not None else TemporalMetadata()
        merged_temporal = TemporalMetadata(
            issued_date=unit_temporal.issued_date or doc_temporal.issued_date,
            effective_date=unit_temporal.effective_date or doc_temporal.effective_date,
            expiry_date=unit_temporal.expiry_date or doc_temporal.expiry_date,
            collected_at=unit_temporal.collected_at or doc_temporal.collected_at,
            updated_at=unit_temporal.updated_at or doc_temporal.updated_at,
        )

        raw_u_status = _get_attr_or_key(unit, "validity_status", "status")
        source_status = ValidityStatus.from_source_label(
            str(raw_u_status) if raw_u_status is not None else None
        )

        raw_rels = (
            list(relations)
            if relations is not None
            else (
                self.repository.get_provision_relations(unit_id, direction="incoming")
                if self.repository is not None
                else []
            )
        )
        # Kế thừa thêm các cạnh toàn văn bản (REPEALS, REPLACES, SUSPENDS) từ văn bản cha nếu có
        if doc_id and self.repository is not None and relations is None:
            for d_rel in self._fetch_doc_incoming_relations(doc_id):
                if d_rel.relation_type in {
                    RelationType.REPEALS.value,
                    RelationType.REPLACES.value,
                    RelationType.SUSPENDS.value,
                } and not _is_partial_repeal_relation(d_rel):
                    raw_rels.append(d_rel)

        parsed_rels = [
            r
            for r in (
                self._enrich_relation_info(item, default_target_id=unit_id, documents_map=documents)
                for item in raw_rels
            )
            if r is not None
        ]
        active_rels = [
            r
            for r in parsed_rels
            if self._is_relation_active_at(r, resolved_ref, is_current_lookup=is_current)
        ]

        unit_label = f"{unit_id}"
        official_number = str(_get_attr_or_key(p_doc, "official_number", default="")) if p_doc else ""

        if (
            merged_temporal.effective_date is not None
            and merged_temporal.expiry_date is not None
            and merged_temporal.expiry_date < merged_temporal.effective_date
        ):
            return self._finalize_assessment(
                target_id=unit_id,
                title=unit_label,
                official_number=official_number,
                status=ValidityStatus.UNKNOWN,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=merged_temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                has_conflict=True,
                reasoning=f"Mâu thuẫn ngày hiệu lực của điều khoản {unit_id} -> UNKNOWN.",
            )

        if any(r.relation_type is RelationType.REPEALS and not r.is_partial for r in active_rels):
            return self._finalize_assessment(
                target_id=unit_id,
                title=unit_label,
                official_number=official_number,
                status=ValidityStatus.REPEALED,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=merged_temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                reasoning=f"Điều khoản {unit_id} đã bị bãi bỏ tại mốc {resolved_ref}.",
            )

        if merged_temporal.effective_date is not None and resolved_ref < merged_temporal.effective_date:
            return self._finalize_assessment(
                target_id=unit_id,
                title=unit_label,
                official_number=official_number,
                status=ValidityStatus.NOT_YET_EFFECTIVE,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=merged_temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                reasoning=(
                    f"Điều khoản {unit_id} chưa có hiệu lực tại mốc {resolved_ref} "
                    f"(effective_from={merged_temporal.effective_date})."
                ),
            )

        if any(r.relation_type is RelationType.REPLACES for r in active_rels):
            return self._finalize_assessment(
                target_id=unit_id,
                title=unit_label,
                official_number=official_number,
                status=ValidityStatus.EXPIRED,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=merged_temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                reasoning=f"Điều khoản {unit_id} đã hết hiệu lực do bị thay thế tại mốc {resolved_ref}.",
            )

        if merged_temporal.expiry_date is not None and merged_temporal.expiry_date <= resolved_ref:
            end_st = (
                ValidityStatus.REPEALED
                if source_status is ValidityStatus.REPEALED
                else ValidityStatus.EXPIRED
            )
            return self._finalize_assessment(
                target_id=unit_id,
                title=unit_label,
                official_number=official_number,
                status=end_st,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=merged_temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                reasoning=f"Điều khoản {unit_id} kết thúc hiệu lực từ {merged_temporal.expiry_date} -> {end_st.value}.",
            )

        if any(r.relation_type is RelationType.SUSPENDS for r in active_rels) or (
            is_current and source_status is ValidityStatus.SUSPENDED
        ):
            return self._finalize_assessment(
                target_id=unit_id,
                title=unit_label,
                official_number=official_number,
                status=ValidityStatus.SUSPENDED,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=merged_temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                reasoning=f"Điều khoản {unit_id} đang bị tạm ngưng hiệu lực tại mốc {resolved_ref}.",
            )

        if is_current and source_status in {ValidityStatus.REPEALED, ValidityStatus.EXPIRED}:
            return self._finalize_assessment(
                target_id=unit_id,
                title=unit_label,
                official_number=official_number,
                status=source_status,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=merged_temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                reasoning=f"Điều khoản {unit_id} có trạng thái {source_status.value}.",
            )

        if merged_temporal.effective_date is None and source_status is ValidityStatus.UNKNOWN:
            return self._finalize_assessment(
                target_id=unit_id,
                title=unit_label,
                official_number=official_number,
                status=ValidityStatus.UNKNOWN,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=merged_temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                reasoning=f"Điều khoản {unit_id} thiếu ngày hiệu lực và trạng thái nguồn -> UNKNOWN.",
            )

        if any(
            r.relation_type in {RelationType.AMENDS, RelationType.SUPPLEMENTS}
            or (r.relation_type is RelationType.REPEALS and r.is_partial)
            for r in active_rels
        ) or (is_current and source_status is ValidityStatus.PARTIALLY_EFFECTIVE):
            return self._finalize_assessment(
                target_id=unit_id,
                title=unit_label,
                official_number=official_number,
                status=ValidityStatus.PARTIALLY_EFFECTIVE,
                reference_date=resolved_ref,
                is_current_lookup=is_current,
                temporal=merged_temporal,
                source_status=source_status,
                affecting_relations=active_rels,
                reasoning=f"Điều khoản {unit_id} đã được sửa đổi/bổ sung một phần tại mốc {resolved_ref}.",
            )

        return self._finalize_assessment(
            target_id=unit_id,
            title=unit_label,
            official_number=official_number,
            status=ValidityStatus.EFFECTIVE,
            reference_date=resolved_ref,
            is_current_lookup=is_current,
            temporal=merged_temporal,
            source_status=source_status,
            affecting_relations=active_rels,
            reasoning=f"Điều khoản {unit_id} đang có hiệu lực tại mốc {resolved_ref}.",
        )

    def _finalize_assessment(
        self,
        *,
        target_id: str,
        title: str,
        official_number: str,
        status: ValidityStatus,
        reference_date: str,
        is_current_lookup: bool,
        temporal: TemporalMetadata,
        source_status: ValidityStatus,
        affecting_relations: list[AffectingRelationInfo],
        affected_unit_ids: list[str] | None = None,
        has_conflict: bool = False,
        is_consolidated: bool = False,
        reasoning: str = "",
    ) -> ValidityAssessment:
        """Đóng gói `ValidityAssessment` kèm nhãn cảnh báo tiếng Việt tự động."""
        affecting_labels = [
            r.source_official_number or r.source_id
            for r in affecting_relations
            if r.source_official_number or r.source_id
        ]
        notice = self.build_validity_notice(
            status=status,
            title=title,
            official_number=official_number,
            effective_date=temporal.effective_date,
            expiry_date=temporal.expiry_date,
            reference_date=None if is_current_lookup else reference_date,
            affecting_docs=list(dict.fromkeys(affecting_labels)),
            is_consolidated=is_consolidated,
        )
        return ValidityAssessment(
            target_id=target_id,
            status=status,
            is_active=status.is_active,
            reference_date=reference_date,
            is_current_lookup=is_current_lookup,
            temporal=temporal,
            source_status=source_status,
            affecting_relations=affecting_relations,
            affected_unit_ids=list(affected_unit_ids or []),
            has_conflict=has_conflict,
            notice=notice,
            reasoning=reasoning,
        )

    # =========================================================================
    # 2. TRUY VẤN LỊCH SỬ PHIÊN BẢN ĐIỀU/KHOẢN THEO NGÀY SỰ VIỆC (resolve_unit_at_date)
    # =========================================================================

    @staticmethod
    def _parse_canonical_slot(
        unit_or_id: Any,
        *,
        doc_id: str | None = None,
        article: str | int | None = None,
        clause: str | int | None = None,
        point: str | None = None,
    ) -> tuple[str, UnitLevel, str, str | None, str | None]:
        """Xác định định danh cấu trúc chuẩn `(doc_id, level, article_num, clause_num, point_num)`."""
        if doc_id and article is not None:
            art_clean = _ARTICLE_CLEAN_RE.sub("", str(article).strip()).strip().upper()
            cl_clean = (
                _ARTICLE_CLEAN_RE.sub("", str(clause).strip()).strip().upper()
                if clause is not None
                else None
            )
            pt_clean = (
                _ARTICLE_CLEAN_RE.sub("", str(point).strip()).strip().lower()
                if point is not None
                else None
            )
            if pt_clean:
                lvl = UnitLevel.POINT
            elif cl_clean:
                lvl = UnitLevel.CLAUSE
            else:
                lvl = UnitLevel.ARTICLE
            return doc_id.strip(), lvl, art_clean, cl_clean, pt_clean

        raw_uid = (
            unit_or_id
            if isinstance(unit_or_id, str)
            else str(_get_attr_or_key(unit_or_id, "unit_id", default=""))
        ).strip()
        m = _UNIT_ID_STRUCT_RE.match(raw_uid)
        if m:
            d_id = doc_id or m.group("doc")
            art_n = m.group("article").upper()
            cl_n = m.group("clause").upper() if m.group("clause") else None
            pt_n = m.group("point").lower() if m.group("point") else None
            if pt_n:
                lvl = UnitLevel.POINT
            elif cl_n:
                lvl = UnitLevel.CLAUSE
            else:
                lvl = UnitLevel.ARTICLE
            return d_id, lvl, art_n, cl_n, pt_n

        if not isinstance(unit_or_id, str) and unit_or_id is not None:
            d_id = str(doc_id or _get_attr_or_key(unit_or_id, "doc_id", default="")).strip()
            lvl = UnitLevel(str(_get_attr_or_key(unit_or_id, "level", default="ARTICLE")))
            num = str(_get_attr_or_key(unit_or_id, "number", default="")).strip().upper()
            return d_id, lvl, num, None, None

        raise ValueError(
            "Cần truyền unit_id hợp lệ (VD: 'LDN2020_Dieu49_Khoan1') hoặc bộ (doc_id, article[, clause, point])."
        )

    @staticmethod
    def _build_canonical_key(
        doc_id: str,
        article_num: str,
        clause_num: str | None,
        point_num: str | None,
    ) -> str:
        """Tạo khóa cấu trúc chuẩn không phụ thuộc hậu tố phiên bản `_v1`/`_v2`."""
        key = f"{doc_id}_Dieu{article_num}"
        if clause_num:
            key += f"_Khoan{clause_num}"
        if point_num:
            key += f"_Diem{point_num}"
        return key

    def _unit_matches_slot(
        self,
        unit: Any,
        *,
        doc_id: str,
        level: UnitLevel,
        article_num: str,
        clause_num: str | None,
        point_num: str | None,
        units_by_id: Mapping[str, Any],
    ) -> bool:
        """Kiểm tra một bản ghi đơn vị pháp lý có khớp đúng vị trí Điều/Khoản/Điểm mục tiêu không."""
        u_doc = str(_get_attr_or_key(unit, "doc_id", default="")).strip()
        if u_doc and u_doc.upper() != doc_id.upper():
            return False

        u_id = str(_get_attr_or_key(unit, "unit_id", default="")).strip()
        m = _UNIT_ID_STRUCT_RE.match(u_id)
        if m:
            m_art = m.group("article").upper()
            m_cl = m.group("clause").upper() if m.group("clause") else None
            m_pt = m.group("point").lower() if m.group("point") else None
            return (m_art == article_num) and (m_cl == clause_num) and (m_pt == point_num)

        u_level_raw = _get_attr_or_key(unit, "level")
        if u_level_raw and str(u_level_raw) != level.value:
            return False
        u_num = str(_get_attr_or_key(unit, "number", default="")).strip()
        if level is UnitLevel.ARTICLE:
            return u_num.upper() == article_num
        if level is UnitLevel.CLAUSE and clause_num is not None:
            if u_num.upper() != clause_num:
                return False
            parent_id = _get_attr_or_key(unit, "parent_id")
            parent = units_by_id.get(str(parent_id)) if parent_id else None
            if parent is not None:
                return str(_get_attr_or_key(parent, "number", default="")).strip().upper() == article_num
        if level is UnitLevel.POINT and point_num is not None:
            if u_num.lower() != point_num:
                return False
            parent_id = _get_attr_or_key(unit, "parent_id")
            cl_parent = units_by_id.get(str(parent_id)) if parent_id else None
            if cl_parent is not None and clause_num is not None:
                if str(_get_attr_or_key(cl_parent, "number", default="")).strip().upper() != clause_num:
                    return False
                art_parent_id = _get_attr_or_key(cl_parent, "parent_id")
                art_parent = units_by_id.get(str(art_parent_id)) if art_parent_id else None
                if art_parent is not None:
                    return str(_get_attr_or_key(art_parent, "number", default="")).strip().upper() == article_num
        return False

    def resolve_unit_at_date(
        self,
        unit_or_id: str | LegalUnitModel | Mapping[str, Any] | None = None,
        event_date: str | date | None = None,
        *,
        doc_id: str | None = None,
        article: str | int | None = None,
        clause: str | int | None = None,
        point: str | None = None,
        today: str | date | None = None,
        versions: Sequence[LegalUnitModel | Mapping[str, Any]] | None = None,
        relations: Sequence[ProvisionRelationModel | Mapping[str, Any]] | None = None,
        documents: Mapping[str, DocumentModel | Mapping[str, Any]] | None = None,
    ) -> ResolvedUnitVersion | None:
        """Phân giải đúng phiên bản văn bản Điều/Khoản có hiệu lực tại ngày sự việc `event_date`.

        Hỗ trợ cả mô hình đa phiên bản `LegalUnitModel` (`v1`, `v2`...) lẫn mô hình nối cạnh đồ thị
        `ProvisionRelationModel` (`AMENDS`, `REPLACES`, `REPEALS`, `SUSPENDS`).

        Args:
            unit_or_id: Khóa `unit_id` (ví dụ `"LDN2020_Dieu49_Khoan1"`) hoặc bản ghi đơn vị pháp lý.
            event_date: Ngày sự việc chuẩn ISO `YYYY-MM-DD` (`None` sẽ tra cứu phiên bản hiện hành).
            doc_id: Mã văn bản tùy chọn khi truy vấn theo `(doc_id, article, clause, point)`.
            article: Số hiệu Điều (ví dụ `"49"` hoặc `"50a"`).
            clause: Số hiệu Khoản tùy chọn.
            point: Ký hiệu Điểm tùy chọn.
            today: Ngày hiện hành giả lập `YYYY-MM-DD` khi `event_date=None`.
            versions: Danh sách phiên bản đơn vị truyền trực tiếp khi chạy độc lập ngoài DB.
            relations: Danh sách cạnh quan hệ cấp điều khoản truyền trực tiếp ngoài DB.
            documents: Bản đồ văn bản phụ trợ để điền số hiệu & tiêu đề văn bản sửa đổi/bãi bỏ.

        Returns:
            `ResolvedUnitVersion` tương ứng tại `event_date`, hoặc `None` nếu không tồn tại điều khoản.
        """
        resolved_date, is_current = self._resolve_ref_date(event_date, today)
        target_doc_id, target_level, art_num, cl_num, pt_num = self._parse_canonical_slot(
            unit_or_id,
            doc_id=doc_id,
            article=article,
            clause=clause,
            point=point,
        )
        canonical_key = self._build_canonical_key(target_doc_id, art_num, cl_num, pt_num)

        all_units_pool: list[Any] = []
        if versions is not None:
            all_units_pool = list(versions)
        elif self.repository is not None:
            all_units_pool = self.repository.get_document_units(target_doc_id)

        units_by_id: dict[str, Any] = {
            str(_get_attr_or_key(u, "unit_id", default="")): u for u in all_units_pool
        }

        candidates = [
            u
            for u in all_units_pool
            if self._unit_matches_slot(
                u,
                doc_id=target_doc_id,
                level=target_level,
                article_num=art_num,
                clause_num=cl_num,
                point_num=pt_num,
                units_by_id=units_by_id,
            )
        ]
        if not candidates and not isinstance(unit_or_id, str) and unit_or_id is not None:
            candidates = [unit_or_id]
        if not candidates:
            return None

        parent_doc = None
        try:
            parent_doc = self._fetch_document(target_doc_id, documents)
        except KeyError:
            parent_doc = None
        parent_temporal = (
            extract_temporal_metadata(parent_doc) if parent_doc is not None else TemporalMetadata()
        )
        parent_official_num = (
            str(_get_attr_or_key(parent_doc, "official_number", default=""))
            if parent_doc is not None
            else ""
        )

        def _eff_from_of(u: Any) -> str | None:
            return _normalize_iso_date(
                _get_attr_or_key(u, "effective_from", "effective_date"),
                field_name="unit.effective_from",
            ) or parent_temporal.effective_date

        def _eff_to_of(u: Any) -> str | None:
            return _normalize_iso_date(
                _get_attr_or_key(u, "effective_to", "expiry_date"),
                field_name="unit.effective_to",
            ) or parent_temporal.expiry_date

        candidates.sort(
            key=lambda u: (
                _eff_from_of(u) or "0000-00-00",
                str(_get_attr_or_key(u, "version_id", default="")),
                str(_get_attr_or_key(u, "unit_id", default="")),
            )
        )

        candidate_ids = {str(_get_attr_or_key(u, "unit_id", default="")) for u in candidates}

        # Thu thập các cạnh quan hệ tác động lên bất kỳ phiên bản nào của điều khoản này
        raw_prov_rels: list[Any] = []
        if relations is not None:
            for r in relations:
                t_uid = str(_get_attr_or_key(r, "target_unit_id", "target_id", default=""))
                if t_uid in candidate_ids or t_uid == canonical_key:
                    raw_prov_rels.append(r)
        elif self.repository is not None:
            seen_rel_ids: set[int] = set()
            for cid in candidate_ids:
                for pr in self.repository.get_provision_relations(cid, direction="incoming"):
                    if pr.relation_id not in seen_rel_ids:
                        seen_rel_ids.add(pr.relation_id)
                        raw_prov_rels.append(pr)

        parsed_rels = [
            info
            for info in (
                self._enrich_relation_info(r, default_target_id=canonical_key, documents_map=documents)
                for r in raw_prov_rels
            )
            if info is not None
        ]
        active_rels = [
            r
            for r in parsed_rels
            if self._is_relation_active_at(r, resolved_date, is_current_lookup=is_current)
        ]

        # Kế thừa thêm cạnh bãi bỏ / thay thế / đình chỉ toàn văn bản cha nếu có
        if self.repository is not None and relations is None and target_doc_id:
            for d_rel in self._fetch_doc_incoming_relations(target_doc_id):
                if d_rel.relation_type in {
                    RelationType.REPEALS.value,
                    RelationType.REPLACES.value,
                    RelationType.SUSPENDS.value,
                } and not _is_partial_repeal_relation(d_rel):
                    d_info = self._enrich_relation_info(
                        d_rel, default_target_id=target_doc_id, documents_map=documents
                    )
                    if d_info and self._is_relation_active_at(
                        d_info, resolved_date, is_current_lookup=is_current
                    ):
                        active_rels.append(d_info)

        def _doc_meta(d_id: str | None) -> tuple[str | None, str | None]:
            if not d_id:
                return None, None
            m_u = _UNIT_ID_STRUCT_RE.match(d_id)
            clean_did = m_u.group("doc") if m_u else d_id
            doc_obj = None
            if documents and clean_did in documents:
                doc_obj = documents[clean_did]
            elif self.repository is not None:
                doc_obj = self.repository.get_document(clean_did)
            if doc_obj is None:
                return None, None
            return (
                str(_get_attr_or_key(doc_obj, "official_number", default="")) or None,
                str(_get_attr_or_key(doc_obj, "title", default="")) or None,
            )

        first_unit = candidates[0]
        first_eff = _eff_from_of(first_unit)

        # Trường hợp 1: Sự việc diễn ra TRƯỚC ngày có hiệu lực của phiên bản đầu tiên -> NOT_YET_EFFECTIVE
        if first_eff is not None and resolved_date < first_eff:
            return self._build_resolved_unit(
                chosen_unit=first_unit,
                canonical_key=canonical_key,
                doc_id=target_doc_id,
                level=target_level,
                status=ValidityStatus.NOT_YET_EFFECTIVE,
                event_date=resolved_date,
                is_current=is_current,
                eff_from=first_eff,
                eff_to=_eff_to_of(first_unit),
                amended_by_doc_id=None,
                affecting_doc_id=None,
                active_rels=active_rels,
                doc_meta_fn=_doc_meta,
                parent_official_num=parent_official_num,
                reasoning=(
                    f"Tại ngày {resolved_date}, điều khoản {canonical_key} chưa bắt đầu có hiệu lực "
                    f"(có hiệu lực từ {first_eff})."
                ),
            )

        # Trường hợp 2: Đã có cạnh REPEALS phát sinh hiệu lực <= resolved_date -> REPEALED
        repeal_rels = [
            r for r in active_rels if r.relation_type is RelationType.REPEALS and not r.is_partial
        ]
        if repeal_rels:
            latest_repeal = sorted(
                repeal_rels, key=lambda r: r.effective_date or resolved_date
            )[-1]
            # Chọn phiên bản gần nhất trước khi bị bãi bỏ để hiển thị lịch sử văn bản gốc
            prior_versions = [
                u for u in candidates if (_eff_from_of(u) or "0000-00-00") <= resolved_date
            ]
            base_u = prior_versions[-1] if prior_versions else candidates[-1]
            m_src = _UNIT_ID_STRUCT_RE.match(latest_repeal.source_id)
            rep_doc_id = m_src.group("doc") if m_src else (latest_repeal.source_id or None)
            return self._build_resolved_unit(
                chosen_unit=base_u,
                canonical_key=canonical_key,
                doc_id=target_doc_id,
                level=target_level,
                status=ValidityStatus.REPEALED,
                event_date=resolved_date,
                is_current=is_current,
                eff_from=_eff_from_of(base_u),
                eff_to=latest_repeal.effective_date or _eff_to_of(base_u),
                amended_by_doc_id=_get_attr_or_key(base_u, "amended_by_doc_id"),
                affecting_doc_id=rep_doc_id,
                active_rels=active_rels,
                doc_meta_fn=_doc_meta,
                parent_official_num=parent_official_num,
                reasoning=(
                    f"Tại ngày {resolved_date}, điều khoản {canonical_key} đã bị bãi bỏ "
                    f"(từ ngày {latest_repeal.effective_date or 'không rõ'}) bởi {rep_doc_id}."
                ),
            )

        # Trường hợp 3: Tìm phiên bản có khoảng [effective_from, effective_to) bao phủ resolved_date
        matching_versions = [
            u
            for u in candidates
            if (_eff_from_of(u) is not None and _eff_from_of(u) <= resolved_date)  # type: ignore[operator]
            and (_eff_to_of(u) is None or resolved_date < _eff_to_of(u))  # type: ignore[operator]
        ]

        if matching_versions:
            chosen = matching_versions[-1]
            chosen_idx = candidates.index(chosen)
            chosen_status_raw = ValidityStatus.from_source_label(
                str(_get_attr_or_key(chosen, "validity_status", "status", default=""))
            )
            chosen_eff_from = _eff_from_of(chosen)
            chosen_eff_to = _eff_to_of(chosen)

            # Nếu chính bản ghi phiên bản này là một bản ghi đánh dấu REPEALED từ ngày effective_from
            if chosen_status_raw is ValidityStatus.REPEALED and (
                chosen_idx > 0 or is_current
            ):
                aff_doc = _get_attr_or_key(chosen, "amended_by_doc_id")
                return self._build_resolved_unit(
                    chosen_unit=chosen,
                    canonical_key=canonical_key,
                    doc_id=target_doc_id,
                    level=target_level,
                    status=ValidityStatus.REPEALED,
                    event_date=resolved_date,
                    is_current=is_current,
                    eff_from=chosen_eff_from,
                    eff_to=chosen_eff_to,
                    amended_by_doc_id=aff_doc,
                    affecting_doc_id=aff_doc,
                    active_rels=active_rels,
                    doc_meta_fn=_doc_meta,
                    parent_official_num=parent_official_num,
                    reasoning=f"Điều khoản {canonical_key} ở phiên bản đã bị bãi bỏ tại ngày {resolved_date}.",
                )

            # Kiểm tra xem có cạnh SUSPENDS đang có hiệu lực không
            suspend_rels = [r for r in active_rels if r.relation_type is RelationType.SUSPENDS]
            if suspend_rels:
                s_rel = suspend_rels[-1]
                m_src = _UNIT_ID_STRUCT_RE.match(s_rel.source_id)
                susp_doc_id = m_src.group("doc") if m_src else (s_rel.source_id or None)
                return self._build_resolved_unit(
                    chosen_unit=chosen,
                    canonical_key=canonical_key,
                    doc_id=target_doc_id,
                    level=target_level,
                    status=ValidityStatus.SUSPENDED,
                    event_date=resolved_date,
                    is_current=is_current,
                    eff_from=chosen_eff_from,
                    eff_to=chosen_eff_to,
                    amended_by_doc_id=_get_attr_or_key(chosen, "amended_by_doc_id") if chosen_idx > 0 else None,
                    affecting_doc_id=susp_doc_id,
                    active_rels=active_rels,
                    doc_meta_fn=_doc_meta,
                    parent_official_num=parent_official_num,
                    reasoning=f"Điều khoản {canonical_key} đang bị tạm ngưng thi hành tại ngày {resolved_date}.",
                )

            # Nếu chỉ có 1 phiên bản gốc trong bảng legal_units nhưng có cạnh ProvisionRelation AMENDS/REPLACES
            # đã phát sinh hiệu lực <= resolved_date (mô hình liên kết đồ thị sang điều khoản văn bản sửa đổi)
            amend_rels = [
                r
                for r in active_rels
                if r.relation_type in {RelationType.AMENDS, RelationType.REPLACES}
                and (r.effective_date is None or r.effective_date > (chosen_eff_from or "0000-00-00"))
            ]
            if amend_rels and len(candidates) == 1:
                latest_amend = sorted(
                    amend_rels, key=lambda r: r.effective_date or resolved_date
                )[-1]
                src_unit = units_by_id.get(latest_amend.source_id)
                if src_unit is None and self.repository is not None and latest_amend.source_id:
                    src_unit = self.repository.get_unit(latest_amend.source_id)

                m_src = _UNIT_ID_STRUCT_RE.match(latest_amend.source_id)
                amending_doc_id = (
                    str(_get_attr_or_key(src_unit, "doc_id", default=""))
                    if src_unit is not None
                    else (m_src.group("doc") if m_src else latest_amend.source_id)
                ) or None

                amended_text = (
                    str(_get_attr_or_key(src_unit, "text", default=""))
                    if src_unit is not None and _get_attr_or_key(src_unit, "text")
                    else (latest_amend.description or str(_get_attr_or_key(chosen, "text", default="")))
                )
                return self._build_resolved_unit(
                    chosen_unit=chosen,
                    override_text=amended_text,
                    canonical_key=canonical_key,
                    doc_id=target_doc_id,
                    level=target_level,
                    status=ValidityStatus.EFFECTIVE,
                    event_date=resolved_date,
                    is_current=is_current,
                    eff_from=latest_amend.effective_date or chosen_eff_from,
                    eff_to=chosen_eff_to,
                    amended_by_doc_id=amending_doc_id,
                    affecting_doc_id=amending_doc_id,
                    active_rels=active_rels,
                    doc_meta_fn=_doc_meta,
                    parent_official_num=parent_official_num,
                    reasoning=(
                        f"Áp dụng nội dung sửa đổi của {canonical_key} theo cạnh {latest_amend.relation_type.value} "
                        f"từ {amending_doc_id} (có hiệu lực từ {latest_amend.effective_date})."
                    ),
                )

            # Nếu đang truy vấn phiên bản gốc (chosen_idx == 0) TRƯỚC khi phiên bản v2 có hiệu lực,
            # không gán nhầm amended_by_doc_id của lần thay thế tương lai vào quá khứ.
            has_later_version = chosen_idx < (len(candidates) - 1)
            raw_amended_by = _get_attr_or_key(chosen, "amended_by_doc_id")
            effective_amended_by = (
                str(raw_amended_by)
                if (raw_amended_by and (chosen_idx > 0 or not has_later_version and chosen_eff_to is None))
                else None
            )

            partial_sub_rels = [
                r
                for r in active_rels
                if r.relation_type is RelationType.SUPPLEMENTS
                or (r.relation_type is RelationType.REPEALS and r.is_partial)
            ]
            resolved_st = (
                ValidityStatus.PARTIALLY_EFFECTIVE
                if partial_sub_rels
                else ValidityStatus.EFFECTIVE
            )
            return self._build_resolved_unit(
                chosen_unit=chosen,
                canonical_key=canonical_key,
                doc_id=target_doc_id,
                level=target_level,
                status=resolved_st,
                event_date=resolved_date,
                is_current=is_current,
                eff_from=chosen_eff_from,
                eff_to=chosen_eff_to,
                amended_by_doc_id=effective_amended_by,
                affecting_doc_id=effective_amended_by,
                active_rels=active_rels,
                doc_meta_fn=_doc_meta,
                parent_official_num=parent_official_num,
                reasoning=(
                    f"Khớp phiên bản { _get_attr_or_key(chosen, 'unit_id') } có hiệu lực trong khoảng "
                    f"[{chosen_eff_from}, {chosen_eff_to or 'nay'}) tại ngày {resolved_date}."
                ),
            )

        # Trường hợp 4: Mọi phiên bản đều đã kết thúc hiệu lực trước hoặc bằng resolved_date (effective_to <= resolved_date)
        last_unit = candidates[-1]
        last_eff_from = _eff_from_of(last_unit)
        last_eff_to = _eff_to_of(last_unit)
        if last_eff_from is None:
            return self._build_resolved_unit(
                chosen_unit=last_unit,
                canonical_key=canonical_key,
                doc_id=target_doc_id,
                level=target_level,
                status=ValidityStatus.UNKNOWN,
                event_date=resolved_date,
                is_current=is_current,
                eff_from=None,
                eff_to=last_eff_to,
                amended_by_doc_id=None,
                affecting_doc_id=None,
                active_rels=active_rels,
                doc_meta_fn=_doc_meta,
                parent_official_num=parent_official_num,
                reasoning=f"Điều khoản {canonical_key} thiếu ngày bắt đầu hiệu lực -> UNKNOWN.",
            )

        last_status_raw = ValidityStatus.from_source_label(
            str(_get_attr_or_key(last_unit, "validity_status", "status", default=""))
        )
        end_status = (
            ValidityStatus.REPEALED
            if last_status_raw is ValidityStatus.REPEALED
            else ValidityStatus.EXPIRED
        )
        aff_doc = str(_get_attr_or_key(last_unit, "amended_by_doc_id", default="")) or None
        if aff_doc is None and active_rels:
            m_src = _UNIT_ID_STRUCT_RE.match(active_rels[-1].source_id)
            aff_doc = m_src.group("doc") if m_src else active_rels[-1].source_id

        return self._build_resolved_unit(
            chosen_unit=last_unit,
            canonical_key=canonical_key,
            doc_id=target_doc_id,
            level=target_level,
            status=end_status,
            event_date=resolved_date,
            is_current=is_current,
            eff_from=last_eff_from,
            eff_to=last_eff_to,
            amended_by_doc_id=aff_doc if end_status is ValidityStatus.REPEALED else None,
            affecting_doc_id=aff_doc,
            active_rels=active_rels,
            doc_meta_fn=_doc_meta,
            parent_official_num=parent_official_num,
            reasoning=(
                f"Điều khoản {canonical_key} đã kết thúc hiệu lực từ {last_eff_to} "
                f"({end_status.value}) trước ngày sự việc {resolved_date}."
            ),
        )

    def _build_resolved_unit(
        self,
        *,
        chosen_unit: Any,
        canonical_key: str,
        doc_id: str,
        level: UnitLevel,
        status: ValidityStatus,
        event_date: str,
        is_current: bool,
        eff_from: str | None,
        eff_to: str | None,
        amended_by_doc_id: str | None,
        affecting_doc_id: str | None,
        active_rels: list[AffectingRelationInfo],
        doc_meta_fn: Any,
        parent_official_num: str,
        reasoning: str,
        override_text: str | None = None,
    ) -> ResolvedUnitVersion:
        """Khởi tạo đối tượng `ResolvedUnitVersion` hoàn chỉnh kèm siêu dữ liệu văn bản tác động."""
        amend_num, amend_title = doc_meta_fn(amended_by_doc_id)
        aff_num, _ = doc_meta_fn(affecting_doc_id)

        aff_docs_for_notice: list[str] = []
        if aff_num or affecting_doc_id:
            aff_docs_for_notice.append(str(aff_num or affecting_doc_id))
        for r in active_rels:
            lbl = r.source_official_number or r.source_id
            if lbl and lbl not in aff_docs_for_notice:
                aff_docs_for_notice.append(lbl)

        notice = self.build_validity_notice(
            status=status,
            title=canonical_key,
            official_number=parent_official_num,
            effective_date=eff_from,
            expiry_date=eff_to,
            reference_date=None if is_current else event_date,
            affecting_docs=aff_docs_for_notice,
        )

        return ResolvedUnitVersion(
            unit_id=str(_get_attr_or_key(chosen_unit, "unit_id", default=canonical_key)),
            canonical_unit_key=canonical_key,
            doc_id=doc_id,
            version_id=_get_attr_or_key(chosen_unit, "version_id"),
            level=level,
            number=str(_get_attr_or_key(chosen_unit, "number", default="")),
            title=_get_attr_or_key(chosen_unit, "title"),
            text=override_text if override_text is not None else str(_get_attr_or_key(chosen_unit, "text", default="")),
            status=status,
            is_active=status.is_active,
            event_date=event_date,
            effective_from=eff_from,
            effective_to=eff_to,
            amended_by_doc_id=amended_by_doc_id,
            amended_by_official_number=amend_num,
            amended_by_title=amend_title,
            affecting_doc_id=affecting_doc_id,
            affecting_official_number=aff_num,
            affecting_relations=active_rels,
            notice=notice,
            reasoning=reasoning,
        )

    # =========================================================================
    # 3. QUY CHIẾU VĂN BẢN HỢP NHẤT VỀ CĂN CỨ VBQPPL GỐC & SỬA ĐỔI (resolve_normative_citations)
    # =========================================================================

    def resolve_normative_citations(
        self,
        doc_or_id: str | DocumentModel | Mapping[str, Any],
        *,
        event_date: str | date | None = None,
        today: str | date | None = None,
        relations: Sequence[DocumentRelationModel | Mapping[str, Any]] | None = None,
        documents: Mapping[str, DocumentModel | Mapping[str, Any]] | None = None,
        include_future_amendments: bool = False,
    ) -> list[NormativeCitation]:
        """Quy chiếu mã văn bản về danh sách các `VBQPPL` chính thức có giá trị viện dẫn pháp lý.

        Quy tắc bất biến:
        - Nếu `doc_or_id` là `VAN_BAN_HOP_NHAT` (`is_normative=False`), tự động truy ngược các cạnh
          `CONSOLIDATES` (và các cạnh `AMENDS`/`SUPPLEMENTS` liên quan) để trả về danh sách gồm
          **VBQPPL gốc (`citation_role="ORIGINAL"`)** đứng trước, tiếp theo là các **VBQPPL sửa đổi,
          bổ sung (`citation_role="AMENDMENT"`)** theo thứ tự thời gian.
        - Tuyệt đối không bao giờ trả `VAN_BAN_HOP_NHAT`, `VAN_BAN_HANH_CHINH` hay `HE_THONG_HOA_PHAP_DIEN`
          làm căn cứ quy phạm độc lập trong danh sách kết quả.
        """
        resolved_ref, is_current = self._resolve_ref_date(event_date, today)
        root_doc = self._fetch_document(doc_or_id, documents)
        root_id = str(_get_attr_or_key(root_doc, "doc_id", default=""))
        root_group_raw = str(
            _get_attr_or_key(root_doc, "doc_group", default=DocumentGroup.VBQPPL.value)
        )
        root_group = DocumentGroup(root_group_raw)
        root_is_normative = bool(
            _get_attr_or_key(root_doc, "is_normative", default=root_group.is_normative)
        )

        def _all_rels_for(d_id: str, direction: str = "both") -> list[Any]:
            if relations is not None:
                out: list[Any] = []
                for r in relations:
                    s_id = str(_get_attr_or_key(r, "source_doc_id", "source_id", default=""))
                    t_id = str(_get_attr_or_key(r, "target_doc_id", "target_id", default=""))
                    if direction == "outgoing" and s_id == d_id:
                        out.append(r)
                    elif direction == "incoming" and t_id == d_id:
                        out.append(r)
                    elif direction == "both" and (s_id == d_id or t_id == d_id):
                        out.append(r)
                return out
            if self.repository is not None:
                return list(self.repository.get_document_relations(d_id, direction=direction))
            return []

        # Trường hợp 1: Văn bản đầu vào là Văn bản hợp nhất (VAN_BAN_HOP_NHAT)
        if root_group is DocumentGroup.VAN_BAN_HOP_NHAT or (
            not root_is_normative
            and "/VBHN-" in str(_get_attr_or_key(root_doc, "official_number", default="")).upper()
        ):
            visited_vbh: set[str] = set()
            normative_docs_by_id: dict[str, Any] = {}

            def _walk_consolidates(current_vbh_id: str) -> None:
                if current_vbh_id in visited_vbh:
                    return
                visited_vbh.add(current_vbh_id)

                outgoing = _all_rels_for(current_vbh_id, direction="outgoing")
                targets = [
                    str(_get_attr_or_key(r, "target_doc_id", "target_id", default=""))
                    for r in outgoing
                    if str(_get_attr_or_key(r, "relation_type", default=""))
                    == RelationType.CONSOLIDATES.value
                ]
                # Dự phòng chiều ngược nếu dữ liệu ngoài ghi ngược cạnh CONSOLIDATES
                if not targets:
                    incoming = _all_rels_for(current_vbh_id, direction="incoming")
                    targets = [
                        str(_get_attr_or_key(r, "source_doc_id", "source_id", default=""))
                        for r in incoming
                        if str(_get_attr_or_key(r, "relation_type", default=""))
                        == RelationType.CONSOLIDATES.value
                    ]

                for tid in targets:
                    if not tid:
                        continue
                    try:
                        t_doc = self._fetch_document(tid, documents)
                    except KeyError:
                        continue
                    t_grp = DocumentGroup(
                        str(_get_attr_or_key(t_doc, "doc_group", default=DocumentGroup.VBQPPL.value))
                    )
                    t_norm = bool(
                        _get_attr_or_key(t_doc, "is_normative", default=t_grp.is_normative)
                    )
                    if t_grp is DocumentGroup.VAN_BAN_HOP_NHAT:
                        _walk_consolidates(tid)
                    elif t_grp is DocumentGroup.VBQPPL and t_norm:
                        normative_docs_by_id[tid] = t_doc

            _walk_consolidates(root_id)
            if not normative_docs_by_id:
                return []

            # Mở rộng thêm các VBQPPL sửa đổi/bổ sung trực tiếp của văn bản gốc nếu đồ thị chỉ nối VBHN -> Luật gốc
            vbh_issued = extract_temporal_metadata(root_doc).issued_date
            extra_amendments: dict[str, Any] = {}
            for base_id in list(normative_docs_by_id.keys()):
                for inc_rel in _all_rels_for(base_id, direction="incoming"):
                    r_type = str(_get_attr_or_key(inc_rel, "relation_type", default=""))
                    if r_type not in {RelationType.AMENDS.value, RelationType.SUPPLEMENTS.value}:
                        continue
                    src_id = str(_get_attr_or_key(inc_rel, "source_doc_id", "source_id", default=""))
                    if not src_id or src_id in normative_docs_by_id:
                        continue
                    rel_eff = _normalize_iso_date(
                        _get_attr_or_key(inc_rel, "effective_date"),
                        field_name="relation.effective_date",
                    )
                    if vbh_issued and rel_eff and rel_eff > vbh_issued:
                        continue
                    try:
                        amend_doc = self._fetch_document(src_id, documents)
                    except KeyError:
                        continue
                    a_grp = DocumentGroup(
                        str(_get_attr_or_key(amend_doc, "doc_group", default=DocumentGroup.VBQPPL.value))
                    )
                    if a_grp is DocumentGroup.VBQPPL and bool(
                        _get_attr_or_key(amend_doc, "is_normative", default=True)
                    ):
                        extra_amendments[src_id] = amend_doc

            normative_docs_by_id.update(extra_amendments)

            # Phân định vai trò ORIGINAL (VBQPPL gốc) vs AMENDMENT (VBQPPL sửa đổi, bổ sung)
            amending_ids: set[str] = set()
            all_ids = set(normative_docs_by_id.keys())
            for cand_id, cand_doc in normative_docs_by_id.items():
                for out_r in _all_rels_for(cand_id, direction="outgoing"):
                    rt = str(_get_attr_or_key(out_r, "relation_type", default=""))
                    tid = str(_get_attr_or_key(out_r, "target_doc_id", "target_id", default=""))
                    if rt in {RelationType.AMENDS.value, RelationType.SUPPLEMENTS.value} and tid in all_ids:
                        amending_ids.add(cand_id)
                cand_title_low = str(_get_attr_or_key(cand_doc, "title", default="")).lower()
                if "sửa đổi, bổ sung" in cand_title_low and len(all_ids) > 1:
                    amending_ids.add(cand_id)

            # Đảm bảo luôn giữ ít nhất 1 văn bản gốc nếu mọi văn bản đều có cụm "sửa đổi"
            if len(amending_ids) == len(all_ids):
                earliest_id = min(
                    all_ids,
                    key=lambda did: (
                        extract_temporal_metadata(normative_docs_by_id[did]).effective_date
                        or extract_temporal_metadata(normative_docs_by_id[did]).issued_date
                        or "9999-99-99",
                        did,
                    ),
                )
                amending_ids.discard(earliest_id)

            citations: list[NormativeCitation] = []
            for cid, cdoc in normative_docs_by_id.items():
                c_temp = extract_temporal_metadata(cdoc)
                # Khi truyền ngày sự việc lịch sử tường minh, lọc bỏ luật sửa đổi chưa có hiệu lực tại ngày đó
                if (
                    not is_current
                    and not include_future_amendments
                    and c_temp.effective_date is not None
                    and c_temp.effective_date > resolved_ref
                ):
                    continue

                c_assess = self.evaluate_document_validity(
                    cdoc,
                    ref_date=None if is_current else resolved_ref,
                    today=today if is_current else None,
                    relations=_all_rels_for(cid, direction="incoming") if relations is not None else None,
                    documents=documents,
                )
                role = "AMENDMENT" if cid in amending_ids else "ORIGINAL"
                citations.append(
                    self._make_normative_citation(
                        cdoc,
                        doc_id=cid,
                        role=role,
                        status=c_assess.status,
                        temporal=c_temp,
                        resolved_from_vbh_id=root_id,
                    )
                )

            citations.sort(
                key=lambda item: (
                    0 if item.is_original else 1,
                    item.effective_date or item.issued_date or "9999-99-99",
                    item.doc_id,
                )
            )
            return citations

        # Trường hợp 2: Văn bản đầu vào vốn đã là VBQPPL chính thức
        if root_group is DocumentGroup.VBQPPL and root_is_normative:
            r_temp = extract_temporal_metadata(root_doc)
            r_assess = self.evaluate_document_validity(
                root_doc,
                ref_date=None if is_current else resolved_ref,
                today=today if is_current else None,
                relations=_all_rels_for(root_id, direction="incoming") if relations is not None else None,
                documents=documents,
            )
            result = [
                self._make_normative_citation(
                    root_doc,
                    doc_id=root_id,
                    role="ORIGINAL",
                    status=r_assess.status,
                    temporal=r_temp,
                    resolved_from_vbh_id=None,
                )
            ]
            # Đính kèm các VBQPPL sửa đổi, bổ sung đã có hiệu lực tại ngày tham chiếu (nếu có)
            for inc_r in _all_rels_for(root_id, direction="incoming"):
                rt = str(_get_attr_or_key(inc_r, "relation_type", default=""))
                if rt not in {RelationType.AMENDS.value, RelationType.SUPPLEMENTS.value}:
                    continue
                src_id = str(_get_attr_or_key(inc_r, "source_doc_id", "source_id", default=""))
                if not src_id or src_id == root_id:
                    continue
                try:
                    am_doc = self._fetch_document(src_id, documents)
                except KeyError:
                    continue
                am_grp = DocumentGroup(
                    str(_get_attr_or_key(am_doc, "doc_group", default=DocumentGroup.VBQPPL.value))
                )
                if am_grp is not DocumentGroup.VBQPPL or not bool(
                    _get_attr_or_key(am_doc, "is_normative", default=True)
                ):
                    continue
                am_temp = extract_temporal_metadata(am_doc)
                if (
                    not include_future_amendments
                    and am_temp.effective_date is not None
                    and am_temp.effective_date > resolved_ref
                ):
                    continue
                am_assess = self.evaluate_document_validity(
                    am_doc,
                    ref_date=None if is_current else resolved_ref,
                    today=today if is_current else None,
                    documents=documents,
                )
                result.append(
                    self._make_normative_citation(
                        am_doc,
                        doc_id=src_id,
                        role="AMENDMENT",
                        status=am_assess.status,
                        temporal=am_temp,
                        resolved_from_vbh_id=None,
                    )
                )

            result.sort(
                key=lambda item: (
                    0 if item.is_original else 1,
                    item.effective_date or item.issued_date or "9999-99-99",
                    item.doc_id,
                )
            )
            return result

        # Trường hợp 3: Văn bản hành chính / Pháp điển / Tham khảo không phải căn cứ VBQPPL
        return []

    @staticmethod
    def _make_normative_citation(
        doc_obj: Any,
        *,
        doc_id: str,
        role: str,
        status: ValidityStatus,
        temporal: TemporalMetadata,
        resolved_from_vbh_id: str | None,
    ) -> NormativeCitation:
        """Tạo đối tượng `NormativeCitation` chuẩn hóa nhãn hiển thị pháp quy."""
        official_num = str(_get_attr_or_key(doc_obj, "official_number", "number", default="")).strip()
        title = str(_get_attr_or_key(doc_obj, "title", "document", default=doc_id)).strip()
        raw_type = str(_get_attr_or_key(doc_obj, "doc_type", default=DocumentType.LAW.value))
        doc_type = DocumentType(raw_type)

        role_vi = "văn bản gốc" if role == "ORIGINAL" else "văn bản sửa đổi, bổ sung"
        num_clause = f" số {official_num}" if official_num else ""
        eff_clause = f", có hiệu lực từ {temporal.effective_date}" if temporal.effective_date else ""
        label = f"{title}{num_clause} ({role_vi}{eff_clause})"

        return NormativeCitation(
            doc_id=doc_id,
            official_number=official_num,
            title=title,
            doc_group=DocumentGroup.VBQPPL,
            doc_type=doc_type,
            is_normative=True,
            citation_role=role,
            issued_date=temporal.issued_date,
            effective_date=temporal.effective_date,
            expiry_date=temporal.expiry_date,
            validity_status=status,
            resolved_from_vbh_id=resolved_from_vbh_id,
            citation_label=label,
        )

    # =========================================================================
    # 4. SINH THÔNG BÁO CẢNH BÁO HIỆU LỰC TIẾNG VIỆT (build_validity_notice)
    # =========================================================================

    @staticmethod
    def build_validity_notice(
        status_or_target: ValidityStatus | ValidityAssessment | ResolvedUnitVersion | Mapping[str, Any] | str | None = None,
        *,
        status: ValidityStatus | str | None = None,
        title: str = "",
        official_number: str = "",
        effective_date: str | None = None,
        expiry_date: str | None = None,
        reference_date: str | None = None,
        affecting_docs: Sequence[str] = (),
        is_consolidated: bool = False,
        consolidated_citations: Sequence[NormativeCitation] = (),
        include_effective: bool = False,
    ) -> str | None:
        """Sinh chuỗi thông báo cảnh báo hiệu lực tiếng Việt chuẩn xác cho giao diện và prompt RAG.

        Đáp ứng đầy đủ khuyến nghị `QA_REPORT_M1` §7.2 cho trường hợp tra cứu trực tiếp điều khoản
        `NOT_YET_EFFECTIVE`, cũng như các trạng thái `PARTIALLY_EFFECTIVE`, `SUSPENDED`, `REPEALED`,
        `EXPIRED`, `UNKNOWN` và quy chế viện dẫn `VAN_BAN_HOP_NHAT`.
        """
        # Hỗ trợ truyền trực tiếp ValidityAssessment, ResolvedUnitVersion hoặc dict
        if isinstance(status_or_target, ValidityAssessment):
            return status_or_target.notice or ValidityEngine.build_validity_notice(
                status_or_target.status,
                title=status_or_target.target_id,
                effective_date=status_or_target.effective_date,
                expiry_date=status_or_target.expiry_date,
                reference_date=None if status_or_target.is_current_lookup else status_or_target.reference_date,
                affecting_docs=[
                    r.source_official_number or r.source_id
                    for r in status_or_target.affecting_relations
                ],
                include_effective=include_effective,
            )
        if isinstance(status_or_target, ResolvedUnitVersion):
            return status_or_target.notice or ValidityEngine.build_validity_notice(
                status_or_target.status,
                title=status_or_target.canonical_unit_key,
                effective_date=status_or_target.effective_from,
                expiry_date=status_or_target.effective_to,
                reference_date=status_or_target.event_date,
                affecting_docs=[
                    d
                    for d in (
                        status_or_target.affecting_official_number
                        or status_or_target.affecting_doc_id,
                    )
                    if d
                ],
                include_effective=include_effective,
            )
        if isinstance(status_or_target, Mapping):
            raw_st = status or _get_attr_or_key(
                status_or_target, "validity_status", "status", default="UNKNOWN"
            )
            resolved_st = ValidityStatus.from_source_label(str(raw_st))
            t_label = title or str(
                _get_attr_or_key(status_or_target, "title", "document", "doc_id", "unit_id", default="")
            )
            off_num = official_number or str(
                _get_attr_or_key(status_or_target, "official_number", "number", default="")
            )
            eff = effective_date or _get_attr_or_key(
                status_or_target, "effective_date", "effective_from"
            )
            exp = expiry_date or _get_attr_or_key(
                status_or_target, "expiry_date", "effective_to"
            )
            is_vbh = is_consolidated or (
                str(_get_attr_or_key(status_or_target, "doc_group", default=""))
                == DocumentGroup.VAN_BAN_HOP_NHAT.value
            )
            return ValidityEngine.build_validity_notice(
                resolved_st,
                title=t_label,
                official_number=off_num,
                effective_date=str(eff) if eff else None,
                expiry_date=str(exp) if exp else None,
                reference_date=reference_date,
                affecting_docs=affecting_docs,
                is_consolidated=is_vbh,
                consolidated_citations=consolidated_citations,
                include_effective=include_effective,
            )

        raw_val = status if status is not None else status_or_target
        resolved_status = (
            raw_val
            if isinstance(raw_val, ValidityStatus)
            else ValidityStatus.from_source_label(str(raw_val))
        )

        clean_title = (title or "").strip() or "Văn bản / Điều khoản"
        clean_num = (official_number or "").strip()
        target_label = (
            f"{clean_title} ({clean_num})"
            if clean_num and clean_num not in clean_title
            else clean_title
        )

        ref_clause = f" tại thời điểm {_format_vi_date(reference_date)}" if reference_date else ""
        clean_aff = [str(d).strip() for d in affecting_docs if str(d).strip()]
        by_clause = f" bởi {', '.join(clean_aff)}" if clean_aff else ""

        vbh_suffix = ""
        if is_consolidated:
            if consolidated_citations:
                cite_list = "; ".join(c.citation_label for c in consolidated_citations)
                vbh_suffix = (
                    f" [Lưu ý VBHN: Văn bản hợp nhất không phải là VBQPPL độc lập; khi viện dẫn "
                    f"căn cứ pháp lý bắt buộc dẫn chiếu: {cite_list}]."
                )
            else:
                vbh_suffix = (
                    " [Lưu ý VBHN: Văn bản hợp nhất chỉ phục vụ tra cứu hợp nhất kỹ thuật, "
                    "không phải là VBQPPL độc lập; cần quy chiếu về VBQPPL gốc và VBQPPL sửa đổi, bổ sung]."
                )

        if resolved_status is ValidityStatus.NOT_YET_EFFECTIVE:
            eff_info = (
                f" (có hiệu lực từ ngày {_format_vi_date(effective_date)})"
                if effective_date
                else ""
            )
            return (
                f"[CẢNH BÁO HIỆU LỰC - {resolved_status.label_vi}] {target_label} chưa có hiệu lực thi hành"
                f"{ref_clause}{eff_info}. Không áp dụng quy định này cho sự việc phát sinh trước ngày "
                f"văn bản bắt đầu có hiệu lực.{vbh_suffix}"
            )

        if resolved_status is ValidityStatus.PARTIALLY_EFFECTIVE:
            return (
                f"[CẢNH BÁO HIỆU LỰC - {resolved_status.label_vi}] {target_label} hiện còn hiệu lực một phần"
                f"{ref_clause} (một số điều khoản đã được sửa đổi, bổ sung hoặc bãi bỏ một phần{by_clause}). "
                f"Cần kiểm tra đúng phiên bản điều khoản đang có hiệu lực thi hành.{vbh_suffix}"
            )

        if resolved_status is ValidityStatus.SUSPENDED:
            return (
                f"[CẢNH BÁO HIỆU LỰC - {resolved_status.label_vi}] {target_label} đang bị tạm ngưng / "
                f"đình chỉ thi hành{ref_clause}{by_clause}; tạm thời không áp dụng trong thời gian ngưng hiệu lực.{vbh_suffix}"
            )

        if resolved_status is ValidityStatus.REPEALED:
            exp_info = f" kể từ ngày {_format_vi_date(expiry_date)}" if expiry_date else ""
            return (
                f"[CẢNH BÁO HIỆU LỰC - {resolved_status.label_vi}] {target_label} đã bị bãi bỏ"
                f"{exp_info}{by_clause}, không còn hiệu lực áp dụng{ref_clause}.{vbh_suffix}"
            )

        if resolved_status is ValidityStatus.EXPIRED:
            exp_info = f" kể từ ngày {_format_vi_date(expiry_date)}" if expiry_date else ""
            return (
                f"[CẢNH BÁO HIỆU LỰC - {resolved_status.label_vi}] {target_label} đã hết hiệu lực thi hành"
                f"{exp_info}{by_clause}{ref_clause}. Chỉ sử dụng để đối chiếu sự việc xảy ra trong thời gian "
                f"văn bản còn hiệu lực.{vbh_suffix}"
            )

        if resolved_status is ValidityStatus.UNKNOWN:
            return (
                f"[CẢNH BÁO HIỆU LỰC - {resolved_status.label_vi}] Chưa đủ căn cứ xác định tình trạng hiệu lực "
                f"của {target_label}{ref_clause} (thiếu ngày có hiệu lực/trạng thái nguồn chính thức hoặc dữ liệu mâu thuẫn; "
                f"hệ thống không tự suy đoán hiệu lực chỉ từ ngày ban hành).{vbh_suffix}"
            )

        # Trạng thái EFFECTIVE
        if is_consolidated:
            return vbh_suffix.strip()
        if include_effective:
            eff_info = f" từ ngày {_format_vi_date(effective_date)}" if effective_date else ""
            return f"[HIỆU LỰC - {resolved_status.label_vi}] {target_label} đang có hiệu lực thi hành{eff_info}{ref_clause}."
        return None


__all__ = [
    "AffectingRelationInfo",
    "NormativeCitation",
    "ResolvedUnitVersion",
    "TemporalMetadata",
    "ValidityAssessment",
    "ValidityEngine",
    "extract_temporal_metadata",
]
