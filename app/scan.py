"""Kết quả quét mã độc của Microsoft Defender for Storage (hàm thuần, không gọi Azure).

Defender quét blob sau khi tải lên rồi gắn index tag "Malware Scanning scan result" với giá trị
"No threats found", "Malicious", "Not scanned" hoặc "Error". Ứng dụng chỉ cho xem hoặc tải tệp
khi tag là "No threats found" (chặn theo nguyên tắc từ chối khi chưa chắc chắn).
"""
from __future__ import annotations

CLEAN, PENDING, BLOCKED, UNVERIFIED = "clean", "pending", "blocked", "unverified"

TAG_KEY = "malware scanning scan result"

MESSAGES = {
    PENDING: "Tệp đang được quét virus. Hãy thử lại sau ít phút.",
    BLOCKED: "Tệp bị chặn vì quét virus phát hiện mã độc. Hãy báo quản trị viên và nộp lại tệp khác.",
    UNVERIFIED: "Tệp bị chặn vì hệ thống không quét được tệp này. Hãy báo quản trị viên hoặc nộp lại tệp khác.",
}

HTTP_STATUS = {PENDING: 409, BLOCKED: 423, UNVERIFIED: 423}


def verdict(tags: dict | None) -> str:
    """Đổi index tag của blob thành một trong CLEAN, PENDING, BLOCKED, UNVERIFIED."""
    value = next((v for k, v in (tags or {}).items() if k.strip().lower() == TAG_KEY), None)
    if value is None:
        return PENDING  # chưa có tag: Defender chưa quét xong
    value = value.strip().lower()
    if value == "no threats found":
        return CLEAN
    if value == "malicious":
        return BLOCKED
    return UNVERIFIED  # "Not scanned", "Error" hoặc giá trị lạ
