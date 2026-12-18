"""Nền tảng thu thập, chuẩn hóa 10 bước và đồng bộ dữ liệu pháp luật gần thời gian thực (`src/data_platform/`)."""
from src.data_platform.cleaner import clean_legal_line, clean_legal_text, extract_basic_metadata, make_doc_id
from src.data_platform.connectors import (
    ALL_SOURCE_KEYS,
    AnLeConnector,
    AntiBotBlockedError,
    CongBaoConnector,
    DichVuCongConnector,
    FetchedDocumentItem,
    LegalSourceConnector,
    LocalFileConnector,
    PhapDienConnector,
    PoliteHttpConnector,
    RobotsDisallowedError,
    VBPLConnector,
    build_default_connectors,
    parse_vbpl_attributes_html,
    parse_vbpl_diagram_html,
)
from src.data_platform.discovery import (
    FOUR_DOMAIN_DISCOVERY_KEYWORDS,
    FOUR_TARGET_DOMAINS,
    DiscoveredItem,
    DiscoveryManifestStore,
    LegalDiscoveryScreener,
)
from typing import Any

from src.data_platform.extractors import ExtractedContent, extract_document
from src.data_platform.incremental_indexer import IncrementalIndexer, IncrementalIndexStats
from src.data_platform.pipeline import LegalDataPipeline, PipelineRunResult, detect_basic_relations
from src.data_platform.structure_parser import DirectLegalStructureParser, ParsedLaw, ParsedNode, build_units_and_chunks
from src.data_platform.validator import ValidationGate, ValidationReport


def __getattr__(name: str) -> Any:
    """Nạp trễ `scheduler` để tránh `RuntimeWarning` của `runpy` khi chạy `python -m src.data_platform.scheduler`."""
    if name in {"LegalSyncScheduler", "SyncRunSummary"}:
        from src.data_platform import scheduler as _sched

        return getattr(_sched, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "ALL_SOURCE_KEYS",
    "AnLeConnector",
    "AntiBotBlockedError",
    "CongBaoConnector",
    "DichVuCongConnector",
    "DirectLegalStructureParser",
    "DiscoveredItem",
    "DiscoveryManifestStore",
    "ExtractedContent",
    "FOUR_DOMAIN_DISCOVERY_KEYWORDS",
    "FOUR_TARGET_DOMAINS",
    "FetchedDocumentItem",
    "IncrementalIndexStats",
    "IncrementalIndexer",
    "LegalDataPipeline",
    "LegalDiscoveryScreener",
    "LegalSourceConnector",
    "LegalSyncScheduler",
    "LocalFileConnector",
    "ParsedLaw",
    "ParsedNode",
    "PhapDienConnector",
    "PipelineRunResult",
    "PoliteHttpConnector",
    "RobotsDisallowedError",
    "SyncRunSummary",
    "VBPLConnector",
    "ValidationGate",
    "ValidationReport",
    "build_default_connectors",
    "build_units_and_chunks",
    "clean_legal_line",
    "clean_legal_text",
    "detect_basic_relations",
    "extract_basic_metadata",
    "extract_document",
    "make_doc_id",
    "parse_vbpl_attributes_html",
    "parse_vbpl_diagram_html",
]
