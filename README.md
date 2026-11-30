# tiktok-pytools — Tool Python phân tích TikTok (local-only)

Bộ tool viết từ đầu, dựa trên phân tích kiến trúc extension Ông Chú MMO
(RE A, xem `~/workspace/rea-ongchummo/REA-REPORT.md`), nhưng **không phải
extension, không copy source JS, không làm lại extension**.

- Local-only: dữ liệu lưu SQLite local, không gửi email/ID/link/caption/
  comment/cookie lên server nào. Không có gói trả phí, không có server
  license — nếu sau này muốn gating thì tự thêm bảng trạng thái
  `signedIn/plan/offline/locked/paused` + kill-switch, không bắt chước
  verify của extension. Các endpoint server-side của extension
  (pro.sanphamwin.com …) **không được gọi** từ tool này.
- Không gỡ watermark. Không bẻ khóa Pro.
- Không dùng API TikTok có auth/signature.

## Nguồn dữ liệu nào dùng được / không dùng được

| Nguồn | Dùng được? |
|---|---|
| File HTML TikTok do bạn tự lưu từ trình duyệt (Save page), có `SIGI_STATE` / `__UNIVERSAL_DATA_FOR_REHYDRATION__` / `__NEXT_DATA__` | ✅ Nguồn chính (`parse-html`) |
| Playwright mở trang bằng Chromium thật, đợi JS chạy, cuộn load thêm (`fetch`) | ✅ Thay cho lưu tay — **trên máy của bạn** (mạng trực tiếp). Trên VM này bị egress proxy chặn (`ERR_TUNNEL_CONNECTION_FAILED`, cả example.com cũng lỗi) nên live chưa chạy được ở đây; code đã test offline qua `file://` (2 video, SIGI_STATE=True) |
| File JSON/CSV export (video, comment, kênh) | ✅ Nguồn chính |
| TikWM (`tikwm.com/api/`), TikMate lookup, tikvid/tikdownloader `/api/ajaxSearch` | ⚠️ Tùy chọn, hay bị Cloudflare chặn từ VM — lỗi trả rõ ràng, tool không crash |
| `requests.get("https://www.tiktok.com/...")` trực tiếp | ❌ TikTok web hiện trả CSR shell, thường không có `SIGI_STATE` |
| API TikTok có auth/signature | ❌ Không làm |

Cách lấy HTML đúng: mở TikTok trên trình duyệt thật → vào trang kênh/video
→ `Ctrl+S` lưu trang (Complete) hoặc View-source lưu lại → đưa file cho
`parse-html`. Dữ liệu trong HTML là dữ liệu trang đã tải, không cần login
qua tool.

Hoặc dùng Playwright thay cho lưu tay (không cần lưu file nữa):

```bash
pip install playwright
python -m playwright install chromium   # hoặc dùng Chrome sẵn có
python3 -m tiktok_tools.cli fetch --url "https://www.tiktok.com/@lamdepmoingay" \
  --scrolls 5 --db tiktok.db --out-html out/page.html
# fetch mở Chromium thật, đợi SIGI_STATE, cuộn 5 lần để load thêm video,
# rồi trích video + lưu vào SQLite. Gặp captcha thì dừng và báo, không cố vượt.
# Trên VM này live bị proxy chặn, nên test bằng file local đã pass;
# trên máy Shin (mạng trực tiếp) thì chạy bình thường.
```

## Cài đặt

```bash
cd ~/workspace/tiktok-pytools
pip install -r requirements.txt   # chỉ requests
python3 -m unittest discover -s tests -v
python3 -m tiktok_tools.cli --help
```

## Lệnh CLI (map popup routes của extension thành subcommand, không làm SPA)

| Route gốc | CLI |
|---|---|
| overview | `channel` / `user` |
| advisor | `hunter` / `script` |
| products | `hunter` / `export` |
| content | `parse-html` / `comments` |
| tracking | `batch` |
| help | `--help` |

### Ví dụ thật (dữ liệu mẫu trong `data/`)

