"""Điều phối Data Pipeline 10 bước chuẩn hóa (`RAW -> EXTRACTED -> NORMALIZED -> VALIDATED -> INDEXED`)."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.data_platform.cleaner import clean_legal_text, extract_basic_metadata, make_doc_id
from src.data_platform.extractors import ExtractedContent, extract_document
from src.data_platform.structure_parser import DirectLegalStructureParser, build_units_and_chunks
from src.data_platform.validator import ValidationGate, ValidationReport
from src.domain.enums import DocumentGroup, PipelineStage, RelationType, ValidityStatus
from src.nlp.classifier import ClassificationResult, LegalDocumentClassifier
from src.nlp.relation_extractor import LegalRelationExtractor
from src.nlp.validity_engine import ValidityAssessment, ValidityEngine
from src.storage.repositories import (
    ChunkRecord,
    DomainAssignment,
    LegalRepository,
    SourceRecord,
    TopicAssignment,
    VersionRecord,
    sha256_text,
    utc_now_iso,
)

_RELATION_PATTERNS: tuple[tuple[RelationType, re.Pattern[str]], ...] = (
    (
        RelationType.REPLACES,
        re.compile(
            r"thay\s+thế\s+(?:Bộ\s+luật|Luật|Nghị\s+định|Thông\s+tư)[^.;\n]{0,120}?số\s+([0-9]+/[0-9]{4}/[A-ZĐa-zđ0-9\-]+)",
            re.IGNORECASE,
        ),
    ),
    (
        RelationType.AMENDS,
        re.compile(
            r"sửa\s+đổi,\s+bổ\s+sung\s+một\s+số\s+điều\s+của\s+[^.;\n]{0,120}?số\s+([0-9]+/[0-9]{4}/[A-ZĐa-zđ0-9\-]+)",
            re.IGNORECASE,
        ),
    ),
    (
        RelationType.REPEALS,
        re.compile(
            r"bãi\s+bỏ\s+(?:toàn\s+bộ\s+)?(?:Nghị\s+định|Thông\s+tư|Quyết\s+định|Luật)[^.;\n]{0,120}?số\s+([0-9]+/[0-9]{4}/[A-ZĐa-zđ0-9\-]+)",
            re.IGNORECASE,
        ),
    ),
    (
        RelationType.GUIDES,
        re.compile(
            r"quy\s+định\s+chi\s+tiết\s+(?:một\s+số\s+điều\s+)?(?:và\s+hướng\s+dẫn\s+thi\s+hành\s+)?[^.;\n]{0,120}?số\s+([0-9]+/[0-9]{4}/[A-ZĐa-zđ0-9\-]+)",
            re.IGNORECASE,
        ),
    ),
)


@dataclass(frozen=True)
class PipelineRunResult:
    """Kết quả chạy trọn gói 10 bước của `LegalDataPipeline` cho một văn bản đầu vào."""

    doc_id: str
    official_number: str
    title: str
    stage: PipelineStage
    deduplicated: bool
    version_created: bool
    version_id: str
    raw_sha256: str
    normalized_text_hash: str
    unit_count: int
    chunk_count: int
    classification: ClassificationResult
    validity: ValidityAssessment
    validation: ValidationReport
    detected_relations: list[dict[str, str]] = field(default_factory=list)
    chunks: list[ChunkRecord] = field(default_factory=list)


_PROVISION_SUFFIX_RE = re.compile(
    r"_Dieu(?P<article>[^_]+)(?:_Khoan(?P<clause>[^_]+))?(?:_Diem(?P<point>[^_]+))?$",
    re.IGNORECASE,
)


def _resolve_existing_unit_id(repo: LegalRepository, doc_id: str, candidate_unit_id: str) -> str | None:
    """Phân giải `unit_id` thực tế trong CSDL (hỗ trợ cả mã v1 `DOC_DieuN` lẫn mã phiên bản v2 `DOC_VER_DieuN`)."""
    direct = repo.get_unit(candidate_unit_id)
    if direct is not None:
        return direct.unit_id
    m = _PROVISION_SUFFIX_RE.search(candidate_unit_id or "")
    if not m:
        return None
    art_unit = repo.get_unit_by_article(doc_id, m.group("article"))
    if art_unit is None:
        return None
    uid = art_unit.unit_id
    if m.group("clause"):
        clause_uid = f"{uid}_Khoan{m.group('clause')}"
        if m.group("point"):
            point_uid = f"{clause_uid}_Diem{m.group('point')}"
            if repo.get_unit(point_uid) is not None:
                return point_uid
        if repo.get_unit(clause_uid) is not None:
            return clause_uid
    return uid


def detect_basic_relations(cleaned_text: str) -> list[dict[str, str]]:
    """Bước 8 cơ sở: Phát hiện nhanh số hiệu văn bản bị thay thế, sửa đổi, bãi bỏ hoặc được hướng dẫn."""
    found: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for rel_type, pattern in _RELATION_PATTERNS:
        for match in pattern.finditer(cleaned_text or ""):
            target_num = match.group(1).strip()
            key = (rel_type.value, target_num.upper())
            if key not in seen:
                seen.add(key)
                found.append(
                    {
                        "relation_type": rel_type.value,
                        "target_official_number": target_num,
                        "target_doc_id": make_doc_id(target_num),
                        "evidence_text": match.group(0).strip()[:240],
                    }
                )
    return found


class LegalDataPipeline:
    """Pipeline 10 bước chuẩn hóa dữ liệu pháp luật tích hợp Classifier, ValidityEngine và LegalRepository."""

    def __init__(
        self,
        repository: LegalRepository,
        *,
        classifier: LegalDocumentClassifier | None = None,
        validity_engine: ValidityEngine | None = None,
        validator: ValidationGate | None = None,
        raw_archive_dir: Path | str | None = None,
        default_today: str | None = None,
    ) -> None:
        self.repository = repository
        self.classifier = classifier or LegalDocumentClassifier()
        self.validity_engine = validity_engine or ValidityEngine(repository, default_today=default_today)
        self.validator = validator or ValidationGate()
        self.structure_parser = DirectLegalStructureParser()
        self.raw_archive_dir = Path(raw_archive_dir) if raw_archive_dir else None

    def process(
        self,
        source: Path | str | bytes,
        *,
        filename: str = "",
        source_format: str | None = None,
        source_url: str | None = None,
        source_portal: str = "local",
        doc_id: str | None = None,
        metadata_overrides: dict[str, Any] | None = None,
        explicit_relations: Sequence[dict[str, Any]] = (),
        collected_at: str | None = None,
    ) -> PipelineRunResult:
        """Thực thi tuần tự 10 bước từ dữ liệu thô tới lưu trữ ACID có cổng kiểm định `ValidationGate`."""
        overrides = dict(metadata_overrides or {})
        now_ts = collected_at or utc_now_iso()

        # Bước 1 & 2: Lưu trữ nguyên bản dữ liệu thô & bóc tách đa định dạng (RAW -> EXTRACTED)
        extracted: ExtractedContent = extract_document(
            source,
            filename=filename,
            source_format=source_format,
            raw_archive_dir=self.raw_archive_dir,
        )

        # Bước 3: Làm sạch Unicode NFC (NORMALIZED)
        cleaned_text = clean_legal_text(extracted.text)
        norm_hash = sha256_text(cleaned_text)

        # Bước 4: Bóc tách siêu dữ liệu pháp quy + kết hợp gợi ý từ nguồn chính thống
        fallback_title = overrides.get("title") or extracted.metadata_hints.get("title") or Path(filename or "doc").stem
        basic_meta = extract_basic_metadata(cleaned_text, fallback_title=str(fallback_title))
        official_number = str(
            overrides.get("official_number")
            or extracted.metadata_hints.get("official_number")
            or basic_meta["official_number"]
            or ""
        ).strip()
        title = str(overrides.get("title") or basic_meta["title"]).strip()
        authority_text = str(overrides.get("issuing_authority") or basic_meta["issuing_authority"] or "").strip()
        issued_date = overrides.get("issued_date", basic_meta["issued_date"])
        effective_date = overrides.get("effective_date", basic_meta["effective_date"])
        expiry_date = overrides.get("expiry_date")
        resolved_doc_id = (doc_id or overrides.get("doc_id") or make_doc_id(official_number, title)).strip()

        # Bước 5: Phân loại đa nhãn (Nhóm văn bản, Loại hình, Cơ quan, 4 Lĩnh vực & 47 Chủ đề)
        classification = self.classifier.classify(
            title=title,
            official_number=official_number,
            content=cleaned_text,
            issuing_authority=authority_text,
            metadata=overrides,
        )
        doc_group = DocumentGroup(overrides["doc_group"]) if "doc_group" in overrides else classification.doc_group
        doc_type = overrides.get("doc_type") or classification.doc_type

        # Bước 7 (Pha kiểm tra khử trùng sớm) & Bước 8: Phát hiện 10 loại quan hệ Đồ thị Tri thức & đánh giá hiệu lực
        catalog_docs = self.repository.list_documents()
        dynamic_aliases: dict[str, str] = {}
        num_to_doc_id: dict[str, str] = {}
        for cdoc in catalog_docs:
            if cdoc.official_number:
                dynamic_aliases[cdoc.official_number] = cdoc.doc_id
                num_to_doc_id[cdoc.official_number.strip().upper()] = cdoc.doc_id
            if cdoc.title:
                dynamic_aliases[cdoc.title] = cdoc.doc_id

        rel_extractor = LegalRelationExtractor(catalog_aliases=dynamic_aliases)
        rel_result = rel_extractor.extract(
            cleaned_text,
            source_doc_id=resolved_doc_id,
            effective_date=effective_date,
        )

        raw_rels: list[dict[str, Any]] = list(explicit_relations) + detect_basic_relations(cleaned_text)
        for drel in rel_result.document_relations:
            raw_rels.append(
                {
                    "source_doc_id": drel.source_doc_id,
                    "target_doc_id": drel.target_doc_id,
                    "relation_type": drel.relation_type.value,
                    "target_official_number": drel.target_official_number,
                    "evidence_text": drel.evidence_text,
                    "confidence": drel.confidence,
                }
            )

        detected_rels: list[dict[str, str]] = []
        seen_rel_keys: set[tuple[str, str, str]] = set()
        for r in raw_rels:
            off_n = str(r.get("target_official_number") or "").strip()
            mapped_tgt = num_to_doc_id.get(off_n.upper()) if off_n else None
            src_id = str(r.get("source_doc_id") or resolved_doc_id)
            tgt_id = str(mapped_tgt or r.get("target_doc_id") or "")
            rtype = str(r.get("relation_type") or "")
            if not tgt_id or not rtype:
                continue
            rkey = (src_id, tgt_id, rtype)
            if rkey in seen_rel_keys:
                continue
            seen_rel_keys.add(rkey)
            detected_rels.append(
                {
                    "source_doc_id": src_id,
                    "target_doc_id": tgt_id,
                    "relation_type": rtype,
                    "target_official_number": off_n,
                    "evidence_text": str(r.get("evidence_text") or "")[:240],
                }
            )

        incoming_for_eval = [r for r in detected_rels if r.get("target_doc_id") == resolved_doc_id]
        validity = self.validity_engine.evaluate_document_validity(
            {
                "doc_id": resolved_doc_id,
                "title": title,
                "official_number": official_number,
                "doc_group": doc_group.value,
                "issued_date": issued_date,
                "effective_date": effective_date,
                "expiry_date": expiry_date,
                "source_status": overrides.get("source_status") or overrides.get("validity_status"),
                "collected_at": now_ts,
                "updated_at": now_ts,
            },
            relations=incoming_for_eval or None,
        )

        existing_doc = self.repository.get_document(resolved_doc_id)
        existing_versions = self.repository.get_document_versions(resolved_doc_id) if existing_doc else []
        if existing_doc is not None and existing_doc.content_sha256 == norm_hash:
            same_validity = existing_doc.validity_status == validity.status.value
            same_dates = (
                existing_doc.effective_date == effective_date and existing_doc.expiry_date == expiry_date
            )
            if same_validity and same_dates:
                latest_ver = existing_versions[-1].version_id if existing_versions else "v1"
                existing_chunks = self.repository.get_document_chunks(resolved_doc_id, chunk_variant=None)
                return PipelineRunResult(
                    doc_id=resolved_doc_id,
                    official_number=official_number,
                    title=title,
                    stage=PipelineStage(existing_doc.pipeline_stage),
                    deduplicated=True,
                    version_created=False,
                    version_id=latest_ver,
                    raw_sha256=extracted.raw_sha256,
                    normalized_text_hash=norm_hash,
                    unit_count=self.repository.count_units(doc_id=resolved_doc_id),
                    chunk_count=len(existing_chunks),
                    classification=classification,
                    validity=validity,
                    validation=ValidationReport(stage=PipelineStage.VALIDATED, is_valid=True),
                    detected_relations=detected_rels,
                )

        version_num = len(existing_versions) + 1
        version_label = f"v{version_num}"
        version_id = f"{resolved_doc_id}_{version_label}"

        # Bước 6 & 9: Phân tích cây cấu trúc trực tiếp & sinh Unit/Chunk neo định danh
        parsed_law = self.structure_parser.parse(cleaned_text)
        first_collected = existing_doc.collected_at if existing_doc and existing_doc.collected_at else now_ts
        units, chunks = build_units_and_chunks(
            parsed_law,
            doc_id=resolved_doc_id,
            doc_title=title,
            official_number=official_number,
            version_id=version_id,
            issued_date=issued_date,
            effective_date=effective_date,
            expiry_date=expiry_date,
            validity_status=validity.status,
            source_url=source_url,
            collected_at=first_collected,
            updated_at=now_ts,
        )

        # Bước 10: Cổng kiểm định chất lượng ValidationGate (VALIDATED | NEEDS_REVIEW | REJECTED)
        validation = self.validator.validate(
            doc_id=resolved_doc_id,
            title=title,
            official_number=official_number,
            doc_group=doc_group,
            units=units,
            chunks=chunks,
            issued_date=issued_date,
            effective_date=effective_date,
            expiry_date=expiry_date,
            validity_status=validity.status,
            source_url=source_url,
        )

        if not validation.is_valid or validation.stage is PipelineStage.REJECTED:
            return PipelineRunResult(
                doc_id=resolved_doc_id,
                official_number=official_number,
                title=title,
                stage=PipelineStage.REJECTED,
                deduplicated=False,
                version_created=False,
                version_id=version_id,
                raw_sha256=extracted.raw_sha256,
                normalized_text_hash=norm_hash,
                unit_count=len(units),
                chunk_count=len(chunks),
                classification=classification,
                validity=validity,
                validation=validation,
                detected_relations=detected_rels,
            )

        final_stage = (
            PipelineStage.NEEDS_REVIEW
            if validation.stage is PipelineStage.NEEDS_REVIEW
            else PipelineStage.INDEXED
        )

        sources_payload = [
            SourceRecord(
                source_url=source_url or f"local://{filename or resolved_doc_id}",
                source_portal=source_portal,
                published_at=issued_date,
                collected_at=now_ts,
                raw_sha256=extracted.raw_sha256,
                raw_archive_path=extracted.raw_archive_path,
            )
        ]
        version_payload = VersionRecord(
            version_id=version_id,
            version_label=version_label,
            valid_from=effective_date,
            valid_to=expiry_date,
            validity_status=validity.status,
            text_sha256=norm_hash,
        )
        domain_payload = [
            DomainAssignment(d.domain, d.confidence, d.is_primary) for d in classification.domains
        ]
        topic_payload = [TopicAssignment(t.topic_code, t.confidence) for t in classification.topics]

        self.repository.upsert_document_bundle(
            doc_id=resolved_doc_id,
            official_number=official_number or resolved_doc_id,
            title=title,
            doc_group=doc_group,
            doc_type=doc_type,
            is_normative=doc_group.is_normative,
            authority_id=classification.authority_code,
            issued_date=issued_date,
            effective_date=effective_date,
            expiry_date=expiry_date,
            validity_status=validity.status,
            pipeline_stage=final_stage,
            primary_source_url=source_url,
            collected_at=first_collected,
            updated_at=now_ts,
            content_sha256=norm_hash,
            sources=sources_payload,
            version=version_payload,
            domains=domain_payload,
            topics=topic_payload,
            units=units,
            chunks=chunks,
        )

        # Ghi nhận các cạnh Đồ thị Tri thức cấp Văn bản & cấp Điều/Khoản tới các nút đã tồn tại trong kho
        for rel in detected_rels:
            tgt_id = rel.get("target_doc_id")
            src_id = rel.get("source_doc_id", resolved_doc_id)
            if tgt_id and tgt_id != src_id and self.repository.get_document(tgt_id) is not None:
                if self.repository.get_document(src_id) is not None:
                    self.repository.add_document_relation(
                        source_doc_id=src_id,
                        target_doc_id=tgt_id,
                        relation_type=RelationType(rel["relation_type"]),
                        effective_date=effective_date,
                        description=rel.get("evidence_text"),
                        evidence_text=rel.get("evidence_text"),
                    )

        for prel in rel_result.provision_relations:
            src_uid = _resolve_existing_unit_id(self.repository, prel.source_doc_id, prel.source_unit_id)
            tgt_uid = _resolve_existing_unit_id(self.repository, prel.target_doc_id, prel.target_unit_id)
            if src_uid and tgt_uid and src_uid != tgt_uid:
                self.repository.add_provision_relation(
                    source_unit_id=src_uid,
                    target_unit_id=tgt_uid,
                    relation_type=prel.relation_type,
                    effective_date=prel.effective_date,
                    evidence_text=prel.evidence_text,
                    confidence=prel.confidence,
                )

        return PipelineRunResult(
            doc_id=resolved_doc_id,
            official_number=official_number,
            title=title,
            stage=final_stage,
            deduplicated=False,
            version_created=True,
            version_id=version_id,
            raw_sha256=extracted.raw_sha256,
            normalized_text_hash=norm_hash,
            unit_count=len(units),
            chunk_count=len(chunks),
            classification=classification,
            validity=validity,
            validation=validation,
            detected_relations=detected_rels,
            chunks=chunks,
        )
