"""Scoring — công thức CỦA TOOL NÀY, viết minh bạch, không phải của gốc.

- Baseline = MEDIAN views (không dùng mean — mean bị video viral kéo lệch).
- Velocity = views/giờ (video <48h) hoặc views/ngày (video cũ).
- Recent velocity = tăng view giữa 2 lần snapshot cùng 1 video (tracking local),
  khớp TPTMetrics.recentVelocity: cần snapshot cách nhau >= 1h, trả None khi
  view giảm hoặc không có snapshot nào cách đủ xa.
- ER = (like+comment+share+save)/views*100, hiển thị per 100 views;
  kèm Like%/Comment%/Share%/Save% riêng.
- Standout 3 cấp theo hằng số [2, 5, 10].
- Rising có 3 căn cứ recent/peers/baseline; nhãn Rising chỉ là dấu hiệu
  xem kỹ, không phải kết luận.
- Unusual 4 lý do: low-er, likes-per-comment-high/low, low-reach.
- Win-check: 11 tiêu chí / 4 nhóm, điểm dạng khoảng low-high.
"""
from __future__ import annotations

import statistics
import time

STANDOUT_THRESHOLDS = [2, 5, 10]  # 2x -> Standout, 5x -> Big, 10x -> Breakout


def median(values):
    vals = [v for v in values if v is not None]
    return float(statistics.median(vals)) if vals else 0.0


def _stats(v):
    s = v.get("stats", {}) if isinstance(v, dict) else {}
    return {k: s.get(k, 0) or 0 for k in ("views", "likes", "comments", "shares", "saves")}


def engagement_rate(video):
    """ER + tỉ lệ từng loại, per 100 views."""
    s = _stats(video)
    views = s["views"] or 0
    total = s["likes"] + s["comments"] + s["shares"] + s["saves"]
    def pct(n):
        return round(n / views * 100, 2) if views else 0.0
    return {
        "er": pct(total),
        "like_pct": pct(s["likes"]),
        "comment_pct": pct(s["comments"]),
        "share_pct": pct(s["shares"]),
        "save_pct": pct(s["saves"]),
        "per_100_views": round(total / views * 100, 2) if views else 0.0,
    }


def velocity(video, now_ms=None):
    """views/giờ nếu <48h, views/ngày nếu cũ hơn."""
    s = _stats(video)
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    created = video.get("createdAt") or 0
    age_h = max((now_ms - created) / 3600000.0, 0.25) if created else 0
    if not created or age_h <= 0:
        return {"value": 0.0, "unit": "views/hour", "age_hours": 0.0}
    if age_h < 48:
        return {"value": round(s["views"] / age_h, 1), "unit": "views/hour",
                "age_hours": round(age_h, 1)}
    return {"value": round(s["views"] / (age_h / 24), 1), "unit": "views/day",
            "age_hours": round(age_h, 1)}


def recent_velocity(snapshots):
    """Tăng view giữa 2 snapshot của cùng 1 video (khớp TPTMetrics.recentVelocity).

    Lấy snapshot mới nhất, đi ngược tìm snapshot đầu tiên cách >= 1 giờ
    (3600 s — ``taken_at`` của tool tính bằng giây). Trả None khi:
    - < 2 snapshot hợp lệ (cần ``views > 0`` và ``taken_at`` là số), hoặc
    - không có snapshot nào cách snapshot mới nhất >= 1h, hoặc
    - view GIẢM (không tính velocity âm).
    Còn lại trả {"value": views/giờ, "unit", "status": "ok",
    "delta_views", "hours", "from", "to"}.
    """
    snaps = sorted(
        [s for s in snapshots or []
         if isinstance(s.get("views"), (int, float)) and s.get("views") > 0
         and isinstance(s.get("taken_at"), (int, float))],
        key=lambda x: x.get("taken_at", 0))
    if len(snaps) < 2:
        return None
    latest = snaps[-1]
    earlier = None
    for s in reversed(snaps[:-1]):
        if latest["taken_at"] - s["taken_at"] >= 3600:
            earlier = s
            break
    if earlier is None:
        return None
    dv = latest["views"] - earlier["views"]
    if dv < 0:
        return None
    dt_h = (latest["taken_at"] - earlier["taken_at"]) / 3600.0
    return {"value": round(dv / dt_h, 1), "unit": "views/hour",
            "status": "ok", "delta_views": dv, "hours": round(dt_h, 2),
            "from": earlier["taken_at"], "to": latest["taken_at"]}


