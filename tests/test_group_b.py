"""Test nhóm B (mục 2 + 7): top-videos, report, advisor, heatmap, KOC finder.

Dữ liệu mẫu TỰ TẠO, không dùng dữ liệu thật từ extension.
Chạy: python3 -m unittest discover -s tests -p "test_group_b.py" -v
"""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tiktok_tools.advisor import (NICHE_IDS, PRODUCTION_MODES, RETIRED_NICHE_IDS,
                                  TOPIC_IDS, TOPIC_TO_NICHES, advisor_suggest,
                                  suggest_niche, suggested_niches)
from tiktok_tools.channel import (KOC_FINDER_COLUMNS, golden_top3,
                                  heatmap_7x8, koc_finder_rows, koc_tier)
from tiktok_tools.report import build_channel_report
from tiktok_tools.top_videos import (format_top_videos, marketplace_links,
                                     top_videos_per_product)


def _ts(weekday, hour):
    """Timestamp ms của ngày trong tuần 2026-11-16 (Thứ 2) + offset, giờ UTC."""
    base = datetime(2026, 11, 16, tzinfo=timezone.utc)  # Thứ 2
    from datetime import timedelta
    return int((base + timedelta(days=weekday, hours=hour)).timestamp() * 1000)


def _video(vid, views, weekday=0, hour=9, caption="", hashtags=None,
           products=None, author="lamdepmoingay", shop=False):
    return {
        "videoId": vid,
        "caption": caption,
        "duration": 30,
        "createdAt": _ts(weekday, hour),
        "author": {"id": f"u_{author}", "username": author, "name": author},
        "stats": {"views": views, "likes": views // 10, "comments": 10,
                  "shares": 5, "saves": 8},
        "hashtags": hashtags or [],
        "products": products or [],
        "shop": shop,
        "ad": False,
    }


def _product(pid, title):
    return {"productId": pid, "title": title,
            "url": f"https://shop.tiktok.com/view/product/{pid}"}


SERUM = "1729000000001"
SUN = "1729000000002"


def sample_videos():
    return [
        _video("v1", 124000, 0, 9, "Serum vitamin C da sáng hẳn #skincare",
               ["skincare", "serumvitaminc"], [_product(SERUM, "Serum vitamin C sáng da 30ml")], shop=True),
        _video("v2", 80000, 0, 9, "Serum vitamin C review #skincare",
               ["skincare"], [_product(SERUM, "Serum vitamin C sáng da 30ml")], shop=True),
        _video("v3", 5000, 0, 9, "Serum mini #skincare",
               ["skincare"], [_product(SERUM, "Serum vitamin C sáng da 30ml")], shop=True),
        _video("v4", 90000, 2, 18, "Kem chống nắng nâng tông SPF50 #sunscreen",
               ["sunscreen"], [_product(SUN, "Kem chống nắng nâng tông SPF50")], shop=True),
        _video("v5", 30000, 2, 18, "Chống nắng đi biển #sunscreen",
               ["sunscreen"], [_product(SUN, "Kem chống nắng nâng tông SPF50")], shop=True),
        _video("v6", 2000, 5, 21, "Video không gắn sản phẩm", [], []),
    ]


