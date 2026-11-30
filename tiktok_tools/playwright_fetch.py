"""Lấy trang TikTok bằng Playwright (trình duyệt thật) thay cho lưu tay.

Vì sao cần: TikTok web trả CSR shell — fetch bằng requests thường KHÔNG có
SIGI_STATE. Playwright mở trang bằng Chromium thật, đợi JS chạy xong,
cuộn để load thêm video, rồi lấy HTML đã render -> đưa cho parse_html.

Dùng được trên máy của người dùng (mạng trực tiếp). Trên VM này đã test:
Playwright + Chrome qua egress proxy bị ERR_TUNNEL_CONNECTION_FAILED
(cả example.com cũng lỗi) — đó là giới hạn của VM, không phải của code.
Khi đó tool báo lỗi rõ ràng, fallback sang `parse-html` với file HTML
lưu tay.

Cài đặt (tùy chọn, không bắt buộc cho các lệnh khác):
    pip install playwright
    python -m playwright install chromium   # hoặc dùng Chrome sẵn có
    # --executable-path trỏ tới Chrome sẵn có, vd. ~/workspace/chrome-linux64/chrome
Không gọi API TikTok, không cần auth/signature. Nếu trang hiện captcha
(title "Security Check"/"Captcha" hoặc #captcha_container) thì dừng và
báo, không cố vượt.
"""
from __future__ import annotations

import os
import shutil
from urllib.parse import urlparse

from .parse_html import parse_html

CHROME_CANDIDATES = [
    os.path.expanduser("~/workspace/chrome-linux64/chrome"),
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    shutil.which("google-chrome") or "",
    shutil.which("chromium") or "",
]


class FetchError(Exception):
    pass


def find_chrome(executable_path=None):
    if executable_path:
        return executable_path
    for p in CHROME_CANDIDATES:
        if p and os.path.exists(p):
            return p
    return None


def proxy_from_env(proxy=None):
    """Trả về dict proxy cho Playwright, đọc từ tham số hoặc env HTTPS_PROXY.

    Không in/log credential ra ngoài.
    """
    raw = proxy or os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or ""
    if not raw:
        return None
    u = urlparse(raw)
    if not u.hostname:
        return None
    out = {"server": f"{u.scheme or 'http'}://{u.hostname}:{u.port or 3128}"}
    if u.username:
        out["username"] = u.username
        out["password"] = u.password or ""
    return out


def fetch_page_html(url, scrolls=5, wait_ms=3000, headless=True,
                    executable_path=None, proxy=None, timeout_ms=60000):
    """Mở URL bằng Chromium thật, cuộn để load thêm, trả về HTML đã render.

    Trả về (html, info) với info = {url, title, has_sigi, has_universal,
    captcha, scrolled}.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise FetchError(
            "Chưa cài Playwright: pip install playwright && "
            "python -m playwright install chromium "
            "(hoặc dùng --executable-path tới Chrome sẵn có)") from e

    exe = find_chrome(executable_path)
    launch_kwargs = {"headless": headless, "args": ["--no-sandbox", "--disable-gpu"]}
    if exe:
        launch_kwargs["executable_path"] = exe
    px = proxy_from_env(proxy)
    if px:
        launch_kwargs["proxy"] = px

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kwargs)
            try:
                page = browser.new_page(
                    user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                "AppleWebKit/537.36 (KHTML, like Gecko) "
                                "Chrome/131.0.0.0 Safari/537.36"))
                page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
                # Đợi JS hydration chạy; không chờ networkidle vì TikTok
                # load liên tục.
                try:
                    page.wait_for_selector("script#SIGI_STATE", timeout=15000)
                except Exception:
                    page.wait_for_timeout(wait_ms)
                for _ in range(max(0, scrolls)):
                    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    page.wait_for_timeout(1500)
                page.wait_for_timeout(wait_ms)
                html = page.content()
                title = page.title()
                info = {
                    "url": page.url,
                    "title": title,
                    "has_sigi": "SIGI_STATE" in html,
                    "has_universal": "__UNIVERSAL_DATA_FOR_REHYDRATION__" in html,
                    "captcha": ("captcha" in title.lower()
                                or "security check" in title.lower()
                                or "captcha_container" in html),
                    "scrolled": scrolls,
                }
                if info["captcha"]:
                    raise FetchError(
                        "Trang hiện captcha / Security Check — dừng, "
                        "mở bằng trình duyệt thật để giải rồi thử lại.")
                return html, info
            finally:
                browser.close()
    except FetchError:
        raise
    except Exception as e:
        raise FetchError(f"Playwright không mở được {url}: {e}") from e


def fetch_videos(url, **kwargs):
    """Fetch 1 trang TikTok bằng Playwright, trả về (videos, html, info)."""
    html, info = fetch_page_html(url, **kwargs)
    return parse_html(html), html, info
