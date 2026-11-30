"""SQLite store — thay cho chrome.storage.local của extension.

Bảng: videos, products, channels, snapshots, comments, playlists,
playlist_items, watchlists, settings (cài đặt tách riêng).
Mới (nhóm D): provider_state (cooldown provider), resolve_cache (cache
resolve URL: TTL 30s chung, 60s cho TikWM — quy tắc của tool, theo cache
60s/30s của extension), bookmarks + notes (thư viện, cap 300 item).
Snapshot merge theo cửa sổ — quy tắc của tool: video 6h, channel 1h,
product 30p; snapshot mới trong cửa sổ (so với snapshot gần nhất còn
"mới" theo giờ wall-clock) thì cập nhật dòng cũ thay vì thêm dòng mới;
snapshot backfill (taken_at cũ) giữ nguyên. Cap 365 snapshot/item.
Dedup video theo video_id. Playlist cap 5000 item, dedup theo platform:videoId.
Library item: title cắt 200 ký tự, caption 4000, hashtag tối đa 30.
"""
from __future__ import annotations

import json
import sqlite3
import time

PLAYLIST_CAP = 5000
TITLE_LIMIT = 200
CAPTION_LIMIT = 4000
HASHTAG_LIMIT = 30
BOOKMARK_CAP = 300
BOOKMARK_ITEM_MAX_BYTES = 51200  # mỗi item JSON <= 51200 byte (như extension)
SNAPSHOT_CAP_PER_ITEM = 365
# Cửa sổ merge snapshot (giây) — quy tắc của tool.
SNAPSHOT_MERGE_WINDOWS = {"video": 6 * 3600, "channel": 3600, "product": 1800}
# TTL resolve cache (giây) — quy tắc của tool (extension: TikWM 60s, resolve 30s).
RESOLVE_CACHE_TTL = 30
TIKWM_CACHE_TTL = 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
  video_id TEXT PRIMARY KEY, platform TEXT, caption TEXT,
  author_id TEXT, author_username TEXT, duration INTEGER,
  created_at INTEGER, views INTEGER, likes INTEGER, comments INTEGER,
  shares INTEGER, saves INTEGER, play_url TEXT, cover TEXT,
  music_title TEXT, shop INTEGER, ad INTEGER, pinned INTEGER,
  products_json TEXT, raw_json TEXT, updated_at INTEGER);
CREATE TABLE IF NOT EXISTS products (
  product_id TEXT PRIMARY KEY, name TEXT, price_min REAL, price_max REAL,
  commission_rate REAL, sold INTEGER, shop TEXT,
  first_seen INTEGER, last_seen INTEGER, updated_at INTEGER);
CREATE TABLE IF NOT EXISTS channels (
  author_id TEXT PRIMARY KEY, username TEXT, name TEXT, followers INTEGER,
  following INTEGER, likes_total INTEGER, video_count INTEGER, updated_at INTEGER);
CREATE TABLE IF NOT EXISTS snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, ref_id TEXT,
  views INTEGER, sold INTEGER, followers INTEGER, taken_at INTEGER,
  payload_json TEXT);
CREATE TABLE IF NOT EXISTS comments (
  id INTEGER PRIMARY KEY AUTOINCREMENT, video_id TEXT, author TEXT,
  text TEXT, intent TEXT, created_at INTEGER);
CREATE TABLE IF NOT EXISTS playlists (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, repeat_mode TEXT,
  created_at INTEGER);
CREATE TABLE IF NOT EXISTS playlist_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT, playlist_id INTEGER,
  platform TEXT, video_id TEXT, title TEXT, caption TEXT, position INTEGER,
  UNIQUE(playlist_id, platform, video_id));
CREATE TABLE IF NOT EXISTS watchlists (
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, ref_id TEXT,
  label TEXT, added_at INTEGER, payload_json TEXT);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS provider_state (
  provider TEXT PRIMARY KEY, blocked_until INTEGER, last_error TEXT);
CREATE TABLE IF NOT EXISTS resolve_cache (
  url TEXT PRIMARY KEY, resolved_url TEXT, fetched_at INTEGER);
CREATE TABLE IF NOT EXISTS bookmarks (
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, url TEXT,
  kind TEXT, created_at INTEGER);
CREATE TABLE IF NOT EXISTS notes (
  bookmark_id INTEGER PRIMARY KEY, note TEXT, updated_at INTEGER);
