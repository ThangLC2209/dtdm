"""Kiểm thử backend Azure không cần tài nguyên Azure thật (SQLite thay Azure SQL, mock Service Bus)."""
import json
import sys
import types

import pytest

from app import create_app, worker
from app import workflow as wf
from app.backends import azure
from app.config import load_config, validate_config


AN = {"email": "an@congty.vn", "name": "Nguyễn Văn Ấn", "role": "employee", "department": "Kỹ thuật"}
SEP = {"email": "sep@congty.vn", "name": "Trần Sếp", "role": "manager", "department": "Kỹ thuật"}
T0, T1 = "2026-11-28T00:00:00.000Z", "2026-11-28T01:30:15.250Z"


@pytest.fixture
def repo(tmp_path):
    return azure.AzureSQLRepo(f"sqlite:///{tmp_path / 'chungtu.db'}")


def make_doc(repo, doc_id="d1", amount=5_000_000, extra=None):
    """Tạo chứng từ hợp lệ qua đúng hàm nghiệp vụ, trả về dict đã lưu. `extra`: trường bổ sung."""
    for user in (AN, SEP):
        repo.upsert_user(user)
    doc = {"id": doc_id, "code": repo.next_code(), "title": "Hóa đơn điện", "type": "invoice",
           "amount": amount, "description": "Tháng 11", "department": AN["department"],
           "submitter": AN["email"], "submitter_name": AN["name"], "status": wf.initial_status(AN),
           "versions": [{"object_name": f"documents/{doc_id}/a/hoa-don.pdf", "filename": "hóa đơn.pdf",
                         "content_type": "application/pdf", "size": 10, "sha256": "a" * 64,
                         "version": 1, "uploaded_at": T0, "uploaded_by": AN["email"]}],
           "approvals": [], "created_at": T0, "updated_at": T0, **(extra or {})}
    audit, _ = wf.submit(doc, AN, T0)
    repo.create_document(doc, audit)
    return doc


def test_sql_repo_round_trips_document_exactly(repo):
    doc = make_doc(repo)
    assert repo.get_document("d1") == doc  # cùng dạng dict như backend local
    assert repo.list_documents(submitter=AN["email"]) == [doc]
    assert repo.list_documents(department="Kinh doanh") == []


ACCOUNTING = {"doc_date": "2026-11-28", "partner_name": "Công ty TNHH Sao Mai", "partner_tax_code": "0101234567-001",
              "invoice_symbol": "1C26TAA", "invoice_number": "123", "amount_before_tax": 5_000_000,
              "vat_rate": 10, "vat_amount": 500_000}


def test_sql_repo_round_trips_accounting_fields(repo):
    doc = make_doc(repo, "d2", extra=ACCOUNTING)
    assert repo.get_document("d2") == doc  # ngày chứng từ đọc lại đúng dạng chuỗi ISO như JSON
    old = make_doc(repo, "d3")
    assert repo.get_document("d3") == old and "partner_name" not in repo.get_document("d3")


def test_existing_database_gets_accounting_columns_without_losing_data(tmp_path):
    """Database Azure SQL/MySQL đang chạy tạo từ lược đồ cũ: khởi động phải tự thêm cột kế toán."""
    url = f"sqlite:///{tmp_path / 'old.db'}"
    old = azure.AzureSQLRepo(url)
    doc = make_doc(old)
    with old.engine.begin() as conn:  # đưa bảng về lược đồ trước khi có cột kế toán
        conn.execute(azure.text("DROP INDEX ix_documents_invoice"))
        for name in azure.ACCOUNTING_COLUMNS:
            conn.execute(azure.text(f"ALTER TABLE documents DROP COLUMN {name}"))
    upgraded = azure.AzureSQLRepo(url)
    assert upgraded.get_document("d1") == doc  # dữ liệu cũ còn nguyên
    columns = {c["name"] for c in azure.inspect(upgraded.engine).get_columns("documents")}
    assert set(azure.ACCOUNTING_COLUMNS) <= columns
    with upgraded.engine.begin() as conn:
        assert azure.upgrade_document_columns(conn) == []  # chạy lại không đổi gì


