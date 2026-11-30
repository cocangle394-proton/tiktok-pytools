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

Network hook (theo phân tích extension, deep-dive A §3 hook.js):
fetch_page_html gắn thêm page.on("response") với cùng phân loại endpoint
của extension — response auth (passport/login/oauth/verify/captcha...)
KHÔNG bao giờ đọc body; các response feed/shop/comment/profile/api còn
lại chỉ đọc body khi response.ok và <= 4 MB (4.194.304 byte). Video gom
được giữ tối đa 3.000 entry, author map tối đa 500 entry (đầy thì bỏ
entry cũ nhất, dùng OrderedDict). Các giới hạn này là theo phân tích
extension, không phải của tool.

Thu thập comment (theo deep-dive D §15 comment-export.js):
collect_comments() mở trang video, cuộn để load comment, tối đa 50.000
comment, dừng khi 20 s không có comment mới hoặc tối đa 30 phút. Gặp
captcha thì dừng và báo rõ, không vượt.

Đếm sound (theo deep-dive D §8 sound-count-worker.js): sound_count()
mở https://www.tiktok.com/music/<id>, đọc số video hiển thị trên trang.
"""
from __future__ import annotations

import csv
import json
import os
import re
import shutil
import time
from collections import OrderedDict
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlparse

from .normalize import normalize_many
from .parse_html import parse_html

CHROME_CANDIDATES = [
    os.path.expanduser("~/workspace/chrome-linux64/chrome"),
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    shutil.which("google-chrome") or "",
    shutil.which("chromium") or "",
]

# --- Giới hạn theo phân tích extension (deep-dive A §3, D §15) ---
MAX_BODY_BYTES = 4194304        # 4 MB: body response tối đa được đọc
MAX_VIDEO_MAP = 3000            # video map gần đây
MAX_AUTHOR_MAP = 500            # author map
MAX_COMMENTS = 50000            # collect_comments: tối đa 50.000 comment
COMMENT_IDLE_TIMEOUT_S = 20     # dừng khi 20 s không có comment mới
COMMENT_MAX_DURATION_S = 1800   # tối đa 30 phút

_CAPTCHA_SELECTORS = [
    "#captcha_container",
    ".captcha-verify-container",
    "[class*='secsdk-captcha']",
    "[data-e2e='captcha']",
    "#captcha-verify-container",
]

# Phân loại endpoint của hook (deep-dive A §3). Thứ tự quan trọng:
# auth kiểm tra trước, vì URL auth cũng có thể chứa "/api/".
_AUTH_SUBSTRINGS = ("passport", "auth", "login", "logout", "oauth",
                    "verify", "verification", "captcha")
_FEED_RE = re.compile(
    r"/api/(?:recommend|item|post|related|shop|commerce|challenge|music"
    r"|effect|search|explore)/")
_SHOP_RE = re.compile(r"/api/(?:shop|commerce)/")
_API_LIST_RE = re.compile(
    r"/api/(?:favorite|repost|user/collect|collection)/item_list/")
_COMMENT_RE = re.compile(r"/api/comment/list(?:/reply)?/?")

_DESKTOP_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
               "AppleWebKit/537.36 (KHTML, like Gecko) "
               "Chrome/131.0.0.0 Safari/537.36")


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


# ---------------------------------------------------------------------------
# Phân loại endpoint + network hook (deep-dive A §3)
# ---------------------------------------------------------------------------

def classify_endpoint(url):
    """Phân loại 1 URL request theo hook của extension.

    Trả về (category, read_body) hoặc None nếu bỏ qua (không phải http(s),
    không phải host TikTok/Douyin, hoặc không thuộc endpoint đã biết).
    Auth -> read_body False: không bao giờ đọc body auth.
    """
    if not isinstance(url, str):
        return None
    try:
        u = urlparse(url)
    except ValueError:
        return None
    if u.scheme not in ("http", "https"):
        return None
    host = (u.hostname or "").lower()
    if not (host.endswith("tiktok.com") or host.endswith("douyin.com")
            or host.endswith("iesdouyin.com")):
        return None
    path = u.path or ""
    low = path.lower()
    if any(s in low for s in _AUTH_SUBSTRINGS):
        return ("auth", False)
    if _COMMENT_RE.search(path):
        return ("comment", True)
    if "/api/post/item_list/" in path:
        return ("profile", True)
    if _FEED_RE.search(path):
        return ("shop" if _SHOP_RE.search(path) else "feed", True)
    if _API_LIST_RE.search(path):
        return ("api", True)
    if "/api/" in path:
        return ("api", False)
    return None


def _looks_like_aweme(d):
    if not isinstance(d, dict):
        return False
    vid = d.get("id") or d.get("aweme_id")
    return bool(vid and (d.get("desc") is not None
                         or d.get("statistics") is not None
                         or d.get("video") is not None))


def _walk_payload(obj, found, depth=0):
    if depth > 12 or len(found) > 5000:
        return
    if isinstance(obj, dict):
        if _looks_like_aweme(obj):
            found.append(obj)
            return
        for v in obj.values():
            _walk_payload(v, found, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            _walk_payload(v, found, depth + 1)


class ResponseHook:
    """Gom video/author từ response XHR/feed như hook.js của extension.

    Giới hạn theo phân tích extension (deep-dive A §3): body tối đa 4 MB,
    video map 3.000 entry, author map 500 entry, đầy thì bỏ entry cũ nhất
    (OrderedDict). Không đọc body auth, không đọc khi status 401/403/429.
    """

    def __init__(self):
        self.video_map = OrderedDict()   # videoId -> video đã chuẩn hóa
        self.author_map = OrderedDict()  # username -> {username, name, ...}
        self.categories = {}             # category -> số response đã thấy
        self.denied = []                 # [{url, category, status}]

    def ingest_payload(self, payload):
        """Trích aweme từ 1 JSON payload rồi gom vào map (có cap)."""
        found = []
        _walk_payload(payload, found)
        for item in normalize_many(found):
            vid = item["videoId"]
            if vid in self.video_map:
                self.video_map.move_to_end(vid)
            self.video_map[vid] = item
            while len(self.video_map) > MAX_VIDEO_MAP:
                self.video_map.popitem(last=False)
            author = item.get("author") or {}
            username = author.get("username") or ""
            if username:
                if username in self.author_map:
                    self.author_map.move_to_end(username)
                self.author_map[username] = {
                    "username": username,
                    "name": author.get("name", ""),
                    "id": author.get("id", ""),
                    "followers": author.get("followers", 0),
                }
                while len(self.author_map) > MAX_AUTHOR_MAP:
                    self.author_map.popitem(last=False)

    def on_response(self, response):
        """Handler cho page.on("response") — bản sync của Playwright."""
        try:
            url = response.url
        except Exception:
            return
        cls = classify_endpoint(url)
        if cls is None:
            return
        category, read_body = cls
        self.categories[category] = self.categories.get(category, 0) + 1
        try:
            status = response.status
        except Exception:
            return
        if status in (401, 403, 429):
            self.denied.append({"url": url, "category": category,
                                "status": status})
            return
        if not read_body:
            return
        try:
            if not response.ok:
                return
            headers = response.headers or {}
            length = headers.get("content-length")
            if length is not None:
                try:
                    if int(length) > MAX_BODY_BYTES:
                        return
                except ValueError:
                    pass
            ctype = (headers.get("content-type") or "").lower()
            if ctype and "json" not in ctype:
                return
            body = response.body()
        except Exception:
            return
        if body is None or len(body) > MAX_BODY_BYTES:
            return
        try:
            payload = json.loads(body.decode("utf-8", errors="ignore"))
        except (ValueError, UnicodeDecodeError):
            return
        try:
            self.ingest_payload(payload)
        except Exception:
            return

    def videos(self):
        return list(self.video_map.values())

    def authors(self):
        return list(self.author_map.values())

    def summary(self):
        return {
            "videos": len(self.video_map),
            "authors": len(self.author_map),
            "categories": dict(self.categories),
            "denied": list(self.denied),
        }


# ---------------------------------------------------------------------------
# Captcha: chỉ phát hiện, không vượt (deep-dive A §8 verificationShown)
# ---------------------------------------------------------------------------

def _page_has_captcha(page, html, title):
    low = (title or "").lower()
    if "captcha" in low or "security check" in low:
        return True
    if "captcha_container" in (html or ""):
        return True
    if page is None:
        return False
    try:
        for sel in _CAPTCHA_SELECTORS:
            el = page.query_selector(sel)
            if el is not None and el.is_visible():
                return True
    except Exception:
        pass
    return False


def _launch_kwargs(executable_path=None, proxy=None):
    exe = find_chrome(executable_path)
    kwargs = {"headless": True,
              "args": ["--no-sandbox", "--disable-gpu"]}
    if exe:
        kwargs["executable_path"] = exe
    px = proxy_from_env(proxy)
    if px:
        kwargs["proxy"] = px
    return kwargs


def _require_playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise FetchError(
            "Chưa cài Playwright: pip install playwright && "
            "python -m playwright install chromium "
            "(hoặc dùng --executable-path tới Chrome sẵn có)") from e
    return sync_playwright


# ---------------------------------------------------------------------------
# fetch trang (chữ ký cũ giữ nguyên, thêm kwarg tùy chọn)
# ---------------------------------------------------------------------------

def _fetch_page_html_with_hook(url, scrolls=5, wait_ms=3000, headless=True,
                               executable_path=None, proxy=None,
                               timeout_ms=60000, network_hook=True):
    sync_playwright = _require_playwright()
    launch_kwargs = _launch_kwargs(executable_path, proxy)
    launch_kwargs["headless"] = headless
    hook = ResponseHook() if network_hook else None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kwargs)
            try:
                page = browser.new_page(user_agent=_DESKTOP_UA)
                if hook is not None:
                    page.on("response", hook.on_response)
                page.goto(url, timeout=timeout_ms,
                          wait_until="domcontentloaded")
                # Đợi JS hydration chạy; không chờ networkidle vì TikTok
                # load liên tục.
                try:
                    page.wait_for_selector("script#SIGI_STATE", timeout=15000)
                except Exception:
                    page.wait_for_timeout(wait_ms)
                for _ in range(max(0, scrolls)):
                    page.evaluate(
                        "window.scrollTo(0, document.body.scrollHeight)")
                    page.wait_for_timeout(1500)
                page.wait_for_timeout(wait_ms)
                html = page.content()
                title = page.title()
                info = {
                    "url": page.url,
                    "title": title,
                    "has_sigi": "SIGI_STATE" in html,
                    "has_universal": "__UNIVERSAL_DATA_FOR_REHYDRATION__" in html,
                    "captcha": _page_has_captcha(page, html, title),
                    "scrolled": scrolls,
                }
                if hook is not None:
                    info["network"] = hook.summary()
                if info["captcha"]:
                    raise FetchError(
                        "Trang hiện captcha / Security Check — dừng, "
                        "mở bằng trình duyệt thật để giải rồi thử lại.")
                return html, info, hook
            finally:
                browser.close()
    except FetchError:
        raise
    except Exception as e:
        raise FetchError(f"Playwright không mở được {url}: {e}") from e


def fetch_page_html(url, scrolls=5, wait_ms=3000, headless=True,
                    executable_path=None, proxy=None, timeout_ms=60000,
                    network_hook=True):
    """Mở URL bằng Chromium thật, cuộn để load thêm, trả về HTML đã render.

    Trả về (html, info) với info = {url, title, has_sigi, has_universal,
    captcha, scrolled, network: {videos, authors, categories, denied}}.
    network_hook=True (mặc định) bật hook response theo phân loại của
    extension (auth không đọc body, body cap 4 MB, map 3000/500).
    """
    html, info, _hook = _fetch_page_html_with_hook(
        url, scrolls=scrolls, wait_ms=wait_ms, headless=headless,
        executable_path=executable_path, proxy=proxy, timeout_ms=timeout_ms,
        network_hook=network_hook)
    return html, info


def fetch_videos(url, **kwargs):
    """Fetch 1 trang TikTok bằng Playwright, trả về (videos, html, info).

    Chữ ký cũ vẫn chạy. Thêm kwarg tùy chọn collect_network=True: gộp thêm
    video gom được từ network hook (deep-dive A §3) mà HTML tĩnh không có,
    khử trùng theo videoId.
    """
    collect_network = kwargs.pop("collect_network", True)
    html, info, hook = _fetch_page_html_with_hook(url, **kwargs)
    videos = parse_html(html)
    if collect_network and hook is not None:
        seen = {v["videoId"] for v in videos}
        for v in hook.videos():
            if v["videoId"] and v["videoId"] not in seen:
                seen.add(v["videoId"])
                videos.append(v)
    return videos, html, info


# ---------------------------------------------------------------------------
# parse_compact_count — dùng chung với parse_text.parse_compact_count
# (nhóm A). Wrapper trả về int (giá trị "value") để giữ API cũ của nhóm C:
# parse_sound_count_from_html / _normalize_scraped_comment cần int/None.
# Khoảng low/high đầy đủ có trong parse_text.parse_compact_count.
# ---------------------------------------------------------------------------

from .parse_text import parse_compact_count as _parse_compact_count_range


def parse_compact_count(text):
    """Parse số rút gọn hiển thị trên trang ("12.4K", "1,2tr", "3.5M").

    Dùng chung parse_text.parse_compact_count (theo ý tưởng parseCompactCount
    trong deep-dive B §1, hậu tố đa ngôn ngữ; dấu "," trong "1,2tr" là thập
    phân kiểu Việt Nam; "1,234" không hậu tố là phân cách nghìn).
    Trả về int (giá trị value) hoặc None nếu không parse được.
    """
    if text is None:
        return None
    parsed = _parse_compact_count_range(text)
    if parsed is None:
        return None
    return parsed["value"]


# ---------------------------------------------------------------------------
# sound-count (deep-dive D §8): mở /music/<id>, đọc số video hiển thị
# ---------------------------------------------------------------------------

_MUSIC_ID_RE = re.compile(r"/music/(?:sound-)?(\d{8,25})")
_SOUND_COUNT_RES = [
    re.compile(r"([\d][\d.,]*)\s*(nghìn|ngàn|triệu|tỷ|tỉ|mill|tr|k|m|b|t|n|万|萬|亿|億)?\s*videos?\b", re.I),
    re.compile(r'"videoCount"\s*:\s*"?(\d+)"?'),
    re.compile(r"([\d][\d.,]*)\s*(nghìn|ngàn|triệu|tỷ|tỉ|mill|tr|k|m|b|t|n|万|萬|亿|億)?\s*video\b", re.I),
]


def _music_id_from_url(url):
    m = _MUSIC_ID_RE.search(url or "")
    return m.group(1) if m else ""


def parse_sound_count_from_html(html, music_id=""):
    """Parse số video dùng 1 sound từ HTML trang /music/<id> đã load.

    Trả về {"music_id", "count" (int hoặc None), "raw", "found"}.
    Pure function, test được offline. "raw" là chuỗi số gốc tìm được.
    Số và chữ "videos" có thể cách nhau bởi thẻ HTML nên strip tag trước
    khi match, riêng pattern "videoCount" JSON thì match trên HTML gốc.
    """
    html = html or ""
    text_only = re.sub(r"<[^>]+>", " ", html)
    text_only = re.sub(r"\s+", " ", text_only)
    for pat in (_SOUND_COUNT_RES[0], _SOUND_COUNT_RES[2]):
        for m in pat.finditer(text_only):
            raw = (m.group(1) + (m.group(2) or "")).strip()
            count = parse_compact_count(raw)
            if count is not None:
                return {"music_id": music_id, "count": count,
                        "raw": raw, "found": True}
    for m in _SOUND_COUNT_RES[1].finditer(html):
        count = parse_compact_count(m.group(1))
        if count is not None:
            return {"music_id": music_id, "count": count,
                    "raw": m.group(1), "found": True}
    return {"music_id": music_id, "count": None, "raw": "", "found": False}


def sound_count(music_id, headless=True, executable_path=None, proxy=None,
                timeout_ms=60000, wait_ms=3000):
    """Đếm số video dùng 1 sound: mở /music/<id> bằng Playwright.

    music_id có thể là id trần ("732...") hoặc URL đầy đủ
    (.../music/732... hoặc .../music/sound-732...). Trả về dict như
    parse_sound_count_from_html. Gặp captcha thì raise FetchError, dừng,
    không vượt. Theo deep-dive D §8 (sound-count-worker.js): worker gốc
    mở từng trang /music/ và đọc con số hiển thị.
    """
    mid = _music_id_from_url(music_id) if "/" in str(music_id) \
        else str(music_id).strip()
    if not mid or not re.fullmatch(r"\d{8,25}", mid):
        raise FetchError(f"music id không hợp lệ: {music_id!r}")
    url = f"https://www.tiktok.com/music/{mid}"
    sync_playwright = _require_playwright()
    launch_kwargs = _launch_kwargs(executable_path, proxy)
    launch_kwargs["headless"] = headless
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kwargs)
            try:
                page = browser.new_page(user_agent=_DESKTOP_UA)
                page.goto(url, timeout=timeout_ms,
                          wait_until="domcontentloaded")
                page.wait_for_timeout(wait_ms)
                html = page.content()
                title = page.title()
                if _page_has_captcha(page, html, title):
                    raise FetchError(
                        "Trang /music/ hiện captcha / Security Check — dừng, "
                        "mở bằng trình duyệt thật để giải rồi thử lại.")
                return parse_sound_count_from_html(html, mid)
            finally:
                browser.close()
    except FetchError:
        raise
    except Exception as e:
        raise FetchError(f"Playwright không mở được {url}: {e}") from e


# ---------------------------------------------------------------------------
# comments-collect (deep-dive D §15): cuộn trang video, gom comment từ DOM
# ---------------------------------------------------------------------------

_COMMENT_JS = r"""
() => {
  const out = [];
  const els = document.querySelectorAll(
    '[data-e2e="comment-item"], [data-e2e^="comment-level"], [class*="comment-item"]');
  els.forEach(el => {
    const q = s => { const n = el.querySelector(s); return n ? n.innerText.trim() : ""; };
    const text = q('[data-e2e="comment-text"]') || q('p') || "";
    const username = q('[data-e2e="comment-username"]') || q('a[href^="/@"]') || "";
    const likes = q('[data-e2e="comment-like-count"]') || "";
    const id = el.getAttribute('data-comment-id') || el.getAttribute('data-e2e-id') || "";
    const time = q('time') || "";
    if (text) out.push({id, text, username, likes, created_at: time});
  });
  return out;
}
"""


class _CommentHTMLParser(HTMLParser):
    """Parse comment từ HTML tĩnh (bản offline-testable của _COMMENT_JS).

    Nhận 2 dạng: (1) div.comment-item với span .comment-author/.comment-text/
    .comment-likes/.comment-time; (2) JSON {"comments": [{...}]} nhúng trong
    trang. Trả về list dict cùng shape với collect_comments().
    """

    def __init__(self):
        super().__init__()
        self.items = []
        self._cur = None
        self._field = None

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        cls = d.get("class", "")
        if tag == "div" and ("comment-item" in cls
                             or "comment-level" in (d.get("data-e2e") or "")):
            self._cur = {
                "id": d.get("data-comment-id", ""),
                "parent_id": d.get("data-parent-id", ""),
                "reply_to_id": "",
                "author_id": "",
                "username": "",
                "nickname": "",
                "text": "",
                "likes": 0,
                "created_at": "",
                "reply_count": 0,
                "stickers": "",
            }
            return
        if self._cur is None:
            return
        for field, marker in (("username", "comment-author"),
                              ("nickname", "comment-nickname"),
                              ("text", "comment-text"),
                              ("likes", "comment-likes"),
                              ("created_at", "comment-time")):
            if marker in cls:
                self._field = field
                return
        if tag == "a" and (d.get("href") or "").startswith("/@"):
            self._field = "username"

    def handle_data(self, data):
        if self._cur is None or self._field is None:
            return
        text = data.strip()
        if not text:
            return
        if self._field == "likes":
            try:
                self._cur["likes"] = int(text.replace(",", ""))
            except ValueError:
                pass
        elif self._field == "username" and not self._cur["username"]:
            self._cur["username"] = text.lstrip("@")
            self._cur["nickname"] = self._cur["nickname"] or text.lstrip("@")
        else:
            self._cur[self._field] = text

    def handle_endtag(self, tag):
        if tag == "div" and self._cur is not None and self._field is None:
            if self._cur["text"]:
                self.items.append(self._cur)
            self._cur = None
        if tag in ("span", "a", "time", "p"):
            self._field = None


def parse_comments_from_html(html):
    """Parse comment từ HTML (DOM tĩnh hoặc JSON comments nhúng).

    Pure function, test được offline. Trả về list dict comment, khử trùng
    theo id (hoặc theo username+text khi không có id).
    """
    html = html or ""
    parser = _CommentHTMLParser()
    try:
        parser.feed(html)
    except Exception:
        pass
    items = list(parser.items)
    # Dạng JSON nhúng: {"comments": [{id, text, author, likes, ...}]}
    for m in re.finditer(r'"comments"\s*:\s*\[(.*?)\]\s*[,}]', html, re.S):
        try:
            arr = json.loads("[" + m.group(1) + "]")
        except ValueError:
            continue
        if not isinstance(arr, list):
            continue
        for c in arr:
            if not isinstance(c, dict):
                continue
            author = c.get("author") or {}
            if isinstance(author, str):
                author = {"username": author}
            items.append({
                "id": str(c.get("id") or c.get("cid") or ""),
                "parent_id": str(c.get("parentId") or ""),
                "reply_to_id": str(c.get("replyToId") or ""),
                "author_id": str(author.get("id") or ""),
                "username": str(author.get("uniqueId")
                                or author.get("username") or ""),
                "nickname": str(author.get("nickname") or ""),
                "text": str(c.get("text") or ""),
                "likes": int(c.get("likes") or c.get("diggCount") or 0)
                if str(c.get("likes") or c.get("diggCount") or "0").isdigit()
                else 0,
                "created_at": str(c.get("createdAt") or ""),
                "reply_count": int(c.get("replyCount") or 0)
                if str(c.get("replyCount") or "0").isdigit() else 0,
                "stickers": "",
            })
    out, seen = [], set()
    for c in items:
        if not c.get("text"):
            continue
        key = c.get("id") or (c.get("username", "") + "\0" + c["text"])
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def _comment_key(c):
    return c.get("id") or ((c.get("username") or "") + "\0"
                           + (c.get("text") or ""))


def _normalize_scraped_comment(raw):
    likes = raw.get("likes") or 0
    if isinstance(likes, str):
        parsed = parse_compact_count(likes)
        likes = parsed if parsed is not None else 0
    return {
        "id": str(raw.get("id") or ""),
        "parent_id": str(raw.get("parent_id") or ""),
        "reply_to_id": str(raw.get("reply_to_id") or ""),
        "author_id": str(raw.get("author_id") or ""),
        "username": str(raw.get("username") or "").lstrip("@"),
        "nickname": str(raw.get("nickname") or ""),
        "text": str(raw.get("text") or ""),
        "likes": int(likes),
        "created_at": str(raw.get("created_at") or ""),
        "reply_count": int(raw.get("reply_count") or 0),
        "stickers": str(raw.get("stickers") or ""),
    }


def collect_comments(page_url, max_comments=MAX_COMMENTS, headless=True,
                     executable_path=None, proxy=None, timeout_ms=60000,
                     idle_timeout_s=COMMENT_IDLE_TIMEOUT_S,
                     max_duration_s=COMMENT_MAX_DURATION_S,
                     scroll_pause_ms=1200):
    """Thu thập comment của 1 video TikTok bằng Playwright.

    Mở trang video, bấm mở danh sách comment (nếu có nút), cuộn để load
    thêm, trích text/author/likes/thời gian từ DOM. Giới hạn theo
    deep-dive D §15: tối đa 50.000 comment; dừng khi 20 s không có
    comment mới; tối đa 30 phút. Trả về list dict comment (đã khử trùng).
    Gặp captcha thì raise FetchError và dừng — không vượt captcha.
    """
    max_comments = max(0, int(max_comments))
    sync_playwright = _require_playwright()
    launch_kwargs = _launch_kwargs(executable_path, proxy)
    launch_kwargs["headless"] = headless
    started = time.monotonic()
    collected, seen = [], set()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(**launch_kwargs)
            try:
                page = browser.new_page(user_agent=_DESKTOP_UA)
                page.goto(page_url, timeout=timeout_ms,
                          wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
                html = page.content()
                if _page_has_captcha(page, html, page.title()):
                    raise FetchError(
                        "Trang video hiện captcha / Security Check — dừng, "
                        "mở bằng trình duyệt thật để giải rồi thử lại.")
                # Mở danh sách comment (best-effort; đã mở sẵn thì bỏ qua).
                for sel in ('[data-e2e="comment-icon"]',
                            '[data-e2e*="comment"] button',
                            'button[aria-label*="omment"]'):
                    try:
                        page.click(sel, timeout=3000)
                        page.wait_for_timeout(1500)
                        break
                    except Exception:
                        continue
                last_new = time.monotonic()
                while (len(collected) < max_comments
                       and time.monotonic() - started < max_duration_s):
                    try:
                        batch = page.evaluate(_COMMENT_JS)
                    except Exception:
                        batch = []
                    added = 0
                    for raw in batch or []:
                        c = _normalize_scraped_comment(raw)
                        if not c["text"]:
                            continue
                        key = _comment_key(c)
                        if key in seen:
                            continue
                        seen.add(key)
                        collected.append(c)
                        added += 1
                        if len(collected) >= max_comments:
                            break
                    if added:
                        last_new = time.monotonic()
                    elif time.monotonic() - last_new >= idle_timeout_s:
                        break  # 20 s không có comment mới
                    # Cuộn vùng comment, fallback cuộn cả trang.
                    try:
                        page.evaluate(
                            "(() => { const els = document.querySelectorAll("
                            "'[data-e2e*=\\'comment-list\\'], "
                            "[class*=\\'comment-list\\'], "
                            "[class*=\\'CommentList\\']');"
                            " if (els.length) { els[els.length-1].scrollTop ="
                            " els[els.length-1].scrollHeight; return; }"
                            " window.scrollTo(0, document.body.scrollHeight);"
                            " })()")
                    except Exception:
                        pass
                    page.wait_for_timeout(scroll_pause_ms)
                return collected
            finally:
                browser.close()
    except FetchError:
        raise
    except Exception as e:
        raise FetchError(
            f"Playwright không thu thập được comment từ {page_url}: {e}"
        ) from e


# ---------------------------------------------------------------------------
# Xuất comment JSON/CSV (header/escape theo deep-dive D §15)
# ---------------------------------------------------------------------------

COMMENT_CSV_HEADER = [
    "video_id", "comment_id", "parent_id", "reply_to_id", "author_id",
    "username", "nickname", "text", "likes", "created_at", "reply_count",
    "stickers", "collection_state", "complete",
]


def _csv_cell(value):
    """Escape 1 cell CSV: thêm ' trước cell bắt đầu bằng = + @ -
    (chống formula injection, theo deep-dive D §15)."""
    s = "" if value is None else str(value)
    if s[:1] in ("=", "+", "-", "@"):
        s = "'" + s
    return s


def export_comments_json(comments, path, video_url="",
                         completeness="partial"):
    """Ghi comment ra JSON: metadata + mảng comments. Trả về path đã ghi."""
    now = datetime.now(timezone.utc).isoformat()
    data = {
        "video_url": video_url,
        "observedAt": now,
        "exportedAt": now,
        "source": "Playwright DOM scroll (tool's own collection)",
        "completeness": completeness,
        "count": len(comments or []),
        "comments": list(comments or []),
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return path


def export_comments_csv(comments, path, video_url="",
                         completeness="partial"):
    """Ghi comment ra CSV (BOM UTF-8, header theo deep-dive D §15).

    completeness: "complete" nếu đã thấy hết, "partial" nếu dừng giữa
    chừng (hết 20 s idle / 50.000 cap / 30 phút). Trả về path đã ghi.
    """
    complete = "yes" if completeness == "complete" else "no"
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(COMMENT_CSV_HEADER)
        for c in comments or []:
            w.writerow([
                _csv_cell(video_url),
                _csv_cell(c.get("id", "")),
                _csv_cell(c.get("parent_id", "")),
                _csv_cell(c.get("reply_to_id", "")),
                _csv_cell(c.get("author_id", "")),
                _csv_cell(c.get("username", "")),
                _csv_cell(c.get("nickname", "")),
                _csv_cell(c.get("text", "")),
                _csv_cell(c.get("likes", 0)),
                _csv_cell(c.get("created_at", "")),
                _csv_cell(c.get("reply_count", 0)),
                _csv_cell(c.get("stickers", "")),
                _csv_cell("collected"),
                _csv_cell(complete),
            ])
    return path
