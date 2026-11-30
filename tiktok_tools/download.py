"""Download — 3 tầng nguồn, tải cứng, KHÔNG gỡ watermark.

Tầng 1: CDN TikTok trực tiếp (play URL) với Referer https://www.tiktok.com/.
Tầng 2: provider bên thứ ba — tikwm (nhiều tên field), tikmate (token ->
.../download/<token>/<id>.mp4, bản thường/HD), tikvid/tikdownloader qua
/api/ajaxSearch.
Tầng 3: fallback + backoff: provider trả 401/403/429 thì khóa nhóm dịch
vụ đó 1 giờ (CooldownRegistry), lần chặn đầu ngưỡng nhanh 1.5s giữa 2 lần thử.

Tải cứng: HEAD kiểm tra Content-Length/Last-Modified trước, tải Range +
stream ghi file trực tiếp (KHÔNG base64 16MB qua message như extension),
validator Last-Modified (nguồn đổi giữa chừng -> source-changed),
credentials omit (không gửi cookie), redirect -> lỗi, Cache-Control: no-store,
URL phải HTTPS và trong allowlist.
Tên file sanitize: cắt khoảng trắng/dấu chấm cuối, chặn tên hệ thống Windows
(con/prn/aux/nul/com1-9/lpt1-9), mặc định video.mp4 / video.mp3.
Subtitle VTT/SRT, ảnh JPEG/PNG/WebP.
"""
from __future__ import annotations

import os
import re

import requests

from .providers import (CooldownRegistry, ProviderError, ajax_search_resolve,
                        tikmate_resolve, tikwm_resolve)

REFERER = "https://www.tiktok.com/"
ALLOWED_SUFFIXES = (
    "tiktokcdn.com", "tiktokcdn-us.com", "tiktokcdn-eu.com", "tiktokv.com",
    "muscdn.com", "tikcdn.io", "byteoversea.com", "ibytedtos.com",
    "tikwm.com", "tikmate.app", "api.tikmate.app", "tikvid.io",
    "tikdownloader.io", "douyinvod.com", "zjcdn.com", "douyinpic.com",
    "byteimg.com", "pstatp.com", "amemv.com", "tiktok.com",
)
WINDOWS_RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}
CHUNK = 1024 * 1024


class DownloadError(Exception):
    pass


def validate_url(url):
    """URL phải HTTPS và host trong allowlist."""
    from urllib.parse import urlparse
    u = urlparse(url or "")
    if u.scheme != "https":
        raise DownloadError(f"URL phải HTTPS: {url}")
    host = (u.hostname or "").lower()
    if not any(host == s or host.endswith("." + s) for s in ALLOWED_SUFFIXES):
        raise DownloadError(f"Host không nằm trong allowlist: {host}")
    return True


def sanitize_filename(name, default="video.mp4"):
    """Cắt khoảng trắng/dấu chấm cuối, chặn tên Windows, giữ extension."""
    base = re.sub(r'[\\/:*?"<>|]', "_", (name or "").strip())
    base = base.strip(" .")
    if not base:
        return default
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    stem = stem.strip(" .")
    if stem.lower() in WINDOWS_RESERVED:
        stem = "_" + stem
    out = stem + ("." + ext if ext else "")
    out = out[:200] if len(out) > 200 else out
    return out or default


def default_filename(kind="video"):
    return {"video": "video.mp4", "audio": "video.mp3",
            "image": "image.jpg", "subtitle": "subtitle.vtt"}.get(kind, "video.mp4")


def head_info(session, url):
    resp = session.head(url, timeout=20, allow_redirects=False,
                        headers={"Referer": REFERER, "Cache-Control": "no-store"})
    if resp.status_code in (301, 302, 303, 307, 308):
        raise DownloadError(f"Redirect không được phép (HTTP {resp.status_code}): {url}")
    if resp.status_code in (401, 403, 429):
        raise DownloadError(f"Server từ chối (HTTP {resp.status_code}): {url}")
    resp.raise_for_status()
    return {
        "content_length": int(resp.headers.get("Content-Length") or 0),
        "last_modified": resp.headers.get("Last-Modified") or "",
        "content_type": resp.headers.get("Content-Type") or "",
    }