def test_sql_repo_keeps_vietnamese_and_marks_notifications_read(repo):
    make_doc(repo)
    assert repo.get_user(AN["email"])["name"] == "Nguyễn Văn Ấn"
    note = {"id": "e1__an@congty.vn", "to": AN["email"], "doc_id": "d1", "code": "CT-1",
            "message": "Chứng từ đã được duyệt", "at": T0, "read": False}
    repo.add_notification(note)
    repo.add_notification(note)  # idempotent: không tạo trùng
    [saved] = repo.list_notifications(AN["email"])
    assert saved["code"] == repo.get_document("d1")["code"]  # số chứng từ lấy bằng phép nối
    repo.mark_notifications_read(AN["email"])
    assert repo.list_notifications(AN["email"])[0]["read"] is True


def test_sql_repo_transition_writes_child_rows_and_audit_atomically(repo):
    make_doc(repo, amount=50_000_000)

    def approve(doc):
        updates, audit, _ = wf.decide(doc, SEP, "approve", "Đồng ý", 20_000_000, T1)
        return updates, audit

    doc = repo.transition("d1", approve)
    saved = repo.get_document("d1")
    assert saved == doc and saved["status"] == wf.PENDING_L2
    assert saved["approvals"] == [{"level": 1, "decision": "approve", "by": SEP["email"],
                                   "by_name": SEP["name"], "at": T1, "comment": "Đồng ý"}]
    assert [a["action"] for a in repo.list_audit("d1")] == ["submit", "approve"]
    assert repo.next_code().endswith("0002")


def test_sql_repo_rolls_back_when_workflow_rejects(repo):
    make_doc(repo)

    def self_approve(doc):  # người nộp tự duyệt: workflow phải chặn
        updates, audit, _ = wf.decide(doc, AN, "approve", "", 20_000_000, T1)
        return updates, audit

    with pytest.raises(wf.WorkflowError):
        repo.transition("d1", self_approve)
    assert repo.get_document("d1")["approvals"] == []
    assert len(repo.list_audit("d1")) == 1


def test_names_come_from_users_but_audit_keeps_history(repo):
    make_doc(repo)
    repo.upsert_user({**AN, "name": "Nguyễn Văn Ấn (đã đổi tên)"})
    assert repo.get_document("d1")["submitter_name"] == "Nguyễn Văn Ấn (đã đổi tên)"
    assert repo.list_audit("d1")[0]["actor_name"] == "Nguyễn Văn Ấn"


def test_schema_rejects_invalid_data(repo):
    from sqlalchemy.exc import IntegrityError
    make_doc(repo)
    row = {"title": "T", "type": "invoice", "description": "", "department": "Kỹ thuật",
           "status": wf.PENDING_L1, "created_at": azure._to_dt(T0), "updated_at": azure._to_dt(T0)}
    with pytest.raises(IntegrityError):  # khóa ngoại: người nộp không tồn tại
        with repo.engine.begin() as conn:
            conn.execute(azure.documents.insert().values(
                id="d2", code="CT-X", amount=1, submitter_email="khong-co@congty.vn", **row))
    with pytest.raises(IntegrityError):  # CHECK: số tiền âm
        with repo.engine.begin() as conn:
            conn.execute(azure.documents.insert().values(
                id="d3", code="CT-Y", amount=-1, submitter_email=AN["email"], **row))
    with pytest.raises(IntegrityError):  # CHECK: vai trò không hợp lệ
        repo.upsert_user({**AN, "email": "x@congty.vn", "role": "boss"})


def test_count_documents_by_status_uses_sql(repo):
    make_doc(repo, "d1")
    make_doc(repo, "d2")
    assert repo.count_documents_by_status() == {wf.PENDING_L1: 2}


