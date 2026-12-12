"""Định nghĩa hệ thống kiểu liệt kê (Enums) chuẩn hóa cho miền dữ liệu pháp luật Việt Nam.

Tách biệt rõ nhóm văn bản (`DocumentGroup` — phân định tính quy phạm `is_normative`) khỏi
loại hình văn bản (`DocumentType`), 7 trạng thái hiệu lực pháp lý (`ValidityStatus`),
10 loại quan hệ đồ thị pháp lý (`RelationType`), 7 cấp đơn vị cấu trúc (`UnitLevel`) và
các giai đoạn kiểm định pipeline (`PipelineStage`).
"""
from __future__ import annotations

from enum import StrEnum


class LegalDomain(StrEnum):
    """Bốn lĩnh vực pháp luật cốt lõi dùng chung hạ tầng lưu trữ và phân loại đa nhãn."""

    CIVIL_LAW = "CIVIL_LAW"
    LABOR_LAW = "LABOR_LAW"
    COMMERCIAL_LAW = "COMMERCIAL_LAW"
    ENTERPRISE_LAW = "ENTERPRISE_LAW"

    @property
    def v1_code(self) -> str:
        """Mã lĩnh vực tương thích ngược với cấu hình `data/raw/laws.json` của phiên bản v1."""
        return LEGAL_DOMAIN_TO_V1[self]

    @property
    def label_vi(self) -> str:
        """Tên lĩnh vực chuẩn tiếng Việt dùng cho giao diện và báo cáo."""
        return _LEGAL_DOMAIN_LABELS[self]

    @classmethod
    def from_v1(cls, code: str) -> LegalDomain:
        """Ánh xạ mã lĩnh vực v1 (`dan_su`, `lao_dong`...) hoặc mã v2 về `LegalDomain`.

        Args:
            code: Chuỗi mã lĩnh vực v1 hoặc v2 (không phân biệt hoa/thường).

        Returns:
            Giá trị `LegalDomain` tương ứng.

        Raises:
            ValueError: Nếu chuỗi đầu vào rỗng hoặc không khớp lĩnh vực nào.
        """
        cleaned = (code or "").strip()
        if not cleaned:
            raise ValueError("Mã lĩnh vực pháp luật không được để trống.")
        lowered = cleaned.lower()
        if lowered in V1_TO_LEGAL_DOMAIN:
            return V1_TO_LEGAL_DOMAIN[lowered]
        uppered = cleaned.upper()
        try:
            return cls(uppered)
        except ValueError as exc:
            raise ValueError(f"Mã lĩnh vực pháp luật không hợp lệ: {code!r}") from exc

    @classmethod
    def to_v1(cls, domain: LegalDomain | str) -> str:
        """Chuyển đổi `LegalDomain` (hoặc chuỗi mã v1/v2) sang mã lĩnh vực v1."""
        resolved = domain if isinstance(domain, cls) else cls.from_v1(domain)
        return resolved.v1_code


LEGAL_DOMAIN_TO_V1: dict[LegalDomain, str] = {
    LegalDomain.CIVIL_LAW: "dan_su",
    LegalDomain.LABOR_LAW: "lao_dong",
    LegalDomain.COMMERCIAL_LAW: "thuong_mai",
    LegalDomain.ENTERPRISE_LAW: "doanh_nghiep",
}

V1_TO_LEGAL_DOMAIN: dict[str, LegalDomain] = {
    v1_code: domain for domain, v1_code in LEGAL_DOMAIN_TO_V1.items()
}

_LEGAL_DOMAIN_LABELS: dict[LegalDomain, str] = {
    LegalDomain.CIVIL_LAW: "Pháp luật Dân sự",
    LegalDomain.LABOR_LAW: "Pháp luật Lao động",
    LegalDomain.COMMERCIAL_LAW: "Pháp luật Thương mại",
    LegalDomain.ENTERPRISE_LAW: "Pháp luật Doanh nghiệp",
}


