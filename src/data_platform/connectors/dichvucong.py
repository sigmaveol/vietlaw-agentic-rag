"""Connector tự động khám phá & thu thập Thủ tục hành chính từ Cổng Dịch vụ công Quốc gia (`dichvucong.gov.vn`)."""
from __future__ import annotations

from collections.abc import Callable, Sequence
import re
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from src.core.exceptions import SyncConnectorError
from src.data_platform.cleaner import make_doc_id
from src.data_platform.connectors.base import FetchedDocumentItem, PoliteHttpConnector
from src.data_platform.connectors.browser_render import fetch_rendered_html
from src.data_platform.discovery import DiscoveredItem
from src.domain.enums import DocumentGroup, DocumentType
from src.storage.repositories import utc_now_iso

DEFAULT_DVC_FEEDS: tuple[str, ...] = (
    "https://dichvucong.gov.vn/p/home/dvc-tthc-thu-tuc-hanh-chinh.html",
)

_TTHC_CODE_RE = re.compile(r"(?:maTTHC|ma_tthc|id)=([0-9]+\.[0-9]+|[A-Za-z0-9_\-]+)", re.IGNORECASE)


class DichVuCongConnector(PoliteHttpConnector):
    """Thu thập Thủ tục hành chính (thành phần hồ sơ, trình tự, thời hạn, lệ phí) từ `dichvucong.gov.vn`."""

    portal_name = "dichvucong.gov.vn"

    def __init__(
        self,
        feed_urls: Sequence[str] = DEFAULT_DVC_FEEDS,
        *,
        max_items: int = 30,
        auto_browser_fallback: bool = True,
        render_fn: Callable[[str], str] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.feed_urls = [u.strip() for u in feed_urls if u.strip()]
        self.max_items = max(1, int(max_items))
        self.auto_browser_fallback = bool(auto_browser_fallback)
        self.render_fn = render_fn

    def _extract_links_from_html(
        self,
        html: str,
        feed_url: str,
        discovered: list[DiscoveredItem],
        seen_urls: set[str],
    ) -> None:
        soup = BeautifulSoup(html or "", "html.parser")
        for anchor in soup.find_all("a", href=True):
            if len(discovered) >= self.max_items:
                return
            title = " ".join(anchor.get_text(" ", strip=True).split())
            if len(title) < 10:
                continue
            full_url = urljoin(feed_url, anchor["href"].strip())
            if full_url in seen_urls or full_url == feed_url:
                continue
            low = (full_url + " " + title).lower()
            if not any(tok in low for tok in ("tthc", "thu-tuc", "thủ tục", "dvc-")):
                continue
            seen_urls.add(full_url)
            m_id = _TTHC_CODE_RE.search(full_url)
            item_id = m_id.group(1) if m_id else f"dvc_{len(discovered) + 1}"
            discovered.append(
                DiscoveredItem(
                    portal_name=self.portal_name,
                    item_id=item_id,
                    title=title,
                    official_number=item_id if "." in item_id else "",
                    detail_url=full_url,
                    raw_doc_type="Thủ tục hành chính",
                    issuing_authority="Cổng Dịch vụ công Quốc gia",
                    discovered_at=utc_now_iso(),
                )
            )

    def discover(self) -> list[DiscoveredItem]:
        discovered: list[DiscoveredItem] = []
        seen_urls: set[str] = set()
        can_browser = self.render_fn is not None or (self.auto_browser_fallback and self._transport is None)
        with self._open_client() as client:
            for feed_url in self.feed_urls:
                if len(discovered) >= self.max_items:
                    break
                before = len(discovered)
                try:
                    resp = self._get(client, feed_url)
                    self._extract_links_from_html(resp.text, feed_url, discovered, seen_urls)
                except SyncConnectorError:
                    if not can_browser:
                        raise
                if len(discovered) == before and can_browser:
                    renderer = self.render_fn or fetch_rendered_html
                    rendered_html = renderer(feed_url)
                    self._extract_links_from_html(rendered_html, feed_url, discovered, seen_urls)
        return discovered

    def fetch_single(self, item: DiscoveredItem) -> FetchedDocumentItem:
        with self._open_client() as client:
            resp = self._get(client, item.detail_url)
            doc_id = item.expected_doc_id or make_doc_id(item.official_number, f"DVC_{item.item_id}")
            return FetchedDocumentItem(
                source_url=item.detail_url,
                source_portal=self.portal_name,
                raw_bytes=resp.content,
                filename=f"dvc_{item.item_id}.html",
                source_format="html",
                doc_id=doc_id,
                metadata={
                    "title": item.title,
                    "official_number": item.official_number or doc_id,
                    "doc_group": DocumentGroup.TAI_LIEU_THAM_KHAO.value,
                    "doc_type": DocumentType.OTHER.value,
                    "issuing_authority": item.issuing_authority or "Cổng Dịch vụ công Quốc gia",
                },
                collected_at=utc_now_iso(),
            )

    def fetch_items(self) -> list[FetchedDocumentItem]:
        return [self.fetch_single(it) for it in self.discover()]
