"""Ứng dụng tiếp nhận, lưu trữ và phê duyệt chứng từ."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

from .accounting import amount_in_words
from .config import load_config, validate_config
from .routes import bp
from .services import build_services
from .throttle import Throttle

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
    # Giới hạn thử sai theo cửa sổ trượt (xem app/throttle.py)
    app.extensions["throttles"] = {
        "login_email": Throttle(limit=10, window_seconds=15 * 60),
        "login_ip": Throttle(limit=30, window_seconds=15 * 60),
        "register_ip": Throttle(limit=10, window_seconds=60 * 60),
        "forgot_ip": Throttle(limit=10, window_seconds=60 * 60),
        "forgot_email": Throttle(limit=3, window_seconds=60 * 60),
    }
    app.extensions["svc"] = build_services(app.config)
    app.jinja_env.filters.update(money=format_money, vntime=format_time, filesize=format_size,
                                 money_words=amount_in_words)
    app.register_blueprint(bp)
    return app
