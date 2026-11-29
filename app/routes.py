"""Các trang web và endpoint của ứng dụng."""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import secrets
import uuid
from datetime import date, datetime, timedelta, timezone

from flask import (Blueprint, Response, abort, current_app, flash, g, redirect, render_template,
                   request, send_file, session, url_for)
from werkzeug.utils import secure_filename

from . import accounting, auth, preview as previews, reports, scan, worker
from . import workflow as wf
from .config import MIN_BOOTSTRAP_CODE_LENGTH
from .csvexport import build_csv
from .services import DEMO_PASSWORDS, log, now_iso, to_iso
from .xlsx import build_xlsx

VN_TZ = timezone(timedelta(hours=7))
PAGE_SIZE = 20
# Cột được phép sắp xếp -> hàm lấy khóa sắp xếp
SORT_KEYS = {
    "code": lambda d: d["code"],
    "title": lambda d: d["title"].lower(),
    "amount": lambda d: d["amount"],
    "submitter": lambda d: d["submitter_name"].lower(),
    "status": lambda d: list(wf.STATUS_LABELS).index(d["status"]),
    "created_at": lambda d: d["created_at"],
    "updated_at": lambda d: d["updated_at"],
}
# Cùng người xem, cùng phiên bản trong khoảng này chỉ ghi một dòng kiểm toán (tránh tràn nhật ký)
PREVIEW_AUDIT_WINDOW = timedelta(minutes=10)
PENDING = (wf.PENDING_L1, wf.PENDING_L2)

bp = Blueprint("main", __name__)

# Phần mở rộng được phép -> (content type, chữ ký đầu tệp để đối chiếu nội dung thật)
ALLOWED_FILES = {
    ".pdf": ("application/pdf", b"%PDF-"),
    ".png": ("image/png", b"\x89PNG\r\n\x1a\n"),
    ".jpg": ("image/jpeg", b"\xff\xd8\xff"),
    ".jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document",
              b"PK\x03\x04"),
    ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
              b"PK\x03\x04"),
}
PUBLIC_ENDPOINTS = {"main.healthz", "main.pubsub_push", "static"}


def svc():
    return current_app.extensions["svc"]


def client_ip() -> str:
    """IP của máy khách; khi TRUST_PROXY bật, ProxyFix đã thay remote_addr bằng IP thật."""
    return request.remote_addr or "unknown"


def password_reset_enabled() -> bool:
    """Quên mật khẩu bật ở chế độ mật khẩu và demo khi đã cấu hình gửi email (local mặc định ghi ra log)."""
    return current_app.config["AUTH_MODE"] in ("password", "demo") and svc().mailer is not None


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def valid_bootstrap_code(sent: str) -> bool:
    """Mã khởi tạo quản trị do người triển khai giữ trong Key Vault; chưa cấu hình thì từ chối."""
    expected = current_app.config.get("ADMIN_BOOTSTRAP_CODE") or ""
    if len(expected) < MIN_BOOTSTRAP_CODE_LENGTH:
        return False
    return hmac.compare_digest(sent.encode("utf-8"), expected.encode("utf-8"))


# --------------------------------------------------------------------------- hooks
@bp.before_app_request
def before_request():
    g.user = None
    if request.endpoint in PUBLIC_ENDPOINTS:
        return
    g.user = auth.resolve_user(current_app, svc().repo)
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        if not hmac.compare_digest(session["csrf"], sent):
            abort(400, description="Phiên làm việc đã hết hạn. Hãy tải lại trang và thử lại.")


@bp.after_app_request
def security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; frame-ancestors 'none'")
    return response


@bp.app_context_processor
def inject_globals():
    unread = pending_users = 0
    if g.get("user"):
        unread = sum(1 for n in svc().repo.list_notifications(g.user["email"]) if not n["read"])
        if g.user["role"] == "admin":  # số tài khoản đăng ký đang chờ admin duyệt và phân bộ phận
            pending_users = sum(1 for u in svc().repo.list_users() if u.get("status") == auth.PENDING)
    return {
        "user": g.get("user"),
        "unread": unread,
        "pending_users": pending_users,
        "csrf_token": session.get("csrf", ""),
        "STATUS_LABELS": wf.STATUS_LABELS,
        "ROLES": wf.ROLES,
        "DOC_TYPES": wf.DOC_TYPES,
        "DEPARTMENTS": wf.DEPARTMENTS,
        "ACTION_LABELS": wf.ACTION_LABELS,
        "auth_mode": current_app.config["AUTH_MODE"],
        "password_reset_enabled": password_reset_enabled(),
        "email_enabled": svc().mailer is not None,
        "threshold": current_app.config["LEVEL2_THRESHOLD"],
    }


@bp.app_errorhandler(400)
@bp.app_errorhandler(401)
@bp.app_errorhandler(403)
@bp.app_errorhandler(404)
@bp.app_errorhandler(413)
def handle_error(error):
    messages = {
        400: "Yêu cầu không hợp lệ.",
        401: "Bạn chưa đăng nhập.",
        403: "Bạn không có quyền thực hiện thao tác này.",
        404: "Không tìm thấy nội dung.",
        413: "Tệp vượt quá giới hạn 10 MB.",
    }
    detail = error.description if error.code == 400 and "Phiên" in str(error.description) else None
    return render_template("error.html", code=error.code,
                           message=detail or messages.get(error.code, "Có lỗi xảy ra.")), error.code


# --------------------------------------------------------------------------- helpers
def visible_documents(user: dict) -> list[dict]:
    repo = svc().repo
    if user["role"] in ("admin", "accountant"):
        return repo.list_documents()
    if user["role"] == "manager":
        docs = {d["id"]: d for d in repo.list_documents(department=user["department"])}
        docs.update({d["id"]: d for d in repo.list_documents(submitter=user["email"])})
        return sorted(docs.values(), key=lambda d: d["created_at"], reverse=True)
    return repo.list_documents(submitter=user["email"])


def utcnow() -> datetime:
    """Tách riêng để test có thể giả lập thời điểm hiện tại."""
    return datetime.now(timezone.utc)


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def local_date(iso: str) -> date:
    """Ngày theo giờ Việt Nam của một mốc thời gian ISO (UTC)."""
    return parse_iso(iso).astimezone(VN_TZ).date()


def _date_arg(name: str) -> date | None:
    try:
        return date.fromisoformat(request.args.get(name, ""))
    except ValueError:
        return None


def _amount_arg(name: str) -> int | None:
    digits = request.args.get(name, "").replace(".", "").replace(",", "").strip()
    return int(digits) if digits.isdigit() else None


def filtered_documents() -> tuple[list[dict], dict]:
    """Lọc và sắp xếp chứng từ người dùng được xem theo tham số trên URL.

    Dùng chung cho trang danh sách và tệp Excel để hai nơi luôn ra cùng kết quả.
    """
    docs = visible_documents(g.user)
    f = {
        "q": request.args.get("q", "").strip(),
        "status": request.args.get("status", ""),
        "type": request.args.get("type", ""),
        "from": _date_arg("from"),
        "to": _date_arg("to"),
        "min": _amount_arg("min"),
        "max": _amount_arg("max"),
        "sort": request.args.get("sort", "created_at"),
        "dir": "asc" if request.args.get("dir") == "asc" else "desc",
    }
    if f["sort"] not in SORT_KEYS:
        f["sort"] = "created_at"
    if f["status"] in wf.STATUS_LABELS:
        docs = [d for d in docs if d["status"] == f["status"]]
    if f["type"] in wf.DOC_TYPES:
        docs = [d for d in docs if d["type"] == f["type"]]
    if f["q"]:
        keyword = f["q"].lower()
        docs = [d for d in docs if keyword in d["title"].lower() or keyword in d["code"].lower()
                or keyword in d["submitter_name"].lower()]
    if f["from"]:
        docs = [d for d in docs if local_date(d["created_at"]) >= f["from"]]
    if f["to"]:
        docs = [d for d in docs if local_date(d["created_at"]) <= f["to"]]
    if f["min"] is not None:
        docs = [d for d in docs if d["amount"] >= f["min"]]
    if f["max"] is not None:
        docs = [d for d in docs if d["amount"] <= f["max"]]
    docs = sorted(docs, key=SORT_KEYS[f["sort"]], reverse=f["dir"] == "desc")
    return docs, f


