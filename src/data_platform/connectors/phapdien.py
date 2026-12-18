"""Connector tự động khám phá Chủ đề/Đề mục từ Bộ Pháp điển (`phapdien.moj.gov.vn`) và trích xuất liên kết sang `vbpl.vn`."""
from __future__ import annotations

from collections.abc import Sequence
import io
from pathlib import Path
import re
import sys
import time
from typing import Any
from urllib.parse import unquote, urljoin, urlparse
import zipfile

from bs4 import BeautifulSoup
import httpx

from src.data_platform.cleaner import make_doc_id
from src.data_platform.connectors.base import FetchedDocumentItem, PoliteHttpConnector
from src.data_platform.discovery import DiscoveredItem
from src.domain.enums import DocumentGroup, RelationType
from src.storage.repositories import utc_now_iso

DEFAULT_PHAPDIEN_INDEX_URLS: tuple[str, ...] = (
    "https://phapdien.moj.gov.vn/ket-qua-phap-dien-da-tham-dinh",
    "https://phapdien.moj.gov.vn/",
)
DEFAULT_PHAPDIEN_EXPORT_URL: str = "https://phapdien.moj.gov.vn/api/qtdc/public/pd/book/export/all"

_DEMUC_ID_RE = re.compile(r"(?:DEMUC_ID|MaDeMuc|ItemID)=([A-Za-z0-9\-]+)", re.IGNORECASE)
_VBPL_LINK_RE = re.compile(r"https?://(?:www\.)?vbpl\.vn/(?:TW/Pages/vbpq-toanvan\.aspx\?ItemID=\d+|van-ban/chi-tiet/[^\"'\s<>]+)", re.IGNORECASE)
_OFFICIAL_NUM_RE = re.compile(r"\b(\d+(?:/\d{4})?/[A-ZĐa-zđ0-9\-]+)\b")


def _canonical_vbpl_url(raw_url: str) -> str:
    """Chuẩn hóa URL `vbpl.vn` về cấp văn bản (loại bỏ `#anchor` và `?go=<uuid_điều>` gây trùng lặp)."""
    clean = (raw_url or "").strip().split("#", 1)[0]
    if "/van-ban/chi-tiet/" in clean:
        return clean.split("?", 1)[0]
    return clean


def extract_phapdien_vbpl_links(html: str, *, source_doc_id: str = "") -> tuple[list[str], list[dict[str, str]]]:
    """Bóc tách toàn bộ URL `vbpl.vn` duy nhất và quan hệ `CONSOLIDATES` tới các văn bản nằm trong Đề mục Pháp điển."""
    soup = BeautifulSoup(html or "", "html.parser")
    vbpl_urls: list[str] = []
    seen_urls: set[str] = set()
    relations: list[dict[str, str]] = []

    for anchor in soup.find_all("a", href=True):
        href = _canonical_vbpl_url(anchor["href"])
        if "vbpl.vn" not in href.lower():
            continue
        if href not in seen_urls:
            seen_urls.add(href)
            vbpl_urls.append(href)
        text = " ".join(anchor.get_text(" ", strip=True).split())
        if source_doc_id:
            if m_num := _OFFICIAL_NUM_RE.search(text):
                off_num = m_num.group(1)
                tgt_id = make_doc_id(off_num)
                if tgt_id != source_doc_id:
                    relations.append(
                        {
                            "source_doc_id": source_doc_id,
                            "target_doc_id": tgt_id,
                            "relation_type": RelationType.CONSOLIDATES.value,
                            "target_official_number": off_num,
                            "evidence_text": f"Pháp điển hóa từ {text[:180]}",
                        }
                    )

    for m_raw in _VBPL_LINK_RE.finditer(html or ""):
        u = _canonical_vbpl_url(m_raw.group(0))
        if u not in seen_urls:
            seen_urls.add(u)
            vbpl_urls.append(u)

    return vbpl_urls, relations


