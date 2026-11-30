"""Đọc HTML TikTok / Douyin do người dùng tự lưu từ trình duyệt.

TikTok web hiện tại trả về CSR shell: fetch bằng requests thường KHÔNG có
SIGI_STATE. Vì vậy tool chỉ đọc file HTML đã lưu (Save page / View source),
trích SIGI_STATE / __UNIVERSAL_DATA_FOR_REHYDRATION__ / __NEXT_DATA__.
Douyin không có SIGI_STATE (deep-dive E §22): nguồn JSON native của nó là
script #RENDER_DATA (thường là JSON đã URL-encode) và
#__NEXT_DATA__; trang PDP dùng __MODERN_ROUTER_DATA__ (deep-dive B §9:
duyệt BFS sâu tối đa 14, tối đa 20000 node).
Không gọi API TikTok/Douyin, không cần auth/signature.
"""
from __future__ import annotations

import json
import re
from urllib.parse import unquote

from .normalize import normalize_many

SCRIPT_PATTERNS = [
    ("SIGI_STATE",
     re.compile(r'<script[^>]*id=["\']SIGI_STATE["\'][^>]*>(.*?)</script>',
                re.S | re.I)),
    ("__UNIVERSAL_DATA_FOR_REHYDRATION__",
     re.compile(r'<script[^>]*id=["\']__UNIVERSAL_DATA_FOR_REHYDRATION__["\'][^>]*>(.*?)</script>',
                re.S | re.I)),
    ("__NEXT_DATA__",
     re.compile(r'<script[^>]*id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
                re.S | re.I)),
    # Douyin: #RENDER_DATA (thường URL-encoded), __MODERN_ROUTER_DATA__.
    ("RENDER_DATA",
     re.compile(r'<script[^>]*id=["\']RENDER_DATA["\'][^>]*>(.*?)</script>',
                re.S | re.I)),
    ("__MODERN_ROUTER_DATA__",
     re.compile(r'<script[^>]*id=["\']__MODERN_ROUTER_DATA__["\'][^>]*>(.*?)</script>',
                re.S | re.I)),
    # Fallback: window.SIGI_STATE = {...};
    ("window.SIGI_STATE",
     re.compile(r'window\.SIGI_STATE\s*=\s*(\{.*?\});?\s*</script>', re.S)),
]

# Nguồn nào duyệt BFS sâu bao nhiêu (deep-dive B §9: MODERN_ROUTER_DATA
# sâu tối đa 14; các nguồn còn lại giữ giới hạn cũ 12 như platform-adapters).
MAX_DEPTH_DEFAULT = 12
MAX_DEPTH_MODERN_ROUTER = 14
MAX_NODES = 20000


def _looks_like_aweme(d):
    if not isinstance(d, dict):
        return False
    vid = d.get("id") or d.get("aweme_id")
    return bool(vid and (d.get("desc") is not None
                         or d.get("statistics") is not None
                         or d.get("statisticsV2") is not None
                         or d.get("video") is not None))


def _walk(obj, found, depth=0, max_depth=MAX_DEPTH_DEFAULT):
    if depth > max_depth or len(found) > 5000:
        return
    if isinstance(obj, dict):
        if _looks_like_aweme(obj):
            found.append(obj)
            return
        # ItemModule: {videoId: aweme, ...}
        for v in obj.values():
            _walk(v, found, depth + 1, max_depth)
    elif isinstance(obj, list):
        for v in obj:
            _walk(v, found, depth + 1, max_depth)


def _parse_blob_text(text):
    """Parse 1 đoạn text script -> dict/list hoặc None.

    Douyin #RENDER_DATA thường là JSON đã URL-encode nên thử json.loads
    thẳng, rồi unquote rồi loads lại.
    """
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    try:
        return json.loads(unquote(text))
    except json.JSONDecodeError:
        return None


def extract_json_blobs(html):
    """Trả về list các dict JSON tìm được trong các script state."""
    blobs = []
    for _src, pat in SCRIPT_PATTERNS:
        for m in pat.finditer(html):
            blob = _parse_blob_text(m.group(1))
            if blob is not None:
                blobs.append(blob)
    return blobs


def extract_json_blobs_by_source(html):
    """Như extract_json_blobs nhưng trả về list (source, blob).

    source là id của script ('SIGI_STATE', 'RENDER_DATA',
    '__MODERN_ROUTER_DATA__', ...) hoặc 'window.SIGI_STATE'.
    """
    out = []
    for src, pat in SCRIPT_PATTERNS:
        for m in pat.finditer(html):
            blob = _parse_blob_text(m.group(1))
            if blob is not None:
                out.append((src, blob))
    return out


def extract_awemes(html):
    """Trả về list dict aweme thô tìm được trong HTML.

    __MODERN_ROUTER_DATA__ duyệt BFS sâu tối đa 14 (deep-dive B §9),
    các nguồn khác sâu tối đa 12. Hỗ trợ cả aweme Douyin (aweme_id).
    """
    found, seen = [], set()
    for src, blob in extract_json_blobs_by_source(html):
        max_depth = (MAX_DEPTH_MODERN_ROUTER
                     if src == "__MODERN_ROUTER_DATA__"
                     else MAX_DEPTH_DEFAULT)
        _walk(blob, found, 0, max_depth)
    out = []
    for a in found:
        vid = str(a.get("id") or a.get("aweme_id") or "")
        if vid and vid not in seen:
            seen.add(vid)
            out.append(a)
    return out


def parse_html_file(path):
    with open(path, encoding="utf-8", errors="ignore") as f:
        html = f.read()
    return parse_html(html)


def parse_html(html):
    """Trả về list video đã chuẩn hóa từ HTML (TikTok hoặc Douyin)."""
    return normalize_many(extract_awemes(html))
