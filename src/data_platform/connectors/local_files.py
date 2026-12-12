"""Connector quét và nạp tài liệu pháp luật từ thư mục cục bộ (`.html`, `.docx`, `.pdf`, `.md`, `.txt`, `.json`)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.data_platform.connectors.base import FetchedDocumentItem, LegalSourceConnector
from src.data_platform.extractors import SUPPORTED_EXTENSIONS
from src.storage.repositories import utc_now_iso


class LocalFileConnector(LegalSourceConnector):
    """Đọc các file văn bản pháp luật trong thư mục cục bộ kèm file siêu dữ liệu cạnh `<tên>.meta.json` nếu có."""

    portal_name = "local_directory"

    def __init__(self, directory: Path | str, *, recursive: bool = False) -> None:
        self.directory = Path(directory)
        self.recursive = recursive

    def fetch_items(self) -> list[FetchedDocumentItem]:
        if not self.directory.exists():
            return []
        pattern = "**/*" if self.recursive else "*"
        items: list[FetchedDocumentItem] = []
        for path in sorted(self.directory.glob(pattern)):
            if not path.is_file() or path.name.endswith(".meta.json"):
                continue
            ext = path.suffix.lower()
            if ext not in SUPPORTED_EXTENSIONS:
                continue
            sidecar = path.with_name(f"{path.stem}.meta.json")
            meta: dict[str, Any] = {}
            relations: list[dict[str, Any]] = []
            if sidecar.is_file():
                raw_meta = json.loads(sidecar.read_text(encoding="utf-8"))
                if isinstance(raw_meta, dict):
                    relations = list(raw_meta.pop("relations", ()) or ())
                    meta = raw_meta
            source_url = str(meta.get("source_url") or f"local://{path.name}")
            items.append(
                FetchedDocumentItem(
                    source_url=source_url,
                    source_portal=str(meta.get("source_portal") or self.portal_name),
                    raw_bytes=path.read_bytes(),
                    filename=path.name,
                    source_format=ext.lstrip("."),
                    doc_id=meta.get("doc_id"),
                    metadata=meta,
                    relations=relations,
                    collected_at=utc_now_iso(),
                )
            )
        return items
