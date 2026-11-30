"""Products / hunter — công thức CỦA TOOL NÀY, minh bạch, không phải của gốc.

- Hot products: field id, rank, name, image, priceMin, priceMax,
  commissionRate, sold, rise, level, crowd, heat, insights.
  rise = số đơn bán thêm/ngày. level: rising-fast/rising/spotted.
  heat 0-5 theo doanh thu tuần này vs tuần trước:
  surging(5)/hot(4)/warm(3)/up(2)/flat(1)/down(0).
  crowd: few/some/many. Avoid: declining/crowded/spike/concentrated.
  Niche theo mùa: tet/noel.
- Product numbers: tốc độ bán cần >=2 snapshot, dùng snapshot ĐẦU -> CUỐI,
  span >= 24h mới tính (dưới 24h thì Measuring); số đã bán dạng khoảng
  low/high (qua parse_text.sold_count); tốc độ + thu nhập/ngày trả khoảng
  low/high; breakeven làm tròn LÊN (ceil, số nguyên).
- Product table: 1 video chỉ tính cho 1 sản phẩm (sản phẩm hợp lệ đầu tiên),
  productId phải khớp regex 10-25 chữ số (id rỗng/không hợp lệ bị bỏ qua).
- Sort: giá trị thiếu (None) xếp cuối, hòa nhau giữ thứ tự gốc (ổn định).
- Filter rising_only dựa trên rising(), không phải standout().
- Grid analytics: bảng video 23 cột (free 14 + Pro 9 — trong tool local
  này mọi cột đều dùng được, không có gói trả phí), bảng sản phẩm, sort,
  filter, heatmap giờ đăng, lift hashtag/sound, by upload date tối đa 120.
- Competition: CHỈ đếm trên video đã load, ghi rõ phạm vi.
- Search insights verdict Open/Competitive/Saturated theo ngưỡng tự định nghĩa.
"""
from __future__ import annotations

import csv
import math
import re
import statistics
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone

from .parse_text import parse_price, sold_count
from .scoring import (engagement_rate, median, rising, standout, unusual,
                      velocity)

# 23 cột grid: 14 cột đầu (free ở gốc) + 9 cột sau (Pro ở gốc).
# Tool này local-only, không gating — mọi cột đều dùng được.
GRID_COLUMNS = [
    "Video URL", "Caption", "Author", "Upload date", "Duration",
    "Views", "Likes", "Comments", "Shares", "Saves",
    "Engagement", "Music", "Hashtags", "Cover",
    "Views/h", "Standout", "Shop", "Ad", "Products",
    "Product URLs", "Sound", "Rising", "Unusual",
]
GRID_FREE_COLUMNS = GRID_COLUMNS[:14]
GRID_PRO_COLUMNS = GRID_COLUMNS[14:]

SORT_KEYS = ["upload date", "duration", "views", "likes", "comments",
             "shares", "saves", "velocity", "standout"]


_PRODUCT_ID_RE = re.compile(r"^\d{10,25}$")


def valid_product_id(pid):
    """productId hợp lệ = chuỗi 10-25 chữ số (khớp tpt-grid-products.js)."""
    return isinstance(pid, str) and bool(_PRODUCT_ID_RE.match(pid))


def _video_url(v):
    return (f"https://www.tiktok.com/@{v.get('author', {}).get('username', '')}"
            f"/video/{v.get('videoId', '')}")


def group_videos_by_product(videos):
    """Gom video theo sản phẩm — 1 video chỉ tính cho 1 sản phẩm.

    Quy tắc (khớp tpt-grid-products.js aggregate): lấy sản phẩm ĐẦU TIÊN
    trong danh sách products của video mà có productId hợp lệ
    (/^\\d{10,25}$/); video không có productId hợp lệ nào thì không tính
    vào bảng; id rỗng / không khớp regex bị bỏ qua.
    """
    grouped = defaultdict(list)
    for v in videos or []:
        pid = None
        for p in v.get("products") or []:
            cand = p.get("productId") if isinstance(p, dict) else None
            if valid_product_id(cand):
                pid = cand
                break
        if pid is None:
            continue
        grouped[pid].append(v)
    return dict(grouped)


