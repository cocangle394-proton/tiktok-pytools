"""CLI — map popup routes của extension thành subcommand (không làm SPA):

  overview  -> channel / koc-finder
  advisor   -> hunter / script / advisor
  products  -> hunter / export / top-videos
  content   -> parse-html / comments / comments-collect
  tracking  -> batch
  media     -> download / to-mp3 / share-card
  library   -> bookmark
  report    -> report (HTML 1 trang)
  sound     -> sound-count
  help      -> --help

Tool local-only, không gửi dữ liệu lên server nào.
"""
from __future__ import annotations

import argparse
import json
import sys
import time

from .advisor import print_advisor_suggestion
from .batch import export_batch, scan_channels
from .channel import (channel_stats, golden_hours, health, koc_finder_csv,
                      koc_finder_rows, koc_score)
from .comments import classify_many, intent_summary
from .douyin import music_id_from_url
from .download import (DownloadError, download_file, download_many,
                       resolve_video_url, to_mp3)
from .normalize import normalize_many
from .parse_html import parse_html_file
from .playwright_fetch import (FetchError, collect_comments,
                               export_comments_csv, export_comments_json,
                               fetch_videos, sound_count)
from .products import (competition_check, export_grid_csv, grid_rows,
                       group_videos_by_product, hunter_rank, product_table,
                       search_insights)
from .providers import ProviderError
from .report import write_channel_report
from .scoring import engagement_rate, median, standout, velocity, win_check
from .scripts import build_script
from .sharecard import make_share_card
from .store import Store
from .top_videos import print_top_videos

EPILOG = ("Popup routes (Affiliate Hub) map thành CLI: overview=channel, "
          "advisor=hunter/script, products=hunter/export, "
          "content=parse-html/comments, tracking=batch, help=--help.")


def _load_videos(args):
    videos = []
    if getattr(args, "file", None):
        with open(args.file, encoding="utf-8") as f:
            data = json.load(f)
        raw = data.get("videos") if isinstance(data, dict) else data
        # File có thể là aweme thô hoặc đã chuẩn hóa.
        if raw and isinstance(raw[0], dict) and "stats" in raw[0] and "videoId" in raw[0]:
            videos = raw
        else:
            videos = normalize_many(raw)
    if getattr(args, "html", None):
        videos += parse_html_file(args.html)
    if getattr(args, "db", None):
        store = Store(args.db)
        videos += store.list_videos(limit=10000)
        store.close()
    # Dedup theo videoId, giữ bản đầu.
    seen, out = set(), []
    for v in videos:
        if v.get("videoId") and v["videoId"] not in seen:
            seen.add(v["videoId"])
            out.append(v)
    return out


def _load_products(args):
    if getattr(args, "products_file", None):
        with open(args.products_file, encoding="utf-8") as f:
            data = json.load(f)
        return data.get("products") if isinstance(data, dict) else data
    # Suy ra từ video: gom theo productId.
    videos = _load_videos(args)
    grouped = group_videos_by_product(videos)
    return [{"id": pid, "name": (vs[0].get("products") or [{}])[0].get("title") or pid,
             "sold": 0} for pid, vs in grouped.items()]


def _out(obj, args):
    text = json.dumps(obj, ensure_ascii=False, indent=2, default=str)
    if getattr(args, "out", None):
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"Đã ghi {args.out}")
    else:
        print(text)