def test_password_user_round_trips_optional_fields(repo):
    user = {**AN, "status": "active", "password_hash": "scrypt:32768:8:1$abc$def",
            "registered_at": T0, "approved_by": AN["email"], "approved_at": T1}
    repo.upsert_user(AN)
    repo.upsert_user(user)
    assert repo.get_user(AN["email"]) == user
    repo.upsert_user(SEP)
    # Trường rỗng không được trả về: auth.is_active coi thiếu `status` là đang hoạt động
    assert "status" not in repo.get_user(SEP["email"])


def _legacy_database(path):
    """Dựng database theo lược đồ JSON cũ (cột payload) như phiên bản trước."""
    from sqlalchemy import create_engine, text
    engine = create_engine(f"sqlite:///{path}")
    sep = {**SEP, "status": "active"}
    an = {**AN, "status": "active", "approved_by": SEP["email"], "approved_at": T0}
    doc = {"id": "d1", "code": "CT-2026-0001", "title": "Hóa đơn", "type": "invoice", "amount": 1000,
           "description": "", "department": "Kỹ thuật", "submitter": AN["email"], "submitter_name": AN["name"],
           "status": wf.APPROVED,
           "versions": [{"object_name": "o", "filename": "f.pdf", "content_type": "application/pdf",
                         "size": 1, "sha256": "b" * 64, "version": 1, "uploaded_at": T0,
                         "uploaded_by": AN["email"]}],
           "approvals": [{"level": 1, "decision": "approve", "by": SEP["email"], "by_name": SEP["name"],
                          "at": T1, "comment": ""}],
           "created_at": T0, "updated_at": T1}
    audit = {"id": "a1", "doc_id": "d1", "code": "CT-2026-0001", "at": T0, "actor": AN["email"],
             "actor_name": AN["name"], "actor_role": "employee", "action": "submit",
             "from_status": None, "to_status": wf.PENDING_L1, "comment": ""}
    note = {"id": "n1", "to": AN["email"], "doc_id": "d1", "code": "CT-2026-0001", "message": "Đã duyệt",
            "at": T1, "read": False}
    orphan = {**note, "id": "n2", "doc_id": "khong-con"}
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE users (email VARCHAR(320) PRIMARY KEY, payload TEXT NOT NULL)"))
        conn.execute(text("CREATE TABLE documents (id VARCHAR(64) PRIMARY KEY, payload TEXT NOT NULL)"))
        conn.execute(text("CREATE TABLE audit_log (id VARCHAR(64) PRIMARY KEY, doc_id VARCHAR(64), "
                          "at VARCHAR(40), payload TEXT NOT NULL)"))
        conn.execute(text("CREATE TABLE notifications (id VARCHAR(400) PRIMARY KEY, recipient VARCHAR(320), "
                          "at VARCHAR(40), payload TEXT NOT NULL)"))
        conn.execute(text("CREATE TABLE counters (name VARCHAR(100) PRIMARY KEY, value INTEGER NOT NULL)"))
        # An được chèn trước người duyệt mình để kiểm tra khóa ngoại tự tham chiếu
        for user in (an, sep):
            conn.execute(text("INSERT INTO users VALUES (:e, :p)"), {"e": user["email"], "p": json.dumps(user)})
        conn.execute(text("INSERT INTO documents VALUES ('d1', :p)"), {"p": json.dumps(doc)})
        conn.execute(text("INSERT INTO audit_log VALUES ('a1', 'd1', :at, :p)"), {"at": T0, "p": json.dumps(audit)})
        for n in (note, orphan):
            conn.execute(text("INSERT INTO notifications VALUES (:i, :r, :at, :p)"),
                         {"i": n["id"], "r": n["to"], "at": n["at"], "p": json.dumps(n)})
        conn.execute(text("INSERT INTO counters VALUES ('documents-2026', 1)"))
    engine.dispose()
    return doc


def test_repo_refuses_to_start_on_legacy_schema(tmp_path):
    _legacy_database(tmp_path / "old.db")
    with pytest.raises(azure.LegacySchemaError, match="migrate_sql_schema"):
        azure.AzureSQLRepo(f"sqlite:///{tmp_path / 'old.db'}")


