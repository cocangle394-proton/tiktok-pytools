"""Chuẩn hóa item kiểu Aweme — viết lại từ đầu theo spec đã phân tích.

Nguồn dữ liệu: dict aweme lấy từ SIGI_STATE / __UNIVERSAL_DATA_FOR_REHYDRATION__
trong HTML người dùng tự lưu, hoặc dict JSON đã có sẵn. Không gọi API TikTok.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

PRODUCT_ID_RE = re.compile(r"\d{8,25}")
CAPTION_LIMIT = 20000


def _num(value, default=0):
    try:
        if value is None:
            return default
        if isinstance(value, bool):
            return int(value)
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _first_str(*values):
    for v in values:
        if isinstance(v, str) and v:
            return v
    return ""


def _stats(raw):
    """Ưu tiên statsV2 (số chính xác) rồi mới statistics (số làm tròn).

    Hỗ trợ cả Douyin snake_case: statistics có thể là
    {play_count, digg_count, comment_count, share_count, collect_count}
    (xem deep-dive E §22 / deep-dive A §8: Douyin dùng snake_case,
    TikTok dùng camelCase). Cả hai đều về cùng format chuẩn của tool.
    """
    stats = raw.get("statistics") or {}
    v2 = raw.get("statisticsV2") or raw.get("statsV2") or {}
    # statsV2 trong dữ liệu thật có thể là dict {playCount: ...} hoặc
    # list; chỉ dùng khi là dict có giá trị.
    def pick(key_v2, key_std, *aliases):
        for src, key in ((v2, key_v2), (stats, key_std)):
            if isinstance(src, dict) and src.get(key) is not None:
                return _num(src.get(key))
        for src in (v2, stats):
            if isinstance(src, dict):
                for a in aliases:
                    if src.get(a) is not None:
                        return _num(src.get(a))
        return 0

    return {
        "views": pick("playCount", "playCount", "play_count"),
        "likes": pick("diggCount", "diggCount", "digg_count"),
        "comments": pick("commentCount", "commentCount", "comment_count"),
        "shares": pick("shareCount", "shareCount", "share_count"),
        "saves": pick("collectCount", "collectCount", "collect_count",
                      "bookmarkCount"),
    }


def _products_and_anchors(raw):
    products, anchors = [], []
    for anchor in raw.get("anchors") or []:
        if not isinstance(anchor, dict):
            continue
        atype = anchor.get("type")
        # type 33/35 là anchor sản phẩm trong dữ liệu TikTok web.
        extra = anchor.get("extra") or {}
        pid = ""
        for src in (anchor, extra):
            for key in ("productId", "product_id", "id"):
                val = src.get(key)
                if isinstance(val, (str, int)) and PRODUCT_ID_RE.fullmatch(str(val)):
                    pid = str(val)
                    break
            if pid:
                break
        if not pid:
            text = str(anchor.get("title") or "") + " " + str(extra)
            m = PRODUCT_ID_RE.search(text)
            pid = m.group(0) if m else ""
        item = {
            "type": atype,
            "productId": pid,
            "title": _first_str(anchor.get("title"), extra.get("title")),
            "url": _first_str(anchor.get("url"), extra.get("url")),
        }
        anchors.append(item)
        if pid or atype in (33, 35, "33", "35"):
            products.append(item)
    # Một số dữ liệu có sẵn trường product / shopProduct.
    for key in ("product", "shopProduct", "productInfo"):
        p = raw.get(key)
        if isinstance(p, dict) and p.get("productId"):
            products.append({
                "type": 33,
                "productId": str(p["productId"]),
                "title": _first_str(p.get("title"), p.get("name")),
                "url": _first_str(p.get("url")),
                "price": p.get("price"),
            })
    # Khử trùng theo productId (giữ bản đầu tiên có title).
    seen, out = set(), []
    for p in products:
        k = p.get("productId") or p.get("title")
        if k in seen:
            continue
        seen.add(k)
        out.append(p)
    return products, anchors


def _detect_platform(raw):
    """TikTok hay Douyin? Douyin nhận diện qua aweme_id / music_info /
    statistics snake_case (deep-dive E §22, A §8). Mặc định tiktok."""
    if not isinstance(raw, dict):
        return "tiktok"
    if raw.get("aweme_id") or raw.get("music_info") is not None:
        return "douyin"
    stats = raw.get("statistics") or {}
    if isinstance(stats, dict) and any(
            k in stats for k in ("play_count", "digg_count", "comment_count",
                                 "share_count", "collect_count")):
        return "douyin"
    return "tiktok"


def normalize_aweme(raw):
    """Chuẩn hóa một dict aweme thô -> dict chuẩn của tool này.

    Nhận cả TikTok (camelCase: id, statistics.playCount, author.uniqueId,
    music.id, duration tính bằng giây) và Douyin (snake_case: aweme_id,
    statistics.play_count, author.unique_id, music_info.id_str, duration
    tính bằng mili-giây -> chia 1000). Cả hai về cùng format chuẩn:
    videoId / stats / author.username / music.id / duration (giây).
    """
    if not isinstance(raw, dict):
        raise TypeError("aweme phải là dict")
    platform = _detect_platform(raw)
    video = raw.get("video") or {}
    author = raw.get("author") or {}
    music = raw.get("music") or raw.get("music_info") or {}

    play_urls = []
    for src in (video.get("playAddr"), video.get("play_addr"),
                video.get("downloadAddr"), video.get("download_addr")):
        if isinstance(src, dict):
            play_urls.extend(src.get("urlList") or src.get("url_list") or [])
        elif isinstance(src, str):
            play_urls.append(src)
    if isinstance(raw.get("playUrl"), str):
        play_urls.append(raw["playUrl"])
    play_urls = [u for u in dict.fromkeys(play_urls) if isinstance(u, str) and u]

    cover = ""
    for src in (video.get("cover"), video.get("originCover"), video.get("dynamicCover")):
        if isinstance(src, dict):
            cover = _first_str(*((src.get("urlList") or []) + [src.get("url")]))
        elif isinstance(src, str):
            cover = src
        if cover:
            break

    created_ms = _num(raw.get("createTime"), _num(raw.get("create_time"), 0))
    if created_ms and created_ms < 10**12:  # giây -> ms
        created_ms *= 1000
    stats = _stats(raw)
    products, anchors = _products_and_anchors(raw)

    duration = _num(video.get("duration"), _num(raw.get("duration")))
    if platform == "douyin" and duration:
        # Douyin duration tính bằng ms (deep-dive A §8), TikTok bằng giây.
        duration = round(duration / 1000)

    subtitles = []
    subtitle_src = raw.get("subtitles") or raw.get("subtitleInfos") or \
        raw.get("subtitle_infos") or video.get("subtitle") or []
    cla = video.get("cla_info") or raw.get("cla_info") or {}
    if isinstance(cla, dict) and cla.get("caption_infos"):
        subtitle_src = subtitle_src or cla.get("caption_infos")
    for s in subtitle_src:
        if isinstance(s, dict):
            subtitles.append({
                "language": s.get("language") or s.get("lang") or "",
                "url": _first_str(s.get("url"), s.get("Format")),
                "format": s.get("format") or s.get("Format") or "",
            })
        elif isinstance(s, str):
            subtitles.append({"language": "", "url": s, "format": ""})

    hashtags = []
    for tag in raw.get("textExtra") or raw.get("text_extra") or []:
        if isinstance(tag, dict) and tag.get("hashtagName"):
            hashtags.append(tag["hashtagName"])

    is_shop = bool(raw.get("isECVideo") or raw.get("is_ec_video") or
                   raw.get("isShop") or
                   any(a.get("type") in (33, 35, "33", "35") for a in anchors))
    return {
        "videoId": str(raw.get("id") or raw.get("aweme_id") or raw.get("videoId") or ""),
        "platform": platform,
        "caption": (raw.get("desc") or raw.get("caption") or "")[:CAPTION_LIMIT],
        "duration": duration,
        "createdAt": created_ms,
        "createdAtIso": (datetime.fromtimestamp(created_ms / 1000, tz=timezone.utc).isoformat()
                         if created_ms else ""),
        "author": {
            "id": str(author.get("id") or author.get("uid") or
                      author.get("authorId") or ""),
            "username": _first_str(author.get("uniqueId"), author.get("unique_id"),
                                   author.get("short_id"), author.get("sec_uid"),
                                   author.get("username")),
            "name": _first_str(author.get("nickname"), author.get("name")),
            "followers": _num(author.get("followerCount"), _num(author.get("followers"))),
        },
        "stats": stats,
        "playUrls": play_urls,
        "cover": cover,
        "music": {
            "id": str(music.get("id") or music.get("id_str") or ""),
            "title": _first_str(music.get("title")),
            "author": _first_str(music.get("author")),
        },
        "subtitles": subtitles,
        "hashtags": hashtags,
        "products": products,
        "anchors": anchors,
        "shop": is_shop,
        "ad": bool(raw.get("isAd") or raw.get("is_ad") or raw.get("ad")),
        "pinned": bool(raw.get("isTop") or raw.get("is_top") or
                       raw.get("pinned") or raw.get("is_pinned")),
    }


def normalize_many(raw_list):
    out = []
    for raw in raw_list or []:
        try:
            item = normalize_aweme(raw)
        except Exception:
            continue
        if item["videoId"]:
            out.append(item)
    return out
