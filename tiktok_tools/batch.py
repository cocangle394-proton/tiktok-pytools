"""Creator batch — quét list kênh từ dữ liệu đã thu, snapshot để tính growth.

- Tối đa 500 kênh/list.
- Mỗi lần quét snapshot 1 lần/kênh (và 1 lần/video) để tính tăng trưởng
  so với lần quét trước.
- Export clips / products / channels ra CSV.
- Không gọi API TikTok: ``fetcher`` là callable do người dùng cung cấp
  (đọc từ file JSON/HTML đã lưu, hoặc provider tùy chọn).
"""
from __future__ import annotations

import csv
import os
import time

from .channel import channel_stats
from .products import group_videos_by_product

MAX_CHANNELS = 500


def scan_channels(channels, store, fetcher, taken_at=None):
    """channels: [{author_id/username, followers...}]. fetcher(channel) -> videos.
    Trả về list kết quả mỗi kênh + growth so với snapshot trước."""
    if len(channels) > MAX_CHANNELS:
        raise ValueError(f"Tối đa {MAX_CHANNELS} kênh/list, nhận {len(channels)}")
    taken_at = taken_at if taken_at is not None else int(time.time())
    results = []
    for ch in channels:
        username = ch.get("username") or ch.get("author_id") or ""
        videos = fetcher(ch) or []
        for v in videos:
            store.upsert_video(v)
            store.add_snapshot("video", v.get("videoId"),
                               views=v.get("stats", {}).get("views"),
                               taken_at=taken_at)
        st = channel_stats(videos, ch.get("followers", 0))
        prev = store.snapshots_for("channel", username)
        growth = None
        if prev:
            last = prev[-1]
            old = last.get("views") or 0
            if old:
                growth = round((st["typical_views"] - old) / old * 100, 1)
        store.add_snapshot("channel", username,
                           views=int(st["typical_views"]),
                           followers=ch.get("followers"), taken_at=taken_at,
                           payload={"video_count": st["video_count"]})
        results.append({"channel": username, "stats": st,
                        "growth_pct_vs_prev_scan": growth,
                        "videos": len(videos)})
    return results


def export_batch(results, videos, outdir):
    os.makedirs(outdir, exist_ok=True)
    paths = {}
    ch_path = os.path.join(outdir, "channels.csv")
    with open(ch_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["channel", "video_count",
                                          "typical_views", "median_engagement",
                                          "growth_pct_vs_prev_scan"])
        w.writeheader()
        for r in results:
            w.writerow({"channel": r["channel"],
                        "video_count": r["stats"]["video_count"],
                        "typical_views": r["stats"]["typical_views"],
                        "median_engagement": r["stats"]["median_engagement"],
                        "growth_pct_vs_prev_scan": r["growth_pct_vs_prev_scan"]})
    paths["channels"] = ch_path
    clips_path = os.path.join(outdir, "clips.csv")
    with open(clips_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["videoId", "author", "caption",
                                          "views", "likes", "comments"])
        w.writeheader()
        for v in videos or []:
            w.writerow({"videoId": v.get("videoId"),
                        "author": v.get("author", {}).get("username"),
                        "caption": (v.get("caption") or "")[:200],
                        "views": v.get("stats", {}).get("views"),
                        "likes": v.get("stats", {}).get("likes"),
                        "comments": v.get("stats", {}).get("comments")})
    paths["clips"] = clips_path
    prod_path = os.path.join(outdir, "products.csv")
    grouped = group_videos_by_product(videos)
    with open(prod_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["productId", "videos", "total_views"])
        w.writeheader()
        for pid, vs in grouped.items():
            w.writerow({"productId": pid, "videos": len(vs),
                        "total_views": sum(x.get("stats", {}).get("views", 0) or 0 for x in vs)})
    paths["products"] = prod_path
    return paths
