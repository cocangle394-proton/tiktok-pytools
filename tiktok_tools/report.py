"""Báo cáo kênh 1 trang HTML — code CỦA TOOL NÀY, chỉ dùng stdlib.

Lấy ý tưởng bố cục từ báo cáo kênh của extension (báo cáo C A5:
header/handle/ngày, KPI, KOC, health, heatmap 7x8 level 0-4, golden
hours top 3, top-5 video, top-5 sản phẩm) nhưng mọi số liệu tính bằng
công thức CỦA TOOL (channel.py / products.py), không phải số server
của extension. HTML tự chứa: inline CSS, không CDN, không JS ngoài.
"""
from __future__ import annotations

import html
from datetime import datetime, timezone

from .channel import (channel_stats, golden_top3, health, heatmap_7x8,
                      koc_score)
from .products import group_videos_by_product
from .scoring import median
from .top_videos import marketplace_links

WEEKDAYS = ["T2", "T3", "T4", "T5", "T6", "T7", "CN"]

CSS = """
body{font-family:system-ui,Arial,sans-serif;margin:24px;color:#111;max-width:960px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:24px 0 8px;
border-bottom:2px solid #111;padding-bottom:4px}
.sub{color:#555;font-size:13px;margin-bottom:16px}
.kpis{display:flex;flex-wrap:wrap;gap:8px}
.kpi{border:1px solid #ccc;border-radius:8px;padding:10px 14px;min-width:120px}
.kpi b{font-size:18px;display:block}.kpi span{font-size:12px;color:#555}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{border:1px solid #ccc;padding:6px 8px;text-align:left}
th{background:#eee}
td.num,th.num{text-align:right}
.lv0{background:#f5f5f5;color:#999}.lv1{background:#d6e8c8}
.lv2{background:#a9d18e}.lv3{background:#70ad47;color:#fff}
.lv4{background:#375623;color:#fff;font-weight:bold}
.note{font-size:12px;color:#555;margin-top:16px}
a{color:#0645ad}
"""

def _esc(x):
    return html.escape(str(x if x is not None else ""))


def _fmt(n):
    try:
        return f"{int(n):,}"
    except (TypeError, ValueError):
        return "0"


def _video_url(v):
    username = (v.get("author") or {}).get("username", "")
    return f"https://www.tiktok.com/@{username}/video/{v.get('videoId', '')}"


def _top_products(videos, products=None, top_n=5):
    """Top sản phẩm theo tổng views: dùng products cho trước (nếu có),
    nếu không gom từ video đã load."""
    grouped = group_videos_by_product(videos)
    rows = []
    if products:
        by_id = {p.get("id") or p.get("productId"): p for p in products}
        for pid, vs in grouped.items():
            views = [(v.get("stats") or {}).get("views", 0) or 0 for v in vs]
            p = by_id.get(pid) or {}
            title = (p.get("name") or p.get("title")
                     or (vs[0].get("products") or [{}])[0].get("title") or pid)
            rows.append({"product_id": pid, "title": title, "videos": len(vs),
                         "total_views": sum(views), "median_views": median(views)})
    else:
        for pid, vs in grouped.items():
            views = [(v.get("stats") or {}).get("views", 0) or 0 for v in vs]
            title = (vs[0].get("products") or [{}])[0].get("title") or pid
            rows.append({"product_id": pid, "title": title, "videos": len(vs),
                         "total_views": sum(views), "median_views": median(views)})
    rows.sort(key=lambda r: -r["total_views"])
    return rows[:top_n]