def heat_level(revenue_this_week, revenue_last_week):
    if not revenue_last_week:
        return 3 if revenue_this_week else 0  # warm nếu có doanh thu mà không có tuần trước
    ratio = revenue_this_week / revenue_last_week
    if ratio >= 2:
        return 5  # surging
    if ratio >= 1.5:
        return 4  # hot
    if ratio >= 1.1:
        return 3  # warm
    if ratio >= 0.9:
        return 2  # up (giữ ~ổn định, gọi là up theo thang gốc: 2)
    if ratio >= 0.7:
        return 1  # flat
    return 0  # down


def crowd_level(video_count, creator_count=None):
    if video_count < 10:
        return "few"
    if video_count < 50:
        return "some"
    return "many"


def score_hot_product(product, videos, revenue_this_week=None,
                      revenue_last_week=None, sold_per_day=None):
    """product: dict id/name/priceMin/priceMax/commissionRate/sold...
    videos: video quảng bá sản phẩm đó."""
    videos = list(videos or [])
    views = [v.get("stats", {}).get("views", 0) or 0 for v in videos]
    med = median(views)
    sold = product.get("sold") or 0
    rise = sold_per_day if sold_per_day is not None else (
        product.get("rise") or product.get("soldPerDay") or 0)
    if rise >= 1000:
        level = "rising-fast"
    elif rise >= 300:
        level = "rising"
    else:
        level = "spotted"
    price = product.get("priceMin") or product.get("price") or 0
    rev_w = revenue_this_week if revenue_this_week is not None else price * sold
    rev_lw = revenue_last_week
    heat = heat_level(rev_w, rev_lw)
    creators = len({v.get("author", {}).get("username") for v in videos})
    crowd = crowd_level(len(videos), creators)
    avoid = []
    if heat == 0:
        avoid.append("declining")
    if crowd == "many":
        avoid.append("crowded")
    if rise and len(videos) <= 2 and rise > 1000:
        avoid.append("spike")
    if creators and len(videos) and creators <= max(1, len(videos) // 10):
        avoid.append("concentrated")
    insights = []
    if med:
        insights.append(f"median views {int(med):,}")
    if rise:
        insights.append(f"+{int(rise):,} sold/day")
    if creators:
        insights.append(f"{creators} creator(s)")
    niche = product.get("niche") or ""
    seasonal = ""
    if niche in ("tet", "noel"):
        seasonal = niche
    return {
        "id": product.get("id") or product.get("productId") or "",
        "name": product.get("name") or product.get("title") or "",
        "image": product.get("image") or "",
        "priceMin": product.get("priceMin") or product.get("price"),
        "priceMax": product.get("priceMax") or product.get("price"),
        "commissionRate": product.get("commissionRate"),
        "sold": sold,
        "rise": rise,
        "level": level,
        "crowd": crowd,
        "heat": heat,
        "insights": insights,
        "avoid": avoid,
        "seasonal_niche": seasonal,
        "video_count": len(videos),
        "median_views": med,
    }


def hunter_rank(products, videos_by_product, **kw):
    """Xếp hạng hot products: điểm = heat*20 + level + log(median views)."""
    ranked = []
    for p in products or []:
        pid = p.get("id") or p.get("productId") or ""
        scored = score_hot_product(p, videos_by_product.get(pid, []), **kw)
        level_pts = {"rising-fast": 15, "rising": 8, "spotted": 0}[scored["level"]]
        score = scored["heat"] * 20 + level_pts + (math.log10(scored["median_views"] + 1) * 5
                                                    if scored["median_views"] else 0)
        scored["score"] = round(score, 1)
        ranked.append(scored)
    # Sort ổn định: điểm giảm dần, hòa nhau giữ thứ tự gốc (index).
    ranked = [r for _, r in sorted(enumerate(ranked),
                                   key=lambda t: (-t[1]["score"], t[0]))]
    for i, r in enumerate(ranked, 1):
        r["rank"] = i
    return ranked


def _coerce_price(value):
    """Giá về số: số giữ nguyên; chuỗi thì parse qua parse_price ("189k",
    "189.000₫"...). Không parse được -> 0."""
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        parsed = parse_price(value)
        return float(parsed["value"]) if parsed else 0.0
    return 0.0


def _coerce_rate(value):
    """Tỉ lệ hoa hồng của TOOL tính bằng PHẦN TRĂM (vd 12 = 12%) — khác với
    rate dạng phân số 0-1 bên trong TPTMetrics.commission của extension.
    Chuỗi "12%" cũng nhận."""
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip().rstrip("%"))
        except ValueError:
            return 0.0
    return 0.0


