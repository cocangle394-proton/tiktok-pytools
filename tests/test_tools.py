"""Test bộ tool — dữ liệu mẫu TỰ TẠO, không dùng dữ liệu thật từ extension.
Chạy: python3 -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tiktok_tools import normalize_aweme, normalize_many
from tiktok_tools.batch import scan_channels
from tiktok_tools.channel import channel_stats, golden_hours, koc_score
from tiktok_tools.comments import classify_comment, classify_many
from tiktok_tools.download import (CooldownRegistry, DownloadError,
                                   sanitize_filename, validate_url)
from tiktok_tools.normalize import normalize_aweme as norm
from tiktok_tools.parse_html import parse_html_file
from tiktok_tools.products import (GRID_COLUMNS, competition_check,
                                   export_grid_csv, grid_rows, hunter_rank,
                                   product_numbers, search_insights)
from tiktok_tools.providers import (ProviderBlocked, parse_tikmate_response,
                                    parse_tikwm_response)
from tiktok_tools.scoring import (engagement_rate, median, rising, standout,
                                  unusual, velocity, win_check)
from tiktok_tools.scripts import build_script
from tiktok_tools.store import Store, trim_library_item

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def load_sample():
    return json.loads((DATA / "sample_videos.json").read_text())["videos"]


def load_products():
    return json.loads((DATA / "sample_products.json").read_text())["products"]


class TestNormalize(unittest.TestCase):
    def test_stats_v2_priority(self):
        raw = {"id": "1", "desc": "x" * 5, "createTime": 1764000000,
               "statistics": {"playCount": 100, "diggCount": 10},
               "statisticsV2": {"playCount": 123, "diggCount": 12,
                                "commentCount": 3, "shareCount": 4,
                                "collectCount": 5},
               "video": {"duration": 30, "playAddr": {"urlList": ["https://a/b.mp4"]}},
               "author": {"uniqueId": "u1", "nickname": "U"}}
        v = norm(raw)
        self.assertEqual(v["stats"]["views"], 123)
        self.assertEqual(v["stats"]["likes"], 12)
        self.assertEqual(v["videoId"], "1")

    def test_caption_truncated_and_anchor_product(self):
        raw = {"id": "2", "desc": "y" * 25000, "createTime": 1764000000,
               "statistics": {"playCount": 10},
               "video": {"duration": 10},
               "author": {"uniqueId": "u"},
               "anchors": [{"type": 33, "title": "Serum",
                            "extra": {"productId": "1729000000001"}}]}
        v = norm(raw)
        self.assertEqual(len(v["caption"]), 20000)
        self.assertEqual(v["products"][0]["productId"], "1729000000001")
        self.assertTrue(v["shop"])

    def test_parse_html_sample(self):
        videos = parse_html_file(str(DATA / "sample_page.html"))
        self.assertEqual(len(videos), 2)
        self.assertEqual(videos[0]["stats"]["views"], 124000)
        self.assertEqual(videos[0]["products"][0]["productId"], "1729000000001")


class TestScoring(unittest.TestCase):
    def setUp(self):
        self.videos = load_sample()

    def test_median_not_mean(self):
        self.assertEqual(median([1, 2, 100]), 2)

    def test_velocity_young_vs_old(self):
        now = 1764500000000
        young = {"createdAt": now - 10 * 3600000, "stats": {"views": 10000}}
        old = {"createdAt": now - 10 * 86400000, "stats": {"views": 10000}}
        self.assertEqual(velocity(young, now)["unit"], "views/hour")
        self.assertEqual(velocity(old, now)["unit"], "views/day")
        self.assertAlmostEqual(velocity(young, now)["value"], 1000.0)

    def test_engagement(self):
        v = {"stats": {"views": 1000, "likes": 50, "comments": 10,
                       "shares": 5, "saves": 5}}
        er = engagement_rate(v)
        self.assertEqual(er["er"], 7.0)
        self.assertEqual(er["like_pct"], 5.0)

    def test_standout_tiers(self):
        med = median([v["stats"]["views"] for v in self.videos])
        big = {"stats": {"views": int(med * 11)}}
        self.assertEqual(standout(big, med)["level"], "Breakout")
        self.assertEqual(standout(big, med)["stars"], 3)
        self.assertIsNone(standout({"stats": {"views": int(med)}}, med))

    def test_rising_note(self):
        r = rising(self.videos[0], median([v["stats"]["views"] for v in self.videos]))
        self.assertIn("không phải kết luận", r["note"])

    def test_unusual(self):
        low = {"stats": {"views": 100, "likes": 0, "comments": 0,
                         "shares": 0, "saves": 0}}
        self.assertIn("low-er", unusual(low, 10000))

    def test_win_check(self):
        from tiktok_tools.products import group_videos_by_product
        grouped = group_videos_by_product(self.videos)
        products = load_products()
        w = win_check(products[0], grouped[products[0]["id"]])
        self.assertEqual(len(w["criteria"]), 11)
        self.assertIn(w["verdict"], ("Go", "Try", "Watch", "Skip"))
        self.assertIn(w["band"], ("Very good", "Good", "Fair", "Poor", "Very poor"))
        self.assertLessEqual(w["score_low"], w["score_high"])


class TestChannel(unittest.TestCase):
    def test_channel_and_koc(self):
        videos = load_sample()
        st = channel_stats(videos, 120000)
        self.assertEqual(st["video_count"], 12)
        self.assertGreater(st["typical_views"], 0)
        koc = koc_score(videos, 120000)
        self.assertTrue(0 <= koc["total"] <= 100)
        self.assertEqual(set(koc["parts"]), {"reach", "engagement", "consistency", "shop"})

    def test_golden_hours_sorted(self):
        rows = golden_hours(load_sample())
        self.assertTrue(rows)
        meds = [r["median_views"] for r in rows]
        self.assertEqual(meds, sorted(meds, reverse=True))


class TestComments(unittest.TestCase):
    def test_vietnamese_and_ascii_fold(self):
        self.assertEqual(classify_comment("Giá bao nhiêu vậy shop?")["intent"], "Price")
        self.assertEqual(classify_comment("Gia bao nhieu, ib tu van")["intent"], "Price")
        self.assertEqual(classify_comment("Mua ở đâu vậy?")["intent"], "WhereToBuy")
        self.assertEqual(classify_comment("Còn hàng không shop?")["intent"], "Stock")

    def test_custom_keywords(self):
        r = classify_comment("Cho xin mã giảm giá", {"Price": ["mã giảm giá"]})
        self.assertEqual(r["intent"], "Price")
        self.assertIn("note", r)


class TestProducts(unittest.TestCase):
    def test_hunter_rank(self):
        from tiktok_tools.products import group_videos_by_product
        videos = load_sample()
        ranked = hunter_rank(load_products(), group_videos_by_product(videos))
        self.assertEqual(len(ranked), 6)
        self.assertEqual(ranked[0]["rank"], 1)
        self.assertIn(ranked[0]["level"], ("rising-fast", "rising", "spotted"))
        self.assertTrue(0 <= ranked[0]["heat"] <= 5)

    def test_product_numbers_measuring(self):
        p = load_products()[0]
        r = product_numbers(p, [{"sold": 100, "taken_at": 1764000000}])
        self.assertEqual(r["freshness"], "measuring")
        self.assertIsNone(r["sales_per_day"])
        r2 = product_numbers(p, [{"sold": 100, "taken_at": 1764000000},
                                 {"sold": 124, "taken_at": 1764000000 + 86400}])
        self.assertEqual(r2["sales_per_day"], 24.0)
        self.assertIn("trần thị trường", r2["note"])

    def test_grid_23_columns_and_export(self):
        rows = grid_rows(load_sample())
        self.assertEqual(len(GRID_COLUMNS), 23)
        self.assertEqual(set(rows[0].keys()), set(GRID_COLUMNS))
        with tempfile.TemporaryDirectory() as d:
            path = export_grid_csv(rows, os.path.join(d, "tiktok-grid-test.csv"))
            self.assertTrue(os.path.exists(path))

    def test_competition_and_search_scope(self):
        c = competition_check(load_sample())
        self.assertIn("Chỉ đếm trên video đã load", c["scope"])
        s = search_insights(load_sample(), keyword="serum")
        self.assertIn(s["verdict"], ("Open", "Competitive", "Saturated"))


class TestStore(unittest.TestCase):
    def test_dedup_and_playlist(self):
        store = Store(":memory:")
        v = load_sample()[0]
        store.upsert_video(v)
        store.upsert_video(v)
        self.assertEqual(store.count_videos(), 1)
        pid = store.create_playlist("test")
        store.add_to_playlist(pid, v)
        store.add_to_playlist(pid, v)  # dedup, không tăng
        self.assertEqual(len(store.get_playlist(pid)), 1)
        store.add_snapshot("video", v["videoId"], views=100, taken_at=1000)
        store.add_snapshot("video", v["videoId"], views=130, taken_at=1000 + 3600)
        snaps = store.snapshots_for("video", v["videoId"])
        self.assertEqual(len(snaps), 2)
        store.close()

    def test_trim_library(self):
        t = trim_library_item("x" * 300, "y" * 5000, [f"h{i}" for i in range(40)])
        self.assertEqual(len(t["title"]), 200)
        self.assertEqual(len(t["caption"]), 4000)
        self.assertEqual(len(t["hashtags"]), 30)

    def test_export_csv(self):
        store = Store(":memory:")
        for v in load_sample():
            store.upsert_video(v)
        with tempfile.TemporaryDirectory() as d:
            path = store.export_csv("videos", os.path.join(d, "videos.csv"))
            self.assertTrue(os.path.getsize(path) > 0)
        store.close()


class TestDownloadProviders(unittest.TestCase):
    def test_sanitize_reserved(self):
        self.assertEqual(sanitize_filename("con.mp4"), "_con.mp4")
        self.assertEqual(sanitize_filename("video .mp4"), "video.mp4")
        self.assertEqual(sanitize_filename(""), "video.mp4")
        self.assertEqual(sanitize_filename("a/b.mp4"), "a_b.mp4")

    def test_validate_url(self):
        self.assertTrue(validate_url("https://v16.tiktokcdn.com/a.mp4"))
        with self.assertRaises(DownloadError):
            validate_url("http://v16.tiktokcdn.com/a.mp4")
        with self.assertRaises(DownloadError):
            validate_url("https://evil.example.com/a.mp4")

    def test_cooldown_blocks(self):
        reg = CooldownRegistry(block_seconds=3600)
        reg.record_denial("tikwm")
        self.assertTrue(reg.is_blocked("tikwm"))
        with self.assertRaises(ProviderBlocked):
            reg.check("tikwm")

    def test_parse_tikwm_fields(self):
        r = parse_tikwm_response({"code": 0, "data": {"play": "https://x/play.mp4",
                                                      "hdplay": "https://x/hd.mp4",
                                                      "title": "t"}})
        self.assertEqual(r["video_url"], "https://x/play.mp4")
        r2 = parse_tikwm_response({"data": {"playAddr": "https://x/a.mp4"}})
        self.assertEqual(r2["video_url"], "https://x/a.mp4")

    def test_parse_tikmate_token(self):
        r = parse_tikmate_response({"data": {"token": "tok123"}}, "7510000000000001")
        self.assertEqual(r["video_url"],
                         "https://tikmate.app/download/tok123/7510000000000001.mp4")
        self.assertIn("_hd.mp4", r["hd_url"])


class TestBatchScripts(unittest.TestCase):
    def test_batch_max_500(self):
        store = Store(":memory:")
        with self.assertRaises(ValueError):
            scan_channels([{"username": f"u{i}"} for i in range(501)],
                          store, lambda ch: [])
        store.close()

    def test_batch_scan_growth_none_first(self):
        store = Store(":memory:")
        videos = load_sample()
        by_author = {}
        for v in videos:
            by_author.setdefault(v["author"]["username"], []).append(v)
        res = scan_channels([{"username": "lamdepmoingay", "followers": 120000}],
                            store, lambda ch: by_author.get(ch["username"], []))
        self.assertEqual(res[0]["growth_pct_vs_prev_scan"], None)
        store.close()

    def test_script_structure(self):
        s = build_script(load_products()[0], load_sample(), ["Giá bao nhiêu?"])
        self.assertEqual(len(s["hooks"]), 3)
        self.assertEqual(len(s["scripts"]), 3)
        self.assertEqual(s["structure"][0], "Hook (0-3s)")
        self.assertEqual(len(s["captions"]), 3)


class TestPlaywrightFetch(unittest.TestCase):
    """Fetch bằng Playwright trên file local (không cần mạng).

    Skip khi chưa cài playwright hoặc không có Chrome — lệnh fetch live
    trên VM còn bị egress proxy chặn (ERR_TUNNEL_CONNECTION_FAILED),
    đã ghi trong README.
    """

    def test_fetch_file_sample(self):
        try:
            import playwright  # noqa: F401
        except ImportError:
            self.skipTest("chưa cài playwright")
        from tiktok_tools.playwright_fetch import fetch_videos, find_chrome
        if not find_chrome():
            self.skipTest("không có Chrome")
        url = (DATA / "sample_page.html").as_uri()
        videos, _html, info = fetch_videos(url, scrolls=0, wait_ms=500)
        self.assertTrue(info["has_sigi"])
        self.assertFalse(info["captcha"])
        self.assertEqual(len(videos), 2)
        self.assertEqual(videos[0]["stats"]["views"], 124000)


if __name__ == "__main__":
    unittest.main()