def waiting_days(doc: dict, now: datetime) -> int:
    """Số ngày chứng từ đã nằm ở bước duyệt hiện tại."""
    return (now - parse_iso(doc["updated_at"])).days


def get_viewable_document(doc_id: str) -> dict:
    doc = svc().repo.get_document(doc_id)
    if doc is None:
        abort(404)
    if not wf.can_view(g.user, doc):
        abort(403)
    return doc


def parse_amount(raw: str) -> int:
    digits = (raw or "").replace(".", "").replace(",", "").replace(" ", "")
    if not digits.isdigit():
        raise ValueError("Số tiền phải là số nguyên không âm (đơn vị: đồng).")
    amount = int(digits)
    if amount > 10 ** 12:
        raise ValueError("Số tiền vượt quá giới hạn cho phép.")
    return amount


def read_upload(doc_id: str) -> dict:
    """Kiểm tra tệp tải lên, lưu vào kho tệp và trả về siêu dữ liệu của tệp."""
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        raise ValueError("Hãy chọn tệp chứng từ.")
    ext = os.path.splitext(upload.filename)[1].lower()
    if ext not in ALLOWED_FILES:
        raise ValueError("Chỉ nhận tệp PDF, PNG, JPG, DOCX hoặc XLSX.")
    content_type, magic = ALLOWED_FILES[ext]
    data = upload.read()
    if not data:
        raise ValueError("Tệp rỗng.")
    if not data.startswith(magic):
        raise ValueError("Nội dung tệp không khớp với phần mở rộng.")
    previews.validate_upload(ext, data)  # DOCX/XLSX phải là gói Office thật, không macro
    stem = secure_filename(os.path.splitext(upload.filename)[0]) or "chungtu"
    object_name = f"documents/{doc_id}/{uuid.uuid4().hex}/{stem}{ext}"
    svc().storage.save(object_name, data, content_type)
    return {
        "object_name": object_name,
        "filename": os.path.basename(upload.filename.replace("\\", "/")),
        "content_type": content_type,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def publish(event: dict) -> None:
    """Phát sự kiện. Lỗi phát tin không làm hỏng thao tác đã được ghi vào cơ sở dữ liệu."""
    try:
        svc().publisher.publish(event)
    except Exception as exc:
        log("ERROR", "Không phát được sự kiện", event_type=event["type"],
            doc_id=event["doc_id"], error=str(exc))


# --------------------------------------------------------------------------- đăng nhập
@bp.route("/login", methods=["GET", "POST"])
def login():
    mode = current_app.config["AUTH_MODE"]
    if mode == "entra":
        if request.method == "POST":
            return redirect(url_for("main.entra_login"))
        return render_template("login.html", entra=True, users=[])
    if mode == "password":
        return password_login()
    if mode != "demo":
        abort(404)
    return demo_login()


def demo_login():
    """Chế độ trình diễn: nhập email và mật khẩu giả của người dùng mẫu để vào trang của người đó."""
    email = ""
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()[:320]
        password = request.form.get("password", "")
        user = svc().repo.get_user(email) if email else None
        expected = DEMO_PASSWORDS.get(email, "")
        demo_ok = bool(expected) and hmac.compare_digest(password.encode("utf-8"), expected.encode("utf-8"))
        # Tài khoản tự đăng ký có mật khẩu băm; chỉ vào được sau khi quản trị viên duyệt
        if user is None or not (demo_ok or auth.verify_password(user, password)):
            flash("Email hoặc mật khẩu không đúng.", "error")
        elif user.get("status") == auth.PENDING:
            flash("Tài khoản đang chờ quản trị viên duyệt. Vui lòng thử lại sau.", "error")
        elif not auth.is_active(user):
            flash("Tài khoản đã bị khóa. Hãy liên hệ quản trị viên.", "error")
        else:
            session.clear()
            session["email"] = user["email"]
            return redirect(url_for("main.dashboard"))
    return render_template("login.html", entra=False, demo=True, users=[], email=email)


def password_login():
    """Đăng nhập bằng email và mật khẩu; chỉ tài khoản đã được quản trị viên duyệt mới vào được."""
    email = ""
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()[:320]
        password = request.form.get("password", "")
        limits = current_app.extensions["throttles"]
        ip = client_ip()
        # Chặn trước khi băm mật khẩu: tài khoản bị dò hoặc IP dò quá nhiều đều phải chờ
        wait = max(limits["login_email"].retry_after(email) if email else 0,
                   limits["login_ip"].retry_after(ip))
        if wait:
            log("WARNING", "Đăng nhập bị chặn vì thử sai quá nhiều lần", email=email, ip=ip)
            flash(f"Bạn đã thử sai quá nhiều lần. Hãy thử lại sau khoảng {-(-wait // 60)} phút.",
                  "error")
            return render_template("login.html", entra=False, password_mode=True, users=[],
                                   email=email), 429
        user = svc().repo.get_user(email) if email else None
        if not auth.verify_password(user, password):
            # Email không tồn tại cũng bị đếm để không lộ email nào có tài khoản
            if email:
                limits["login_email"].hit(email)
            limits["login_ip"].hit(ip)
            log("WARNING", "Đăng nhập mật khẩu thất bại", email=email, ip=ip)
            flash("Email hoặc mật khẩu không đúng.", "error")
        elif user.get("status") == auth.PENDING:
            flash("Tài khoản đang chờ quản trị viên duyệt. Vui lòng thử lại sau.", "error")
        elif not auth.is_active(user):
            flash("Tài khoản đã bị khóa. Hãy liên hệ quản trị viên.", "error")
        else:
            limits["login_email"].reset(email)
            # Tạo phiên mới để tránh session fixation
            session.clear()
            session["email"] = user["email"]
            log("INFO", "Đăng nhập mật khẩu thành công", email=user["email"])
            return redirect(url_for("main.dashboard"))
    return render_template("login.html", entra=False, password_mode=True, users=[], email=email)


@bp.route("/register", methods=["GET", "POST"])
def register():
    """Nhân viên tự đăng ký; tài khoản ở trạng thái chờ duyệt cho tới khi quản trị viên cấp quyền."""
    if current_app.config["AUTH_MODE"] not in ("password", "demo"):
        abort(404)
    if g.user is not None:
        return redirect(url_for("main.dashboard"))
    # Bộ phận do quản trị viên phân khi duyệt; người đăng ký không tự chọn được
    form = {"email": "", "name": "", "department": wf.DEPARTMENTS[0]}
    if request.method == "POST":
        limits = current_app.extensions["throttles"]
        ip = client_ip()
        # Mỗi lượt gửi form đều tính, kể cả thất bại: chống spam tài khoản và dò mã khởi tạo
        if limits["register_ip"].blocked(ip):
            log("WARNING", "Đăng ký bị chặn vì gửi quá nhiều lần", ip=ip)
            flash("Bạn đã gửi quá nhiều yêu cầu đăng ký. Hãy thử lại sau.", "error")
            return render_template("register.html", form=form,
                                   min_length=auth.MIN_PASSWORD_LENGTH), 429
        limits["register_ip"].hit(ip)
        form = {
            "email": request.form.get("email", "").strip().lower(),
            "name": request.form.get("name", "").strip()[:80],
            "department": wf.DEPARTMENTS[0],
        }
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        repo = svc().repo
        is_admin = form["email"] in current_app.config["ADMIN_EMAILS"]
        error = None
        if "@" not in form["email"] or len(form["email"]) > 320 or not form["name"]:
            error = "Hãy nhập họ tên và email hợp lệ."
        elif len(password) < auth.MIN_PASSWORD_LENGTH:
            error = f"Mật khẩu cần tối thiểu {auth.MIN_PASSWORD_LENGTH} ký tự."
        elif len(password) > auth.MAX_PASSWORD_LENGTH:
            error = f"Mật khẩu tối đa {auth.MAX_PASSWORD_LENGTH} ký tự."
        elif password != confirm:
            error = "Mật khẩu nhập lại không khớp."
        elif is_admin and not valid_bootstrap_code(request.form.get("bootstrap_code", "")):
            # Không ai nhận quyền quản trị chỉ vì biết hoặc đăng ký trước một địa chỉ email
            log("WARNING", "Đăng ký email quản trị với mã khởi tạo sai", email=form["email"], ip=ip)
            error = "Email quản trị cần mã khởi tạo hợp lệ do người triển khai hệ thống cung cấp."
        elif repo.get_user(form["email"]) is not None:
            error = "Email này đã được đăng ký. Hãy đăng nhập hoặc liên hệ quản trị viên."
        if error:
            flash(error, "error")
        else:
            # Email trong ADMIN_EMAILS kèm đúng mã khởi tạo được kích hoạt ngay làm quản trị viên
            # đầu tiên; mọi người khác là nhân viên chờ duyệt, không tự nhận quyền cao.
            repo.upsert_user({
                "email": form["email"], "name": form["name"], "department": form["department"],
                "role": "admin" if is_admin else "employee",
                "status": auth.ACTIVE if is_admin else auth.PENDING,
                "password_hash": auth.hash_password(password),
                "registered_at": now_iso(),
            })
            log("NOTICE", "Đăng ký tài khoản mới", email=form["email"], admin=is_admin)
            if not is_admin:
                notify_admins_of_registration(form)
            if is_admin:
                flash("Đã tạo tài khoản quản trị viên. Hãy đăng nhập.", "success")
            else:
                flash("Đăng ký thành công. Tài khoản sẽ dùng được sau khi quản trị viên duyệt.",
                      "success")
            return redirect(url_for("main.login"))
    return render_template("register.html", form=form, min_length=auth.MIN_PASSWORD_LENGTH)


def notify_admins_of_registration(form: dict) -> None:
    """Ghi thông báo trong chuông và (nếu bật email) gửi email cho các quản trị viên đang hoạt động.

    Thông báo không gắn chứng từ (doc_id trống). Lỗi gửi email chỉ ghi log.
    """
    repo, mailer = svc().repo, svc().mailer
    link = (current_app.config["PUBLIC_BASE_URL"] or request.url_root.rstrip("/")) + url_for("main.users")
    message = f"{form['name']} ({form['email']}) vừa đăng ký và đang chờ bạn duyệt, phân bộ phận."
    body = f"{message}\nHãy duyệt và phân bộ phận, vai trò tại: {link}\n\nĐây là email tự động từ hệ thống Chứng từ số."
    for admin in repo.list_users():
        if admin["role"] != "admin" or admin.get("status", auth.ACTIVE) != auth.ACTIVE:
            continue
        repo.add_notification({"id": f"registration__{form['email']}__{admin['email']}", "to": admin["email"],
                               "doc_id": None, "code": "", "message": message, "at": now_iso(), "read": False})
        if mailer is None or not worker.wants_email(admin):
            continue
        try:
            mailer.send(admin["email"], "[Chứng từ số] Có nhân viên mới đăng ký chờ duyệt", body)
        except Exception as exc:
            log("ERROR", "Không gửi được email báo đăng ký mới", to=admin["email"], error=str(exc))


FORGOT_MESSAGE = ("Nếu email này có tài khoản đang hoạt động, chúng tôi đã gửi hướng dẫn đặt lại "
                  "mật khẩu. Hãy kiểm tra hộp thư (kể cả thư rác).")


@bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    """Gửi liên kết đặt lại mật khẩu qua email. Phản hồi luôn giống nhau dù email có tồn tại hay không."""
    if not password_reset_enabled():
        abort(404)
    if g.user is not None:
        return redirect(url_for("main.change_password"))
    if request.method == "POST":
        limits = current_app.extensions["throttles"]
        ip = client_ip()
        email = request.form.get("email", "").strip().lower()[:320]
        # Mọi yêu cầu đều tính, kể cả email không tồn tại: chống dùng hệ thống để spam hộp thư
        # của người khác và không lộ email nào có tài khoản.
        if limits["forgot_ip"].blocked(ip) or (email and limits["forgot_email"].blocked(email)):
            log("WARNING", "Yêu cầu đặt lại mật khẩu bị chặn vì quá nhiều lần", email=email, ip=ip)
            flash("Bạn đã yêu cầu quá nhiều lần. Hãy thử lại sau khoảng một giờ.", "error")
            return render_template("forgot_password.html", email=email), 429
        limits["forgot_ip"].hit(ip)
        if email:
            limits["forgot_email"].hit(email)
        user = svc().repo.get_user(email) if "@" in email else None
        # Người dùng mẫu của chế độ demo chưa có mật khẩu băm nhưng vẫn được đặt mật khẩu mới
        if user and (user.get("password_hash") or current_app.config["AUTH_MODE"] == "demo") and auth.is_active(user):
            token = secrets.token_urlsafe(32)
            now = utcnow()
            minutes = current_app.config["RESET_TOKEN_MINUTES"]
            svc().repo.create_password_reset(email, token_hash(token),
                                             to_iso(now + timedelta(minutes=minutes)), to_iso(now))
            link = (current_app.config["PUBLIC_BASE_URL"] or request.url_root.rstrip("/")) + \
                url_for("main.reset_password", token=token)
            body = (f"Xin chào {user['name']},\n\n"
                    "Hệ thống Chứng từ số nhận được yêu cầu đặt lại mật khẩu cho tài khoản này.\n"
                    f"Bấm vào liên kết sau để đặt mật khẩu mới (có hiệu lực {minutes} phút, dùng một lần):\n\n"
                    f"{link}\n\n"
                    "Nếu bạn không yêu cầu, hãy bỏ qua email này; mật khẩu hiện tại vẫn giữ nguyên.")
            try:
                svc().mailer.send(email, "[Chứng từ số] Đặt lại mật khẩu", body)
                log("NOTICE", "Đã gửi liên kết đặt lại mật khẩu", email=email, ip=ip)
            except Exception as exc:
                log("ERROR", "Không gửi được email đặt lại mật khẩu", email=email, error=str(exc))
        flash(FORGOT_MESSAGE, "success")
        return redirect(url_for("main.login"))
    return render_template("forgot_password.html", email="")


@bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token: str):
    """Đặt mật khẩu mới bằng liên kết trong email. Mỗi liên kết dùng được một lần."""
    if not password_reset_enabled():
        abort(404)
    error = None
    if request.method == "POST":
        limits = current_app.extensions["throttles"]
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        # Kiểm tra mật khẩu trước khi tiêu thụ token: nhập sai không làm hỏng liên kết
        if len(password) < auth.MIN_PASSWORD_LENGTH:
            error = f"Mật khẩu cần tối thiểu {auth.MIN_PASSWORD_LENGTH} ký tự."
        elif len(password) > auth.MAX_PASSWORD_LENGTH:
            error = f"Mật khẩu tối đa {auth.MAX_PASSWORD_LENGTH} ký tự."
        elif password != confirm:
            error = "Mật khẩu nhập lại không khớp."
        elif limits["login_ip"].blocked(client_ip()):
            error = "Bạn đã thử quá nhiều lần. Hãy thử lại sau."
        else:
            repo = svc().repo
            email = repo.consume_password_reset(token_hash(token), to_iso(utcnow()))
            user = repo.get_user(email) if email else None
            if user is None or not auth.is_active(user):
                limits["login_ip"].hit(client_ip())  # đoán token cũng bị tính như đoán mật khẩu
                log("WARNING", "Liên kết đặt lại mật khẩu không hợp lệ", ip=client_ip())
                error = "Liên kết không hợp lệ hoặc đã hết hạn. Hãy yêu cầu liên kết mới."
            else:
                repo.upsert_user({**user, "password_hash": auth.hash_password(password)})
                # Chủ tài khoản vừa chứng minh quyền truy cập email: gỡ khóa đăng nhập sai
                limits["login_email"].reset(email)
                session.clear()
                log("NOTICE", "Đặt lại mật khẩu bằng email", email=email, ip=client_ip())
                flash("Đã đặt mật khẩu mới. Hãy đăng nhập.", "success")
                return redirect(url_for("main.login"))
        flash(error, "error")
    response = current_app.make_response(render_template(
        "reset_password.html", min_length=auth.MIN_PASSWORD_LENGTH, token=token,
        invalid=error is not None and "Liên kết" in error))
    # Token nằm trên URL: không gửi Referer đi nơi khác và không cho lưu bộ nhớ đệm
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/auth/login")
def entra_login():
    if current_app.config["AUTH_MODE"] != "entra":
        abort(404)
    config = current_app.config
    required = ("AZURE_TENANT_ID", "AZURE_CLIENT_ID", "AZURE_CLIENT_SECRET", "AZURE_REDIRECT_URI")
    if any(not config[key] for key in required):
        abort(503, description="Cần cấu hình ứng dụng Microsoft Entra ID trước khi đăng nhập.")
    import msal
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    session["entra_oauth_state"] = state
    session["entra_oauth_nonce"] = nonce
    result = msal.ConfidentialClientApplication(
        config["AZURE_CLIENT_ID"],
        authority=config["AZURE_AUTHORITY"] or f"https://login.microsoftonline.com/{config['AZURE_TENANT_ID']}",
        client_credential=config["AZURE_CLIENT_SECRET"],
    ).initiate_auth_code_flow(
        scopes=["openid", "profile", "email"],
        redirect_uri=config["AZURE_REDIRECT_URI"], state=state,
        nonce=nonce,
    )
    session["entra_auth_flow"] = result
    return redirect(result["auth_uri"])


