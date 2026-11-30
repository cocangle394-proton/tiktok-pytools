"""Phân loại intent của comment bằng keyword — KHÔNG dùng ML.

Lưu ý: keyword-based có thể sai (châm biếm, hỏi đùa, từ đa nghĩa).
Mọi kết quả đều kèm ghi chú này khi xuất ra.

Nâng cấp theo ý tưởng của extension (tpt-comment-intent.js, code viết từ đầu):
- Cửa sổ ngữ cảnh 60 ký tự quanh từ khóa khớp (clauseAt): lấy context để
  phân biệt nghĩa của từ đa nghĩa.
- questionTerms: từ hỏi (bao nhiêu, ở đâu, khi nào, có...không, sao...).
- Buy qualifier: từ mua (mua, đặt, order, chốt, lấy...) — tăng độ tin cậy
  khi intent là Price / WhereToBuy / Stock.
- confidence (low/medium/high) là quy tắc của tool, không phải của extension:
  high = intent mua-hàng có cả từ hỏi + từ mua, hoặc khớp >= 2 từ khóa khác
  nhau; medium = có từ hỏi, hoặc có từ mua (với intent mua-hàng), hoặc từ
  khóa khớp là cụm nhiều từ; low = chỉ khớp 1 từ khóa ngắn.
"""
from __future__ import annotations

import re
import unicodedata

NOTE = "Keyword-based, may be wrong — phân loại bằng từ khóa, có thể sai."

# Cửa sổ ngữ cảnh quanh từ khóa khớp (ký tự mỗi phía).
CONTEXT_WINDOW = 60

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

# Từ hỏi — dùng để xác nhận comment là câu hỏi thật, không phải câu kể.
QUESTION_TERMS = ["bao nhiêu", "ở đâu", "khi nào", "bao giờ", "như thế nào",
                  "thế nào", "tại sao", "vì sao", "sao", "mấy", "bao lâu",
                  "mấy ngày", "ở đâu bán"]
# Mẫu "có ... không" (câu hỏi yes/no, khoảng cách tối đa 30 ký tự) —
# áp trên chuỗi đã ASCII-fold nên viết dạng không dấu: co ... khong.
QUESTION_PATTERN = re.compile(r"\bco\b.{0,30}?\bkhong\b")

# Từ mua — buy qualifier, chỉ tăng độ tin cậy cho Price/WhereToBuy/Stock.
BUY_QUALIFIERS = ["mua", "đặt", "order", "chốt", "lấy", "đặt hàng",
                  "mua hàng", "chốt đơn", "mua luôn", "lấy luôn", "đặt mua"]
BUY_INTENTS = ("Price", "WhereToBuy", "Stock")

INTENT_ORDER = list(INTENT_KEYWORDS.keys())


