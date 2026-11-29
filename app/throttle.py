"""Giới hạn số lần thử theo cửa sổ trượt, dùng chống dò mật khẩu và spam đăng ký.

Trạng thái nằm trong bộ nhớ của từng tiến trình. Khi chạy nhiều bản (gunicorn nhiều worker,
nhiều replica) giới hạn thực tế là `limit` nhân số tiến trình; vẫn đủ làm dò mật khẩu trực
tuyến không khả thi, nhưng không phải bộ đếm chính xác tuyệt đối.
"""
from __future__ import annotations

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