def download_file(url, dest, session=None, cooldown=None, kind="video",
                  _head_info=None):
    """Tải stream ghi file trực tiếp. Trả về dict thông tin file."""
    validate_url(url)
    session = session or requests.Session()
    dest = os.path.join(dest, sanitize_filename(os.path.basename(dest), default_filename(kind))) \
        if os.path.isdir(dest) else dest
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    headers = {"Referer": REFERER, "Cache-Control": "no-store"}
    info = _head_info or head_info(session, url)
    total = info.get("content_length") or 0
    existing = os.path.getsize(dest) if os.path.exists(dest) else 0
    req_headers = dict(headers)
    mode = "wb"
    if total and 0 < existing < total:
        req_headers["Range"] = f"bytes={existing}-"
        mode = "ab"
    resp = session.get(url, headers=req_headers, timeout=60, stream=True,
                       allow_redirects=False)
    if resp.status_code in (301, 302, 303, 307, 308):
        raise DownloadError(f"Redirect không được phép (HTTP {resp.status_code})")
    if resp.status_code in (401, 403, 429):
        retry_after = resp.headers.get("Retry-After")
        wait = 60
        if retry_after and retry_after.isdigit():
            wait = max(60, int(retry_after))
        if cooldown:
            cooldown.record_denial("cdn", wait)
        raise DownloadError(f"Server từ chối (HTTP {resp.status_code}), "
                            f"cooldown tối thiểu {wait}s")
    if resp.status_code == 416:
        raise DownloadError("Range không hợp lệ (file đích có thể đã đủ)")
    resp.raise_for_status()
    lm = resp.headers.get("Last-Modified") or ""
    if info.get("last_modified") and lm and lm != info["last_modified"]:
        raise DownloadError("source-changed: Last-Modified đổi giữa chừng, "
                            "dừng tải để tránh file hỏng")
    written = existing if mode == "ab" else 0
    with open(dest, mode) as f:
        for chunk in resp.iter_content(chunk_size=CHUNK):
            if chunk:
                f.write(chunk)
                written += len(chunk)
    if total and written != total and resp.status_code != 206:
        raise DownloadError(f"Tải thiếu: {written}/{total} byte")
    return {"path": dest, "bytes": written, "total": total,
            "last_modified": lm or info.get("last_modified", "")}


def resolve_video_url(url_or_id, session=None, cooldown=None):
    """3 tầng: play URL trực tiếp -> tikwm -> tikmate -> tikvid.
    Trả về (video_url, hd_url, provider). Lỗi provider nào thì thử tầng sau,
    nhưng nếu provider bị cooldown thì bỏ qua luôn tầng đó."""
    cooldown = cooldown or CooldownRegistry()
    session = session or requests.Session()
    if url_or_id.startswith("https://"):
        try:
            validate_url(url_or_id)
            return url_or_id, "", "direct"
        except DownloadError:
            pass
        errors = []
        for fn, name in ((lambda: tikwm_resolve(url_or_id, session, cooldown), "tikwm"),
                         (lambda: tikmate_resolve(_video_id_from_url(url_or_id), session, cooldown), "tikmate")):
            try:
                r = fn()
                return r["video_url"], r.get("hd_url", ""), name
            except Exception as e:
                errors.append(f"{name}: {e}")
        try:
            r = ajax_search_resolve(url_or_id, session=session, cooldown=cooldown)
            return r["video_url"], r.get("hd_url", ""), "tikvid"
        except Exception as e:
            errors.append(f"tikvid: {e}")
        raise ProviderError("Không resolve được link video: " + "; ".join(errors))
    # Chỉ có video ID -> tikmate
    r = tikmate_resolve(url_or_id, session, cooldown)
    return r["video_url"], r.get("hd_url", ""), "tikmate"


def _video_id_from_url(url):
    m = re.search(r"/video/(\d+)", url or "")
    return m.group(1) if m else url


def download_many(items, outdir, session=None, cooldown=None):
    """Tải hàng loạt, stream từng file. items: [{url, filename, kind}].
    Trả về list kết quả (ok/error từng file, không dừng cả loạt vì 1 lỗi)."""
    os.makedirs(outdir, exist_ok=True)
    results = []
    for it in items or []:
        dest = os.path.join(outdir, sanitize_filename(
            it.get("filename") or default_filename(it.get("kind", "video"))))
        try:
            r = download_file(it["url"], dest, session=session,
                              cooldown=cooldown, kind=it.get("kind", "video"))
            results.append({"ok": True, **r})
        except Exception as e:
            results.append({"ok": False, "path": dest, "error": str(e)})
    return results


def subtitle_extension(fmt):
    fmt = (fmt or "").lower()
    if "srt" in fmt:
        return ".srt"
    return ".vtt"


def image_extension(content_type):
    return {"image/png": ".png", "image/webp": ".webp"}.get(
        (content_type or "").lower().split(";")[0], ".jpg")