class TestTopVideos(unittest.TestCase):
    def test_order_desc_and_top_n(self):
        res = top_videos_per_product(sample_videos(), top_n=2)
        self.assertEqual(len(res), 2)  # 2 sản phẩm
        serum = res[0]  # tổng views lớn hơn
        self.assertEqual(serum["product_id"], SERUM)
        self.assertEqual(serum["video_count"], 3)
        self.assertEqual(serum["total_views"], 124000 + 80000 + 5000)
        top = serum["top_videos"]
        self.assertEqual(len(top), 2)
        self.assertEqual([v["videoId"] for v in top], ["v1", "v2"])
        self.assertGreater(top[0]["views"], top[1]["views"])
        self.assertEqual(top[0]["author"], "lamdepmoingay")
        self.assertIn("video/v1", top[0]["url"])

    def test_top_n_1(self):
        res = top_videos_per_product(sample_videos(), top_n=1)
        self.assertTrue(all(len(r["top_videos"]) == 1 for r in res))

    def test_marketplace_links(self):
        links = marketplace_links("Serum vitamin C sáng da 30ml")
        self.assertEqual(set(links), {"shopee", "lazada", "1688"})
        self.assertIn("shopee.vn/search?keyword=", links["shopee"])
        self.assertIn("lazada.vn/catalog/?q=", links["lazada"])
        self.assertIn("s.1688.com", links["1688"])
        # Tên đã url-encode, không còn khoảng trắng thô.
        self.assertNotIn(" ", links["shopee"])
        self.assertEqual(marketplace_links(""), {})
        # Bỏ [...] / (...) trong tên.
        links2 = marketplace_links("Serum [HOT] vitamin C (30ml)")
        self.assertNotIn("HOT", links2["shopee"])
        self.assertNotIn("30ml", links2["shopee"])

    def test_format_terminal(self):
        text = format_top_videos(top_videos_per_product(sample_videos(), top_n=1))
        self.assertIn("Serum vitamin C", text)
        self.assertIn("124,000 views", text)
        self.assertIn("shopee", text)


class TestReport(unittest.TestCase):
    def test_html_contains_sections(self):
        html = build_channel_report(sample_videos(), "lamdepmoingay", 120000)
        self.assertIn("lamdepmoingay", html)
        self.assertIn("KOC", html)
        self.assertIn("Health", html)
        self.assertIn("Golden hours", html)
        self.assertIn("Heatmap", html)
        self.assertIn("Top 5 video", html)
        self.assertIn("Top 5 sản phẩm", html)
        # Top video + top sản phẩm có mặt.
        self.assertIn("Serum vitamin C", html)
        self.assertIn("Kem chống nắng", html)
        self.assertIn("v1", html)
        # Heatmap: có cell level, ghi rõ mức là của tool.
        self.assertIn("lv", html)
        self.assertIn("của tool", html)
        # Không CDN.
        self.assertNotIn("http://", html.replace("https://www.tiktok.com", ""))
        self.assertNotIn("cdn", html.lower())

    def test_html_escapes_caption(self):
        vids = sample_videos()
        vids[0]["caption"] = "<script>alert(1)</script> serum"
        html = build_channel_report(vids, "lamdepmoingay", 0)
        self.assertNotIn("<script>alert", html)
        self.assertIn("&lt;script&gt;", html)


class TestAdvisor(unittest.TestCase):
    def test_taxonomy_counts(self):
        self.assertEqual(len(NICHE_IDS), 33)
        self.assertEqual(len(set(NICHE_IDS)), 33)
        self.assertEqual(len(TOPIC_IDS), 13)
        self.assertEqual(len(set(TOPIC_IDS)), 13)
        self.assertEqual(len(PRODUCTION_MODES), 5)
        self.assertEqual(len(RETIRED_NICHE_IDS), 7)
        # Niche nghỉ không nằm trong 33 niche hiện hành.
        self.assertFalse(set(RETIRED_NICHE_IDS) & set(NICHE_IDS))

    def test_topic_mapping_known_facts(self):
        # Báo cáo C: fashion lớn nhất (12 niche); lifestyle_vlog và
        # entertainment map tới rỗng.
        self.assertEqual(len(TOPIC_TO_NICHES["fashion"]), 12)
        self.assertEqual(TOPIC_TO_NICHES["lifestyle_vlog"], [])
        self.assertEqual(TOPIC_TO_NICHES["entertainment"], [])
        # Mọi niche trong map đều thuộc 33 niche.
        for ns in TOPIC_TO_NICHES.values():
            self.assertTrue(set(ns) <= set(NICHE_IDS))

    def test_suggested_niches(self):
        niches = suggested_niches(["fashion", "pets"])
        self.assertIn("women", niches)
        self.assertIn("pets", niches)
        self.assertEqual(len(niches), len(set(niches)))
        self.assertEqual(suggested_niches(["lifestyle_vlog"]), [])

    def test_suggest_niche_from_videos(self):
        res = suggest_niche(sample_videos())
        self.assertTrue(res)
        # Video skincare/serum -> niche beauty đứng đầu.
        self.assertEqual(res[0]["niche"], "beauty")
        self.assertIn("skincare", res[0]["evidence"])
        self.assertEqual(suggest_niche([]), [])

    def test_advisor_suggest_shape(self):
        res = advisor_suggest(sample_videos())
        self.assertTrue(res["niches"])
        self.assertTrue(res["topics"])
        self.assertEqual(len(res["production_modes"]), 5)
        self.assertIn("tool", res["note"])


