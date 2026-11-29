"""Xác thực người dùng bằng chế độ demo local hoặc Microsoft Entra ID."""
from __future__ import annotations

import uuid
from functools import wraps

from flask import abort, current_app, g, redirect, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .services import log

# Trạng thái tài khoản ở chế độ đăng nhập bằng mật khẩu
PENDING = "pending"    # đã đăng ký, chờ quản trị viên duyệt
ACTIVE = "active"      # được phép đăng nhập
REJECTED = "rejected"  # quản trị viên từ chối hoặc khóa

STATUS_LABELS = {PENDING: "Chờ duyệt", ACTIVE: "Đang hoạt động", REJECTED: "Đã khóa"}

MIN_PASSWORD_LENGTH = 8
# Giới hạn trên để không ai bắt máy chủ băm chuỗi hàng megabyte (tốn CPU của scrypt)
MAX_PASSWORD_LENGTH = 128

# Hash giả để so sánh khi email không tồn tại, tránh lộ email qua thời gian phản hồi
_DUMMY_HASH = generate_password_hash("khong-dung-mat-khau-nay")


def hash_password(password: str) -> str:
    return generate_password_hash(password)


def entra_email(claims: dict) -> str:
    """Email lấy từ UPN (`preferred_username`) của tenant đã được kiểm tra `tid`.

    Cố ý không dùng claim `email`: claim này không được Microsoft đảm bảo là đã xác minh
    nên không an toàn để quyết định quyền (nhất là việc khớp với ADMIN_EMAILS).
    """
    value = (claims.get("preferred_username") or "").strip().lower()
    return value if "@" in value else ""


def entra_oid(claims: dict) -> str:
    """Object ID (`oid`) của tài khoản trong tenant: định danh bất biến, khác với UPN có thể đổi hoặc cấp lại.

    Trả về chuỗi rỗng nếu thiếu hoặc không phải GUID, để đăng nhập bị từ chối thay vì lùi về UPN.
    """
    try:
        return str(uuid.UUID((claims.get("oid") or "").strip()))
    except ValueError:
        return ""


def resolve_entra_user(app, repo, claims: dict) -> dict | None:
    """Tìm hồ sơ theo `oid`; chỉ khi chưa có ai mang oid này mới dùng UPN để nhận hồ sơ chưa gắn.

    1. Có hồ sơ mang oid này: đúng người, kể cả khi UPN đã đổi (hồ sơ giữ email cũ làm khóa).
    2. Chưa có, nhưng có hồ sơ cùng UPN: chưa gắn oid (tạo trước hoặc từ bản cũ) thì gắn ở lần đăng nhập
       đầu; đã gắn oid khác thì đây là người khác dùng lại UPN, từ chối để không thừa hưởng quyền.
    3. Không có gì: tạo hồ sơ nhân viên mới (chỉ email trong ADMIN_EMAILS là quản trị).
    """
    oid, email = entra_oid(claims), entra_email(claims)
    if not oid or not email:
        return None
    user = repo.get_user_by_oid(oid)
    if user is not None:
        return user
    user = repo.get_user(email)
    if user is None:
        role = "admin" if email in app.config["ADMIN_EMAILS"] else "employee"
        user = {"email": email, "name": claims.get("name") or email.split("@")[0], "oid": oid,
                "role": role, "department": "Hành chính - Nhân sự"}
        repo.upsert_user(user)
        log("INFO", "Đã tạo hồ sơ người dùng Microsoft mới", email=email, role=role)
        return user
    if user.get("oid"):
        log("WARNING", "Từ chối đăng nhập: UPN đã gắn với tài khoản Microsoft khác", email=email, oid=oid)
        return None
    user = {**user, "oid": oid}
    repo.upsert_user(user)
    log("NOTICE", "Đã gắn tài khoản Microsoft với hồ sơ", email=email, oid=oid)
    return user


def verify_password(user: dict | None, password: str) -> bool:
    if len(password) > MAX_PASSWORD_LENGTH:
        return False
    if not user or not user.get("password_hash"):
        check_password_hash(_DUMMY_HASH, password)
        return False
    return check_password_hash(user["password_hash"], password)


def is_active(user: dict | None) -> bool:
    # Tài khoản cũ (demo/Entra) không có trường status được coi là đang hoạt động
    return bool(user) and user.get("status", ACTIVE) == ACTIVE


def resolve_user(app, repo) -> dict | None:
    if app.config["AUTH_MODE"] == "entra":
        claims = session.get("entra_user")
        if not claims:
            return None
        return resolve_entra_user(app, repo, claims)
    email = session.get("email")
    user = repo.get_user(email) if email else None
    if app.config["AUTH_MODE"] in ("password", "demo") and not is_active(user):
        # Tài khoản bị khóa sau khi đăng nhập sẽ mất quyền ngay ở request kế tiếp
        return None
    return user


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if g.user is None:
            if current_app.config["AUTH_MODE"] in ("demo", "entra", "password"):
                return redirect(url_for("main.login"))
            abort(401)
        return view(*args, **kwargs)
    return wrapper


def roles_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapper(*args, **kwargs):
            if g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapper
    return decorator
