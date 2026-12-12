"""Connector đồng bộ đề mục hệ thống hóa từ Bộ Pháp điển điện tử (`phapdien.moj.gov.vn`)."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from src.data_platform.connectors.base import FetchedDocumentItem, PoliteHttpConnector
from src.domain.enums import DocumentGroup
from src.storage.repositories import utc_now_iso


class PhapDienConnector(PoliteHttpConnector):
    """Thu thập các đề mục Pháp điển được chọn, gắn đúng nhóm `HE_THONG_HOA_PHAP_DIEN` (`is_normative=False`)."""

    portal_name = "phapdien.moj.gov.vn"

    def __init__(self, topic_urls: Sequence[str], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.topic_urls = [u.strip() for u in topic_urls if u.strip()]

    def fetch_items(self) -> list[FetchedDocumentItem]:
        items: list[FetchedDocumentItem] = []
        with self._open_client() as client:
            for idx, url in enumerate(self.topic_urls, start=1):
                resp = self._get(client, url)
                items.append(
                    FetchedDocumentItem(
                        source_url=url,
                        source_portal=self.portal_name,
                        raw_bytes=resp.content,
                        filename=f"phapdien_topic_{idx}.html",
                        source_format="html",
                        metadata={"doc_group": DocumentGroup.HE_THONG_HOA_PHAP_DIEN.value},
                        collected_at=utc_now_iso(),
                    )
                )
        return items