"""Advisor taxonomy + gợi ý niche — dữ liệu taxonomy LẤY TỪ BÁO CÁO C (B2).

- 33 niche ID, 7 niche đã nghỉ (retired), 13 topic ID, 5 production mode,
  10 health tip: đúng danh sách trong báo cáo deep-dive C (file
  ``tpt-advisor-profiles.js`` của extension). Nhãn tiếng Việt + map
  topic->niche + từ khóa gợi ý là DO TOOL TỰ ĐỊNH NGHĨA (ghi rõ ở từng
  chỗ) — báo cáo C chỉ cho biết: fashion map tới nhiều niche nhất
  (12 niche), còn lifestyle_vlog và entertainment map tới rỗng.
- ``suggest_niche`` chỉ là GỢI Ý CỦA TOOL từ hashtag/caption/tên sản
  phẩm của video đã load — không phải gợi ý AI/server của extension.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter

# --- Taxonomy lấy từ báo cáo C (extension) ---------------------------------
NICHE_IDS = [
    "beauty", "women", "men", "home", "kitchen", "health", "snacks",
    "baby", "phone", "cases", "pets", "shoes", "bags", "candy", "dried",
    "farm", "kidswear", "toys", "yoga", "appliance", "tet", "noel",
    "underwear", "sleepwear", "bigmen", "bigwomen", "aodai", "robes",
    "agri", "seeds", "midmen", "midwomen", "tetcandy",
]

RETIRED_NICHE_IDS = ["skincare", "hair", "sauce", "gym", "auto", "sports", "racket"]

TOPIC_IDS = [
    "beauty_review", "fashion", "cooking", "food_review", "local_specialty",
    "home_life", "parenting", "health_fitness", "sports_outdoor", "pets",
    "tech", "lifestyle_vlog", "entertainment",
]

PRODUCTION_MODES = ["face", "voiceover", "hands", "slideshow", "live"]

HEALTH_TIPS = [
    "reach", "engagement", "cadence", "stability", "momentum", "hits",
    "shop-fit", "ads", "repeat-hits", "keep-going",
]

# Giới hạn lấy từ báo cáo C (B2): confirmed tối đa 5, excluded 10, pending 10.
LIMITS = {"confirmed": 5, "excluded": 10, "pending": 10, "profiles": 50}

# --- Nhãn tiếng Việt: DO TOOL TỰ ĐẶT (không có trong báo cáo) ---------------
NICHE_LABELS = {
    "beauty": "Làm đẹp", "women": "Thời trang nữ", "men": "Thời trang nam",
    "home": "Đồ gia dụng / nhà cửa", "kitchen": "Nhà bếp",
    "health": "Sức khỏe", "snacks": "Đồ ăn vặt", "baby": "Mẹ & bé",
    "phone": "Điện thoại", "cases": "Ốp lưng / phụ kiện điện thoại",
    "pets": "Thú cưng", "shoes": "Giày dép", "bags": "Túi xách",
    "candy": "Kẹo / bánh kẹo", "dried": "Đồ khô / đặc sản khô",
    "farm": "Nông sản", "kidswear": "Quần áo trẻ em", "toys": "Đồ chơi",
    "yoga": "Yoga / tập luyện", "appliance": "Thiết bị điện gia dụng",
    "tet": "Tết", "noel": "Noel / Giáng sinh",
    "underwear": "Đồ lót", "sleepwear": "Đồ ngủ",
    "bigmen": "Thời trang nam bigsize", "bigwomen": "Thời trang nữ bigsize",
    "aodai": "Áo dài", "robes": "Áo choàng / đồ mặc nhà",
    "agri": "Nông nghiệp", "seeds": "Hạt giống / cây trồng",
    "midmen": "Thời trang nam trung niên",
    "midwomen": "Thời trang nữ trung niên",
    "tetcandy": "Bánh kẹo Tết",
}

TOPIC_LABELS = {
    "beauty_review": "Review làm đẹp", "fashion": "Thời trang",
    "cooking": "Nấu ăn", "food_review": "Review đồ ăn",
    "local_specialty": "Đặc sản địa phương", "home_life": "Đời sống gia đình",
    "parenting": "Nuôi dạy con", "health_fitness": "Sức khỏe / thể hình",
    "sports_outdoor": "Thể thao / ngoài trời", "pets": "Thú cưng",
    "tech": "Công nghệ", "lifestyle_vlog": "Vlog đời sống",
    "entertainment": "Giải trí",
}

PRODUCTION_MODE_LABELS = {
    "face": "Lên hình (face)", "voiceover": "Lồng tiếng (voiceover)",
    "hands": "Quay tay / demo sản phẩm (hands)",
    "slideshow": "Slideshow ảnh", "live": "Livestream",
}

# --- Map topic -> niche: DO TOOL TỰ ĐỊNH NGHĨA, trừ 2 điểm khớp báo cáo C:
# fashion = 12 niche (lớn nhất); lifestyle_vlog và entertainment = rỗng.
TOPIC_TO_NICHES = {
    "beauty_review": ["beauty", "health", "yoga"],
    "fashion": ["women", "men", "shoes", "bags", "underwear", "sleepwear",
                "bigmen", "bigwomen", "aodai", "robes", "midmen", "midwomen"],
    "cooking": ["kitchen", "appliance", "snacks", "candy", "dried", "farm"],
    "food_review": ["snacks", "candy", "dried", "farm", "tetcandy"],
    "local_specialty": ["farm", "dried", "snacks", "agri", "seeds", "tetcandy"],
    "home_life": ["home", "kitchen", "appliance", "tet", "noel"],
    "parenting": ["baby", "kidswear", "toys"],
    "health_fitness": ["health", "yoga", "snacks"],
    "sports_outdoor": ["shoes", "toys", "health"],
    "pets": ["pets"],
    "tech": ["phone", "cases", "appliance"],
    "lifestyle_vlog": [],
    "entertainment": [],
}


def suggested_niches(declared_topics):
    """Niche gợi ý từ topic đã khai báo: hợp các niche của topic, lọc còn
    33 ID hợp lệ (logic này giống extension theo báo cáo C B2)."""
    out = []
    for t in declared_topics or []:
        for n in TOPIC_TO_NICHES.get(t, []):
            if n in NICHE_IDS and n not in out:
                out.append(n)
    return out


def topics_for_niche(niche):
    """Các topic chứa niche này (theo map của tool)."""
    return [t for t, ns in TOPIC_TO_NICHES.items() if niche in ns]


# --- Từ khóa gợi ý niche: DO TOOL TỰ ĐỊNH NGHĨA ---------------------------
# Khớp trên hashtag (không dấu #), caption và tên sản phẩm, đã lowercase
# và bỏ dấu tiếng Việt. Chỉ là gợi ý, không phải phân loại của extension.
NICHE_KEYWORDS = {
    "beauty": ["skincare", "lamdep", "lam dep", "serum", "kem chong nang",
               "chong nang", "duong da", "trang da", "makeup", "son moi", "my pham"],
    "women": ["vay", "dam", "ao nu", "thoi trang nu", "babydoll", "chan vay"],
    "men": ["ao nam", "quan nam", "thoi trang nam", "so mi nam"],
    "home": ["nha cua", "gia dung", "noi that", "decor", "trang tri nha"],
    "kitchen": ["nha bep", "nau an", "dao", "chao", "noi", "bep"],
    "health": ["suc khoe", "vitamin", "thao moc", "tra thao moc", "bo sung"],
    "snacks": ["an vat", "snack", "bim bim", "do an vat"],
    "baby": ["em be", "bim", "sua bot", "me va be", "me be", "bim quan"],
    "phone": ["dien thoai", "iphone", "samsung", "op lung"],
    "cases": ["op lung", "case dien thoai", "phu kien dien thoai"],
    "pets": ["thu cung", "meo", "pet", "cho meo", "cun", "cho cun"],
    "shoes": ["giay", "dep", "sneaker", "giay the thao"],
    "bags": ["tui", "tui xach", "balo", "vi da"],
    "candy": ["keo", "banh keo", "socola", "chocolate"],
    "dried": ["dac san kho", "ca kho", "muc kho", "trai cay say", "do kho"],
    "farm": ["nong san", "rau cu", "trai cay", "nong trai"],
    "kidswear": ["quan ao tre em", "do tre em", "tre em"],
    "toys": ["do choi", "lego", "gau bong", "xe do choi"],
    "yoga": ["yoga", "tap luyen", "gym", "the duc", "tham tap"],
    "appliance": ["noi chien", "may hut bui", "may loc", "thiet bi dien",
                  "may say", "tu lanh", "may giat"],
    "tet": ["tet", "banh chung", "li xi", "tet nguyen dan"],
    "noel": ["noel", "giang sinh", "christmas", "cay thong"],
    "underwear": ["do lot", "quan lot", "ao lot"],
    "sleepwear": ["do ngu", "pyjama", "do mac nha"],
    "bigmen": ["bigsize nam", "nam bigsize", "oversize nam"],
    "bigwomen": ["bigsize nu", "nu bigsize", "oversize nu"],
    "aodai": ["ao dai"],
    "robes": ["ao choang", "khan choang"],
    "agri": ["nong nghiep", "phan bon", "trong trot"],
    "seeds": ["hat giong", "hat", "cay trong"],
    "midmen": ["trung nien nam", "nam trung nien"],
    "midwomen": ["trung nien nu", "nu trung nien"],
    "tetcandy": ["banh keo tet", "keo tet", "muc tet"],
}

def _fold(text):
    """Lowercase + bỏ dấu tiếng Việt (NFD, đ->d)."""
    s = unicodedata.normalize("NFD", (text or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return s.replace("đ", "d")


def suggest_niche(videos, top_n=5):
    """Gợi ý niche từ video đã load (hashtag/caption/tên sản phẩm).

    Trả về list {niche, label, score, evidence} xếp theo score giảm dần.
    Đây là GỢI Ý CỦA TOOL (keyword match), không phải gợi ý AI/server
    của extension. Score = số lượt khớp từ khóa (hashtag khớp tính 2 điểm).
    """
    scores = Counter()
    evidence = {}
    for v in videos or []:
        tags = [_fold(h) for h in v.get("hashtags") or []]
        caption = _fold(v.get("caption") or "")
        titles = [_fold((p or {}).get("title") or "")
                  for p in v.get("products") or []]
        for niche, kws in NICHE_KEYWORDS.items():
            for kw in kws:
                hit = 0
                if any(kw == t or kw in t for t in tags):
                    hit += 2
                elif kw in caption or any(kw in t for t in titles):
                    hit += 1
                if hit:
                    scores[niche] += hit
                    evidence.setdefault(niche, set()).add(kw)
    out = []
    for niche, score in scores.most_common(top_n):
        out.append({
            "niche": niche,
            "label": NICHE_LABELS.get(niche, niche),
            "score": score,
            "evidence": sorted(evidence.get(niche, [])),
        })
    return out


def advisor_suggest(videos, top_n=5):
    """Gói gợi ý advisor: niche + topic + production mode.

    Topic suy ra từ niche gợi ý (map của tool). Production mode thì tool
    KHÔNG suy ra được từ video đã load — trả đủ 5 mode để người dùng tự
    chọn theo cách quay của mình (ghi rõ trong note).
    """
    niches = suggest_niche(videos, top_n=top_n)
    topics = []
    for n in niches:
        for t in topics_for_niche(n["niche"]):
            if t not in topics:
                topics.append(t)
    return {
        "niches": niches,
        "topics": [{"topic": t, "label": TOPIC_LABELS.get(t, t)}
                   for t in topics],
        "production_modes": [
            {"mode": m, "label": PRODUCTION_MODE_LABELS.get(m, m)}
            for m in PRODUCTION_MODES],
        "note": ("Gợi ý niche/topic là của tool (keyword match trên video đã "
                 "load). Production mode không suy ra được từ video — chọn "
                 "theo cách quay của bạn."),
    }


def format_advisor_suggestion(result):
    """In terminal dạng dễ đọc."""
    lines = ["== Advisor — gợi ý của tool (không phải của extension) =="]
    if result["niches"]:
        lines.append("Niche gợi ý:")
        for n in result["niches"]:
            ev = ", ".join(n["evidence"][:5])
            lines.append(f"  - {n['niche']} ({n['label']}): score {n['score']}"
                         + (f" — khớp: {ev}" if ev else ""))
    else:
        lines.append("Không gợi ý được niche nào từ video đã load.")
    if result["topics"]:
        lines.append("Topic liên quan: " + ", ".join(
            f"{t['topic']} ({t['label']})" for t in result["topics"]))
    lines.append("Production mode (chọn theo cách quay của bạn): " + ", ".join(
        f"{m['mode']} ({m['label']})" for m in result["production_modes"]))
    lines.append("Lưu ý: " + result["note"])
    return "\n".join(lines)


def print_advisor_suggestion(videos, top_n=5):
    """Gợi ý + in ra terminal. Trả về dict kết quả."""
    result = advisor_suggest(videos, top_n=top_n)
    print(format_advisor_suggestion(result))
    return result