class DocumentGroup(StrEnum):
    """Nhóm bản chất pháp lý của văn bản để kiểm soát quy chế trích dẫn căn cứ.

    Theo Luật Ban hành văn bản quy phạm pháp luật và quy chế kỹ thuật pháp điển/hợp nhất,
    Văn bản hợp nhất (`VAN_BAN_HOP_NHAT`) chỉ là bản kỹ thuật ghép nối phục vụ tra cứu,
    không phải VBQPPL độc lập (`is_normative == False`); khi viện dẫn căn cứ pháp lý bắt buộc
    quy chiếu về VBQPPL gốc và VBQPPL sửa đổi, bổ sung.
    """

    VBQPPL = "VBQPPL"
    VAN_BAN_HOP_NHAT = "VAN_BAN_HOP_NHAT"
    HE_THONG_HOA_PHAP_DIEN = "HE_THONG_HOA_PHAP_DIEN"
    VAN_BAN_HANH_CHINH = "VAN_BAN_HANH_CHINH"
    DIEU_UOC_QUOC_TE = "DIEU_UOC_QUOC_TE"
    TAI_LIEU_THAM_KHAO = "TAI_LIEU_THAM_KHAO"

    @property
    def is_normative(self) -> bool:
        """Trả về `True` duy nhất cho Văn bản quy phạm pháp luật (`VBQPPL`)."""
        return self is DocumentGroup.VBQPPL

    @property
    def label_vi(self) -> str:
        """Nhãn tiếng Việt chuẩn của nhóm văn bản."""
        return _DOCUMENT_GROUP_LABELS[self]


_DOCUMENT_GROUP_LABELS: dict[DocumentGroup, str] = {
    DocumentGroup.VBQPPL: "Văn bản quy phạm pháp luật",
    DocumentGroup.VAN_BAN_HOP_NHAT: "Văn bản hợp nhất",
    DocumentGroup.HE_THONG_HOA_PHAP_DIEN: "Văn bản hệ thống hóa / Pháp điển",
    DocumentGroup.VAN_BAN_HANH_CHINH: "Văn bản hành chính",
    DocumentGroup.DIEU_UOC_QUOC_TE: "Điều ước quốc tế",
    DocumentGroup.TAI_LIEU_THAM_KHAO: "Tài liệu tham khảo",
}


class DocumentType(StrEnum):
    """Loại hình thể thức văn bản pháp luật và hành chính tại Việt Nam."""

    CONSTITUTION = "CONSTITUTION"
    CODE = "CODE"
    LAW = "LAW"
    ORDINANCE = "ORDINANCE"
    RESOLUTION = "RESOLUTION"
    DECREE = "DECREE"
    PM_DECISION = "PM_DECISION"
    CIRCULAR = "CIRCULAR"
    JOINT_CIRCULAR = "JOINT_CIRCULAR"
    CONSOLIDATED_DOC = "CONSOLIDATED_DOC"
    OFFICIAL_LETTER = "OFFICIAL_LETTER"
    ADMIN_DECISION = "ADMIN_DECISION"
    OTHER = "OTHER"

    @property
    def label_vi(self) -> str:
        """Nhãn tiếng Việt chuẩn của loại hình văn bản."""
        return _DOCUMENT_TYPE_LABELS[self]


_DOCUMENT_TYPE_LABELS: dict[DocumentType, str] = {
    DocumentType.CONSTITUTION: "Hiến pháp",
    DocumentType.CODE: "Bộ luật",
    DocumentType.LAW: "Luật",
    DocumentType.ORDINANCE: "Pháp lệnh",
    DocumentType.RESOLUTION: "Nghị quyết",
    DocumentType.DECREE: "Nghị định",
    DocumentType.PM_DECISION: "Quyết định của Thủ tướng Chính phủ",
    DocumentType.CIRCULAR: "Thông tư",
    DocumentType.JOINT_CIRCULAR: "Thông tư liên tịch",
    DocumentType.CONSOLIDATED_DOC: "Văn bản hợp nhất",
    DocumentType.OFFICIAL_LETTER: "Công văn",
    DocumentType.ADMIN_DECISION: "Quyết định hành chính",
    DocumentType.OTHER: "Văn bản khác",
}


