"""tiktok_tools — bộ tool Python local-only phân tích TikTok cho dự án cá nhân.

Code viết từ đầu, chỉ dùng stdlib + requests (+ playwright / Pillow / qrcode
tùy chọn cho vài lệnh). Không copy source của bất kỳ extension nào, không
gọi API TikTok có auth/signature, không gỡ watermark, không có server
license / gói trả phí, không gửi dữ liệu lên server nào.
"""
from .normalize import normalize_aweme, normalize_many
from .scoring import median, engagement_rate, velocity, standout, rising, unusual

__version__ = "0.1.0"
__all__ = [
    "normalize_aweme",
    "normalize_many",
    "median",
    "engagement_rate",
    "velocity",
    "standout",
    "rising",
    "unusual",
]
