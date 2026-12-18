"""Bộ trích xuất 10 loại quan hệ pháp lý cấp Văn bản & Điều/Khoản (`TASK-010`).

Hỗ trợ cả 10 loại quan hệ chuẩn trong `RelationType`:
`AMENDS`, `SUPPLEMENTS`, `REPLACES`, `REPEALS`, `SUSPENDS`, `GUIDES`, `CONSOLIDATES`,
`IMPLEMENTS`, `REFERENCES`, `RELATED_TO`.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass

from src.domain.enums import RelationType


def make_doc_id(*args, **kwargs) -> str:
    from src.data_platform.cleaner import make_doc_id as _make_doc_id

    return _make_doc_id(*args, **kwargs)

_DOC_NUMBER_EXPR = r"([0-9]+(?:/[0-9]{4})?/[A-ZĐa-zđ0-9\-]+)"
_PROVISION_REF_EXPR = (
    r"(?:điểm\s+(?P<point>[a-zđ0-9]+)\s+)?"
    r"(?:khoản\s+(?P<clause>\d+[a-z]?)\s+)?"
    r"Điều\s+(?P<article>\d+[a-zA-ZđĐ]?)"
)

_DEFAULT_TITLE_ALIASES: dict[str, str] = {
    "bộ luật dân sự 2015": "BLDS2015",
    "bộ luật dân sự": "BLDS2015",
    "91/2015/qh13": "BLDS2015",
    "bộ luật lao động 2019": "BLLD2019",
    "bộ luật lao động": "BLLD2019",
    "45/2019/qh14": "BLLD2019",
    "bộ luật lao động 2012": "BLLD2012",
    "10/2012/qh13": "BLLD2012",
    "luật doanh nghiệp 2020": "LDN2020",
    "luật doanh nghiệp": "LDN2020",
    "59/2020/qh14": "LDN2020",
    "luật thương mại 2005": "LTM2005",
    "luật thương mại": "LTM2005",
    "36/2005/qh11": "LTM2005",
}


@dataclass(frozen=True)
class ExtractedDocumentRelation:
    """Một cạnh quan hệ pháp lý trích xuất ở cấp Văn bản."""

    source_doc_id: str
    target_doc_id: str
    relation_type: RelationType
    target_official_number: str = ""
    effective_date: str | None = None
    is_partial: bool = False
    confidence: float = 0.9
    evidence_text: str = ""


@dataclass(frozen=True)
class ExtractedProvisionRelation:
    """Một cạnh quan hệ pháp lý trích xuất ở cấp Điều/Khoản/Điểm."""

    source_unit_id: str
    target_unit_id: str
    source_doc_id: str
    target_doc_id: str
    relation_type: RelationType
    effective_date: str | None = None
    confidence: float = 0.9
    evidence_text: str = ""


@dataclass(frozen=True)
class RelationExtractionResult:
    """Tổng hợp các cạnh cấp Văn bản và cấp Điều/Khoản trích xuất được từ một tài liệu."""

    document_relations: list[ExtractedDocumentRelation]
    provision_relations: list[ExtractedProvisionRelation]


def _norm_key(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").strip().lower().split())


def build_target_unit_id(
    doc_id: str,
    article: str,
    clause: str | None = None,
    point: str | None = None,
) -> str:
    """Tạo mã định danh đơn vị đích chuẩn `<DOC_ID>_Dieu<N>[_Khoan<M>][_Diem<P>]`."""
    uid = f"{doc_id}_Dieu{article.strip()}"
    if clause:
        uid = f"{uid}_Khoan{clause.strip()}"
    if point:
        uid = f"{uid}_Diem{point.strip()}"
    return uid


class LegalRelationExtractor:
    """Trích xuất quan hệ sửa đổi, bổ sung, thay thế, bãi bỏ, đình chỉ, hướng dẫn, hợp nhất, thi hành & dẫn chiếu."""

    _PROVISION_ACTION_PATTERNS: tuple[tuple[RelationType, bool, re.Pattern[str]], ...] = (
        (
            RelationType.AMENDS,
            True,
            re.compile(
                rf"sửa\s+đổi(?:,\s*bổ\s+sung)?\s+{_PROVISION_REF_EXPR}\s+(?:của\s+)?(?P<target>[^.;:\n“”]+)",
                re.IGNORECASE,
            ),
        ),
        (
            RelationType.SUPPLEMENTS,
            True,
            re.compile(
                rf"bổ\s+sung\s+{_PROVISION_REF_EXPR}\s+(?:vào\s+sau\s+Điều\s+\w+\s+)?(?:của\s+)?(?P<target>[^.;:\n“”]+)",
                re.IGNORECASE,
            ),
        ),
        (
            RelationType.REPEALS,
            True,
            re.compile(
                rf"bãi\s+bỏ\s+{_PROVISION_REF_EXPR}\s+(?:của\s+)?(?P<target>[^.;:\n“”]+)",
                re.IGNORECASE,
            ),
        ),
        (
            RelationType.SUSPENDS,
            True,
            re.compile(
                rf"(?:tạm\s+ngưng|đình\s+chỉ)\s+(?:hiệu\s+lực\s+|thi\s+hành\s+)?{_PROVISION_REF_EXPR}\s+(?:của\s+)?(?P<target>[^.;:\n“”]+)",
                re.IGNORECASE,
            ),
        ),
        (
            RelationType.GUIDES,
            False,
            re.compile(
                rf"(?:quy\s+định\s+chi\s+tiết|hướng\s+dẫn(?:\s+thi\s+hành)?)\s+{_PROVISION_REF_EXPR}\s+(?:của\s+)?(?P<target>[^.;:\n“”]+)",
                re.IGNORECASE,
            ),
        ),
        (
            RelationType.REFERENCES,
            False,
            re.compile(
                rf"(?:theo\s+quy\s+định\s+tại|quy\s+định\s+tại|áp\s+dụng\s+theo)\s+{_PROVISION_REF_EXPR}"
                rf"(?:\s+(?:của\s+)?(?P<target>(?:Bộ\s+luật|Luật|Nghị\s+định|Thông\s+tư|Pháp\s+lệnh).*?)"
                rf"(?=\s+(?:và|hoặc|nhưng|trừ\s+trường\s+hợp|theo\s+quy\s+định)\b|[,.;:\n“”]|$))?",
                re.IGNORECASE,
            ),
        ),
    )

    _DOC_ACTION_PATTERNS: tuple[tuple[RelationType, bool, re.Pattern[str]], ...] = (
        (
            RelationType.REPLACES,
            False,
            re.compile(
                rf"thay\s+thế\s+([^.;\n]{{0,120}}?số\s+{_DOC_NUMBER_EXPR})",
                re.IGNORECASE,
            ),
        ),
        (
            RelationType.REPEALS,
            False,
            re.compile(
                rf"bãi\s+bỏ\s+(?:toàn\s+bộ\s+)?((?:Bộ\s+luật|Luật|Nghị\s+định|Thông\s+tư|Quyết\s+định|Nghị\s+quyết)[^.;\n]{{0,120}}?số\s+{_DOC_NUMBER_EXPR})",
                re.IGNORECASE,
            ),
        ),
        (
            RelationType.AMENDS,
            True,
            re.compile(
                rf"sửa\s+đổi,\s*bổ\s+sung\s+một\s+số\s+điều\s+của\s+([^.;\n]{{0,140}}?số\s+{_DOC_NUMBER_EXPR})",
                re.IGNORECASE,
            ),
        ),
        (
            RelationType.SUSPENDS,
            False,
            re.compile(
                rf"(?:tạm\s+ngưng|đình\s+chỉ)\s+(?:hiệu\s+lực|thi\s+hành)\s+((?:Nghị\s+định|Thông\s+tư|Quyết\s+định|Luật)[^.;\n]{{0,120}}?số\s+{_DOC_NUMBER_EXPR})",
                re.IGNORECASE,
            ),
        ),
        (
            RelationType.GUIDES,
            False,
            re.compile(
                rf"(?:quy\s+định\s+chi\s+tiết|hướng\s+dẫn\s+thi\s+hành)\s+(?:một\s+số\s+điều\s+(?:và\s+biện\s+pháp\s+thi\s+hành\s+)?của\s+)?([^.;\n]{{0,140}}?số\s+{_DOC_NUMBER_EXPR})",
                re.IGNORECASE,
            ),
        ),
        (
            RelationType.IMPLEMENTS,
            False,
            re.compile(
                rf"(?:triển\s+khai\s+thi\s+hành|biện\s+pháp\s+thi\s+hành|Căn\s+cứ)\s+([^.;\n]{{0,140}}?số\s+{_DOC_NUMBER_EXPR})",
                re.IGNORECASE,
            ),
        ),
        (
            RelationType.CONSOLIDATES,
            False,
            re.compile(
                rf"(?:hợp\s+nhất|được\s+sửa\s+đổi,\s*bổ\s+sung\s+bởi)\s+([^.;\n]{{0,140}}?số\s+{_DOC_NUMBER_EXPR})",
                re.IGNORECASE,
            ),
        ),
        (
            RelationType.RELATED_TO,
            False,
            re.compile(
                rf"có\s+liên\s+quan\s+(?:trực\s+tiếp\s+)?đến\s+([^.;\n]{{0,120}}?số\s+{_DOC_NUMBER_EXPR})",
                re.IGNORECASE,
            ),
        ),
    )

    _NUMBER_RE = re.compile(_DOC_NUMBER_EXPR, re.IGNORECASE)
    _SELF_REF_RE = re.compile(r"\b(?:Bộ\s+luật|Luật|Nghị\s+định|Thông\s+tư|Quyết\s+định|Pháp\s+lệnh)\s+này\b", re.IGNORECASE)
    _ARTICLE_LINE_RE = re.compile(r"^Điều\s+(\d+[a-zA-ZđĐ]?)\.", re.IGNORECASE)

    def __init__(self, catalog_aliases: Mapping[str, str] | None = None) -> None:
        self.aliases: dict[str, str] = dict(_DEFAULT_TITLE_ALIASES)
        if catalog_aliases:
            for key, doc_id in catalog_aliases.items():
                self.aliases[_norm_key(key)] = doc_id

    def resolve_target_doc(self, raw_target: str | None, current_doc_id: str) -> tuple[str, str]:
        """Phân giải cụm tên/số hiệu văn bản đích về `(target_doc_id, official_number)`."""
        if not raw_target:
            return current_doc_id, ""
        cleaned = raw_target.strip()
        if self._SELF_REF_RE.search(cleaned) or cleaned.lower() in {"này", "điều này"}:
            return current_doc_id, ""
        if m_num := self._NUMBER_RE.search(cleaned):
            off_num = m_num.group(1).strip()
            mapped = self.aliases.get(_norm_key(off_num)) or make_doc_id(off_num)
            return mapped, off_num

        norm = _norm_key(cleaned)
        for alias_key in sorted(self.aliases, key=len, reverse=True):
            if alias_key in norm:
                return self.aliases[alias_key], ""
        return current_doc_id, ""

    def extract(
        self,
        text: str,
        *,
        source_doc_id: str,
        source_unit_id: str | None = None,
        effective_date: str | None = None,
    ) -> RelationExtractionResult:
        """Trích xuất đồng thời các cạnh cấp Văn bản và cấp Điều/Khoản từ văn bản pháp luật."""
        doc_rels: dict[tuple[str, str, RelationType], ExtractedDocumentRelation] = {}
        prov_rels: dict[tuple[str, str, RelationType], ExtractedProvisionRelation] = {}

        current_unit = source_unit_id or f"{source_doc_id}_ROOT"
        for raw_line in (text or "").splitlines():
            line = unicodedata.normalize("NFC", raw_line).strip()
            if not line:
                continue
            if source_unit_id is None:
                if m_art := self._ARTICLE_LINE_RE.match(line):
                    current_unit = f"{source_doc_id}_Dieu{m_art.group(1)}"

            # 1. Quét các hành động và dẫn chiếu ở cấp Điều/Khoản/Điểm
            for rel_type, is_partial_doc, pattern in self._PROVISION_ACTION_PATTERNS:
                for match in pattern.finditer(line):
                    tgt_doc, off_num = self.resolve_target_doc(match.group("target"), source_doc_id)
                    tgt_unit = build_target_unit_id(
                        tgt_doc,
                        match.group("article"),
                        match.group("clause"),
                        match.group("point"),
                    )
                    if tgt_unit == current_unit and rel_type is RelationType.REFERENCES:
                        continue
                    snippet = match.group(0).strip()[:240]
                    pkey = (current_unit, tgt_unit, rel_type)
                    if pkey not in prov_rels:
                        prov_rels[pkey] = ExtractedProvisionRelation(
                            source_unit_id=current_unit,
                            target_unit_id=tgt_unit,
                            source_doc_id=source_doc_id,
                            target_doc_id=tgt_doc,
                            relation_type=rel_type,
                            effective_date=effective_date,
                            confidence=0.92 if off_num else 0.85,
                            evidence_text=snippet,
                        )
                    if tgt_doc != source_doc_id and rel_type is not RelationType.REFERENCES:
                        dkey = (source_doc_id, tgt_doc, rel_type)
                        if dkey not in doc_rels:
                            doc_rels[dkey] = ExtractedDocumentRelation(
                                source_doc_id=source_doc_id,
                                target_doc_id=tgt_doc,
                                relation_type=rel_type,
                                target_official_number=off_num,
                                effective_date=effective_date,
                                is_partial=is_partial_doc,
                                confidence=0.92 if off_num else 0.85,
                                evidence_text=snippet,
                            )

            # 2. Quét các mệnh đề quan hệ ở cấp toàn Văn bản
            for rel_type, is_partial, pattern in self._DOC_ACTION_PATTERNS:
                for match in pattern.finditer(line):
                    off_num = match.group(2).strip()
                    tgt_doc = self.aliases.get(_norm_key(off_num)) or make_doc_id(off_num)
                    if tgt_doc == source_doc_id:
                        continue
                    snippet = match.group(0).strip()[:240]
                    dkey = (source_doc_id, tgt_doc, rel_type)
                    # Không ghi đè cạnh bãi bỏ một phần đã nhận diện ở bước 1 bằng bãi bỏ toàn bộ nếu câu nói 'bãi bỏ khoản/điều'
                    partial_flag = is_partial or any(
                        kw in snippet.lower() for kw in ("một phần", "bãi bỏ điều", "bãi bỏ khoản", "một số điều")
                    )
                    doc_rels[dkey] = ExtractedDocumentRelation(
                        source_doc_id=source_doc_id,
                        target_doc_id=tgt_doc,
                        relation_type=rel_type,
                        target_official_number=off_num,
                        effective_date=effective_date,
                        is_partial=partial_flag,
                        confidence=0.95,
                        evidence_text=snippet,
                    )

        return RelationExtractionResult(
            document_relations=list(doc_rels.values()),
            provision_relations=list(prov_rels.values()),
        )
