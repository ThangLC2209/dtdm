"""Backend Azure: SQL, Blob Storage và Service Bus.

Lược đồ SQL được chuẩn hóa (xem docs/DATABASE.md). Repository vẫn nhận và trả về dict
giống hệt backend local/GCP, nên routes, workflow và worker không phải thay đổi.
"""
from __future__ import annotations

import json
import random
import struct
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from sqlalchemy import (BigInteger, Boolean, CheckConstraint, Column, Date, DateTime, Float, ForeignKey, Index,
                        Integer, MetaData, String, Table, Unicode, create_engine, event, func, inspect,
                        select, text, update)
from sqlalchemy.dialects import mssql, mysql

from .. import scan
from .. import workflow as wf

VN_TZ = timezone(timedelta(hours=7))

# Trạng thái tài khoản, trùng với hằng số trong app/auth.py (không import để tránh phụ thuộc Flask)
USER_STATUSES = ("pending", "active", "rejected")

metadata = MetaData()

# DATETIME2(3) trên Azure SQL (chính xác tới mili giây, như chuỗi ISO ứng dụng dùng).
# MySQL mặc định DATETIME bỏ phần mili giây nên phải ghi rõ fsp=3 (chạy local với LOCAL_SQL_URL).
Timestamp = (DateTime().with_variant(mssql.DATETIME2(3), "mssql")
             .with_variant(mysql.DATETIME(fsp=3), "mysql", "mariadb"))


def _in(column: str, values) -> str:
    """Biểu thức CHECK dạng `column IN ('a', 'b')` từ danh sách giá trị cố định trong code."""
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


# Dùng Unicode (NVARCHAR) cho chuỗi tiếng Việt: VARCHAR sẽ làm mất dấu
departments = Table(
    "departments", metadata,
    Column("name", Unicode(100), primary_key=True),
)

users = Table(
    "users", metadata,
    Column("email", Unicode(320), primary_key=True),
    Column("name", Unicode(80), nullable=False),
    Column("role", String(20), nullable=False),
    Column("department", Unicode(100), ForeignKey("departments.name"), nullable=False),
    Column("status", String(20)),  # NULL: tài khoản demo/Entra, coi như đang hoạt động
    Column("password_hash", String(512)),
    # Object ID của tài khoản Microsoft Entra (GUID, bất biến); NULL khi chưa đăng nhập bằng Entra
    Column("oid", String(36)),
    # NULL hoặc True: nhận email thông báo; False: người dùng đã tắt (thông báo trong ứng dụng vẫn có)
    Column("email_notifications", Boolean),
    Column("registered_at", Timestamp),
    Column("approved_by", Unicode(320), ForeignKey("users.email")),
    Column("approved_at", Timestamp),
    CheckConstraint(_in("role", wf.ROLES), name="ck_users_role"),
    CheckConstraint(f"status IS NULL OR {_in('status', USER_STATUSES)}", name="ck_users_status"),
)

# Mỗi oid chỉ gắn với một hồ sơ. SQL Server coi các NULL là trùng nhau trong chỉ mục duy nhất,
# nên giới hạn ở dòng có oid (mssql_where); MySQL và SQLite cho phép nhiều NULL.
ux_users_oid = Index("ux_users_oid", users.c.oid, unique=True, mssql_where=users.c.oid.isnot(None))

documents = Table(
    "documents", metadata,
    Column("id", String(64), primary_key=True),
    Column("code", String(30), nullable=False, unique=True),
    Column("title", Unicode(150), nullable=False),
    Column("type", String(30), nullable=False),
    Column("amount", BigInteger, nullable=False),
    Column("description", Unicode(1000), nullable=False, default=""),
    Column("department", Unicode(100), ForeignKey("departments.name"), nullable=False),
    Column("submitter_email", Unicode(320), ForeignKey("users.email"), nullable=False),
    Column("status", String(20), nullable=False),
    Column("created_at", Timestamp, nullable=False),
    Column("updated_at", Timestamp, nullable=False),
    # Thông tin kế toán (app/accounting.py). Cho phép NULL: chứng từ tạo trước khi có các cột này
    Column("doc_date", Date().with_variant(mssql.DATE(), "mssql")),  # mặc định SQL Server sinh DATETIME
    Column("partner_name", Unicode(200)),
    Column("partner_tax_code", String(14)),
    Column("invoice_symbol", String(10)),
    Column("invoice_number", String(8)),
    Column("amount_before_tax", BigInteger),
    Column("vat_rate", Integer),
    Column("vat_amount", BigInteger),
    CheckConstraint(_in("type", wf.DOC_TYPES), name="ck_documents_type"),
    CheckConstraint(_in("status", wf.STATUS_LABELS), name="ck_documents_status"),
    CheckConstraint("amount >= 0", name="ck_documents_amount"),
    Index("ix_documents_status", "status"),
    Index("ix_documents_department", "department"),
    Index("ix_documents_submitter", "submitter_email"),
    Index("ix_documents_created_at", "created_at"),
    Index("ix_documents_invoice", "partner_tax_code", "invoice_number"),  # tra hóa đơn trùng
)

# Các cột thêm sau khi bảng documents đã có dữ liệu; upgrade_document_columns bổ sung khi khởi động
ACCOUNTING_COLUMNS = ("doc_date", "partner_name", "partner_tax_code", "invoice_symbol", "invoice_number",
                      "amount_before_tax", "vat_rate", "vat_amount")
