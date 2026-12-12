"""Connector phát hiện văn bản mới ban hành gần thời gian thực từ Công báo (`congbao.chinhphu.vn`)."""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from src.data_platform.connectors.base import FetchedDocumentItem, PoliteHttpConnector
from src.storage.repositories import utc_now_iso

_FOUR_DOMAIN_KEYWORDS: tuple[str, ...] = (
    "dân sự",
    "hợp đồng",
    "bồi thường",
    "thừa kế",
    "lao động",
    "tiền lương",
    "việc làm",
    "bảo hiểm xã hội",
    "thương mại",
    "xuất nhập khẩu",
    "khuyến mại",
    "logistics",
    "doanh nghiệp",
    "đăng ký kinh doanh",
    "cổ đông",
    "vốn điều lệ",
)

class CongBaoConnector(PoliteHttpConnector):
    """Quét trang danh mục Công báo mới để phát hiện và thu thập văn bản thuộc 4 lĩnh vực mục tiêu."""

    portal_name = "congbao.chinhphu.vn"

    def __init__(
        self,
        feed_urls: Sequence[str],
        *,
        domain_keywords: Sequence[str] = _FOUR_DOMAIN_KEYWORDS,
        max_items: int = 20,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.feed_urls = [u.strip() for u in feed_urls if u.strip()]
        self.domain_keywords = tuple(k.lower() for k in domain_keywords)
        self.max_items = max(1, int(max_items))

    def fetch_items(self) -> list[FetchedDocumentItem]:
        results: list[FetchedDocumentItem] = []
        seen_urls: set[str] = set()
        with self._open_client() as client:
            for feed_url in self.feed_urls:
                feed_resp = self._get(client, feed_url)
                soup = BeautifulSoup(feed_resp.text, "html.parser")
                for anchor in soup.find_all("a", href=True):
                    if len(results) >= self.max_items:
                        return results
                    summary = " ".join(anchor.get_text(" ", strip=True).split())
                    if not summary or (self.domain_keywords and not any(k in summary.lower() for k in self.domain_keywords)):
                        continue
                    doc_url = urljoin(feed_url, anchor["href"])
                    if doc_url in seen_urls or doc_url == feed_url:
                        continue
                    seen_urls.add(doc_url)
                    detail_resp = self._get(client, doc_url)
                    results.append(
                        FetchedDocumentItem(
                            source_url=doc_url,
                            source_portal=self.portal_name,
                            raw_bytes=detail_resp.content,
                            filename=f"congbao_{len(results) + 1}.html",
                            source_format="html",
                            metadata={"title": summary},
                            collected_at=utc_now_iso(),
                        )
                    )
        return results