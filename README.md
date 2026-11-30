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

Phụ thuộc tùy chọn (chỉ cho lệnh tương ứng, thiếu thì lệnh đó báo lỗi rõ,
các lệnh khác vẫn chạy):
- `pip install playwright` + `python -m playwright install chromium` — lệnh
  `fetch`, `comments-collect`, `sound-count`.
- `ffmpeg` — lệnh `to-mp3` (kiểm tra: `which ffmpeg`).
- `pip install pillow qrcode` — lệnh `share-card` (Pillow bắt buộc, `qrcode`
  chỉ cho phần QR; thiếu `qrcode` thì thẻ vẫn vẽ, chỗ QR để placeholder).

## Lệnh CLI (map popup routes của extension thành subcommand, không làm SPA)

| Route gốc | CLI |
|---|---|
| overview | `channel` / `user` / `koc-finder` / `report` |
| advisor | `hunter` / `script` / `advisor` |
| products | `hunter` / `export` / `top-videos` |
| content | `parse-html` / `comments` / `comments-collect` |
| tracking | `batch` |
| media | `download` / `to-mp3` / `share-card` |
| library | `bookmark` |
| sound | `sound-count` |
| help | `--help` |

Tổng 20 subcommand: `fetch`, `parse-html`, `video`, `user`, `hunter`,
`channel`, `download`, `comments`, `script`, `export`, `top-videos`,
`report`, `advisor`, `koc-finder`, `comments-collect`, `sound-count`,
`to-mp3`, `bookmark`, `share-card`, `batch`.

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

# 8. Export từ SQLite (csv mặc định; xlsx/json/txt qua --format)
python3 -m tiktok_tools.cli export --db tiktok.db --kind videos --out out/videos.csv
python3 -m tiktok_tools.cli export --db tiktok.db --kind videos --out out/videos.xlsx --format xlsx
# xlsx có 2 sheet như extension: "Analytics" (header + data) và "Provenance"
# (metadata Field/Value); json là {metadata, records[]}, txt là metadata + TSV.
# xlsx cần openpyxl: pip install openpyxl

# 9. Batch: quét list kênh, snapshot growth (tối đa 500 kênh/list)
python3 -m tiktok_tools.cli batch --file data/sample_channels.json \
  --videos-file data/sample_videos.json --db tiktok.db --out-dir out/batch

# 10. Top video của từng sản phẩm (nhiều view nhất)
python3 -m tiktok_tools.cli top-videos --file data/sample_videos.json --top 2

# 11. Báo cáo kênh 1 trang HTML (KOC, heatmap 7x8, top-5 video/sản phẩm)
python3 -m tiktok_tools.cli report --file data/sample_videos.json \
  --username lamdepmoingay --followers 120000 --out out/report.html

# 12. Advisor: gợi ý niche/topic/production mode (của tool)
python3 -m tiktok_tools.cli advisor --file data/sample_videos.json --top 3

# 13. KOC finder: CSV 12 cột cho list kênh
python3 -m tiktok_tools.cli koc-finder --file data/sample_channels.json \
  --videos-file data/sample_videos.json --out out/koc.csv

# 14. Thu thập comment 1 video bằng Playwright (tối đa 50.000)
python3 -m tiktok_tools.cli comments-collect \
  --url "https://www.tiktok.com/@x/video/7510000000000001" \
  --max 1000 --format csv --out out/comments.csv

# 15. Đếm số video dùng 1 sound
python3 -m tiktok_tools.cli sound-count --music-id 7320000000000000001

# 16. Chuyển audio sang MP3 (ffmpeg 192k/44.1k/stereo)
python3 -m tiktok_tools.cli to-mp3 out/video.mp4 --out out/video.mp3

# 17. Bookmark + ghi chú
python3 -m tiktok_tools.cli bookmark add --title "Son kem hot" \
  --url "https://www.tiktok.com/@shop/video/7510000000000001" --db tiktok.db
python3 -m tiktok_tools.cli bookmark note 1 --text "hook: giá rẻ" --db tiktok.db
python3 -m tiktok_tools.cli bookmark list --db tiktok.db

# 18. Vẽ thẻ chia sẻ 1080x1080 PNG (cần Pillow; QR cần qrcode)
python3 -m tiktok_tools.cli share-card --title "@lamdepmoingay" \
  --stat "Median views: 76.500" --stat "Videos: 12" --out out/card.png