def standout(video, baseline_median):
    """3 cấp theo [2,5,10]. Trả về None nếu không standout."""
    views = _stats(video)["views"]
    if not baseline_median or not views:
        return None
    ratio = views / baseline_median
    if ratio >= 10:
        return {"level": "Breakout", "stars": 3, "ratio": round(ratio, 1)}
    if ratio >= 5:
        return {"level": "Big standout", "stars": 2, "ratio": round(ratio, 1)}
    if ratio >= 2:
        return {"level": "Standout", "stars": 1, "ratio": round(ratio, 1)}
    return None


def rising(video, baseline_median, recent=None, peer_median=None):
    """Rising: 3 căn cứ recent/peers/baseline. Chỉ là dấu hiệu xem kỹ."""
    note = "Rising là dấu hiệu xem kỹ, không phải kết luận."
    vel = velocity(video)
    if recent and recent.get("status") == "ok" and recent.get("value", 0) > 0:
        # Tăng nhanh hơn baseline velocity (ước lượng views/giờ trung bình).
        return {"status": "rising", "basis": "recent",
                "recent_velocity": recent["value"], "note": note}
    if peer_median and _stats(video)["views"] >= 2 * peer_median:
        return {"status": "rising", "basis": "peers", "note": note}
    if baseline_median and _stats(video)["views"] >= 2 * baseline_median:
        return {"status": "rising", "basis": "baseline", "note": note}
    if not baseline_median and not peer_median:
        return {"status": "insufficient", "basis": "none", "note": note}
    if vel["value"] == 0:
        return {"status": "off", "basis": "none", "note": note}
    return {"status": "none", "basis": "none", "note": note}


def unusual(video, baseline_median, channel_median=None):
    """4 lý do bất thường. Trả về list (có thể rỗng)."""
    s = _stats(video)
    er = engagement_rate(video)
    reasons = []
    views = s["views"]
    if views and er["er"] < 1.0:
        reasons.append("low-er")
    lpc = s["likes"] / s["comments"] if s["comments"] else 0
    if s["comments"] and lpc > 50:
        reasons.append("likes-per-comment-high")
    if s["comments"] and lpc < 2:
        reasons.append("likes-per-comment-low")
    ref = channel_median or baseline_median
    if ref and views and views < 0.2 * ref:
        reasons.append("low-reach")
    return reasons


# ---------------------------------------------------------------- win-check
# 11 tiêu chí / 4 nhóm. Mỗi tiêu chí: good / mid / bad / unknown.
# Điểm hiển thị dạng khoảng low-high: unknown tính 0 ở low, 1 ở high.
WIN_CRITERIA = [
    ("Demand", "evidence", "Có bằng chứng nhu cầu (video/sản phẩm đã có lượt xem, tìm kiếm)"),
    ("Demand", "current", "Nhu cầu còn hiện tại (video mới vẫn có view)"),
    ("Demand", "repeat", "Nhu cầu lặp lại (nhiều video khác nhau cùng bán 1 sản phẩm)"),
    ("Economics", "perOrder", "Hoa hồng mỗi đơn đủ lớn"),
    ("Economics", "rate", "Tỉ lệ hoa hồng hợp lý"),
    ("Economics", "price", "Giá bán trong khoảng dễ chốt"),
    ("Economics", "stability", "Số đã bán / giá ổn định, không tụt đột ngột"),
    ("Quality&shop", "rating", "Đánh giá sản phẩm/shop tốt (nếu có dữ liệu)"),
    ("Quality&shop", "shop", "Shop uy tín / có lịch sử bán"),
    ("Content", "reach", "Nội dung đạt reach (median view của video quảng bá)"),
    ("Content", "spread", "Nội dung lan tỏa (nhiều creator cùng làm)"),
]