documents_invoice_index = next(index for index in documents.indexes if index.name == "ix_documents_invoice")

document_versions = Table(
    "document_versions", metadata,
    Column("doc_id", String(64), ForeignKey("documents.id"), primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("object_name", Unicode(500), nullable=False),
    Column("filename", Unicode(255), nullable=False),
    Column("content_type", String(150), nullable=False),
    Column("size", BigInteger, nullable=False),
    Column("sha256", String(64), nullable=False),
    Column("uploaded_at", Timestamp, nullable=False),
    Column("uploaded_by", Unicode(320), ForeignKey("users.email"), nullable=False),
    CheckConstraint("version >= 1", name="ck_versions_version"),
)

approvals = Table(
    "approvals", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("doc_id", String(64), ForeignKey("documents.id"), nullable=False),
    Column("level", Integer, nullable=False),
    Column("decision", String(10), nullable=False),
    Column("by_email", Unicode(320), ForeignKey("users.email"), nullable=False),
    Column("at", Timestamp, nullable=False),
    Column("comment", Unicode(500), nullable=False, default=""),
    CheckConstraint("level IN (1, 2)", name="ck_approvals_level"),
    CheckConstraint(_in("decision", ("approve", "reject")), name="ck_approvals_decision"),
    Index("ix_approvals_doc", "doc_id"),
)

audit_log = Table(
    "audit_log", metadata,
    Column("id", String(64), primary_key=True),
    Column("doc_id", String(64), ForeignKey("documents.id"), nullable=False),
    Column("at", Timestamp, nullable=False),
    Column("actor_email", Unicode(320), ForeignKey("users.email"), nullable=False),
    # Tên và vai trò lưu theo thời điểm thao tác: nhật ký phải giữ đúng lịch sử
    Column("actor_name", Unicode(80), nullable=False),
    Column("actor_role", String(20), nullable=False),
    Column("action", String(20), nullable=False),
    Column("from_status", String(20)),
    Column("to_status", String(20), nullable=False),
    Column("comment", Unicode(1000), nullable=False, default=""),
    CheckConstraint(_in("action", wf.ACTION_LABELS), name="ck_audit_action"),
    Index("ix_audit_doc_at", "doc_id", "at"),
    Index("ix_audit_at", "at"),
)

notifications = Table(
    "notifications", metadata,
    Column("id", Unicode(400), primary_key=True),
    Column("recipient", Unicode(320), ForeignKey("users.email"), nullable=False),
    Column("doc_id", String(64), ForeignKey("documents.id"), nullable=True),  # trống: thông báo không gắn chứng từ
    Column("message", Unicode(1000), nullable=False),
    Column("at", Timestamp, nullable=False),
    Column("is_read", Boolean, nullable=False, default=False),
    Index("ix_notifications_recipient_at", "recipient", "at"),
)

# Bộ đếm chống dò mật khẩu dùng chung giữa mọi tiến trình/replica (xem app/throttle.py).
# `bucket` là SHA-256 của "<tên bộ đếm>:<khóa>" nên bảng không chứa email hay IP; `at` là epoch giây.
throttle_hits = Table(
    "throttle_hits", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("bucket", String(64), nullable=False),
    Column("at", Float, nullable=False),
    Index("ix_throttle_hits_bucket_at", "bucket", "at"),
)

# Liên kết đặt lại mật khẩu: chỉ lưu băm SHA-256 của token, không lưu token
password_resets = Table(
    "password_resets", metadata,
    Column("token_hash", String(64), primary_key=True),
    Column("email", Unicode(320), ForeignKey("users.email"), nullable=False),
    Column("expires_at", Timestamp, nullable=False),
    Column("used_at", Timestamp),
    Index("ix_password_resets_email", "email"),
)

counters = Table(
    "counters", metadata,
    Column("name", String(100), primary_key=True),
    Column("value", Integer, nullable=False),
)

LEGACY_TABLES = ("users", "documents", "audit_log", "notifications")


class LegacySchemaError(RuntimeError):
    """Database còn lược đồ cũ (JSON trong cột payload), cần chạy script chuyển đổi."""


# ---------------------------------------------------------------------------- chuyển kiểu
def _to_dt(value: str | None) -> datetime | None:
    """Chuỗi ISO ('2026-11-16T03:00:00.000Z') -> datetime UTC không múi giờ để lưu DATETIME2."""
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _from_dt(value: datetime | None) -> str | None:
    """datetime UTC -> đúng định dạng chuỗi mà services.now_iso() sinh ra."""
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _payload(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False)


def _credential():
    """Managed identity cho Blob/Service Bus.

    Bỏ EnvironmentCredential vì AZURE_CLIENT_ID/AZURE_CLIENT_SECRET đã dùng cho đăng nhập Entra;
    nếu không bỏ, SDK sẽ đăng nhập bằng app registration thay vì managed identity.
    """
    import os
    from azure.identity import DefaultAzureCredential
    return DefaultAzureCredential(
        exclude_environment_credential=True,
        managed_identity_client_id=os.environ.get("AZURE_MANAGED_IDENTITY_CLIENT_ID") or None,
    )


SQL_COPT_SS_ACCESS_TOKEN = 1256  # thuộc tính ODBC nhận access token Entra


def _strip_msi(conn_str: str) -> str:
    """Bỏ Authentication/UID khỏi chuỗi ODBC: khi truyền token thì driver cấm hai khóa này."""
    keep = [part for part in conn_str.split(";")
            if part.strip() and not part.strip().lower().startswith(("authentication=", "uid="))]
    return ";".join(keep) + ";"


def _token_struct(token: str) -> bytes:
    """Định dạng ODBC yêu cầu: độ dài 4 byte little-endian rồi token UTF-16-LE."""
    raw = token.encode("utf-16-le")
    return struct.pack(f"<I{len(raw)}s", len(raw), raw)


def _use_managed_identity_token(engine) -> None:
    """Lấy token SQL bằng azure-identity thay cho Authentication=ActiveDirectoryMsi của ODBC.

    ODBC Driver chỉ hỏi token ở IMDS của máy ảo; Container Apps không có IMDS (dùng IDENTITY_ENDPOINT)
    nên kết nối treo tới "Login timeout expired". azure-identity hỗ trợ cả hai.
    """
    if engine.dialect.name != "mssql":
        return
    credential = []

    @event.listens_for(engine, "do_connect")
    def provide_token(dialect, conn_rec, cargs, cparams):
        if not cargs or "activedirectorymsi" not in str(cargs[0]).lower():
            return
        if not credential:
            credential.append(_credential())
        cargs[0] = _strip_msi(cargs[0])
        token = credential[0].get_token("https://database.windows.net/.default").token
        cparams["attrs_before"] = {SQL_COPT_SS_ACCESS_TOKEN: _token_struct(token)}


def _enable_sqlite_foreign_keys(engine) -> None:
    """SQLite (dùng trong test) mặc định bỏ qua khóa ngoại; bật lên để giống Azure SQL."""
    if engine.dialect.name != "sqlite":
        return

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def _locked(query, table, hint: str):
    """Khóa dòng đọc ra để đọc-sửa-ghi an toàn khi nhiều người thao tác cùng lúc.

    SQL Server không có `FOR UPDATE` (SQLAlchemy bỏ qua `with_for_update()` trên dialect này),
    nên phải dùng gợi ý bảng. Các dialect khác vẫn dùng `FOR UPDATE` như thường.
    """
    return query.with_for_update().with_hint(table, hint, "mssql")


def documents_lock_query(where):
    """Khóa dòng chứng từ: người thứ hai phải chờ tới khi giao dịch của người thứ nhất kết thúc."""
    return _locked(select(documents.c.id).where(where), documents, "WITH (UPDLOCK, ROWLOCK)")


def counter_lock_query(name: str):
    """Đọc bộ đếm kèm khóa dải khóa (HOLDLOCK): khóa cả khi dòng chưa tồn tại, nên hai yêu cầu
    đầu tiên trong năm không cùng chèn dòng bộ đếm hoặc cấp trùng số."""
    return _locked(select(counters.c.value).where(counters.c.name == name), counters,
                   "WITH (UPDLOCK, HOLDLOCK)")


# Ràng buộc CHECK sinh từ danh sách giá trị trong code. Khi code thêm giá trị mới (ví dụ trạng
# thái WITHDRAWN), database đã tạo từ trước vẫn giữ ràng buộc cũ và từ chối ghi, nên phải thay.
UPGRADABLE_CHECKS = {
    "ck_documents_status": ("documents", "status", tuple(wf.STATUS_LABELS)),
    "ck_audit_action": ("audit_log", "action", tuple(wf.ACTION_LABELS)),
}


def upgrade_check_constraints(conn) -> list[str]:
    """SQL Server: thay các ràng buộc CHECK còn thiếu giá trị. Trả về tên ràng buộc đã thay.

    SQLite (dùng trong test) luôn tạo bảng mới từ lược đồ hiện tại nên không cần bước này.
    """
    if conn.dialect.name != "mssql":
        return []
    changed = []
    for name, (table, column, values) in UPGRADABLE_CHECKS.items():
        definition = conn.execute(text("SELECT definition FROM sys.check_constraints WHERE name = :name"),
                                  {"name": name}).scalar_one_or_none()
        # SQL Server lưu dạng ([status]='A' OR [status]='B'): đủ mọi giá trị thì giữ nguyên
        if definition is not None and all(f"'{value}'" in definition for value in values):
            continue
        if definition is not None:
            conn.execute(text(f"ALTER TABLE {table} DROP CONSTRAINT {name}"))
        conn.execute(text(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({_in(column, values)})"))
        changed.append(name)
    return changed


def upgrade_notification_doc_id(conn) -> bool:
    """SQL Server/MySQL: cho phép notifications.doc_id để trống (thông báo đăng ký mới không có chứng từ).

    Bảng tạo từ lược đồ cũ có cột NOT NULL nên cần nới một lần; chạy lại không đổi gì. SQLite
    (test) luôn tạo bảng mới nên bỏ qua.
    """
    if conn.dialect.name not in ("mssql", "mysql"):
        return False
    nullable = conn.execute(text("SELECT IS_NULLABLE FROM INFORMATION_SCHEMA.COLUMNS "
                                 "WHERE TABLE_NAME = 'notifications' AND COLUMN_NAME = 'doc_id'")).scalar_one_or_none()
    if nullable != "NO":
        return False
    alter = ("ALTER TABLE notifications ALTER COLUMN doc_id VARCHAR(64) NULL" if conn.dialect.name == "mssql"
             else "ALTER TABLE notifications MODIFY doc_id VARCHAR(64) NULL")
    conn.execute(text(alter))
    return True


def upgrade_document_columns(conn) -> list[str]:
    """Thêm các cột kế toán còn thiếu vào bảng documents đã có. Trả về tên cột đã thêm.

    `create_all` chỉ tạo bảng mới, không thêm cột vào bảng cũ, nên database đang chạy (Azure SQL,
    MySQL, tệp SQLite) cần bước này. Cột mới cho phép NULL nên dữ liệu cũ giữ nguyên; chạy lại không đổi gì.
    """
    existing = {column["name"] for column in inspect(conn).get_columns("documents")}
    added = []
    for name in ACCOUNTING_COLUMNS:
        if name not in existing:
            column_type = documents.c[name].type.compile(dialect=conn.dialect)
            conn.execute(text(f"ALTER TABLE documents ADD {name} {column_type} NULL"))
            added.append(name)
    documents_invoice_index.create(conn, checkfirst=True)
    return added


def upgrade_users_columns(conn) -> list[str]:
    """Thêm các cột (và chỉ mục) mới của bảng users vào database tạo từ bản trước; trả về tên cột vừa thêm.

    `create_all` không thêm cột hay chỉ mục vào bảng đã có, nên cần ALTER một lần; chạy lại không đổi gì.
    - `oid`: gắn tài khoản Entra; hồ sơ cũ để trống và được gắn ở lần đăng nhập Entra đầu tiên.
    - `email_notifications`: trống nghĩa là vẫn nhận email như trước.
    """
    existing = {column["name"] for column in inspect(conn).get_columns("users")}
    flag_type = "BIT" if conn.dialect.name == "mssql" else "BOOLEAN"
    wanted = {"oid": "VARCHAR(36)", "email_notifications": flag_type}
    added = [name for name in wanted if name not in existing]
    for name in added:
        conn.execute(text(f"ALTER TABLE users ADD {name} {wanted[name]} NULL"))
    ux_users_oid.create(conn, checkfirst=True)
    return added


def has_legacy_schema(engine) -> bool:
    """Bảng `documents` có cột `payload` nghĩa là đang dùng lược đồ JSON cũ."""
    inspector = inspect(engine)
    if not inspector.has_table("documents"):
        return False
    return "payload" in {column["name"] for column in inspector.get_columns("documents")}


# ---------------------------------------------------------------------------- repository
# Hàng bộ đếm cũ hơn mức này (giây) luôn bị xóa; mọi cửa sổ giới hạn phải ngắn hơn
THROTTLE_MAX_AGE = 24 * 3600
THROTTLE_PRUNE_CHANCE = 0.01


class AzureSQLRepo:
    """Repository SQL chuẩn hóa; cập nhật chứng từ và nhật ký trong cùng transaction."""

    def __init__(self, url: str, create_schema: bool = True):
        if not url:
            raise ValueError("Cần cấu hình AZURE_SQL_URL.")
        self.engine = create_engine(url, pool_pre_ping=True, pool_recycle=1800)
        _enable_sqlite_foreign_keys(self.engine)
        _use_managed_identity_token(self.engine)
        if not create_schema:
            return
        if has_legacy_schema(self.engine):
            raise LegacySchemaError(
                "Azure SQL đang dùng lược đồ cũ (JSON trong cột payload). "
                "Hãy sao lưu database rồi chạy: python scripts/migrate_sql_schema.py")
        metadata.create_all(self.engine)
        with self.engine.begin() as conn:
            upgrade_check_constraints(conn)
            upgrade_notification_doc_id(conn)
            upgrade_document_columns(conn)
            upgrade_users_columns(conn)
            for name in wf.DEPARTMENTS:
                self._ensure_department(conn, name)

    # ---- hàm nội bộ ----
    @staticmethod
    def _ensure_department(conn, name: str) -> None:
        exists = conn.execute(select(departments.c.name).where(departments.c.name == name)).first()
        if exists is None:
            conn.execute(departments.insert().values(name=name))

    @staticmethod
    def _user_from_row(row) -> dict:
        user = {"email": row.email, "name": row.name, "role": row.role, "department": row.department}
        # Chỉ trả về trường có giá trị: auth.is_active coi tài khoản thiếu `status` là đang hoạt động
        optional = {
            "status": row.status,
            "password_hash": row.password_hash,
            "oid": row.oid,
            "email_notifications": None if row.email_notifications is None else bool(row.email_notifications),
            "registered_at": _from_dt(row.registered_at),
            "approved_by": row.approved_by,
            "approved_at": _from_dt(row.approved_at),
        }
        user.update({key: value for key, value in optional.items() if value is not None})
        return user

    @staticmethod
    def _user_values(user: dict) -> dict:
        return {
            "name": user["name"],
            "role": user["role"],
            "department": user["department"],
            "status": user.get("status"),
            "password_hash": user.get("password_hash"),
            "oid": user.get("oid"),
            "email_notifications": user.get("email_notifications"),
            "registered_at": _to_dt(user.get("registered_at")),
            "approved_by": user.get("approved_by"),
            "approved_at": _to_dt(user.get("approved_at")),
        }

    @staticmethod
    def _accounting_values(doc: dict) -> dict:
        values = {name: doc.get(name) for name in ACCOUNTING_COLUMNS}
        if values["doc_date"]:
            values["doc_date"] = date.fromisoformat(values["doc_date"])
        return values

    @staticmethod
    def _insert_version(conn, doc_id: str, version: dict) -> None:
        conn.execute(document_versions.insert().values(
            doc_id=doc_id, version=version["version"], object_name=version["object_name"],
            filename=version["filename"], content_type=version["content_type"], size=version["size"],
            sha256=version["sha256"], uploaded_at=_to_dt(version["uploaded_at"]),
            uploaded_by=version["uploaded_by"]))

    @staticmethod
    def _insert_approval(conn, doc_id: str, approval: dict) -> None:
        conn.execute(approvals.insert().values(
            doc_id=doc_id, level=approval["level"], decision=approval["decision"],
            by_email=approval["by"], at=_to_dt(approval["at"]), comment=approval.get("comment") or ""))

    @staticmethod
    def _insert_audit(conn, audit: dict) -> None:
        conn.execute(audit_log.insert().values(
            id=audit["id"], doc_id=audit["doc_id"], at=_to_dt(audit["at"]), actor_email=audit["actor"],
            actor_name=audit["actor_name"], actor_role=audit["actor_role"], action=audit["action"],
            from_status=audit.get("from_status"), to_status=audit["to_status"],
            comment=audit.get("comment") or ""))

    def _load_documents(self, conn, where=None, lock: bool = False) -> list[dict]:
        """Đọc chứng từ kèm phiên bản tệp và lượt duyệt, ghép tên người từ bảng users."""
        if lock:
            # Khóa riêng dòng chứng từ (không kèm phép nối) để giữ đúng một dòng bị khóa
            conn.execute(documents_lock_query(where)).all()
        query = (select(documents, users.c.name.label("submitter_name"))
                 .join(users, users.c.email == documents.c.submitter_email))
        if where is not None:
            query = query.where(where)
        rows = conn.execute(query).all()
        if not rows:
            return []
        ids = [row.id for row in rows]
        versions: dict[str, list[dict]] = {doc_id: [] for doc_id in ids}
        for v in conn.execute(select(document_versions).where(document_versions.c.doc_id.in_(ids))
                              .order_by(document_versions.c.doc_id, document_versions.c.version)):
            versions[v.doc_id].append({
                "object_name": v.object_name, "filename": v.filename, "content_type": v.content_type,
                "size": v.size, "sha256": v.sha256, "version": v.version,
                "uploaded_at": _from_dt(v.uploaded_at), "uploaded_by": v.uploaded_by,
            })
        decisions: dict[str, list[dict]] = {doc_id: [] for doc_id in ids}
        approver = users.alias("approver")
        for a in conn.execute(select(approvals, approver.c.name.label("by_name"))
                              .join(approver, approver.c.email == approvals.c.by_email)
                              .where(approvals.c.doc_id.in_(ids)).order_by(approvals.c.id)):
            decisions[a.doc_id].append({
                "level": a.level, "decision": a.decision, "by": a.by_email, "by_name": a.by_name,
                "at": _from_dt(a.at), "comment": a.comment,
            })
        result = []
        for row in rows:
            doc = {
                "id": row.id, "code": row.code, "title": row.title, "type": row.type,
                "amount": row.amount, "description": row.description, "department": row.department,
                "submitter": row.submitter_email, "submitter_name": row.submitter_name,
                "status": row.status, "versions": versions[row.id], "approvals": decisions[row.id],
                "created_at": _from_dt(row.created_at), "updated_at": _from_dt(row.updated_at),
            }
            # Như backend JSON: chỉ có trường kế toán khi đã được ghi (chứng từ cũ không có)
            for name in ACCOUNTING_COLUMNS:
                value = getattr(row, name)
                if isinstance(value, datetime):  # driver trả DATETIME cho cột ngày: chỉ giữ phần ngày
                    value = value.date()
                if value is not None:
                    doc[name] = value.isoformat() if isinstance(value, date) else value
            result.append(doc)
        return result

    # ---- người dùng ----
    def get_user(self, email: str) -> dict | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(users).where(users.c.email == email)).first()
        return self._user_from_row(row) if row else None

    # ---- bộ đếm chống dò mật khẩu dùng chung ----
    def throttle_hits(self, bucket: str, since: float) -> list[float]:
        """Các lần ghi nhận của bucket sau thời điểm `since`, cũ nhất trước."""
        query = (select(throttle_hits.c.at).where(throttle_hits.c.bucket == bucket, throttle_hits.c.at > since)
                 .order_by(throttle_hits.c.at))
        with self.engine.connect() as conn:
            return [row.at for row in conn.execute(query)]

    def throttle_add(self, bucket: str, at: float, window: float) -> None:
        """Ghi một lần và xóa các lần đã ra khỏi cửa sổ của bucket; thỉnh thoảng dọn cả bảng."""
        with self.engine.begin() as conn:
            conn.execute(throttle_hits.insert().values(bucket=bucket, at=at))
            conn.execute(throttle_hits.delete().where(throttle_hits.c.bucket == bucket,
                                                      throttle_hits.c.at <= at - window))
            if random.random() < THROTTLE_PRUNE_CHANCE:  # bucket không bao giờ được dùng lại vẫn bị dọn
                conn.execute(throttle_hits.delete().where(throttle_hits.c.at < at - THROTTLE_MAX_AGE))

    def throttle_clear(self, bucket: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(throttle_hits.delete().where(throttle_hits.c.bucket == bucket))

    def get_user_by_oid(self, oid: str) -> dict | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(users).where(users.c.oid == oid)).first()
        return self._user_from_row(row) if row else None

    def list_users(self) -> list[dict]:
        with self.engine.connect() as conn:
            rows = conn.execute(select(users).order_by(users.c.email)).all()
        return [self._user_from_row(row) for row in rows]

    def upsert_user(self, user: dict) -> None:
        values = self._user_values(user)
        with self.engine.begin() as conn:
            self._ensure_department(conn, user["department"])
            result = conn.execute(update(users).where(users.c.email == user["email"]).values(**values))
            if result.rowcount == 0:
                conn.execute(users.insert().values(email=user["email"], **values))

    # ---- chứng từ ----
    def next_code(self) -> str:
        year = datetime.now(VN_TZ).year
        name = f"documents-{year}"
        with self.engine.begin() as conn:
            row = conn.execute(counter_lock_query(name)).first()
            value = row[0] + 1 if row else 1
            if row:
                conn.execute(update(counters).where(counters.c.name == name).values(value=value))
            else:
                conn.execute(counters.insert().values(name=name, value=value))
        return f"CT-{year}-{value:04d}"

    def create_document(self, doc: dict, audit: dict) -> None:
        with self.engine.begin() as conn:
            self._ensure_department(conn, doc["department"])
            conn.execute(documents.insert().values(
                id=doc["id"], code=doc["code"], title=doc["title"], type=doc["type"],
                amount=doc["amount"], description=doc.get("description") or "",
                department=doc["department"], submitter_email=doc["submitter"], status=doc["status"],
                created_at=_to_dt(doc["created_at"]), updated_at=_to_dt(doc["updated_at"]),
                **self._accounting_values(doc)))
            for version in doc.get("versions", []):
                self._insert_version(conn, doc["id"], version)
            for approval in doc.get("approvals", []):
                self._insert_approval(conn, doc["id"], approval)
            self._insert_audit(conn, audit)

    def get_document(self, doc_id: str) -> dict | None:
        with self.engine.connect() as conn:
            found = self._load_documents(conn, documents.c.id == doc_id)
        return found[0] if found else None

    def list_documents(self, submitter: str | None = None, department: str | None = None) -> list[dict]:
        where = None
        for condition in ((documents.c.submitter_email == submitter) if submitter else None,
                          (documents.c.department == department) if department else None):
            if condition is not None:
                where = condition if where is None else (where & condition)
        with self.engine.connect() as conn:
            result = self._load_documents(conn, where)
        return sorted(result, key=lambda doc: doc["created_at"], reverse=True)

    def transition(self, doc_id: str, fn) -> dict:
        """Khóa dòng chứng từ, áp dụng thay đổi của workflow và ghi nhật ký trong một transaction."""
        with self.engine.begin() as conn:
            found = self._load_documents(conn, documents.c.id == doc_id, lock=True)
            if not found:
                raise KeyError(doc_id)
            doc = found[0]
            updates, audit = fn(json.loads(_payload(doc)))  # bản sao sâu: fn không sửa được doc gốc

            scalar = {}
            if "status" in updates:
                scalar["status"] = updates["status"]
            if "updated_at" in updates:
                scalar["updated_at"] = _to_dt(updates["updated_at"])
            if scalar:
                conn.execute(update(documents).where(documents.c.id == doc_id).values(**scalar))
            # Workflow trả về toàn bộ danh sách; chỉ ghi các phần tử mới thêm vào cuối
            for version in updates.get("versions", [])[len(doc["versions"]):]:
                self._insert_version(conn, doc_id, version)
            for approval in updates.get("approvals", [])[len(doc["approvals"]):]:
                self._insert_approval(conn, doc_id, approval)
            self._insert_audit(conn, audit)
            doc.update(updates)
            return doc

    # ---- nhật ký ----
    def add_audit(self, audit: dict) -> None:
        """Ghi một dòng nhật ký độc lập (không kèm thay đổi trạng thái), ví dụ lượt xem trước tệp."""
        with self.engine.begin() as conn:
            self._insert_audit(conn, audit)

    def list_audit(self, doc_id: str | None = None, limit: int = 200,
                   actions: tuple | None = None) -> list[dict]:
        query = select(audit_log, documents.c.code).join(documents, documents.c.id == audit_log.c.doc_id)
        if actions:
            query = query.where(audit_log.c.action.in_(actions))
        if doc_id:
            query = query.where(audit_log.c.doc_id == doc_id).order_by(audit_log.c.at, audit_log.c.id)
        else:
            query = query.order_by(audit_log.c.at.desc()).limit(limit)
        with self.engine.connect() as conn:
            rows = conn.execute(query).all()
        return [{
            "id": r.id, "doc_id": r.doc_id, "code": r.code, "at": _from_dt(r.at), "actor": r.actor_email,
            "actor_name": r.actor_name, "actor_role": r.actor_role, "action": r.action,
            "from_status": r.from_status, "to_status": r.to_status, "comment": r.comment,
        } for r in rows]

    # ---- thông báo ----
    def add_notification(self, notification: dict) -> bool:
        """Trả về True nếu thông báo mới được tạo, False nếu đã có (giao lại sự kiện)."""
        with self.engine.begin() as conn:
            exists = conn.execute(select(notifications.c.id).where(notifications.c.id == notification["id"])).first()
            if exists is None:  # khóa theo id: sự kiện giao lại không tạo bản sao
                conn.execute(notifications.insert().values(
                    id=notification["id"], recipient=notification["to"], doc_id=notification["doc_id"],
                    message=notification["message"], at=_to_dt(notification["at"]),
                    is_read=bool(notification.get("read"))))
            return exists is None

    def list_notifications(self, email: str, limit: int = 50) -> list[dict]:
        query = (select(notifications, documents.c.code)
                 .outerjoin(documents, documents.c.id == notifications.c.doc_id)
                 .where(notifications.c.recipient == email)
                 .order_by(notifications.c.at.desc()).limit(limit))
        with self.engine.connect() as conn:
            rows = conn.execute(query).all()
        return [{
            "id": r.id, "to": r.recipient, "doc_id": r.doc_id, "code": r.code or "", "message": r.message,
            "at": _from_dt(r.at), "read": bool(r.is_read),
        } for r in rows]

    def mark_notifications_read(self, email: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(update(notifications)
                         .where(notifications.c.recipient == email, notifications.c.is_read == False)  # noqa: E712 - SQL Server không hiểu "IS 0"
                         .values(is_read=True))

    # ---- thống kê (nền cho chức năng báo cáo) ----
    # ---- đặt lại mật khẩu ----
    def create_password_reset(self, email: str, token_hash: str, expires_at: str, now: str) -> None:
        """Mỗi tài khoản chỉ có một liên kết còn hiệu lực: tạo mới thì liên kết cũ mất tác dụng."""
        with self.engine.begin() as conn:
            conn.execute(password_resets.delete().where(
                (password_resets.c.email == email) | (password_resets.c.expires_at <= _to_dt(now))))
            conn.execute(password_resets.insert().values(
                token_hash=token_hash, email=email, expires_at=_to_dt(expires_at)))

    def consume_password_reset(self, token_hash: str, now: str) -> str | None:
        """Dùng token một lần. UPDATE có điều kiện là một câu lệnh nguyên tử: hai yêu cầu cùng
        lúc với một token thì chỉ một yêu cầu đổi được dòng (rowcount = 1)."""
        moment = _to_dt(now)
        with self.engine.begin() as conn:
            result = conn.execute(update(password_resets).where(
                password_resets.c.token_hash == token_hash, password_resets.c.used_at.is_(None),
                password_resets.c.expires_at > moment).values(used_at=moment))
            if result.rowcount != 1:
                return None
            return conn.execute(select(password_resets.c.email).where(
                password_resets.c.token_hash == token_hash)).scalar_one()

    def count_documents_by_status(self) -> dict[str, int]:
        """Đếm chứng từ theo trạng thái bằng SQL; lược đồ JSON cũ không làm được việc này."""
        with self.engine.connect() as conn:
            rows = conn.execute(select(documents.c.status, func.count()).group_by(documents.c.status)).all()
        return {status: count for status, count in rows}


# ---------------------------------------------------------------------------- chuyển lược đồ
def _rename_table(conn, old: str, new: str) -> None:
    if conn.dialect.name == "mssql":
        conn.execute(text("EXEC sp_rename :old, :new"), {"old": old, "new": new})
    else:
        conn.execute(text(f'ALTER TABLE "{old}" RENAME TO "{new}"'))


def migrate_legacy_schema(url: str) -> dict[str, int]:
    """Chuyển dữ liệu từ lược đồ JSON cũ sang lược đồ chuẩn hóa trong một transaction.

    Bảng cũ được đổi tên thành legacy_* và giữ lại để đối chiếu. Trả về số bản ghi đã chép.
    """
    engine = AzureSQLRepo(url, create_schema=False).engine
    if not has_legacy_schema(engine):
        raise RuntimeError("Không thấy lược đồ cũ (bảng documents có cột payload); không cần chuyển.")
    inspector = inspect(engine)
    present = [name for name in LEGACY_TABLES if inspector.has_table(name)]
    stats = {"users": 0, "documents": 0, "audit_log": 0, "notifications": 0, "skipped_notifications": 0}

    with engine.begin() as conn:
        for name in present:
            _rename_table(conn, name, f"legacy_{name}")
        metadata.create_all(conn)

        def legacy_rows(name: str) -> list[dict]:
            if name not in present:
                return []
            return [json.loads(value) for value in
                    conn.execute(text(f"SELECT payload FROM legacy_{name}")).scalars()]

        for name in wf.DEPARTMENTS:
            AzureSQLRepo._ensure_department(conn, name)

        # Người dùng: chèn trước với approved_by rỗng, cập nhật sau để khóa ngoại tự tham chiếu không lỗi
        old_users = legacy_rows("users")
        known = set()
        for user in old_users:
            AzureSQLRepo._ensure_department(conn, user["department"])
            values = AzureSQLRepo._user_values(user)
            values["approved_by"] = None
            conn.execute(users.insert().values(email=user["email"], **values))
            known.add(user["email"])
            stats["users"] += 1

        def ensure_user(email: str, department: str, name: str | None = None) -> None:
            """Người được tham chiếu nhưng không còn hồ sơ: tạo hồ sơ bị khóa để giữ khóa ngoại."""
            if email in known:
                return
            AzureSQLRepo._ensure_department(conn, department)
            conn.execute(users.insert().values(email=email, name=(name or email)[:80], role="employee",
                                               department=department, status="rejected"))
            known.add(email)

        for user in old_users:
            if user.get("approved_by"):
                ensure_user(user["approved_by"], user["department"])
                conn.execute(update(users).where(users.c.email == user["email"])
                             .values(approved_by=user["approved_by"]))

        doc_ids = set()
        for doc in legacy_rows("documents"):
            ensure_user(doc["submitter"], doc["department"], doc.get("submitter_name"))
            for version in doc.get("versions", []):
                ensure_user(version["uploaded_by"], doc["department"])
            for approval in doc.get("approvals", []):
                ensure_user(approval["by"], doc["department"], approval.get("by_name"))
            AzureSQLRepo._ensure_department(conn, doc["department"])
            conn.execute(documents.insert().values(
                id=doc["id"], code=doc["code"], title=doc["title"], type=doc["type"],
                amount=doc["amount"], description=doc.get("description") or "",
                department=doc["department"], submitter_email=doc["submitter"], status=doc["status"],
                created_at=_to_dt(doc["created_at"]),
                updated_at=_to_dt(doc.get("updated_at") or doc["created_at"])))
            for version in doc.get("versions", []):
                AzureSQLRepo._insert_version(conn, doc["id"], version)
            for approval in doc.get("approvals", []):
                AzureSQLRepo._insert_approval(conn, doc["id"], approval)
            doc_ids.add(doc["id"])
            stats["documents"] += 1

        for audit in legacy_rows("audit_log"):
            ensure_user(audit["actor"], wf.DEPARTMENTS[0], audit.get("actor_name"))
            AzureSQLRepo._insert_audit(conn, audit)
            stats["audit_log"] += 1

        for note in legacy_rows("notifications"):
            if note["doc_id"] not in doc_ids:
                stats["skipped_notifications"] += 1  # chứng từ không còn: bỏ qua thông báo mồ côi
                continue
            ensure_user(note["to"], wf.DEPARTMENTS[0])
            conn.execute(notifications.insert().values(
                id=note["id"], recipient=note["to"], doc_id=note["doc_id"], message=note["message"],
                at=_to_dt(note["at"]), is_read=bool(note.get("read"))))
            stats["notifications"] += 1
    return stats


# ---------------------------------------------------------------------------- Blob, Service Bus
class AzureBlobStorage:
    def __init__(self, account_url: str, container_name: str, malware_scan: bool = False):
        from azure.storage.blob import BlobServiceClient
        if not account_url:
            raise ValueError("Cần cấu hình AZURE_STORAGE_ACCOUNT_URL.")
        self._malware_scan = malware_scan
        self._service = BlobServiceClient(account_url=account_url, credential=_credential())
        self._container = self._service.get_container_client(container_name)
        try:
            self._container.create_container()
        except Exception as exc:
            if getattr(exc, "status_code", None) != 409:
                raise

    def save(self, name: str, data: bytes, content_type: str) -> None:
        from azure.storage.blob import ContentSettings
        self._container.upload_blob(name, data, overwrite=False, content_settings=ContentSettings(content_type=content_type))

    def read(self, name: str) -> bytes:
        return self._container.download_blob(name).readall()

    def scan_status(self, name: str) -> str:
        """Kết quả quét của Defender for Storage (xem app/scan.py); luôn CLEAN khi chưa bật quét.

        Đọc index tag cần quyền `blobs/tags/read` (vai trò Storage Blob Data Owner).
        """
        if not self._malware_scan:
            return scan.CLEAN
        return scan.verdict(self._container.get_blob_client(name).get_blob_tags())

    def signed_url(self, name: str, filename: str, minutes: int = 5) -> str | None:
        # Nếu thiếu quyền tạo delegation key, routes sẽ gửi tệp qua ứng dụng.
        from azure.storage.blob import BlobSasPermissions, generate_blob_sas
        now = datetime.now(timezone.utc)
        key = self._service.get_user_delegation_key(now - timedelta(minutes=1), now + timedelta(minutes=minutes))
        token = generate_blob_sas(account_name=self._service.account_name, container_name=self._container.container_name,
                                  blob_name=name, user_delegation_key=key, permission=BlobSasPermissions(read=True),
                                  expiry=now + timedelta(minutes=minutes),
                                  content_disposition=f"attachment; filename=chungtu; filename*=UTF-8''{quote(filename)}")
        return f"{self._container.url}/{quote(name)}?{token}"


def servicebus_client(connection_string: str | None, namespace: str | None):
    """Tạo client Service Bus: ưu tiên managed identity, connection string chỉ dùng khi cần."""
    from azure.servicebus import ServiceBusClient
    if connection_string:
        return ServiceBusClient.from_connection_string(connection_string)
    if not namespace:
        raise ValueError("Cần cấu hình AZURE_SERVICEBUS_NAMESPACE hoặc connection string.")
    host = namespace if "." in namespace else f"{namespace}.servicebus.windows.net"
    return ServiceBusClient(host, _credential())


class AzureServiceBusPublisher:
    def __init__(self, connection_string: str | None, namespace: str | None, queue_name: str):
        self._client = servicebus_client(connection_string, namespace)
        self._queue = queue_name

    def publish(self, event: dict) -> None:
        from azure.servicebus import ServiceBusMessage
        # Giữ client mở để dùng lại; chỉ đóng sender sau mỗi lần gửi
        with self._client.get_queue_sender(queue_name=self._queue) as sender:
            sender.send_messages(ServiceBusMessage(_payload(event), message_id=event["id"]))
