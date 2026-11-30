"""Test nhóm D: download cứng, store mới, comments nâng cấp, share card.

Dữ liệu mẫu TỰ TẠO. Download test bằng HTTP server local (http.server),
KHÔNG gọi mạng ngoài — validate_url (HTTPS + allowlist) được stub trong
test vì server local chạy http://127.0.0.1. Store test bằng SQLite :memory:.
Share card skip nếu thiếu Pillow/qrcode.
"""
import http.server
import os
import socketserver
import sys
import tempfile
import threading
import time
import unittest
import wave
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tiktok_tools import download as dl
from tiktok_tools.comments import classify_comment
from tiktok_tools.store import Store

CONTENT = bytes(range(256)) * 20  # 5120 byte, nội dung xác định
LAST_MODIFIED = "Wed, 01 Jan 2025 00:00:00 GMT"


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _etag(self):
        return '"v2"' if getattr(self.server, "changed", False) else '"v1"'

    def _headers(self, status=200, length=None, extra=None):
        self.send_response(status)
        self.send_header("Content-Length", str(length if length is not None else len(CONTENT)))
        self.send_header("ETag", self._etag())
        self.send_header("Last-Modified", LAST_MODIFIED)
        self.send_header("Content-Type", "video/mp4")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def do_HEAD(self):
        self._headers()

    def do_GET(self):
        mode = getattr(self.server, "mode", "range")
        rng = self.headers.get("Range")
        try:
            if self.path == "/stall.mp4" and not rng:
                # Gửi 1 nửa rồi treo — client phải báo stall.
                self._headers(length=len(CONTENT))
                self.wfile.write(CONTENT[:1000])
                self.wfile.flush()
                time.sleep(6)
                self.wfile.write(CONTENT[1000:])
                return
            if mode == "range" and rng:
                start, _, end = rng.replace("bytes=", "").partition("-")
                start = int(start or 0)
                end = int(end) if end else len(CONTENT) - 1
                body = CONTENT[start:end + 1]
                self._headers(status=206, length=len(body),
                              extra={"Content-Range": f"bytes {start}-{end}/{len(CONTENT)}"})
                self.wfile.write(body)
                return
            # no-range / full GET: bỏ qua Range, trả 200 toàn bộ.
            self._headers()
            self.wfile.write(CONTENT)
            if mode == "change" and not rng:
                self.server.changed = True
        except (BrokenPipeError, ConnectionResetError):
            pass


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


