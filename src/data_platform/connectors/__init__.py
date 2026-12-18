"""Tập hợp các trình kết nối thu thập dữ liệu pháp luật chính thống và cục bộ."""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from src.data_platform.connectors.anle import DEFAULT_ANLE_FEEDS, AnLeConnector
from src.data_platform.connectors.base import (
    AntiBotBlockedError,
    FetchedDocumentItem,
    LegalSourceConnector,
    PoliteHttpConnector,
    RobotsDisallowedError,
    detect_antibot_challenge,
)
from src.data_platform.connectors.congbao import (
    DEFAULT_CONGBAO_FEEDS,
    CongBaoConnector,
    parse_congbao_detail_metadata,
)
from src.data_platform.connectors.dichvucong import DEFAULT_DVC_FEEDS, DichVuCongConnector
from src.data_platform.connectors.local_files import LocalFileConnector
from src.data_platform.connectors.phapdien import (
    DEFAULT_PHAPDIEN_INDEX_URLS,
    PhapDienConnector,
    extract_phapdien_vbpl_links,
)
from src.data_platform.connectors.vbpl import (
    DEFAULT_VBPL_SITEMAP_URLS,
    VBPLConnector,
    parse_vbpl_attributes_html,
    parse_vbpl_diagram_html,
    parse_vbpl_listing_html,
    parse_vbpl_nextjs_ssr,
    parse_vbpl_sitemap_xml,
    reconstruct_hint_from_vbpl_slug,
)

ALL_SOURCE_KEYS: tuple[str, ...] = ("vbpl", "congbao", "phapdien", "anle", "dichvucong", "local")

_SOURCE_KEY_ALIASES: dict[str, str] = {
    "vbpl": "vbpl",
    "vbpl.vn": "vbpl",
    "congbao": "congbao",
    "congbao.chinhphu.vn": "congbao",
    "phapdien": "phapdien",
    "phapdien.moj.gov.vn": "phapdien",
    "anle": "anle",
    "anle.toaan.gov.vn": "anle",
    "congbobanan.toaan.gov.vn": "anle",
    "dichvucong": "dichvucong",
    "dichvucong.gov.vn": "dichvucong",
    "local": "local",
    "local_files": "local",
    "local_directory": "local",
}


def build_default_connectors(
    *,
    sources: Sequence[str] | None = None,
    local_dir: Path | str | None = Path("data/sync_inbox"),
    max_discover_per_source: int = 40,
    min_delay_seconds: float = 1.0,
) -> list[LegalSourceConnector]:
    """Khởi tạo danh sách các trình thu thập đa nguồn chuẩn theo danh sách khóa nguồn yêu cầu."""
    if not sources or any(s.strip().lower() == "all" for s in sources):
        wanted = list(ALL_SOURCE_KEYS)
    else:
        wanted = []
        for raw in sources:
            for part in raw.split(","):
                norm = _SOURCE_KEY_ALIASES.get(part.strip().lower())
                if norm and norm not in wanted:
                    wanted.append(norm)

    connectors: list[LegalSourceConnector] = []
    for key in wanted:
        if key == "vbpl":
            connectors.append(
                VBPLConnector(
                    max_items=max_discover_per_source,
                    min_delay_seconds=min_delay_seconds,
                )
            )
        elif key == "congbao":
            connectors.append(
                CongBaoConnector(
                    max_items=max_discover_per_source,
                    min_delay_seconds=min_delay_seconds,
                )
            )
        elif key == "phapdien":
            connectors.append(
                PhapDienConnector(
                    max_items=max_discover_per_source,
                    min_delay_seconds=min_delay_seconds,
                )
            )
        elif key == "anle":
            connectors.append(
                AnLeConnector(
                    max_items=max_discover_per_source,
                    min_delay_seconds=min_delay_seconds,
                )
            )
        elif key == "dichvucong":
            connectors.append(
                DichVuCongConnector(
                    max_items=max_discover_per_source,
                    min_delay_seconds=min_delay_seconds,
                )
            )
        elif key == "local" and local_dir is not None:
            inbox = Path(local_dir)
            inbox.mkdir(parents=True, exist_ok=True)
            connectors.append(LocalFileConnector(inbox))
    return connectors


__all__ = [
    "ALL_SOURCE_KEYS",
    "AnLeConnector",
    "AntiBotBlockedError",
    "CongBaoConnector",
    "DEFAULT_ANLE_FEEDS",
    "DEFAULT_CONGBAO_FEEDS",
    "DEFAULT_DVC_FEEDS",
    "DEFAULT_PHAPDIEN_INDEX_URLS",
    "DEFAULT_VBPL_SITEMAP_URLS",
    "DichVuCongConnector",
    "FetchedDocumentItem",
    "LegalSourceConnector",
    "LocalFileConnector",
    "PhapDienConnector",
    "PoliteHttpConnector",
    "RobotsDisallowedError",
    "VBPLConnector",
    "build_default_connectors",
    "detect_antibot_challenge",
    "extract_phapdien_vbpl_links",
    "parse_congbao_detail_metadata",
    "parse_vbpl_attributes_html",
    "parse_vbpl_diagram_html",
    "parse_vbpl_listing_html",
    "parse_vbpl_nextjs_ssr",
    "parse_vbpl_sitemap_xml",
    "reconstruct_hint_from_vbpl_slug",
]
