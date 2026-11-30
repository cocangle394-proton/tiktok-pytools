"""Provider bên thứ ba (tùy chọn, KHÔNG phải nguồn chính).

Nguồn chính của tool là HTML người dùng tự lưu / file JSON-CSV export.
TikWM / TikMate / tikvid hay bị Cloudflare chặn từ VM nên mọi lỗi đều được
trả về rõ ràng (ProviderError / ProviderBlocked) thay vì crash, và caller
phải xử lý gracefully. Không gọi API TikTok có auth/signature.
"""
from __future__ import annotations

import time

import requests

TIKWM_API = "https://www.tikwm.com/api/"
TIKMATE_LOOKUP = "https://api.tikmate.app/api/lookup"
TIKMATE_DOWNLOAD = "https://tikmate.app/download"
TIKVID_SEARCH = "https://tikvid.io/api/ajaxSearch"
TIKDOWNLOADER_SEARCH = "https://tikdownloader.io/api/ajaxSearch"


class ProviderError(Exception):
    """Provider trả lỗi / dữ liệu không dùng được / bị chặn."""


class ProviderBlocked(ProviderError):
    """Nhóm dịch vụ đang bị khóa cooldown sau khi bị chặn."""


class CooldownRegistry:
    """Khóa một nhóm dịch vụ sau khi bị 401/403/429.

    Mặc định khóa 1 giờ. ``first_fast_seconds`` là ngưỡng: lần chặn đầu
    tiên trong một phiên cũng được ghi nhận ngay (không đợi đủ 1.5s mới
    khóa — 1.5s là thời gian tối thiểu giữa 2 lần thử lại cùng provider).
    """
    def __init__(self, block_seconds=3600, min_retry_interval=1.5):
        self.block_seconds = block_seconds
        self.min_retry_interval = min_retry_interval
        self._blocked_until = {}
        self._last_attempt = {}

    def is_blocked(self, provider):
        return time.monotonic() < self._blocked_until.get(provider, 0)

    def blocked_until_in(self, provider):
        return max(0.0, self._blocked_until.get(provider, 0) - time.monotonic())

    def check(self, provider):
        if self.is_blocked(provider):
            raise ProviderBlocked(
                f"{provider} đang bị khóa cooldown, thử lại sau "
                f"{int(self.blocked_until_in(provider))}s")

    def record_denial(self, provider, retry_after=None):
        wait = self.block_seconds
        if retry_after:
            try:
                wait = max(wait, float(retry_after))
            except (TypeError, ValueError):
                pass
        self._blocked_until[provider] = time.monotonic() + wait

    def record_attempt(self, provider):
        self._last_attempt[provider] = time.monotonic()

    def wait_if_needed(self, provider):
        last = self._last_attempt.get(provider)
        if last:
            gap = time.monotonic() - last
            if gap < self.min_retry_interval:
                time.sleep(self.min_retry_interval - gap)


def _session(session=None):
    return session or requests.Session()


def _pick_first(data, *keys):
    for k in keys:
        v = data.get(k)
        if isinstance(v, str) and v:
            return v
        if isinstance(v, dict):
            for sub in ("url", "urlList", "play"):
                if v.get(sub):
                    val = v[sub]
                    return val[0] if isinstance(val, list) and val else val
    return ""


def parse_tikwm_response(payload):
    """Parse JSON TikWM -> dict chuẩn. Chấp nhận nhiều tên field link."""
    if not isinstance(payload, dict):
        raise ProviderError("TikWM trả về dữ liệu không phải JSON object")
    data = payload.get("data") or {}
    if payload.get("code") not in (None, 0) and not data:
        raise ProviderError(f"TikWM lỗi: {payload.get('msg') or payload}")
    video_url = _pick_first(data, "play", "play_url", "playAddr", "address",
                            "wmplay", "url")
    hd_url = _pick_first(data, "hdplay", "hd_play", "hdUrl")
    return {
        "provider": "tikwm",
        "video_url": video_url,
        "hd_url": hd_url,
        "music_url": _pick_first(data, "music", "music_url"),
        "cover": _pick_first(data, "cover", "cover_url", "origin_cover"),
        "title": data.get("title") or "",
        "author": (data.get("author") or {}).get("unique_id", "")
                  if isinstance(data.get("author"), dict) else "",
        "video_id": str(data.get("id") or ""),
    }


