"""Test nhóm C (Douyin + Playwright fetch nâng cấp) — dữ liệu mẫu TỰ TẠO.

Chạy: python3 -m unittest discover -s tests -p "test_group_c.py" -v
Các test live Playwright (collect_comments / sound_count mở TikTok thật)
KHÔNG chạy ở đây: chỉ test logic parse tách riêng khỏi Playwright live
(classify/hook/parse_compact_count/parse comments/sound/export) + fetch
file:// offline (skip khi chưa có Playwright/Chrome).
"""
import json
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tiktok_tools import normalize_aweme
from tiktok_tools.douyin import (is_douyin_url, music_id_from_url, music_url,
                                 profile_url, sound_count_from_music_info,
                                 video_id_from_url, video_url)
from tiktok_tools.parse_html import parse_html
from tiktok_tools.playwright_fetch import (
    COMMENT_CSV_HEADER, MAX_AUTHOR_MAP, MAX_BODY_BYTES, MAX_VIDEO_MAP,
    FetchError, ResponseHook, classify_endpoint,
    export_comments_csv, export_comments_json, parse_comments_from_html,
    parse_compact_count, parse_sound_count_from_html, sound_count)

ROOT = Path(__file__).resolve().parent.parent


def _douyin_aweme(vid="7381234567890123456"):
    return {
        "aweme_id": vid,
        "desc": "video douyin test",
        "statistics": {"play_count": 123456, "digg_count": 7890,
                       "comment_count": 123, "share_count": 45,
                       "collect_count": 67},
        "author": {"uid": "111", "unique_id": "douyin_user",
                   "nickname": "Nguoi dung"},
        "music_info": {"id_str": "7012345678901234567", "title": "nhac nen"},
        "video": {"duration": 15500,
                  "play_addr": {"url_list": ["https://v.douyin.com/x.mp4"]}},
        "create_time": 1764000000,
    }


def _nest(obj, n):
    for _ in range(n):
        obj = {"level": obj}
    return obj


def _aweme(vid):
    return {"id": vid, "desc": f"video {vid}",
            "statistics": {"playCount": 5}}


class TestDouyinNormalize(unittest.TestCase):
    def test_snake_case_aweme(self):
        v = normalize_aweme(_douyin_aweme())
        self.assertEqual(v["platform"], "douyin")
        self.assertEqual(v["videoId"], "7381234567890123456")
        self.assertEqual(v["stats"], {"views": 123456, "likes": 7890,
                                      "comments": 123, "shares": 45,
                                      "saves": 67})
        self.assertEqual(v["author"]["username"], "douyin_user")
        self.assertEqual(v["author"]["name"], "Nguoi dung")
        self.assertEqual(v["author"]["id"], "111")
        self.assertEqual(v["music"]["id"], "7012345678901234567")
        # Douyin duration ms -> giây.
        self.assertEqual(v["duration"], 16)
        self.assertEqual(v["createdAt"], 1764000000000)

    def test_author_short_id_sec_uid_fallback(self):
        raw = _douyin_aweme()
        raw["author"] = {"sec_uid": "SEC123", "nickname": "N"}
        v = normalize_aweme(raw)
        self.assertEqual(v["author"]["username"], "SEC123")

    def test_tiktok_camel_case_unchanged(self):
        raw = {"id": "123", "desc": "tiktok",
               "statistics": {"playCount": 100, "diggCount": 10},
               "video": {"duration": 30},
               "author": {"uniqueId": "u1", "nickname": "U"},
               "createTime": 1764000000}
        v = normalize_aweme(raw)
        self.assertEqual(v["platform"], "tiktok")
        self.assertEqual(v["stats"]["views"], 100)
        self.assertEqual(v["duration"], 30)