def product_numbers(product, snapshots):
    """Tốc độ bán + hoa hồng từ snapshot (khớp TPTMetrics.ordersPerDay /
    commission, chỉ khác: rate của tool tính bằng phần trăm).

    - Cần >= 2 snapshot có số đã bán; dùng snapshot ĐẦU -> CUỐI (không phải
      2 cái cuối); khoảng thời gian phải >= 24h, nhỏ hơn thì trả
      freshness="measuring" và tốc độ = None (đang đo, chưa đủ dữ liệu).
    - Số đã bán lưu dạng khoảng {low, high, precision} (qua sold_count):
      exact+exact -> delta chính xác; còn lại low = max(0, last.low -
      first.high), high = last.high - first.low (None nếu thiếu high).
      Số đã bán GIẢM (high < 0 / delta exact < 0) -> tốc độ None + cảnh báo.
    - Trả tốc độ bán + thu nhập/ngày dạng khoảng low/high; các field scalar
      cũ (sales_per_day / sales_per_hour / max_income_per_day) giữ lại để
      tương thích, lấy theo đầu LOW của khoảng (exact thì low == high).
    - breakeven_sample = ceil(samplePrice/perOrder - 1e-9), số nguyên.
    """
    raw_snaps = sorted([s for s in snapshots or []
                        if s.get("sold") is not None],
                       key=lambda x: x.get("taken_at", 0))
    snaps = []
    for s in raw_snaps:
        sold = sold_count(s.get("sold"))
        if sold is not None and isinstance(s.get("taken_at"), (int, float)):
            snaps.append({"taken_at": s["taken_at"], "sold": sold})
    price = _coerce_price(product.get("priceMin") or product.get("price") or 0)
    rate = _coerce_rate(product.get("commissionRate") or 0)
    per_order = price * rate / 100.0 if price and rate else 0.0
    sample_price = _coerce_price(product.get("samplePrice") or price)
    breakeven = None
    if per_order and sample_price:
        breakeven = max(0, math.ceil(sample_price / per_order - 1e-9))
    result = {
        "commission_per_order": round(per_order, 0),
        "breakeven_sample": breakeven,
        "freshness": "measuring",
        "sales_per_hour": None, "sales_per_day": None,
        "max_income_per_day": None,
        "orders_per_day": None, "income_per_day": None,
        "span_days": None,
        "warnings": [],
        "note": ("Thu nhập/ngày tối đa là trần thị trường "
                 "(hoa hồng/đơn × số đơn/ngày), không phải thu nhập riêng."),
    }
    if len(snaps) < 2:
        result["freshness"] = "measuring" if len(snaps) == 1 else "pending"
        return result
    first, last = snaps[0], snaps[-1]
    span_s = last["taken_at"] - first["taken_at"]
    span_days = span_s / 86400.0
    result["span_days"] = round(span_days, 2)
    if span_s < 86400:
        # Dưới 24h: chưa đủ dữ liệu tính tốc độ bán/ngày (đang đo).
        result["freshness"] = "measuring"
        result["note"] += (" Cần snapshot cách nhau >= 24h mới tính tốc độ bán.")
        return result
    f_sold, l_sold = first["sold"], last["sold"]
    if (f_sold["precision"] == "exact" and l_sold["precision"] == "exact"):
        delta_low = delta_high = l_sold["value"] - f_sold["value"]
    else:
        delta_low = max(0, (l_sold["low"] or 0) - (f_sold["high"] or 0)) \
            if l_sold["low"] is not None and f_sold["high"] is not None else 0
        delta_high = (l_sold["high"] - f_sold["low"]) \
            if l_sold["high"] is not None and f_sold["low"] is not None else None
    if delta_high is not None and delta_high < 0:
        result["warnings"].append("số đã bán giảm so với lần đọc trước (unusual)")
        result["freshness"] = _freshness(last["taken_at"])
        return result
    low_per_day = round(delta_low / span_days, 1)
    high_per_day = round(delta_high / span_days, 1) if delta_high is not None else None
    result.update({
        "orders_per_day": {"low": low_per_day, "high": high_per_day,
                           "days": round(span_days, 2)},
        "sales_per_day": low_per_day,
        "sales_per_hour": round(low_per_day / 24, 2),
        "income_per_day": {
            "low": round(per_order * low_per_day, 0),
            "high": round(per_order * high_per_day, 0) if high_per_day is not None else None},
        "max_income_per_day": round(per_order * low_per_day, 0),
        "freshness": _freshness(last["taken_at"]),
    })
    return result


