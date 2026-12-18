"""Gói xử lý ngôn ngữ tự nhiên pháp lý tiếng Việt (`src/nlp/`).

Bao gồm bộ quy tắc thể thức & từ vựng chuyên ngành (`taxonomy_rules`), bộ phân loại văn bản đa nhãn
(`classifier` — `TASK-006`) và động cơ quản lý hiệu lực thời gian 7 trạng thái (`validity_engine` — `TASK-007`).
"""
from src.nlp.classifier import (
    ClassificationResult,
    DomainPrediction,
    EmbedFn,
    LegalClassifier,
    LegalDocumentClassifier,
    TopicPrediction,
)
from src.nlp.taxonomy_rules import (
    COMPILED_DOMAIN_PATTERNS,
    COMPILED_TOPIC_PATTERNS,
    NORMATIVE_TYPES_BY_AUTHORITY,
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
from src.nlp.relation_extractor import (
    ExtractedDocumentRelation,
    ExtractedProvisionRelation,
    LegalRelationExtractor,
    RelationExtractionResult,
    build_target_unit_id,
)
from src.nlp.validity_engine import (
    AffectingRelationInfo,
    NormativeCitation,
    ResolvedUnitVersion,
    TemporalMetadata,
    ValidityAssessment,
    ValidityEngine,
    extract_temporal_metadata,
)

__all__ = [
    "AffectingRelationInfo",
    "COMPILED_DOMAIN_PATTERNS",
    "COMPILED_TOPIC_PATTERNS",
    "NORMATIVE_TYPES_BY_AUTHORITY",
    "ClassificationResult",
    "ContentSignalAnalysis",
    "DomainPrediction",
    "EmbedFn",
    "ExtractedDocumentRelation",
    "ExtractedProvisionRelation",
    "LegalClassifier",
    "LegalDocumentClassifier",
    "LegalRelationExtractor",
    "NormativeCitation",
    "OfficialNumberAnalysis",
    "RelationExtractionResult",
    "ResolvedUnitVersion",
    "TemporalMetadata",
    "TopicPrediction",
    "ValidityAssessment",
    "ValidityEngine",
    "analyze_content_signals",
    "analyze_official_number",
    "build_target_unit_id",
    "can_authority_issue_normative_type",
    "extract_temporal_metadata",
    "infer_doc_type_from_title",
    "normalize_vi_lower",
    "normalize_vi_text",
    "resolve_issuing_authority",
]