def build_channel_report(videos, username, followers, products=None):
    """Báo cáo kênh 1 trang HTML (str). videos: list video đã chuẩn hóa."""
    videos = list(videos or [])
    st = channel_stats(videos, followers)
    koc = koc_score(videos, followers)
    hl = health(videos, followers)
    gold = golden_top3(videos)
    heat = heatmap_7x8(videos)
    top_videos = sorted(
        videos,
        key=lambda v: (v.get("stats") or {}).get("views", 0) or 0,
        reverse=True)[:5]
    top_products = _top_products(videos, products)

    date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    parts = [f"<!DOCTYPE html><html lang=\"vi\"><head><meta charset=\"utf-8\">"
             f"<title>Báo cáo kênh @{_esc(username)}</title>"
             f"<style>{CSS}</style></head><body>"]
    parts.append(f"<h1>Báo cáo kênh @{_esc(username)}</h1>")
    parts.append(f"<div class=\"sub\">Ngày {date} (UTC) · {len(videos)} video đã load · "
                 f"{_fmt(followers)} followers</div>")

    # KPI
    parts.append("<h2>KPI</h2><div class=\"kpis\">")
    for label, val in [
            ("Video", len(videos)),
            ("Typical views (median)", _fmt(st["typical_views"])),
            ("Median engagement (%)", st["median_engagement"]),
            ("Reach / 100 followers", st["reach_per_100_followers"]),
            ("Video / tuần", st["videos_per_week"]),
            ("Tỉ lệ video gắn shop", f"{st['shop_share'] * 100:.1f}%"),
            ("KOC (của tool, /100)", koc["total"]),
            ("Health (của tool)", f"{hl['overall']} ({hl['score']}/{hl['max']})"),
    ]:
        parts.append(f"<div class=\"kpi\"><b>{_esc(val)}</b><span>{_esc(label)}</span></div>")
    parts.append("</div>")

    # KOC + health
    parts.append("<h2>KOC &amp; Health (công thức của tool)</h2><table>"
                 "<tr><th>Thành phần KOC</th><th class=\"num\">Điểm /25</th></tr>")
    for k, v in koc["parts"].items():
        parts.append(f"<tr><td>{_esc(k)}</td><td class=\"num\">{v}</td></tr>")
    parts.append("</table><p>Health: " + ", ".join(
        f"{_esc(k)}: {_esc(v)}" for k, v in hl["components"].items()) + "</p>")

    # Golden hours
    parts.append("<h2>Golden hours — 3 khung giờ vàng (của tool)</h2>")
    if gold:
        parts.append("<ul>" + "".join(
            f"<li>{WEEKDAYS[g['weekday']]} {g['hour_range']} — "
            f"median {_fmt(g['median_views'])} views · {g['video_count']} video · "
            f"{'★ Excellent' if g['strength'] == 'strong' else '● Good'}</li>"
            for g in gold) + "</ul>")
    else:
        parts.append("<p>Chưa đủ dữ liệu.</p>")

    # Heatmap 7x8
    parts.append("<h2>Heatmap giờ đăng — 7 ngày × 8 khung 3h (mức 0–4 của tool)</h2>")
    parts.append("<table><tr><th></th>" + "".join(
        f"<th>{s * 3:02d}:00</th>" for s in range(8)) + "</tr>")
    for wd in range(7):
        cells = "".join(
            f"<td class=\"lv{c['level']}\">"
            f"{_fmt(c['median_views']) if c['video_count'] else '–'}"
            f"<br><small>n={c['video_count']}</small></td>"
            for c in heat["cells"][wd])
        parts.append(f"<tr><th>{WEEKDAYS[wd]}</th>{cells}</tr>")
    parts.append("</table>")
    parts.append(f"<p class=\"note\">{_esc(heat['note'])} "
                 "Múi giờ UTC. Correlation, not causation — giờ đăng tốt "
                 "không chứng minh giờ đó gây ra view.</p>")

    # Top 5 video
    parts.append("<h2>Top 5 video nhiều view nhất</h2><table>"
                 "<tr><th>#</th><th>Video</th><th class=\"num\">Views</th>"
                 "<th>Caption</th></tr>")
    for i, v in enumerate(top_videos, 1):
        cap = (v.get("caption") or "")[:120]
        parts.append(
            f"<tr><td>{i}</td><td><a href=\"{_esc(_video_url(v))}\">"
            f"{_esc(v.get('videoId', ''))}</a></td>"
            f"<td class=\"num\">{_fmt((v.get('stats') or {}).get('views', 0))}</td>"
            f"<td>{_esc(cap)}</td></tr>")
    parts.append("</table>")

    # Top 5 sản phẩm
    parts.append("<h2>Top 5 sản phẩm (theo tổng views)</h2><table>"
                 "<tr><th>Sản phẩm</th><th class=\"num\">Video</th>"
                 "<th class=\"num\">Tổng views</th><th class=\"num\">Median views</th>"
                 "<th>Link tìm kiếm</th></tr>")
    for r in top_products:
        links = marketplace_links(r["title"])
        link_html = " · ".join(
            f"<a href=\"{_esc(u)}\">{name}</a>"
            for name, u in links.items()) if links else ""
        parts.append(
            f"<tr><td>{_esc(r['title'])}</td><td class=\"num\">{r['videos']}</td>"
            f"<td class=\"num\">{_fmt(r['total_views'])}</td>"
            f"<td class=\"num\">{_fmt(r['median_views'])}</td>"
            f"<td>{link_html}</td></tr>")
    parts.append("</table>")

    parts.append(
        "<p class=\"note\">Ghi chú: KOC / health / golden hours / heatmap level "
        "đều là công thức CỦA TOOL NÀY (ghi rõ trong docstring từng hàm), "
        "không phải số liệu server của extension. Link 3 sàn là link tìm "
        "kiếm công khai, không phải link affiliate. Số liệu chỉ tính trên "
        "video đã load trong tool.</p>")
    parts.append("</body></html>")
    return "\n".join(parts)


def write_channel_report(videos, username, followers, path, products=None):
    """Ghi báo cáo ra file HTML. Trả về path."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(build_channel_report(videos, username, followers, products))
    return path
