"""Helper riêng cho Douyin — code viết từ đầu, local-only.

Douyin khác TikTok ở (deep-dive E §22, A §8):
- domain douyin.com / iesdouyin.com; video /video/<id> hoặc /note/<id>,
  fallback param modal_id; profile /user/<sec_uid>; nhạc /music/<id>
  (TikTok là /music/sound-<id>);
- field snake_case: aweme_id, statistics.play_count/digg_count/...,
  author.unique_id/sec_uid/short_id, music_info.id_str, duration ms.

Việc chuẩn hóa aweme Douyin nằm ở normalize.normalize_aweme (tự nhận
diện platform), việc đọc #RENDER_DATA / __MODERN_ROUTER_DATA__ nằm ở
parse_html. File này chỉ giữ các helper thuần về URL/nhận diện Douyin.
Không gọi API Douyin, không cần auth.
"""
from __future__ import annotations

import re

DOUYIN_VIDEO_ID_RE = re.compile(r"\d{8,25}")
_MUSIC_RE = re.compile(r"/music/(?:sound-)?(\d{8,25})")
_VIDEO_RE = re.compile(r"/(?:video|note)/(\d{8,25})")


def is_douyin_url(url):
    """True nếu URL thuộc douyin.com / iesdouyin.com."""
    if not isinstance(url, str):
        return False
    host = url.lower().split("://", 1)[-1].split("/", 1)[0]
    return host == "douyin.com" or host.endswith(".douyin.com") or \
        host == "iesdouyin.com" or host.endswith(".iesdouyin.com")


def video_id_from_url(url):
    """Lấy video id từ URL Douyin (/video/<id>, /note/<id>, ?modal_id=<id>)."""
    if not isinstance(url, str):
        return ""
    m = _VIDEO_RE.search(url)
    if m:
        return m.group(1)
    m = re.search(r"[?&]modal_id=(\d{8,25})", url)
    return m.group(1) if m else ""


def music_id_from_url(url):
    """Lấy music id từ URL Douyin/TikTok (/music/<id> hoặc /music/sound-<id>)."""
    if not isinstance(url, str):
        return ""
    m = _MUSIC_RE.search(url)
    return m.group(1) if m else ""


def video_url(video_id, author=None):
    """Build URL video Douyin chuẩn từ id (author không bắt buộc)."""
    return f"https://www.douyin.com/video/{video_id}"


def music_url(music_id):
    """Build URL trang nhạc Douyin: /music/<id> (TikTok: /music/sound-<id>)."""
    return f"https://www.douyin.com/music/{music_id}"


def profile_url(sec_uid):
    """Build URL profile Douyin từ sec_uid."""
    return f"https://www.douyin.com/user/{sec_uid}"


def sound_count_from_music_info(music_info):
    """Số video dùng 1 sound Douyin từ music_info.

    Theo deep-dive A §8 (soundCount): Douyin lấy music_info.user_count,
    và 0 nghĩa là unknown (video dùng sound đó không thể là 0) -> trả None.
    """
    if not isinstance(music_info, dict):
        return None
    count = music_info.get("user_count")
    try:
        count = int(count)
    except (TypeError, ValueError):
        return None
    return count if count > 0 else None


def extract_douyin_awemes(html):
    """Trả về list video Douyin đã chuẩn hóa từ HTML (chỉ giữ platform=douyin)."""
    from .parse_html import parse_html
    return [v for v in parse_html(html) if v.get("platform") == "douyin"]