class TestHeatmapGolden(unittest.TestCase):
    def test_heatmap_shape_and_levels(self):
        h = heatmap_7x8(sample_videos())
        self.assertEqual(len(h["cells"]), 7)
        for row in h["cells"]:
            self.assertEqual(len(row), 8)
            for c in row:
                self.assertIn(c["level"], [0, 1, 2, 3, 4])
        # Ô Thứ 2 09:00 (slot 3) có 3 video -> level >= 1.
        self.assertEqual(h["cells"][0][3]["video_count"], 3)
        self.assertGreaterEqual(h["cells"][0][3]["level"], 1)
        # Ô trống -> level 0.
        self.assertEqual(h["cells"][1][0]["video_count"], 0)
        self.assertEqual(h["cells"][1][0]["level"], 0)

    def test_heatmap_empty(self):
        h = heatmap_7x8([])
        self.assertEqual(len(h["cells"]), 7)
        self.assertTrue(all(c["level"] == 0
                            for row in h["cells"] for c in row))

    def test_golden_top3(self):
        g = golden_top3(sample_videos())
        self.assertLessEqual(len(g), 3)
        self.assertEqual(g[0]["strength"], "strong")
        self.assertTrue(all(x["strength"] == "good" for x in g[1:]))
        meds = [x["median_views"] for x in g]
        self.assertEqual(meds, sorted(meds, reverse=True))
        self.assertEqual(golden_top3([]), [])


class TestKocTier(unittest.TestCase):
    def test_boundaries(self):
        cases = [(999, "below"), (1000, "nano"), (9999, "nano"),
                 (10000, "micro"), (99999, "micro"), (100000, "mid"),
                 (999999, "mid"), (1000000, "macro"), (0, "below")]
        for followers, want in cases:
            with self.subTest(followers=followers):
                self.assertEqual(koc_tier(followers), want)


class TestKocFinderRows(unittest.TestCase):
    def test_rows_12_columns(self):
        vids = sample_videos()
        channels = [
            {"username": "lamdepmoingay", "followers": 120000, "videos": vids},
            {"username": "nho123", "followers": 500, "videos": vids[:1]},
        ]
        rows = koc_finder_rows(channels)
        self.assertEqual(len(rows), 2)
        for r in rows:
            self.assertEqual(list(r.keys()), KOC_FINDER_COLUMNS)
            self.assertEqual(len(r), 12)
        big = rows[0]
        self.assertEqual(big["tier"], "mid")
        self.assertEqual(big["video_count"], 6)
        self.assertEqual(big["shop_video_count"], 5)
        self.assertEqual(big["total_views"], sum(
            v["stats"]["views"] for v in vids))
        self.assertEqual(big["typical_views"], big["median_views"])
        self.assertTrue(big["golden_hour"])  # có video -> có golden hour
        small = rows[1]
        self.assertEqual(small["tier"], "below")
        self.assertEqual(small["video_count"], 1)

    def test_empty_channel(self):
        rows = koc_finder_rows([{"username": "trong", "followers": 0, "videos": []}])
        self.assertEqual(rows[0]["tier"], "below")
        self.assertEqual(rows[0]["golden_hour"], "")


if __name__ == "__main__":
    unittest.main()