def cmd_fetch(args):
    try:
        videos, html, info = fetch_videos(
            args.url, scrolls=args.scrolls, wait_ms=args.wait,
            headless=not args.headed, executable_path=args.executable_path,
            proxy=args.proxy)
    except FetchError as e:
        print(f"fetch lỗi: {e}", file=sys.stderr)
        print("Fallback: lưu trang bằng trình duyệt thật (Ctrl+S) rồi dùng "
              "parse-html --html <file>.", file=sys.stderr)
        return 1
    print(f"fetch: {info['url']} | title: {info['title']} | "
          f"SIGI_STATE={info['has_sigi']} | captcha={info['captcha']} | "
          f"{len(videos)} video")
    if args.out_html:
        with open(args.out_html, "w", encoding="utf-8") as f:
            f.write(html)
        print(f"Đã lưu HTML: {args.out_html}")
    if args.db:
        store = Store(args.db)
        for v in videos:
            store.upsert_video(v)
        store.close()
        print(f"Đã lưu {len(videos)} video vào {args.db}")
    _out(videos, args)
    return 0


def cmd_top_videos(args):
    videos = _load_videos(args)
    result = print_top_videos(videos, top_n=args.top)
    if args.out:
        _out(result, args)
    return 0


def cmd_report(args):
    videos = _load_videos(args)
    if args.username:
        videos = [v for v in videos
                  if v.get("author", {}).get("username") == args.username]
    products = _load_products(args) if getattr(args, "products_file", None) else None
    path = write_channel_report(videos, args.username or "",
                                args.followers, args.out, products=products)
    print(f"Đã ghi báo cáo: {path} ({len(videos)} video)")
    return 0


def cmd_advisor(args):
    videos = _load_videos(args)
    result = print_advisor_suggestion(videos, top_n=args.top)
    if args.out:
        _out(result, args)
    return 0


def cmd_koc_finder(args):
    with open(args.file, encoding="utf-8") as f:
        data = json.load(f)
    channels = data.get("channels") if isinstance(data, dict) else data
    if getattr(args, "videos_file", None):
        args.file = args.videos_file
        videos = _load_videos(args)
        args.file = None
        by_author = {}
        for v in videos:
            by_author.setdefault(v.get("author", {}).get("username"), []).append(v)
        for ch in channels:
            if not ch.get("videos"):
                ch["videos"] = by_author.get(ch.get("username"), [])
    rows = koc_finder_rows(channels)
    if args.out:
        path = koc_finder_csv(channels, args.out)
        print(f"koc-finder: {len(rows)} kênh -> {path}")
    else:
        _out(rows, args)
    return 0


def cmd_comments_collect(args):
    try:
        comments = collect_comments(
            args.url, max_comments=args.max,
            headless=not args.headed, executable_path=args.executable_path,
            proxy=args.proxy, idle_timeout_s=args.idle,
            max_duration_s=args.max_duration)
    except FetchError as e:
        print(f"comments-collect lỗi: {e}", file=sys.stderr)
        print("Fallback: mở trang video bằng trình duyệt thật để giải "
              "captcha (nếu có) rồi thử lại.", file=sys.stderr)
        return 1
    print(f"comments-collect: {len(comments)} comment từ {args.url}")
    completeness = "complete" if len(comments) < args.max else "partial"
    if args.out:
        if args.format == "csv":
            export_comments_csv(comments, args.out, video_url=args.url,
                                completeness=completeness)
        else:
            export_comments_json(comments, args.out, video_url=args.url,
                                 completeness=completeness)
        print(f"Đã ghi {args.out}")
    else:
        _out(comments, args)
    return 0


def cmd_sound_count(args):
    mid = (args.music_id or "").strip()
    if not mid and args.url:
        mid = music_id_from_url(args.url)
    if not mid:
        print("sound-count lỗi: cần --music-id hoặc --url trang /music/",
              file=sys.stderr)
        return 2
    try:
        result = sound_count(
            mid, headless=not args.headed,
            executable_path=args.executable_path, proxy=args.proxy)
    except FetchError as e:
        print(f"sound-count lỗi: {e}", file=sys.stderr)
        return 1
    if result["found"]:
        print(f"sound-count: music {result['music_id']} -> "
              f"{result['count']} video (raw: {result['raw']})")
    else:
        print(f"sound-count: music {result['music_id']} -> "
              "không tìm thấy số video trên trang")
    _out(result, args)
    return 0


