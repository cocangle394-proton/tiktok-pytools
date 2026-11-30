"""parse_text — parse số rút gọn / giá tiền từ TEXT quét được.

Code viết từ đầu cho tool này, dựa trên các công thức client-side đã kiểm
chứng trong báo cáo deep-dive B (tpt-metrics.js / tpt-product-tools.js):
- ``parse_compact_count`` ~ ``parseCompactCount``: hậu tố k/nghìn/vạn/triệu/
  ức/tỷ..., trả khoảng low/high + precision (exact/rounded/floor).
- ``parse_price`` ~ ``parsePrice`` + bảng tiền tệ ``currencyOf``.
- ``sold_count`` ~ ``soldCount``: chuẩn hóa số đã bán về khoảng.

Quy ước số kiểu Việt Nam (ghi rõ vì có nhập nhằng với kiểu Anh):
- Dấu phẩy thập phân: "1,2" = 1.2 ; "1,25" = 1.25.
- Dấu chấm phân cách nghìn: "1.234" = 1234 ; "12.400" = 12400.
- Khi có cả "." và "," thì dấu CUỐI CÙNG là thập phân ("1.234,5" = 1234.5).
- Một dấu phẩy + 1-2 chữ số sau = thập phân; còn lại phẩy là phân cách nghìn.
- Một dấu chấm + đúng 3 chữ số sau và phần nguyên <= 3 chữ số = phân cách
  nghìn ("12.400"); còn lại chấm là thập phân ("12.40" = 12.4).
"""
from __future__ import annotations

import math
import re

MAX_VALUE = 1e15  # parseCompactCount gốc từ chối số > 1e15

# Hậu tố số rút gọn (xếp theo độ dài giảm dần để "tr" khớp trước "t",
# "mill" trước "mil", "nghìn" trước "n"...). Giá trị = hệ số nhân.
_COMPACT_SUFFIXES = [
    ("nghìn", 1e3), ("triệu", 1e6), ("ngàn", 1e3), ("vạn", 1e4),
    ("mill", 1e6), ("mil", 1e3), ("млрд", 1e9),
    ("tỷ", 1e9), ("tỉ", 1e9), ("ức", 1e8), ("тыс", 1e3), ("млн", 1e6),
    ("tr", 1e6),
    ("k", 1e3), ("n", 1e3), ("m", 1e6), ("b", 1e9), ("t", 1e9),
    ("千", 1e3), ("万", 1e4), ("萬", 1e4), ("亿", 1e8), ("億", 1e8),
]
_SUFFIX_MAP = dict(_COMPACT_SUFFIXES)

# Bảng tiền tệ (khớp tpt-product-tools.js, cộng thêm ¥ -> JPY và CNY/RMB):
# VNĐ/đ/₫ -> VND, US$/$ -> USD, S$ -> SGD, RM -> MYR, Rp -> IDR,
# ฿ -> THB, ₱ -> PHP, ₩ -> KRW, ₹ -> INR, € -> EUR, £ -> GBP,
# cộng mã ISO 3 chữ cái (USD/VND/...) và ¥ -> JPY, 元/CNY/RMB -> CNY.
# Thứ tự quan trọng: marker dài/khớp chặt kiểm tra trước ("US$" trước "$").
_CURRENCY_MARKERS = [
    ("us$", "USD"), ("s$", "SGD"), ("vnđ", "VND"), ("vnd", "VND"),
    ("đồng", "VND"), ("rm", "MYR"), ("rp", "IDR"),
    ("₫", "VND"), ("đ", "VND"),
    ("$", "USD"), ("฿", "THB"), ("₱", "PHP"), ("₩", "KRW"), ("₹", "INR"),
    ("€", "EUR"), ("£", "GBP"), ("¥", "JPY"), ("元", "CNY"),
    ("usd", "USD"), ("sgd", "SGD"), ("myr", "MYR"), ("idr", "IDR"),
    ("thb", "THB"), ("php", "PHP"), ("krw", "KRW"), ("inr", "INR"),
    ("eur", "EUR"), ("gbp", "GBP"), ("jpy", "JPY"), ("cny", "CNY"),
    ("rmb", "CNY"),
]

# Tiền tệ parse kiểu số nguyên (bỏ mọi "." ",") khi KHÔNG có hậu tố rút gọn.
_INTEGER_CURRENCIES = ("VND", "IDR")

