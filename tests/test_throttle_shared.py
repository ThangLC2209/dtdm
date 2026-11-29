"""Bộ đếm chống dò mật khẩu dùng chung giữa các tiến trình (database) và giao diện của nó."""
import pytest
from sqlalchemy import text

from app import create_app
from app.backends import azure
from app.throttle import SharedThrottle, Throttle
from tests.test_app import BOOT, BOSS, Browser, pw_login, register


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def db(tmp_path):
    return f"sqlite:///{tmp_path / 'chungtu.db'}"


def shared(db, clock, name="login_email", limit=3, window=60):
    """Mỗi lần gọi là một 'tiến trình' mới: repository và bộ đếm riêng, cùng một database."""
    return SharedThrottle(azure.AzureSQLRepo(db), name, limit, window, clock=clock)


def test_two_processes_see_the_same_counter(db):
    clock = Clock()
    a, b = shared(db, clock), shared(db, clock)
    for _ in range(3):
        a.hit("an@x.vn")
    assert b.blocked("an@x.vn") and not b.blocked("khac@x.vn")   # giới hạn là 3 chứ không phải 3 × số tiến trình
    assert 1 <= b.retry_after("an@x.vn") <= 61
    b.reset("an@x.vn")
    assert not a.blocked("an@x.vn") and a.retry_after("an@x.vn") == 0


def test_hits_expire_with_the_sliding_window(db):
    clock = Clock()
    a, b = shared(db, clock), shared(db, clock)
    a.hit("k"); clock.now += 30; a.hit("k"); a.hit("k")
    assert b.blocked("k") and b.retry_after("k") == 31           # lần cũ nhất hết hạn sau 30 giây nữa
    clock.now += 31
    assert not b.blocked("k")                                     # chỉ còn 2 lần trong cửa sổ


def test_counters_are_namespaced_and_do_not_store_raw_keys(db):
    clock = Clock()
    login, forgot = shared(db, clock, "login_email"), shared(db, clock, "forgot_email")
    for _ in range(3):
        login.hit("an@x.vn")
    assert login.blocked("an@x.vn") and not forgot.blocked("an@x.vn")  # cùng email, khác bộ đếm
    with azure.AzureSQLRepo(db).engine.connect() as conn:
        rows = conn.execute(text("SELECT bucket FROM throttle_hits")).all()
    assert len(rows) == 3 and all(len(r.bucket) == 64 and "an@x.vn" not in r.bucket for r in rows)


def test_old_rows_are_pruned(db, monkeypatch):
    clock = Clock()
    a = shared(db, clock)
    a.hit("cu"); a.hit("khac")
    clock.now += 2 * 60                                           # quá cửa sổ của bộ đếm
    a.hit("cu")                                                   # xóa hàng hết hạn của chính bucket này
    with a.repo.engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM throttle_hits")).scalar() == 2
    clock.now += 2 * 24 * 3600                                    # bucket "khac" không ai dùng lại
    monkeypatch.setattr(azure, "THROTTLE_PRUNE_CHANCE", 1.0)
    a.hit("moi")
    with a.repo.engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM throttle_hits")).scalar() == 1


def test_window_longer_than_the_retention_is_rejected(db):
    with pytest.raises(ValueError):
        SharedThrottle(azure.AzureSQLRepo(db), "x", 3, 25 * 3600)


def test_shared_counter_is_used_only_with_a_sql_repository(tmp_path, db):
    local = create_app({"BACKEND": "local", "AUTH_MODE": "demo", "DATA_DIR": str(tmp_path / "j"),
                        "TESTING": True, "SECRET_KEY": "t"})
    sql = create_app({"BACKEND": "local", "AUTH_MODE": "demo", "DATA_DIR": str(tmp_path / "s"),
                      "LOCAL_SQL_URL": db, "TESTING": True, "SECRET_KEY": "t"})
    assert all(type(t) is Throttle for t in local.extensions["throttles"].values())
    assert all(type(t) is SharedThrottle for t in sql.extensions["throttles"].values())


def test_wrong_passwords_on_one_replica_block_login_on_another(tmp_path, db):
    def replica(name):
        return create_app({"BACKEND": "local", "AUTH_MODE": "password", "DATA_DIR": str(tmp_path / name),
                           "LOCAL_SQL_URL": db, "TESTING": True, "SECRET_KEY": "test",
                           "ADMIN_EMAILS": [BOSS], "ADMIN_BOOTSTRAP_CODE": BOOT})
    first, second = replica("a"), replica("b")
    register(Browser(first), BOSS)
    for _ in range(10):
        assert pw_login(Browser(first), BOSS, "sai-mat-khau-0").status_code == 200
    # Replica thứ hai chưa nhận lần sai nào nhưng vẫn khóa: đúng mật khẩu cũng bị chặn
    assert pw_login(Browser(second), BOSS).status_code == 429