def cmd_to_mp3(args):
    import os
    out = args.out
    if not out:
        base, _ext = os.path.splitext(args.input)
        out = base + ".mp3"
    try:
        path = to_mp3(args.input, out, bitrate=args.bitrate,
                      sample_rate=args.sample_rate, channels=args.channels)
    except DownloadError as e:
        print(f"to-mp3 lỗi: {e}", file=sys.stderr)
        return 1
    print(f"Đã chuyển -> {path} ({os.path.getsize(path)} bytes)")
    return 0


def cmd_bookmark(args):
    if args.action == "add" and (not args.title or not args.url):
        print("bookmark add cần --title và --url", file=sys.stderr)
        return 2
    if args.action in ("note", "show", "del") and args.id is None:
        print(f"bookmark {args.action} cần ID", file=sys.stderr)
        return 2
    store = Store(args.db)
    try:
        if args.action == "add":
            bid = store.add_bookmark(args.title, args.url, kind=args.kind)
            print(f"Đã thêm bookmark #{bid}: {args.title}")
        elif args.action == "list":
            rows = store.list_bookmarks(kind=args.kind)
            for r in rows:
                print(f"#{r['id']} [{r['kind']}] {r['title']} | {r['url']}")
            print(f"bookmark: {len(rows)} mục")
        elif args.action == "note":
            updated = store.set_note(args.id, args.text,
                                     expected_updated_at=args.expected)
            print(f"Đã ghi chú cho bookmark #{args.id} (updated_at={updated})")
        elif args.action == "show":
            bm = store.get_bookmark(args.id)
            if not bm:
                print(f"Không có bookmark #{args.id}", file=sys.stderr)
                return 1
            print(f"#{bm['id']} [{bm['kind']}] {bm['title']} | {bm['url']}")
            note = store.get_note(args.id)
            if note:
                print(f"Ghi chú: {note['note']}")
        elif args.action == "del":
            n = store.delete_bookmark(args.id)
            print(f"Đã xóa bookmark #{args.id} ({n} dòng)")
    except ValueError as e:
        print(f"bookmark lỗi: {e}", file=sys.stderr)
        return 1
    finally:
        store.close()
    return 0


def cmd_share_card(args):
    try:
        path = make_share_card(args.title, args.stat or [], args.out,
                               url=args.url)
    except ImportError as e:
        print(f"share-card lỗi: {e}", file=sys.stderr)
        return 1
    print(f"Đã vẽ thẻ -> {path} (1080x1080)")
    return 0


def cmd_parse_html(args):
    videos = parse_html_file(args.html)
    if args.db:
        store = Store(args.db)
        for v in videos:
            store.upsert_video(v)
        store.close()
    print(f"parse-html: {len(videos)} video từ {args.html}")
    _out(videos, args)


def cmd_video(args):
    try:
        url, hd, provider = resolve_video_url(args.url)
    except ProviderError as e:
        print(f"video: lỗi provider: {e}", file=sys.stderr)
        return 1
    _out({"url": args.url, "video_url": url, "hd_url": hd, "provider": provider}, args)
    return 0


def cmd_user(args):
    videos = [v for v in _load_videos(args)
              if v.get("author", {}).get("username") == args.username]
    _out({"username": args.username, "videos": len(videos),
          "stats": channel_stats(videos, args.followers)}, args)
    return 0


def cmd_hunter(args):
    videos = _load_videos(args)
    products = _load_products(args)
    grouped = group_videos_by_product(videos)
    ranked = hunter_rank(products, grouped)
    top = ranked[:args.top]
    for r in top:
        print(f"#{r['rank']} {r['name']} | score {r['score']} | heat {r['heat']} "
              f"| level {r['level']} | crowd {r['crowd']} | rise +{r['rise']} sold/day "
              f"| videos {r['video_count']} | median {int(r['median_views']):,}")
    if args.out:
        _out(top, args)
    return 0


