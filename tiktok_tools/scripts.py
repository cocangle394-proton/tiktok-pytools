"""Script studio — template Hook -> Pain -> Demo -> Proof -> CTA.

Không dùng API key AI server: script được build từ dữ liệu video/sản phẩm
+ câu hỏi lấy từ comment (intent). Trả về 3 hooks + 3 timed scripts + captions.
"""
from __future__ import annotations

from .scoring import median

STRUCTURE = ["Hook (0-3s)", "Pain (3-10s)", "Demo (10-20s)", "Proof (20-27s)", "CTA (27-30s)"]


def build_hooks(product, videos, questions):
    name = product.get("name") or product.get("title") or "sản phẩm này"
    price = product.get("priceMin") or product.get("price") or ""
    price_txt = f" chỉ {int(price):,}đ" if price else ""
    med = median([v.get("stats", {}).get("views", 0) or 0 for v in videos or []])
    q = (questions or [""])[0]
    return [
        f"Đừng lướt qua nếu bạn đang tìm {name}{price_txt}!",
        f"{int(med):,} người đã xem video về {name} — lý do là gì?",
        f"{q}" if q else f"Bạn có đang gặp vấn đề mà {name} giải quyết không?",
    ]


def build_script(product, videos, questions=None, style="direct"):
    """Trả về dict {hooks, scripts, captions, structure}."""
    questions = questions or []
    name = product.get("name") or product.get("title") or "sản phẩm này"
    price = product.get("priceMin") or product.get("price") or ""
    rate = product.get("commissionRate")
    sold = product.get("sold") or 0
    hooks = build_hooks(product, videos, questions)
    proof = f"Đã bán {sold:,} sản phẩm" if sold else "Được nhiều người quan tâm"
    scripts = []
    for i, hook in enumerate(hooks):
        angle = ["giá", "hiệu quả", "câu hỏi từ comment"][i]
        scripts.append({
            "id": i + 1,
            "angle": angle,
            "hook": hook,
            "timed": [
                f"0-3s (Hook): {hook}",
                "3-10s (Pain): Nhiều người gặp cùng vấn đề này — và họ hỏi "
                f"'{questions[i] if i < len(questions) else 'sản phẩm này có tốt không?'}'",
                f"10-20s (Demo): {name} dùng như thế này"
                + (f", giá {int(price):,}đ" if price else "") + ".",
                f"20-27s (Proof): {proof}."
                + (f" Hoa hồng {rate}%." if rate else ""),
                "27-30s (CTA): Link ở giỏ hàng — bấm xem ngay trước khi hết ưu đãi.",
            ],
        })
    captions = [s["hook"] for s in scripts]
    return {
        "product": name,
        "structure": list(STRUCTURE),
        "hooks": hooks,
        "scripts": scripts,
        "captions": captions,
        "style": style,
        "note": "Script mẫu từ template, không dùng AI server — tự chỉnh lại cho đúng giọng kênh.",
    }
