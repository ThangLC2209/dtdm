"""Gắn tài khoản Entra theo oid: UPN có thể đổi hoặc cấp lại nên không được dùng làm danh tính duy nhất."""
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app import auth, create_app
from app.backends import azure

OID_AN, OID_AN2, OID_ADMIN = ("11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222",
                              "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
AN, ADMIN = "an@congty.vn", "admin@congty.vn"


@pytest.fixture(params=["local", "sql"])
def entra_app(request, tmp_path):
    overrides = {"BACKEND": "local", "AUTH_MODE": "entra", "DATA_DIR": str(tmp_path), "TESTING": True,
                 "SECRET_KEY": "test", "ADMIN_EMAILS": [ADMIN]}
    if request.param == "sql":
        overrides["LOCAL_SQL_URL"] = f"sqlite:///{tmp_path / 'chungtu.db'}"
    return create_app(overrides)


def repo_of(app):
    return app.extensions["svc"].repo


def sign_in(app, oid, upn, name="Người Dùng"):
    """Giả lập phiên sau khi entra_callback đã xác thực; trả về client."""
    client = app.test_client()
    with client.session_transaction() as s:
        s["csrf"] = "tok"
        s["entra_user"] = {"oid": oid, "email": upn, "name": name, "preferred_username": upn}
    return client


def allowed(app, oid, upn):
    return sign_in(app, oid, upn).get("/").status_code == 200


def test_entra_oid_must_be_a_guid():
    assert auth.entra_oid({"oid": "AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA"}) == OID_ADMIN   # chuẩn hóa chữ thường
    for claims in ({}, {"oid": ""}, {"oid": "khong-phai-guid"}, {"sub": OID_AN}, {"oid": None}):
        assert auth.entra_oid(claims) == ""


def test_first_login_creates_a_profile_bound_to_the_oid(entra_app):
    assert allowed(entra_app, OID_AN, AN) and allowed(entra_app, OID_ADMIN, ADMIN)
    repo = repo_of(entra_app)
    assert repo.get_user(AN)["oid"] == OID_AN and repo.get_user(AN)["role"] == "employee"
    assert repo.get_user(ADMIN)["role"] == "admin"
    assert repo.get_user_by_oid(OID_AN)["email"] == AN


def test_login_without_a_valid_oid_is_refused(entra_app):
    for oid in ("", "khong-phai-guid", None):
        response = sign_in(entra_app, oid, AN).get("/")
        assert response.status_code == 302 and "/login" in response.headers["Location"]
    assert repo_of(entra_app).get_user(AN) is None


def test_renamed_upn_keeps_the_same_profile_and_role(entra_app):
    allowed(entra_app, OID_AN, AN)
    repo = repo_of(entra_app)
    repo.upsert_user({**repo.get_user(AN), "role": "manager"})
    assert allowed(entra_app, OID_AN, "an.moi@congty.vn")      # đổi UPN: vẫn là người đó
    assert repo.get_user("an.moi@congty.vn") is None            # không tạo hồ sơ mới
    assert repo.get_user_by_oid(OID_AN)["role"] == "manager"    # quyền và chứng từ cũ được giữ


def test_profile_created_before_the_upgrade_is_bound_on_first_login(entra_app):
    repo = repo_of(entra_app)
    repo.upsert_user({"email": AN, "name": "An", "role": "manager", "department": "Kỹ thuật"})
    assert repo.get_user_by_oid(OID_AN) is None
    assert allowed(entra_app, OID_AN, AN)
    assert repo.get_user(AN)["oid"] == OID_AN and repo.get_user(AN)["role"] == "manager"  # giữ vai trò


def test_someone_else_reusing_a_bound_upn_is_refused(entra_app):
    allowed(entra_app, OID_AN, AN)
    repo = repo_of(entra_app)
    repo.upsert_user({**repo.get_user(AN), "role": "manager"})
    assert not allowed(entra_app, OID_AN2, AN)                  # cùng UPN, oid khác: không thừa hưởng quyền
    assert repo.get_user(AN)["oid"] == OID_AN                   # hồ sơ không bị chiếm
    assert allowed(entra_app, OID_AN, AN)                       # chủ thật vẫn vào được


def test_admin_can_unlink_so_a_recreated_account_can_sign_in(entra_app):
    allowed(entra_app, OID_ADMIN, ADMIN)
    allowed(entra_app, OID_AN, AN)
    admin = sign_in(entra_app, OID_ADMIN, ADMIN)
    page = admin.get("/admin/users").get_data(as_text=True)
    assert "Tài khoản Microsoft" in page and "Đã liên kết" in page and "Gỡ liên kết" in page
    assert not allowed(entra_app, OID_AN2, AN)                  # tài khoản Microsoft bị tạo lại: bị khóa
    response = admin.post("/admin/users", data={"csrf_token": "tok", "email": AN, "action": "unlink"})
    assert response.status_code == 302
    repo = repo_of(entra_app)
    assert "oid" not in repo.get_user(AN) or repo.get_user(AN)["oid"] is None
    assert repo.get_user(AN)["role"] == "employee"              # chỉ gỡ liên kết, giữ nguyên hồ sơ
    assert allowed(entra_app, OID_AN2, AN) and repo.get_user(AN)["oid"] == OID_AN2
    assert not allowed(entra_app, OID_AN, AN)                   # oid cũ không còn vào được


def test_only_admin_can_unlink_and_only_in_entra_mode(entra_app, tmp_path):
    allowed(entra_app, OID_AN, AN)
    staff = sign_in(entra_app, OID_AN, AN)
    assert staff.post("/admin/users", data={"csrf_token": "tok", "email": AN, "action": "unlink"}).status_code == 403
    assert repo_of(entra_app).get_user(AN)["oid"] == OID_AN
    demo = create_app({"BACKEND": "local", "AUTH_MODE": "demo", "DATA_DIR": str(tmp_path / "demo"),
                       "TESTING": True, "SECRET_KEY": "test"})
    from tests.test_app import Browser, ADMIN as DEMO_ADMIN
    assert Browser(demo, DEMO_ADMIN).post("/admin/users", {"email": "an.nguyen@example.com",
                                                            "action": "unlink"}).status_code == 400


def test_sql_repo_rejects_two_profiles_with_the_same_oid(tmp_path):
    repo = azure.AzureSQLRepo(f"sqlite:///{tmp_path / 'chungtu.db'}")
    base = {"name": "A", "role": "employee", "department": "Kỹ thuật"}
    repo.upsert_user({**base, "email": "a@congty.vn", "oid": OID_AN})
    repo.upsert_user({**base, "email": "b@congty.vn"})          # nhiều hồ sơ chưa có oid là bình thường
    repo.upsert_user({**base, "email": "c@congty.vn"})
    with pytest.raises(IntegrityError):
        repo.upsert_user({**base, "email": "b@congty.vn", "oid": OID_AN})


def test_upgrade_adds_the_column_and_index_to_an_existing_database(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'cu.db'}")
    with engine.begin() as conn:                                # bảng users của bản trước, chưa có cột oid
        conn.execute(text("CREATE TABLE users (email VARCHAR(320) PRIMARY KEY, name VARCHAR(80) NOT NULL, "
                          "role VARCHAR(20) NOT NULL, department VARCHAR(100) NOT NULL, status VARCHAR(20), "
                          "password_hash VARCHAR(512), registered_at DATETIME, approved_by VARCHAR(320), "
                          "approved_at DATETIME)"))
        conn.execute(text("INSERT INTO users (email, name, role, department) VALUES ('a@x.vn', 'A', 'employee', 'Kỹ thuật')"))
    with engine.begin() as conn:
        assert azure.upgrade_users_columns(conn) == ["oid", "email_notifications"]
    with engine.begin() as conn:
        assert azure.upgrade_users_columns(conn) == []          # chạy lại không đổi gì
    inspector = inspect(engine)
    assert {"oid", "email_notifications"} <= {c["name"] for c in inspector.get_columns("users")}
    assert any(ix["name"] == "ux_users_oid" and ix["unique"] for ix in inspector.get_indexes("users"))
    with engine.connect() as conn:
        assert conn.execute(text("SELECT email, oid, email_notifications FROM users")).all() == [("a@x.vn", None, None)]  # dữ liệu cũ còn nguyên
