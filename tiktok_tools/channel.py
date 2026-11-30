"""Channel stats — công thức CỦA TOOL NÀY (ghi rõ trọng số, không phải của gốc).

- Typical views = median (không dùng mean).
- Engagement = (like+comment+share+save)/views.
- Reach = views trên 100 followers = median_views / followers * 100.
- Videos/week, Shop share, outlier.
- KOC score /100 = 4 phần, mỗi phần 25 điểm:
  Reach 25 | Engagement 25 | Consistency 25 | Shop selling 25.
- Health weak/fair/good từ 6 thành phần Reach/Engagement/Consistency/
  Momentum/Breakout/Shop.
- Golden hours: nhóm theo (thứ 0-6, khung 3h 0-7), xếp theo median views.
"""
from __future__ import annotations

import statistics
import time
from collections import defaultdict
from datetime import datetime, timezone

from .scoring import engagement_rate, median, standout

KOC_WEIGHTS = {"reach": 25, "engagement": 25, "consistency": 25, "shop": 25}


def _views(videos):
    return [v.get("stats", {}).get("views", 0) or 0 for v in videos or []]


def channel_stats(videos, followers=0):
    videos = list(videos or [])
    views = _views(videos)
    med = median(views)
    ers = [engagement_rate(v)["er"] for v in videos]
    created = [v.get("createdAt") or 0 for v in videos if v.get("createdAt")]
    weeks = 0.0
    if len(created) >= 2:
        span_days = max((max(created) - min(created)) / 86400000.0, 1.0)
        weeks = span_days / 7.0
    shop_share = (sum(1 for v in videos if v.get("shop")) / len(videos)
                  if videos else 0.0)
    outliers = [v for v in videos if standout(v, med)]
    return {
        "video_count": len(videos),
        "typical_views": med,
        "median_engagement": round(median(ers), 2) if ers else 0.0,
        "reach_per_100_followers": round(med / followers * 100, 2) if followers else 0.0,
        "videos_per_week": round(len(videos) / weeks, 2) if weeks else float(len(videos)),
        "shop_share": round(shop_share, 3),
        "outlier_count": len(outliers),
        "outliers": [v.get("videoId") for v in outliers],
    }


def koc_score(videos, followers=0):
    """KOC /100 — công thức của tool này, trọng số minh bạch."""
    st = channel_stats(videos, followers)
    videos = list(videos or [])
    # Reach: median views / 100 followers, 25đ khi >= 50 (tức median >= 0.5*followers)
    reach_pts = min(25.0, st["reach_per_100_followers"] / 50 * 25) if followers else 0.0
    # Engagement: 25đ khi ER >= 10%
    eng_pts = min(25.0, st["median_engagement"] / 10 * 25)
    # Consistency: tỉ lệ video đạt >= 0.5*median, 25đ khi 80% đạt.
    med = st["typical_views"]
    if videos and med:
        frac = sum(1 for v in _views(videos) if v >= 0.5 * med) / len(videos)
    else:
        frac = 0.0
    cons_pts = min(25.0, frac / 0.8 * 25)
    # Shop selling: shop share * ER của video shop, 25đ khi shop share >= 50%
    # và ER shop >= 5%.
    shop_videos = [v for v in videos if v.get("shop")]
    shop_er = median([engagement_rate(v)["er"] for v in shop_videos]) if shop_videos else 0.0
    shop_pts = min(25.0, st["shop_share"] / 0.5 * 12.5 + shop_er / 5 * 12.5)
    total = round(reach_pts + eng_pts + cons_pts + shop_pts, 1)
    return {
        "total": total,
        "parts": {
            "reach": round(reach_pts, 1),
            "engagement": round(eng_pts, 1),
            "consistency": round(cons_pts, 1),
            "shop": round(shop_pts, 1),
        },
        "weights": dict(KOC_WEIGHTS),
        "note": "Công thức KOC của tool này (không phải của extension gốc).",
    }