def cmd_channel(args):
    videos = _load_videos(args)
    if args.username:
        videos = [v for v in videos if v.get("author", {}).get("username") == args.username]
    st = channel_stats(videos, args.followers)
    result = {"stats": st, "koc": koc_score(videos, args.followers),
              "health": health(videos, args.followers),
              "golden_hours": golden_hours(videos)[:10]}
    print(f"channel: {len(videos)} video | typical views {int(st['typical_views']):,} "
          f"| KOC {result['koc']['total']}/100 | health {result['health']['overall']}")
    _out(result, args)
    return 0


def cmd_download(args):
    try:
        url = args.url
        if args.resolve:
            url, _hd, provider = resolve_video_url(args.url)
            print(f"resolve qua {provider}: {url}")
        r = download_file(url, args.out, kind=args.kind)
        print(f"Đã tải: {r['path']} ({r['bytes']} byte)")
    except Exception as e:
        print(f"download lỗi: {e}", file=sys.stderr)
        return 1
    return 0


def cmd_comments(args):
    with open(args.file, encoding="utf-8") as f:
        data = json.load(f)
    comments = data.get("comments") if isinstance(data, dict) else data
    classified = classify_many(comments)
    result = {"summary": intent_summary(classified), "items": classified,
              "note": "Keyword-based, may be wrong."}
    _out(result, args)
    return 0


def cmd_script(args):
    videos = _load_videos(args)
    products = _load_products(args)
    product = products[0] if products else {"name": args.product or "sản phẩm"}
    if args.product:
        for p in products:
            if args.product in (p.get("name") or "") or args.product == p.get("id"):
                product = p
                break
    questions = []
    if getattr(args, "comments_file", None):
        with open(args.comments_file, encoding="utf-8") as f:
            data = json.load(f)
        comments = data.get("comments") if isinstance(data, dict) else data
        questions = [c.get("text", "") for c in classify_many(comments)
                     if c["intent"] in ("Price", "WhereToBuy", "Suitability")][:3]
    result = build_script(product, videos, questions)
    _out(result, args)
    return 0


def cmd_export(args):
    store = Store(args.db)
    fmt = getattr(args, "format", "csv")
    try:
        if fmt == "xlsx":
            path = store.export_xlsx(args.kind, args.out)
        elif fmt == "json":
            path = store.export_json(args.kind, args.out)
        elif fmt == "txt":
            path = store.export_txt(args.kind, args.out)
        else:
            path = store.export_csv(args.kind, args.out)
    except RuntimeError as e:
        store.close()
        print(f"Lỗi: {e}")
        return 2
    store.close()
    print(f"Đã export {args.kind} -> {path}")
    return 0