```bash
# 1. Đọc HTML đã lưu -> video chuẩn hóa (2 video mẫu)
python3 -m tiktok_tools.cli parse-html --html data/sample_page.html

# 2. Hunter: xếp hạng 6 sản phẩm mẫu
python3 -m tiktok_tools.cli hunter --file data/sample_videos.json \
  --products-file data/sample_products.json --top 6

# 3. Channel: KOC + health + golden hours cho 1 kênh
python3 -m tiktok_tools.cli channel --file data/sample_videos.json \
  --username lamdepmoingay --followers 120000

# 4. Thống kê 1 user
python3 -m tiktok_tools.cli user --username reviewchuan \
  --file data/sample_videos.json --followers 45000

# 5. Phân loại intent comment (keyword-based, có thể sai)
python3 -m tiktok_tools.cli comments --file data/sample_comments.json

# 6. Tạo kịch bản Hook->Pain->Demo->Proof->CTA (không dùng AI server)
python3 -m tiktok_tools.cli script --file data/sample_videos.json \
  --products-file data/sample_products.json --product "Serum vitamin C"

# 7. Tải video (3 tầng: direct CDN -> tikwm -> tikmate -> tikvid)
python3 -m tiktok_tools.cli download --url "https://www.tiktok.com/@x/video/7510000000000001" \
  --out out/video.mp4 --resolve

# 8. Export CSV từ SQLite
python3 -m tiktok_tools.cli export --db tiktok.db --kind videos --out out/videos.csv

# 9. Batch: quét list kênh, snapshot growth (tối đa 500 kênh/list)
python3 -m tiktok_tools.cli batch --file data/sample_channels.json \
  --videos-file data/sample_videos.json --db tiktok.db --out-dir out/batch
```

## Cấu trúc DB (SQLite, `store.py`)

`videos` (dedup `video_id`), `products`, `channels`, `snapshots`
(kind `video`/`channel`, để tính recent velocity + tốc độ bán + growth),
`comments`, `playlists` + `playlist_items` (cap 5000, dedup
`platform:videoId`, shuffle giữ bài đang phát ở đầu),
`watchlists` (Affiliate Hub local: channel/video/product),
`settings` (cài đặt tách riêng).

Library item: title cắt 200 ký tự, caption 4000, hashtag tối đa 30.

## Công thức scoring / KOC — của tool này, minh bạch

- **Baseline = median views** (không dùng mean — mean bị video viral kéo lệch).
- **Velocity** = views/giờ (video <48h) hoặc views/ngày (video cũ).
  Recent velocity = tăng view giữa 2 snapshot cùng 1 video.
- **ER** = (like+comment+share+save)/views×100, hiển thị per 100 views;
  kèm Like%/Comment%/Share%/Save% riêng.
- **Standout** theo hằng số `[2,5,10]`: ≥2× median → Standout (1 sao),
  ≥5× → Big standout (2 sao), ≥10× → Breakout (3 sao).
- **Rising**: 3 căn cứ recent/peers/baseline, còn lại
  insufficient/off/none. *“Rising là dấu hiệu xem kỹ, không phải kết luận.”*
- **Unusual**: 4 lý do low-er, likes-per-comment-high/low, low-reach.
- **Hot product**: `rise` = số đơn bán thêm/ngày, hiển thị `+{n} sold/day`;
  `level` rising-fast/rising/spotted; `heat` 0–5 theo doanh thu tuần này
  vs tuần trước (surging 5 / hot 4 / warm 3 / up 2 / flat 1 / down 0);
  `crowd` few/some/many; Avoid: declining/crowded/spike/concentrated.
  Niche theo mùa: tet/noel.
- **Win-check**: 11 tiêu chí / 4 nhóm Demand (evidence/current/repeat),
  Economics (perOrder/rate/price/stability), Quality&shop (rating/shop),
  Content (reach/spread); mỗi tiêu chí good/mid/bad/unknown; điểm dạng
  khoảng low–high; band Very good/Good/Fair/Poor/Very poor; verdict
  Go/Try/Watch/Skip. Video quảng cáo **không** tính vào điểm. Cảnh báo:
  hết hàng, hoa hồng bị cắt, số đã bán giảm, số liệu cũ >1 ngày.
- **Product numbers**: tốc độ bán = chênh lệch số đã bán giữa 2 lần đọc /
  khoảng thời gian, cần ≥2 snapshot (lần đầu chỉ hiện Measuring);
  perHour/perDay; sold giảm → cảnh báo unusual; freshness
  measuring/pending/stale/deferred. Hoa hồng/đơn = giá × tỉ lệ;
  hòa vốn mẫu = giá mẫu / hoa hồng mỗi đơn; thu nhập/ngày tối đa =
  hoa hồng/đơn × số đơn/ngày — ghi rõ là **trần thị trường, không phải
  thu nhập riêng**.