def fold(text):
    """ASCII-fold: bỏ dấu tiếng Việt, về chữ thường."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def _fold_with_map(text):
    """Fold như fold() nhưng trả thêm map: vị trí trong chuỗi đã fold ->
    vị trí trong chuỗi gốc (để cắt context đúng trên text gốc)."""
    folded = []
    mapping = []
    for i, ch in enumerate((text or "").lower()):
        for c in unicodedata.normalize("NFD", ch):
            if unicodedata.category(c) != "Mn":
                folded.append(c)
                mapping.append(i)
    return "".join(folded), mapping


def _find_keyword(folded_hay, keyword):
    """Tìm mọi vị trí khớp từ khóa (ranh giới từ) trên chuỗi đã fold.

    Trả về list (start, end) theo chỉ số của chuỗi đã fold.
    """
    kw = fold(keyword.strip())
    if not kw:
        return []
    pat = r"(?<!\w)" + re.escape(kw) + r"(?!\w)"
    return [(m.start(), m.end()) for m in re.finditer(pat, folded_hay)]


def _contains(hay, keyword):
    """Khớp từ khóa theo ranh giới từ (không khớp chuỗi con trong từ khác,
    vd. 'hỏng' không được khớp trong 'không')."""
    kw = keyword.strip().lower()
    if not kw:
        return False
    pat = r"(?<!\w)" + re.escape(kw) + r"(?!\w)"
    return bool(re.search(pat, hay.lower()) or re.search(pat, fold(hay)))


def _keyword_variants(keyword):
    return {keyword.lower(), fold(keyword)}


def _find_terms(folded_hay, terms):
    """Tìm các term (từ hỏi / từ mua) có trong chuỗi đã fold."""
    found = []
    for t in terms:
        if _find_keyword(folded_hay, t):
            found.append(t)
    return found


def _confidence(intent, matched_keywords, question_terms, buy_qualifiers):
    """Độ tin cậy — quy tắc của tool (xem docstring module).

    high: intent mua-hàng có cả từ hỏi + từ mua, hoặc >= 2 từ khóa khác nhau.
    medium: có từ hỏi, hoặc có từ mua (intent mua-hàng), hoặc từ khóa khớp
    là cụm nhiều từ. low: còn lại.
    """
    if len(set(matched_keywords)) >= 2:
        return "high"
    if intent in BUY_INTENTS and question_terms and buy_qualifiers:
        return "high"
    if question_terms:
        return "medium"
    if intent in BUY_INTENTS and buy_qualifiers:
        return "medium"
    if any(" " in kw.strip() for kw in matched_keywords):
        return "medium"
    return "low"


def classify_comment(text, custom_keywords=None):
    """Trả về dict {intent, keywords, note, text, context, confidence,
    question_terms, buy_qualifiers}.

    context: cửa sổ 60 ký tự mỗi phía quanh từ khóa khớp đầu tiên (text gốc).
    Intent đầu tiên khớp theo thứ tự ưu tiên Complaint > Authenticity >
    Price > WhereToBuy > Stock > Shipping > Contact > Suitability >
    SocialProof > PromoDistrust > Other.
    """
    keywords = dict(INTENT_KEYWORDS)
    if custom_keywords:
        for intent, words in custom_keywords.items():
            keywords.setdefault(intent, []).extend(words)
    hay = text or ""
    folded_hay, mapping = _fold_with_map(hay)
    question_terms = _find_terms(folded_hay, QUESTION_TERMS)
    if QUESTION_PATTERN.search(folded_hay):
        question_terms.append("có...không")
    buy_qualifiers = _find_terms(folded_hay, BUY_QUALIFIERS)
    # Ưu tiên các nhóm "mạnh" trước để tránh "quảng cáo" nuốt mọi comment.
    priority = ["Complaint", "Authenticity", "Price", "WhereToBuy", "Stock",
                "Shipping", "Contact", "Suitability", "SocialProof",
                "PromoDistrust", "Other"]
    for intent in priority:
        if intent == "Other":
            continue
        matched = []  # (keyword, fstart, fend)
        for kw in keywords.get(intent, []):
            for start, end in _find_keyword(folded_hay, kw):
                matched.append((kw, start, end))
        if matched:
            matched.sort(key=lambda m: m[1])
            kw_first, fstart, fend = matched[0]
            orig_start = mapping[fstart] if fstart < len(mapping) else len(hay)
            orig_end = mapping[fend - 1] + 1 if fend > 0 and fend - 1 < len(mapping) else len(hay)
            context = hay[max(0, orig_start - CONTEXT_WINDOW):
                          min(len(hay), orig_end + CONTEXT_WINDOW)]
            matched_kws = sorted({kw for kw, _, _ in matched})
            return {"intent": intent, "keywords": matched_kws,
                    "note": NOTE, "text": hay, "context": context,
                    "confidence": _confidence(intent, matched_kws,
                                              question_terms, buy_qualifiers),
                    "question_terms": sorted(set(question_terms)),
                    "buy_qualifiers": sorted(set(buy_qualifiers))}
    return {"intent": "Other", "keywords": [], "note": NOTE, "text": hay,
            "context": "", "confidence": "low",
            "question_terms": sorted(set(question_terms)),
            "buy_qualifiers": sorted(set(buy_qualifiers))}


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
