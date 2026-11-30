"""Share card — vẽ thẻ chia sẻ 1080x1080 (PNG) từ dữ liệu kênh.

Theo ý tưởng share-card của extension (canvas 1080x1080, QR mã mời, footer
"Made with..."), code viết từ đầu bằng Pillow + qrcode.

OPTIONAL: cần `pip install pillow qrcode`. Pillow đã có trên máy này,
qrcode CHƯA có — vì vậy QR chỉ vẽ khi import được qrcode; nếu thiếu,
thẻ vẫn vẽ đầy đủ text/stats, chỗ QR để trống kèm dòng ghi chú. Hàm dùng
import lazy nên thiếu thư viện không làm hỏng build/import của tool.
"""
from __future__ import annotations

import os
import textwrap

SIZE = 1080
BG = (7, 7, 11)          # #07070b
FG = (255, 255, 255)     # #ffffff
MUTED = (161, 161, 170)  # #a1a1aa
ACCENT = (255, 64, 64)   # #ff4040
PANEL = (255, 255, 255)  # panel trắng cho QR


def _load_font(bold=False, size=48):
    """Font DejaVu nếu có, ngược lại font mặc định của Pillow."""
    from PIL import ImageFont
    names = ("DejaVuSans-Bold.ttf", "DejaVuSans.ttf") if bold else ("DejaVuSans.ttf",)
    for name in names:
        for path in (f"/usr/share/fonts/truetype/dejavu/{name}", name):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _fit_font(text, max_width, start_size, bold=True, draw=None):
    """Giảm cỡ chữ dần (như fitSize của extension) cho vừa max_width."""
    size = start_size
    while size > 24:
        font = _load_font(bold=bold, size=size)
        w = draw.textlength(text, font=font) if draw is not None else len(text) * size * 0.6
        if w <= max_width:
            return font
        size -= 4
    return _load_font(bold=bold, size=24)


def _draw_qr(draw, img, url, box):
    """Vẽ QR của url vào box (x, y, size). Trả True nếu vẽ được.

    Cần package qrcode — chưa cài thì trả False (caller vẽ placeholder).
    """
    try:
        import qrcode
    except ImportError:
        return False
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,
                       box_size=10, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    x, y, size = box
    qr_img = qr_img.resize((size, size))
    img.paste(qr_img, (x, y))
    return True


def make_share_card(title, stats_lines, out_path, url=None):
    """Vẽ thẻ chia sẻ 1080x1080 PNG.

    title: tiêu đề lớn (vd. tên kênh / con số tăng follower).
    stats_lines: list chuỗi thống kê, mỗi dòng 1 dòng trên thẻ.
    out_path: đường dẫn file PNG sẽ ghi (tạo thư mục cha nếu cần).
    url: nếu có, vẽ QR trỏ tới url (cần package qrcode; thiếu thì để
    placeholder kèm ghi chú, thẻ vẫn tạo được).
    Trả về out_path. Cần Pillow — chưa có thì raise ImportError với
    hướng dẫn `pip install pillow qrcode`.
    """
    try:
        from PIL import Image, ImageDraw
    except ImportError as e:
        raise ImportError("cần pip install pillow qrcode để vẽ share card "
                          "(Pillow chưa có trên máy này)") from e
    img = Image.new("RGB", (SIZE, SIZE), BG)
    draw = ImageDraw.Draw(img)
    margin = 80
    # Vạch accent trên cùng.
    draw.rectangle([0, 0, SIZE, 12], fill=ACCENT)
    # Tiêu đề lớn, co dần cho vừa chiều rộng (tối đa 210px như extension).
    title = (title or "").strip() or "TikTok"
    lines = []
    for chunk in title.split("\n"):
        lines.extend(textwrap.wrap(chunk, width=22) or [""])
    y = 120
    for line in lines[:4]:
        font = _fit_font(line, SIZE - 2 * margin, 150, bold=True, draw=draw)
        draw.text((margin, y), line, font=font, fill=FG)
        y += font.size + 10
    # Panel thống kê (xám đậm trên nền tối).
    y += 30
    draw.rounded_rectangle([margin, y, SIZE - margin, y + 60 + 70 * len(stats_lines)],
                           radius=24, fill=(24, 24, 32))
    sy = y + 30
    stat_font = _load_font(bold=False, size=44)
    for line in (stats_lines or [])[:8]:
        draw.text((margin + 32, sy), str(line), font=stat_font, fill=FG)
        sy += 70
    # QR ở góc dưới (nếu có url).
    qr_size = 260
    qr_x, qr_y = SIZE - margin - qr_size, SIZE - margin - qr_size - 40
    if url:
        draw.rounded_rectangle([qr_x - 20, qr_y - 20, qr_x + qr_size + 20,
                                qr_y + qr_size + 20], radius=24, fill=PANEL)
        if not _draw_qr(draw, img, url, (qr_x, qr_y, qr_size)):
            note_font = _load_font(bold=False, size=28)
            draw.text((qr_x, qr_y + qr_size // 2 - 20), "QR: cần",
                      font=note_font, fill=(0, 0, 0))
            draw.text((qr_x, qr_y + qr_size // 2 + 20), "pip install qrcode",
                      font=note_font, fill=(0, 0, 0))
    # Footer.
    foot_font = _load_font(bold=False, size=32)
    draw.text((margin, SIZE - margin - 10), "Made with tiktok-pytools",
              font=foot_font, fill=MUTED)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    img.save(out_path, format="PNG")
    return out_path
