"""Connector tự động khám phá & tải toàn văn (`.docx`/`.pdf`/`.html`) từ Công báo (`congbao.chinhphu.vn`)."""
from __future__ import annotations

from collections.abc import Sequence
import re
from typing import Any
from urllib.parse import unquote, urljoin

from bs4 import BeautifulSoup

from src.data_platform.connectors.base import FetchedDocumentItem, PoliteHttpConnector
from src.data_platform.discovery import DiscoveredItem
from src.storage.repositories import utc_now_iso

DEFAULT_CONGBAO_FEEDS: tuple[str, ...] = (
    "https://congbao.chinhphu.vn/van-ban-dang-cong-bao.htm",
    "https://congbao.chinhphu.vn/",
)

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

_CONGBAO_ITEM_ID_RE = re.compile(r"-(\d{4,})\.htm(?:l)?$", re.IGNORECASE)
_OFFICIAL_NUM_RE = re.compile(r"\b(\d+(?:/\d{4})?/[A-ZĐa-zđ0-9\-]+)\b")
_ISSUED_RE = re.compile(r"Ban\s+hành\s*:\s*(\d{1,2})/(\d{1,2})/(\d{4})", re.IGNORECASE)
_EFFECTIVE_RE = re.compile(r"Hiệu\s+lực\s*:\s*(\d{1,2})/(\d{1,2})/(\d{4})", re.IGNORECASE)


def _dmy_tuple_to_iso(match: re.Match[str] | None) -> str | None:
    if not match:
        return None
    return f"{int(match.group(3)):04d}-{int(match.group(2)):02d}-{int(match.group(1)):02d}"


def parse_congbao_detail_metadata(html: str) -> tuple[dict[str, Any], str | None, str]:
    """Bóc tách ngày ban hành, ngày hiệu lực, số hiệu và link tải tệp `.docx`/`.pdf` gốc từ trang chi tiết Công báo."""
    soup = BeautifulSoup(html or "", "html.parser")
    text = " ".join(soup.get_text(" ", strip=True).split())
    meta: dict[str, Any] = {}
    if soup.title and soup.title.string:
        meta["title"] = " ".join(soup.title.string.split())
    if m_num := _OFFICIAL_NUM_RE.search(meta.get("title", "") or text[:400]):
        meta["official_number"] = m_num.group(1)
    if iso_iss := _dmy_tuple_to_iso(_ISSUED_RE.search(text)):
        meta["issued_date"] = iso_iss
    if iso_eff := _dmy_tuple_to_iso(_EFFECTIVE_RE.search(text)):
        meta["effective_date"] = iso_eff

    # Ưu tiên tải tệp .docx (giữ nguyên cấu trúc đoạn văn không vỡ dòng) trước, sau đó tới .pdf
    docx_url: str | None = None
    pdf_url: str | None = None
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        decoded = unquote(href).lower()
        if decoded.endswith(".docx") or "file_name=" in decoded and ".docx" in decoded:
            docx_url = href
            break
        if (decoded.endswith(".pdf") or ("file_name=" in decoded and ".pdf" in decoded)) and pdf_url is None:
            pdf_url = href

    if docx_url:
        return meta, docx_url, "docx"
    if pdf_url:
        return meta, pdf_url, "pdf"
    return meta, None, "html"