_NUMBER_TOKEN_RE = re.compile(r"^([0-9][0-9.,]*)\s*(.*)$")
_PRICE_CANDIDATE_RE = re.compile(
    r"[0-9][0-9.,]*\s*(?:nghìn|ngàn|vạn|triệu|tỷ|tỉ|ức|mill|mil|тыс|млн|млрд"
    r"|tr|k|n|m|b|t|千|万|萬|亿|億)?")


def _parse_number_token(token):
    """Parse token chỉ gồm chữ số, '.' và ',' theo quy ước VN (xem docstring).

    Trả (value: float, decimals: int) — decimals = số chữ số sau dấu thập
    phân (0 nếu token là số nguyên / phân cách nghìn). Trả None nếu không
    parse được.
    """
    if not token or not any(ch.isdigit() for ch in token):
        return None
    if "." in token and "," in token:
        # Dấu cuối cùng là thập phân, dấu kia là phân cách nghìn.
        if token.rfind(".") > token.rfind(","):
            dec, thou = ".", ","
        else:
            dec, thou = ",", "."
        int_part, frac = token.rsplit(dec, 1)
        int_part = int_part.replace(thou, "")
        if not int_part or not int_part.isdigit() or not frac.isdigit():
            return None
        try:
            return float(int_part + "." + frac), len(frac)
        except ValueError:
            return None
    if "," in token:
        parts = token.split(",")
        if len(parts) == 2 and len(parts[1]) in (1, 2) and parts[0].isdigit():
            # Dấu phẩy thập phân kiểu VN: "1,2" = 1.2.
            try:
                return float(parts[0] + "." + parts[1]), len(parts[1])
            except ValueError:
                return None
        # Còn lại: phẩy là phân cách nghìn ("12,400" = 12400).
        joined = token.replace(",", "")
        if not joined.isdigit():
            return None
        return float(joined), 0
    if "." in token:
        parts = token.split(".")
        if len(parts) == 2 and len(parts[1]) == 3 and len(parts[0]) <= 3 \
                and parts[0].isdigit() and parts[1].isdigit():
            # Dấu chấm phân cách nghìn kiểu VN: "1.234" = 1234.
            return float(parts[0] + parts[1]), 0
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            try:
                return float(token), len(parts[1])
            except ValueError:
                return None
        # Nhiều dấu chấm: phân cách nghìn ("1.234.567").
        joined = token.replace(".", "")
        if not joined.isdigit():
            return None
        return float(joined), 0
    if not token.isdigit():
        return None
    return float(token), 0


def _match_suffix(suffix):
    """Khớp hậu tố rút gọn (khớp đúng, hoặc khớp tiền tố + ký tự sau không
    phải chữ/số, vd "nghìn lượt" vẫn nhận "nghìn"). Trả hệ số nhân hoặc None."""
    if not suffix:
        return None
    for suf, mult in _COMPACT_SUFFIXES:
        if suffix == suf:
            return mult
        if suffix.startswith(suf) and not suffix[len(suf)].isalnum():
            return mult
    return None


def _as_int_if_whole(value):
    f = float(value)
    return int(f) if f.is_integer() else f


def parse_compact_count(text):
    """Parse số rút gọn đa ngôn ngữ thành khoảng low/high.

    Vd: "12.4K" -> 12400 [12350, 12499]; "1,2tr" -> 1200000 [1150000, 1299999];
    "12 nghìn" -> 12000; "1,5 triệu" -> 1500000; "860" -> exact 860;
    "1,2k+" -> floor {low: 1200, high: None} (số có "+" nghĩa là "từ ... trở lên").

    Trả dict {value, low, high, precision} với precision = exact/rounded/floor,
    hoặc None nếu không parse được / số âm / số > 1e15.
    Số đã là số (int/float) thì trả exact.
    """
    if isinstance(text, bool):
        return None
    if isinstance(text, (int, float)):
        if not math.isfinite(text) or text < 0 or text > MAX_VALUE:
            return None
        value = _as_int_if_whole(text)
        return {"value": value, "low": value, "high": value, "precision": "exact"}
    if not isinstance(text, str):
        return None
    s = text.strip().lower()
    if not s:
        return None
    is_floor = s.endswith("+")
    if is_floor:
        s = s[:-1].rstrip()
    m = _NUMBER_TOKEN_RE.match(s)
    if not m:
        return None
    parsed = _parse_number_token(m.group(1))
    if parsed is None:
        return None
    number, decimals = parsed
    suffix = m.group(2).strip()
    if not suffix:
        if number > MAX_VALUE:
            return None
        value = _as_int_if_whole(number)
        if is_floor:
            return {"value": value, "low": value, "high": None, "precision": "floor"}
        return {"value": value, "low": value, "high": value, "precision": "exact"}
    mult = _match_suffix(suffix)
    if mult is None:
        return None
    a = number * mult
    if a < 0 or a > MAX_VALUE:
        return None
    value = _as_int_if_whole(a)
    if is_floor:
        return {"value": value, "low": value, "high": None, "precision": "floor"}
    # Số làm tròn: khoảng [ceil(a - d/2), a + d - 1],
    # d = max(1, multiplier / 10^số thập phân).
    d = max(1, mult / (10 ** decimals))
    low = math.ceil(a - d / 2)
    high = int(a + d - 1)
    return {"value": value, "low": low, "high": high, "precision": "rounded"}