def health(videos, followers=0, snapshots=None):
    st = channel_stats(videos, followers)
    koc = koc_score(videos, followers)
    comps = {}
    comps["Reach"] = ("good" if st["reach_per_100_followers"] >= 20 else
                      "fair" if st["reach_per_100_followers"] >= 5 else "weak")
    comps["Engagement"] = ("good" if st["median_engagement"] >= 5 else
                           "fair" if st["median_engagement"] >= 2 else "weak")
    comps["Consistency"] = ("good" if koc["parts"]["consistency"] >= 20 else
                            "fair" if koc["parts"]["consistency"] >= 12 else "weak")
    comps["Momentum"] = ("good" if st["videos_per_week"] >= 3 else
                         "fair" if st["videos_per_week"] >= 1 else "weak")
    comps["Breakout"] = ("good" if st["outlier_count"] >= 2 else
                         "fair" if st["outlier_count"] == 1 else "weak")
    comps["Shop"] = ("good" if st["shop_share"] >= 0.3 else
                     "fair" if st["shop_share"] >= 0.1 else "weak")
    score = {"good": 2, "fair": 1, "weak": 0}
    total = sum(score[v] for v in comps.values())
    overall = "good" if total >= 9 else "fair" if total >= 5 else "weak"
    return {"components": comps, "overall": overall, "score": total, "max": 12}