class TestDouyinParseHtml(unittest.TestCase):
    def test_render_data_plain(self):
        html = ('<html><script id="RENDER_DATA" type="application/json">'
                + json.dumps({"aweme_list": [_douyin_aweme()]})
                + "</script></html>")
        videos = parse_html(html)
        self.assertEqual(len(videos), 1)
        self.assertEqual(videos[0]["platform"], "douyin")
        self.assertEqual(videos[0]["stats"]["views"], 123456)

    def test_render_data_url_encoded(self):
        payload = urllib.parse.quote(
            json.dumps({"aweme_list": [_douyin_aweme()]}))
        html = ('<html><script id="RENDER_DATA" type="application/json">'
                + payload + "</script></html>")
        videos = parse_html(html)
        self.assertEqual(len(videos), 1)
        self.assertEqual(videos[0]["videoId"], "7381234567890123456")

    def test_modern_router_data_depth_14(self):
        # aweme ở sâu 14 (blob -> 'a' + 13 lớp) thì thấy, sâu 15 thì không.
        deep14 = _nest(_aweme("1400"), 13)
        deep15 = _nest(_aweme("1500"), 14)
        html = ('<html><script id="__MODERN_ROUTER_DATA__" '
                'type="application/json">'
                + json.dumps({"a": deep14, "b": deep15})
                + "</script></html>")
        ids = [v["videoId"] for v in parse_html(html)]
        self.assertIn("1400", ids)
        self.assertNotIn("1500", ids)

    def test_sigi_depth_limit_still_12(self):
        deep13 = _nest(_aweme("1300"), 12)  # blob -> 'a' + 12 = sâu 13
        html = ('<html><script id="SIGI_STATE" type="application/json">'
                + json.dumps({"a": deep13}) + "</script></html>")
        ids = [v["videoId"] for v in parse_html(html)]
        self.assertNotIn("1300", ids)


class TestDouyinHelpers(unittest.TestCase):
    def test_urls(self):
        self.assertEqual(video_url("7381234567890123456"),
                         "https://www.douyin.com/video/7381234567890123456")
        self.assertEqual(music_url("7012345678901234567"),
                         "https://www.douyin.com/music/7012345678901234567")
        self.assertEqual(profile_url("SEC123"),
                         "https://www.douyin.com/user/SEC123")
        self.assertTrue(is_douyin_url("https://www.douyin.com/video/12345678"))
        self.assertTrue(is_douyin_url("https://www.iesdouyin.com/share/video/1"))
        self.assertFalse(is_douyin_url("https://www.tiktok.com/video/12345678"))

    def test_video_id_from_url(self):
        self.assertEqual(video_id_from_url(
            "https://www.douyin.com/video/7381234567890123456"),
            "7381234567890123456")
        self.assertEqual(video_id_from_url(
            "https://www.douyin.com/note/7381234567890123456"),
            "7381234567890123456")
        self.assertEqual(video_id_from_url(
            "https://www.douyin.com/?modal_id=7381234567890123456"),
            "7381234567890123456")
        self.assertEqual(video_id_from_url("https://www.douyin.com/"), "")

    def test_music_id_from_url(self):
        self.assertEqual(music_id_from_url(
            "https://www.tiktok.com/music/7320000000000000001"),
            "7320000000000000001")
        self.assertEqual(music_id_from_url(
            "https://www.tiktok.com/music/sound-7320000000000000001"),
            "7320000000000000001")

    def test_sound_count_from_music_info(self):
        self.assertEqual(
            sound_count_from_music_info({"user_count": 12345}), 12345)
        # 0 = unknown theo deep-dive A §8.
        self.assertIsNone(sound_count_from_music_info({"user_count": 0}))
        self.assertIsNone(sound_count_from_music_info({}))


class TestClassifyEndpoint(unittest.TestCase):
    def test_auth_never_read_body(self):
        for url in (
                "https://www.tiktok.com/passport/login/",
                "https://www.tiktok.com/api/auth/oauth/",
                "https://www.tiktok.com/api/verify/",
                "https://www.tiktok.com/captcha?x=1",
                "https://www.douyin.com/passport/web/logout/"):
            self.assertEqual(classify_endpoint(url), ("auth", False), url)

    def test_comment_profile_feed_shop_api(self):
        self.assertEqual(classify_endpoint(
            "https://www.tiktok.com/api/comment/list/"), ("comment", True))
        self.assertEqual(classify_endpoint(
            "https://www.tiktok.com/api/comment/list/reply/"),
            ("comment", True))
        self.assertEqual(classify_endpoint(
            "https://www.tiktok.com/api/post/item_list/"), ("profile", True))
        self.assertEqual(classify_endpoint(
            "https://www.tiktok.com/api/recommend/item_list/"),
            ("feed", True))
        self.assertEqual(classify_endpoint(
            "https://www.tiktok.com/api/shop/item_list/"), ("shop", True))
        self.assertEqual(classify_endpoint(
            "https://www.tiktok.com/api/music/detail/"), ("feed", True))
        self.assertEqual(classify_endpoint(
            "https://www.tiktok.com/api/favorite/item_list/"),
            ("api", True))
        # /api/ khác: thấy nhưng không đọc body.
        self.assertEqual(classify_endpoint(
            "https://www.tiktok.com/api/user/detail/"), ("api", False))

    def test_ignored(self):
        self.assertIsNone(classify_endpoint("https://example.com/api/x"))
        self.assertIsNone(classify_endpoint("file:///tmp/x.html"))
        self.assertIsNone(classify_endpoint("https://www.tiktok.com/foryou"))


