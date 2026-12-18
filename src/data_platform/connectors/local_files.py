"""Connector khám phá, sàng lọc và nạp tài liệu pháp luật từ thư mục cục bộ (`.html`, `.docx`, `.pdf`, `.md`, `.txt`, `.json`)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.data_platform.cleaner import extract_basic_metadata
from src.data_platform.connectors.base import FetchedDocumentItem, LegalSourceConnector
from src.data_platform.discovery import DiscoveredItem
from src.data_platform.extractors import SUPPORTED_EXTENSIONS
from src.storage.repositories import utc_now_iso


class LocalFileConnector(LegalSourceConnector):
    """Đọc các file văn bản pháp luật trong thư mục cục bộ kèm file siêu dữ liệu cạnh `<tên>.meta.json` nếu có."""

    portal_name = "local_directory"

    def __init__(self, directory: Path | str, *, recursive: bool = False) -> None:
        self.directory = Path(directory)
        self.recursive = recursive

    def _iter_candidate_files(self) -> list[Path]:
        if not self.directory.exists():
            return []
        pattern = "**/*" if self.recursive else "*"
        return [
            p
            for p in sorted(self.directory.glob(pattern))
            if p.is_file() and not p.name.endswith(".meta.json") and p.suffix.lower() in SUPPORTED_EXTENSIONS
        ]

    @staticmethod
    def _read_sidecar(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        sidecar = path.with_name(f"{path.stem}.meta.json")
        if not sidecar.is_file():
            return {}, []
        raw_meta = json.loads(sidecar.read_text(encoding="utf-8"))
        if not isinstance(raw_meta, dict):
            return {}, []
        meta = dict(raw_meta)
        relations = list(meta.pop("relations", ()) or ())
        return meta, relations

    def discover(self) -> list[DiscoveredItem]:
        discovered: list[DiscoveredItem] = []
        for path in self._iter_candidate_files():
            meta, _ = self._read_sidecar(path)
            peek_meta: dict[str, Any] = {}
            if path.suffix.lower() in {".txt", ".md", ".html", ".htm"}:
                sample = path.read_text(encoding="utf-8", errors="ignore")[:2000]
                peek_meta = extract_basic_metadata(sample, fallback_title=path.stem)
            title = str(meta.get("title") or peek_meta.get("title") or path.stem)
            off_num = str(meta.get("official_number") or peek_meta.get("official_number") or "")
            discovered.append(
                DiscoveredItem(
                    portal_name=self.portal_name,
                    item_id=path.stem,
                    title=title,
                    official_number=off_num,
                    detail_url=str(meta.get("source_url") or path.resolve().as_posix()),
                    issued_date=meta.get("issued_date") or peek_meta.get("issued_date"),
                    effective_date=meta.get("effective_date") or peek_meta.get("effective_date"),
                    discovered_at=utc_now_iso(),
                )
            )
        return discovered

    def fetch_single(self, item: DiscoveredItem) -> FetchedDocumentItem:
        candidates = {p.stem: p for p in self._iter_candidate_files()}
        path = candidates.get(item.item_id)
        if path is None:
            raise FileNotFoundError(f"Không tìm thấy tệp cục bộ cho item_id={item.item_id!r} trong {self.directory}")
        meta, relations = self._read_sidecar(path)
        source_url = str(meta.get("source_url") or f"local://{path.name}")
        return FetchedDocumentItem(
            source_url=source_url,
            source_portal=str(meta.get("source_portal") or self.portal_name),
            raw_bytes=path.read_bytes(),
            filename=path.name,
            source_format=path.suffix.lower().lstrip("."),
            doc_id=meta.get("doc_id"),
            metadata=meta,
            relations=relations,
            collected_at=utc_now_iso(),
        )

    def fetch_items(self) -> list[FetchedDocumentItem]:
        return [self.fetch_single(it) for it in self.discover()]