```

## Cấu trúc DB (SQLite, `store.py`)

`videos` (dedup `video_id`), `products`, `channels`, `snapshots`
(kind `video`/`channel`, để tính recent velocity + tốc độ bán + growth),
`comments`, `playlists` + `playlist_items` (cap 5000, dedup
`platform:videoId`, shuffle giữ bài đang phát ở đầu),
`watchlists` (Affiliate Hub local: channel/video/product),
`settings` (cài đặt tách riêng),
`provider_state` (provider bị khóa đến khi nào, lỗi gần nhất),
`resolve_cache` (cache resolve URL: TTL 30s chung, 60s cho TikWM),
`bookmarks` + `notes` (cap 300 bookmark, mỗi item ≤51200 byte JSON).

Library item: title cắt 200 ký tự, caption 4000, hashtag tối đa 30.

Snapshot merge (quy tắc của tool): thêm snapshot mới mà đã có snapshot
cùng item trong cửa sổ thì cập nhật dòng cũ thay vì thêm dòng mới —
video 6h, channel 1h, product 30p; cap 365 snapshot/item.

## Công thức scoring / KOC — của tool này, minh bạch

- **Baseline = median views** (không dùng mean — mean bị video viral kéo lệch).
- **Velocity** = views/giờ (video <48h) hoặc views/ngày (video cũ).
  Recent velocity = tăng view giữa 2 snapshot cùng 1 video, **chỉ tính
  khi 2 snapshot cách nhau ≥1h; trả null khi view giảm** (không tính
  velocity âm).
- **ER** = (like+comment+share+save)/views×100, hiển thị per 100 views;
  kèm Like%/Comment%/Share%/Save% riêng.
- **Standout** theo hằng số `[2,5,10]`: ≥2× median → Standout (1 sao),
  ≥5× → Big standout (2 sao), ≥10× → Breakout (3 sao).
- **Rising**: 3 căn cứ recent/peers/baseline, còn lại
  insufficient/off/none. *“Rising là dấu hiệu xem kỹ, không phải kết luận.”*
  Filter `rising_only` kiểm tra `rising()`, không kiểm tra `standout()`
  (đã sửa bug cũ).
- **Unusual**: 4 lý do low-er, likes-per-comment-high/low, low-reach.
- **Sort**: giá trị thiếu (None) xếp cuối cả 2 chiều, hòa nhau giữ thứ tự
  gốc (tie-break theo index).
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
  **dùng snapshot đầu→cuối, span ≥24h mới tính tốc độ/ngày** (dưới 24h
  thì measuring); tốc độ và thu nhập trả **khoảng low/high** (số đã bán
  dạng rút gọn như "1,2k" vốn là khoảng); perHour/perDay; sold giảm →
  tốc độ null + cảnh báo unusual; freshness
  measuring/pending/stale/deferred. Hoa hồng/đơn = giá × tỉ lệ;
  **hòa vốn mẫu = ceil(giá mẫu / hoa hồng mỗi đơn)**; thu nhập/ngày tối đa =
  hoa hồng/đơn × số đơn/ngày — ghi rõ là **trần thị trường, không phải
  thu nhập riêng**. Lưu ý: tool dùng tỉ lệ hoa hồng theo **phần trăm**
  (12 = 12%), khác extension dùng phân số 0–1.
- **Bảng sản phẩm**: 1 video chỉ tính cho 1 sản phẩm (sản phẩm hợp lệ
  đầu tiên, id phải là 10–25 chữ số); video không có id hợp lệ thì
  không tính.
- **parseCompactCount** (`parse_text.py`, theo công thức client đã kiểm
  chứng): "12.4K" → 12400 [12350, 12499]; "1,2tr" → 1200000;
  "1,5 triệu" → 1500000; hỗ trợ k/nghìn/vạn/triệu/ức/tỷ/tr/m/b/t +
  K/M/B + Nga/Trung; "1,2k+" → floor (từ 1200 trở lên). **parsePrice**:
  "189k" → 189000, "$12.99" → 12.99 USD, "189.000₫" → 189000 VND,
  "¥99" → 99 JPY; bảng tiền tệ VND/USD/SGD/MYR/IDR/THB/PHP/KRW/INR/
  EUR/GBP/JPY/CNY.
- **KOC /100** = Reach 25 + Engagement 25 + Consistency 25 + Shop selling 25
  (trọng số trong `channel.py:KOC_WEIGHTS`).
- **Health** weak/fair/good từ 6 thành phần Reach/Engagement/Consistency/
  Momentum/Breakout/Shop.
- **Golden hours**: nhóm (thứ 0–6, khung 3h 0–7), xếp theo median views.
  Heatmap 7×8 có **level 0–4** (công thức của tool: ô trống = 0, ≥2× median
  chung = 4, ≥1.25× = 3, ≥0.75× = 2, còn lại = 1); golden top-3 khung
  tốt nhất (đầu `strong`, 2 sau `good` — quy ước của tool).
- **KOC finder tiers** (ngưỡng của tool, trùng tier của extension):
  below <1K / nano ≥1K / micro ≥10K / mid ≥100K / macro ≥1M followers.
  Lệnh `koc-finder` xuất CSV 12 cột: username, followers, tier,
  video_count, typical_views, median_views, total_views, er, koc, health,
  golden_hour, shop_video_count.
- **Advisor** (của tool): taxonomy 33 niche + 13 topic + 5 production
  mode; gợi ý niche bằng keyword match hashtag/caption/tên sản phẩm trên
  video đã load — không phải gợi ý của extension (extension gợi ý bằng
  server). Map topic→niche và từ khóa là do tool tự định nghĩa.
- **Link 3 sàn**: product output kèm link tìm kiếm Shopee/Lazada/1688
  theo tên sản phẩm (url-encode) — **link tìm kiếm, không phải affiliate**.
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
  Bản nâng cấp: lấy **cửa sổ ngữ cảnh 60 ký tự** quanh từ khóa khớp +
  `questionTerms` (bao nhiêu/ở đâu/khi nào/có…không…) + `buy qualifier`
  (mua/đặt/order/chốt/lấy…) để tính `confidence` low/medium/high
  (**của tool**).
- **Affiliate Hub**: watchlist local, 3 tab channel/video/product;
  compare chỉ hiện dòng khác nhau khi bật; product có Sold low/high,
  Orders/day low/high, Income/day low/high, Last snapshot.

## Douyin

`normalize` + `parse_html` hỗ trợ Douyin: aweme dạng snake_case
(`aweme_id`, `statistics.play_count/digg_count/...`, `author.unique_id`),
JSON `#RENDER_DATA` (không có SIGI_STATE), reader
`__MODERN_ROUTER_DATA__` (đi BFS sâu tối đa 14). Video Douyin về cùng
format chuẩn như TikTok, `platform: "douyin"`. Helper URL Douyin trong
`tiktok_tools/douyin.py` (`/video/`, `/note/`, `?modal_id=`,
`/user/<sec_uid>`, `/music/<id>`).