class ValidityStatus(StrEnum):
    """Bảy trạng thái hiệu lực pháp lý ở cả cấp Văn bản và cấp Điều/Khoản."""

    EFFECTIVE = "EFFECTIVE"
    PARTIALLY_EFFECTIVE = "PARTIALLY_EFFECTIVE"
    NOT_YET_EFFECTIVE = "NOT_YET_EFFECTIVE"
    EXPIRED = "EXPIRED"
    REPEALED = "REPEALED"
    SUSPENDED = "SUSPENDED"
    UNKNOWN = "UNKNOWN"

    @property
    def label_vi(self) -> str:
        """Nhãn trạng thái hiệu lực tiếng Việt chuẩn hiển thị cho người dùng."""
        return _VALIDITY_STATUS_LABELS[self]

    @property
    def is_active(self) -> bool:
        """Cho biết văn bản/điều khoản đang có hiệu lực thi hành (toàn bộ hoặc một phần)."""
        return self in (ValidityStatus.EFFECTIVE, ValidityStatus.PARTIALLY_EFFECTIVE)

    @classmethod
    def from_source_label(cls, raw_status: str | None) -> ValidityStatus:
        """Chuẩn hóa nhãn tình trạng hiệu lực từ nguồn chính thức (VBPL / `laws.json`) sang Enum.

        Không suy đoán hiệu lực nếu chuỗi rỗng hoặc không rõ nghĩa — trả về `UNKNOWN`
        để tầng `ValidityEngine` xét kết hợp ngày hiệu lực và đồ thị quan hệ sửa đổi/bãi bỏ.
        """
        if raw_status is None:
            return cls.UNKNOWN
        cleaned = raw_status.strip()
        if not cleaned:
            return cls.UNKNOWN
        uppered = cleaned.upper()
        if uppered in cls.__members__:
            return cls[uppered]
        lowered = cleaned.lower()
        return _SOURCE_STATUS_ALIASES.get(lowered, cls.UNKNOWN)


_VALIDITY_STATUS_LABELS: dict[ValidityStatus, str] = {
    ValidityStatus.EFFECTIVE: "Còn hiệu lực",
    ValidityStatus.PARTIALLY_EFFECTIVE: "Còn hiệu lực một phần",
    ValidityStatus.NOT_YET_EFFECTIVE: "Chưa có hiệu lực",
    ValidityStatus.EXPIRED: "Hết hiệu lực",
    ValidityStatus.REPEALED: "Đã bị bãi bỏ",
    ValidityStatus.SUSPENDED: "Ngưng hiệu lực",
    ValidityStatus.UNKNOWN: "Chưa xác định hiệu lực",
}

_SOURCE_STATUS_ALIASES: dict[str, ValidityStatus] = {
    "còn hiệu lực": ValidityStatus.EFFECTIVE,
    "đang có hiệu lực": ValidityStatus.EFFECTIVE,
    "còn hiệu lực một phần": ValidityStatus.PARTIALLY_EFFECTIVE,
    "hết hiệu lực một phần": ValidityStatus.PARTIALLY_EFFECTIVE,
    "chưa có hiệu lực": ValidityStatus.NOT_YET_EFFECTIVE,
    "hết hiệu lực": ValidityStatus.EXPIRED,
    "hết hiệu lực toàn bộ": ValidityStatus.EXPIRED,
    "đã hết hiệu lực": ValidityStatus.EXPIRED,
    "đã bị bãi bỏ": ValidityStatus.REPEALED,
    "bị bãi bỏ": ValidityStatus.REPEALED,
    "bãi bỏ": ValidityStatus.REPEALED,
    "ngưng hiệu lực": ValidityStatus.SUSPENDED,
    "tạm ngưng hiệu lực": ValidityStatus.SUSPENDED,
    "đình chỉ thi hành": ValidityStatus.SUSPENDED,
    "chưa xác định": ValidityStatus.UNKNOWN,
    "không xác định": ValidityStatus.UNKNOWN,
}