def test_migrate_legacy_schema_copies_everything(tmp_path):
    from sqlalchemy import inspect
    doc = _legacy_database(tmp_path / "old.db")
    url = f"sqlite:///{tmp_path / 'old.db'}"
    stats = azure.migrate_legacy_schema(url)
    assert stats == {"users": 2, "documents": 1, "audit_log": 1, "notifications": 1,
                     "skipped_notifications": 1}
    repo = azure.AzureSQLRepo(url)  # lược đồ mới: khởi động bình thường
    assert repo.get_document("d1") == doc
    assert repo.get_user(AN["email"])["approved_by"] == SEP["email"]
    assert repo.list_audit("d1")[0]["code"] == "CT-2026-0001"
    assert [n["id"] for n in repo.list_notifications(AN["email"])] == ["n1"]
    assert repo.next_code().endswith("0002")  # bộ đếm cũ được giữ nguyên
    assert inspect(repo.engine).has_table("legacy_documents")  # bảng cũ giữ lại để đối chiếu
    with pytest.raises(RuntimeError, match="không cần chuyển"):
        azure.migrate_legacy_schema(url)


def test_publisher_reuses_client_for_many_events(monkeypatch):
    sent = []

    class Sender:
        def __enter__(self): return self
        def __exit__(self, *exc): return False
        def send_messages(self, message): sent.append(message)

    class Client:
        closed = False
        def get_queue_sender(self, queue_name):
            assert not self.closed and queue_name == "q"
            return Sender()

    fake = types.ModuleType("azure.servicebus")
    fake.ServiceBusMessage = lambda body, message_id: (json.loads(body), message_id)
    monkeypatch.setitem(sys.modules, "azure.servicebus", fake)
    monkeypatch.setattr(azure, "servicebus_client", lambda conn, ns: Client())
    publisher = azure.AzureServiceBusPublisher(None, "chungtu-sb", "q")  # đúng 3 tham số như services.py
    publisher.publish({"id": "e1"})
    publisher.publish({"id": "e2"})
    assert [m[1] for m in sent] == ["e1", "e2"]


def test_worker_creates_notifications_from_event(repo):
    make_doc(repo)
    event = {"id": "e1", "type": "document.submitted", "doc_id": "d1", "code": "CT-1", "title": "Hóa đơn",
             "department": "Kỹ thuật", "submitter": "an@congty.vn", "status": "PENDING_L1",
             "actor": "an@congty.vn", "actor_name": "An", "comment": "", "at": "2026-11-28T00:00:00.000Z"}
    assert worker.handle_event(repo, event) == 1
    assert worker.handle_event(repo, event) == 1  # giao lại không tạo trùng
    assert len(repo.list_notifications("sep@congty.vn")) == 1


class RecordingMailer:
    def __init__(self):
        self.sent = []

    def send(self, to, subject, body):
        self.sent.append((to, subject, body))


SUBMITTED = {"id": "e1", "type": "document.submitted", "doc_id": "d1", "code": "CT-1", "title": "Hóa đơn",
             "department": "Kỹ thuật", "submitter": "an@congty.vn", "status": "PENDING_L1",
             "actor": "an@congty.vn", "actor_name": "An", "comment": "", "at": "2026-11-28T00:00:00.000Z"}


def test_worker_emails_only_newly_created_notifications(repo):
    make_doc(repo)
    mailer = RecordingMailer()
    worker.handle_event(repo, SUBMITTED, mailer, "https://ct.example.com")
    worker.handle_event(repo, SUBMITTED, mailer, "https://ct.example.com")  # giao lại
    [(to, subject, body)] = mailer.sent  # không gửi email lần hai
    assert to == "sep@congty.vn" and "CT-1" in subject
    assert "https://ct.example.com/documents/d1" in body


def test_worker_skips_email_for_locked_accounts(repo):
    make_doc(repo)
    repo.upsert_user({**SEP, "status": "rejected"})
    mailer = RecordingMailer()
    assert worker.handle_event(repo, SUBMITTED, mailer) == 1  # vẫn có thông báo trong ứng dụng
    assert mailer.sent == []


