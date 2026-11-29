"""Kiểm thử bộ giới hạn tần suất (hàm thuần, không cần hạ tầng)."""
from app.throttle import Throttle


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def make(limit=3, window=60, **kwargs):
    clock = Clock()
    return Throttle(limit, window, clock=clock, **kwargs), clock


def test_blocks_only_after_reaching_the_limit():
    throttle, _ = make()
    for _ in range(2):
        throttle.hit("a")
    assert not throttle.blocked("a")
    throttle.hit("a")
    assert throttle.blocked("a")
    assert not throttle.blocked("b")  # khóa khác không bị ảnh hưởng


def test_block_expires_when_the_window_slides_past():
    throttle, clock = make()
    for _ in range(3):
        throttle.hit("a")
    clock.now += 59
    assert throttle.blocked("a")
    clock.now += 2
    assert not throttle.blocked("a")


def test_retry_after_reports_the_remaining_time():
    throttle, clock = make()
    assert throttle.retry_after("a") == 0
    for _ in range(3):
        throttle.hit("a")
    clock.now += 20
    assert 40 <= throttle.retry_after("a") <= 41


def test_reset_clears_the_failures():
    throttle, _ = make()
    for _ in range(3):
        throttle.hit("a")
    throttle.reset("a")
    assert not throttle.blocked("a")


def test_memory_stays_bounded_under_many_random_keys():
    throttle, _ = make(max_keys=100)
    for i in range(1000):
        throttle.hit(f"khoa-{i}")
    assert len(throttle._hits) <= 100
    # Khóa mới nhất vẫn được theo dõi
    throttle.hit("moi-nhat")
    assert "moi-nhat" in throttle._hits