class RelationType(StrEnum):
    """Mười loại cạnh quan hệ pháp lý trong Đồ thị Tri thức Pháp luật (Legal Knowledge Graph)."""

    AMENDS = "AMENDS"
    SUPPLEMENTS = "SUPPLEMENTS"
    REPLACES = "REPLACES"
    REPEALS = "REPEALS"
    SUSPENDS = "SUSPENDS"
    GUIDES = "GUIDES"
    CONSOLIDATES = "CONSOLIDATES"
    IMPLEMENTS = "IMPLEMENTS"
    REFERENCES = "REFERENCES"
    RELATED_TO = "RELATED_TO"

    @property
    def label_vi(self) -> str:
        """Nhãn quan hệ pháp lý tiếng Việt."""
        return _RELATION_TYPE_LABELS[self]

    @property
    def affects_validity(self) -> bool:
        """Cho biết cạnh quan hệ này có trực tiếp làm biến đổi hiệu lực của đích hay không."""
        return self in (
            RelationType.AMENDS,
            RelationType.SUPPLEMENTS,
            RelationType.REPLACES,
            RelationType.REPEALS,
            RelationType.SUSPENDS,
        )


_RELATION_TYPE_LABELS: dict[RelationType, str] = {
    RelationType.AMENDS: "Sửa đổi",
    RelationType.SUPPLEMENTS: "Bổ sung",
    RelationType.REPLACES: "Thay thế",
    RelationType.REPEALS: "Bãi bỏ",
    RelationType.SUSPENDS: "Đình chỉ / Ngưng hiệu lực",
    RelationType.GUIDES: "Hướng dẫn thi hành",
    RelationType.CONSOLIDATES: "Hợp nhất",
    RelationType.IMPLEMENTS: "Quy định chi tiết",
    RelationType.REFERENCES: "Dẫn chiếu",
    RelationType.RELATED_TO: "Liên quan",
}


class UnitLevel(StrEnum):
    """Bảy cấp cấu trúc phân cấp chuẩn của văn bản quy phạm pháp luật Việt Nam."""

    PART = "PART"
    CHAPTER = "CHAPTER"
    SECTION = "SECTION"
    SUBSECTION = "SUBSECTION"
    ARTICLE = "ARTICLE"
    CLAUSE = "CLAUSE"
    POINT = "POINT"

    @property
    def label_vi(self) -> str:
        """Tên cấp đơn vị cấu trúc tiếng Việt."""
        return _UNIT_LEVEL_LABELS[self]

    @property
    def depth(self) -> int:
        """Độ sâu thứ bậc từ lớn đến nhỏ (Phần = 1 -> Điểm = 7)."""
        return _UNIT_LEVEL_DEPTHS[self]


_UNIT_LEVEL_LABELS: dict[UnitLevel, str] = {
    UnitLevel.PART: "Phần",
    UnitLevel.CHAPTER: "Chương",
    UnitLevel.SECTION: "Mục",
    UnitLevel.SUBSECTION: "Tiểu mục",
    UnitLevel.ARTICLE: "Điều",
    UnitLevel.CLAUSE: "Khoản",
    UnitLevel.POINT: "Điểm",
}

_UNIT_LEVEL_DEPTHS: dict[UnitLevel, int] = {
    UnitLevel.PART: 1,
    UnitLevel.CHAPTER: 2,
    UnitLevel.SECTION: 3,
    UnitLevel.SUBSECTION: 4,
    UnitLevel.ARTICLE: 5,
    UnitLevel.CLAUSE: 6,
    UnitLevel.POINT: 7,
}


class PipelineStage(StrEnum):
    """Trạng thái vòng đời kiểm định chất lượng của văn bản trong Data Pipeline 10 bước."""

    RAW = "RAW"
    EXTRACTED = "EXTRACTED"
    NORMALIZED = "NORMALIZED"
    VALIDATED = "VALIDATED"
    INDEXED = "INDEXED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    REJECTED = "REJECTED"


__all__ = [
    "LEGAL_DOMAIN_TO_V1",
    "V1_TO_LEGAL_DOMAIN",
    "DocumentGroup",
    "DocumentType",
    "LegalDomain",
    "PipelineStage",
    "RelationType",
    "UnitLevel",
    "ValidityStatus",
]