class CongBaoConnector(PoliteHttpConnector):
    """Tự động khám phá danh sách văn bản mới trên Công báo, sàng lọc và tải tệp toàn văn `.docx`/`.pdf`/`.html`."""

    portal_name = "congbao.chinhphu.vn"

    def __init__(
        self,
        feed_urls: Sequence[str] = DEFAULT_CONGBAO_FEEDS,
        *,
        domain_keywords: Sequence[str] = _FOUR_DOMAIN_KEYWORDS,
        pre_filter_keywords: bool = False,
        download_attachments: bool = True,
        max_items: int = 40,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.feed_urls = [u.strip() for u in feed_urls if u.strip()]
        self.domain_keywords = tuple(k.lower() for k in domain_keywords)
        self.pre_filter_keywords = pre_filter_keywords
        self.download_attachments = download_attachments
        self.max_items = max(1, int(max_items))

    def discover(self) -> list[DiscoveredItem]:
        """Quét các trang chuyên mục Công báo để bóc tách danh sách `ItemID` và tiêu đề văn bản."""
        discovered: list[DiscoveredItem] = []
        seen_urls: set[str] = set()
        with self._open_client() as client:
            for feed_url in self.feed_urls:
                feed_resp = self._get(client, feed_url)
                soup = BeautifulSoup(feed_resp.text, "html.parser")
                for anchor in soup.find_all("a", href=True):
                    if len(discovered) >= self.max_items:
                        return discovered
                    raw_href = anchor["href"].strip()
                    summary = " ".join(anchor.get_text(" ", strip=True).split())
                    if len(summary) < 12:
                        continue
                    doc_url = urljoin(feed_url, raw_href)
                    if doc_url in seen_urls or doc_url == feed_url:
                        continue
                    # Nhận liên kết chi tiết /van-ban/...-<id>.htm hoặc khi cấu hình feed tùy chỉnh trong test
                    m_id = _CONGBAO_ITEM_ID_RE.search(doc_url)
                    is_custom_feed = feed_url not in DEFAULT_CONGBAO_FEEDS
                    if not m_id and not is_custom_feed:
                        continue
                    if self.pre_filter_keywords and self.domain_keywords:
                        if not any(k in summary.lower() for k in self.domain_keywords):
                            continue
                    seen_urls.add(doc_url)
                    item_id = m_id.group(1) if m_id else f"cb_{len(discovered) + 1}"
                    m_num = _OFFICIAL_NUM_RE.search(summary)
                    off_num = m_num.group(1) if m_num else ""
                    discovered.append(
                        DiscoveredItem(
                            portal_name=self.portal_name,
                            item_id=item_id,
                            title=summary,
                            official_number=off_num,
                            detail_url=doc_url,
                            discovered_at=utc_now_iso(),
                        )
                    )
        return discovered

    def fetch_single(self, item: DiscoveredItem) -> FetchedDocumentItem:
        """Tải trang chi tiết Công báo và tự động lấy tệp đính kèm toàn văn `.docx` / `.pdf` nếu có."""
        with self._open_client() as client:
            detail_resp = self._get(client, item.detail_url)
            parsed_meta, attach_href, fmt = parse_congbao_detail_metadata(detail_resp.text)
            merged_meta: dict[str, Any] = {
                "title": item.title,
                "congbao_item_id": item.item_id,
                **parsed_meta,
            }
            if item.official_number and not merged_meta.get("official_number"):
                merged_meta["official_number"] = item.official_number

            raw_bytes = detail_resp.content
            final_fmt = "html"
            if self.download_attachments and attach_href:
                attach_url = urljoin(item.detail_url, attach_href)
                try:
                    att_resp = self._get(client, attach_url)
                    if att_resp.content:
                        raw_bytes = att_resp.content
                        final_fmt = fmt
                        merged_meta["attachment_url"] = attach_url
                except Exception:
                    final_fmt = "html"

            return FetchedDocumentItem(
                source_url=item.detail_url,
                source_portal=self.portal_name,
                raw_bytes=raw_bytes,
                filename=f"congbao_{item.item_id}.{final_fmt}",
                source_format=final_fmt,
                metadata=merged_meta,
                collected_at=utc_now_iso(),
            )

    def fetch_items(self) -> list[FetchedDocumentItem]:
        """Tương thích ngược với gọi trực tiếp: khám phá (có lọc từ khóa) rồi tải từng mục."""
        prev = self.pre_filter_keywords
        self.pre_filter_keywords = True
        try:
            items = self.discover()
        finally:
            self.pre_filter_keywords = prev
        return [self.fetch_single(it) for it in items]