"""


def trim_library_item(title="", caption="", hashtags=None):
    return {
        "title": (title or "")[:TITLE_LIMIT],
        "caption": (caption or "")[:CAPTION_LIMIT],
        "hashtags": list(hashtags or [])[:HASHTAG_LIMIT],
    }


def formula_safe(value):
    """Chống CSV-injection như extension (formulaSafe): chuỗi mà ký tự
    không-trắng đầu tiên là một trong = + - @ thì thêm ' ở đầu, để khi mở
    bằng spreadsheet nó không bị hiểu thành công thức. Số/None giữ nguyên."""
    if not isinstance(value, str):
        return value
    stripped = value.lstrip()
    if stripped and stripped[0] in "=+-@":
        return "'" + value
    return value


class Store:
    def __init__(self, path="tiktok.db"):
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self):
        self.conn.close()

    # -- settings (tách riêng) --
    def set_setting(self, key, value):
        self.conn.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)",
                          (key, json.dumps(value)))
        self.conn.commit()

    def get_setting(self, key, default=None):
        row = self.conn.execute("SELECT value FROM settings WHERE key=?",
                                (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    # -- videos --
    def upsert_video(self, v):
        s = v.get("stats", {})
        products = v.get("products") or []
        self.conn.execute(
            """INSERT INTO videos VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(video_id) DO UPDATE SET
               caption=excluded.caption, views=excluded.views, likes=excluded.likes,
               comments=excluded.comments, shares=excluded.shares, saves=excluded.saves,
               play_url=excluded.play_url, cover=excluded.cover,
               products_json=excluded.products_json, raw_json=excluded.raw_json,
               updated_at=excluded.updated_at""",
            (v.get("videoId"), v.get("platform", "tiktok"),
             (v.get("caption") or "")[:CAPTION_LIMIT],
             v.get("author", {}).get("id"), v.get("author", {}).get("username"),
             v.get("duration"), v.get("createdAt"),
             s.get("views", 0), s.get("likes", 0), s.get("comments", 0),
             s.get("shares", 0), s.get("saves", 0),
             (v.get("playUrls") or [""])[0], v.get("cover"),
             v.get("music", {}).get("title"), int(bool(v.get("shop"))),
             int(bool(v.get("ad"))), int(bool(v.get("pinned"))),
             json.dumps(products, ensure_ascii=False),
             json.dumps(v, ensure_ascii=False), int(time.time())))
        self.conn.commit()

    def get_video(self, video_id):
        row = self.conn.execute("SELECT raw_json FROM videos WHERE video_id=?",
                                (video_id,)).fetchone()
        return json.loads(row["raw_json"]) if row else None

    def list_videos(self, author=None, shop_only=False, limit=1000):
        q = "SELECT raw_json FROM videos WHERE 1=1"
        args = []
        if author:
            q += " AND author_username=?"; args.append(author)
        if shop_only:
            q += " AND shop=1"
        q += " ORDER BY created_at DESC LIMIT ?"; args.append(limit)
        return [json.loads(r["raw_json"]) for r in
                self.conn.execute(q, args).fetchall()]

    def count_videos(self):
        return self.conn.execute("SELECT COUNT(*) c FROM videos").fetchone()["c"]

    # -- products / channels --
    def upsert_product(self, p):
        now = int(time.time())
        self.conn.execute(
            """INSERT INTO products VALUES (?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(product_id) DO UPDATE SET
               name=excluded.name, price_min=excluded.price_min,
               price_max=excluded.price_max, commission_rate=excluded.commission_rate,
               sold=excluded.sold, last_seen=excluded.last_seen,
               updated_at=excluded.updated_at""",
            (p.get("id") or p.get("productId"), p.get("name") or p.get("title"),
             p.get("priceMin") or p.get("price"), p.get("priceMax") or p.get("price"),
             p.get("commissionRate"), p.get("sold"), p.get("shop") or "",
             now, now, now))
        self.conn.commit()

    def upsert_channel(self, author_id, username, name="", followers=0):
        self.conn.execute(
            """INSERT INTO channels VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(author_id) DO UPDATE SET
               username=excluded.username, followers=excluded.followers,
               updated_at=excluded.updated_at""",
            (author_id, username, name, followers, 0, 0, 0, int(time.time())))
        self.conn.commit()

    # -- snapshots (merge theo cửa sổ + cap 365/item) --
    def add_snapshot(self, kind, ref_id, views=None, sold=None,
                     followers=None, payload=None, taken_at=None, merge=None):
        """Thêm snapshot; merge vào dòng gần nhất nếu còn trong cửa sổ.

        Cửa sổ merge (quy tắc của tool): video 6h, channel 1h, product 30p,
        kind khác: không merge. Merge chỉ áp dụng khi snapshot gần nhất
        còn "mới" so với giờ wall-clock hiện tại (now - taken_at <= cửa sổ)
        và snapshot mới không cũ hơn nó — snapshot backfill với taken_at
        cũ được giữ nguyên thành dòng riêng (để dữ liệu lịch sử không bị
        ghi đè). merge=True ép merge theo cửa sổ (chỉ xét taken_at),
        merge=False luôn thêm dòng mới.
        Sau khi thêm, cắt còn tối đa 365 snapshot/item (xóa cũ nhất).
        Trả về id của dòng (mới hoặc vừa merge).
        """
        taken_at = taken_at if taken_at is not None else int(time.time())
        window = SNAPSHOT_MERGE_WINDOWS.get(kind)
        if window and merge is not False:
            row = self.conn.execute(
                "SELECT * FROM snapshots WHERE kind=? AND ref_id=? "
                "ORDER BY taken_at DESC, id DESC LIMIT 1",
                (kind, ref_id)).fetchone()
            if row:
                last_at = row["taken_at"]
                if merge is True:
                    do_merge = 0 <= taken_at - last_at <= window
                else:
                    do_merge = (0 <= taken_at - last_at <= window
                                and int(time.time()) - last_at <= window)
                if do_merge:
                    self.conn.execute(
                        "UPDATE snapshots SET views=?, sold=?, followers=?, "
                        "taken_at=?, payload_json=? WHERE id=?",
                        (views, sold, followers, taken_at,
                         json.dumps(payload or {}, ensure_ascii=False), row["id"]))
                    self.conn.commit()
                    return row["id"]
        cur = self.conn.execute(
            "INSERT INTO snapshots VALUES (NULL,?,?,?,?,?,?,?)",
            (kind, ref_id, views, sold, followers, taken_at,
             json.dumps(payload or {}, ensure_ascii=False)))
        new_id = cur.lastrowid
        count = self.conn.execute(
            "SELECT COUNT(*) c FROM snapshots WHERE kind=? AND ref_id=?",
            (kind, ref_id)).fetchone()["c"]
        excess = count - SNAPSHOT_CAP_PER_ITEM
        if excess > 0:
            self.conn.execute(
                "DELETE FROM snapshots WHERE id IN ("
                " SELECT id FROM snapshots WHERE kind=? AND ref_id=? "
                " ORDER BY taken_at ASC, id ASC LIMIT ?)",
                (kind, ref_id, excess))
        self.conn.commit()
        return new_id

    def snapshots_for(self, kind, ref_id):
        rows = self.conn.execute(
            "SELECT * FROM snapshots WHERE kind=? AND ref_id=? ORDER BY taken_at",
            (kind, ref_id)).fetchall()
        return [dict(r) for r in rows]

    # -- provider_state (cooldown provider, persist qua các lần chạy) --
    def set_provider_state(self, provider, blocked_until=None, last_error=""):
        self.conn.execute(
            "INSERT INTO provider_state VALUES (?,?,?) "
            "ON CONFLICT(provider) DO UPDATE SET blocked_until=excluded.blocked_until, "
            "last_error=excluded.last_error",
            (provider, blocked_until, last_error or ""))
        self.conn.commit()

    def get_provider_state(self, provider):
        row = self.conn.execute(
            "SELECT * FROM provider_state WHERE provider=?", (provider,)).fetchone()
        return dict(row) if row else None

    def is_provider_blocked(self, provider, now=None):
        """True nếu provider đang trong thời gian blocked_until."""
        st = self.get_provider_state(provider)
        if not st or not st.get("blocked_until"):
            return False
        return (now if now is not None else int(time.time())) < st["blocked_until"]

    # -- resolve_cache (TTL: 30s chung, 60s cho TikWM — quy tắc của tool) --
    def set_resolve_cache(self, url, resolved_url, fetched_at=None):
        self.conn.execute(
            "INSERT INTO resolve_cache VALUES (?,?,?) "
            "ON CONFLICT(url) DO UPDATE SET resolved_url=excluded.resolved_url, "
            "fetched_at=excluded.fetched_at",
            (url, resolved_url, fetched_at if fetched_at is not None else int(time.time())))
        self.conn.commit()

    def get_resolve_cache(self, url, ttl=None, provider=None, now=None):
        """Trả resolved_url nếu entry còn hạn, ngược lại None.

        ttl: giây; mặc định 30s, 60s khi provider='tikwm' (quy tắc của tool).
        Entry hết hạn không tự xóa ở đây — dùng prune_resolve_cache().
        """
        if ttl is None:
            ttl = TIKWM_CACHE_TTL if provider == "tikwm" else RESOLVE_CACHE_TTL
        row = self.conn.execute(
            "SELECT * FROM resolve_cache WHERE url=?", (url,)).fetchone()
        if not row:
            return None
        now = now if now is not None else int(time.time())
        if now - row["fetched_at"] > ttl:
            return None
        return row["resolved_url"]

    def prune_resolve_cache(self, max_ttl=TIKWM_CACHE_TTL, now=None):
        """Dọn entry resolve_cache cũ hơn max_ttl (mặc định 60s — TTL dài nhất).

        Trả về số entry đã xóa.
        """
        now = now if now is not None else int(time.time())
        cur = self.conn.execute(
            "DELETE FROM resolve_cache WHERE fetched_at < ?", (now - max_ttl,))
        self.conn.commit()
        return cur.rowcount

    # -- bookmarks + notes (thư viện, cap 300 item) --
    def _bookmark_json_bytes(self, title, url, kind):
        return len(json.dumps({"title": title, "url": url, "kind": kind},
                              ensure_ascii=False).encode("utf-8"))

    def add_bookmark(self, title, url, kind="video"):
        """Thêm bookmark; item JSON > 51200 byte thì cắt title cho vừa.

        Vượt cap 300: xóa bookmark cũ nhất KHÔNG có ghi chú trước (như
        fit() của extension); nếu mọi bookmark đều có ghi chú thì raise
        ValueError. Trả về id.
        """
        title = (title or "")[:TITLE_LIMIT]
        while (self._bookmark_json_bytes(title, url, kind) > BOOKMARK_ITEM_MAX_BYTES
               and len(title) > 1):
            title = title[:len(title) // 2]
        count = self.conn.execute("SELECT COUNT(*) c FROM bookmarks").fetchone()["c"]
        if count >= BOOKMARK_CAP:
            row = self.conn.execute(
                "SELECT b.id FROM bookmarks b LEFT JOIN notes n "
                "ON n.bookmark_id=b.id WHERE n.bookmark_id IS NULL "
                "ORDER BY b.created_at ASC, b.id ASC LIMIT 1").fetchone()
            if not row:
                raise ValueError(f"Bookmark đã đạt cap {BOOKMARK_CAP} item "
                                 "(mọi item đều có ghi chú, không xóa được)")
            self.delete_bookmark(row["id"])
        cur = self.conn.execute(
            "INSERT INTO bookmarks VALUES (NULL,?,?,?,?)",
            (title, url, kind, int(time.time())))
        self.conn.commit()
        return cur.lastrowid

    def list_bookmarks(self, kind=None, limit=BOOKMARK_CAP):
        q = "SELECT * FROM bookmarks"
        args = []
        if kind:
            q += " WHERE kind=?"; args.append(kind)
        q += " ORDER BY created_at DESC, id DESC LIMIT ?"; args.append(limit)
        return [dict(r) for r in self.conn.execute(q, args).fetchall()]

    def get_bookmark(self, bookmark_id):
        row = self.conn.execute(
            "SELECT * FROM bookmarks WHERE id=?", (bookmark_id,)).fetchone()
        return dict(row) if row else None

    def delete_bookmark(self, bookmark_id):
        self.conn.execute("DELETE FROM notes WHERE bookmark_id=?", (bookmark_id,))
        cur = self.conn.execute("DELETE FROM bookmarks WHERE id=?", (bookmark_id,))
        self.conn.commit()
        return cur.rowcount

    def count_bookmarks(self):
        return self.conn.execute("SELECT COUNT(*) c FROM bookmarks").fetchone()["c"]

    def set_note(self, bookmark_id, note, expected_updated_at=None):
        """Ghi chú cho bookmark; note cắt còn <= 51200 byte.

        expected_updated_at: optimistic concurrency như extension —
        khác với updated_at hiện tại thì raise ValueError('conflict').
        Trả về updated_at mới.
        """
        if not self.get_bookmark(bookmark_id):
            raise ValueError(f"Không có bookmark id={bookmark_id}")
        row = self.conn.execute(
            "SELECT updated_at FROM notes WHERE bookmark_id=?",
            (bookmark_id,)).fetchone()
        if expected_updated_at is not None and row and \
                row["updated_at"] != expected_updated_at:
            raise ValueError("conflict: ghi chú đã bị sửa bởi nơi khác, "
                             "tải lại trước khi ghi")
        data = (note or "").encode("utf-8")[:BOOKMARK_ITEM_MAX_BYTES]
        note = data.decode("utf-8", "ignore")
        now = int(time.time())
        self.conn.execute(
            "INSERT INTO notes VALUES (?,?,?) "
            "ON CONFLICT(bookmark_id) DO UPDATE SET note=excluded.note, "
            "updated_at=excluded.updated_at",
            (bookmark_id, note, now))
        self.conn.commit()
        return now

    def get_note(self, bookmark_id):
        row = self.conn.execute(
            "SELECT * FROM notes WHERE bookmark_id=?", (bookmark_id,)).fetchone()
        return dict(row) if row else None

    # -- comments --
    def add_comment(self, video_id, author, text, intent, created_at=None):
        self.conn.execute(
            "INSERT INTO comments VALUES (NULL,?,?,?,?,?)",
            (video_id, author, text, intent, created_at or int(time.time())))
        self.conn.commit()

    def list_comments(self, video_id=None):
        q = "SELECT * FROM comments"
        args = []
        if video_id:
            q += " WHERE video_id=?"; args.append(video_id)
        return [dict(r) for r in self.conn.execute(q, args).fetchall()]

    # -- playlists --
    def create_playlist(self, name, repeat_mode="off"):
        if repeat_mode not in ("off", "one", "all"):
            raise ValueError("repeat_mode phải là off/one/all")
        cur = self.conn.execute(
            "INSERT INTO playlists VALUES (NULL,?,?,?)",
            (name, repeat_mode, int(time.time())))
        self.conn.commit()
        return cur.lastrowid

    def add_to_playlist(self, playlist_id, video, title=""):
        count = self.conn.execute(
            "SELECT COUNT(*) c FROM playlist_items WHERE playlist_id=?",
            (playlist_id,)).fetchone()["c"]
        if count >= PLAYLIST_CAP:
            raise ValueError(f"Playlist đã đạt cap {PLAYLIST_CAP} item")
        trimmed = trim_library_item(title or video.get("caption", ""),
                                    video.get("caption", ""),
                                    video.get("hashtags", []))
        self.conn.execute(
            """INSERT OR IGNORE INTO playlist_items
               VALUES (NULL,?,?,?,?,?,?)""",
            (playlist_id, video.get("platform", "tiktok"),
             video.get("videoId"), trimmed["title"], trimmed["caption"], count))
        self.conn.commit()

    def get_playlist(self, playlist_id, shuffle=False, current_video_id=None):
        rows = self.conn.execute(
            "SELECT * FROM playlist_items WHERE playlist_id=? ORDER BY position",
            (playlist_id,)).fetchall()
        items = [dict(r) for r in rows]
        if shuffle:
            import random
            head = [i for i in items if i["video_id"] == current_video_id]
            rest = [i for i in items if i["video_id"] != current_video_id]
            random.shuffle(rest)
            items = head + rest  # shuffle giữ bài đang phát ở đầu
        return items

    # -- watchlist (Affiliate Hub, local) --
    def add_watchlist(self, kind, ref_id, label="", payload=None):
        if kind not in ("channel", "video", "product"):
            raise ValueError("kind phải là channel/video/product")
        self.conn.execute(
            "INSERT INTO watchlists VALUES (NULL,?,?,?,?,?)",
            (kind, ref_id, label, int(time.time()),
             json.dumps(payload or {}, ensure_ascii=False)))
        self.conn.commit()

    def list_watchlist(self, kind=None):
        q = "SELECT * FROM watchlists"
        args = []
        if kind:
            q += " WHERE kind=?"; args.append(kind)
        return [dict(r) for r in self.conn.execute(q, args).fetchall()]

    # -- export (CSV/XLSX/JSON/TXT, cùng 1 bảng — như export của extension) --
    def export_table(self, kind):
        """Trả (fields, data, metadata) cho 1 kind — dùng chung cho mọi format.
        fields/data giữ nguyên như export_csv cũ để CSV không đổi."""
        if kind == "videos":
            rows = self.list_videos(limit=100000)
            fields = ["videoId", "caption", "author_username", "createdAtIso",
                      "views", "likes", "comments", "shares", "saves", "shop", "ad"]
            data = [{"videoId": v.get("videoId"), "caption": v.get("caption"),
                     "author_username": v.get("author", {}).get("username"),
                     "createdAtIso": v.get("createdAtIso"),
                     "views": v.get("stats", {}).get("views"),
                     "likes": v.get("stats", {}).get("likes"),
                     "comments": v.get("stats", {}).get("comments"),
                     "shares": v.get("stats", {}).get("shares"),
                     "saves": v.get("stats", {}).get("saves"),
                     "shop": v.get("shop"), "ad": v.get("ad")} for v in rows]
        elif kind == "products":
            rows = self.conn.execute("SELECT * FROM products").fetchall()
            fields = ["product_id", "name", "price_min", "price_max",
                      "commission_rate", "sold"]
            data = [dict(r) for r in rows]
            data = [{k: d.get(k) for k in fields} for d in data]
        elif kind == "channels":
            rows = self.conn.execute("SELECT * FROM channels").fetchall()
            fields = ["author_id", "username", "name", "followers"]
            data = [{k: dict(r).get(k) for k in fields} for r in rows]
        else:
            raise ValueError("kind phải là videos/products/channels")
        metadata = {
            "platform": "tiktok",
            "kind": kind,
            "rows": len(data),
            "exportedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "source": "tiktok-pytools",
            "completeness": "partial",
        }
        return fields, data, metadata

    def export_csv(self, kind, path):
        import csv
        fields, data, _metadata = self.export_table(kind)
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(data)
        return path

    def export_xlsx(self, kind, path):
        """XLSX 2 sheet như extension: sheet 1 "Analytics" (header + data,
        số giữ dạng số, None thành ô trống, chuỗi qua formula_safe),
        sheet 2 "Provenance" (2 cột Field/Value chứa metadata)."""
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font
        except ImportError:
            raise RuntimeError(
                "openpyxl chưa cài — chạy: pip install openpyxl") from None
        fields, data, metadata = self.export_table(kind)
        wb = Workbook()
        ws = wb.active
        ws.title = "Analytics"
        bold = Font(bold=True)
        ws.append(fields)
        for cell in ws[1]:
            cell.font = bold
        for row in data:
            ws.append([formula_safe(row.get(f)) for f in fields])
        ws.freeze_panes = "A2"
        for col in ws.columns:
            width = max((len(str(c.value)) for c in col if c.value is not None),
                        default=0)
            ws.column_dimensions[col[0].column_letter].width = min(
                max(width + 2, 10), 60)
        prov = wb.create_sheet("Provenance")
        prov.append(["Field", "Value"])
        for cell in prov[1]:
            cell.font = bold
        for key, value in metadata.items():
            prov.append([key, value])
        prov.column_dimensions["A"].width = 16
        prov.column_dimensions["B"].width = 60
        wb.save(path)
        return path

    def export_json(self, kind, path):
        """JSON {metadata, records[]} — cùng bảng với CSV/XLSX."""
        fields, data, metadata = self.export_table(kind)
        records = [{f: row.get(f) for f in fields} for row in data]
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"metadata": metadata, "records": records},
                      f, ensure_ascii=False, indent=2)
        return path

    def export_txt(self, kind, path):
        """TXT: các dòng metadata 'Field: value', dòng trống, rồi TSV
        header + rows (chuỗi qua formula_safe như XLSX)."""
        fields, data, metadata = self.export_table(kind)
        lines = [f"{key}: {value}" for key, value in metadata.items()]
        lines.append("")
        lines.append("\t".join(fields))
        for row in data:
            lines.append("\t".join(
                "" if row.get(f) is None else str(formula_safe(row.get(f)))
                for f in fields))
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")
        return path