def _freshness(last_taken_at):
    """Nhãn freshness theo tuổi snapshot cuối (định nghĩa của tool)."""
    age_h = (time.time() - last_taken_at) / 3600.0
    return "stale" if age_h > 24 else "deferred" if age_h > 6 else "ok"


def grid_rows(videos, baseline=None):
    med = baseline if baseline is not None else median(
        [v.get("stats", {}).get("views", 0) or 0 for v in videos or []])
    rows = []
    for v in videos or []:
        s = v.get("stats", {})
        st = standout(v, med)
        vel = velocity(v)
        rows.append({
            "Video URL": _video_url(v),
            "Caption": v.get("caption", ""),
            "Author": v.get("author", {}).get("username", ""),
            "Upload date": v.get("createdAtIso", ""),
            "Duration": v.get("duration", 0),
            "Views": s.get("views", 0), "Likes": s.get("likes", 0),
            "Comments": s.get("comments", 0), "Shares": s.get("shares", 0),
            "Saves": s.get("saves", 0),
            "Engagement": engagement_rate(v)["er"],
            "Music": v.get("music", {}).get("title", ""),
            "Hashtags": ",".join(v.get("hashtags", [])),
            "Cover": v.get("cover", ""),
            "Views/h": vel["value"],
            "Standout": st["level"] if st else "",
            "Shop": bool(v.get("shop")), "Ad": bool(v.get("ad")),
            "Products": ",".join(p.get("productId", "") for p in v.get("products", [])),
            "Product URLs": ",".join(p.get("url", "") for p in v.get("products", [])),
            "Sound": v.get("music", {}).get("title", ""),
            "Rising": rising(v, med)["status"] == "rising",
            "Unusual": ",".join(unusual(v, med)),
        })
    return rows


def product_table(videos):
    """Bảng sản phẩm: gom theo group_videos_by_product (1 video = 1 sản phẩm,
    xem docstring của hàm đó). Thêm cột "Newest video URL" = URL video mới
    nhất của sản phẩm."""
    grouped = group_videos_by_product(videos)
    rows = []
    for pid, vs in grouped.items():
        views = [v.get("stats", {}).get("views", 0) or 0 for v in vs]
        created = [v.get("createdAt") or 0 for v in vs if v.get("createdAt")]
        newest = max(vs, key=lambda v: v.get("createdAt") or 0)
        product_url = ""
        for v in vs:
            for p in v.get("products") or []:
                if p.get("productId") == pid:
                    product_url = p.get("url", "")
                    break
            if product_url:
                break
        rows.append({
            "Product": pid,
            "Product URL": product_url,
            "Videos": len(vs),
            "Total views": sum(views),
            "Median views": median(views),
            "First upload": datetime.fromtimestamp(min(created) / 1000, tz=timezone.utc).isoformat() if created else "",
            "Last upload": datetime.fromtimestamp(max(created) / 1000, tz=timezone.utc).isoformat() if created else "",
            "Newest video URL": _video_url(newest),
            "Video URLs": ",".join(_video_url(v) for v in vs),
        })
    rows.sort(key=lambda r: (-r["Videos"], -r["Total views"]))
    return rows