def test_worker_survives_a_failing_mailer(repo):
    class Broken:
        def send(self, *args):
            raise RuntimeError("hết hạn mức gửi")
    make_doc(repo)
    assert worker.handle_event(repo, SUBMITTED, Broken()) == 1
    assert len(repo.list_notifications("sep@congty.vn")) == 1


def test_email_subject_matches_each_event_type():
    base = {**SUBMITTED, "submitter": "an@congty.vn"}
    assert "cấp 2" in worker.subject_for({**base, "type": "document.forwarded"}, "ketoan@congty.vn")
    assert "cấp 1" in worker.subject_for({**base, "type": "document.forwarded"}, "an@congty.vn")
    assert "rút lại" in worker.subject_for({**base, "type": "document.withdrawn"}, "x@congty.vn")
    assert "từ chối" in worker.subject_for({**base, "type": "document.rejected"}, "x@congty.vn")


def test_password_reset_token_is_single_use_and_expires(repo, tmp_path):
    from app.backends.local import LocalRepo
    for store in (repo, LocalRepo(str(tmp_path / "local"))):
        store.upsert_user(AN)
        store.create_password_reset(AN["email"], "h1", "2026-11-28T00:30:00.000Z", T0)
        assert store.consume_password_reset("h1", T1) is None  # đã hết hạn lúc 00:30
        store.create_password_reset(AN["email"], "h2", "2026-11-28T03:00:00.000Z", T0)
        assert store.consume_password_reset("h2", T1) == AN["email"]
        assert store.consume_password_reset("h2", T1) is None  # dùng một lần
        assert store.consume_password_reset("khong-co", T1) is None


def test_new_password_reset_replaces_the_old_token(repo):
    repo.upsert_user(AN)
    repo.create_password_reset(AN["email"], "cu", "2026-11-28T03:00:00.000Z", T0)
    repo.create_password_reset(AN["email"], "moi", "2026-11-28T03:00:00.000Z", T0)
    assert repo.consume_password_reset("cu", T1) is None
    assert repo.consume_password_reset("moi", T1) == AN["email"]


def test_mailer_backends(monkeypatch):
    from app import mailer
    assert mailer.build_mailer({"MAIL_BACKEND": "none"}) is None
    assert isinstance(mailer.build_mailer({"MAIL_BACKEND": "console"}), mailer.ConsoleMailer)
    with pytest.raises(ValueError):
        mailer.build_mailer({"MAIL_BACKEND": "smtp"})
    with pytest.raises(ValueError):  # thiếu địa chỉ gửi
        mailer.build_mailer({"MAIL_BACKEND": "acs", "ACS_EMAIL_CONNECTION_STRING": "endpoint=x"})

    sent = []

    class FakeClient:
        @classmethod
        def from_connection_string(cls, value):
            assert value == "endpoint=https://x/;accesskey=k"
            return cls()

        def begin_send(self, message):
            sent.append(message)

    module = types.ModuleType("azure.communication.email")
    module.EmailClient = FakeClient
    monkeypatch.setitem(sys.modules, "azure.communication.email", module)
    acs = mailer.build_mailer({"MAIL_BACKEND": "acs", "MAIL_SENDER": "DoNotReply@x.azurecomm.net",
                               "ACS_EMAIL_CONNECTION_STRING": "endpoint=https://x/;accesskey=k"})
    acs.send("an@congty.vn", "Chủ đề", "Nội dung")
    assert sent == [{"senderAddress": "DoNotReply@x.azurecomm.net",
                     "recipients": {"to": [{"address": "an@congty.vn"}]},
                     "content": {"subject": "Chủ đề", "plainText": "Nội dung"}}]


