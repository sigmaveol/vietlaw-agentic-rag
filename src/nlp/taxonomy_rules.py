"""Hệ thống quy tắc ngôn ngữ pháp lý, thể thức số hiệu, thẩm quyền và từ vựng chuyên ngành.

Module này cung cấp tầng tri thức luật học cho `LegalDocumentClassifier` (`TASK-006`), tái sử dụng
100% các kiểu liệt kê và danh mục chuẩn từ `src.domain.enums` và `src.domain.taxonomy` mà không
khai báo trùng lặp bất kỳ enum hay danh mục nào:
1. Phân tích thể thức số, ký hiệu văn bản theo Luật Ban hành VBQPPL và Nghị định 30/2020/NĐ-CP
   (phân biệt số hiệu QPPL có `/năm/` ở giữa, ký hiệu `VBHN`, số hiệu cá biệt không có `/năm/` và
   ký hiệu Công văn `<số>/<cơ quan>-<đơn vị>`).
2. Kiểm tra ma trận thẩm quyền ban hành từng loại hình VBQPPL theo Điều 4 Luật Ban hành VBQPPL.
3. Nhận diện tín hiệu nội dung quy phạm chung đối lập với quyết định hành chính cá biệt / nhân sự.
4. Chuẩn hóa từ khóa trọng số, cụm từ ghép dài và từ đồng nghĩa bổ trợ cho 4 lĩnh vực & 47 chủ đề.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Final

from src.domain.enums import DocumentGroup, DocumentType, LegalDomain
from src.domain.taxonomy import (
    AUTHORITY_CATALOG,
    AUTHORITY_LIST,
    DOMAIN_CATALOG,
    TOPIC_CATALOG,
    AuthoritySpec,
    resolve_authority_from_number,
)

# =============================================================================
# 1. MA TRẬN THẨM QUYỀN BAN HÀNH VBQPPL THEO LOẠI HÌNH (ĐIỀU 4 LUẬT BHVBQPPL)
# =============================================================================

# Mỗi cơ quan có thẩm quyền chỉ được ban hành đúng các hình thức VBQPPL luật định.
# Ví dụ: Bộ trưởng ban hành Thông tư / Thông tư liên tịch (CIRCULAR / JOINT_CIRCULAR),
# không ban hành Quyết định QPPL (trừ văn bản lịch sử từ năm 2008 trở về trước).
NORMATIVE_TYPES_BY_AUTHORITY: Final[dict[str, frozenset[DocumentType]]] = {
    "QUOC_HOI": frozenset(
        {
            DocumentType.CONSTITUTION,
            DocumentType.CODE,
            DocumentType.LAW,
            DocumentType.RESOLUTION,
        }
    ),
    "UBTVQH": frozenset(
        {
            DocumentType.ORDINANCE,
            DocumentType.RESOLUTION,
        }
    ),
    "CHU_TICH_NUOC": frozenset(
        {
            DocumentType.OTHER,  # Lệnh, Quyết định QPPL của Chủ tịch nước
        }
    ),
    "CHINH_PHU": frozenset(
        {
            DocumentType.DECREE,
            DocumentType.RESOLUTION,  # Nghị quyết liên tịch hoặc Nghị quyết thí điểm có /năm/
        }
    ),
    "THU_TUONG_CHINH_PHU": frozenset(
        {
            DocumentType.PM_DECISION,
        }
    ),
    "BO_TU_PHAP": frozenset({DocumentType.CIRCULAR, DocumentType.JOINT_CIRCULAR}),
    "BO_LAO_DONG_TBXH": frozenset({DocumentType.CIRCULAR, DocumentType.JOINT_CIRCULAR}),
    "BO_CONG_THUONG": frozenset({DocumentType.CIRCULAR, DocumentType.JOINT_CIRCULAR}),
    "BO_KE_HOACH_DAU_TU": frozenset({DocumentType.CIRCULAR, DocumentType.JOINT_CIRCULAR}),
    "BO_TAI_CHINH": frozenset({DocumentType.CIRCULAR, DocumentType.JOINT_CIRCULAR}),
    "NGAN_HANG_NHA_NUOC": frozenset({DocumentType.CIRCULAR, DocumentType.JOINT_CIRCULAR}),
    "TAND_TOI_CAO": frozenset(
        {
            DocumentType.RESOLUTION,  # Nghị quyết của Hội đồng Thẩm phán TAND tối cao
            DocumentType.CIRCULAR,
            DocumentType.JOINT_CIRCULAR,
        }
    ),
    "VKSND_TOI_CAO": frozenset({DocumentType.CIRCULAR, DocumentType.JOINT_CIRCULAR}),
    "UBND_CAP_TINH": frozenset(
        {
            DocumentType.OTHER,  # Quyết định QPPL của UBND cấp tỉnh
        }
    ),
    "VAN_PHONG_QUOC_HOI": frozenset(),
    "CO_QUAN_KHAC": frozenset(),
}

_MINISTRY_AUTHORITIES: Final[frozenset[str]] = frozenset(
    {
        "BO_TU_PHAP",
        "BO_LAO_DONG_TBXH",
        "BO_CONG_THUONG",
        "BO_KE_HOACH_DAU_TU",
        "BO_TAI_CHINH",
        "NGAN_HANG_NHA_NUOC",
    }
)

# Các tiền tố đơn vị trực thuộc / tổ chức không có thẩm quyền ban hành VBQPPL độc lập
_SUBORDINATE_AGENCY_PREFIXES: Final[tuple[str, ...]] = (
    "cục ",
    "vụ ",
    "tổng cục ",
    "sở ",
    "phòng ",
    "chi cục ",
    "thanh tra ",
    "văn phòng chính phủ",
    "văn phòng bộ",
    "văn phòng ubnd",
    "văn phòng ủy ban nhân dân",
    "bảo hiểm xã hội",
    "tổng liên đoàn lao động",
    "liên đoàn lao động",
    "liên đoàn thương mại",
    "trung tâm ",
    "ban quản lý ",
    "ban chỉ đạo ",
    "hội đồng quản trị",
    "đại hội đồng cổ đông",
    "tổng giám đốc",
    "giám đốc công ty",
    "công ty ",
)

# =============================================================================
# 2. PHÂN TÍCH THỂ THỨC SỐ HIỆU VĂN BẢN (OFFICIAL NUMBER ANALYZER)
# =============================================================================

_LEADING_SO_PREFIX_RE = re.compile(
    r"^(?:luật\s+số|bộ\s+luật\s+số|pháp\s+lệnh\s+số|nghị\s+định\s+số|"
    r"thông\s+tư\s+số|quyết\s+định\s+số|nghị\s+quyết\s+số|số)\s*:?\s*",
    re.IGNORECASE,
)

# 1) Văn bản hợp nhất: 01/VBHN-VPQH, 15/VBHN-BCT, 08/2023/VBHN-VPQH
_VBHN_NUMBER_RE = re.compile(
    r"^(\d+[A-Z]?)\s*/\s*(?:(19\d{2}|20\d{2})\s*/\s*)?VBHN\s*-\s*([A-ZĐ0-9\-]+)$",
    re.IGNORECASE,
)

# 2) Quốc hội có năm: 91/2015/QH13, 45/2019/QH14, 142/2024/QH15
_QH_YEAR_RE = re.compile(
    r"^(\d+[A-Z]?)\s*/\s*(19\d{2}|20\d{2})\s*/\s*(?:([A-ZĐ]+)\s*-\s*)?QH(\d+)$",
    re.IGNORECASE,
)

# 3) UBTVQH có năm: 02/2020/UBTVQH14, 10/2003/PL-UBTVQH11
_UBTVQH_YEAR_RE = re.compile(
    r"^(\d+[A-Z]?)\s*/\s*(19\d{2}|20\d{2})\s*/\s*(?:(PL|NQ)\s*-\s*)?UBTVQH(\d*)$",
    re.IGNORECASE,
)

# 4) Số hiệu QPPL chuẩn có năm: 145/2020/NĐ-CP, 15/2020/QĐ-TTg, 10/2020/TT-BLĐTBXH
_QPPL_WITH_YEAR_RE = re.compile(
    r"^(\d+[A-Z]?)\s*/\s*(19\d{2}|20\d{2})\s*/\s*([A-ZĐ]+)\s*-\s*([A-ZĐ0-9\-]+)$",
    re.IGNORECASE,
)

# 5) Số hiệu không có năm: 1234/QĐ-TTg, 105/NQ-CP, 16/CT-TTg, 123/BCT-XNK
_NO_YEAR_CODE_RE = re.compile(
    r"^(\d+[A-Z]?)\s*/\s*([A-ZĐ0-9]+)\s*-\s*([A-ZĐ0-9\-]+)$",
    re.IGNORECASE,
)

_ADMIN_DOC_TYPE_ABBRS: Final[frozenset[str]] = frozenset(
    {
        "QĐ",
        "QD",
        "NQ",
        "CT",
        "TB",
        "BC",
        "KH",
        "TTR",
        "GM",
        "HD",
        "CV",
        "CĐ",
        "CD",
        "KL",
        "PA",
        "ĐA",
        "DA",
        "GP",
        "GCN",
        "BB",
        "TL",
        "CTr",
        "CTR",
        "QĐXP",
    }
)


@dataclass(frozen=True)
class OfficialNumberAnalysis:
    """Kết quả giải mã cấu trúc pháp quy của số và ký hiệu văn bản."""

    raw_number: str
    normalized_number: str
    has_number: bool
    year: int | None = None
    type_abbr: str | None = None
    agency_abbr: str | None = None
    is_consolidated: bool = False
    is_normative_pattern: bool = False
    is_admin_pattern: bool = False
    is_official_letter_pattern: bool = False
    inferred_group: DocumentGroup | None = None
    inferred_type: DocumentType | None = None
    authority_spec: AuthoritySpec | None = None


def normalize_vi_text(text: str | None) -> str:
    """Chuẩn hóa chuỗi tiếng Việt về dạng Unicode NFC, gộp khoảng trắng và đồng nhất dấu gạch ngang."""
    if not text:
        return ""
    nfc = unicodedata.normalize("NFC", str(text))
    nfc = nfc.replace("\u00a0", " ").replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", nfc).strip()


def normalize_vi_lower(text: str | None) -> str:
    """Chuẩn hóa chuỗi tiếng Việt về NFC chữ thường để so khớp từ khóa ổn định."""
    return normalize_vi_text(text).lower()


def _resolve_agency_abbr(agency_abbr: str) -> AuthoritySpec | None:
    """Ánh xạ phần ký hiệu viết tắt cơ quan trong số hiệu sang `AuthoritySpec` chuẩn."""
    upper = agency_abbr.strip().upper().replace("Đ", "Đ")
    ascii_upper = upper.replace("Đ", "D")

    if upper == "VPQH":
        return AUTHORITY_CATALOG["VAN_PHONG_QUOC_HOI"]
    if upper.startswith("QH"):
        return AUTHORITY_CATALOG["QUOC_HOI"]
    if "UBTVQH" in ascii_upper:
        return AUTHORITY_CATALOG["UBTVQH"]
    if upper == "CP" or upper.startswith("CP-"):
        return AUTHORITY_CATALOG["CHINH_PHU"]
    if upper == "TTG":
        return AUTHORITY_CATALOG["THU_TUONG_CHINH_PHU"]
    if upper == "CTN":
        return AUTHORITY_CATALOG["CHU_TICH_NUOC"]
    if ascii_upper in {"BLDTBXH", "LDTBXH"}:
        return AUTHORITY_CATALOG["BO_LAO_DONG_TBXH"]
    if ascii_upper in {"BKHDT", "KHDT"}:
        return AUTHORITY_CATALOG["BO_KE_HOACH_DAU_TU"]
    if upper == "BCT" or upper == "BTM":
        return AUTHORITY_CATALOG["BO_CONG_THUONG"]
    if upper == "BTP":
        return AUTHORITY_CATALOG["BO_TU_PHAP"]
    if upper == "BTC":
        return AUTHORITY_CATALOG["BO_TAI_CHINH"]
    if upper == "NHNN":
        return AUTHORITY_CATALOG["NGAN_HANG_NHA_NUOC"]
    if ascii_upper in {"TANDTC", "HDTP"} or "TANDTC" in ascii_upper:
        return AUTHORITY_CATALOG["TAND_TOI_CAO"]
    if ascii_upper in {"VKSNDTC", "VKSTC"}:
        return AUTHORITY_CATALOG["VKSND_TOI_CAO"]
    if "UBND" in ascii_upper:
        return AUTHORITY_CATALOG["UBND_CAP_TINH"]
    # Các tổ chức / đơn vị trực thuộc không thuộc chủ thể ban hành VBQPPL
    if ascii_upper in {
        "VPCP",
        "TCT",
        "TCHQ",
        "BHXH",
        "TLĐ",
        "TLD",
        "HDQT",
        "DHDCD",
        "XNK",
        "DKKD",
    }:
        return AUTHORITY_CATALOG["CO_QUAN_KHAC"]
    return None


def analyze_official_number(official_number: str | None) -> OfficialNumberAnalysis:
    """Phân tích thể thức số hiệu để phân biệt VBQPPL, Văn bản hợp nhất và Văn bản hành chính.

    Args:
        official_number: Chuỗi số, ký hiệu văn bản (ví dụ `15/2020/QĐ-TTg`, `1234/QĐ-TTg`,
            `01/VBHN-VPQH`, `123/BCT-XNK`).

    Returns:
        Đối tượng `OfficialNumberAnalysis` chứa các cờ cấu trúc và gợi ý nhóm/loại văn bản.
    """
    raw = official_number or ""
    cleaned = normalize_vi_text(raw)
    cleaned = _LEADING_SO_PREFIX_RE.sub("", cleaned).strip()
    if not cleaned or cleaned.lower() in {"không số", "khong so"}:
        return OfficialNumberAnalysis(
            raw_number=raw,
            normalized_number="",
            has_number=False,
        )

    upper = cleaned.upper()

    # 1. Kiểm tra Văn bản hợp nhất (.../VBHN-...)
    m_vbhn = _VBHN_NUMBER_RE.match(upper)
    if m_vbhn or "/VBHN-" in upper or upper.startswith("VBHN-"):
        year_val = int(m_vbhn.group(2)) if (m_vbhn and m_vbhn.group(2)) else None
        agency_part = m_vbhn.group(3) if m_vbhn else upper.split("VBHN-")[-1]
        auth = _resolve_agency_abbr(agency_part) or resolve_authority_from_number(upper)
        return OfficialNumberAnalysis(
            raw_number=raw,
            normalized_number=upper,
            has_number=True,
            year=year_val,
            type_abbr="VBHN",
            agency_abbr=agency_part,
            is_consolidated=True,
            is_normative_pattern=False,
            is_admin_pattern=False,
            inferred_group=DocumentGroup.VAN_BAN_HOP_NHAT,
            inferred_type=DocumentType.CONSOLIDATED_DOC,
            authority_spec=auth,
        )

    # 2. Kiểm tra văn bản của Quốc hội có năm (91/2015/QH13, 42/2017/QH14)
    m_qh = _QH_YEAR_RE.match(upper)
    if m_qh:
        year_val = int(m_qh.group(2))
        opt_type = (m_qh.group(3) or "").upper() or None
        inferred_t = DocumentType.RESOLUTION if opt_type == "NQ" else None
        return OfficialNumberAnalysis(
            raw_number=raw,
            normalized_number=upper,
            has_number=True,
            year=year_val,
            type_abbr=opt_type or "QH",
            agency_abbr=f"QH{m_qh.group(4)}",
            is_normative_pattern=True,
            inferred_group=DocumentGroup.VBQPPL,
            inferred_type=inferred_t,
            authority_spec=AUTHORITY_CATALOG["QUOC_HOI"],
        )

    # 3. Kiểm tra văn bản của UBTVQH có năm (02/2020/UBTVQH14, 10/2003/PL-UBTVQH11)
    m_ubtvqh = _UBTVQH_YEAR_RE.match(upper)
    if m_ubtvqh:
        year_val = int(m_ubtvqh.group(2))
        opt_type = (m_ubtvqh.group(3) or "").upper() or None
        inferred_t: DocumentType | None = None
        if opt_type == "PL":
            inferred_t = DocumentType.ORDINANCE
        elif opt_type == "NQ":
            inferred_t = DocumentType.RESOLUTION
        return OfficialNumberAnalysis(
            raw_number=raw,
            normalized_number=upper,
            has_number=True,
            year=year_val,
            type_abbr=opt_type or "UBTVQH",
            agency_abbr=f"UBTVQH{m_ubtvqh.group(4)}",
            is_normative_pattern=True,
            inferred_group=DocumentGroup.VBQPPL,
            inferred_type=inferred_t,
            authority_spec=AUTHORITY_CATALOG["UBTVQH"],
        )

    # 4. Kiểm tra thể thức có /năm/ ở giữa: <số>/<năm>/<loại>-<cơ quan>
    m_qppl = _QPPL_WITH_YEAR_RE.match(upper)
    if m_qppl:
        year_val = int(m_qppl.group(2))
        t_abbr = m_qppl.group(3).upper()
        a_abbr = m_qppl.group(4).upper()
        t_ascii = t_abbr.replace("Đ", "D")

        # Trường hợp liên tịch nhiều cơ quan (VD: TTLT-BTP-TANDTC-VKSNDTC)
        first_agency = a_abbr.split("-")[0]
        auth = _resolve_agency_abbr(a_abbr) or _resolve_agency_abbr(first_agency) or resolve_authority_from_number(upper)

        if t_ascii == "CT":
            # Chỉ thị không phải là VBQPPL theo Luật Ban hành VBQPPL hiện hành
            return OfficialNumberAnalysis(
                raw_number=raw,
                normalized_number=upper,
                has_number=True,
                year=year_val,
                type_abbr=t_abbr,
                agency_abbr=a_abbr,
                is_normative_pattern=False,
                is_admin_pattern=True,
                inferred_group=DocumentGroup.VAN_BAN_HANH_CHINH,
                inferred_type=DocumentType.OTHER,
                authority_spec=auth,
            )

        doc_type = DocumentType.OTHER
        if t_ascii == "ND":
            doc_type = DocumentType.DECREE
        elif t_abbr == "TT":
            doc_type = DocumentType.CIRCULAR
        elif t_abbr.startswith("TTLT"):
            doc_type = DocumentType.JOINT_CIRCULAR
        elif t_abbr in {"NQ", "NQLT"}:
            doc_type = DocumentType.RESOLUTION
        elif t_ascii == "QD":
            if first_agency == "TTG":
                doc_type = DocumentType.PM_DECISION
            elif auth and auth.authority_id in _MINISTRY_AUTHORITIES and year_val >= 2009:
                # Từ Luật BHVBQPPL 2008 (hiệu lực 2009), Bộ trưởng không ban hành Quyết định QPPL
                return OfficialNumberAnalysis(
                    raw_number=raw,
                    normalized_number=upper,
                    has_number=True,
                    year=year_val,
                    type_abbr=t_abbr,
                    agency_abbr=a_abbr,
                    is_normative_pattern=False,
                    is_admin_pattern=True,
                    inferred_group=DocumentGroup.VAN_BAN_HANH_CHINH,
                    inferred_type=DocumentType.ADMIN_DECISION,
                    authority_spec=auth,
                )
            elif auth and not auth.can_issue_normative:
                return OfficialNumberAnalysis(
                    raw_number=raw,
                    normalized_number=upper,
                    has_number=True,
                    year=year_val,
                    type_abbr=t_abbr,
                    agency_abbr=a_abbr,
                    is_normative_pattern=False,
                    is_admin_pattern=True,
                    inferred_group=DocumentGroup.VAN_BAN_HANH_CHINH,
                    inferred_type=DocumentType.ADMIN_DECISION,
                    authority_spec=auth,
                )
            else:
                doc_type = DocumentType.OTHER
        elif t_abbr == "PL":
            doc_type = DocumentType.ORDINANCE

        can_norm = True if auth is None else auth.can_issue_normative
        return OfficialNumberAnalysis(
            raw_number=raw,
            normalized_number=upper,
            has_number=True,
            year=year_val,
            type_abbr=t_abbr,
            agency_abbr=a_abbr,
            is_normative_pattern=can_norm,
            is_admin_pattern=not can_norm,
            inferred_group=DocumentGroup.VBQPPL if can_norm else DocumentGroup.VAN_BAN_HANH_CHINH,
            inferred_type=doc_type if can_norm else (
                DocumentType.ADMIN_DECISION if t_ascii == "QD" else doc_type
            ),
            authority_spec=auth,
        )

    # 5. Kiểm tra thể thức KHÔNG có /năm/: 1234/QĐ-TTg, 105/NQ-CP, 123/BCT-XNK
    m_admin = _NO_YEAR_CODE_RE.match(upper)
    if m_admin:
        left_code = m_admin.group(2).upper()
        right_code = m_admin.group(3).upper()
        left_ascii = left_code.replace("Đ", "D")

        if left_code in _ADMIN_DOC_TYPE_ABBRS or left_ascii in _ADMIN_DOC_TYPE_ABBRS:
            first_agency = right_code.split("-")[0]
            auth = (
                _resolve_agency_abbr(right_code)
                or _resolve_agency_abbr(first_agency)
                or resolve_authority_from_number(upper)
            )
            if left_ascii == "QD":
                inferred_t = DocumentType.ADMIN_DECISION
            elif left_code == "NQ":
                inferred_t = DocumentType.RESOLUTION
            elif left_code == "CV":
                inferred_t = DocumentType.OFFICIAL_LETTER
            else:
                inferred_t = DocumentType.OTHER

            return OfficialNumberAnalysis(
                raw_number=raw,
                normalized_number=upper,
                has_number=True,
                type_abbr=left_code,
                agency_abbr=right_code,
                is_normative_pattern=False,
                is_admin_pattern=True,
                is_official_letter_pattern=(left_code == "CV"),
                inferred_group=DocumentGroup.VAN_BAN_HANH_CHINH,
                inferred_type=inferred_t,
                authority_spec=auth,
            )

        # Công văn theo Nghị định 30/2020/NĐ-CP: <số>/<CƠ_QUAN_BAN_HÀNH>-<ĐƠN_VỊ_SOẠN_THẢO>
        # Ví dụ: 123/BCT-XNK, 4567/BLĐTBXH-QHLĐTL, 890/BKHĐT-ĐKKD
        auth = _resolve_agency_abbr(left_code) or resolve_authority_from_number(upper)
        return OfficialNumberAnalysis(
            raw_number=raw,
            normalized_number=upper,
            has_number=True,
            type_abbr="CV",
            agency_abbr=left_code,
            is_normative_pattern=False,
            is_admin_pattern=True,
            is_official_letter_pattern=True,
            inferred_group=DocumentGroup.VAN_BAN_HANH_CHINH,
            inferred_type=DocumentType.OFFICIAL_LETTER,
            authority_spec=auth or AUTHORITY_CATALOG["CO_QUAN_KHAC"],
        )

    # Dự phòng cho các biến thể số hiệu khác
    fallback_auth = resolve_authority_from_number(upper)
    return OfficialNumberAnalysis(
        raw_number=raw,
        normalized_number=upper,
        has_number=True,
        authority_spec=fallback_auth,
    )


# =============================================================================
# 3. NHẬN DIỆN CƠ QUAN BAN HÀNH KẾT HỢP SỐ HIỆU & CHUỖI TÊN CƠ QUAN
# =============================================================================

_AUTHORITY_NAME_PATTERNS: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("VAN_PHONG_QUOC_HOI", ("văn phòng quốc hội", "chủ nhiệm văn phòng quốc hội", "vpqh")),
    ("UBTVQH", ("ủy ban thường vụ quốc hội", "uỷ ban thường vụ quốc hội", "ubtvqh")),
    ("QUOC_HOI", ("quốc hội",)),
    ("CHU_TICH_NUOC", ("chủ tịch nước", "văn phòng chủ tịch nước")),
    ("THU_TUONG_CHINH_PHU", ("thủ tướng chính phủ", "thủ tướng", "phó thủ tướng")),
    ("CHINH_PHU", ("chính phủ",)),
    ("TAND_TOI_CAO", ("tòa án nhân dân tối cao", "toà án nhân dân tối cao", "hội đồng thẩm phán", "tandtc")),
    ("VKSND_TOI_CAO", ("viện kiểm sát nhân dân tối cao", "vksnd tối cao", "vksndtc")),
    (
        "BO_LAO_DONG_TBXH",
        (
            "bộ lao động - thương binh và xã hội",
            "bộ lao động thương binh và xã hội",
            "bộ trưởng bộ lao động",
            "blđtbxh",
            "bldtbxh",
        ),
    ),
    (
        "BO_KE_HOACH_DAU_TU",
        (
            "bộ kế hoạch và đầu tư",
            "bộ trưởng bộ kế hoạch và đầu tư",
            "bkhđt",
            "bkhdt",
        ),
    ),
    ("BO_CONG_THUONG", ("bộ công thương", "bộ trưởng bộ công thương", "bộ thương mại")),
    ("BO_TU_PHAP", ("bộ tư pháp", "bộ trưởng bộ tư pháp")),
    ("BO_TAI_CHINH", ("bộ tài chính", "bộ trưởng bộ tài chính")),
    ("NGAN_HANG_NHA_NUOC", ("ngân hàng nhà nước", "thống đốc ngân hàng nhà nước", "nhnn")),
    (
        "UBND_CAP_TINH",
        (
            "ủy ban nhân dân tỉnh",
            "uỷ ban nhân dân tỉnh",
            "ủy ban nhân dân thành phố",
            "uỷ ban nhân dân thành phố",
            "ủy ban nhân dân cấp tỉnh",
            "ủy ban nhân dân",
            "uỷ ban nhân dân",
            "chủ tịch ủy ban nhân dân",
            "chủ tịch ubnd",
            "ubnd",
        ),
    ),
)


def resolve_issuing_authority(
    *,
    official_number: str = "",
    issuing_authority: str = "",
    title: str = "",
    content: str = "",
    number_analysis: OfficialNumberAnalysis | None = None,
) -> AuthoritySpec | None:
    """Xác định cơ quan ban hành từ tên cơ quan, số hiệu văn bản và phần mở đầu.

    Kiểm tra nghiêm ngặt trường hợp đơn vị cấp dưới trực thuộc Bộ (như Cục, Vụ, Tổng cục, Sở,
    Văn phòng Chính phủ, HĐQT doanh nghiệp) để trả về `CO_QUAN_KHAC` (`can_issue_normative=False`),
    tránh nhầm lẫn với Bộ chủ quản khi tên đơn vị có dạng `"Cục X - Bộ Y"`.
    """
    auth_text = normalize_vi_lower(issuing_authority)
    num_info = number_analysis or analyze_official_number(official_number)

    if auth_text:
        # Chặn trước các đơn vị trực thuộc không có thẩm quyền ban hành VBQPPL độc lập
        if any(auth_text.startswith(prefix) for prefix in _SUBORDINATE_AGENCY_PREFIXES):
            return AUTHORITY_CATALOG["CO_QUAN_KHAC"]

        # Văn phòng Chủ tịch nước là cơ quan hành chính giúp việc, không ban hành VBQPPL
        if auth_text.startswith("văn phòng chủ tịch nước"):
            return AUTHORITY_CATALOG["CO_QUAN_KHAC"]

        for auth_id, patterns in _AUTHORITY_NAME_PATTERNS:
            for pat in patterns:
                if pat in auth_text:
                    return AUTHORITY_CATALOG[auth_id]

        # Nếu có chuỗi cơ quan ban hành rõ ràng nhưng không thuộc chủ thể luật định (VD: Công ty ABC, Hội...)
        return AUTHORITY_CATALOG["CO_QUAN_KHAC"]

    if num_info.authority_spec is not None:
        return num_info.authority_spec

    # Suy luận thận trọng từ tiêu đề chính thức đối với các loại văn bản độc quyền chủ thể
    title_low = normalize_vi_lower(title)
    if title_low.startswith(("hiến pháp", "bộ luật ", "luật ")):
        return AUTHORITY_CATALOG["QUOC_HOI"]
    if title_low.startswith("pháp lệnh"):
        return AUTHORITY_CATALOG["UBTVQH"]
    if title_low.startswith("nghị định"):
        return AUTHORITY_CATALOG["CHINH_PHU"]

    # Quét phần đầu văn bản (tối đa 400 ký tự đầu tiên chứa quốc hiệu / tên cơ quan ban hành)
    header_low = normalize_vi_lower(content[:400])
    if header_low:
        for prefix in _SUBORDINATE_AGENCY_PREFIXES:
            if prefix in header_low[:160]:
                return AUTHORITY_CATALOG["CO_QUAN_KHAC"]
        for auth_id, patterns in _AUTHORITY_NAME_PATTERNS:
            if auth_id == "QUOC_HOI":
                # Tránh khớp nhầm "Căn cứ Luật ... của Quốc hội" trong phần căn cứ
                continue
            for pat in patterns:
                if pat in header_low[:200]:
                    return AUTHORITY_CATALOG[auth_id]

    return None


# =============================================================================
# 4. PHÂN TÍCH TÍN HIỆU NỘI DUNG QUY PHẠM VS HÀNH CHÍNH / HỢP NHẤT / PHÁP ĐIỂN
# =============================================================================

_CONSOLIDATED_PATTERNS: Final[tuple[str, ...]] = (
    "văn bản hợp nhất",
    "hợp nhất luật",
    "hợp nhất bộ luật",
    "hợp nhất pháp lệnh",
    "hợp nhất nghị định",
    "hợp nhất thông tư",
    "xác thực văn bản hợp nhất",
    "hợp nhất từ các văn bản",
)

_CODIFICATION_PATTERNS: Final[tuple[str, ...]] = (
    "bộ pháp điển",
    "đề mục pháp điển",
    "chủ đề pháp điển",
    "pháp điển hệ thống quy phạm pháp luật",
    "kết quả pháp điển",
    "kết quả hệ thống hóa văn bản quy phạm pháp luật",
    "công bố kết quả hệ thống hóa",
    "danh mục văn bản quy phạm pháp luật hết hiệu lực",
    "kế hoạch hệ thống hóa văn bản quy phạm pháp luật",
)

_TREATY_TITLE_PREFIXES: Final[tuple[str, ...]] = (
    "điều ước quốc tế",
    "công ước ",
    "hiệp định ",
    "hiệp ước ",
    "nghị định thư ",
    "hiến chương ",
)

_REFERENCE_TITLE_PATTERNS: Final[tuple[str, ...]] = (
    "giáo trình ",
    "bình luận khoa học",
    "tài liệu tham khảo",
    "tài liệu tập huấn",
    "sổ tay pháp luật",
    "chuyên đề nghiên cứu",
    "bài giảng ",
)

_NORMATIVE_CONTENT_SIGNALS: Final[tuple[str, ...]] = (
    "phạm vi điều chỉnh",
    "đối tượng áp dụng",
    "giải thích từ ngữ",
    "nguyên tắc áp dụng",
    "quy định chi tiết một số điều",
    "quy định chi tiết thi hành",
    "hướng dẫn thi hành một số điều",
    "áp dụng đối với cơ quan, tổ chức, cá nhân",
    "ban hành kèm theo quyết định này quy định",
    "ban hành kèm theo thông tư này",
    "ban hành kèm theo nghị định này",
    "căn cứ luật ban hành văn bản quy phạm pháp luật",
)

_NORMATIVE_PREAMBLE_SIGNALS: Final[tuple[str, ...]] = (
    "căn cứ hiến pháp",
    "căn cứ luật tổ chức chính phủ",
    "căn cứ luật tổ chức quốc hội",
    "căn cứ luật tổ chức chính quyền địa phương",
    "căn cứ luật tổ chức tòa án nhân dân",
    "theo đề nghị của bộ trưởng",
    "chính phủ ban hành nghị định",
    "thủ tướng chính phủ ban hành quyết định",
)

_ADMIN_INDIVIDUAL_SIGNALS: Final[tuple[str, ...]] = (
    "về việc bổ nhiệm",
    "bổ nhiệm ông ",
    "bổ nhiệm bà ",
    "bổ nhiệm lại",
    "về việc miễn nhiệm",
    "miễn nhiệm ông ",
    "miễn nhiệm bà ",
    "về việc điều động",
    "thi hành kỷ luật đối với",
    "kéo dài thời gian giữ chức vụ",
    "nghỉ hưu để hưởng chế độ",
    "tặng bằng khen",
    "tặng cờ thi đua",
    "về việc khen thưởng",
    "phong tặng danh hiệu",
    "xử phạt vi phạm hành chính đối với",
    "cưỡng chế thi hành quyết định xử phạt",
    "thu hồi đất của hộ",
    "thu hồi giấy phép của công ty",
    "chấp thuận chủ trương đầu tư dự án",
    "phê duyệt dự toán",
    "phê duyệt kế hoạch lựa chọn nhà thầu",
    "phê duyệt danh sách",
    "thành lập ban chỉ đạo",
    "thành lập tổ công tác",
    "thành lập đoàn thanh tra",
    "thành lập đoàn kiểm tra",
    "công bố thủ tục hành chính",
    "cử đoàn công tác",
    "giao dự toán ngân sách",
)

_OFFICIAL_LETTER_SIGNALS: Final[tuple[str, ...]] = (
    "kính gửi:",
    "trả lời công văn số",
    "phúc đáp công văn",
    "nhận được công văn số",
    "nhận được văn bản số",
    "về vấn đề này, bộ ",
    "bộ công thương có ý kiến như sau",
    "bộ lao động - thương binh và xã hội có ý kiến",
    "bộ kế hoạch và đầu tư có ý kiến",
    "bộ tư pháp có ý kiến",
    "bộ tài chính có ý kiến",
)


@dataclass(frozen=True)
class ContentSignalAnalysis:
    """Tổng hợp các tín hiệu hình thức và nội dung rút ra từ tiêu đề và thân văn bản."""

    consolidated_matches: tuple[str, ...] = ()
    codification_matches: tuple[str, ...] = ()
    treaty_matches: tuple[str, ...] = ()
    reference_matches: tuple[str, ...] = ()
    normative_matches: tuple[str, ...] = ()
    preamble_matches: tuple[str, ...] = ()
    admin_individual_matches: tuple[str, ...] = ()
    official_letter_matches: tuple[str, ...] = ()


def analyze_content_signals(title: str, content: str = "") -> ContentSignalAnalysis:
    """Quét tiêu đề và phần nội dung mở đầu/điều khoản để thu thập tín hiệu bản chất văn bản."""
    title_low = normalize_vi_lower(title)
    # Quét tiêu đề + 4.000 ký tự đầu và 1.500 ký tự cuối (chứa phần xác thực VBHN / nơi nhận)
    if len(content) > 6000:
        sampled_body = content[:4500] + "\n" + content[-1500:]
    else:
        sampled_body = content
    body_low = normalize_vi_lower(sampled_body)
    combined = f"{title_low}\n{body_low}"

    consolidated = tuple(p for p in _CONSOLIDATED_PATTERNS if p in combined)
    codification = tuple(p for p in _CODIFICATION_PATTERNS if p in combined)

    # Chỉ coi là Điều ước quốc tế khi chính tiêu đề là Công ước/Hiệp định/Nghị định thư,
    # tránh nhầm Nghị định/Thông tư trong nước ban hành để thực thi Hiệp định.
    treaty = tuple(p.strip() for p in _TREATY_TITLE_PREFIXES if title_low.startswith(p))
    reference = tuple(p.strip() for p in _REFERENCE_TITLE_PATTERNS if p in title_low)

    normative = tuple(p for p in _NORMATIVE_CONTENT_SIGNALS if p in combined)
    preamble = tuple(p for p in _NORMATIVE_PREAMBLE_SIGNALS if p in combined)
    admin_ind = tuple(p for p in _ADMIN_INDIVIDUAL_SIGNALS if p in combined)

    letter_hits = [p for p in _OFFICIAL_LETTER_SIGNALS if p in combined]
    if title_low.startswith(("công văn ", "v/v ", "vv ")):
        letter_hits.insert(0, title_low.split()[0])

    return ContentSignalAnalysis(
        consolidated_matches=consolidated,
        codification_matches=codification,
        treaty_matches=treaty,
        reference_matches=reference,
        normative_matches=normative,
        preamble_matches=preamble,
        admin_individual_matches=admin_ind,
        official_letter_matches=tuple(letter_hits),
    )


def infer_doc_type_from_title(title: str) -> DocumentType | None:
    """Nhận diện sơ bộ loại hình thể thức (`DocumentType`) từ cụm từ mở đầu tiêu đề.

    Lưu ý: Hàm này KHÔNG quyết định `DocumentGroup` hay `is_normative` (ví dụ tiêu đề bắt đầu bằng
    `"Quyết định"` chỉ cho biết đây là một dạng quyết định, việc xếp `PM_DECISION` / `OTHER` QPPL hay
    `ADMIN_DECISION` hành chính bắt buộc phải qua bộ hợp nhất 3 chiều ở `LegalDocumentClassifier`).
    """
    t = normalize_vi_lower(title)
    if not t:
        return None
    if t.startswith("hiến pháp"):
        return DocumentType.CONSTITUTION
    if t.startswith("bộ luật"):
        return DocumentType.CODE
    if t.startswith("luật"):
        return DocumentType.LAW
    if t.startswith("pháp lệnh"):
        return DocumentType.ORDINANCE
    if t.startswith("nghị định") and not t.startswith("nghị định thư"):
        return DocumentType.DECREE
    if t.startswith("thông tư liên tịch"):
        return DocumentType.JOINT_CIRCULAR
    if t.startswith("thông tư"):
        return DocumentType.CIRCULAR
    if t.startswith(("nghị quyết", "nghị quyết liên tịch")):
        return DocumentType.RESOLUTION
    if t.startswith(("công văn", "v/v ", "vv ")):
        return DocumentType.OFFICIAL_LETTER
    if t.startswith("văn bản hợp nhất"):
        return DocumentType.CONSOLIDATED_DOC
    return None


def can_authority_issue_normative_type(
    authority: AuthoritySpec | None,
    doc_type: DocumentType,
    *,
    year: int | None = None,
) -> bool:
    """Kiểm tra chủ thể có thẩm quyền ban hành loại hình VBQPPL tương ứng theo luật định không."""
    if authority is None:
        return False
    if not authority.can_issue_normative:
        return False
    allowed = NORMATIVE_TYPES_BY_AUTHORITY.get(authority.authority_id, frozenset())
    if doc_type in allowed:
        return True
    # Ngoại lệ lịch sử: Trước năm 2009 (Luật BHVBQPPL 1996/2002), Bộ trưởng có ban hành Quyết định QPPL
    if (
        authority.authority_id in _MINISTRY_AUTHORITIES
        and doc_type in {DocumentType.OTHER, DocumentType.ADMIN_DECISION}
        and year is not None
        and year <= 2008
    ):
        return True
    return False


# =============================================================================
# 5. TỪ VỰNG TRỌNG SỐ & ĐỒNG NGHĨA BỔ TRỢ CHO 4 LĨNH VỰC & 47 CHỦ ĐỀ CHUẨN
# =============================================================================

# Các từ đơn / từ ngắn đa nghĩa xuất hiện phổ biến xuyên suốt nhiều ngành luật cần giảm hệ số độc lập
# để tránh một từ chung duy nhất ("thời hạn", "đại diện", "vật", "tài sản") gây dương tính giả.
LOW_SPECIFICITY_TERMS: Final[frozenset[str]] = frozenset(
    {
        "vật",
        "tài sản",
        "đại diện",
        "người đại diện",
        "người được đại diện",
        "thời hạn",
        "thời hiệu",
        "8%",
        "90 ngày",
        "thiện chí",
        "trung thực",
        "pháp nhân",
        "giao hàng",
        "xuất khẩu",
        "nhập khẩu",
        "cách chức",
        "khiển trách",
        "bảo lãnh",
        "cư trú tại việt nam",
        "người có liên quan",
        "đình chỉ hoạt động",
        "giá dịch vụ",
        "hàng mẫu",
    }
)

# Từ đồng nghĩa pháp lý bổ trợ bám sát 100% mã lĩnh vực chuẩn trong DOMAIN_CATALOG
SUPPLEMENTAL_DOMAIN_KEYWORDS: Final[dict[LegalDomain, tuple[str, ...]]] = {
    LegalDomain.CIVIL_LAW: (
        "quan hệ dân sự",
        "chủ thể dân sự",
        "biện pháp bảo đảm thực hiện nghĩa vụ",
        "thế chấp tài sản",
        "cầm cố tài sản",
        "đặt cọc",
        "hợp đồng vay tài sản",
        "hợp đồng tặng cho",
        "hợp đồng thuê tài sản",
        "giao dịch dân sự vô hiệu",
        "di sản thừa kế",
        "hàng thừa kế",
        "năng lực hành vi dân sự",
        "bồi thường thiệt hại do nguồn nguy hiểm cao độ",
    ),
    LegalDomain.LABOR_LAW: (
        "quan hệ lao động",
        "việc làm",
        "lương tối thiểu vùng",
        "làm thêm giờ",
        "nghỉ phép năm",
        "nghỉ thai sản",
        "nội quy lao động",
        "trợ cấp thôi việc",
        "trợ cấp mất việc làm",
        "tai nạn lao động",
        "bệnh nghề nghiệp",
        "giấy phép lao động",
        "đình công",
        "công đoàn cơ sở",
    ),
    LegalDomain.COMMERCIAL_LAW: (
        "hoạt động thương mại",
        "hợp đồng mua bán hàng hóa",
        "xúc tiến thương mại",
        "quản lý ngoại thương",
        "phòng vệ thương mại",
        "xuất xứ hàng hóa",
        "tạm nhập tái xuất",
        "sở giao dịch hàng hóa",
        "giám định thương mại",
        "đấu giá hàng hóa",
        "ủy thác mua bán hàng hóa",
        "trọng tài thương mại",
        "chế tài trong thương mại",
    ),
    LegalDomain.ENTERPRISE_LAW: (
        "quản trị doanh nghiệp",
        "công ty tnhh",
        "ctcp",
        "đại hội đồng cổ đông",
        "giấy chứng nhận đăng ký doanh nghiệp",
        "góp vốn điều lệ",
        "chuyển nhượng cổ phần",
        "chuyển nhượng phần vốn góp",
        "chia công ty",
        "tách công ty",
        "sáp nhập công ty",
        "hợp nhất công ty",
        "doanh nghiệp nhà nước",
        "mở thủ tục phá sản",
    ),
}

# Từ đồng nghĩa pháp lý bổ trợ bám sát 100% 47 mã chủ đề chuẩn trong TOPIC_CATALOG
SUPPLEMENTAL_TOPIC_KEYWORDS: Final[dict[str, tuple[str, ...]]] = {
    "CIVIL_GENERAL": ("tập quán dân sự", "xác lập thực hiện bảo vệ quyền dân sự"),
    "PERSON": ("khai sinh", "giám hộ đương nhiên", "khó khăn trong nhận thức làm chủ hành vi"),
    "LEGAL_ENTITY": ("điều lệ của pháp nhân", "trách nhiệm dân sự của pháp nhân"),
    "PROPERTY": ("quyền khác đối với tài sản", "lối đi qua bất động sản liền kề", "xác lập quyền sở hữu"),
    "CIVIL_TRANSACTION": ("hành vi pháp lý đơn phương", "tuyên bố giao dịch dân sự vô hiệu"),
    "CONTRACT": ("hợp đồng mua bán tài sản", "hợp đồng gia công", "hợp đồng gửi giữ tài sản", "lãi suất quá hạn"),
    "OBLIGATION": ("bảo lưu quyền sở hữu", "thực hiện nghĩa vụ liên đới", "bù trừ nghĩa vụ"),
    "COMPENSATION": ("bồi thường thiệt hại về sức khỏe", "bồi thường thiệt hại về tính mạng", "bồi thường tổn thất tinh thần"),
    "INHERITANCE": ("di chúc hợp pháp", "di chúc bằng văn bản", "di chúc miệng", "chia thừa kế"),
    "CIVIL_REPRESENTATION": ("giao dịch dân sự do người không có quyền đại diện", "ủy quyền đại diện"),
    "CIVIL_LIMITATION": ("thời hiệu yêu cầu tòa án tuyên bố giao dịch dân sự vô hiệu", "thời gian không tính vào thời hiệu khởi kiện"),
    "LABOR_GENERAL": ("nguyên tắc lao động", "lao động cưỡng bức"),
    "LABOR_CONTRACT": ("giao kết hợp đồng lao động điện tử", "hợp đồng thử việc", "kết thúc thời gian thử việc"),
    "RECRUITMENT": ("sổ quản lý lao động", "báo cáo tình hình thay đổi lao động", "đào tạo nâng cao trình độ kỹ năng nghề"),
    "WAGES": ("lương tối thiểu vùng", "lương tối thiểu giờ", "bảng kê trả lương", "lương làm thêm giờ"),
    "WORKING_TIME": ("giờ làm thêm", "tăng ca", "thời giờ làm việc rút ngắn"),
    "REST_TIME": ("nghỉ lễ tết", "nghỉ phép hằng năm", "chế độ thai sản"),
    "DISCIPLINE": ("sa thải người lao động", "bồi thường thiệt hại dụng cụ thiết bị", "trình tự xử lý kỷ luật lao động"),
    "TERMINATION": ("nghỉ việc báo trước", "chấm dứt hợp đồng lao động đúng pháp luật", "nghĩa vụ khi đơn phương chấm dứt hợp đồng lao động"),
    "LABOR_SAFETY": ("huấn luyện an toàn vệ sinh lao động", "bồi thường tai nạn lao động", "trợ cấp tai nạn lao động"),
    "COLLECTIVE_BARGAINING": ("thỏa ước lao động tập thể doanh nghiệp", "thỏa ước lao động tập thể ngành", "hội nghị người lao động"),
    "LABOR_DISPUTE": ("tranh chấp lao động tập thể về quyền", "tranh chấp lao động tập thể về lợi ích", "tòa án giải quyết tranh chấp lao động"),
    "FOREIGN_WORKER": ("cấp giấy phép lao động", "gia hạn giấy phép lao động", "xác nhận không thuộc diện cấp giấy phép lao động"),
    "COMMERCIAL_GENERAL": ("nguyên tắc bình đẳng trước pháp luật của thương nhân", "hoạt động thương mại tại việt nam"),
    "GOODS_SALE": ("giao hàng thiếu", "giao hàng không phù hợp với hợp đồng", "mua bán hàng hóa qua sở giao dịch hàng hóa"),
    "SERVICE_PROVISION": ("cung ứng dịch vụ thương mại", "nghĩa vụ của bên cung ứng dịch vụ"),
    "COMMERCIAL_AGENCY": ("hợp đồng đại lý thương mại", "quyền và nghĩa vụ của bên đại lý"),
    "COMMERCIAL_BROKERAGE": ("hợp đồng môi giới thương mại", "hợp đồng ủy thác mua bán hàng hóa", "gia công thương mại"),
    "PROMOTION": ("chương trình khuyến mại", "thông báo hoạt động khuyến mại", "đăng ký hoạt động khuyến mại", "hạn mức giá trị hàng hóa dịch vụ dùng để khuyến mại"),
    "COMMERCIAL_AUCTION": ("thông báo đấu giá hàng hóa", "văn bản bán đấu giá hàng hóa", "đấu thầu hàng hóa"),
    "LOGISTICS": ("kinh doanh dịch vụ logistics", "giới hạn trách nhiệm của thương nhân kinh doanh dịch vụ logistics", "dịch vụ giám định thương mại"),
    "INTERNATIONAL_TRADE": ("giấy chứng nhận xuất xứ hàng hóa", "chống bán phá giá", "chống trợ cấp", "tự vệ thương mại", "cấm xuất khẩu cấm nhập khẩu"),
    "COMMERCIAL_CONTRACT": ("hợp đồng nhượng quyền thương mại", "hoạt động nhượng quyền thương mại", "franchise"),
    "COMMERCIAL_PENALTY": ("phạt vi phạm hợp đồng thương mại", "mức phạt vi phạm tối đa 8%", "bất khả kháng trong thương mại"),
    "COMMERCIAL_DISPUTE": ("thỏa thuận trọng tài", "phán quyết trọng tài thương mại", "khiếu nại trong hoạt động thương mại"),
    "ENTERPRISE_GENERAL": ("ngành nghề đầu tư kinh doanh có điều kiện", "con dấu của doanh nghiệp", "người quản lý doanh nghiệp"),
    "BUSINESS_REGISTRATION": ("đăng ký kinh doanh", "cấp giấy chứng nhận đăng ký doanh nghiệp", "đăng ký doanh nghiệp qua mạng thông tin điện tử"),
    "ENTERPRISE_TYPES": ("công ty tnhh một thành viên", "công ty tnhh hai thành viên trở lên", "ctcp", "tập đoàn kinh tế"),
    "CHARTER_CAPITAL": ("góp vốn thành lập công ty", "thời hạn góp vốn điều lệ", "định giá tài sản góp vốn"),
    "SHAREHOLDER": ("cổ phần phổ thông", "cổ phần ưu đãi biểu quyết", "cổ phần ưu đãi cổ tức", "chi trả cổ tức"),
    "MEMBER": ("phần vốn góp của thành viên", "hội đồng thành viên công ty trách nhiệm hữu hạn", "tiếp nhận thành viên mới"),
    "CORPORATE_GOVERNANCE": ("quản trị công ty", "cuộc họp đại hội đồng cổ đông", "cuộc họp hội đồng quản trị", "nghị quyết hội đồng quản trị"),
    "LEGAL_REPRESENTATIVE": ("người đại diện theo pháp luật của công ty", "số lượng người đại diện theo pháp luật"),
    "ENTERPRISE_RESTRUCTURING": ("chuyển đổi loại hình doanh nghiệp", "chia tách công ty"),
    "MERGER_ACQUISITION": ("hợp đồng sáp nhập", "hợp đồng hợp nhất", "thâu tóm doanh nghiệp"),
    "DISSOLUTION": ("giải thể tự nguyện", "giải thể bắt buộc", "thông báo tạm ngừng kinh doanh"),
    "BANKRUPTCY": ("nộp đơn yêu cầu mở thủ tục phá sản", "quyết định tuyên bố phá sản", "thẩm phán phụ trách phá sản"),
}

# Kiểm tra tính nhất quán ngay khi nạp module: không cho phép lệch khỏi danh mục gốc của TASK-005
if set(SUPPLEMENTAL_DOMAIN_KEYWORDS.keys()) - set(DOMAIN_CATALOG.keys()):
    raise RuntimeError("SUPPLEMENTAL_DOMAIN_KEYWORDS chứa lĩnh vực nằm ngoài DOMAIN_CATALOG.")
if set(SUPPLEMENTAL_TOPIC_KEYWORDS.keys()) - set(TOPIC_CATALOG.keys()):
    raise RuntimeError("SUPPLEMENTAL_TOPIC_KEYWORDS chứa mã chủ đề nằm ngoài 47 chủ đề chuẩn TOPIC_CATALOG.")


@dataclass(frozen=True)
class CompiledTermPattern:
    """Biểu thức chính quy biên dịch sẵn kèm trọng số độ dài cụm từ cho một thuật ngữ pháp lý."""

    term: str
    regex: re.Pattern[str]
    word_count: int
    specificity_weight: float


def compute_term_specificity_weight(term: str) -> float:
    """Tính trọng số đặc trưng của thuật ngữ: cụm từ ghép chuyên ngành dài có trọng số cao hơn từ đơn."""
    norm = normalize_vi_lower(term)
    words = norm.split()
    n_words = len(words)
    if norm in LOW_SPECIFICITY_TERMS:
        return 0.35
    if n_words <= 1:
        return 0.9
    if n_words == 2:
        return 1.6
    if n_words == 3:
        return 2.2
    return round(2.8 + 0.25 * min(n_words - 4, 4), 2)


def compile_term_pattern(term: str) -> CompiledTermPattern:
    """Biên dịch một thuật ngữ tiếng Việt thành regex có ranh giới từ chính xác."""
    norm = normalize_vi_lower(term)
    # Dùng lookaround chữ/số Unicode để không khớp một phần âm tiết (ví dụ "vật" trong "nhân vật" thì tách âm tiết,
    # nhưng không khớp "an" trong "thanh", và hoạt động đúng với ký tự "%")
    escaped = re.escape(norm).replace(r"\ ", r"\s+")
    pattern = re.compile(rf"(?<![0-9a-zA-ZÀ-ỹđĐ_]){escaped}(?![0-9a-zA-ZÀ-ỹđĐ_])", re.IGNORECASE)
    return CompiledTermPattern(
        term=norm,
        regex=pattern,
        word_count=len(norm.split()),
        specificity_weight=compute_term_specificity_weight(norm),
    )


def build_domain_term_patterns() -> dict[LegalDomain, tuple[CompiledTermPattern, ...]]:
    """Tạo bộ mẫu thuật ngữ biên dịch sẵn cho 4 lĩnh vực (gộp `DOMAIN_CATALOG` + từ vựng bổ trợ)."""
    compiled: dict[LegalDomain, tuple[CompiledTermPattern, ...]] = {}
    for domain, spec in DOMAIN_CATALOG.items():
        seen: set[str] = set()
        patterns: list[CompiledTermPattern] = []
        raw_terms = list(spec.keywords) + list(SUPPLEMENTAL_DOMAIN_KEYWORDS.get(domain, ()))
        for raw_t in raw_terms:
            norm_t = normalize_vi_lower(raw_t)
            if norm_t and norm_t not in seen:
                seen.add(norm_t)
                patterns.append(compile_term_pattern(norm_t))
        # Ưu tiên cụm từ dài trước để che bóng (shadow) các từ đơn nằm bên trong cụm dài
        patterns.sort(key=lambda item: (-item.word_count, -len(item.term)))
        compiled[domain] = tuple(patterns)
    return compiled


def build_topic_term_patterns() -> dict[str, tuple[CompiledTermPattern, ...]]:
    """Tạo bộ mẫu thuật ngữ biên dịch sẵn cho 47 chủ đề chuẩn (gộp `TOPIC_CATALOG` + từ vựng bổ trợ)."""
    compiled: dict[str, tuple[CompiledTermPattern, ...]] = {}
    for code, spec in TOPIC_CATALOG.items():
        seen: set[str] = set()
        patterns: list[CompiledTermPattern] = []
        raw_terms = list(spec.keywords) + list(SUPPLEMENTAL_TOPIC_KEYWORDS.get(code, ()))
        for raw_t in raw_terms:
            norm_t = normalize_vi_lower(raw_t)
            if norm_t and norm_t not in seen:
                seen.add(norm_t)
                patterns.append(compile_term_pattern(norm_t))
        patterns.sort(key=lambda item: (-item.word_count, -len(item.term)))
        compiled[code] = tuple(patterns)
    return compiled


COMPILED_DOMAIN_PATTERNS: Final[dict[LegalDomain, tuple[CompiledTermPattern, ...]]] = (
    build_domain_term_patterns()
)
COMPILED_TOPIC_PATTERNS: Final[dict[str, tuple[CompiledTermPattern, ...]]] = (
    build_topic_term_patterns()
)


__all__ = [
    "COMPILED_DOMAIN_PATTERNS",
    "COMPILED_TOPIC_PATTERNS",
    "LOW_SPECIFICITY_TERMS",
    "NORMATIVE_TYPES_BY_AUTHORITY",
    "SUPPLEMENTAL_DOMAIN_KEYWORDS",
    "SUPPLEMENTAL_TOPIC_KEYWORDS",
    "CompiledTermPattern",
    "ContentSignalAnalysis",
    "OfficialNumberAnalysis",
    "analyze_content_signals",
    "analyze_official_number",
    "build_domain_term_patterns",
    "build_topic_term_patterns",
    "can_authority_issue_normative_type",
    "compile_term_pattern",
    "compute_term_specificity_weight",
    "infer_doc_type_from_title",
    "normalize_vi_lower",
    "normalize_vi_text",
    "resolve_issuing_authority",
]
