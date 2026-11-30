"""Phân loại intent của comment bằng keyword — KHÔNG dùng ML.

Lưu ý: keyword-based có thể sai (châm biếm, hỏi đùa, từ đa nghĩa).
Mọi kết quả đều kèm ghi chú này khi xuất ra.
"""
from __future__ import annotations

import unicodedata

NOTE = "Keyword-based, may be wrong — phân loại bằng từ khóa, có thể sai."

# Từ khóa gốc (có dấu) + bản ASCII-fold được sinh tự động khi khớp.
INTENT_KEYWORDS = {
    "Price": ["giá", "bao nhiêu", "bao nhieu", "giá bao nhiêu", "giá sao",
              "giá thế nào", "mắc", "rẻ", "đắt", "giá tiền", "chi phí",
              "price", "how much"],
    "WhereToBuy": ["mua ở đâu", "mua đâu", "ở đâu bán", "link mua", "giỏ hàng",
                   "giỏ vàng", "mua như thế nào", "mua ntn", "đặt mua",
                   "where to buy", "link"],
    "Stock": ["còn hàng", "còn không", "hết hàng", "còn size", "còn màu",
              "còn hàng không", "hết chưa", "stock", "còn k"],
    "Shipping": ["ship", "giao hàng", "vận chuyển", "bao lâu tới", "mấy ngày",
                 "phí ship", "freeship", "giao nhanh", "ship cod"],
    "Contact": ["inbox", "ib", "nhắn tin", "zalo", "liên hệ", "sđt",
                "số điện thoại", "tư vấn", "inb", "dm"],
    "Suitability": ["dùng được không", "hợp không", "da dầu", "da khô",
                    "da nhạy cảm", "cho bé", "bầu dùng được không",
                    "có dùng được", "phù hợp", "tuổi nào", "cân nặng"],
    "SocialProof": ["dùng rồi", "đã dùng", "review", "có ai dùng", "tốt không",
                    "hiệu quả", "ok không", "ai xài rồi", "dùng thử"],
    "Authenticity": ["hàng thật", "hàng giả", "chính hãng", "auth", "fake",
                     "thật không", "hàng real", "có phải hàng thật"],
    "Complaint": ["lừa", "scam", "tệ", "dở", "không như quảng cáo", "bị lỗi",
                  "hỏng", "kém", "thất vọng", "đừng mua", "cảnh báo"],
    "PromoDistrust": ["quảng cáo", "pr", "seeding", "booking", "quảng cáo trá hình",
                      "qc", "sponsored", "ad"],
    "Other": [],
}

INTENT_ORDER = list(INTENT_KEYWORDS.keys())


def fold(text):
    """ASCII-fold: bỏ dấu tiếng Việt, về chữ thường."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def _contains(hay, keyword):
    """Khớp từ khóa theo ranh giới từ (không khớp chuỗi con trong từ khác,
    vd. 'hỏng' không được khớp trong 'không')."""
    import re
    kw = keyword.strip().lower()
    if not kw:
        return False
    pat = r"(?<!\w)" + re.escape(kw) + r"(?!\w)"
    return bool(re.search(pat, hay.lower()) or re.search(pat, fold(hay)))


def _keyword_variants(keyword):
    return {keyword.lower(), fold(keyword)}


def classify_comment(text, custom_keywords=None):
    """Trả về dict {intent, keywords, note}. Intent đầu tiên khớp theo thứ tự
    ưu tiên Complaint > Authenticity > Price > WhereToBuy > Stock > Shipping
    > Contact > Suitability > SocialProof > PromoDistrust > Other.
    """
    keywords = dict(INTENT_KEYWORDS)
    if custom_keywords:
        for intent, words in custom_keywords.items():
            keywords.setdefault(intent, []).extend(words)
    hay = text or ""
    hay_fold = fold(hay)
    # Ưu tiên các nhóm "mạnh" trước để tránh "quảng cáo" nuốt mọi comment.
    priority = ["Complaint", "Authenticity", "Price", "WhereToBuy", "Stock",
                "Shipping", "Contact", "Suitability", "SocialProof",
                "PromoDistrust", "Other"]
    for intent in priority:
        if intent == "Other":
            continue
        matched = []
        for kw in keywords.get(intent, []):
            if _contains(hay, kw):
                matched.append(kw)
        if matched:
            return {"intent": intent, "keywords": sorted(set(matched)),
                    "note": NOTE, "text": hay}
    return {"intent": "Other", "keywords": [], "note": NOTE, "text": hay}


def classify_many(comments, custom_keywords=None):
    out = []
    for c in comments or []:
        text = c if isinstance(c, str) else c.get("text", "")
        r = classify_comment(text, custom_keywords)
        r["videoId"] = c.get("videoId", "") if isinstance(c, dict) else ""
        r["author"] = c.get("author", "") if isinstance(c, dict) else ""
        out.append(r)
    return out


def intent_summary(classified):
    counts = {k: 0 for k in INTENT_ORDER}
    for r in classified:
        counts[r["intent"]] = counts.get(r["intent"], 0) + 1
    total = max(1, len(classified))
    return [{"intent": k, "count": v, "share": round(v / total * 100, 1)}
            for k, v in sorted(counts.items(), key=lambda kv: -kv[1])]