@pytest.mark.parametrize("overrides, problem", [
    ({"SECRET_KEY": "chi-dung-khi-chay-thu"}, "SECRET_KEY"),
    ({"SECRET_KEY": "ngan"}, "SECRET_KEY"),
    ({"AUTH_MODE": "demo"}, "AUTH_MODE=demo"),
    ({"ADMIN_EMAILS": []}, "ADMIN_EMAILS"),
    ({"ADMIN_BOOTSTRAP_CODE": ""}, "ADMIN_BOOTSTRAP_CODE"),
    ({"ADMIN_BOOTSTRAP_CODE": "ngan"}, "ADMIN_BOOTSTRAP_CODE"),
    ({"MAIL_BACKEND": "console"}, "MAIL_BACKEND=console"),
    ({"MAIL_BACKEND": "smtp"}, "MAIL_BACKEND phải"),
    ({"MAIL_BACKEND": "acs", "MAIL_SENDER": "", "PUBLIC_BASE_URL": "https://ct.example.com",
      "ACS_EMAIL_CONNECTION_STRING": "endpoint=x"}, "MAIL_SENDER"),
    ({"MAIL_BACKEND": "acs", "MAIL_SENDER": "no-reply@x.example.com",
      "PUBLIC_BASE_URL": "https://ct.example.com"}, "ACS_EMAIL"),
    # Liên kết trong email không được dựng từ header Host: thiếu hoặc không phải https thì từ chối
    ({"MAIL_BACKEND": "acs", "MAIL_SENDER": "no-reply@x.example.com",
      "ACS_EMAIL_CONNECTION_STRING": "endpoint=x", "PUBLIC_BASE_URL": ""}, "PUBLIC_BASE_URL"),
    ({"MAIL_BACKEND": "acs", "MAIL_SENDER": "no-reply@x.example.com",
      "ACS_EMAIL_CONNECTION_STRING": "endpoint=x", "PUBLIC_BASE_URL": "http://ct.example.com"},
     "PUBLIC_BASE_URL"),
])
def test_cloud_config_rejects_unsafe_settings(overrides, problem):
    config = {**load_config(), "BACKEND": "azure", "AUTH_MODE": "password",
              "SECRET_KEY": "x" * 40, "ADMIN_EMAILS": ["admin@congty.vn"],
              "ADMIN_BOOTSTRAP_CODE": "m" * 32, "MAIL_BACKEND": "none", **overrides}
    with pytest.raises(RuntimeError, match=problem):
        validate_config(config)


def test_cloud_config_accepts_safe_settings():
    validate_config({**load_config(), "BACKEND": "azure", "AUTH_MODE": "password",
                     "SECRET_KEY": "x" * 40, "ADMIN_EMAILS": ["admin@congty.vn"],
                     "ADMIN_BOOTSTRAP_CODE": "m" * 32, "MAIL_BACKEND": "none"})


def test_cloud_config_accepts_acs_mail_settings():
    validate_config({**load_config(), "BACKEND": "azure", "AUTH_MODE": "password",
                     "SECRET_KEY": "x" * 40, "ADMIN_EMAILS": ["admin@congty.vn"],
                     "ADMIN_BOOTSTRAP_CODE": "m" * 32, "MAIL_BACKEND": "acs",
                     "MAIL_SENDER": "DoNotReply@x.azurecomm.net",
                     "ACS_EMAIL_ENDPOINT": "https://x.communication.azure.com",
                     "PUBLIC_BASE_URL": "https://ct.example.com"})


def test_bootstrap_code_is_not_required_outside_password_mode():
    validate_config({**load_config(), "BACKEND": "azure", "AUTH_MODE": "entra",
                     "SECRET_KEY": "x" * 40, "ADMIN_EMAILS": ["admin@congty.vn"],
                     "ADMIN_BOOTSTRAP_CODE": "", "MAIL_BACKEND": "none"})


