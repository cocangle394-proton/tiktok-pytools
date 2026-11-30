"""Download — 3 tầng nguồn, tải cứng, KHÔNG gỡ watermark.

Tầng 1: CDN TikTok trực tiếp (play URL) với Referer https://www.tiktok.com/.
Tầng 2: provider bên thứ ba — tikwm (nhiều tên field), tikmate (token ->
.../download/<token>/<id>.mp4, bản thường/HD), tikvid/tikdownloader qua
/api/ajaxSearch.
Tầng 3: fallback + backoff: provider trả 401/403/429 thì khóa nhóm dịch
vụ đó 1 giờ (CooldownRegistry), lần chặn đầu ngưỡng nhanh 1.5s giữa 2 lần thử.

Tải cứng (theo ý tưởng probe/validator của extension, code viết từ đầu):
- probe(): HEAD rồi GET Range bytes=0-0, ĐÒI 206 Partial Content + header
  Content-Range "bytes 0-0/<total>" + đúng 1 byte body. Server trả 200 thì
  coi là không hỗ trợ range (vẫn tải 1 luồng, ghi chú trong plan).
- Validator: ETag (ưu tiên) rồi Last-Modified; lưu từ HEAD, kiểm tra lại
  sau khi tải xong — đổi giữa chừng -> lỗi source-changed.
- Resume: file đích đã có 1 phần + server hỗ trợ range -> tải tiếp
  Range bytes=N-; server trả 200 thay vì 206 thì tải lại từ đầu.
- Stall: 30s (mặc định, config được qua stall_timeout) không nhận thêm
  byte nào -> dừng, lỗi stalled.
- credentials omit (không gửi cookie), redirect -> lỗi, Cache-Control: no-store,
  URL phải HTTPS và trong allowlist.
Tên file sanitize: cắt khoảng trắng/dấu chấm cuối, chặn tên hệ thống Windows
(con/prn/aux/nul/com1-9/lpt1-9), cap 180 ký tự (giữ extension),
mặc định video.mp4 / video.mp3.
Audio -> MP3: to_mp3() dùng ffmpeg (192k/44.1k/stereo); chưa có ffmpeg thì
báo lỗi rõ ràng, KHÔNG tự cài ffmpeg.
Subtitle VTT/SRT, ảnh JPEG/PNG/WebP.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time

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
STALL_TIMEOUT = 30  # giây không nhận thêm byte nào thì coi là stall
FILENAME_MAX = 180  # tổng dài tối đa của tên file, giữ extension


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
    """Cắt khoảng trắng/dấu chấm cuối, chặn tên Windows, cap 180 ký tự.

    Cắt ở phần stem để giữ nguyên extension.
    """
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
    if len(out) > FILENAME_MAX:
        # Cắt stem, giữ nguyên extension (kể cả dấu chấm).
        keep_ext = ("." + ext) if ext else ""
        stem = stem[:max(0, FILENAME_MAX - len(keep_ext))]
        out = stem + keep_ext
    return out or default


def default_filename(kind="video"):
    return {"video": "video.mp4", "audio": "video.mp3",
            "image": "image.jpg", "subtitle": "subtitle.vtt"}.get(kind, "video.mp4")


def head_info(session, url):
    """HEAD: trả Content-Length / ETag / Last-Modified / Content-Type.

    Server trả 405/501 cho HEAD thì trả dict rỗng (bỏ qua HEAD, caller
    tự probe bằng GET Range).
    """
    resp = session.head(url, timeout=20, allow_redirects=False,
                        headers={"Referer": REFERER, "Cache-Control": "no-store"})
    if resp.status_code in (405, 501):
        return {"content_length": 0, "etag": "", "last_modified": "",
                "content_type": "", "head_skipped": True}
    if resp.status_code in (301, 302, 303, 307, 308):
        raise DownloadError(f"Redirect không được phép (HTTP {resp.status_code}): {url}")
    if resp.status_code in (401, 403, 429):
        raise DownloadError(f"Server từ chối (HTTP {resp.status_code}): {url}")
    resp.raise_for_status()
    return {
        "content_length": int(resp.headers.get("Content-Length") or 0),
        "etag": resp.headers.get("ETag") or "",
        "last_modified": resp.headers.get("Last-Modified") or "",
        "content_type": resp.headers.get("Content-Type") or "",
    }


def _parse_content_range(value):
    """'bytes 0-0/12345' -> (0, 0, 12345); sai định dạng -> None."""
    m = re.match(r"bytes (\d+)-(\d+)/(\d+|\*)", (value or "").strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), m.group(3)


def probe(url, session=None):
    """Thăm dò nguồn trước khi tải thật; trả về plan đã xác thực.

    HEAD (bỏ qua nếu 405/501), rồi GET Range bytes=0-0 và ĐÒI 206 +
    Content-Range "bytes 0-0/<total>" + đúng 1 byte body. Server trả 200
    thì range_supported=False (vẫn tải được 1 luồng, ghi chú trong plan).
    Trả dict: {range_supported, total_bytes, etag, last_modified,
    content_type, note}.
    """
    validate_url(url)
    session = session or requests.Session()
    headers = {"Referer": REFERER, "Cache-Control": "no-store"}
    info = head_info(session, url)
    total = info.get("content_length") or 0
    etag = info.get("etag") or ""
    last_modified = info.get("last_modified") or ""
    probe_headers = dict(headers)
    probe_headers["Range"] = "bytes=0-0"
    try:
        resp = session.get(url, headers=probe_headers, timeout=20, stream=True,
                           allow_redirects=False)
    except requests.RequestException as e:
        raise DownloadError(f"Probe thất bại (network): {e}")
    try:
        if resp.status_code in (301, 302, 303, 307, 308):
            raise DownloadError(f"Redirect không được phép (HTTP {resp.status_code}): {url}")
        if resp.status_code in (401, 403, 429):
            raise DownloadError(f"Server từ chối (HTTP {resp.status_code}): {url}")
        if resp.status_code == 200:
            # Không hỗ trợ range: chỉ đọc 1 byte rồi đóng, không tải cả file.
            try:
                next(resp.iter_content(1), None)
            except requests.RequestException:
                pass
            return {"range_supported": False,
                    "total_bytes": total or int(resp.headers.get("Content-Length") or 0),
                    "etag": etag or resp.headers.get("ETag") or "",
                    "last_modified": last_modified or resp.headers.get("Last-Modified") or "",
                    "content_type": resp.headers.get("Content-Type") or info.get("content_type", ""),
                    "note": "server trả 200 cho Range probe, không hỗ trợ range — tải 1 luồng"}
        if resp.status_code != 206:
            resp.raise_for_status()
            raise DownloadError(f"Probe Range thất bại (HTTP {resp.status_code})")
        cr = _parse_content_range(resp.headers.get("Content-Range"))
        if not cr or cr[0] != 0 or cr[1] != 0:
            raise DownloadError("range-invalid: Content-Range của probe không phải bytes 0-0")
        body = b""
        try:
            for chunk in resp.iter_content(1):
                body += chunk
                break
        except requests.RequestException as e:
            raise DownloadError(f"Probe thất bại khi đọc body: {e}")
        if len(body) != 1:
            raise DownloadError("range-invalid: probe Range phải trả đúng 1 byte")
        if cr[2] != "*":
            total = int(cr[2])
        return {"range_supported": True, "total_bytes": total,
                "etag": etag or resp.headers.get("ETag") or "",
                "last_modified": last_modified or resp.headers.get("Last-Modified") or "",
                "content_type": resp.headers.get("Content-Type") or info.get("content_type", ""),
                "note": ""}
    finally:
        try:
            resp.close()
        except Exception:
            pass


# Alias: tên gọi theo luồng inspect -> transfer của extension.
inspect = probe


def _check_validator_changed(info, resp_headers, label=""):
    """So ETag (ưu tiên) / Last-Modified của response với info lúc HEAD.

    Đổi giữa chừng -> DownloadError source-changed.
    """
    for key, header in (("etag", "ETag"), ("last_modified", "Last-Modified")):
        old = info.get(key) or ""
        new = resp_headers.get(header) or ""
        if old and new and old != new:
            raise DownloadError(f"source-changed: {header} đổi giữa chừng "
                                f"({label}): {old!r} -> {new!r}, dừng tải để tránh file hỏng")


def download_file(url, dest, session=None, cooldown=None, kind="video",
                  _head_info=None, stall_timeout=STALL_TIMEOUT):
    """Tải stream ghi file trực tiếp. Trả về dict thông tin file.

    stall_timeout: số giây không nhận thêm byte nào thì dừng, lỗi stalled
    (mặc định 30s). Resume: chỉ khi probe xác nhận server hỗ trợ range.
    """
    validate_url(url)
    session = session or requests.Session()
    dest = os.path.join(dest, sanitize_filename(os.path.basename(dest), default_filename(kind))) \
        if os.path.isdir(dest) else dest
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    headers = {"Referer": REFERER, "Cache-Control": "no-store"}
    if _head_info is not None:
        info = dict(_head_info)
        plan = {"range_supported": info.get("range_supported", True),
                "total_bytes": info.get("content_length") or 0,
                "etag": info.get("etag") or "",
                "last_modified": info.get("last_modified") or ""}
    else:
        plan = probe(url, session=session)
        info = {"content_length": plan["total_bytes"], "etag": plan["etag"],
                "last_modified": plan["last_modified"]}
    total = plan.get("total_bytes") or 0
    range_supported = bool(plan.get("range_supported"))
    existing = os.path.getsize(dest) if os.path.exists(dest) else 0
    if total and existing >= total:
        return {"path": dest, "bytes": existing, "total": total,
                "last_modified": info.get("last_modified", ""),
                "etag": info.get("etag", ""), "range_supported": range_supported,
                "resumed": False, "note": "file đích đã đủ, không tải lại"}
    req_headers = dict(headers)
    mode = "wb"
    resumed = False
    if range_supported and total and 0 < existing < total:
        req_headers["Range"] = f"bytes={existing}-"
        mode = "ab"
        resumed = True
    try:
        resp = session.get(url, headers=req_headers, timeout=stall_timeout,
                           stream=True, allow_redirects=False)
    except requests.RequestException as e:
        raise DownloadError(f"Tải thất bại (network): {e}")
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
    if resumed and resp.status_code == 200:
        # Server bỏ qua Range: tải lại từ đầu thay vì nối sai.
        mode = "wb"
        resumed = False
        existing = 0
    elif resumed and resp.status_code == 206:
        cr = _parse_content_range(resp.headers.get("Content-Range"))
        if not cr or cr[0] != existing:
            raise DownloadError("range-invalid: Content-Range không khớp "
                                f"byte đã có ({existing})")
        if cr[2] != "*" and int(cr[2]) != total:
            raise DownloadError("source-changed: tổng dung lượng đổi giữa chừng")
    resp.raise_for_status()
    _check_validator_changed(info, resp.headers, label="GET")
    written = existing if mode == "ab" else 0
    last_byte_at = time.monotonic()
    try:
        with open(dest, mode) as f:
            for chunk in resp.iter_content(chunk_size=CHUNK):
                now = time.monotonic()
                if now - last_byte_at > stall_timeout:
                    raise DownloadError(
                        f"stalled: {stall_timeout}s không nhận thêm byte nào, dừng tải")
                if chunk:
                    f.write(chunk)
                    written += len(chunk)
                    last_byte_at = time.monotonic()
    except requests.RequestException as e:
        raise DownloadError(f"stalled/network khi đang tải: {e}")
    if time.monotonic() - last_byte_at > stall_timeout:
        raise DownloadError(f"stalled: {stall_timeout}s không nhận thêm byte nào, dừng tải")
    if total and written != total:
        raise DownloadError(f"Tải thiếu: {written}/{total} byte")
    # Kiểm tra lại validator sau khi tải xong: nguồn đổi giữa chừng -> lỗi.
    if _head_info is None:
        try:
            after = head_info(session, url)
        except DownloadError as e:
            if "405" in str(e) or "501" in str(e):
                after = None
            else:
                raise
        except requests.RequestException:
            after = None
        if after and not after.get("head_skipped"):
            _check_validator_changed(info, {"ETag": after.get("etag", ""),
                                            "Last-Modified": after.get("last_modified", "")},
                                     label="sau khi tải")
    return {"path": dest, "bytes": written, "total": total,
            "last_modified": resp.headers.get("Last-Modified") or info.get("last_modified", ""),
            "etag": resp.headers.get("ETag") or info.get("etag", ""),
            "range_supported": range_supported, "resumed": resumed}


def to_mp3(input_path, output_path, bitrate="192k", sample_rate=44100, channels=2):
    """Chuyển audio sang MP3 bằng ffmpeg: 192k / 44.1kHz / stereo (mặc định).

    Chuẩn tương đương Mediabunny của extension (192 kbps, 44.1 kHz, stereo,
    chỉ lấy audio track, bỏ video). Chưa có ffmpeg thì raise DownloadError
    rõ ràng "chưa có ffmpeg" — KHÔNG tự cài ffmpeg.
    Trả về đường dẫn file MP3.
    """
    if not input_path or not os.path.exists(input_path):
        raise DownloadError(f"Không tìm thấy file nguồn: {input_path}")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise DownloadError("chưa có ffmpeg — cần cài ffmpeg để chuyển sang MP3 "
                            "(vd. apt install ffmpeg), tool không tự cài")
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    cmd = [ffmpeg, "-y", "-v", "error", "-i", input_path, "-vn",
           "-codec:a", "libmp3lame", "-b:a", bitrate,
           "-ar", str(sample_rate), "-ac", str(channels), output_path]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    if proc.returncode != 0:
        err = (proc.stderr or "").strip()[-500:]
        raise DownloadError(f"ffmpeg chuyển MP3 thất bại (exit {proc.returncode}): {err}")
    if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
        raise DownloadError("ffmpeg chạy xong nhưng không tạo được file MP3")
    return output_path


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
