"""Đọc HTML TikTok do người dùng tự lưu từ trình duyệt.

TikTok web hiện tại trả về CSR shell: fetch bằng requests thường KHÔNG có
SIGI_STATE. Vì vậy tool chỉ đọc file HTML đã lưu (Save page / View source),
trích SIGI_STATE / __UNIVERSAL_DATA_FOR_REHYDRATION__ / __NEXT_DATA__.
Không gọi API TikTok, không cần auth/signature.
"""
from __future__ import annotations

import json
import re

from .normalize import normalize_many

SCRIPT_PATTERNS = [
    re.compile(r'<script[^>]*id=["\']SIGI_STATE["\'][^>]*>(.*?)</script>',
               re.S | re.I),
    re.compile(r'<script[^>]*id=["\']__UNIVERSAL_DATA_FOR_REHYDRATION__["\'][^>]*>(.*?)</script>',
               re.S | re.I),
    re.compile(r'<script[^>]*id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
               re.S | re.I),
    # Fallback: window.SIGI_STATE = {...};
    re.compile(r'window\.SIGI_STATE\s*=\s*(\{.*?\});?\s*</script>', re.S),
]


def _looks_like_aweme(d):
    if not isinstance(d, dict):
        return False
    return bool(d.get("id") and (d.get("desc") is not None or d.get("statistics") is not None
                                 or d.get("video") is not None))


def _walk(obj, found, depth=0):
    if depth > 12 or len(found) > 5000:
        return
    if isinstance(obj, dict):
        if _looks_like_aweme(obj):
            found.append(obj)
            return
        # ItemModule: {videoId: aweme, ...}
        for v in obj.values():
            _walk(v, found, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            _walk(v, found, depth + 1)


def extract_json_blobs(html):
    """Trả về list các dict JSON tìm được trong các script state."""
    blobs = []
    for pat in SCRIPT_PATTERNS:
        for m in pat.finditer(html):
            text = m.group(1).strip()
            if not text:
                continue
            try:
                blobs.append(json.loads(text))
            except json.JSONDecodeError:
                continue
    return blobs


def extract_awemes(html):
    """Trả về list dict aweme thô tìm được trong HTML."""
    found, seen = [], set()
    for blob in extract_json_blobs(html):
        _walk(blob, found)
    out = []
    for a in found:
        vid = str(a.get("id") or "")
        if vid and vid not in seen:
            seen.add(vid)
            out.append(a)
    return out


def parse_html_file(path):
    with open(path, encoding="utf-8", errors="ignore") as f:
        html = f.read()
    return parse_html(html)


def parse_html(html):
    """Trả về list video đã chuẩn hóa từ HTML."""
    return normalize_many(extract_awemes(html))