def sort_videos(videos, key="views", reverse=True):
    """Sort video: giá trị thiếu (None) xếp CUỐI (cả asc lẫn desc); hòa nhau
    thì giữ thứ tự gốc (sort ổn định = tie-break theo index gốc).

    Khớp quy tắc sortRows của tpt-grid-analytics.js (thiếu giá trị xếp cuối,
    hòa xếp theo index). Median baseline cho key standout chỉ tính 1 lần.
    """
    videos = list(videos or [])
    baseline_med = median([v.get("stats", {}).get("views", 0) or 0
                           for v in videos])
    stat_key = {"views": "views", "likes": "likes", "comments": "comments",
                "shares": "shares", "saves": "saves"}.get(key, "views")

    def _val(v):
        s = v.get("stats", {}) or {}
        if key == "upload date":
            return v.get("createdAt")
        if key == "duration":
            return v.get("duration")
        if key == "velocity":
            return velocity(v)["value"]
        if key == "standout":
            st = standout(v, baseline_med)
            return st["stars"] if st else 0
        return s.get(stat_key)

    present = [(i, v) for i, v in enumerate(videos) if _val(v) is not None]
    missing = [(i, v) for i, v in enumerate(videos) if _val(v) is None]
    # list.sort ổn định: hòa nhau giữ nguyên thứ tự index gốc.
    present.sort(key=lambda iv: _val(iv[1]), reverse=reverse)
    return [v for _, v in present + missing]


def filter_videos(videos, shop_only=False, ads=None, rising_only=False,
                  caption_contains="", date_from=None, date_to=None,
                  hashtag="", recent_by_id=None):
    """Lọc video. rising_only dựa trên rising() (3 căn cứ recent/peers/
    baseline) — KHÔNG dùng standout() (video standout chưa chắc rising và
    ngược lại). recent_by_id: dict videoId -> recent_velocity(...) để xét
    căn cứ recent; không có thì chỉ xét căn cứ baseline."""
    out = []
    med = median([v.get("stats", {}).get("views", 0) or 0 for v in videos or []])
    for v in videos or []:
        if shop_only and not v.get("shop"):
            continue
        if ads == "ads" and not v.get("ad"):
            continue
        if ads == "organic" and v.get("ad"):
            continue
        if rising_only:
            recent = (recent_by_id or {}).get(v.get("videoId"))
            if rising(v, med, recent=recent)["status"] != "rising":
                continue
        if caption_contains and caption_contains.lower() not in (v.get("caption") or "").lower():
            continue
        if hashtag and hashtag.lower() not in [h.lower() for h in v.get("hashtags", [])]:
            continue
        if date_from and (v.get("createdAt") or 0) < date_from:
            continue
        if date_to and (v.get("createdAt") or 0) > date_to:
            continue
        out.append(v)
    return out