def _grade(value, good_at, mid_at, higher_better=True):
    if value is None:
        return "unknown"
    ok = value >= good_at if higher_better else value <= good_at
    mid = value >= mid_at if higher_better else value <= mid_at
    if ok:
        return "good"
    if mid:
        return "mid"
    return "bad"


def win_check(product, videos, snapshots=None, now_ms=None):
    """product: dict có priceMin/priceMax/commissionRate/sold/rating/shop_rating...
    videos: list video quảng bá sản phẩm đó (video quảng cáo bị LOẠI khỏi điểm).
    """
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    organic = [v for v in videos or [] if not v.get("ad")]
    ads = len(videos or []) - len(organic)
    views = [_stats(v)["views"] for v in organic]
    med = median(views)
    sold = product.get("sold") or 0
    price = product.get("priceMin") or product.get("price") or 0
    rate = product.get("commissionRate") or 0
    per_order = (price * rate / 100.0) if price and rate else None

    vals = {
        "evidence": len(organic),
        "current": med,
        "repeat": len(organic),
        "perOrder": per_order,
        "rate": rate if rate else None,
        "price": price if price else None,
        "stability": None,  # cần 2 snapshot mới đánh giá được
        "rating": product.get("rating"),
        "shop": product.get("shopRating") or product.get("shop_rating"),
        "reach": med,
        "spread": len({v.get("author", {}).get("username") for v in organic}),
    }
    grades = {
        "evidence": _grade(vals["evidence"], 5, 2),
        "current": _grade(vals["current"], 10000, 2000),
        "repeat": _grade(vals["repeat"], 5, 2),
        "perOrder": _grade(vals["perOrder"], 20000, 8000),
        "rate": _grade(vals["rate"], 10, 6),
        "price": _grade(vals["price"], 300000, 500000, higher_better=False),
        "stability": "unknown",
        "rating": _grade(vals["rating"], 4.5, 4.0),
        "shop": _grade(vals["shop"], 4.5, 4.0),
        "reach": _grade(vals["reach"], 10000, 2000),
        "spread": _grade(vals["spread"], 5, 2),
    }
    # Snapshot: số đã bán giảm -> stability bad; dữ liệu cũ >1 ngày -> stale.
    warnings = []
    snaps = snapshots or []
    if len(snaps) >= 2:
        s0, s1 = sorted(snaps, key=lambda x: x.get("taken_at", 0))[-2:]
        if (s1.get("sold") or 0) < (s0.get("sold") or 0):
            warnings.append("sold giảm so với lần đọc trước (unusual)")
            grades["stability"] = "bad"
        elif (s1.get("sold") or 0) > (s0.get("sold") or 0):
            grades["stability"] = "good"
    if snaps:
        last = max(s.get("taken_at", 0) for s in snaps)
        if now_ms - last * 1000 > 86400 * 1000:
            warnings.append("số liệu cũ >1 ngày")
    if product.get("stock") == 0:
        warnings.append("cảnh báo hết hàng")
    if product.get("commissionCut"):
        warnings.append("hoa hồng bị cắt")
    if ads:
        warnings.append(f"{ads} video quảng cáo KHÔNG tính vào điểm")

    score_map = {"good": 1.0, "mid": 0.5, "bad": 0.0, "unknown": None}
    low = high = 0.0
    for _, key, _ in WIN_CRITERIA:
        g = grades[key]
        v = score_map[g]
        low += 0.0 if v is None else v
        high += 1.0 if v is None else v
    n = len(WIN_CRITERIA)
    low_pct, high_pct = round(low / n * 100), round(high / n * 100)
    mid = (low_pct + high_pct) / 2
    band = ("Very good" if mid >= 80 else "Good" if mid >= 60 else
            "Fair" if mid >= 40 else "Poor" if mid >= 20 else "Very poor")
    verdict = ("Go" if mid >= 70 and low_pct >= 50 else
               "Try" if mid >= 50 else "Watch" if mid >= 30 else "Skip")
    return {
        "criteria": [{"group": g, "key": k, "label": label, "grade": grades[k]}
                     for g, k, label in WIN_CRITERIA],
        "score_low": low_pct, "score_high": high_pct,
        "band": band, "verdict": verdict,
        "organic_videos": len(organic), "ad_videos_excluded": ads,
        "warnings": warnings,
    }
