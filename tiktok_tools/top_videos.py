"""Top video theo sản phẩm + link 3 sàn — code CỦA TOOL NÀY.

- Gom video theo sản phẩm bằng ``group_videos_by_product`` từ
  ``products.py`` (chỉ import, không sửa), xếp theo views giảm dần.
- Link 3 sàn là LINK TÌM KIẾM công khai theo tên sản phẩm (url-encode),
  KHÔNG phải link affiliate, không gắn tracking: Shopee / Lazada / 1688.
  Cách làm sạch tên (bỏ ``[...]`` / ``(...)``, cắt 80 ký tự) theo ý tưởng
  của extension (báo cáo B §8d) — URL search thì tự định nghĩa theo
  dạng search công khai của từng sàn.
"""
from __future__ import annotations

import re
import urllib.parse

from .products import group_videos_by_product

MARKETPLACES = ("shopee", "lazada", "1688")


def _clean_query(name):
    """Tên sản phẩm -> từ khóa tìm kiếm: bỏ [...] / (...) / [...], cắt 80 ký tự."""
    q = (name or "").strip()
    q = re.sub(r"\[[^\]]*\]|\([^)]*\)|〔[^〕]*〕", "", q)
    q = re.sub(r"\s+", " ", q).strip()
    return q[:80]


def marketplace_links(product_name):
    """3 link tìm kiếm Shopee / Lazada / 1688 theo tên sản phẩm.

    Trả về dict {shopee, lazada, 1688}; tên rỗng -> dict rỗng.
    Đây là link tìm kiếm, KHÔNG phải link affiliate.
    """
    q = _clean_query(product_name)
    if not q:
        return {}
    enc = urllib.parse.quote(q)
    return {
        "shopee": f"https://shopee.vn/search?keyword={enc}",
        "lazada": f"https://lazada.vn/catalog/?q={enc}",
        "1688": f"https://s.1688.com/selloffer/offer_search.htm?keywords={enc}&charset=utf8",
    }


def _video_url(video):
    username = (video.get("author") or {}).get("username", "")
    return f"https://www.tiktok.com/@{username}/video/{video.get('videoId', '')}"


def _video_summary(video):
    stats = video.get("stats") or {}
    return {
        "videoId": video.get("videoId", ""),
        "views": stats.get("views", 0) or 0,
        "caption": video.get("caption", ""),
        "url": _video_url(video),
        "author": (video.get("author") or {}).get("username", ""),
    }


def top_videos_per_product(videos, top_n=3):
    """Mỗi sản phẩm kèm top N video nhiều view nhất.

    videos: list video đã chuẩn hóa (như ``normalize.py`` trả về).
    Trả về list dict, xếp theo tổng views của sản phẩm giảm dần:
    {product_id, title, url, video_count, total_views, median_views,
     top_videos: [{videoId, views, caption, url, author}], links: {...}}.
    """
    from .scoring import median

    grouped = group_videos_by_product(videos)
    out = []
    for pid, vs in grouped.items():
        ranked = sorted(
            vs,
            key=lambda v: (v.get("stats") or {}).get("views", 0) or 0,
            reverse=True,
        )
        # Title/URL lấy từ video đầu tiên có ghi đúng product id này.
        title, url = "", ""
        for v in vs:
            for p in v.get("products") or []:
                if (p.get("productId") or p.get("title")) == pid:
                    title = p.get("title") or ""
                    url = p.get("url") or ""
                    break
            if title or url:
                break
        views = [(v.get("stats") or {}).get("views", 0) or 0 for v in vs]
        out.append({
            "product_id": pid,
            "title": title or pid,
            "url": url,
            "video_count": len(vs),
            "total_views": sum(views),
            "median_views": median(views),
            "top_videos": [_video_summary(v) for v in ranked[:top_n]],
            "links": marketplace_links(title or pid),
        })
    out.sort(key=lambda r: -r["total_views"])
    return out


def format_top_videos(result):
    """In terminal dạng dễ đọc."""
    lines = []
    for r in result or []:
        lines.append(
            f"== {r['title']} | {r['video_count']} video | "
            f"tổng {r['total_views']:,} views | median {int(r['median_views']):,}")
        for i, v in enumerate(r["top_videos"], 1):
            cap = (v["caption"] or "").replace("\n", " ")[:100]
            lines.append(f"  {i}. [{v['views']:,} views] @{v['author']} — {cap}")
            lines.append(f"     {v['url']}")
        links = r.get("links") or {}
        if links:
            lines.append("  Link tìm kiếm (không phải affiliate):")
            for name in MARKETPLACES:
                if links.get(name):
                    lines.append(f"    {name}: {links[name]}")
    return "\n".join(lines) if lines else "Không có video gắn sản phẩm nào."


def print_top_videos(videos, top_n=3):
    """Gom + in ra terminal. Trả về kết quả (list dict) để dùng tiếp."""
    result = top_videos_per_product(videos, top_n=top_n)
    print(format_top_videos(result))
    return result