def posting_heatmap(videos):
    """Heatmap 7 ngày x khung 3h: median views mỗi ô."""
    groups = defaultdict(list)
    for v in videos or []:
        ts = v.get("createdAt")
        if not ts:
            continue
        dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
        groups[(dt.weekday(), dt.hour // 3)].append(v.get("stats", {}).get("views", 0) or 0)
    return [{"weekday": wd, "slot_3h": s, "median_views": median(vals),
             "count": len(vals)} for (wd, s), vals in sorted(groups.items())]


def group_lift(videos, group_by="hashtag"):
    """lift hashtag/sound = median nhóm / median chung. Correlation, not causation."""
    overall = median([v.get("stats", {}).get("views", 0) or 0 for v in videos or []])
    groups = defaultdict(list)
    for v in videos or []:
        keys = v.get("hashtags", []) if group_by == "hashtag" else [v.get("music", {}).get("title", "")]
        for k in keys:
            if k:
                groups[k].append(v.get("stats", {}).get("views", 0) or 0)
    rows = []
    for k, vals in groups.items():
        m = median(vals)
        rows.append({"group": k, "median_views": m, "count": len(vals),
                     "lift": round(m / overall, 2) if overall else 0.0})
    rows.sort(key=lambda r: -r["lift"])
    return {"overall_median": overall, "rows": rows,
            "note": "Correlation, not causation — lift cao không chứng minh hashtag/sound gây ra view."}


def by_upload_date(videos, limit=120):
    """Tối đa 120 video mới nhất, gom theo ngày đăng."""
    vs = sorted([v for v in videos or [] if v.get("createdAt")],
                key=lambda v: -v["createdAt"])[:limit]
    groups = defaultdict(list)
    for v in vs:
        day = datetime.fromtimestamp(v["createdAt"] / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
        groups[day].append(v)
    return [{"date": d, "videos": len(vs_), "median_views": median([x.get("stats", {}).get("views", 0) or 0 for x in vs_])}
            for d, vs_ in sorted(groups.items(), reverse=True)]


def export_grid_csv(rows, path, keyword="", page_path=""):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    if not path:
        kw = f"-{keyword}" if keyword else ""
        path = f"tiktok-grid-{page_path or 'export'}{kw}-{stamp}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=GRID_COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in GRID_COLUMNS})
    return path


def competition_check(videos):
    """CHỈ đếm trên video đã load — ghi rõ phạm vi, không suy ra toàn TikTok."""
    total = len(videos or [])
    creators = len({v.get("author", {}).get("username") for v in videos or []})
    shop = sum(1 for v in videos or [] if v.get("shop"))
    ads = sum(1 for v in videos or [] if v.get("ad"))
    med = median([v.get("stats", {}).get("views", 0) or 0 for v in videos or []])
    return {
        "scope": "Chỉ đếm trên video đã load trong tool (không phải toàn TikTok).",
        "videos_loaded": total, "creators": creators,
        "shop_share": round(shop / total, 3) if total else 0.0,
        "ad_share": round(ads / total, 3) if total else 0.0,
        "median_views": med,
    }


def search_insights(videos, keyword=""):
    """Verdict Open/Competitive/Saturated — ngưỡng tự định nghĩa, minh bạch."""
    comp = competition_check(videos)
    fresh = 0
    now = time.time() * 1000
    for v in videos or []:
        if v.get("createdAt") and now - v["createdAt"] < 7 * 86400000:
            fresh += 1
    fresh_share = fresh / comp["videos_loaded"] if comp["videos_loaded"] else 0.0
    # Ngưỡng: Saturated nếu nhiều video + nhiều creator + shop/ad cao + ít fresh.
    if (comp["videos_loaded"] >= 100 and comp["creators"] >= 20
            and comp["shop_share"] >= 0.4 and fresh_share < 0.2):
        verdict = "Saturated"
    elif comp["videos_loaded"] >= 30 and comp["creators"] >= 8:
        verdict = "Competitive"
    else:
        verdict = "Open"
    return {
        "keyword": keyword, "verdict": verdict,
        "videos_loaded": comp["videos_loaded"], "creators": comp["creators"],
        "median_views": comp["median_views"],
        "fresh_7d_share": round(fresh_share, 3),
        "shop_share": comp["shop_share"], "ad_share": comp["ad_share"],
        "thresholds": ("Saturated: >=100 video, >=20 creator, shop>=40%, fresh<20%. "
                       "Competitive: >=30 video, >=8 creator. Còn lại: Open."),
        "scope": comp["scope"],
    }