def cmd_batch(args):
    with open(args.file, encoding="utf-8") as f:
        data = json.load(f)
    channels = data.get("channels") if isinstance(data, dict) else data
    videos = []
    videos_file = getattr(args, "file_videos", None)
    if videos_file:
        args.file = videos_file
        videos = _load_videos(args)
        args.file = None
    by_author = {}
    for v in videos:
        by_author.setdefault(v.get("author", {}).get("username"), []).append(v)
    store = Store(args.db)
    results = scan_channels(channels, store, lambda ch: by_author.get(ch.get("username"), []))
    store.close()
    paths = export_batch(results, videos, args.out_dir)
    print(f"batch: {len(results)} kênh -> {paths}")
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="tiktok_tools",
                                description="Tool Python local-only phân tích TikTok.",
                                epilog=EPILOG)
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("fetch", help="Mở trang TikTok bằng Playwright (Chromium thật), trích video — thay cho lưu tay")
    a.add_argument("--url", required=True); a.add_argument("--scrolls", type=int, default=5)
    a.add_argument("--wait", type=int, default=3000); a.add_argument("--headed", action="store_true")
    a.add_argument("--executable-path"); a.add_argument("--proxy")
    a.add_argument("--db"); a.add_argument("--out-html"); a.add_argument("--out")
    a.set_defaults(func=cmd_fetch)

    a = sub.add_parser("parse-html", help="Đọc HTML đã lưu, trích video (SIGI_STATE)")
    a.add_argument("--html", required=True); a.add_argument("--db"); a.add_argument("--out")
    a.set_defaults(func=cmd_parse_html)

    a = sub.add_parser("video", help="Resolve link video qua provider (tikwm/tikmate)")
    a.add_argument("--url", required=True); a.add_argument("--out")
    a.set_defaults(func=cmd_video)

    a = sub.add_parser("user", help="Thống kê 1 kênh (overview)")
    a.add_argument("--username", required=True); a.add_argument("--file"); a.add_argument("--db")
    a.add_argument("--followers", type=int, default=0); a.add_argument("--out")
    a.set_defaults(func=cmd_user)

    a = sub.add_parser("hunter", help="Xếp hạng sản phẩm win/hot (advisor/products)")
    a.add_argument("--file"); a.add_argument("--db"); a.add_argument("--products-file")
    a.add_argument("--top", type=int, default=10); a.add_argument("--out")
    a.set_defaults(func=cmd_hunter)

    a = sub.add_parser("channel", help="Channel stats + KOC + golden hours (overview)")
    a.add_argument("--file"); a.add_argument("--db"); a.add_argument("--username")
    a.add_argument("--followers", type=int, default=0); a.add_argument("--out")
    a.set_defaults(func=cmd_channel)

    a = sub.add_parser("download", help="Tải video/ảnh/audio/subtitle")
    a.add_argument("--url", required=True); a.add_argument("--out", required=True)
    a.add_argument("--kind", default="video", choices=["video", "audio", "image", "subtitle"])
    a.add_argument("--resolve", action="store_true")
    a.set_defaults(func=cmd_download)

    a = sub.add_parser("comments", help="Phân loại intent comment (content)")
    a.add_argument("--file", required=True); a.add_argument("--out")
    a.set_defaults(func=cmd_comments)

    a = sub.add_parser("script", help="Tạo kịch bản Hook->Pain->Demo->Proof->CTA (advisor)")
    a.add_argument("--file"); a.add_argument("--db"); a.add_argument("--products-file")
    a.add_argument("--product"); a.add_argument("--comments-file"); a.add_argument("--out")
    a.set_defaults(func=cmd_script)

    a = sub.add_parser("export", help="Export CSV/XLSX/JSON/TXT từ SQLite")
    a.add_argument("--db", required=True); a.add_argument("--kind", required=True,
                    choices=["videos", "products", "channels"]); a.add_argument("--out", required=True)
    a.add_argument("--format", default="csv", choices=["csv", "xlsx", "json", "txt"],
                   help="định dạng xuất (mặc định csv; xlsx cần openpyxl, "
                   "xlsx có 2 sheet Analytics + Provenance như extension)")
    a.set_defaults(func=cmd_export)

    a = sub.add_parser("top-videos", help="Top video theo sản phẩm (nhiều view nhất)")
    a.add_argument("--file"); a.add_argument("--db"); a.add_argument("--products-file")
    a.add_argument("--top", type=int, default=3); a.add_argument("--out")
    a.set_defaults(func=cmd_top_videos)

    a = sub.add_parser("report", help="Báo cáo kênh 1 trang HTML (KOC, heatmap, top-5)")
    a.add_argument("--file"); a.add_argument("--db"); a.add_argument("--products-file")
    a.add_argument("--username", default="")
    a.add_argument("--followers", type=int, default=0)
    a.add_argument("--out", required=True, help="File .html đích")
    a.set_defaults(func=cmd_report)

    a = sub.add_parser("advisor", help="Gợi ý niche/topic/production mode")
    a.add_argument("--file"); a.add_argument("--db")
    a.add_argument("--top", type=int, default=5); a.add_argument("--out")
    a.set_defaults(func=cmd_advisor)

    a = sub.add_parser("koc-finder", help="Tìm KOC: CSV 12 cột cho list kênh")
    a.add_argument("--file", required=True, help="JSON list kênh {username, followers, videos}")
    a.add_argument("--videos-file", help="JSON video, gom theo author nếu kênh chưa có videos")
    a.add_argument("--out", help="File CSV đích (không có thì in JSON)")
    a.set_defaults(func=cmd_koc_finder)

    a = sub.add_parser("comments-collect", help="Thu thập comment 1 video bằng Playwright (tối đa 50.000, dừng khi 20s không có comment mới)")
    a.add_argument("--url", required=True)
    a.add_argument("--max", type=int, default=50000)
    a.add_argument("--format", default="json", choices=["json", "csv"])
    a.add_argument("--out")
    a.add_argument("--idle", type=int, default=20, help="giây không có comment mới thì dừng (mặc định 20)")
    a.add_argument("--max-duration", type=int, default=1800, help="tối đa giây cho 1 lần chạy (mặc định 1800 = 30 phút)")
    a.add_argument("--headed", action="store_true")
    a.add_argument("--executable-path"); a.add_argument("--proxy")
    a.set_defaults(func=cmd_comments_collect)

    a = sub.add_parser("sound-count", help="Đếm số video dùng 1 sound: mở /music/<id> bằng Playwright")
    a.add_argument("--music-id")
    a.add_argument("--url", help="URL trang /music/<id> (thay cho --music-id)")
    a.add_argument("--out")
    a.add_argument("--headed", action="store_true")
    a.add_argument("--executable-path"); a.add_argument("--proxy")
    a.set_defaults(func=cmd_sound_count)

    a = sub.add_parser("to-mp3", help="Chuyển audio sang MP3 bằng ffmpeg (192k/44.1k/stereo)")
    a.add_argument("input", help="File audio/video nguồn")
    a.add_argument("--out", help="File MP3 đích (mặc định: đổi đuôi nguồn thành .mp3)")
    a.add_argument("--bitrate", default="192k"); a.add_argument("--sample-rate", type=int, default=44100)
    a.add_argument("--channels", type=int, default=2)
    a.set_defaults(func=cmd_to_mp3)

    a = sub.add_parser("bookmark", help="Bookmark + ghi chú (lưu SQLite)")
    a.add_argument("action", choices=["add", "list", "note", "show", "del"])
    a.add_argument("id", nargs="?", type=int, help="ID bookmark (cho note/show/del)")
    a.add_argument("--db", default="tiktok.db")
    a.add_argument("--title"); a.add_argument("--url")
    a.add_argument("--kind", default="video", choices=["video", "photo", "product", "channel"])
    a.add_argument("--text", help="Nội dung ghi chú (cho note)")
    a.add_argument("--expected", type=int, default=None, help="updated_at kỳ vọng, để kiểm tra conflict")
    a.set_defaults(func=cmd_bookmark)

    a = sub.add_parser("share-card", help="Vẽ thẻ chia sẻ 1080x1080 PNG (cần Pillow; QR cần qrcode)")
    a.add_argument("--title", required=True); a.add_argument("--stat", action="append", default=[])
    a.add_argument("--out", required=True); a.add_argument("--url", help="URL để vẽ QR")
    a.set_defaults(func=cmd_share_card)

    a = sub.add_parser("batch", help="Quét list kênh, snapshot growth (tracking)")
    a.add_argument("--file", required=True); a.add_argument("--db", default="tiktok.db")
    a.add_argument("--videos-file", dest="file_videos"); a.add_argument("--out-dir", default="out/batch")
    a.set_defaults(func=cmd_batch)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args) or 0


if __name__ == "__main__":
    raise SystemExit(main())
