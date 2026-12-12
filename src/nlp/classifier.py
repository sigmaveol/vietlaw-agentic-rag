"""Bộ phân loại đa chiều và đa nhãn văn bản pháp luật Việt Nam (`TASK-006`).

Thực thi phân loại đồng thời trên 5 trục độc lập:
1. `doc_group` (`DocumentGroup`): Phân tách nghiêm ngặt `VBQPPL` (`is_normative=True`) khỏi
   `VAN_BAN_HOP_NHAT`, `HE_THONG_HOA_PHAP_DIEN`, `VAN_BAN_HANH_CHINH`, `DIEU_UOC_QUOC_TE`,
   `TAI_LIEU_THAM_KHAO` (`is_normative=False`).
2. `doc_type` (`DocumentType`): Nhận diện 13 loại hình thể thức văn bản.
3. `authority_code` (`str | None`): Mã cơ quan ban hành/xác thực khớp `AUTHORITY_CATALOG`.
4. `domains` (`list[DomainPrediction]`): Phân loại đa nhãn trên 4 lĩnh vực pháp luật cốt lõi.
5. `topics` (`list[TopicPrediction]`): Phân loại đa nhãn trên 47 chủ đề chuẩn kèm từ khóa khớp
   và tùy chọn kết hợp độ tương đồng ngữ nghĩa (`embed_fn`).
"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from src.domain.enums import DocumentGroup, DocumentType, LegalDomain
from src.domain.taxonomy import (
    AUTHORITY_CATALOG,
    DOMAIN_CATALOG,
    TOPIC_CATALOG,
    TOPIC_LIST,
    AuthoritySpec,
)
from src.nlp.taxonomy_rules import (
    COMPILED_DOMAIN_PATTERNS,
    COMPILED_TOPIC_PATTERNS,
    LOW_SPECIFICITY_TERMS,
    CompiledTermPattern,
    ContentSignalAnalysis,
    OfficialNumberAnalysis,
    analyze_content_signals,
    analyze_official_number,
    can_authority_issue_normative_type,
    infer_doc_type_from_title,
    normalize_vi_lower,
    normalize_vi_text,
    resolve_issuing_authority,
)
from src.storage.repositories import DomainAssignment, TopicAssignment

EmbedFn = Callable[[ list[str] ], Sequence[Sequence[float]]]

_TITLE_ZONE_WEIGHT: float = 3.2
_SCOPE_ZONE_WEIGHT: float = 1.8
_BODY_ZONE_WEIGHT: float = 1.0

_DOMAIN_SCORE_SCALE: float = 7.5
_TOPIC_SCORE_SCALE: float = 4.8


@dataclass
class DomainPrediction:
    """Dự đoán một nhãn lĩnh vực pháp luật cho văn bản kèm độ tin cậy và thuật ngữ khớp."""

    domain: LegalDomain
    confidence: float
    is_primary: bool
    matched_terms: list[str] = field(default_factory=list)

    @property
    def domain_code(self) -> str:
        """Mã chuỗi chuẩn của lĩnh vực (`CIVIL_LAW`, `LABOR_LAW`, ...)."""
        return self.domain.value

    def to_assignment(self) -> DomainAssignment:
        """Chuyển đổi sang `DomainAssignment` để nạp trực tiếp vào `LegalRepository`."""
        return DomainAssignment(
            domain_code=self.domain,
            confidence=self.confidence,
            is_primary=self.is_primary,
        )


@dataclass
class TopicPrediction:
    """Dự đoán một nhãn chủ đề pháp lý (thuộc 47 chủ đề chuẩn) kèm độ tin cậy và thuật ngữ khớp."""

    topic_code: str
    domain: LegalDomain
    confidence: float
    matched_terms: list[str] = field(default_factory=list)

    @property
    def name_vi(self) -> str:
        """Tên tiếng Việt chuẩn của chủ đề từ `TOPIC_CATALOG`."""
        return TOPIC_CATALOG[self.topic_code].name_vi

    def to_assignment(self) -> TopicAssignment:
        """Chuyển đổi sang `TopicAssignment` để nạp trực tiếp vào `LegalRepository`."""
        return TopicAssignment(
            topic_code=self.topic_code,
            confidence=self.confidence,
        )


@dataclass
class ClassificationResult:
    """Kết quả phân loại toàn diện của một văn bản pháp luật hoặc hành chính."""

    doc_group: DocumentGroup
    doc_type: DocumentType
    is_normative: bool
    authority_code: str | None
    domains: list[DomainPrediction] = field(default_factory=list)
    topics: list[TopicPrediction] = field(default_factory=list)
    reasoning: str = ""
    reasoning_steps: list[str] = field(default_factory=list)

    @property
    def authority_id(self) -> str | None:
        """Bí danh tương thích trực tiếp với khóa ngoại `DocumentModel.authority_id`."""
        return self.authority_code

    @property
    def primary_domain(self) -> LegalDomain | None:
        """Trả về lĩnh vực chính (`is_primary=True`) hoặc `None` nếu ngoài 4 lĩnh vực."""
        for item in self.domains:
            if item.is_primary:
                return item.domain
        return self.domains[0].domain if self.domains else None

    def to_domain_assignments(self) -> list[DomainAssignment]:
        """Xuất danh sách `DomainAssignment` tương thích `LegalRepository.upsert_document_bundle`."""
        return [d.to_assignment() for d in self.domains]

    def to_topic_assignments(self) -> list[TopicAssignment]:
        """Xuất danh sách `TopicAssignment` tương thích `LegalRepository.upsert_document_bundle`."""
        return [t.to_assignment() for t in self.topics]

    def to_dict(self) -> dict[str, Any]:
        """Tuần tự hóa kết quả phân loại sang từ điển JSON chuẩn."""
        payload = asdict(self)
        payload["doc_group"] = self.doc_group.value
        payload["doc_type"] = self.doc_type.value
        payload["domains"] = [
            {
                "domain": d.domain.value,
                "confidence": d.confidence,
                "is_primary": d.is_primary,
                "matched_terms": list(d.matched_terms),
            }
            for d in self.domains
        ]
        payload["topics"] = [
            {
                "topic_code": t.topic_code,
                "domain": t.domain.value,
                "confidence": t.confidence,
                "matched_terms": list(t.matched_terms),
            }
            for t in self.topics
        ]
        return payload


def _cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Tính độ tương đồng cosine thuần Python an toàn với vector 0."""
    if len(vec_a) != len(vec_b) or not vec_a:
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for a, b in zip(vec_a, vec_b):
        fa = float(a)
        fb = float(b)
        dot += fa * fb
        norm_a += fa * fa
        norm_b += fb * fb
    denom = math.sqrt(norm_a) * math.sqrt(norm_b)
    if denom <= 1e-12:
        return 0.0
    return dot / denom


