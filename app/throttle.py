"""Giới hạn số lần thử theo cửa sổ trượt, dùng chống dò mật khẩu và spam đăng ký.

`Throttle` giữ trạng thái trong bộ nhớ của từng tiến trình (backend local JSON, GCP): khi chạy nhiều
bản, giới hạn thực tế là `limit` nhân số tiến trình. `SharedThrottle` lưu trong database nên mọi
tiến trình dùng chung một bộ đếm (Azure SQL); `make_throttle` chọn loại phù hợp với repository.
"""
from __future__ import annotations

import hashlib
import threading
import time
from collections import deque


class Throttle:
    def __init__(self, limit: int, window_seconds: float, max_keys: int = 50_000,
                 clock=time.monotonic):
        self.limit = limit
        self.window = window_seconds
        self.max_keys = max_keys
        self.clock = clock  # tách riêng để test giả lập thời gian
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> deque:
        hits = self._hits.get(key)
        if hits is None:
            return deque()
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        if not hits:
            del self._hits[key]
        return hits

    def blocked(self, key: str) -> bool:
        """Đã đạt giới hạn trong cửa sổ hiện tại chưa."""
        with self._lock:
            return len(self._recent(key, self.clock())) >= self.limit

    def hit(self, key: str) -> None:
        """Ghi nhận một lần thất bại (hoặc một lần thử, tùy nơi dùng)."""
        with self._lock:
            now = self.clock()
            hits = self._recent(key, now)
            hits.append(now)
            self._hits[key] = hits
            if len(self._hits) > self.max_keys:
                self._shrink(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)

    def retry_after(self, key: str) -> int:
        """Số giây còn lại tới khi được thử lại (0 nếu chưa bị chặn)."""
        with self._lock:
            now = self.clock()
            hits = self._recent(key, now)
            if len(hits) < self.limit:
                return 0
            return max(1, int(hits[0] + self.window - now) + 1)

    def _shrink(self, now: float) -> None:
        """Giữ bộ nhớ có giới hạn khi bị tấn công bằng nhiều khóa ngẫu nhiên."""
        for key in list(self._hits):
            self._recent(key, now)
        overflow = len(self._hits) - self.max_keys
        for key in list(self._hits)[:max(0, overflow)]:  # dict giữ thứ tự chèn: bỏ khóa cũ nhất
            del self._hits[key]


class SharedThrottle:
    """Cùng giao diện với Throttle nhưng lưu trong database nên mọi tiến trình và replica dùng chung một bộ đếm.

    Nhờ vậy giới hạn là con số thật (không nhân với số bản chạy). Chỉ cần repository có
    `throttle_hits`, `throttle_add`, `throttle_clear` (hiện có Azure SQL và local dùng SQL). Kiểm tra
    rồi ghi không nằm trong một transaction, nên hai yêu cầu đồng thời có thể cùng vượt qua ở ngưỡng
    cuối; lệch tối đa vài lần thử, không đáng kể với dò mật khẩu. Đồng hồ là giờ thật (epoch) vì
    đồng hồ monotonic của từng tiến trình không so sánh được với nhau.
    """

    MAX_WINDOW = 24 * 3600  # hàng cũ hơn mức này bị repository dọn, nên cửa sổ không được dài hơn

    def __init__(self, repo, name: str, limit: int, window_seconds: float, clock=time.time):
        if window_seconds > self.MAX_WINDOW:
            raise ValueError("Cửa sổ giới hạn tối đa 24 giờ.")
        self.repo, self.name = repo, name
        self.limit = limit
        self.window = window_seconds
        self.clock = clock  # tách riêng để test giả lập thời gian

    def _bucket(self, key: str) -> str:
        # Băm để bảng không chứa email hay IP, và để tên bộ đếm không bị trộn với nhau
        return hashlib.sha256(f"{self.name}:{key}".encode("utf-8")).hexdigest()

    def _recent(self, key: str, now: float) -> list[float]:
        return self.repo.throttle_hits(self._bucket(key), now - self.window)

    def blocked(self, key: str) -> bool:
        return len(self._recent(key, self.clock())) >= self.limit

    def hit(self, key: str) -> None:
        self.repo.throttle_add(self._bucket(key), self.clock(), self.window)

    def reset(self, key: str) -> None:
        self.repo.throttle_clear(self._bucket(key))

    def retry_after(self, key: str) -> int:
        now = self.clock()
        hits = self._recent(key, now)
        if len(hits) < self.limit:
            return 0
        return max(1, int(hits[len(hits) - self.limit] + self.window - now) + 1)


def make_throttle(repo, name: str, limit: int, window_seconds: float):
    """Bộ đếm dùng chung nếu repository hỗ trợ, ngược lại bộ đếm trong bộ nhớ của tiến trình."""
    if hasattr(repo, "throttle_hits"):
        return SharedThrottle(repo, name, limit, window_seconds)
    return Throttle(limit=limit, window_seconds=window_seconds)
