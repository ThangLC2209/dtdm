"""Kiểm thử script tạo tài khoản demo (scripts/seed_demo_accounts.py)."""
import importlib.util
import os

import pytest

from app import auth, create_app

_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "seed_demo_accounts.py")
_spec = importlib.util.spec_from_file_location("seed_demo_accounts", _PATH)
seed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(seed)


def password_app(tmp_path):
    return create_app({"BACKEND": "local", "AUTH_MODE": "password", "DATA_DIR": str(tmp_path),
                       "TESTING": True, "SECRET_KEY": "test", "ADMIN_EMAILS": ["admin@example.com"],
                       "ADMIN_BOOTSTRAP_CODE": "x" * 16})


def login(app, email, password):
    client = app.test_client()
    client.get("/login")
    with client.session_transaction() as session:
        token = session["csrf"]
    return client.post("/login", data={"csrf_token": token, "email": email, "password": password})


def test_every_demo_account_can_log_in_with_its_demo_password(tmp_path):
    app = password_app(tmp_path)
    repo = app.extensions["svc"].repo
    created = seed.seed_accounts(repo)
    assert {email for email, _, _ in created} == set(seed.DEMO_PASSWORDS)
    for email, role, password in created:
        assert len(password) >= auth.MIN_PASSWORD_LENGTH
        user = repo.get_user(email)
        assert user["status"] == auth.ACTIVE and user["role"] == role
        assert user["password_hash"] != password  # chỉ lưu dạng băm
        response = login(app, email, password)
        assert response.status_code == 302 and "/login" not in response.headers["Location"], email
    assert login(app, "admin@example.com", "sai-mat-khau").status_code != 302


def test_seeding_twice_resets_to_demo_passwords(tmp_path):
    app = password_app(tmp_path)
    repo = app.extensions["svc"].repo
    seed.seed_accounts(repo)
    user = repo.get_user("an.nguyen@example.com")
    repo.upsert_user({**user, "password_hash": auth.hash_password("mat-khau-khac"), "status": auth.REJECTED})
    seed.seed_accounts(repo)
    assert auth.verify_password(repo.get_user("an.nguyen@example.com"), "An@12345")
    assert repo.get_user("an.nguyen@example.com")["status"] == auth.ACTIVE


@pytest.mark.parametrize("backend", ["azure", "gcp"])
def test_script_refuses_to_run_outside_local(monkeypatch, backend):
    monkeypatch.setenv("BACKEND", backend)
    with pytest.raises(SystemExit) as exit_info:
        seed.main()
    assert "BACKEND=local" in str(exit_info.value)
