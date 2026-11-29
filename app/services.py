"""Khởi tạo các thành phần hạ tầng theo cấu hình."""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone

from . import worker

DEMO_USERS = [
    ("an.nguyen@example.com", "Nguyễn Văn An", "employee", "Kinh doanh"),
    ("binh.tran@example.com", "Trần Thị Bình", "employee", "Kỹ thuật"),
    ("cuong.le@example.com", "Lê Minh Cường", "manager", "Kinh doanh"),
    ("dung.pham@example.com", "Phạm Thị Dung", "manager", "Kỹ thuật"),
    ("hoa.vu@example.com", "Vũ Thị Hoa", "accountant", "Tài chính - Kế toán"),
    ("admin@example.com", "Quản trị viên", "admin", "Hành chính - Nhân sự"),
    # Mỗi bộ phận đều có trưởng bộ phận để chứng từ của bộ phận nào cũng có người duyệt cấp 1
    ("lan.do@example.com", "Đỗ Thị Lan", "manager", "Tài chính - Kế toán"),
    ("khoa.ngo@example.com", "Ngô Văn Khoa", "manager", "Hành chính - Nhân sự"),
]

# Mật khẩu GIẢ của tài khoản demo, công khai trong repo nên chỉ dùng cho AUTH_MODE=demo trên máy cá nhân
# (cấu hình cloud không cho chạy chế độ demo). Tối thiểu 8 ký tự để dùng được cả ở chế độ password.
DEMO_PASSWORDS = {
    "an.nguyen@example.com": "An@12345",
    "binh.tran@example.com": "Binh@123",
    "cuong.le@example.com": "Cuong@123",
    "dung.pham@example.com": "Dung@123",
    "hoa.vu@example.com": "Hoa@1234",
    "admin@example.com": "Admin@123",
    "lan.do@example.com": "Lan@1234",
    "khoa.ngo@example.com": "Khoa@123",
}


def to_iso(moment: datetime) -> str:
    """datetime có múi giờ -> chuỗi ISO UTC cố định độ rộng (so sánh chuỗi cho đúng thứ tự thời gian)."""
    return moment.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def now_iso() -> str:
    return to_iso(datetime.now(timezone.utc))


def log(severity: str, message: str, **fields) -> None:
    print(json.dumps({"severity": severity, "message": message, **fields}, ensure_ascii=False),
          file=sys.stdout, flush=True)


@dataclass
class Services:
    repo: object
    storage: object
    publisher: object
    mailer: object = None  # None: không gửi email (xem app/mailer.py)


def build_services(config: dict) -> Services:
    from .mailer import build_mailer  # import trễ: mailer.py dùng log() của module này
    backend = config["BACKEND"]
    services = Services(repo=None, storage=None, publisher=None, mailer=build_mailer(config))
    if backend == "azure":
        from .backends.azure import AzureBlobStorage, AzureSQLRepo, AzureServiceBusPublisher
        repo = AzureSQLRepo(config["AZURE_SQL_URL"])
        storage = AzureBlobStorage(config["AZURE_STORAGE_ACCOUNT_URL"], config["AZURE_STORAGE_CONTAINER"],
                                    config["MALWARE_SCAN"])
        publisher = AzureServiceBusPublisher(config["AZURE_SERVICEBUS_CONNECTION_STRING"],
                                             config["AZURE_SERVICEBUS_NAMESPACE"],
                                             config["AZURE_SERVICEBUS_QUEUE"])
        # Hàng đợi chỉ chuyển sự kiện; worker riêng (app/servicebus_worker.py) tạo thông báo
    elif backend == "gcp":
        from .backends import gcp
        repo = gcp.FirestoreRepo(config.get("GCP_PROJECT"))
        storage = gcp.GcsStorage(config["BUCKET"])
        publisher = gcp.PubSubPublisher(config.get("GCP_PROJECT"), config["PUBSUB_TOPIC"])
    else:
        from .backends import local
        if config.get("LOCAL_SQL_URL"):
            # Cùng repository SQL như trên Azure, chạy với CSDL trên máy (MySQL, SQLite...)
            from .backends.azure import AzureSQLRepo
            repo = AzureSQLRepo(config["LOCAL_SQL_URL"])
        else:
            repo = local.LocalRepo(config["DATA_DIR"])
        storage = local.LocalStorage(config["DATA_DIR"])
        # Đọc services.mailer lúc gọi (không chụp sẵn) để test có thể thay bộ gửi email
        publisher = local.LocalPublisher(
            lambda event: worker.handle_event(repo, event, services.mailer, config["PUBLIC_BASE_URL"]))

    if config["AUTH_MODE"] == "demo" and not config["ENABLE_WORKER"] and not repo.list_users():
        for email, name, role, department in DEMO_USERS:
            repo.upsert_user({"email": email, "name": name, "role": role,
                              "department": department})
        log("INFO", "Đã tạo dữ liệu người dùng mẫu cho chế độ demo", count=len(DEMO_USERS))
    services.repo, services.storage, services.publisher = repo, storage, publisher
    return services
