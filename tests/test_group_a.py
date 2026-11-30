"""Test nhóm A (nhóm B báo cáo deep-dive) — dữ liệu mẫu TỰ TẠO, không dùng
dữ liệu thật từ extension.
Chạy: python3 -m unittest discover -s tests -p "test_group_a.py" -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tiktok_tools.parse_text import (currency_of, parse_compact_count,
                                     parse_price, sold_count)
from tiktok_tools.products import (filter_videos, grid_rows, hunter_rank,
                                   product_numbers, product_table,
                                   sort_videos)
from tiktok_tools.scoring import recent_velocity


def _v(vid, views, products=None, created=1764000000000):
    return {"videoId": vid, "caption": "cap " + vid,
            "author": {"username": "u_" + vid},
            "createdAt": created,
            "stats": {"views": views, "likes": 10, "comments": 2,
                      "shares": 1, "saves": 1},
            "products": products or []}


class TestParseCompactCount(unittest.TestCase):
    def test_english_k(self):
        r = parse_compact_count("12.4K")
        self.assertEqual(r["value"], 12400)
        self.assertEqual(r["low"], 12350)
        self.assertEqual(r["high"], 12499)
        self.assertEqual(r["precision"], "rounded")

    def test_vietnamese_trieu(self):
        r = parse_compact_count("1,2tr")
        self.assertEqual(r["value"], 1200000)
        self.assertEqual(r["low"], 1150000)
        self.assertEqual(r["high"], 1299999)
        r2 = parse_compact_count("1,5 triệu")
        self.assertEqual(r2["value"], 1500000)
        self.assertEqual(r2["low"], 1450000)
        self.assertEqual(r2["high"], 1599999)

    def test_vietnamese_nghin(self):
        r = parse_compact_count("12 nghìn")
        self.assertEqual(r["value"], 12000)
        self.assertEqual(r["low"], 11500)
        self.assertEqual(r["high"], 12999)

    def test_exact_and_floor(self):
        r = parse_compact_count("860")
        self.assertEqual((r["value"], r["low"], r["high"], r["precision"]),
                         (860, 860, 860, "exact"))
        self.assertEqual(parse_compact_count(860)["precision"], "exact")
        f = parse_compact_count("1,2k+")
        self.assertEqual((f["value"], f["low"], f["high"], f["precision"]),
                         (1200, 1200, None, "floor"))

    def test_other_suffixes(self):
        self.assertEqual(parse_compact_count("2 vạn")["value"], 20000)
        self.assertEqual(parse_compact_count("1 ức")["value"], 100000000)
        self.assertEqual(parse_compact_count("3 tỷ")["value"], 3000000000)
        self.assertEqual(parse_compact_count("1.5m")["value"], 1500000)
        # "tr" phải khớp trước "t" (1,2tr = triệu, không phải tỷ).
        self.assertEqual(parse_compact_count("1,2t")["value"], 1200000000)

    def test_invalid(self):
        self.assertIsNone(parse_compact_count(""))
        self.assertIsNone(parse_compact_count("abc"))
        self.assertIsNone(parse_compact_count("-5k"))
        self.assertIsNone(parse_compact_count("12 xu"))
        self.assertIsNone(parse_compact_count("2000000 tỷ"))  # > 1e15
        self.assertIsNone(parse_compact_count(None))


class TestParsePrice(unittest.TestCase):
    def test_compact_no_currency(self):
        self.assertEqual(parse_price("189k"), {"value": 189000, "currency": None})
        self.assertEqual(parse_price("1,2 triệu")["value"], 1200000)

    def test_currencies(self):
        self.assertEqual(parse_price("$12.99"), {"value": 12.99, "currency": "USD"})
        self.assertEqual(parse_price("¥99"), {"value": 99, "currency": "JPY"})
        self.assertEqual(parse_price("189.000₫"),
                         {"value": 189000, "currency": "VND"})
        self.assertEqual(parse_price("Rp150.000"),
                         {"value": 150000, "currency": "IDR"})
        self.assertEqual(parse_price("€9,99"), {"value": 9.99, "currency": "EUR"})
        self.assertEqual(parse_price("1.234.567₫")["value"], 1234567)

    def test_range_takes_smallest(self):
        self.assertEqual(parse_price("189.000 - 259.000₫")["value"], 189000)

    def test_invalid(self):
        self.assertIsNone(parse_price(""))
        self.assertIsNone(parse_price("miễn phí"))
        self.assertIsNone(parse_price(None))

    def test_currency_of(self):
        self.assertEqual(currency_of("US$10"), "USD")
        self.assertEqual(currency_of("S$10"), "SGD")
        self.assertEqual(currency_of("99.000 đ"), "VND")
        self.assertIsNone(currency_of("189k"))

    def test_sold_count(self):
        self.assertEqual(sold_count("1,2k")["low"], 1150)
        self.assertEqual(sold_count(100)["precision"], "exact")
        self.assertIsNone(sold_count(None))
        d = {"value": 1200, "low": 1150, "high": 1299, "precision": "rounded"}
        self.assertEqual(sold_count(d), d)


class TestRecentVelocity(unittest.TestCase):
    def test_needs_1h_gap(self):
        # Snapshot cách nhau 30 phút -> None (chưa đủ 1h).
        snaps = [{"views": 100, "taken_at": 1000},
                 {"views": 150, "taken_at": 1000 + 1800}]
        self.assertIsNone(recent_velocity(snaps))
        # Cách nhau đúng 1h -> tính được.
        snaps2 = [{"views": 100, "taken_at": 1000},
                  {"views": 220, "taken_at": 1000 + 3600}]
        r = recent_velocity(snaps2)
        self.assertEqual(r["value"], 120.0)
        self.assertEqual(r["status"], "ok")

    def test_uses_nearest_snapshot_at_least_1h_away(self):
        # Snapshot mới nhất 3600, snapshot 1800 chỉ cách 30p -> bỏ qua,
        # dùng snapshot t=0 (cách 1h): dv=120, dt=1h -> 120/h.
        snaps = [{"views": 100, "taken_at": 0},
                 {"views": 150, "taken_at": 1800},
                 {"views": 220, "taken_at": 3600}]
        self.assertEqual(recent_velocity(snaps)["value"], 120.0)

    def test_view_decrease_returns_none(self):
        snaps = [{"views": 500, "taken_at": 0},
                 {"views": 400, "taken_at": 7200}]
        self.assertIsNone(recent_velocity(snaps))

    def test_insufficient(self):
        self.assertIsNone(recent_velocity([]))
        self.assertIsNone(recent_velocity([{"views": 10, "taken_at": 0}]))
        # views = 0 không tính là snapshot hợp lệ.
        self.assertIsNone(recent_velocity([{"views": 0, "taken_at": 0},
                                          {"views": 50, "taken_at": 7200}]))


class TestProductNumbers(unittest.TestCase):
    def setUp(self):
        self.p = {"priceMin": 100000, "commissionRate": 10,
                  "samplePrice": 25000}

    def test_measuring_and_pending(self):
        r = product_numbers(self.p, [{"sold": 100, "taken_at": 1000}])
        self.assertEqual(r["freshness"], "measuring")
        self.assertIsNone(r["sales_per_day"])
        self.assertIsNone(r["orders_per_day"])
        r0 = product_numbers(self.p, [])
        self.assertEqual(r0["freshness"], "pending")

    def test_first_to_last_not_last_two(self):
        # 3 snapshot: đầu->cuối = 100->130 trong 2 ngày = 15/ngày
        # (2 cái cuối chỉ cho 10/ngày — công thức cũ sai ở đây).
        snaps = [{"sold": 100, "taken_at": 0},
                 {"sold": 120, "taken_at": 86400},
                 {"sold": 130, "taken_at": 2 * 86400}]
        r = product_numbers(self.p, snaps)
        self.assertEqual(r["orders_per_day"]["low"], 15.0)
        self.assertEqual(r["orders_per_day"]["high"], 15.0)
        self.assertEqual(r["sales_per_day"], 15.0)
        self.assertEqual(r["span_days"], 2.0)

    def test_span_under_24h_is_measuring(self):
        snaps = [{"sold": 100, "taken_at": 0},
                 {"sold": 124, "taken_at": 12 * 3600}]
        r = product_numbers(self.p, snaps)
        self.assertEqual(r["freshness"], "measuring")
        self.assertIsNone(r["sales_per_day"])
        self.assertIsNone(r["orders_per_day"])

    def test_breakeven_ceil(self):
        # per_order = 100000*10% = 10000; 25000/10000 = 2.5 -> ceil = 3.
        snaps = [{"sold": 100, "taken_at": 0},
                 {"sold": 124, "taken_at": 86400}]
        r = product_numbers(self.p, snaps)
        self.assertEqual(r["breakeven_sample"], 3)
        self.assertIsInstance(r["breakeven_sample"], int)
        self.assertEqual(r["commission_per_order"], 10000)

    def test_range_from_compact_sold(self):
        # "1,2k" -> [1150,1299]; "1,3k" -> [1250,1399], span 1 ngày:
        # low = max(0, 1250-1299) = 0; high = 1399-1150 = 249.
        snaps = [{"sold": "1,2k", "taken_at": 0},
                 {"sold": "1,3k", "taken_at": 86400}]
        r = product_numbers(self.p, snaps)
        self.assertEqual(r["orders_per_day"]["low"], 0.0)
        self.assertEqual(r["orders_per_day"]["high"], 249.0)
        self.assertEqual(r["income_per_day"]["low"], 0)
        self.assertEqual(r["income_per_day"]["high"], 2490000)

    def test_sold_decrease(self):
        snaps = [{"sold": 200, "taken_at": 0},
                 {"sold": 150, "taken_at": 86400}]
        r = product_numbers(self.p, snaps)
        self.assertIsNone(r["sales_per_day"])
        self.assertTrue(any("giảm" in w for w in r["warnings"]))

    def test_string_price(self):
        p = {"priceMin": "189k", "commissionRate": "12%"}
        snaps = [{"sold": 100, "taken_at": 0},
                 {"sold": 124, "taken_at": 86400}]
        r = product_numbers(p, snaps)
        self.assertEqual(r["commission_per_order"], 22680)


class TestFilterRising(unittest.TestCase):
    def setUp(self):
        # median views = 150 -> ngưỡng rising/baseline = 300.
        self.videos = [
            _v("a", 100),                    # thường
            _v("b", 10000),                  # >= 2x median: rising (baseline)
            _v("c", 150),                    # < 2x median, nhưng recent tăng mạnh
        ]
        self.recent = {"c": {"value": 500.0, "unit": "views/hour",
                             "status": "ok", "delta_views": 500, "hours": 1.0}}

    def test_rising_only_uses_rising_not_standout(self):
        # Không có recent: chỉ b (baseline) lọt; c tuy có views cao hơn
        # median nhưng chưa tới 2x nên không rising.
        got = filter_videos(self.videos, rising_only=True)
        self.assertEqual([v["videoId"] for v in got], ["b"])
        # Có recent: c rising theo căn cứ recent -> lọt dù không standout.
        got2 = filter_videos(self.videos, rising_only=True,
                             recent_by_id=self.recent)
        self.assertEqual([v["videoId"] for v in got2], ["b", "c"])

    def test_grid_rising_column(self):
        rows = grid_rows(self.videos)
        by_id = {r["Video URL"].split("/")[-1]: r for r in rows}
        self.assertTrue(by_id["b"]["Rising"])
        self.assertFalse(by_id["a"]["Rising"])


class TestSortVideos(unittest.TestCase):
    def test_missing_values_last_both_directions(self):
        vs = [_v("a", 500), {"videoId": "b", "stats": {}},
              _v("c", 100), {"videoId": "d"}]
        desc = [v["videoId"] for v in sort_videos(vs, key="views", reverse=True)]
        self.assertEqual(desc, ["a", "c", "b", "d"])
        asc = [v["videoId"] for v in sort_videos(vs, key="views", reverse=False)]
        self.assertEqual(asc, ["c", "a", "b", "d"])

    def test_tie_keeps_original_order(self):
        vs = [_v("a", 100), _v("b", 100), _v("c", 100)]
        self.assertEqual([v["videoId"] for v in sort_videos(vs, key="views")],
                         ["a", "b", "c"])

    def test_hunter_rank_tie_keeps_input_order(self):
        products = [
            {"id": "1729000000001", "name": "P1", "priceMin": 100000,
             "commissionRate": 10, "sold": 100},
            {"id": "1729000000002", "name": "P2", "priceMin": 100000,
             "commissionRate": 10, "sold": 100},
        ]
        ranked = hunter_rank(products, {})
        self.assertEqual([r["id"] for r in ranked],
                         ["1729000000001", "1729000000002"])
        self.assertEqual([r["rank"] for r in ranked], [1, 2])


class TestProductTableDedup(unittest.TestCase):
    def test_one_video_one_product_first_valid(self):
        p1 = {"productId": "1729000000001", "url": "https://x/p1"}
        p2 = {"productId": "1729000000002", "url": "https://x/p2"}
        videos = [
            _v("v1", 1000, products=[p1, p2]),   # chỉ tính cho p1
            _v("v2", 2000, products=[p2]),
            _v("v3", 3000, products=[{"productId": "abc", "url": ""}, p2]),
            _v("v4", 4000, products=[{"productId": "", "url": ""}]),
            _v("v5", 5000, products=[{"productId": "123", "url": ""}]),
        ]
        rows = product_table(videos)
        by_pid = {r["Product"]: r for r in rows}
        self.assertEqual(set(by_pid), {"1729000000001", "1729000000002"})
        self.assertEqual(by_pid["1729000000001"]["Videos"], 1)
        self.assertEqual(by_pid["1729000000001"]["Total views"], 1000)
        # v3: id đầu không hợp lệ -> lấy id hợp lệ tiếp theo (p2).
        self.assertEqual(by_pid["1729000000002"]["Videos"], 2)
        self.assertEqual(by_pid["1729000000002"]["Total views"], 5000)
        # Newest video URL = video mới nhất (createdAt lớn nhất).
        v_new = _v("v9", 10, products=[p2], created=1764000000000 + 86400000)
        rows2 = product_table([_v("v2", 2000, products=[p2]), v_new])
        self.assertIn("v9", rows2[0]["Newest video URL"])


if __name__ == "__main__":
    unittest.main()
