"""Giao diện cơ sở cho trình thu thập nguồn pháp luật chính thống: tuân thủ robots.txt, giãn cách lịch sự và dừng ngay khi gặp CAPTCHA/anti-bot."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

from src.core.exceptions import SyncConnectorError
from src.storage.repositories import utc_now_iso

if TYPE_CHECKING:
    from src.data_platform.discovery import DiscoveredItem

DEFAULT_USER_AGENT = "VNLegalQA-AcademicResearchBot/2.0 (+polite-sync; respects-robots-txt)"
_ANTIBOT_MARKERS: tuple[str, ...] = (
    "cf-turnstile",
    "challenges.cloudflare.com",
    "g-recaptcha",
    "hcaptcha.com",
    "verify you are human",
    "just a moment...",
    "attention required! | cloudflare",
)


class AntiBotBlockedError(SyncConnectorError):
    """Ném ra ngay lập tức khi cổng nguồn bật trang xác thực CAPTCHA / anti-bot (tuyệt đối không vượt rào)."""

    default_code: str = "ANTIBOT_CHALLENGE_DETECTED"


class RobotsDisallowedError(SyncConnectorError):
    """Ném ra khi `robots.txt` của cổng nguồn không cho phép thu thập đường dẫn này."""

    default_code: str = "ROBOTS_TXT_DISALLOWED"


@dataclass(frozen=True)
class FetchedDocumentItem:
    """Một tài liệu pháp luật thô thu thập từ cổng nguồn kèm siêu dữ liệu và lược đồ quan hệ gốc."""

    source_url: str
    source_portal: str
    raw_bytes: bytes
    filename: str
    source_format: str = "html"
    doc_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    relations: list[dict[str, Any]] = field(default_factory=list)
    collected_at: str = field(default_factory=utc_now_iso)


def detect_antibot_challenge(response: httpx.Response) -> bool:
    """Kiểm tra phản hồi HTTP có phải cổng chặn anti-bot / CAPTCHA hay không."""
    server_hdr = (response.headers.get("cf-mitigated") or "").lower()
    if "challenge" in server_hdr:
        return True
    ctype = (response.headers.get("content-type") or "").lower()
    if "html" not in ctype and response.status_code not in {403, 429, 503}:
        return False
    sample = response.text[:8192].lower()
    if any(marker in sample for marker in _ANTIBOT_MARKERS):
        return True
    return False


class LegalSourceConnector(ABC):
    """Giao diện trừu tượng cho mọi nguồn đồng bộ dữ liệu pháp luật (hỗ trợ cả khám phá 2 pha và thu thập trực tiếp)."""

    portal_name: str = "abstract"

    def discover(self) -> list[DiscoveredItem]:
        """Pha 1: Tự động tìm kiếm / quét trang danh mục để bóc tách danh sách `ItemID` trước khi tải toàn văn."""
        return []

    def fetch_single(self, item: DiscoveredItem) -> FetchedDocumentItem:
        """Pha 2: Tải toàn văn, thuộc tính và lược đồ cho một `DiscoveredItem` đã vượt qua bước sàng lọc."""
        raise NotImplementedError(f"{type(self).__name__} chưa cài đặt fetch_single().")

    @abstractmethod
    def fetch_items(self) -> list[FetchedDocumentItem]:
        """Thu thập danh sách tài liệu từ nguồn được cấu hình."""


class PoliteHttpConnector(LegalSourceConnector):
    """Trình thu thập HTTP lịch sự: kiểm tra `robots.txt`, giãn cách nhịp gọi và tôn trọng rào cản anti-bot."""

    def __init__(
        self,
        *,
        user_agent: str = DEFAULT_USER_AGENT,
        min_delay_seconds: float = 1.0,
        timeout_seconds: float = 30.0,
        respect_robots: bool = True,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.user_agent = user_agent
        self.min_delay_seconds = max(0.0, float(min_delay_seconds))
        self.timeout_seconds = timeout_seconds
        self.respect_robots = respect_robots
        self._transport = transport
        self._robots_cache: dict[str, RobotFileParser | None] = {}
        self._last_request_ts: float | None = None

    def _throttle(self) -> None:
        if self._last_request_ts is not None and self.min_delay_seconds > 0:
            elapsed = time.monotonic() - self._last_request_ts
            if elapsed < self.min_delay_seconds:
                time.sleep(self.min_delay_seconds - elapsed)
        self._last_request_ts = time.monotonic()

    def _check_robots(self, client: httpx.Client, url: str) -> None:
        if not self.respect_robots:
            return
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._robots_cache:
            robots_url = f"{origin}/robots.txt"
            rp = RobotFileParser()
            try:
                resp = client.get(robots_url)
                if resp.status_code == 200 and not detect_antibot_challenge(resp):
                    rp.parse(resp.text.splitlines())
                    self._robots_cache[origin] = rp
                else:
                    self._robots_cache[origin] = None
            except httpx.HTTPError:
                self._robots_cache[origin] = None

        cached_rp = self._robots_cache.get(origin)
        if cached_rp is not None and not cached_rp.can_fetch(self.user_agent, url):
            raise RobotsDisallowedError(
                f"robots.txt tại {origin} từ chối thu thập URL: {url}",
                details={"url": url, "portal": self.portal_name},
            )

    def _get(self, client: httpx.Client, url: str) -> httpx.Response:
        self._check_robots(client, url)
        self._throttle()
        try:
            resp = client.get(url)
        except httpx.HTTPError as exc:
            raise SyncConnectorError(
                f"Lỗi mạng khi kết nối {url}: {exc}",
                details={"url": url, "portal": self.portal_name},
            ) from exc

        if detect_antibot_challenge(resp):
            raise AntiBotBlockedError(
                f"Phát hiện cổng xác thực CAPTCHA/anti-bot tại {url}; dừng thu thập ngay theo quy tắc an toàn.",
                details={"url": url, "status_code": resp.status_code, "portal": self.portal_name},
            )
        if resp.status_code >= 400:
            raise SyncConnectorError(
                f"Nguồn {self.portal_name} trả mã lỗi HTTP {resp.status_code} tại {url}",
                details={"url": url, "status_code": resp.status_code},
            )
        return resp

    def _open_client(self) -> httpx.Client:
        return httpx.Client(
            headers={"User-Agent": self.user_agent, "Accept-Language": "vi-VN,vi;q=0.9"},
            timeout=self.timeout_seconds,
            follow_redirects=True,
            transport=self._transport,
        )
