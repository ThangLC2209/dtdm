"""Chuyển Azure SQL từ lược đồ JSON cũ (cột payload) sang lược đồ chuẩn hóa.

    $env:AZURE_SQL_URL = "<SQLAlchemy URL>"
    python scripts/migrate_sql_schema.py

Chạy một lần, sau khi đã sao lưu database. Xem docs/DATABASE.md.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.backends.azure import migrate_legacy_schema  # noqa: E402


def main() -> int:
    url = os.environ.get("AZURE_SQL_URL")
    if not url:
        print("Thiếu biến môi trường AZURE_SQL_URL.", file=sys.stderr)
        return 2
    try:
        stats = migrate_legacy_schema(url)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print("Đã chuyển lược đồ. Số bản ghi:")
    for name, count in stats.items():
        print(f"  {name}: {count}")
    print("Bảng cũ được giữ với tiền tố legacy_; chỉ xóa sau khi đã đối chiếu.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
