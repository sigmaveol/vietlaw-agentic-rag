"""Trình kết xuất trang web động bằng Playwright Chromium Headless cho các cổng render JS / Oracle ADF (`TASK-022`).

Chỉ dùng cho các cổng công khai bị phụ thuộc JavaScript phía trình duyệt (`dichvucong.gov.vn`, `anle.toaan.gov.vn`);
tuyệt đối dừng ngay nếu phát hiện dấu hiệu CAPTCHA / anti-bot.
"""
from __future__ import annotations

from src.core.exceptions import SyncConnectorError
from src.data_platform.connectors.base import AntiBotBlockedError, _ANTIBOT_MARKERS


def fetch_rendered_html(
    url: str,
    *,
    wait_ms: int = 3500,
    timeout_ms: int = 45000,
    wait_selector: str | None = None,
) -> str:
    """Mở `url` bằng Chromium headless, chờ JS/AJAX render xong và trả về HTML DOM hoàn chỉnh."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise SyncConnectorError(
            "Chưa cài đặt 'playwright'. Chạy: pip install playwright && playwright install chromium",
            details={"url": url},
        ) from exc

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                context = browser.new_context(locale="vi-VN")
                page = context.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                if wait_selector:
                    try:
                        page.wait_for_selector(wait_selector, timeout=min(timeout_ms, 15000))
                    except Exception:
                        pass
                if wait_ms > 0:
                    page.wait_for_timeout(wait_ms)
                html = page.content()
            finally:
                browser.close()
    except AntiBotBlockedError:
        raise
    except Exception as exc:
        raise SyncConnectorError(
            f"Lỗi khi render trang bằng Playwright tại {url}: {exc}",
            details={"url": url},
        ) from exc

    sample = html[:8192].lower()
    if any(marker in sample for marker in _ANTIBOT_MARKERS):
        raise AntiBotBlockedError(
            f"Phát hiện cổng xác thực CAPTCHA/anti-bot tại {url}; dừng thu thập ngay theo quy tắc an toàn.",
            details={"url": url},
        )
    return html