def _calibrate_semantic_scores(raw_sims: dict[str, float]) -> dict[str, float]:
    """Chuẩn hóa điểm cosine tương đối giữa các ứng viên để tách biệt tín hiệu thật khỏi nền đồng nhất."""
    if not raw_sims:
        return {}
    clipped = {k: max(0.0, min(1.0, v)) for k, v in raw_sims.items()}
    vals = list(clipped.values())
    min_v = min(vals)
    max_v = max(vals)
    # Nếu mọi ứng viên có cùng điểm tương đồng (ví dụ dummy vector đồng nhất), không tạo chênh lệch giả
    if max_v - min_v < 1e-6:
        return {k: 0.0 for k in clipped}
    return {
        k: round(val * (0.45 + 0.55 * ((val - min_v) / (max_v - min_v))), 4)
        for k, val in clipped.items()
    }


def _collect_specific_phrase_spans(
    text: str,
    all_pattern_groups: Sequence[Sequence[CompiledTermPattern]],
) -> list[tuple[int, int]]:
    """Thu thập toàn bộ khoảng ký tự của các cụm từ chuyên ngành (>= 2 âm tiết) trong vùng văn bản."""
    if not text:
        return []
    spans: set[tuple[int, int]] = set()
    for group in all_pattern_groups:
        for pat in group:
            if pat.word_count < 2 or pat.term in LOW_SPECIFICITY_TERMS:
                continue
            for match in pat.regex.finditer(text):
                spans.add((match.start(), match.end()))
    return sorted(spans)


def _is_inside_longer_span(start: int, end: int, spans: Sequence[tuple[int, int]]) -> bool:
    """Kiểm tra khoảng `[start, end]` có nằm trọn bên trong một cụm từ dài hơn đã khớp không."""
    span_len = end - start
    for ps, pe in spans:
        if ps > start:
            break
        if ps <= start and end <= pe and (pe - ps) > span_len:
            return True
    return False


def _score_patterns_on_zone(
    zone_text: str,
    patterns: Sequence[CompiledTermPattern],
    zone_weight: float,
    global_specific_spans: Sequence[tuple[int, int]],
) -> tuple[float, list[str]]:
    """Chấm điểm một bộ mẫu thuật ngữ trên một vùng văn bản kèm cơ chế che bóng từ lồng nhau."""
    if not zone_text:
        return 0.0, []

    consumed_local_spans: list[tuple[int, int]] = []
    zone_score = 0.0
    matched_terms: list[str] = []

    for pat in patterns:
        is_low_spec = pat.term in LOW_SPECIFICITY_TERMS
        valid_hits = 0
        for m in pat.regex.finditer(zone_text):
            s, e = m.start(), m.end()
            # Không tính lặp lại cùng vị trí ký tự đã thuộc cụm dài hơn của cùng chủ đề/lĩnh vực
            if any(cs <= s and e <= ce for cs, ce in consumed_local_spans):
                continue
            # Từ đơn/chung đa nghĩa nằm trọn trong cụm chuyên ngành khác bị che bóng để chống nhiễu
            if is_low_spec and _is_inside_longer_span(s, e, global_specific_spans):
                continue
            consumed_local_spans.append((s, e))
            valid_hits += 1

        if valid_hits > 0:
            tf_factor = 1.0 + 0.35 * math.log1p(valid_hits - 1)
            zone_score += pat.specificity_weight * zone_weight * tf_factor
            matched_terms.append(pat.term)

    return zone_score, matched_terms