class TestDownloadProbe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = _Server(("127.0.0.1", 0), _Handler)
        cls.server.mode = "range"
        cls.server.changed = False
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        # Server local chạy http: stub validate_url trong test này.
        cls._validate = mock.patch.object(dl, "validate_url", lambda url: True)
        cls._validate.start()

    @classmethod
    def tearDownClass(cls):
        cls._validate.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.server.mode = "range"
        self.server.changed = False

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def test_probe_range_supported(self):
        plan = dl.probe(self.url("/video.mp4"))
        self.assertTrue(plan["range_supported"])
        self.assertEqual(plan["total_bytes"], len(CONTENT))
        self.assertEqual(plan["etag"], '"v1"')
        self.assertEqual(plan["last_modified"], LAST_MODIFIED)

    def test_probe_no_range_returns_200(self):
        self.server.mode = "no-range"
        plan = dl.probe(self.url("/video.mp4"))
        self.assertFalse(plan["range_supported"])
        self.assertIn("200", plan["note"])
        self.assertEqual(plan["total_bytes"], len(CONTENT))

    def test_download_full(self):
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, "v.mp4")
            r = dl.download_file(self.url("/video.mp4"), dest)
            self.assertEqual(r["bytes"], len(CONTENT))
            self.assertTrue(r["range_supported"])
            with open(dest, "rb") as f:
                self.assertEqual(f.read(), CONTENT)

    def test_resume_partial_file(self):
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, "v.mp4")
            with open(dest, "wb") as f:
                f.write(CONTENT[:2000])
            r = dl.download_file(self.url("/video.mp4"), dest)
            self.assertTrue(r["resumed"])
            self.assertEqual(r["bytes"], len(CONTENT))
            with open(dest, "rb") as f:
                self.assertEqual(f.read(), CONTENT)

    def test_no_range_no_resume(self):
        self.server.mode = "no-range"
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, "v.mp4")
            with open(dest, "wb") as f:
                f.write(CONTENT[:2000])
            r = dl.download_file(self.url("/video.mp4"), dest)
            self.assertFalse(r["resumed"])
            with open(dest, "rb") as f:
                self.assertEqual(f.read(), CONTENT)

    def test_source_changed(self):
        self.server.mode = "change"
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(dl.DownloadError) as cm:
                dl.download_file(self.url("/video.mp4"), os.path.join(d, "v.mp4"))
            self.assertIn("source-changed", str(cm.exception))

    def test_stall(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(dl.DownloadError) as cm:
                dl.download_file(self.url("/stall.mp4"), os.path.join(d, "v.mp4"),
                                 stall_timeout=2)
            self.assertIn("stall", str(cm.exception).lower())

    def test_sanitize_cap_180_keeps_extension(self):
        name = dl.sanitize_filename("x" * 200 + ".mp4")
        self.assertLessEqual(len(name), 180)
        self.assertTrue(name.endswith(".mp4"))
        self.assertEqual(dl.sanitize_filename("con.mp4"), "_con.mp4")

    def test_to_mp3(self):
        with tempfile.TemporaryDirectory() as d:
            wav = os.path.join(d, "tone.wav")
            with wave.open(wav, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(44100)
                import struct
                import math
                frames = b"".join(struct.pack("<h", int(12000 * math.sin(2 * math.pi * 440 * i / 44100)))
                                  for i in range(44100))
                w.writeframes(frames)
            out = os.path.join(d, "tone.mp3")
            self.assertEqual(dl.to_mp3(wav, out), out)
            self.assertGreater(os.path.getsize(out), 0)

    def test_to_mp3_no_ffmpeg(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, "a.wav")
            open(src, "wb").close()
            with mock.patch("shutil.which", return_value=None):
                with self.assertRaises(dl.DownloadError) as cm:
                    dl.to_mp3(src, os.path.join(d, "a.mp3"))
            self.assertIn("chưa có ffmpeg", str(cm.exception))


class TestStoreNew(unittest.TestCase):
    def test_provider_state(self):
        s = Store(":memory:")
        s.set_provider_state("tikwm", blocked_until=int(time.time()) + 3600,
                             last_error="429")
        st = s.get_provider_state("tikwm")
        self.assertEqual(st["last_error"], "429")
        self.assertTrue(s.is_provider_blocked("tikwm"))
        self.assertFalse(s.is_provider_blocked("tikmate"))
        s.close()

    def test_resolve_cache_ttl(self):
        s = Store(":memory:")
        now = int(time.time())
        s.set_resolve_cache("u1", "r1", fetched_at=now - 45)
        self.assertIsNone(s.get_resolve_cache("u1"))  # quá 30s chung
        self.assertEqual(s.get_resolve_cache("u1", provider="tikwm"), "r1")  # TikWM 60s
        s.set_resolve_cache("u2", "r2", fetched_at=now - 100)
        self.assertEqual(s.prune_resolve_cache(now=now), 1)
        self.assertIsNone(s.get_resolve_cache("u2", provider="tikwm"))
        s.close()

    def test_bookmarks_cap_300_evicts_oldest_without_note(self):
        s = Store(":memory:")
        ids = [s.add_bookmark(f"t{i}", f"https://example.com/{i}") for i in range(300)]
        self.assertEqual(s.count_bookmarks(), 300)
        s.add_bookmark("t300", "https://example.com/300")
        self.assertEqual(s.count_bookmarks(), 300)
        self.assertIsNone(s.get_bookmark(ids[0]))
        self.assertIsNotNone(s.get_bookmark(ids[1]))
        # Bookmark có ghi chú thì không bị xóa khi vượt cap.
        s.set_note(ids[1], "ghi chú quan trọng")
        s.add_bookmark("t301", "https://example.com/301")
        self.assertIsNotNone(s.get_bookmark(ids[1]))
        self.assertIsNone(s.get_bookmark(ids[2]))
        s.close()

    def test_bookmark_item_too_big_trimmed(self):
        s = Store(":memory:")
        bid = s.add_bookmark("x" * 100000, "https://example.com/v")
        self.assertLess(len(s.get_bookmark(bid)["title"]), 100000)
        s.close()

    def test_notes_conflict(self):
        s = Store(":memory:")
        bid = s.add_bookmark("t", "https://example.com/v")
        t = s.set_note(bid, "note 1")
        self.assertEqual(s.get_note(bid)["note"], "note 1")
        with self.assertRaises(ValueError) as cm:
            s.set_note(bid, "note 2", expected_updated_at=12345)
        self.assertIn("conflict", str(cm.exception))
        t2 = s.set_note(bid, "note 2", expected_updated_at=t)
        self.assertEqual(s.get_note(bid)["note"], "note 2")
        self.assertGreaterEqual(t2, t)
        # Note quá dài thì cắt còn <= 51200 byte.
        s.set_note(bid, "y" * 60000)
        self.assertLessEqual(len(s.get_note(bid)["note"].encode("utf-8")), 51200)
        s.close()

    def test_snapshot_merge_windows(self):
        s = Store(":memory:")
        # video 6h: 2 lần thêm liền nhau -> merge thành 1 dòng, cập nhật views.
        id1 = s.add_snapshot("video", "v1", views=100)
        id2 = s.add_snapshot("video", "v1", views=130)
        self.assertEqual(id1, id2)
        snaps = s.snapshots_for("video", "v1")
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["views"], 130)
        # channel 1h, product 30p: cũng merge khi thêm liền nhau.
        self.assertEqual(s.add_snapshot("channel", "c1", followers=10),
                         s.add_snapshot("channel", "c1", followers=12))
        self.assertEqual(s.add_snapshot("product", "p1", sold=5),
                         s.add_snapshot("product", "p1", sold=7))
        self.assertEqual(len(s.snapshots_for("channel", "c1")), 1)
        self.assertEqual(len(s.snapshots_for("product", "p1")), 1)
        s.close()

    def test_snapshot_outside_window_and_backfill(self):
        s = Store(":memory:")
        now = int(time.time())
        s.add_snapshot("video", "v1", views=100, taken_at=now - 7 * 3600)
        s.add_snapshot("video", "v1", views=130, taken_at=now)
        self.assertEqual(len(s.snapshots_for("video", "v1")), 2)
        # Backfill lịch sử cũ (taken_at 1970): giữ nguyên từng dòng.
        s.add_snapshot("video", "v2", views=1, taken_at=1000)
        s.add_snapshot("video", "v2", views=2, taken_at=4600)
        self.assertEqual(len(s.snapshots_for("video", "v2")), 2)
        s.close()

    def test_snapshot_cap_365(self):
        s = Store(":memory:")
        for i in range(366):
            s.add_snapshot("video", "v1", views=i, taken_at=10000 + i, merge=False)
        snaps = s.snapshots_for("video", "v1")
        self.assertEqual(len(snaps), 365)
        self.assertEqual(snaps[0]["views"], 1)  # dòng cũ nhất (views=0) đã bị xóa
        s.close()


class TestCommentsUpgraded(unittest.TestCase):
    def test_price_context_confidence(self):
        r = classify_comment("Shop ơi, giá bao nhiêu vậy, mua ở đâu ạ?")
        self.assertEqual(r["intent"], "Price")
        self.assertIn("giá bao nhiêu", r["context"])
        self.assertEqual(r["confidence"], "high")
        self.assertIn("bao nhiêu", r["question_terms"])
        self.assertIn("mua", r["buy_qualifiers"])

    def test_where_to_buy_question_plus_buy(self):
        r = classify_comment("Mua ở đâu vậy shop, còn hàng không?")
        self.assertEqual(r["intent"], "WhereToBuy")
        self.assertEqual(r["confidence"], "high")
        self.assertIn("ở đâu", r["question_terms"])

    def test_stock_context_window_60(self):
        text = ("lorem " * 40) + "còn hàng không shop?" + (" ipsum" * 40)
        r = classify_comment(text)
        self.assertEqual(r["intent"], "Stock")
        self.assertIn("còn hàng", r["context"])
        self.assertLessEqual(len(r["context"]), 60 + len("còn hàng không shop?") + 60 + 5)
        # Khớp 2 từ khóa khác nhau ("còn hàng", "còn hàng không") -> high.
        self.assertEqual(r["confidence"], "high")

    def test_co_khong_question_pattern(self):
        r = classify_comment("Sản phẩm này có dùng được không ạ?")
        self.assertEqual(r["intent"], "Suitability")
        self.assertIn("có...không", r["question_terms"])

    def test_other_low_confidence(self):
        r = classify_comment("Video hay quá, xem vui ghê.")
        self.assertEqual(r["intent"], "Other")
        self.assertEqual(r["confidence"], "low")
        self.assertEqual(r["context"], "")

    def test_old_behaviour_kept(self):
        self.assertEqual(classify_comment("Giá bao nhiêu vậy shop?")["intent"], "Price")
        self.assertEqual(classify_comment("Gia bao nhieu, ib tu van")["intent"], "Price")
        self.assertEqual(classify_comment("Mua ở đâu vậy?")["intent"], "WhereToBuy")
        self.assertEqual(classify_comment("Còn hàng không shop?")["intent"], "Stock")


@unittest.skipUnless(__import__("importlib").util.find_spec("PIL") is not None,
                     "cần Pillow để vẽ share card")
class TestShareCard(unittest.TestCase):
    def test_make_share_card_1080(self):
        from PIL import Image
        from tiktok_tools.sharecard import make_share_card
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "card.png")
            self.assertEqual(make_share_card("Kênh test",
                                             ["+1.000 follower / 30 ngày",
                                              "Median views: 12.400"],
                                             out, url="https://example.com/r/ABC123"),
                             out)
            with Image.open(out) as im:
                self.assertEqual(im.size, (1080, 1080))
                self.assertEqual(im.format, "PNG")

    @unittest.skipUnless(__import__("importlib").util.find_spec("qrcode") is not None,
                         "cần qrcode để test QR")
    def test_make_share_card_with_qr(self):
        from tiktok_tools.sharecard import make_share_card
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "card.png")
            make_share_card("Kênh test", ["line 1"], out,
                            url="https://example.com/r/ABC123")
            self.assertGreater(os.path.getsize(out), 0)


if __name__ == "__main__":
    unittest.main()