def tikwm_resolve(url, session=None, cooldown=None):
    cooldown = cooldown or CooldownRegistry()
    cooldown.check("tikwm")
    cooldown.wait_if_needed("tikwm")
    cooldown.record_attempt("tikwm")
    try:
        resp = _session(session).get(TIKWM_API, params={"url": url}, timeout=20,
                                     headers={"User-Agent": "Mozilla/5.0"})
    except requests.RequestException as e:
        raise ProviderError(f"TikWM không kết nối được: {e}")
    if resp.status_code in (401, 403, 429):
        cooldown.record_denial("tikwm",
                               resp.headers.get("Retry-After"))
        raise ProviderError(f"TikWM bị chặn (HTTP {resp.status_code}), "
                            "đã khóa cooldown 1 giờ")
    if resp.status_code != 200:
        raise ProviderError(f"TikWM HTTP {resp.status_code}")
    try:
        result = parse_tikwm_response(resp.json())
    except ValueError as e:
        raise ProviderError(f"TikWM trả JSON không đọc được: {e}")
    if not result["video_url"]:
        raise ProviderError("TikWM không trả link video cho URL này")
    return result


def parse_tikmate_response(payload, video_id):
    """Parse JSON TikMate lookup -> link download.

    TikMate đổi video ID lấy token rồi ghép link
    <base>/download/<token>/<id>.mp4 (bản thường) và .../download/<token>/<id>_hd.mp4.
    """
    if not isinstance(payload, dict):
        raise ProviderError("TikMate trả về dữ liệu không phải JSON object")
    data = payload.get("data") or payload
    token = data.get("token") or data.get("download_token") or data.get("id_token") or ""
    if not token:
        # Một số bản trả thẳng link.
        url = _pick_first(data, "url", "download_url", "play")
        if url:
            return {"provider": "tikmate", "video_url": url, "hd_url": "",
                    "token": "", "video_id": str(video_id)}
        raise ProviderError("TikMate không trả token download cho video này")
    base = (data.get("base") or TIKMATE_DOWNLOAD).rstrip("/")
    return {
        "provider": "tikmate",
        "token": token,
        "video_id": str(video_id),
        "video_url": f"{base}/{token}/{video_id}.mp4",
        "hd_url": f"{base}/{token}/{video_id}_hd.mp4",
    }


def tikmate_resolve(video_id, session=None, cooldown=None):
    cooldown = cooldown or CooldownRegistry()
    cooldown.check("tikmate")
    cooldown.wait_if_needed("tikmate")
    cooldown.record_attempt("tikmate")
    try:
        resp = _session(session).get(TIKMATE_LOOKUP, params={"id": video_id},
                                     timeout=20,
                                     headers={"User-Agent": "Mozilla/5.0"})
    except requests.RequestException as e:
        raise ProviderError(f"TikMate không kết nối được: {e}")
    if resp.status_code in (401, 403, 429):
        cooldown.record_denial("tikmate", resp.headers.get("Retry-After"))
        raise ProviderError(f"TikMate bị chặn (HTTP {resp.status_code}), "
                            "đã khóa cooldown 1 giờ")
    if resp.status_code != 200:
        raise ProviderError(f"TikMate HTTP {resp.status_code}")
    try:
        return parse_tikmate_response(resp.json(), video_id)
    except ValueError as e:
        raise ProviderError(f"TikMate trả JSON không đọc được: {e}")


def parse_ajax_search_response(payload):
    """Parse kết quả /api/ajaxSearch của tikvid/tikdownloader (best-effort)."""
    if isinstance(payload, dict):
        links = payload.get("links") or payload.get("data") or {}
        if isinstance(links, dict):
            return {
                "video_url": _pick_first(links, "url", "download", "play", "no_watermark"),
                "hd_url": _pick_first(links, "hd", "hd_url"),
                "raw": payload,
            }
        return {"video_url": "", "hd_url": "", "raw": payload}
    return {"video_url": "", "hd_url": "", "raw": payload}


def ajax_search_resolve(url, base=TIKVID_SEARCH, session=None, cooldown=None,
                        provider="tikvid"):
    cooldown = cooldown or CooldownRegistry()
    cooldown.check(provider)
    cooldown.wait_if_needed(provider)
    cooldown.record_attempt(provider)
    try:
        resp = _session(session).post(base, data={"q": url}, timeout=20,
                                      headers={"User-Agent": "Mozilla/5.0"})
    except requests.RequestException as e:
        raise ProviderError(f"{provider} không kết nối được: {e}")
    if resp.status_code in (401, 403, 429):
        cooldown.record_denial(provider, resp.headers.get("Retry-After"))
        raise ProviderError(f"{provider} bị chặn (HTTP {resp.status_code})")
    if resp.status_code != 200:
        raise ProviderError(f"{provider} HTTP {resp.status_code}")
    try:
        result = parse_ajax_search_response(resp.json())
    except ValueError as e:
        raise ProviderError(f"{provider} trả JSON không đọc được: {e}")
    result["provider"] = provider
    if not result["video_url"]:
        raise ProviderError(f"{provider} không trả link video cho URL này")
    return result