def sold_count(value):
    """Chuẩn hóa số đã bán về {value, low, high, precision}.

    Nhận: số (exact), chuỗi rút gọn ("1,2k" -> rounded), hoặc dict khoảng
    đã có {value, low, high, precision}. Trả None nếu không có số hợp lệ.
    """
    if value is None:
        return None
    if isinstance(value, dict):
        precision = value.get("precision")
        v = value.get("value")
        if precision == "exact" and v is not None:
            parsed = parse_compact_count(v)
            return parsed
        if precision in ("rounded", "floor"):
            low = value.get("low")
            high = value.get("high")
            if low is None and v is not None:
                low = v
            return {"value": v, "low": low, "high": high, "precision": precision}
        if v is not None:
            return parse_compact_count(v)
        return None
    return parse_compact_count(value)


def currency_of(text):
    """Đoán mã tiền tệ ISO (VND/USD/...) từ chuỗi giá. Trả None nếu không
    thấy marker nào. Marker chữ cái phải đứng tách khỏi chữ cái khác
    (để "RM" trong "platform" không bị nhận nhầm là MYR)."""
    if not isinstance(text, str):
        return None
    s = text.strip().lower()
    if not s:
        return None
    for marker, code in _CURRENCY_MARKERS:
        if marker.isalpha() and not marker.isascii():
            # Marker chữ không-ASCII (vnđ/đồng/đ): tìm chuỗi con là đủ,
            # vì chuỗi giá đã cắt ngắn (<= 40 ký tự).
            if marker in s:
                return code
            continue
        if marker.isalpha():
            # Marker chữ ASCII: cần ranh giới không-phải-chữ 2 bên.
            if re.search(r"(?<![A-Za-z])" + re.escape(marker) + r"(?![A-Za-z])", s):
                return code
            continue
        if marker in s:
            return code
    return None


def parse_price(text):
    """Parse chuỗi giá thành số + tiền tệ.

    Vd: "189k" -> 189000 (currency None); "1,2 triệu" -> 1200000;
    "$12.99" -> 12.99 USD; "¥99" -> 99 JPY; "189.000₫" -> 189000 VND;
    "Rp150.000" -> 150000 IDR.
    - VND/IDR: số nguyên (bỏ mọi "." "," khi không có hậu tố rút gọn).
    - Có nhiều ứng viên số thì lấy giá trị NHỎ NHẤT (vd khoảng giá "189k-259k").
    - Trả None nếu không tìm được số nào hoặc số nhỏ nhất > 1e12.
    """
    if isinstance(text, bool):
        return None
    if isinstance(text, (int, float)):
        if not math.isfinite(text) or text < 0 or text > 1e12:
            return None
        return {"value": _as_int_if_whole(text), "currency": None}
    if not isinstance(text, str):
        return None
    s = text.strip()[:40]
    if not s:
        return None
    currency = currency_of(s)
    candidates = []
    for m in _PRICE_CANDIDATE_RE.finditer(s.lower()):
        parsed = parse_compact_count(m.group(0))
        if parsed is not None and parsed["value"] <= 1e12:
            candidates.append(parsed["value"])
    if not candidates:
        return None
    value = min(candidates)
    return {"value": _as_int_if_whole(value), "currency": currency}


__all__ = ["parse_compact_count", "sold_count", "currency_of", "parse_price",
           "MAX_VALUE"]
