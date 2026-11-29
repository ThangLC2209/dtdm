"""Tạo tài khoản demo có mật khẩu giả, dễ nhớ để thử chế độ AUTH_MODE=password trên máy cá nhân.

    python scripts/seed_demo_accounts.py

CHỈ DÙNG ĐỂ TRÌNH DIỄN. Mật khẩu bên dưới công khai trong repo nên ai cũng biết:
script từ chối chạy khi BACKEND khác `local`, tuyệt đối không dùng trên Azure hay dữ liệu thật.
Chạy lại nhiều lần không sao: tài khoản đã có sẽ được đặt lại đúng mật khẩu demo.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import auth  # noqa: E402
from app.services import DEMO_USERS  # noqa: E402

# Mật khẩu giả để demo (tối thiểu 8 ký tự theo quy định của hệ thống)
DEMO_PASSWORDS = {
    "an.nguyen@example.com": "An@12345",
    "binh.tran@example.com": "Binh@123",
    "cuong.le@example.com": "Cuong@123",
    "dung.pham@example.com": "Dung@123",
    "hoa.vu@example.com": "Hoa@1234",
    "admin@example.com": "Admin@123",
}


def seed_accounts(repo) -> list[tuple[str, str, str]]:
    """Tạo hoặc đặt lại tài khoản demo ở trạng thái hoạt động. Trả về (email, vai trò, mật khẩu)."""
    created = []
    for email, name, role, department in DEMO_USERS:
        password = DEMO_PASSWORDS[email]
        user = repo.get_user(email) or {"email": email, "name": name, "role": role, "department": department}
        user.update({"password_hash": auth.hash_password(password), "status": auth.ACTIVE})
        repo.upsert_user(user)
        created.append((email, role, password))
    return created


def main() -> None:
    from app.config import load_config
    from app.services import build_services

    config = load_config()
    if config["BACKEND"] != "local":
        sys.exit("Từ chối chạy: tài khoản demo chỉ dành cho BACKEND=local (mật khẩu công khai trong repo).")
    repo = build_services(config).repo
    print(f"Tài khoản demo trong {os.path.abspath(config['DATA_DIR'])}:")
    for email, role, password in seed_accounts(repo):
        print(f"  {email:<26} {role:<11} {password}")
    print("Chạy ứng dụng với AUTH_MODE=password để đăng nhập bằng các tài khoản này.")


if __name__ == "__main__":
    main()