class LegalDocumentClassifier:
    """Bộ phân loại đa chiều văn bản pháp luật kết hợp luật thể thức, thẩm quyền, từ khóa và vector nhúng.

    Tuân thủ tuyệt đối các nguyên tắc bất biến của dự án:
    - Không coi Văn bản hợp nhất (`VAN_BAN_HOP_NHAT`) là VBQPPL độc lập (`is_normative=False`).
    - Không phân loại `VBQPPL` vs `VAN_BAN_HANH_CHINH` chỉ qua từ đầu tiêu đề (*"Quyết định"*,
      *"Chỉ thị"*, *"Nghị quyết"*), mà đối chiếu đồng thời thể thức số hiệu, thẩm quyền cơ quan
      ban hành trong `AUTHORITY_CATALOG` và tín hiệu cấu trúc quy phạm chung.
    """

    def __init__(
        self,
        *,
        embed_fn: EmbedFn | None = None,
        domain_threshold: float = 0.30,
        topic_threshold: float = 0.28,
        secondary_domain_ratio: float = 0.18,
        semantic_weight: float = 0.35,
        max_topics: int = 12,
    ) -> None:
        """Khởi tạo bộ phân loại văn bản pháp luật.

        Args:
            embed_fn: Hàm nhúng tùy chọn `Callable[[list[str]], list[list[float]]]` để kết hợp
                độ tương đồng ngữ nghĩa cosine với điểm từ khóa trọng số.
            domain_threshold: Ngưỡng điểm tin cậy tối thiểu `[0, 1]` để gán nhãn một lĩnh vực.
            topic_threshold: Ngưỡng điểm tin cậy tối thiểu `[0, 1]` để gán nhãn một chủ đề.
            secondary_domain_ratio: Tỷ lệ điểm thô tối thiểu so với lĩnh vực dẫn đầu để giữ nhãn
                phụ (tránh nhiễu từ ngẫu nhiên trong bộ luật dài hàng trăm điều).
            semantic_weight: Trọng số pha trộn điểm ngữ nghĩa khi `embed_fn` được cung cấp.
            max_topics: Số lượng chủ đề tối đa trả về cho một văn bản.
        """
        self.embed_fn: EmbedFn | None = embed_fn
        self.domain_threshold: float = float(domain_threshold)
        self.topic_threshold: float = float(topic_threshold)
        self.secondary_domain_ratio: float = float(secondary_domain_ratio)
        self.semantic_weight: float = float(semantic_weight)
        self.max_topics: int = int(max_topics)
        self._prototype_cache: dict[int, tuple[dict[str, list[float]], dict[str, list[float]]]] = {}

    def _get_or_build_prototypes(
        self,
        fn: EmbedFn,
    ) -> tuple[dict[str, list[float]], dict[str, list[float]]]:
        """Tính một lần và lưu đệm vector mẫu cho 4 lĩnh vực và 47 chủ đề theo định danh hàm nhúng."""
        cache_key = id(fn)
        cached = self._prototype_cache.get(cache_key)
        if cached is not None:
            return cached

        domain_keys: list[str] = []
        texts_to_embed: list[str] = []
        for domain, d_spec in DOMAIN_CATALOG.items():
            domain_keys.append(domain.value)
            kw_str = ", ".join(d_spec.keywords)
            texts_to_embed.append(f"{d_spec.name_vi}: {d_spec.description_vi} Từ khóa: {kw_str}")

        topic_keys: list[str] = []
        for t_spec in TOPIC_LIST:
            topic_keys.append(t_spec.code)
            kw_str = ", ".join(t_spec.keywords)
            texts_to_embed.append(f"{t_spec.name_vi}: {t_spec.description_vi} Từ khóa: {kw_str}")

        vectors = fn(texts_to_embed)
        d_count = len(domain_keys)
        domain_vecs = {
            domain_keys[i]: [float(x) for x in vectors[i]] for i in range(d_count)
        }
        topic_vecs = {
            topic_keys[j]: [float(x) for x in vectors[d_count + j]]
            for j in range(len(topic_keys))
        }
        result = (domain_vecs, topic_vecs)
        self._prototype_cache[cache_key] = result
        return result

    def classify(
        self,
        title: str,
        official_number: str = "",
        content: str = "",
        issuing_authority: str = "",
        metadata: dict[str, Any] | None = None,
        *,
        embed_fn: EmbedFn | None = None,
    ) -> ClassificationResult:
        """Phân loại toàn diện nhóm văn bản, loại hình, tính quy phạm, thẩm quyền, 4 lĩnh vực và 47 chủ đề.

        Args:
            title: Tiêu đề hoặc trích yếu nội dung văn bản.
            official_number: Số, ký hiệu văn bản (ví dụ `45/2019/QH14`, `15/2020/QĐ-TTg`, `01/VBHN-VPQH`).
            content: Toàn văn hoặc phần mở đầu + điều khoản của văn bản.
            issuing_authority: Tên cơ quan/người có thẩm quyền ban hành (nếu có).
            metadata: Từ điển siêu dữ liệu tùy chọn từ nguồn thu thập (`laws.json`, VBPL...).
            embed_fn: Hàm nhúng tùy chọn ghi đè `self.embed_fn` cho lượt phân loại hiện tại.

        Returns:
            Đối tượng `ClassificationResult` chứa đầy đủ nhãn phân loại và `reasoning` giải thích.
        """
        meta = metadata or {}
        clean_title = normalize_vi_text(title)
        eff_number = normalize_vi_text(
            official_number
            or meta.get("official_number")
            or meta.get("number")
            or meta.get("so_hieu")
            or ""
        )
        eff_authority = normalize_vi_text(
            issuing_authority
            or meta.get("issuing_authority")
            or meta.get("authority")
            or meta.get("co_quan_ban_hanh")
            or ""
        )
        clean_content = normalize_vi_text(content)

        num_info = analyze_official_number(eff_number)
        sig_info = analyze_content_signals(clean_title, clean_content)
        auth_spec = resolve_issuing_authority(
            official_number=eff_number,
            issuing_authority=eff_authority,
            title=clean_title,
            content=clean_content,
            number_analysis=num_info,
        )

        doc_group, doc_type, is_normative, form_reasons = self._resolve_group_and_type(
            title=clean_title,
            num_info=num_info,
            sig_info=sig_info,
            auth_spec=auth_spec,
        )

        authority_code = auth_spec.authority_id if auth_spec is not None else None
        if auth_spec is not None:
            form_reasons.append(
                f"Cơ quan ban hành/xác thực: {auth_spec.authority_id} ({auth_spec.name_vi}, "
                f"can_issue_normative={auth_spec.can_issue_normative})"
            )
        else:
            form_reasons.append("Cơ quan ban hành: chưa đủ thông tin xác định (None)")

        active_embed_fn = embed_fn if embed_fn is not None else self.embed_fn
        domains, topics, tax_reasons = self._classify_domains_and_topics(
            title=clean_title,
            content=clean_content,
            metadata=meta,
            embed_fn=active_embed_fn,
        )

        all_steps = form_reasons + tax_reasons
        reasoning_text = "; ".join(all_steps)

        return ClassificationResult(
            doc_group=doc_group,
            doc_type=doc_type,
            is_normative=is_normative,
            authority_code=authority_code,
            domains=domains,
            topics=topics,
            reasoning=reasoning_text,
            reasoning_steps=all_steps,
        )

    @staticmethod
    def _resolve_group_and_type(
        *,
        title: str,
        num_info: OfficialNumberAnalysis,
        sig_info: ContentSignalAnalysis,
        auth_spec: AuthoritySpec | None,
    ) -> tuple[DocumentGroup, DocumentType, bool, list[str]]:
        """Hợp nhất 3 chiều (Số hiệu + Thẩm quyền + Tín hiệu nội dung) để chốt Nhóm và Loại văn bản."""
        reasons: list[str] = []
        title_low = normalize_vi_lower(title)
        title_type = infer_doc_type_from_title(title)

        # 1. Văn bản hợp nhất (VAN_BAN_HOP_NHAT): ưu tiên cao nhất, bắt buộc is_normative=False
        # Phân biệt với Pháp lệnh/Thông tư quy định về công tác hợp nhất (có số hiệu QPPL chuẩn, không phải /VBHN-)
        is_normative_regulation_on_vbhn = (
            num_info.is_normative_pattern
            and not num_info.is_consolidated
            and title_type in {DocumentType.ORDINANCE, DocumentType.CIRCULAR, DocumentType.DECREE, DocumentType.LAW}
            and not title_low.startswith("văn bản hợp nhất")
            and "(văn bản hợp nhất)" not in title_low
            and "xác thực văn bản hợp nhất" not in sig_info.consolidated_matches
        )
        if num_info.is_consolidated or (sig_info.consolidated_matches and not is_normative_regulation_on_vbhn):
            evidence_parts: list[str] = []
            if num_info.is_consolidated:
                evidence_parts.append(f"số hiệu hợp nhất {num_info.normalized_number!r}")
            if sig_info.consolidated_matches:
                evidence_parts.append(f"tín hiệu hợp nhất {list(sig_info.consolidated_matches)}")
            reasons.append(
                f"Xếp nhóm VAN_BAN_HOP_NHAT / CONSOLIDATED_DOC (is_normative=False) do phát hiện "
                + ", ".join(evidence_parts)
            )
            return DocumentGroup.VAN_BAN_HOP_NHAT, DocumentType.CONSOLIDATED_DOC, False, reasons

        # 2. Bộ Pháp điển & Văn bản công bố kết quả hệ thống hóa VBQPPL
        if sig_info.codification_matches and not num_info.is_normative_pattern:
            c_type = (
                DocumentType.ADMIN_DECISION
                if (title_low.startswith("quyết định") or num_info.inferred_type is DocumentType.ADMIN_DECISION)
                else DocumentType.OTHER
            )
            reasons.append(
                f"Xếp nhóm HE_THONG_HOA_PHAP_DIEN / {c_type.value} (is_normative=False) do khớp tín hiệu "
                f"pháp điển/hệ thống hóa {list(sig_info.codification_matches)}"
            )
            return DocumentGroup.HE_THONG_HOA_PHAP_DIEN, c_type, False, reasons

        # 3. Điều ước quốc tế & Tài liệu tham khảo
        if sig_info.treaty_matches and not num_info.is_normative_pattern and not num_info.is_admin_pattern:
            reasons.append(
                f"Xếp nhóm DIEU_UOC_QUOC_TE (is_normative=False) do tiêu đề điều ước {list(sig_info.treaty_matches)}"
            )
            return DocumentGroup.DIEU_UOC_QUOC_TE, DocumentType.OTHER, False, reasons

        if sig_info.reference_matches and not num_info.has_number:
            reasons.append(
                f"Xếp nhóm TAI_LIEU_THAM_KHAO (is_normative=False) do dấu hiệu tài liệu {list(sig_info.reference_matches)}"
            )
            return DocumentGroup.TAI_LIEU_THAM_KHAO, DocumentType.OTHER, False, reasons

        # 4. Công văn & Chỉ thị & Văn bản điều hành hành chính thuần túy
        if (
            num_info.is_official_letter_pattern
            or title_type is DocumentType.OFFICIAL_LETTER
            or (sig_info.official_letter_matches and not num_info.is_normative_pattern)
        ):
            reasons.append(
                "Xếp nhóm VAN_BAN_HANH_CHINH / OFFICIAL_LETTER (is_normative=False) dựa trên thể thức Công văn "
                f"(số hiệu={num_info.normalized_number!r}, tín hiệu={list(sig_info.official_letter_matches)})"
            )
            return DocumentGroup.VAN_BAN_HANH_CHINH, DocumentType.OFFICIAL_LETTER, False, reasons

        t_abbr_ascii = (num_info.type_abbr or "").replace("Đ", "D")
        if title_low.startswith("chỉ thị") or t_abbr_ascii == "CT":
            reasons.append(
                "Xếp nhóm VAN_BAN_HANH_CHINH / OTHER (is_normative=False): theo Luật Ban hành VBQPPL, "
                "Chỉ thị là văn bản hành chính chỉ đạo điều hành, không phải VBQPPL"
            )
            return DocumentGroup.VAN_BAN_HANH_CHINH, DocumentType.OTHER, False, reasons

        if (
            title_low.startswith(("thông báo", "báo cáo", "kế hoạch", "tờ trình", "kết luận", "công điện"))
            and not num_info.is_normative_pattern
        ):
            reasons.append(
                f"Xếp nhóm VAN_BAN_HANH_CHINH / OTHER (is_normative=False): hình thức văn bản điều hành nội bộ ({title[:30]!r})"
            )
            return DocumentGroup.VAN_BAN_HANH_CHINH, DocumentType.OTHER, False, reasons

        # 5. Phân giải trường hợp nhạy cảm "Quyết định" (VBQPPL vs Quyết định hành chính cá biệt)
        is_decision_form = (
            title_low.startswith("quyết định")
            or t_abbr_ascii == "QD"
            or num_info.inferred_type in {DocumentType.PM_DECISION, DocumentType.ADMIN_DECISION}
        )
        if is_decision_form:
            target_norm_type = (
                DocumentType.PM_DECISION
                if (auth_spec and auth_spec.authority_id == "THU_TUONG_CHINH_PHU")
                else DocumentType.OTHER
            )
            if num_info.is_admin_pattern:
                reasons.append(
                    f"Phân biệt 'Quyết định': số hiệu {num_info.normalized_number!r} mang thể thức hành chính "
                    "(không có /năm/ QPPL hoặc thuộc thẩm quyền hành chính cấp Bộ) -> VAN_BAN_HANH_CHINH / ADMIN_DECISION"
                )
                return DocumentGroup.VAN_BAN_HANH_CHINH, DocumentType.ADMIN_DECISION, False, reasons

            if not can_authority_issue_normative_type(auth_spec, target_norm_type, year=num_info.year):
                auth_label = auth_spec.authority_id if auth_spec else "UNKNOWN"
                reasons.append(
                    f"Phân biệt 'Quyết định': chủ thể {auth_label} không có thẩm quyền ban hành Quyết định QPPL "
                    "theo Luật Ban hành VBQPPL -> VAN_BAN_HANH_CHINH / ADMIN_DECISION"
                )
                return DocumentGroup.VAN_BAN_HANH_CHINH, DocumentType.ADMIN_DECISION, False, reasons

            if sig_info.admin_individual_matches and not sig_info.normative_matches:
                reasons.append(
                    f"Phân biệt 'Quyết định': phát hiện nội dung hành chính cá biệt {list(sig_info.admin_individual_matches)} "
                    "không chứa quy tắc xử sự chung -> VAN_BAN_HANH_CHINH / ADMIN_DECISION"
                )
                return DocumentGroup.VAN_BAN_HANH_CHINH, DocumentType.ADMIN_DECISION, False, reasons

            if num_info.is_normative_pattern or bool(sig_info.normative_matches):
                reasons.append(
                    f"Phân biệt 'Quyết định': thỏa mãn đồng thời thẩm quyền ({auth_spec.authority_id if auth_spec else ''}), "
                    f"thể thức số hiệu QPPL ({num_info.normalized_number!r}) và/hoặc cấu trúc quy phạm "
                    f"{list(sig_info.normative_matches)} -> VBQPPL / {target_norm_type.value}"
                )
                return DocumentGroup.VBQPPL, target_norm_type, True, reasons

            reasons.append(
                "Phân biệt 'Quyết định': thiếu cả số hiệu QPPL có /năm/ lẫn tín hiệu phạm vi quy phạm chung; "
                "không suy đoán VBQPPL chỉ từ chữ đầu 'Quyết định' -> VAN_BAN_HANH_CHINH / ADMIN_DECISION"
            )
            return DocumentGroup.VAN_BAN_HANH_CHINH, DocumentType.ADMIN_DECISION, False, reasons

        # 6. Phân giải trường hợp nhạy cảm "Nghị quyết" (Nghị quyết QPPL vs Nghị quyết hành chính/nội bộ)
        is_resolution_form = (
            title_type is DocumentType.RESOLUTION
            or num_info.inferred_type is DocumentType.RESOLUTION
        )
        if is_resolution_form:
            if num_info.is_admin_pattern:
                reasons.append(
                    f"Phân biệt 'Nghị quyết': số hiệu {num_info.normalized_number!r} không có /năm/ QPPL "
                    "-> VAN_BAN_HANH_CHINH / RESOLUTION (is_normative=False)"
                )
                return DocumentGroup.VAN_BAN_HANH_CHINH, DocumentType.RESOLUTION, False, reasons

            if not can_authority_issue_normative_type(auth_spec, DocumentType.RESOLUTION, year=num_info.year):
                auth_label = auth_spec.authority_id if auth_spec else "UNKNOWN"
                reasons.append(
                    f"Phân biệt 'Nghị quyết': chủ thể {auth_label} không có thẩm quyền ban hành Nghị quyết QPPL "
                    "-> VAN_BAN_HANH_CHINH / RESOLUTION (is_normative=False)"
                )
                return DocumentGroup.VAN_BAN_HANH_CHINH, DocumentType.RESOLUTION, False, reasons

            if sig_info.admin_individual_matches and not sig_info.normative_matches:
                reasons.append(
                    f"Phân biệt 'Nghị quyết': nội dung nhân sự/cá biệt {list(sig_info.admin_individual_matches)} "
                    "-> VAN_BAN_HANH_CHINH / RESOLUTION (is_normative=False)"
                )
                return DocumentGroup.VAN_BAN_HANH_CHINH, DocumentType.RESOLUTION, False, reasons

            if num_info.is_normative_pattern or bool(sig_info.normative_matches):
                reasons.append(
                    f"Phân biệt 'Nghị quyết': có thẩm quyền ({auth_spec.authority_id if auth_spec else ''}) "
                    f"và thể thức/nội dung quy phạm -> VBQPPL / RESOLUTION"
                )
                return DocumentGroup.VBQPPL, DocumentType.RESOLUTION, True, reasons

            reasons.append(
                "Phân biệt 'Nghị quyết': thiếu số hiệu QPPL và thiếu cấu trúc quy phạm chung "
                "-> VAN_BAN_HANH_CHINH / RESOLUTION (is_normative=False)"
            )
            return DocumentGroup.VAN_BAN_HANH_CHINH, DocumentType.RESOLUTION, False, reasons

        # 7. Các loại hình VBQPPL điển hình: Hiến pháp, Bộ luật, Luật, Pháp lệnh, Nghị định, Thông tư, TTLT
        candidate_type = title_type or num_info.inferred_type
        if candidate_type is None and num_info.is_normative_pattern:
            if auth_spec and auth_spec.authority_id == "QUOC_HOI":
                candidate_type = DocumentType.LAW
            elif auth_spec and auth_spec.authority_id == "UBTVQH":
                candidate_type = DocumentType.ORDINANCE
            else:
                candidate_type = DocumentType.OTHER

        if candidate_type in {
            DocumentType.CONSTITUTION,
            DocumentType.CODE,
            DocumentType.LAW,
            DocumentType.ORDINANCE,
            DocumentType.DECREE,
            DocumentType.CIRCULAR,
            DocumentType.JOINT_CIRCULAR,
        }:
            if auth_spec is not None and not can_authority_issue_normative_type(
                auth_spec, candidate_type, year=num_info.year
            ):
                reasons.append(
                    f"Chủ thể {auth_spec.authority_id} không có thẩm quyền ban hành {candidate_type.value} "
                    "-> hạ xuống VAN_BAN_HANH_CHINH (is_normative=False)"
                )
                return DocumentGroup.VAN_BAN_HANH_CHINH, DocumentType.OTHER, False, reasons
            if num_info.is_admin_pattern:
                reasons.append(
                    f"Số hiệu hành chính {num_info.normalized_number!r} mâu thuẫn với thể thức {candidate_type.value} "
                    "-> VAN_BAN_HANH_CHINH (is_normative=False)"
                )
                return DocumentGroup.VAN_BAN_HANH_CHINH, DocumentType.OTHER, False, reasons

            reasons.append(
                f"Xác định VBQPPL / {candidate_type.value} (is_normative=True) dựa trên thể thức "
                f"và thẩm quyền ({auth_spec.authority_id if auth_spec else 'mặc định theo luật'})"
            )
            return DocumentGroup.VBQPPL, candidate_type, True, reasons

        if num_info.is_normative_pattern and (auth_spec is None or auth_spec.can_issue_normative):
            resolved_t = candidate_type or DocumentType.OTHER
            reasons.append(
                f"Xác định VBQPPL / {resolved_t.value} (is_normative=True) từ số hiệu QPPL {num_info.normalized_number!r}"
            )
            return DocumentGroup.VBQPPL, resolved_t, True, reasons

        # Mặc định an toàn: không tự suy đoán là VBQPPL khi thiếu cả số hiệu lẫn loại hình quy phạm
        fallback_t = candidate_type or DocumentType.OTHER
        reasons.append(
            f"Không đủ dấu hiệu thể thức VBQPPL chuẩn -> xếp nhóm an toàn VAN_BAN_HANH_CHINH / {fallback_t.value} (is_normative=False)"
        )
        return DocumentGroup.VAN_BAN_HANH_CHINH, fallback_t, False, reasons

    def _classify_domains_and_topics(
        self,
        *,
        title: str,
        content: str,
        metadata: dict[str, Any],
        embed_fn: EmbedFn | None,
    ) -> tuple[list[DomainPrediction], list[TopicPrediction], list[str]]:
        """Chấm điểm đa nhãn 4 lĩnh vực và 47 chủ đề bằng từ khóa trọng số kết hợp vector nhúng (nếu có)."""
        title_zone = normalize_vi_lower(title)
        scope_zone = normalize_vi_lower(content[:1500])
        body_zone = normalize_vi_lower(content[1500:25000])

        all_groups: list[Sequence[CompiledTermPattern]] = [
            *COMPILED_DOMAIN_PATTERNS.values(),
            *COMPILED_TOPIC_PATTERNS.values(),
        ]
        title_spans = _collect_specific_phrase_spans(title_zone, all_groups)
        scope_spans = _collect_specific_phrase_spans(scope_zone, all_groups)
        body_spans = _collect_specific_phrase_spans(body_zone, all_groups)

        # 1. Chấm điểm từ khóa trên 47 chủ đề trước để tổng hợp bằng chứng lên 4 lĩnh vực
        topic_raw_scores: dict[str, float] = {}
        topic_matched_terms: dict[str, list[str]] = {}

        for t_spec in TOPIC_LIST:
            t_code = t_spec.code
            patterns = COMPILED_TOPIC_PATTERNS[t_code]
            s_title, m_title = _score_patterns_on_zone(title_zone, patterns, _TITLE_ZONE_WEIGHT, title_spans)
            s_scope, m_scope = _score_patterns_on_zone(scope_zone, patterns, _SCOPE_ZONE_WEIGHT, scope_spans)
            s_body, m_body = _score_patterns_on_zone(body_zone, patterns, _BODY_ZONE_WEIGHT, body_spans)

            total_t_raw = s_title + s_scope + s_body
            merged_terms: list[str] = []
            for term in (*m_title, *m_scope, *m_body):
                if term not in merged_terms:
                    merged_terms.append(term)

            topic_raw_scores[t_code] = total_t_raw
            topic_matched_terms[t_code] = merged_terms

        # 2. Chấm điểm từ khóa trực tiếp trên 4 lĩnh vực + cộng hưởng từ các chủ đề con thuộc lĩnh vực
        domain_raw_scores: dict[LegalDomain, float] = {}
        domain_title_hit: dict[LegalDomain, bool] = {}
        domain_matched_terms: dict[LegalDomain, list[str]] = {}

        for domain in DOMAIN_CATALOG:
            d_patterns = COMPILED_DOMAIN_PATTERNS[domain]
            ds_title, dm_title = _score_patterns_on_zone(title_zone, d_patterns, _TITLE_ZONE_WEIGHT, title_spans)
            ds_scope, dm_scope = _score_patterns_on_zone(scope_zone, d_patterns, _SCOPE_ZONE_WEIGHT, scope_spans)
            ds_body, dm_body = _score_patterns_on_zone(body_zone, d_patterns, _BODY_ZONE_WEIGHT, body_spans)

            child_topics = [
                (t_spec.code, topic_raw_scores[t_spec.code])
                for t_spec in TOPIC_LIST
                if t_spec.domain is domain and topic_raw_scores[t_spec.code] > 0
            ]
            child_topics.sort(key=lambda item: item[1], reverse=True)
            top_child_sum = sum(score for _, score in child_topics[:3])

            d_terms: list[str] = []
            for term in (*dm_title, *dm_scope, *dm_body):
                if term not in d_terms:
                    d_terms.append(term)
            for child_code, _ in child_topics[:3]:
                for term in topic_matched_terms[child_code]:
                    if term not in d_terms and len(d_terms) < 12:
                        d_terms.append(term)

            # Gợi ý lĩnh vực từ metadata nguồn (nếu có) đóng vai trò prior nhẹ
            meta_bonus = 0.0
            raw_hint = metadata.get("domain") or metadata.get("v1_domain") or metadata.get("domain_hint")
            if raw_hint:
                hints = [raw_hint] if isinstance(raw_hint, str) else list(raw_hint)
                for h in hints:
                    try:
                        if LegalDomain.from_v1(str(h)) is domain:
                            meta_bonus = 2.5
                    except ValueError:
                        pass

            domain_raw_scores[domain] = ds_title + ds_scope + ds_body + 0.65 * top_child_sum + meta_bonus
            domain_title_hit[domain] = ds_title > 0
            domain_matched_terms[domain] = d_terms

        # 3. Tích hợp độ tương đồng ngữ nghĩa vector nhúng (nếu cung cấp embed_fn)
        sem_domain_scores: dict[str, float] = {}
        sem_topic_scores: dict[str, float] = {}
        used_semantic = False
        if embed_fn is not None and (title_zone or scope_zone):
            doc_repr = f"{title}\n{content[:1500]}".strip()
            doc_vec_batch = embed_fn([doc_repr])
            if doc_vec_batch and len(doc_vec_batch[0]) > 0:
                doc_vec = [float(x) for x in doc_vec_batch[0]]
                d_protos, t_protos = self._get_or_build_prototypes(embed_fn)
                raw_d_sims = {d_code: _cosine_similarity(doc_vec, p_vec) for d_code, p_vec in d_protos.items()}
                raw_t_sims = {t_code: _cosine_similarity(doc_vec, p_vec) for t_code, p_vec in t_protos.items()}
                sem_domain_scores = _calibrate_semantic_scores(raw_d_sims)
                sem_topic_scores = _calibrate_semantic_scores(raw_t_sims)
                used_semantic = any(v > 0.0 for v in sem_domain_scores.values())

        # 4. Chuẩn hóa sang thang độ tin cậy [0, 1] và lọc đa nhãn cho 4 Lĩnh vực
        domain_conf_map: dict[LegalDomain, float] = {}
        for domain, raw_val in domain_raw_scores.items():
            lex_conf = 1.0 - math.exp(-raw_val / _DOMAIN_SCORE_SCALE) if raw_val > 0 else 0.0
            if used_semantic:
                sem_c = sem_domain_scores.get(domain.value, 0.0)
                if lex_conf > 0:
                    combined = (1.0 - self.semantic_weight) * lex_conf + self.semantic_weight * sem_c
                    # Không để semantic kéo tụt một khớp từ khóa rõ ràng trên tiêu đề
                    final_c = max(lex_conf * 0.85, combined)
                else:
                    # Khôi phục bằng ngữ nghĩa thuần khi văn bản diễn đạt gián tiếp không trùng từ khóa
                    final_c = sem_c * 0.85 if sem_c >= 0.55 else 0.0
            else:
                final_c = lex_conf
            domain_conf_map[domain] = round(min(1.0, final_c), 4)

        max_raw_domain = max(domain_raw_scores.values(), default=0.0)
        max_conf_domain = max(domain_conf_map.values(), default=0.0)

        candidate_domains: list[tuple[LegalDomain, float]] = []
        for domain, conf in domain_conf_map.items():
            if conf < self.domain_threshold:
                continue
            raw_val = domain_raw_scores[domain]
            # Giữ nhãn phụ khi có tỷ trọng điểm đáng kể hoặc xuất hiện trực tiếp trên tiêu đề, hoặc khớp semantic cao
            passes_relative = (
                max_raw_domain <= 0.0
                or (raw_val >= self.secondary_domain_ratio * max_raw_domain)
                or domain_title_hit[domain]
                or (used_semantic and conf >= 0.65 * max_conf_domain)
            )
            if passes_relative:
                candidate_domains.append((domain, conf))

        candidate_domains.sort(key=lambda item: (-item[1], item[0].value))
        selected_domain_set = {d for d, _ in candidate_domains}

        # 5. Chuẩn hóa sang thang độ tin cậy [0, 1] và lọc đa nhãn cho 47 Chủ đề
        topic_predictions: list[TopicPrediction] = []
        for t_spec in TOPIC_LIST:
            t_code = t_spec.code
            t_raw = topic_raw_scores[t_code]
            lex_t_conf = 1.0 - math.exp(-t_raw / _TOPIC_SCORE_SCALE) if t_raw > 0 else 0.0
            if used_semantic:
                sem_tc = sem_topic_scores.get(t_code, 0.0)
                if lex_t_conf > 0:
                    combined_tc = (1.0 - self.semantic_weight) * lex_t_conf + self.semantic_weight * sem_tc
                    final_tc = max(lex_t_conf * 0.85, combined_tc)
                else:
                    final_tc = sem_tc * 0.82 if sem_tc >= 0.62 else 0.0
            else:
                final_tc = lex_t_conf

            final_tc = round(min(1.0, final_tc), 4)
            if final_tc < self.topic_threshold:
                continue

            # Nếu chủ đề có độ tin cậy rất cao nhưng lĩnh vực cha vừa sát dưới ngưỡng phụ, kéo lĩnh vực cha vào
            if t_spec.domain not in selected_domain_set:
                if final_tc >= 0.58 and domain_conf_map.get(t_spec.domain, 0.0) >= self.domain_threshold * 0.85:
                    selected_domain_set.add(t_spec.domain)
                    candidate_domains.append(
                        (t_spec.domain, max(self.domain_threshold, domain_conf_map[t_spec.domain]))
                    )
                else:
                    continue

            t_terms = list(topic_matched_terms[t_code])
            topic_predictions.append(
                TopicPrediction(
                    topic_code=t_code,
                    domain=t_spec.domain,
                    confidence=final_tc,
                    matched_terms=t_terms,
                )
            )

        # Sắp xếp lại lĩnh vực và đánh dấu duy nhất is_primary=True cho lĩnh vực điểm cao nhất
        candidate_domains.sort(key=lambda item: (-item[1], item[0].value))
        domain_predictions: list[DomainPrediction] = [
            DomainPrediction(
                domain=d,
                confidence=conf,
                is_primary=(idx == 0),
                matched_terms=list(domain_matched_terms[d]),
            )
            for idx, (d, conf) in enumerate(candidate_domains)
        ]

        # Nếu có lĩnh vực được chọn nhưng văn bản dùng thuật ngữ khái quát chưa khớp chủ đề con cụ thể,
        # gán chủ đề *_GENERAL tương ứng của lĩnh vực đó
        covered_domains_in_topics = {tp.domain for tp in topic_predictions}
        for dp in domain_predictions:
            if dp.domain not in covered_domains_in_topics:
                general_code = f"{dp.domain.value.removesuffix('_LAW')}_GENERAL"
                if general_code in TOPIC_CATALOG:
                    topic_predictions.append(
                        TopicPrediction(
                            topic_code=general_code,
                            domain=dp.domain,
                            confidence=round(max(self.topic_threshold, dp.confidence * 0.75), 4),
                            matched_terms=list(dp.matched_terms[:5]),
                        )
                    )

        topic_predictions.sort(key=lambda item: (-item.confidence, item.topic_code))
        if self.max_topics > 0:
            topic_predictions = topic_predictions[: self.max_topics]

        tax_reasons: list[str] = []
        if domain_predictions:
            dom_summary = ", ".join(
                f"{d.domain.value} ({d.confidence:.2f}{', primary' if d.is_primary else ''})"
                for d in domain_predictions
            )
            tax_reasons.append(f"Lĩnh vực ({len(domain_predictions)}): {dom_summary}")
        else:
            tax_reasons.append("Lĩnh vực (0): văn bản không khớp ngưỡng 4 lĩnh vực mục tiêu")

        if topic_predictions:
            top_summary = ", ".join(
                f"{t.topic_code} ({t.confidence:.2f})" for t in topic_predictions[:5]
            )
            tax_reasons.append(f"Chủ đề ({len(topic_predictions)}): {top_summary}")
        if used_semantic:
            tax_reasons.append("Đã kết hợp điểm tương đồng ngữ nghĩa cosine từ embed_fn")

        return domain_predictions, topic_predictions, tax_reasons


# Bí danh ngắn gọn thuận tiện cho Data Pipeline (TASK-008)
LegalClassifier = LegalDocumentClassifier


__all__ = [
    "ClassificationResult",
    "DomainPrediction",
    "EmbedFn",
    "LegalClassifier",
    "LegalDocumentClassifier",
    "TopicPrediction",
]
