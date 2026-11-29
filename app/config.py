"""Cấu hình ứng dụng, đọc từ biến môi trường (theo nguyên tắc 12-factor)."""
import os

DEFAULT_SECRET_KEY = "chi-dung-khi-chay-thu"
MIN_BOOTSTRAP_CODE_LENGTH = 16


def validate_config(config: dict) -> None:
    """Chặn khởi động với cấu hình không an toàn khi chạy trên cloud."""
    if config["BACKEND"] == "local":
        return
    errors = []
    secret = config.get("SECRET_KEY") or ""
    if secret == DEFAULT_SECRET_KEY or len(secret) < 32:
        errors.append("SECRET_KEY phải được đặt (tối thiểu 32 ký tự) khi chạy trên cloud.")
    if config["AUTH_MODE"] not in ("entra", "password", "iap"):
        errors.append("AUTH_MODE=demo không được dùng trên cloud; hãy dùng 'password' hoặc 'entra'.")
    if config["AUTH_MODE"] == "password" and not config["ADMIN_EMAILS"]:
        errors.append("AUTH_MODE=password cần ADMIN_EMAILS để tạo quản trị viên đầu tiên.")
    if config["AUTH_MODE"] == "password" and len(config.get("ADMIN_BOOTSTRAP_CODE") or "") < MIN_BOOTSTRAP_CODE_LENGTH:
        errors.append(f"AUTH_MODE=password cần ADMIN_BOOTSTRAP_CODE (tối thiểu {MIN_BOOTSTRAP_CODE_LENGTH} "
                      "ký tự) để chỉ người triển khai tạo được quản trị viên đầu tiên.")
    if errors:
        raise RuntimeError("Cấu hình không hợp lệ: " + " ".join(errors))


def load_config() -> dict:
    env = os.environ.get
    backend = env("BACKEND", "local")
    auth_mode = env("AUTH_MODE", "demo")
    return {
        "BACKEND": backend,
        "AUTH_MODE": auth_mode,
        "SECRET_KEY": env("SECRET_KEY", DEFAULT_SECRET_KEY),
        "DATA_DIR": env("DATA_DIR", "./data"),
        "GCP_PROJECT": env("GOOGLE_CLOUD_PROJECT"),
        "BUCKET": env("BUCKET"),
        "PUBSUB_TOPIC": env("PUBSUB_TOPIC", "chungtu-events"),
        "IAP_AUDIENCE": env("IAP_AUDIENCE"),
        "AZURE_SQL_URL": env("AZURE_SQL_URL"),
        "AZURE_STORAGE_ACCOUNT_URL": env("AZURE_STORAGE_ACCOUNT_URL"),
        "AZURE_STORAGE_CONTAINER": env("AZURE_STORAGE_CONTAINER", "documents"),
        "AZURE_SERVICEBUS_CONNECTION_STRING": env("AZURE_SERVICEBUS_CONNECTION_STRING"),
        "AZURE_SERVICEBUS_NAMESPACE": env("AZURE_SERVICEBUS_NAMESPACE"),
        "AZURE_SERVICEBUS_QUEUE": env("AZURE_SERVICEBUS_QUEUE", "chungtu-events"),
        "AZURE_TENANT_ID": env("AZURE_TENANT_ID"),
        "AZURE_CLIENT_ID": env("AZURE_CLIENT_ID"),
        "AZURE_CLIENT_SECRET": env("AZURE_CLIENT_SECRET"),
        "AZURE_REDIRECT_URI": env("AZURE_REDIRECT_URI"),
        "AZURE_AUTHORITY": env("AZURE_AUTHORITY"),
        "AZURE_POST_LOGOUT_REDIRECT_URI": env("AZURE_POST_LOGOUT_REDIRECT_URI", "/login"),
        "ADMIN_EMAILS": [e.strip().lower() for e in env("ADMIN_EMAILS", "").split(",") if e.strip()],
        # Mã bí mật đi kèm khi đăng ký email quản trị (chế độ password); lấy từ Key Vault
        "ADMIN_BOOTSTRAP_CODE": env("ADMIN_BOOTSTRAP_CODE", ""),
        # Tin X-Forwarded-* của ingress (1 tầng proxy) để lấy đúng IP và giao thức thật
        "TRUST_PROXY": env("TRUST_PROXY", "1" if backend in ("azure", "gcp") else "0") == "1",
        "LEVEL2_THRESHOLD": int(env("LEVEL2_THRESHOLD", "20000000")),
        # Chứng từ chờ duyệt lâu hơn số ngày này được đánh dấu quá hạn trên trang tổng quan
        "OVERDUE_DAYS": int(env("OVERDUE_DAYS", "3")),
        "MAX_CONTENT_LENGTH": 10 * 1024 * 1024,
        "ENABLE_WORKER": env("ENABLE_WORKER", "0") == "1",
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "SESSION_COOKIE_SECURE": backend in ("azure", "gcp") or env("COOKIE_SECURE", "0") == "1",
    }
