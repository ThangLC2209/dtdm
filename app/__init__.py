"""Ứng dụng tiếp nhận, lưu trữ và phê duyệt chứng từ."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

from .accounting import amount_in_words
from .config import load_config, validate_config
from .routes import bp
from .services import build_services
from .throttle import make_throttle

VN_TZ = timezone(timedelta(hours=7))


def format_money(value) -> str:
    return f"{int(value):,}".replace(",", ".") + " ₫"


def format_time(iso: str) -> str:
    """Chuỗi ISO (UTC) -> giờ Việt Nam, dạng dd/mm/yyyy HH:MM."""
    moment = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(VN_TZ)
    return moment.strftime("%d/%m/%Y %H:%M")


def format_size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / 1024 / 1024:.1f} MB".replace(".", ",")
    return f"{max(1, round(size / 1024))} KB"


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.update(load_config())
    if overrides:
        app.config.update(overrides)
    validate_config(app.config)
    if app.config["TRUST_PROXY"]:
        # Sau ingress của Container Apps: lấy IP máy khách và giao thức https từ X-Forwarded-*
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.extensions["svc"] = build_services(app.config)
    # Giới hạn thử sai theo cửa sổ trượt; dùng chung giữa các replica khi repository là SQL (xem app/throttle.py)
    repo = app.extensions["svc"].repo
    app.extensions["throttles"] = {
        "login_email": make_throttle(repo, "login_email", 10, 15 * 60),
        "login_ip": make_throttle(repo, "login_ip", 30, 15 * 60),
        "register_ip": make_throttle(repo, "register_ip", 10, 60 * 60),
        "forgot_ip": make_throttle(repo, "forgot_ip", 10, 60 * 60),
        "forgot_email": make_throttle(repo, "forgot_email", 3, 60 * 60),
    }
    app.jinja_env.filters.update(money=format_money, vntime=format_time, filesize=format_size,
                                 money_words=amount_in_words)
    app.register_blueprint(bp)
    return app