@bp.get("/auth/callback")
def entra_callback():
    if current_app.config["AUTH_MODE"] != "entra":
        abort(404)
    flow = session.pop("entra_auth_flow", None)
    expected_state = session.pop("entra_oauth_state", None)
    expected_nonce = session.pop("entra_oauth_nonce", None)
    if not flow or not expected_state or request.args.get("state") != expected_state:
        abort(400, description="Phiên đăng nhập Microsoft không hợp lệ hoặc đã hết hạn.")
    if request.args.get("error"):
        log("WARNING", "Đăng nhập Microsoft bị từ chối", error=request.args.get("error"))
        return redirect(url_for("main.login"))
    import msal
    config = current_app.config
    authority = config["AZURE_AUTHORITY"] or f"https://login.microsoftonline.com/{config['AZURE_TENANT_ID']}"
    result = msal.ConfidentialClientApplication(
        config["AZURE_CLIENT_ID"], authority=authority,
        client_credential=config["AZURE_CLIENT_SECRET"],
    ).acquire_token_by_auth_code_flow(flow, request.args.to_dict())
    claims = result.get("id_token_claims") or {}
    if result.get("error") or claims.get("nonce") != expected_nonce:
        log("WARNING", "Không xác thực được phản hồi đăng nhập Microsoft", error=result.get("error"))
        abort(401)
    issuer_tid = claims.get("tid")
    if issuer_tid != config["AZURE_TENANT_ID"]:
        abort(401)
    email, oid = auth.entra_email(claims), auth.entra_oid(claims)
    if not email or not oid:
        abort(401)
    session.clear()
    session["entra_user"] = {"oid": oid, "email": email, "name": claims.get("name"),
                             "preferred_username": email}
    return redirect(url_for("main.dashboard"))