class FakeResponse:
    """Response giả, đủ interface ResponseHook.on_response cần."""

    def __init__(self, url, status=200, body=b"", headers=None):
        self.url = url
        self.status = status
        self._body = body
        self.ok = status == 200
        self.headers = headers or {"content-type": "application/json"}

    def body(self):
        return self._body


class TestResponseHook(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(MAX_BODY_BYTES, 4194304)
        self.assertEqual(MAX_VIDEO_MAP, 3000)
        self.assertEqual(MAX_AUTHOR_MAP, 500)

    def test_auth_body_not_read(self):
        h = ResponseHook()
        payload = json.dumps({"ItemModule": {"1": _aweme("1")}}).encode()
        h.on_response(FakeResponse(
            "https://www.tiktok.com/passport/login/", body=payload))
        self.assertEqual(h.videos(), [])
        self.assertEqual(h.categories.get("auth"), 1)

    def test_feed_body_read_and_denied(self):
        h = ResponseHook()
        payload = json.dumps({"ItemModule": {"2": _aweme("2")}}).encode()
        h.on_response(FakeResponse(
            "https://www.tiktok.com/api/recommend/item_list/", body=payload))
        self.assertEqual([v["videoId"] for v in h.videos()], ["2"])
        h.on_response(FakeResponse(
            "https://www.tiktok.com/api/comment/list/", status=403))
        self.assertEqual(len(h.denied), 1)
        self.assertEqual(h.denied[0]["status"], 403)

    def test_oversize_body_skipped(self):
        h = ResponseHook()
        h.on_response(FakeResponse(
            "https://www.tiktok.com/api/recommend/item_list/",
            headers={"content-length": str(MAX_BODY_BYTES + 1),
                     "content-type": "application/json"},
            body=b"{}"))
        self.assertEqual(h.videos(), [])

    def test_author_map_evicts_oldest(self):
        h = ResponseHook()
        for i in range(MAX_AUTHOR_MAP + 1):
            raw = _aweme(str(1000 + i))
            raw["author"] = {"uniqueId": f"u{i}", "nickname": f"U{i}"}
            h.ingest_payload({"ItemModule": {str(i): raw}})
        self.assertEqual(len(h.author_map), MAX_AUTHOR_MAP)
        self.assertNotIn("u0", h.author_map)
        self.assertIn(f"u{MAX_AUTHOR_MAP}", h.author_map)

    def test_video_map_evicts_oldest(self):
        h = ResponseHook()
        for i in range(MAX_VIDEO_MAP + 1):
            h.ingest_payload({"ItemModule": {str(i): _aweme(str(1000 + i))}})
        self.assertEqual(len(h.video_map), MAX_VIDEO_MAP)
        self.assertNotIn("1000", h.video_map)
        self.assertIn(str(1000 + MAX_VIDEO_MAP), h.video_map)


class TestParseCompactCount(unittest.TestCase):
    def test_cases(self):
        cases = {"12.4K": 12400, "1,2tr": 1200000, "3.5M": 3500000,
                 "1,234": 1234, "500": 500, "2.5 tỷ": 2500000000,
                 "10 nghìn": 10000, "7K+": 7000, "1.5万": 15000}
        for text, expected in cases.items():
            self.assertEqual(parse_compact_count(text), expected, text)

    def test_invalid(self):
        for text in ("", "abc", "-5K", None):
            self.assertIsNone(parse_compact_count(text), text)


class TestSoundCountParse(unittest.TestCase):
    def test_videos_text(self):
        r = parse_sound_count_from_html(
            "<div><span>12.4K</span> videos</div>", "7320000000000000001")
        self.assertTrue(r["found"])
        self.assertEqual(r["count"], 12400)
        self.assertEqual(r["music_id"], "7320000000000000001")

    def test_vietnamese(self):
        r = parse_sound_count_from_html("<div>1,2tr video</div>", "1")
        self.assertEqual(r["count"], 1200000)

    def test_json_video_count(self):
        r = parse_sound_count_from_html(
            '<script>{"videoCount": 9876}</script>', "1")
        self.assertEqual(r["count"], 9876)

    def test_not_found(self):
        r = parse_sound_count_from_html("<div>no count here</div>", "1")
        self.assertFalse(r["found"])
        self.assertIsNone(r["count"])

    def test_invalid_music_id_rejected_offline(self):
        with self.assertRaises(FetchError):
            sound_count("abc")


class TestParseComments(unittest.TestCase):
    HTML = (
        '<div class="comment-item" data-comment-id="c1">'
        '<span class="comment-author">@user1</span>'
        '<span class="comment-text">gia bao nhieu?</span>'
        '<span class="comment-likes">12</span>'
        '<span class="comment-time">2026-11-01</span></div>'
        '<div class="comment-item" data-comment-id="c1">'
        '<span class="comment-author">@user1</span>'
        '<span class="comment-text">gia bao nhieu?</span>'
        '<span class="comment-likes">12</span></div>'
        '<div class="comment-item" data-comment-id="c2">'
        '<span class="comment-author">@user2</span>'
        '<span class="comment-text">=2+2?</span>'
        '<span class="comment-likes">3</span></div>'
    )

    def test_dom_items_and_dedup(self):
        comments = parse_comments_from_html(self.HTML)
        self.assertEqual(len(comments), 2)  # c1 trùng id -> khử trùng
        self.assertEqual(comments[0]["id"], "c1")
        self.assertEqual(comments[0]["username"], "user1")
        self.assertEqual(comments[0]["text"], "gia bao nhieu?")
        self.assertEqual(comments[0]["likes"], 12)
        self.assertEqual(comments[0]["created_at"], "2026-11-01")
        self.assertEqual(comments[1]["text"], "=2+2?")

    def test_json_embedded(self):
        html = ('<script>{"comments": [{"id": "j1", "text": "hi", '
                '"author": {"uniqueId": "u9", "nickname": "N9"}, '
                '"likes": 5}]}</script>')
        comments = parse_comments_from_html(html)
        self.assertEqual(len(comments), 1)
        self.assertEqual(comments[0]["username"], "u9")
        self.assertEqual(comments[0]["likes"], 5)

    def test_empty(self):
        self.assertEqual(parse_comments_from_html(""), [])
        self.assertEqual(parse_comments_from_html("<div>nothing</div>"), [])

    def test_export_json(self):
        comments = parse_comments_from_html(self.HTML)
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / "c.json")
            export_comments_json(comments, path,
                                 video_url="https://www.tiktok.com/@u/video/1",
                                 completeness="complete")
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertEqual(data["count"], 2)
        self.assertEqual(data["completeness"], "complete")
        self.assertEqual(len(data["comments"]), 2)

    def test_export_csv_bom_header_formula_escape(self):
        comments = parse_comments_from_html(self.HTML)
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / "c.csv")
            export_comments_csv(comments, path,
                                video_url="https://www.tiktok.com/@u/video/1")
            raw = Path(path).read_bytes()
            text = Path(path).read_text(encoding="utf-8-sig")
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))  # BOM
        lines = text.splitlines()
        self.assertEqual(lines[0], ",".join(COMMENT_CSV_HEADER))
        # Text bắt đầu bằng "=" phải có ' chống formula injection.
        self.assertIn("'=2+2?", text)
        self.assertEqual(len(lines), 3)  # header + 2 comment


class TestPlaywrightFileFetch(unittest.TestCase):
    """Fetch file:// offline — skip khi chưa có Playwright/Chrome."""

    def test_fetch_render_data_file(self):
        try:
            import playwright  # noqa: F401
        except ImportError:
            self.skipTest("chưa cài playwright")
        from tiktok_tools.playwright_fetch import fetch_videos, find_chrome
        if not find_chrome():
            self.skipTest("không có Chrome")
        html = ('<html><head><script id="RENDER_DATA" '
                'type="application/json">'
                + json.dumps({"aweme_list": [_douyin_aweme()]})
                + "</script></head><body>x</body></html>")
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "douyin.html"
            path.write_text(html, encoding="utf-8")
            videos, _html, info = fetch_videos(path.as_uri(), scrolls=0,
                                                wait_ms=500)
        self.assertEqual(len(videos), 1)
        self.assertEqual(videos[0]["platform"], "douyin")
        self.assertFalse(info["captcha"])


if __name__ == "__main__":
    unittest.main()