## Playwright fetch — phân loại response theo hook

`fetch` chặn response theo phân loại hook của extension: URL auth
(passport/login/oauth/verify/captcha) thì **không đọc body**; response
khác cap **4MB**; map video tối đa 3000 entry, author map tối đa 500
(đầy thì bỏ entry cũ nhất); status 401/403/429 ghi denied, không đọc body.
Captcha (title "Security Check"/"Captcha" hoặc `#captcha_container`…)
thì dừng và báo, không cố vượt.

`comments-collect`: mở trang video, cuộn load comment, tối đa 50.000,
dừng khi 20s không có comment mới, tối đa 30 phút; export JSON/CSV
(CSV BOM UTF-8, header 15 cột, escape chống formula injection).
`sound-count`: mở `/music/<id>`, đọc số video dùng sound hiển thị.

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
(con/prn/aux/nul/com1-9/lpt1-9), **cap 180 ký tự**, mặc định `video.mp4` / `video.mp3`.
Subtitle VTT/SRT, ảnh JPEG/PNG/WebP.

Bản nâng cấp: `probe()` gửi HEAD rồi GET `Range: bytes=0-0` đòi đúng **206**
(không hỗ trợ range thì ghi chú); validator **ETag (ưu tiên) + Last-Modified**,
kiểm tra lại bằng HEAD sau khi tải xong; **resume** từ byte đã có khi server
hỗ trợ range (trả 200 thay vì 206 thì tải lại từ đầu); **phát hiện stall 30s**
không nhận thêm byte thì dừng và báo lỗi. `to-mp3`: ffmpeg 192k/44.1k/stereo.

## Share card

`share-card` vẽ ảnh PNG 1080×1080 (tiêu đề + các dòng thống kê) bằng Pillow;
có `--url` thì vẽ QR trỏ tới URL đó (cần package `qrcode`; thiếu thì chỗ QR
để placeholder kèm ghi chú, thẻ vẫn tạo được).

## Privacy

Mặc định local-only. Không gửi email/ID/link/caption/comment/cookie đi đâu.
Nếu cần export dữ liệu nhạy cảm thì thay bằng mã ngẫu nhiên theo phiên.
Bug report chỉ khi người dùng tự gửi (chưa implement trong v1).

## Ngoài phạm vi (chưa làm)

- Live shopping (WebSocket + protobuf), audio EQ/playlist phát nền,
  feed cleanup, đồng bộ server.
- Tải song song nhiều kết nối, job persistence/heartbeat, fallback
  browser download.
- QR thật trên share card khi chưa cài `qrcode` (`pip install qrcode` là chạy).
- Cleanup / growth / onboarding — không cần trong tool Python. Script studio
  không dùng AI server.

## Dữ liệu mẫu

`data/sample_videos.json` (12 video VN), `data/sample_products.json`
(6 sản phẩm seed — **dữ liệu mẫu demo, ghi rõ trong file**), 
`data/sample_page.html` (HTML nhỏ chứa SIGI_STATE, 2 video),
`data/sample_comments.json`, `data/sample_channels.json`.