def test_sql_server_row_locks_are_emitted_for_documents_and_counters():
    """SQL Server bỏ qua FOR UPDATE nên khóa phải nằm trong gợi ý bảng; thiếu là mất khóa âm thầm."""
    from sqlalchemy.dialects import mssql, postgresql
    doc_sql = str(azure.documents_lock_query(azure.documents.c.id == "d1").compile(dialect=mssql.dialect()))
    assert "WITH (UPDLOCK, ROWLOCK)" in doc_sql
    counter_sql = str(azure.counter_lock_query("documents-2026").compile(dialect=mssql.dialect()))
    assert "UPDLOCK" in counter_sql and "HOLDLOCK" in counter_sql  # khóa cả khi dòng chưa tồn tại
    # Dialect khác giữ FOR UPDATE chuẩn, không dính gợi ý của SQL Server
    pg_sql = str(azure.documents_lock_query(azure.documents.c.id == "d1").compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE" in pg_sql and "UPDLOCK" not in pg_sql


def test_mysql_schema_keeps_milliseconds_and_row_locks():
    """MySQL mặc định DATETIME cắt mili giây, làm lệch thứ tự lịch sử xử lý trong cùng một giây."""
    from sqlalchemy.dialects import mysql
    from sqlalchemy.schema import CreateTable
    ddl = str(CreateTable(azure.documents).compile(dialect=mysql.dialect()))
    assert "created_at DATETIME(3)" in ddl and "updated_at DATETIME(3)" in ddl
    lock_sql = str(azure.documents_lock_query(azure.documents.c.id == "d1").compile(dialect=mysql.dialect()))
    assert "FOR UPDATE" in lock_sql and "UPDLOCK" not in lock_sql


def test_local_backend_stores_data_in_sql_when_local_sql_url_is_set(tmp_path):
    """BACKEND=local + LOCAL_SQL_URL: dữ liệu vào CSDL SQL trên máy, tệp vẫn lưu ở DATA_DIR."""
    app = create_app({"BACKEND": "local", "AUTH_MODE": "demo", "DATA_DIR": str(tmp_path),
                      "LOCAL_SQL_URL": f"sqlite:///{tmp_path / 'local.db'}"})
    services = app.extensions["svc"]
    assert isinstance(services.repo, azure.AzureSQLRepo)
    assert services.repo.list_users()  # tài khoản demo được tạo trong bảng users
    assert not (tmp_path / "db.json").exists()
    services.storage.save("documents/d1/a/x.pdf", b"%PDF-1.4", "application/pdf")
    assert services.storage.read("documents/d1/a/x.pdf") == b"%PDF-1.4"


def test_document_codes_are_sequential_and_unique(repo):
    codes = [repo.next_code() for _ in range(5)]
    assert codes == sorted(set(codes)) and len(codes) == 5


def test_create_app_refuses_unsafe_cloud_config():
    with pytest.raises(RuntimeError):
        create_app({"BACKEND": "azure", "AUTH_MODE": "demo"})


class FakeMssqlConnection:
    """Giả kết nối SQL Server: trả định nghĩa ràng buộc có sẵn và ghi lại các câu SQL đã chạy."""

    def __init__(self, definitions):
        self.dialect = types.SimpleNamespace(name="mssql")
        self.definitions = definitions
        self.statements = []

    def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append(sql)
        if "sys.check_constraints" in sql:
            value = self.definitions.get(params["name"])
            return types.SimpleNamespace(scalar_one_or_none=lambda: value)
        return None


def test_outdated_check_constraints_are_replaced_on_sql_server():
    """Database tạo trước khi có trạng thái WITHDRAWN phải được nâng cấp, nếu không sẽ từ chối ghi."""
    old_status = "([status]='PENDING_L1' OR [status]='PENDING_L2' OR [status]='APPROVED' OR [status]='REJECTED')"
    current_action = " OR ".join(f"[action]='{a}'" for a in wf.ACTION_LABELS)
    conn = FakeMssqlConnection({"ck_documents_status": old_status, "ck_audit_action": current_action})
    assert azure.upgrade_check_constraints(conn) == ["ck_documents_status"]
    changes = [s for s in conn.statements if s.startswith("ALTER")]
    assert changes[0] == "ALTER TABLE documents DROP CONSTRAINT ck_documents_status"
    assert changes[1].startswith("ALTER TABLE documents ADD CONSTRAINT ck_documents_status CHECK")
    assert "'WITHDRAWN'" in changes[1]
    assert len(changes) == 2  # ràng buộc đã đủ giá trị thì giữ nguyên


def test_missing_check_constraint_is_added_without_dropping():
    conn = FakeMssqlConnection({})
    assert set(azure.upgrade_check_constraints(conn)) == {"ck_documents_status", "ck_audit_action"}
    assert not any("DROP" in s for s in conn.statements)


def test_constraint_upgrade_is_skipped_outside_sql_server(repo):
    with repo.engine.begin() as conn:
        assert azure.upgrade_check_constraints(conn) == []


def test_withdrawn_from_level_2_notifies_accountants(repo):
    make_doc(repo)
    repo.upsert_user({"email": "ketoan@congty.vn", "name": "Kế Toán", "role": "accountant",
                      "department": "Tài chính - Kế toán"})
    event = {"id": "e9", "type": "document.withdrawn", "doc_id": "d1", "code": "CT-1", "title": "Hóa đơn",
             "department": "Kỹ thuật", "submitter": AN["email"], "status": wf.WITHDRAWN,
             "from_status": wf.PENDING_L2, "actor": AN["email"], "actor_name": "Ấn", "comment": "",
             "at": T1}
    assert worker.handle_event(repo, event) == 1
    [note] = repo.list_notifications("ketoan@congty.vn")
    assert "rút lại" in note["message"]
    assert repo.list_notifications(SEP["email"]) == []  # trưởng bộ phận không còn liên quan


def test_cancelled_event_notifies_nobody_and_is_stored_in_sql(repo):
    make_doc(repo)
    repo.upsert_user({"email": "ketoan@congty.vn", "name": "Kế Toán", "role": "accountant",
                      "department": "Tài chính - Kế toán"})
    doc = repo.get_document("d1")
    doc["status"] = wf.REJECTED
    _, audit, event = wf.cancel(doc, AN, "Không nộp lại", T1)
    updated = repo.transition("d1", lambda current: (
        {"status": wf.CANCELLED, "updated_at": T1}, audit))  # ràng buộc CHECK phải nhận giá trị mới
    assert updated["status"] == wf.CANCELLED
    assert repo.list_audit("d1")[-1]["action"] == "cancel"
    assert worker.handle_event(repo, event) == 0
    assert repo.list_notifications(AN["email"]) == [] and repo.list_notifications(SEP["email"]) == []


def test_managed_identity_token_replaces_odbc_msi_login():
    # Container Apps không có IMDS: bỏ Authentication/UID và truyền token qua attrs_before
    conn = ("Driver={ODBC Driver 18 for SQL Server};Server=tcp:x.database.windows.net,1433;Database=chungtu;"
            "Encrypt=yes;Authentication=ActiveDirectoryMsi;UID=1777c292")
    stripped = azure._strip_msi(conn)
    assert "Authentication" not in stripped and "UID" not in stripped
    assert stripped.startswith("Driver={ODBC Driver 18 for SQL Server};") and "Database=chungtu;" in stripped
    packed = azure._token_struct("ab")
    assert packed == (4).to_bytes(4, "little") + "ab".encode("utf-16-le")


def test_mark_notifications_read_compiles_for_sql_server(repo):
    """SQLite chấp nhận "IS 0" nhưng SQL Server báo lỗi cú pháp: dịch đúng câu UPDATE sang dialect mssql để bắt lỗi."""
    from sqlalchemy import event
    from sqlalchemy.dialects import mssql
    seen = []
    event.listen(repo.engine, "before_execute",
                 lambda conn, clause, *a: seen.append(str(clause.compile(dialect=mssql.dialect()))))
    repo.mark_notifications_read("a@example.com")
    update_sql = next(s for s in seen if s.startswith("UPDATE notifications"))
    assert " IS 0" not in update_sql and "is_read = 0" in update_sql