- **KOC /100** = Reach 25 + Engagement 25 + Consistency 25 + Shop selling 25
  (trọng số trong `channel.py:KOC_WEIGHTS`).
- **Health** weak/fair/good từ 6 thành phần Reach/Engagement/Consistency/
  Momentum/Breakout/Shop.
- **Golden hours**: nhóm (thứ 0–6, khung 3h 0–7), xếp theo median views.
- **Grid analytics**: bảng video 23 cột (14 cột đầu free ở gốc, 9 cột sau
  Pro ở gốc — tool local này không gating, mọi cột đều dùng được); bảng
  sản phẩm sort theo số video rồi tổng view; sort key: upload date /
  duration / views / likes / comments / shares / saves / velocity / standout;
  filter Shop only / Ads / Organic / Rising, caption, khoảng ngày, hashtag.
  Posting heatmap 7 ngày × khung giờ; lift hashtag/sound = median nhóm /
  median chung — *“Correlation, not causation.”* By upload date tối đa
  120 video mới nhất. Export CSV tên
  `tiktok-grid-{path}-{keyword}-{YYYYMMDD-HHMM}.csv`, dữ liệu export =
  dữ liệu đã load + filter hiện tại.
- **Competition check**: chỉ đếm trên video đã load, ghi rõ phạm vi.
  **Search insights** verdict Open/Competitive/Saturated theo ngưỡng
  tự định nghĩa trong `products.py:search_insights` (số video, median,
  % fresh, % Shop, % Ads, số creator).
- **Comment intent**: keyword-based, 11 nhóm Price, WhereToBuy, Stock,
  Shipping, Contact, Suitability, SocialProof, Authenticity, Complaint,
  PromoDistrust, Other; khớp tiếng Việt có dấu + ASCII-fold; cho phép
  custom keywords. Luôn ghi chú *“Keyword-based, may be wrong.”*
- **Affiliate Hub**: watchlist local, 3 tab channel/video/product;
  compare chỉ hiện dòng khác nhau khi bật; product có Sold low/high,
  Orders/day low/high, Income/day low/high, Last snapshot.

## Download — 3 tầng, tải cứng

1. CDN TikTok trực tiếp, header `Referer: https://www.tiktok.com/`.
2. Provider: tikwm (chấp nhận nhiều tên field: url/play_url/playAddr/
   address), tikmate (đổi video ID lấy token → `.../download/<token>/<id>.mp4`,
   bản thường/HD), tikvid/tikdownloader qua `/api/ajaxSearch`.
3. Fallback + backoff: provider trả 401/403/429 → khóa nhóm dịch vụ đó
   1 giờ, lần chặn đầu ngưỡng nhanh 1.5s giữa 2 lần thử.

Tải cứng: HEAD kiểm tra Content-Length/Last-Modified trước, tải Range +
stream ghi file trực tiếp (không base64 16MB qua message), validator
Last-Modified (nguồn đổi giữa chừng → `source-changed`), credentials omit,
redirect → lỗi, `Cache-Control: no-store`, URL phải HTTPS và trong allowlist.
Tên file sanitize: cắt khoảng trắng/dấu chấm cuối, chặn tên hệ thống Windows
(con/prn/aux/nul/com1-9/lpt1-9), mặc định `video.mp4` / `video.mp3`.
Subtitle VTT/SRT, ảnh JPEG/PNG/WebP.

## Privacy

Mặc định local-only. Không gửi email/ID/link/caption/comment/cookie đi đâu.
Nếu cần export dữ liệu nhạy cảm thì thay bằng mã ngẫu nhiên theo phiên.
Bug report chỉ khi người dùng tự gửi (chưa implement trong v1).

## Ngoài phạm vi v1

Cleanup / growth / onboarding (theo phân tích cụm 4) — không cần trong
tool Python v1. Script studio không dùng AI server. Export chỉ CSV
(không XLSX trong v1).

## Dữ liệu mẫu

`data/sample_videos.json` (12 video VN), `data/sample_products.json`
(6 sản phẩm seed — **dữ liệu mẫu demo, ghi rõ trong file**), 
`data/sample_page.html` (HTML nhỏ chứa SIGI_STATE, 2 video),
`data/sample_comments.json`, `data/sample_channels.json`.