def golden_hours(videos):
    """Nhóm theo (thứ 0=Thứ 2 .. 6=Chủ nhật, khung 3h 0-7), xếp theo median views."""
    groups = defaultdict(list)
    for v in videos or []:
        ts = v.get("createdAt")
        if not ts:
            continue
        dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
        groups[(dt.weekday(), dt.hour // 3)].append(v.get("stats", {}).get("views", 0) or 0)
    rows = []
    for (wd, slot), vals in groups.items():
        rows.append({
            "weekday": wd, "slot_3h": slot,
            "hour_range": f"{slot*3:02d}:00-{(slot*3+3)%24:02d}:00",
            "median_views": median(vals), "video_count": len(vals),
        })
    rows.sort(key=lambda r: (-r["median_views"], -r["video_count"]))
    return rows


# ---------------------------------------------------------------- heatmap
# Mức level 0-4 là CỦA TOOL NÀY (extension tính level ở server, không công
# bố công thức — báo cáo C A5). Quy ước: ô không có video -> level 0;
# ô có video so median ô với median chung: >=2x -> 4, >=1.25x -> 3,
# >=0.75x -> 2, còn lại -> 1. Múi giờ: UTC (extension dùng múi giờ trình
# duyệt; tool local dùng UTC, ghi rõ trong report).
HEATMAP_LEVELS = [0, 1, 2, 3, 4]


def _level_for(cell_median, overall_median, count):
    if not count:
        return 0
    if not overall_median:
        return 1
    ratio = cell_median / overall_median
    if ratio >= 2:
        return 4
    if ratio >= 1.25:
        return 3
    if ratio >= 0.75:
        return 2
    return 1


def heatmap_7x8(videos):
    """Ma trận 7 ngày x 8 khung 3h, level 0-4 theo median views từng ô.

    Trả về {"cells": [[{weekday, slot_3h, hour_range, median_views,
    video_count, level} x 8] x 7], "overall_median": float,
    "note": ...}. Hàng 0 = Thứ 2 .. hàng 6 = Chủ nhật; cột 0 = 00-03h.
    """
    groups = defaultdict(list)
    for v in videos or []:
        ts = v.get("createdAt")
        if not ts:
            continue
        dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
        groups[(dt.weekday(), dt.hour // 3)].append(
            v.get("stats", {}).get("views", 0) or 0)
    all_views = [x for vals in groups.values() for x in vals]
    overall = median(all_views)
    cells = []
    for wd in range(7):
        row = []
        for slot in range(8):
            vals = groups.get((wd, slot), [])
            med = median(vals) if vals else 0.0
            row.append({
                "weekday": wd, "slot_3h": slot,
                "hour_range": f"{slot*3:02d}:00-{(slot*3+3)%24:02d}:00",
                "median_views": med, "video_count": len(vals),
                "level": _level_for(med, overall, len(vals)),
            })
        cells.append(row)
    return {
        "cells": cells,
        "overall_median": overall,
        "note": ("Level 0-4 là của tool này (ô trống = 0; >=2x median chung = 4; "
                 ">=1.25x = 3; >=0.75x = 2; còn lại = 1). Múi giờ UTC."),
    }


def golden_top3(videos):
    """3 khung giờ vàng tốt nhất (theo median views), kèm nhãn strength.

    Quy ước CỦA TOOL: slot xếp đầu = "strong", 2 slot sau = "good"
    (extension cũng dùng 2 nhãn này cho top 3, nhưng điểm do server tính).
    """
    rows = golden_hours(videos)[:3]
    out = []
    for i, r in enumerate(rows):
        out.append({**r, "strength": "strong" if i == 0 else "good"})
    return out


# ---------------------------------------------------------------- KOC finder
# Tier theo số followers — ngưỡng CỦA TOOL NÀY, trùng với tier của
# extension theo báo cáo C A3 (below <1K / nano >=1K / micro >=10K /
# mid >=100K / macro >=1M). Điểm KOC/health thì tính bằng công thức
# của tool (channel.py), không phải điểm server của extension.
KOC_TIERS = [
    (1000000, "macro"),
    (100000, "mid"),
    (10000, "micro"),
    (1000, "nano"),
]


def koc_tier(followers):
    """Tier KOC theo followers: below <1K, nano >=1K, micro >=10K,
    mid >=100K, macro >=1M."""
    try:
        n = int(followers or 0)
    except (TypeError, ValueError):
        n = 0
    for threshold, tier in KOC_TIERS:
        if n >= threshold:
            return tier
    return "below"


KOC_FINDER_COLUMNS = [
    "username", "followers", "tier", "video_count", "typical_views",
    "median_views", "total_views", "er", "koc", "health",
    "golden_hour", "shop_video_count",
]


def koc_finder_rows(channels):
    """Mỗi kênh -> 1 row 12 cột CSV (KOC finder, dữ liệu đã load local).

    channels: list dict {username, followers, videos}.
    er = median engagement (%); koc = điểm KOC của tool (/100);
    health = overall weak/fair/good của tool; golden_hour = khung giờ
    vàng tốt nhất dạng "T3 18:00-21:00" (rỗng nếu không có video).
    """
    rows = []
    for ch in channels or []:
        videos = list(ch.get("videos") or [])
        followers = ch.get("followers") or 0
        st = channel_stats(videos, followers)
        koc = koc_score(videos, followers)
        hl = health(videos, followers)
        gold = golden_hours(videos)
        if gold:
            g = gold[0]
            # weekday 0=Thứ 2 .. 5=Thứ 7, 6=Chủ nhật.
            golden = (f"T{g['weekday'] + 2} {g['hour_range']}"
                      if g["weekday"] < 6 else f"CN {g['hour_range']}")
        else:
            golden = ""
        total_views = sum(_views(videos))
        rows.append({
            "username": ch.get("username", ""),
            "followers": followers,
            "tier": koc_tier(followers),
            "video_count": len(videos),
            "typical_views": st["typical_views"],
            "median_views": st["typical_views"],
            "total_views": total_views,
            "er": st["median_engagement"],
            "koc": koc["total"],
            "health": hl["overall"],
            "golden_hour": golden,
            "shop_video_count": sum(1 for v in videos if v.get("shop")),
        })
    return rows


def koc_finder_csv(channels, path):
    """Ghi koc_finder_rows ra CSV 12 cột. Trả về path."""
    import csv

    rows = koc_finder_rows(channels)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=KOC_FINDER_COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    return path