class PhapDienConnector(PoliteHttpConnector):
    """Tự động khám phá Chủ đề -> Đề mục Pháp điển, gắn nhóm `HE_THONG_HOA_PHAP_DIEN` và nối sang `vbpl.vn`."""

    portal_name = "phapdien.moj.gov.vn"

    def __init__(
        self,
        topic_urls: Sequence[str] = (),
        *,
        index_urls: Sequence[str] = DEFAULT_PHAPDIEN_INDEX_URLS,
        use_public_export: bool = False,
        export_url: str = DEFAULT_PHAPDIEN_EXPORT_URL,
        export_extract_dir: Path | str = Path("data/discovery/phapdien_moj_gov_vn/extracted"),
        max_items: int = 30,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.topic_urls = [u.strip() for u in topic_urls if u.strip()]
        self.index_urls = [u.strip() for u in index_urls if u.strip()]
        self.use_public_export = bool(use_public_export)
        self.export_url = export_url.strip()
        self.export_extract_dir = Path(export_extract_dir)
        self.max_items = max(1, int(max_items))

    def _open_client(self) -> httpx.Client:
        headers = (
            {"User-Agent": "python-httpx/0.28", "Accept": "application/zip, */*"}
            if self.use_public_export
            else {"User-Agent": self.user_agent, "Accept-Language": "vi-VN,vi;q=0.9"}
        )
        return httpx.Client(
            headers=headers,
            timeout=self.timeout_seconds,
            follow_redirects=True,
            transport=self._transport,
        )

    def _discover_from_public_export(self) -> list[DiscoveredItem]:
        """Tải gói `.zip` Bộ Pháp điển theo luồng (kèm thanh tiến trình trên stderr), giải nén an toàn và liệt kê đề mục."""
        from src.data_platform.connectors.base import AntiBotBlockedError, detect_antibot_challenge
        from src.core.exceptions import SyncConnectorError

        raw_dir = self.export_extract_dir.parent / "raw"
        raw_dir.mkdir(parents=True, exist_ok=True)
        zip_path = raw_dir / "BoPhapDien_latest.zip"

        with self._open_client() as client:
            self._check_robots(client, self.export_url)
            self._throttle()
            try:
                with client.stream("GET", self.export_url) as resp:
                    if detect_antibot_challenge(resp):
                        raise AntiBotBlockedError(
                            f"Phát hiện cổng xác thực CAPTCHA/anti-bot tại {self.export_url}; dừng thu thập ngay.",
                            details={"url": self.export_url, "status_code": resp.status_code, "portal": self.portal_name},
                        )
                    if resp.status_code >= 400:
                        raise SyncConnectorError(
                            f"Nguồn {self.portal_name} trả mã lỗi HTTP {resp.status_code} tại {self.export_url}",
                            details={"url": self.export_url, "status_code": resp.status_code},
                        )
                    total_bytes = int(resp.headers.get("content-length") or 0)
                    downloaded = 0
                    t0 = time.monotonic()
                    last_print = 0.0
                    with zip_path.open("wb") as f:
                        for chunk in resp.iter_bytes(chunk_size=65536):
                            if not chunk:
                                continue
                            f.write(chunk)
                            downloaded += len(chunk)
                            now = time.monotonic()
                            if now - last_print >= 0.25:
                                elapsed = max(0.01, now - t0)
                                mb = downloaded / (1024 * 1024)
                                speed = mb / elapsed
                                if total_bytes > 0:
                                    pct = min(100.0, downloaded * 100.0 / total_bytes)
                                    bar_len = int(pct // 5)
                                    bar = "#" * bar_len + "-" * (20 - bar_len)
                                    sys.stderr.write(
                                        f"\r[PhapDien] [{bar}] {pct:5.1f}% ({mb:.1f}/{total_bytes/(1024*1024):.1f} MB, {speed:.2f} MB/s)"
                                    )
                                else:
                                    sys.stderr.write(f"\r[PhapDien] Đang tải Bộ Pháp điển: {mb:.1f} MB ({speed:.2f} MB/s)...")
                                sys.stderr.flush()
                                last_print = now
                    sys.stderr.write(
                        f"\r[PhapDien] Hoàn tất tải {downloaded / (1024 * 1024):.2f} MB -> {zip_path.name}          \n"
                    )
                    sys.stderr.flush()
            except httpx.HTTPError as exc:
                raise SyncConnectorError(
                    f"Lỗi mạng khi kết nối {self.export_url}: {exc}",
                    details={"url": self.export_url, "portal": self.portal_name},
                ) from exc

        sys.stderr.write("[PhapDien] Đang giải nén các tệp HTML đề mục từ gói ZIP...\n")
        sys.stderr.flush()
        self.export_extract_dir.mkdir(parents=True, exist_ok=True)
        base_resolved = self.export_extract_dir.resolve()
        extracted_htmls: list[Path] = []
        with zipfile.ZipFile(zip_path) as zf:
            for info in zf.infolist():
                if info.is_dir() or not info.filename.lower().endswith((".html", ".htm")):
                    continue
                target = (self.export_extract_dir / info.filename).resolve()
                if not target.is_relative_to(base_resolved):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(info.filename))
                extracted_htmls.append(target)

        from src.data_platform.discovery import FOUR_DOMAIN_DISCOVERY_KEYWORDS

        sys.stderr.write(f"[PhapDien] Đã giải nén {len(extracted_htmls)} tệp HTML; đang lập danh mục ưu tiên 4 lĩnh vực...\n")
        sys.stderr.flush()

        domain_hits: list[DiscoveredItem] = []
        other_hits: list[DiscoveredItem] = []
        for idx, html_path in enumerate(sorted(extracted_htmls), start=1):
            if html_path.name.lower() == "bophapdien.html":
                continue
            sample = html_path.read_text(encoding="utf-8", errors="ignore")[:3000]
            soup = BeautifulSoup(sample, "html.parser")
            h_el = soup.find(["h1", "h2", "title"])
            title = " ".join(h_el.get_text(" ", strip=True).split()) if h_el else html_path.stem
            item = DiscoveredItem(
                portal_name=self.portal_name,
                item_id=html_path.stem or f"pd_zip_{idx}",
                title=title or html_path.stem,
                detail_url=html_path.resolve().as_uri(),
                raw_doc_type="Đề mục Pháp điển",
                discovered_at=utc_now_iso(),
            )
            if any(kw in (title or "").lower() for kw in FOUR_DOMAIN_DISCOVERY_KEYWORDS):
                domain_hits.append(item)
            elif len(other_hits) < self.max_items:
                other_hits.append(item)
        return (domain_hits + other_hits)[: self.max_items]

    def discover(self) -> list[DiscoveredItem]:
        if self.use_public_export:
            return self._discover_from_public_export()
        if self.topic_urls:
            return [
                DiscoveredItem(
                    portal_name=self.portal_name,
                    item_id=f"pd_{idx}",
                    title=f"Đề mục Pháp điển #{idx}",
                    detail_url=url,
                    raw_doc_type="Bộ Pháp điển",
                    discovered_at=utc_now_iso(),
                )
                for idx, url in enumerate(self.topic_urls[: self.max_items], start=1)
            ]

        discovered: list[DiscoveredItem] = []
        seen_urls: set[str] = set()
        with self._open_client() as client:
            for idx_url in self.index_urls:
                resp = self._get(client, idx_url)
                soup = BeautifulSoup(resp.text, "html.parser")
                for anchor in soup.find_all("a", href=True):
                    if len(discovered) >= self.max_items:
                        return discovered
                    title = " ".join(anchor.get_text(" ", strip=True).split())
                    href = anchor["href"].strip()
                    if len(title) < 8:
                        continue
                    full_url = urljoin(idx_url, href)
                    if full_url in seen_urls or full_url == idx_url:
                        continue
                    m_id = _DEMUC_ID_RE.search(full_url)
                    low_url = full_url.lower()
                    if not m_id and "demuc" not in low_url and "chude" not in low_url:
                        continue
                    seen_urls.add(full_url)
                    item_id = m_id.group(1) if m_id else f"pd_{len(discovered) + 1}"
                    discovered.append(
                        DiscoveredItem(
                            portal_name=self.portal_name,
                            item_id=item_id,
                            title=title,
                            detail_url=full_url,
                            raw_doc_type="Đề mục Pháp điển",
                            discovered_at=utc_now_iso(),
                        )
                    )
        return discovered

    def fetch_single(self, item: DiscoveredItem) -> FetchedDocumentItem:
        if item.detail_url.startswith("file://"):
            local_path = Path(unquote(urlparse(item.detail_url).path.lstrip("/")) if urlparse(item.detail_url).path.startswith("/") and len(urlparse(item.detail_url).path) > 2 and urlparse(item.detail_url).path[2] == ":" else unquote(urlparse(item.detail_url).path))
            raw_bytes = local_path.read_bytes()
            html_text = raw_bytes.decode("utf-8", errors="replace")
            doc_id = item.expected_doc_id or make_doc_id("", f"PHAPDIEN_{item.item_id}")
            vbpl_links, relations = extract_phapdien_vbpl_links(html_text, source_doc_id=doc_id)
            return FetchedDocumentItem(
                source_url="https://phapdien.moj.gov.vn/ket-qua-phap-dien-da-tham-dinh",
                source_portal=self.portal_name,
                raw_bytes=raw_bytes,
                filename=f"phapdien_{item.item_id}.html",
                source_format="html",
                doc_id=doc_id,
                metadata={
                    "title": item.title,
                    "doc_group": DocumentGroup.HE_THONG_HOA_PHAP_DIEN.value,
                    "linked_vbpl_urls": vbpl_links,
                },
                relations=relations,
                collected_at=utc_now_iso(),
            )

        with self._open_client() as client:
            resp = self._get(client, item.detail_url)
            doc_id = item.expected_doc_id or make_doc_id("", f"PHAPDIEN_{item.item_id}")
            vbpl_links, relations = extract_phapdien_vbpl_links(resp.text, source_doc_id=doc_id)
            return FetchedDocumentItem(
                source_url="https://phapdien.moj.gov.vn/ket-qua-phap-dien-da-tham-dinh",
                source_portal=self.portal_name,
                raw_bytes=resp.content,
                filename=f"phapdien_{item.item_id}.html",
                source_format="html",
                doc_id=doc_id,
                metadata={
                    "title": item.title,
                    "doc_group": DocumentGroup.HE_THONG_HOA_PHAP_DIEN.value,
                    "linked_vbpl_urls": vbpl_links,
                },
                relations=relations,
                collected_at=utc_now_iso(),
            )

    def fetch_items(self) -> list[FetchedDocumentItem]:
        return [self.fetch_single(it) for it in self.discover()]