@bp.post("/logout")
def logout():
    session.clear()
    if current_app.config["AUTH_MODE"] == "entra":
        tenant = current_app.config["AZURE_TENANT_ID"] or "common"
        redirect_uri = current_app.config["AZURE_POST_LOGOUT_REDIRECT_URI"]
        if redirect_uri.startswith("/"):
            redirect_uri = request.url_root.rstrip("/") + redirect_uri
        return redirect(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/logout?post_logout_redirect_uri={redirect_uri}")
    return redirect(url_for("main.login") if current_app.config["AUTH_MODE"] in ("demo", "password")
                    else url_for("main.dashboard"))


# --------------------------------------------------------------------------- chứng từ
@bp.get("/")
@auth.login_required
def dashboard():
    docs = visible_documents(g.user)
    now = utcnow()
    todo = [d for d in docs if wf.can_decide(g.user, d)]
    mine = [d for d in docs if d["submitter"] == g.user["email"]]
    counts = {status: sum(1 for d in docs if d["status"] == status) for status in wf.STATUS_LABELS}
    amounts = {status: sum(d["amount"] for d in docs if d["status"] == status)
               for status in wf.STATUS_LABELS}

    # Chứng từ chờ duyệt quá hạn, lâu nhất lên đầu
    limit = current_app.config["OVERDUE_DAYS"]
    overdue = sorted(((d, waiting_days(d, now)) for d in docs if d["status"] in PENDING),
                     key=lambda item: item[1], reverse=True)
    overdue = [item for item in overdue if item[1] >= limit]

    # Số chứng từ và tổng tiền nộp trong 6 tháng gần nhất (theo giờ Việt Nam)
    today = now.astimezone(VN_TZ).date()
    months = []
    year, month = today.year, today.month
    for _ in range(6):
        months.append({"key": (year, month), "label": f"{month:02d}/{year}", "count": 0, "amount": 0})
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    months.reverse()
    by_key = {m["key"]: m for m in months}
    for d in docs:
        created = local_date(d["created_at"])
        bucket = by_key.get((created.year, created.month))
        if bucket:
            bucket["count"] += 1
            bucket["amount"] += d["amount"]
    peak = max((m["amount"] for m in months), default=0) or 1
    for m in months:
        # Chiều cao cột (đơn vị SVG); cột có dữ liệu luôn cao tối thiểu 3 để còn nhìn thấy
        m["height"] = max(3, round(m["amount"] / peak * 120)) if m["amount"] else 0

    return render_template("dashboard.html", todo=todo, mine=mine[:8], counts=counts,
                           amounts=amounts, total=len(docs),
                           total_amount=sum(d["amount"] for d in docs),
                           overdue=overdue[:8], overdue_count=len(overdue), overdue_days=limit,
                           months=months)


@bp.get("/documents")
@auth.login_required
def list_documents():
    docs, f = filtered_documents()
    pages = max(1, -(-len(docs) // PAGE_SIZE))
    try:
        page = min(max(1, int(request.args.get("page", "1"))), pages)
    except ValueError:
        page = 1
    shown = docs[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    # Giữ nguyên bộ lọc khi bấm sắp xếp, chuyển trang hoặc xuất Excel
    params = {key: value for key, value in request.args.items() if value and key != "page"}
    return render_template("list.html", docs=shown, f=f, params=params, page=page, pages=pages,
                           total=len(docs), total_amount=sum(d["amount"] for d in docs),
                           first=(page - 1) * PAGE_SIZE + 1 if docs else 0,
                           last=(page - 1) * PAGE_SIZE + len(shown))


def document_table() -> tuple[list[str], list[list]]:
    """Bảng xuất của danh sách đang lọc (không phân trang), dùng chung cho Excel và CSV."""
    docs, _ = filtered_documents()
    headers = ["Số chứng từ", "Tiêu đề", "Loại", "Ngày chứng từ", "Đối tác", "Mã số thuế",
               "Ký hiệu hóa đơn", "Số hóa đơn", "Tiền trước thuế (đồng)", "Thuế suất GTGT",
               "Tiền thuế (đồng)", "Tổng thanh toán (đồng)", "Bộ phận", "Người nộp",
               "Email người nộp", "Trạng thái", "Ngày nộp", "Cập nhật", "Diễn giải"]
    to_text = current_app.jinja_env.filters["vntime"]
    # Chứng từ cũ chưa có thông tin thuế: tiền trước thuế bằng tổng tiền, tiền thuế bằng 0
    rows = [[d["code"], d["title"], wf.DOC_TYPES[d["type"]], d.get("doc_date", ""), d.get("partner_name", ""),
             d.get("partner_tax_code", ""), d.get("invoice_symbol", ""), d.get("invoice_number", ""),
             d.get("amount_before_tax", d["amount"]),
             f"{d['vat_rate']}%" if d.get("vat_rate") is not None else "",
             d.get("vat_amount", 0), d["amount"], d["department"],
             d["submitter_name"], d["submitter"], wf.STATUS_LABELS[d["status"]],
             to_text(d["created_at"]), to_text(d["updated_at"]), d.get("description", "")]
            for d in docs]
    return headers, rows


def csv_response(headers: list[str], rows: list[list], filename: str):
    return send_file(io.BytesIO(build_csv(headers, rows)), as_attachment=True, download_name=filename,
                     mimetype="text/csv")


@bp.get("/documents/export.xlsx")
@auth.login_required
def export_documents():
    """Xuất đúng danh sách đang lọc (không phân trang) ra Excel."""
    headers, rows = document_table()
    data = build_xlsx(headers, rows, sheet_name="Chứng từ",
                      widths=[16, 40, 20, 14, 32, 17, 14, 12, 18, 12, 16, 18, 22, 24, 30, 26, 17, 17, 40])
    log("INFO", "Xuất danh sách chứng từ ra Excel", count=len(rows), actor=g.user["email"])
    stamp = utcnow().astimezone(VN_TZ).strftime("%Y%m%d-%H%M")
    return send_file(io.BytesIO(data), as_attachment=True, download_name=f"chung-tu-{stamp}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.get("/documents/export.csv")
@auth.login_required
def export_documents_csv():
    """Cùng dữ liệu và quyền xem với bản Excel, dạng CSV để nạp vào hệ thống khác."""
    headers, rows = document_table()
    log("INFO", "Xuất danh sách chứng từ ra CSV", count=len(rows), actor=g.user["email"])
    stamp = utcnow().astimezone(VN_TZ).strftime("%Y%m%d-%H%M")
    return csv_response(headers, rows, f"chung-tu-{stamp}.csv")


@bp.get("/documents/new")
@auth.login_required
def new_document():
    return render_new_form({})


def render_new_form(form):
    """Biểu mẫu nộp chứng từ; ngày chứng từ không được sau hôm nay (giờ Việt Nam)."""
    return render_template("new.html", form=form, VAT_RATES=accounting.VAT_RATES,
                           today=utcnow().astimezone(VN_TZ).date().isoformat(),
                           attestation=accounting.ATTESTATION,
                           max_upload=current_app.config["MAX_CONTENT_LENGTH"])


@bp.post("/documents")
@auth.login_required
def create_document():
    form = request.form
    doc_id = uuid.uuid4().hex
    try:
        title = form.get("title", "").strip()
        if not 3 <= len(title) <= 150:
            raise ValueError("Tiêu đề cần từ 3 đến 150 ký tự.")
        if form.get("type") not in wf.DOC_TYPES:
            raise ValueError("Hãy chọn loại chứng từ.")
        # Ô "amount" là số tiền trước thuế; tổng thanh toán = trước thuế + tiền thuế GTGT
        fields = accounting.parse_fields(form, form["type"], parse_amount(form.get("amount", "")),
                                         utcnow().astimezone(VN_TZ).date())
        description = form.get("description", "").strip()[:1000]
        if form.get("attest") != "1":
            raise ValueError("Hãy xác nhận cam kết chứng từ trung thực và chưa được thanh toán.")
        duplicate = accounting.find_duplicate_invoice(svc().repo.list_documents(), fields)
        if duplicate:
            raise ValueError(f"Hóa đơn {fields['invoice_symbol']} số {fields['invoice_number']} của mã số thuế "
                             f"{fields['partner_tax_code']} đã được nộp ở chứng từ {duplicate['code']}.")
        # Kiểm tra trước khi lưu tệp: không nhận chứng từ mà không ai duyệt được
        problem = wf.missing_approver(g.user, fields["amount"], svc().repo.list_users(),
                                      current_app.config["LEVEL2_THRESHOLD"])
        if problem:
            raise ValueError(problem)
        file_meta = read_upload(doc_id)
    except ValueError as exc:
        flash(str(exc), "error")
        return render_new_form(form), 400

    now = now_iso()
    doc = {
        "id": doc_id,
        "code": svc().repo.next_code(),
        "title": title,
        "type": form["type"],
        "description": description,
        # amount (tổng thanh toán) và thông tin kế toán; bỏ trường trống để giống chứng từ cũ
        **{key: value for key, value in fields.items() if value is not None},
        "department": g.user["department"],
        "submitter": g.user["email"],
        "submitter_name": g.user["name"],
        "status": wf.initial_status(g.user),
        "versions": [{**file_meta, "version": 1, "uploaded_at": now,
                      "uploaded_by": g.user["email"]}],
        "approvals": [],
        "created_at": now,
        "updated_at": now,
    }
    audit, event = wf.submit(doc, g.user, now, accounting.ATTESTATION)
    svc().repo.create_document(doc, audit)
    publish(event)
    log("INFO", "Đã tiếp nhận chứng từ", doc_id=doc_id, code=doc["code"], actor=g.user["email"])
    flash(f"Đã nộp chứng từ {doc['code']}.", "success")
    return redirect(url_for("main.document_detail", doc_id=doc_id))


@bp.get("/documents/<doc_id>")
@auth.login_required
def document_detail(doc_id):
    doc = get_viewable_document(doc_id)
    # Mặc định xem phiên bản mới nhất; ?v=<số> để xem phiên bản cũ hơn
    latest = doc["versions"][-1]
    try:
        wanted = int(request.args.get("v", latest["version"]))
    except ValueError:
        wanted = latest["version"]
    current = next((v for v in doc["versions"] if v["version"] == wanted), latest)
    kinds = {v["version"]: previews.kind_for(v["content_type"]) for v in doc["versions"]}
    # Lượt xem trước chỉ nằm trong nhật ký kiểm toán, không hiện trong lịch sử xử lý
    history = [h for h in svc().repo.list_audit(doc_id) if h["action"] not in wf.ACCESS_ACTIONS]
    return render_template("detail.html", doc=doc, history=history,
                           can_decide=wf.can_decide(g.user, doc),
                           can_resubmit=wf.can_resubmit(g.user, doc),
                           can_withdraw=wf.can_withdraw(g.user, doc),
                           can_cancel=wf.can_cancel(g.user, doc),
                           current=current, kinds=kinds, preview_kind=kinds[current["version"]],
                           KIND_LABELS=previews.KIND_LABELS,
                           scan_notice=scan.MESSAGES.get(scan_state(current)),
                           waiting=waiting_days(doc, utcnow()) if doc["status"] in PENDING else None)


@bp.post("/documents/<doc_id>/decision")
@auth.login_required
def decide(doc_id):
    get_viewable_document(doc_id)
    action = request.form.get("action", "")
    comment = request.form.get("comment", "")[:500]
    threshold = current_app.config["LEVEL2_THRESHOLD"]
    now = now_iso()
    events = []

    def change(doc):
        updates, audit, event = wf.decide(doc, g.user, action, comment, threshold, now)
        events[:] = [event]  # transaction có thể chạy lại: chỉ giữ sự kiện của lần cuối
        return updates, audit

    try:
        doc = svc().repo.transition(doc_id, change)
    except wf.WorkflowError as exc:
        flash(str(exc), "error")
        return redirect(url_for("main.document_detail", doc_id=doc_id))
    publish(events[0])
    log("INFO", "Đã xử lý chứng từ", doc_id=doc_id, action=action, status=doc["status"],
        actor=g.user["email"])
    flash(f"Chứng từ {doc['code']}: {wf.STATUS_LABELS[doc['status']].lower()}.", "success")
    return redirect(url_for("main.document_detail", doc_id=doc_id))


@bp.post("/documents/<doc_id>/resubmit")
@auth.login_required
def resubmit(doc_id):
    doc = get_viewable_document(doc_id)
    if not wf.can_resubmit(g.user, doc):
        abort(403)
    # Nộp lại bắt đầu quy trình duyệt từ đầu nên cũng phải có người duyệt ở mọi bước
    problem = wf.missing_approver(g.user, doc["amount"], svc().repo.list_users(),
                                  current_app.config["LEVEL2_THRESHOLD"])
    if problem:
        flash(problem, "error")
        return redirect(url_for("main.document_detail", doc_id=doc_id))
    try:
        file_meta = read_upload(doc_id)
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("main.document_detail", doc_id=doc_id))
    note = request.form.get("comment", "")[:500]
    now = now_iso()
    events = []

    def change(current):
        updates, audit, event = wf.resubmit(current, g.user, file_meta, note, now)
        events[:] = [event]
        return updates, audit

    try:
        doc = svc().repo.transition(doc_id, change)
    except wf.WorkflowError as exc:
        flash(str(exc), "error")
        return redirect(url_for("main.document_detail", doc_id=doc_id))
    publish(events[0])
    flash(f"Đã nộp lại chứng từ {doc['code']} (phiên bản {len(doc['versions'])}).", "success")
    return redirect(url_for("main.document_detail", doc_id=doc_id))


@bp.post("/documents/<doc_id>/withdraw")
@auth.login_required
def withdraw(doc_id):
    """Người nộp rút lại chứng từ đang chờ duyệt; có thể sửa và nộp lại sau."""
    get_viewable_document(doc_id)
    reason = request.form.get("comment", "")[:500]
    now = now_iso()
    events = []

    def change(current):
        updates, audit, event = wf.withdraw(current, g.user, reason, now)
        events[:] = [event]  # transaction có thể chạy lại: chỉ giữ sự kiện của lần cuối
        return updates, audit

    try:
        doc = svc().repo.transition(doc_id, change)
    except wf.WorkflowError as exc:
        flash(str(exc), "error")
        return redirect(url_for("main.document_detail", doc_id=doc_id))
    publish(events[0])
    log("INFO", "Đã rút lại chứng từ", doc_id=doc_id, actor=g.user["email"])
    flash(f"Đã rút lại chứng từ {doc['code']}. Bạn có thể sửa và nộp lại.", "success")
    return redirect(url_for("main.document_detail", doc_id=doc_id))


@bp.post("/documents/<doc_id>/cancel")
@auth.login_required
def cancel(doc_id):
    """Người nộp hủy hẳn chứng từ đã bị từ chối hoặc đã rút lại (cần lý do, không hoàn tác được)."""
    get_viewable_document(doc_id)
    reason = request.form.get("comment", "")[:500]
    now = now_iso()
    events = []

    def change(current):
        updates, audit, event = wf.cancel(current, g.user, reason, now)
        events[:] = [event]  # transaction có thể chạy lại: chỉ giữ sự kiện của lần cuối
        return updates, audit

    try:
        doc = svc().repo.transition(doc_id, change)
    except wf.WorkflowError as exc:
        flash(str(exc), "error")
        return redirect(url_for("main.document_detail", doc_id=doc_id))
    publish(events[0])
    log("INFO", "Đã hủy chứng từ", doc_id=doc_id, actor=g.user["email"])
    flash(f"Đã hủy chứng từ {doc['code']}. Chứng từ vẫn được lưu để đối chiếu.", "success")
    return redirect(url_for("main.document_detail", doc_id=doc_id))


@bp.get("/documents/<doc_id>/file/<int:version>")
@auth.login_required
def download(doc_id, version):
    doc = get_viewable_document(doc_id)
    meta = next((v for v in doc["versions"] if v["version"] == version), None)
    if meta is None:
        abort(404)
    blocked = scan_gate(doc, meta)
    if blocked:
        return blocked
    log("INFO", "Tải tệp chứng từ", doc_id=doc_id, version=version, actor=g.user["email"])
    record_file_access("download", doc, meta)
    try:
        url = svc().storage.signed_url(meta["object_name"], meta["filename"])
    except Exception as exc:  # thiếu quyền ký: vẫn phục vụ tệp qua ứng dụng
        log("WARNING", "Không tạo được URL ký, gửi tệp qua ứng dụng", error=str(exc))
        url = None
    if url:
        return redirect(url)
    data = svc().storage.read(meta["object_name"])
    return send_file(io.BytesIO(data), mimetype=meta["content_type"], as_attachment=True,
                     download_name=meta["filename"])


def scan_state(meta: dict) -> str | None:
    """Kết quả quét mã độc của một phiên bản; None nếu không kiểm tra được (đã ghi log)."""
    try:
        return svc().storage.scan_status(meta["object_name"])
    except Exception as exc:
        log("ERROR", "Không đọc được kết quả quét virus", object_name=meta["object_name"], error=str(exc))
        return None


def scan_gate(doc: dict, meta: dict):
    """Trả về phản hồi chặn nếu tệp chưa được quét sạch, ngược lại None.

    Lỗi khi hỏi kết quả quét cũng chặn: không cho xem tệp chưa kiểm chứng.
    """
    state = scan_state(meta)
    if state == scan.CLEAN:
        return None
    if state is None:
        return Response("Không kiểm tra được kết quả quét virus. Hãy thử lại sau.", 502, mimetype="text/plain")
    log("WARNING", "Chặn tệp chưa được quét sạch", doc_id=doc["id"], version=meta["version"],
        state=state, actor=g.user["email"])
    return Response(scan.MESSAGES[state], scan.HTTP_STATUS[state], mimetype="text/plain")


def record_file_access(action: str, doc: dict, meta: dict) -> None:
    """Ghi kiểm toán lượt xem trước hoặc tải xuống. Lỗi ghi chỉ được log để không chặn người dùng đọc chứng từ.

    Xem trước gộp các lượt cùng người, cùng phiên bản trong PREVIEW_AUDIT_WINDOW vì trình xem tải lại
    tệp nhiều lần; mỗi lượt tải xuống là một hành động chủ ý nên luôn ghi.
    """
    try:
        now = utcnow()
        entry = wf.file_access_audit(action, doc, g.user, meta, to_iso(now))
        if action == "preview":
            since = to_iso(now - PREVIEW_AUDIT_WINDOW)
            if any(h["action"] == "preview" and h["actor"] == g.user["email"]
                   and h["comment"] == entry["comment"] and h["at"] >= since
                   for h in svc().repo.list_audit(doc["id"])):
                return
        svc().repo.add_audit(entry)
    except Exception as exc:
        log("ERROR", "Không ghi được nhật ký truy cập tệp", action=action, doc_id=doc["id"], error=str(exc))


def preview_headers(response, sandboxed_html: bool = False):
    """Tệp xem trước không được lưu đệm, không đoán kiểu nội dung và chỉ nhúng được trong ứng dụng."""
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Cache-Control"] = "private, no-store"
    if sandboxed_html:
        # Trang chuyển đổi: không script, không tài nguyên ngoài; chỉ style nội tuyến và ảnh nhúng
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox; frame-ancestors 'self'")
    else:
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'self'"
    return response


@bp.get("/documents/<doc_id>/file/<int:version>/preview")
@auth.login_required
def preview(doc_id, version):
    """Nội dung xem trước của một phiên bản tệp.

    PDF và ảnh được trả nguyên bản (trình xem phía trình duyệt dựng lại); DOCX và XLSX được chuyển
    thành trang HTML đã lọc, chạy trong khung `sandbox`. Tệp gốc không bị thay đổi.
    Quyền xem được kiểm tra theo chứng từ, rồi phiên bản chỉ được tìm trong chính chứng từ đó,
    nên đổi id hoặc số phiên bản trên URL không đọc được tệp của chứng từ khác.
    """
    doc = get_viewable_document(doc_id)
    meta = next((v for v in doc["versions"] if v["version"] == version), None)
    kind = previews.kind_for(meta["content_type"]) if meta else None
    if meta is None or kind is None:
        abort(404)
    blocked = scan_gate(doc, meta)
    if blocked:
        return blocked
    try:
        data = svc().storage.read(meta["object_name"])
    except Exception as exc:
        log("ERROR", "Không đọc được tệp xem trước", doc_id=doc_id, version=version, error=str(exc))
        return Response("Không đọc được tệp từ kho lưu trữ.", 502, mimetype="text/plain")
    record_file_access("preview", doc, meta)
    log("INFO", "Xem trước tệp chứng từ", doc_id=doc_id, version=version, kind=kind,
        actor=g.user["email"])
    if kind in ("pdf", "image"):
        response = send_file(io.BytesIO(data), mimetype=meta["content_type"], as_attachment=False,
                             download_name=meta["filename"])
        return preview_headers(response)
    status = 200
    try:
        page = previews.render_html(kind, data)
    except previews.PreviewError as exc:
        page, status = previews.error_page(str(exc)), 422
    except Exception as exc:  # thư viện đọc tệp ném lỗi bất ngờ: coi là tệp không đọc được
        log("ERROR", "Chuyển đổi xem trước thất bại", doc_id=doc_id, version=version, error=str(exc))
        page, status = previews.error_page("Không đọc được nội dung tệp này."), 422
    response = Response(page, status=status, mimetype="text/html")
    return preview_headers(response, sandboxed_html=True)


# --------------------------------------------------------------------------- thông báo
@bp.get("/notifications")
@auth.login_required
def notifications():
    items = svc().repo.list_notifications(g.user["email"])
    svc().repo.mark_notifications_read(g.user["email"])
    return render_template("notifications.html", items=items)


# --------------------------------------------------------------------------- quản trị
@bp.get("/admin/audit")
@auth.roles_required("admin", "accountant")
def audit_log():
    """Lọc theo loại thao tác ở tầng dữ liệu để lượt xem/tải không đẩy thao tác xử lý ra khỏi 200 dòng."""
    selected = request.args.get("action", "")
    if selected == "process":
        actions = wf.PROCESS_ACTIONS
    elif selected in wf.ACTION_LABELS:
        actions = (selected,)
    else:
        selected, actions = "", None
    return render_template("audit.html", rows=svc().repo.list_audit(actions=actions), selected=selected)


def _report_year(years: list[int], today: date) -> int:
    try:
        year = int(request.args.get("year", today.year))
    except ValueError:
        return today.year
    return year if year in years else today.year


@bp.get("/reports")
@auth.roles_required("admin", "accountant")
def report():
    """Báo cáo theo bộ phận và theo tháng của một năm (admin và kế toán trưởng xem mọi chứng từ)."""
    docs = svc().repo.list_documents()
    today = utcnow().astimezone(VN_TZ).date()
    years = reports.available_years(docs, today)
    year = _report_year(years, today)
    return render_template("reports.html", summary=reports.summarize(docs, year), years=years)


def report_table() -> tuple[int, list[str], list[list]]:
    """Năm đang xem cùng bảng xuất của báo cáo, dùng chung cho Excel và CSV."""
    docs = svc().repo.list_documents()
    today = utcnow().astimezone(VN_TZ).date()
    year = _report_year(reports.available_years(docs, today), today)
    summary = reports.summarize(docs, year)
    statuses = list(wf.STATUS_LABELS)
    headers = (["Nhóm", "Bộ phận / Tháng", "Số chứng từ", "Tổng tiền (đồng)", "Tiền đã duyệt (đồng)"]
               + [f"Số {wf.STATUS_LABELS[s].lower()}" for s in statuses])

    def line(group, label, row):
        return ([group, label, row["count"], row["amount"], row["approved_amount"]]
                + [row["by_status"][s] for s in statuses])

    rows = ([line("Bộ phận", r["department"], r) for r in summary["departments"]]
            + [line("Tháng", m["label"], m) for m in summary["months"]]
            + [line("Tổng", f"Năm {year}", summary["total"])])
    return year, headers, rows


@bp.get("/reports/export.xlsx")
@auth.roles_required("admin", "accountant")
def export_report():
    year, headers, rows = report_table()
    statuses = list(wf.STATUS_LABELS)
    data = build_xlsx(headers, rows, sheet_name=f"Báo cáo {year}",
                      widths=[10, 24, 12, 18, 18] + [16] * len(statuses))
    log("INFO", "Xuất báo cáo ra Excel", year=year, actor=g.user["email"])
    return send_file(io.BytesIO(data), as_attachment=True, download_name=f"bao-cao-{year}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.get("/reports/export.csv")
@auth.roles_required("admin", "accountant")
def export_report_csv():
    year, headers, rows = report_table()
    log("INFO", "Xuất báo cáo ra CSV", year=year, actor=g.user["email"])
    return csv_response(headers, rows, f"bao-cao-{year}.csv")


@bp.route("/account", methods=["GET", "POST"])
@auth.login_required
def account():
    """Cài đặt cá nhân: bật/tắt email thông báo. Thông báo trong ứng dụng (chuông) luôn có.

    Email đặt lại mật khẩu là yêu cầu của chính người dùng nên không bị tắt bởi lựa chọn này.
    """
    if svc().mailer is None:
        abort(404)  # hệ thống không gửi email thì không có gì để cài đặt
    if request.method == "POST":
        enabled = request.form.get("email_notifications") == "on"
        svc().repo.upsert_user({**g.user, "email_notifications": enabled})
        log("INFO", "Đổi cài đặt email thông báo", email=g.user["email"], enabled=enabled)
        flash("Đã bật email thông báo." if enabled else "Đã tắt email thông báo. Thông báo trong ứng dụng vẫn hiện như cũ.",
              "success")
        return redirect(url_for("main.account"))
    return render_template("account.html", email_notifications=worker.wants_email(g.user))


@bp.route("/account/password", methods=["GET", "POST"])
@auth.login_required
def change_password():
    """Người dùng tự đổi mật khẩu (chỉ ở chế độ đăng nhập bằng mật khẩu)."""
    if current_app.config["AUTH_MODE"] != "password":
        abort(404)
    if request.method == "POST":
        limits = current_app.extensions["throttles"]
        key = g.user["email"]
        # Dùng chung bộ đếm với trang đăng nhập: phiên bị lộ cũng không dò được mật khẩu cũ
        if limits["login_email"].blocked(key):
            flash("Bạn đã nhập sai quá nhiều lần. Hãy thử lại sau.", "error")
            return render_template("account_password.html", min_length=auth.MIN_PASSWORD_LENGTH), 429
        current = request.form.get("current", "")
        new = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        error = None
        if not auth.verify_password(g.user, current):
            limits["login_email"].hit(key)
            error = "Mật khẩu hiện tại không đúng."
        elif len(new) < auth.MIN_PASSWORD_LENGTH:
            error = f"Mật khẩu mới cần tối thiểu {auth.MIN_PASSWORD_LENGTH} ký tự."
        elif len(new) > auth.MAX_PASSWORD_LENGTH:
            error = f"Mật khẩu mới tối đa {auth.MAX_PASSWORD_LENGTH} ký tự."
        elif new != confirm:
            error = "Mật khẩu nhập lại không khớp."
        elif new == current:
            error = "Mật khẩu mới phải khác mật khẩu hiện tại."
        if error:
            flash(error, "error")
        else:
            svc().repo.upsert_user({**g.user, "password_hash": auth.hash_password(new)})
            limits["login_email"].reset(key)
            log("NOTICE", "Đổi mật khẩu", email=key)
            flash("Đã đổi mật khẩu.", "success")
            return redirect(url_for("main.dashboard"))
    return render_template("account_password.html", min_length=auth.MIN_PASSWORD_LENGTH)


@bp.route("/admin/users", methods=["GET", "POST"])
@auth.roles_required("admin")
def users():
    repo = svc().repo
    # Chế độ demo cũng cho đăng ký tự do nên cần danh sách chờ duyệt và quản lý trạng thái tài khoản
    password_mode = current_app.config["AUTH_MODE"] in ("password", "demo")
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        name = request.form.get("name", "").strip()[:80]
        role = request.form.get("role")
        department = request.form.get("department")
        action = request.form.get("action", "save")
        existing = repo.get_user(email)
        if action in ("approve", "reject", "lock", "unlock") and not password_mode:
            abort(400)
        if action == "unlink":
            # Dùng khi nhân viên bị tạo lại tài khoản Microsoft (oid mới) hoặc đổi người giữ email;
            # lần đăng nhập kế tiếp sẽ gắn lại theo UPN. Chỉ có ý nghĩa ở chế độ Entra.
            if current_app.config["AUTH_MODE"] != "entra" or existing is None:
                abort(400)
            repo.upsert_user({**existing, "oid": None})
            log("NOTICE", "Gỡ liên kết tài khoản Microsoft", target=email, actor=g.user["email"])
            flash(f"Đã gỡ liên kết tài khoản Microsoft của {email}. Lần đăng nhập sau sẽ gắn lại theo email.", "success")
            return redirect(url_for("main.users"))
        if action in ("reject", "lock"):
            if existing is None or email == g.user["email"]:
                flash("Không thể khóa tài khoản này.", "error")
            else:
                repo.upsert_user({**existing, "status": auth.REJECTED})
                log("NOTICE", "Khóa/từ chối tài khoản", target=email, actor=g.user["email"])
                flash(f"Đã khóa tài khoản {email}.", "success")
            return redirect(url_for("main.users"))
        # Ở chế độ mật khẩu, quản trị viên đặt mật khẩu tạm khi thêm người dùng hoặc đặt lại khi
        # người dùng quên; người dùng nên tự đổi ở trang Đổi mật khẩu sau khi đăng nhập.
        new_password = request.form.get("password", "") if password_mode and action == "save" else ""
        password_error = None
        if new_password and not (auth.MIN_PASSWORD_LENGTH <= len(new_password) <= auth.MAX_PASSWORD_LENGTH):
            password_error = (f"Mật khẩu tạm cần từ {auth.MIN_PASSWORD_LENGTH} đến "
                              f"{auth.MAX_PASSWORD_LENGTH} ký tự.")
        elif password_mode and action == "save" and existing is None and not new_password:
            password_error = "Cần đặt mật khẩu tạm để người dùng mới đăng nhập được."
        if "@" not in email or role not in wf.ROLES or department not in wf.DEPARTMENTS:
            flash("Thông tin người dùng không hợp lệ.", "error")
        elif email == g.user["email"] and role != "admin":
            flash("Không thể tự hạ quyền quản trị của chính mình.", "error")
        elif password_error:
            flash(password_error, "error")
        else:
            # Giữ lại các trường khác (mật khẩu, trạng thái...) khi cập nhật vai trò
            user = {**(existing or {}), "email": email, "role": role, "department": department,
                    "name": name or (existing or {}).get("name") or email.split("@")[0]}
            if new_password:
                user["password_hash"] = auth.hash_password(new_password)
                if existing is None:  # quản trị viên tự thêm nên coi như đã duyệt
                    user["status"] = auth.ACTIVE
                    user["approved_by"] = g.user["email"]
                    user["approved_at"] = now_iso()
                log("NOTICE", "Quản trị viên đặt mật khẩu", target=email, actor=g.user["email"])
            if action in ("approve", "unlock"):
                if existing is None:
                    abort(400)
                user["status"] = auth.ACTIVE
                user["approved_by"] = g.user["email"]
                user["approved_at"] = now_iso()
            repo.upsert_user(user)
            log("NOTICE", "Cập nhật người dùng", target=email, role=role, action=action,
                actor=g.user["email"])
            if action == "approve":
                flash(f"Đã duyệt {email} với vai trò {wf.ROLES[role]}.", "success")
            else:
                flash(f"Đã lưu người dùng {email}.", "success")
        return redirect(url_for("main.users"))
    all_users = repo.list_users()
    pending = [u for u in all_users if u.get("status") == auth.PENDING]
    others = [u for u in all_users if u.get("status") != auth.PENDING]
    return render_template("users.html", users=others, pending=pending,
                           password_mode=password_mode, entra_mode=current_app.config["AUTH_MODE"] == "entra",
                           ACCOUNT_STATUS=auth.STATUS_LABELS)


# --------------------------------------------------------------------------- hạ tầng
@bp.get("/healthz")
def healthz():
    return {"status": "ok"}


@bp.post("/internal/pubsub")
def pubsub_push():
    """Nhận tin đẩy từ Pub/Sub (chỉ bật trên dịch vụ worker).

    Dịch vụ worker được triển khai với --no-allow-unauthenticated, nên Cloud Run đã kiểm tra
    OIDC token của Pub/Sub trước khi request tới đây.
    Trả về 2xx nghĩa là xác nhận (ack); mã khác khiến Pub/Sub giao lại tin.
    """
    if not current_app.config["ENABLE_WORKER"]:
        abort(404)
    envelope = request.get_json(silent=True) or {}
    message = envelope.get("message") or {}
    try:
        event = json.loads(base64.b64decode(message.get("data", "")).decode("utf-8"))
        required = ("id", "type", "doc_id", "code", "title", "status", "submitter", "department")
        if not all(key in event for key in required):
            raise ValueError("thiếu trường bắt buộc")
    except Exception as exc:
        # Tin hỏng thì giao lại bao nhiêu lần cũng hỏng: ghi log rồi xác nhận để bỏ qua
        log("ERROR", "Bỏ qua tin Pub/Sub không hợp lệ", error=str(exc),
            message_id=message.get("messageId"))
        return "", 204
    count = worker.handle_event(svc().repo, event)
    log("INFO", "Đã xử lý sự kiện", event_type=event["type"], doc_id=event["doc_id"],
        notifications=count, message_id=message.get("messageId"))
    return "", 204
