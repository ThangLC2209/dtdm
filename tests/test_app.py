"""Kiểm thử đầu-cuối qua HTTP với backend local (không cần Google Cloud)."""
import base64
import io
import itertools
import json
import re
from datetime import timedelta

import pytest

from app import create_app
from app import workflow as wf
from app.services import DEMO_PASSWORDS
from tests.office import make_docx, make_xlsx

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
AN, BINH = "an.nguyen@example.com", "binh.tran@example.com"
CUONG, DUNG = "cuong.le@example.com", "dung.pham@example.com"
HOA, ADMIN = "hoa.vu@example.com", "admin@example.com"
INVOICE_NUMBERS = itertools.count(1)


@pytest.fixture(params=["local", "sql"])
def app(request, tmp_path):
    """Chạy mỗi test HTTP hai lần: với kho JSON local và với lược đồ SQL chuẩn hóa (SQLite)."""
    application = create_app({"BACKEND": "local", "AUTH_MODE": "demo", "DATA_DIR": str(tmp_path),
                              "TESTING": True, "SECRET_KEY": "test"})
    if request.param == "sql":
        from app import worker
        from app.backends import local
        from app.backends.azure import AzureSQLRepo
        svc = application.extensions["svc"]
        sql_repo = AzureSQLRepo(f"sqlite:///{tmp_path / 'chungtu.db'}")
        for user in svc.repo.list_users():
            sql_repo.upsert_user(user)
        svc.repo = sql_repo
        svc.publisher = local.LocalPublisher(
            lambda event: worker.handle_event(sql_repo, event, svc.mailer))
    return application


class FakeMailer:
    """Ghi lại email thay vì gửi thật."""

    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def send(self, to, subject, body):
        if self.fail:
            raise RuntimeError("dịch vụ email lỗi")
        self.sent.append({"to": to, "subject": subject, "body": body})


@pytest.fixture
def repo(app):
    return app.extensions["svc"].repo


class Browser:
    """Một phiên trình duyệt: tự đính kèm CSRF token như biểu mẫu thật."""

    def __init__(self, app, email=None):
        self.client = app.test_client()
        if email:
            self.post("/login", {"email": email, "password": DEMO_PASSWORDS[email]})

    def csrf(self):
        self.client.get("/healthz")
        with self.client.session_transaction() as session:
            if "csrf" not in session:
                session["csrf"] = "t" * 32
            return session["csrf"]

    def get(self, url):
        return self.client.get(url)

    def post(self, url, data=None, follow=False):
        payload = {"csrf_token": self.csrf(), **(data or {})}
        return self.client.post(url, data=payload, content_type="multipart/form-data",
                                follow_redirects=follow)

    def submit(self, amount="5.000.000", title="Hóa đơn thuê văn phòng", content=PDF,
               filename="hoa-don.pdf", **fields):
        # Đủ trường bắt buộc theo luật; mỗi lần nộp một số hóa đơn mới để không bị chặn vì trùng
        return self.post("/documents", {"title": title, "type": "invoice", "amount": amount,
                                        "description": "Tháng 11", "doc_date": "2026-01-15",
                                        "partner_name": "Công ty TNHH Sao Mai", "partner_tax_code": "0101234567",
                                        "invoice_symbol": "1C26TAA", "invoice_number": str(next(INVOICE_NUMBERS)),
                                        "vat_rate": "", "attest": "1",
                                        "file": (io.BytesIO(content), filename), **fields})


def doc_id_of(response):
    return re.search(r"/documents/([0-9a-f]{32})", response.headers["Location"]).group(1)


def test_requires_login(app):
    response = Browser(app).get("/")
    assert response.status_code == 302 and response.headers["Location"].endswith("/login")


def test_submit_stores_file_metadata_and_notifies_the_manager(app, repo):
    an = Browser(app, AN)
    response = an.submit()
    assert response.status_code == 302
    doc = repo.get_document(doc_id_of(response))
    assert doc["code"].startswith("CT-") and doc["code"].endswith("-0001")
    assert doc["status"] == wf.PENDING_L1 and doc["amount"] == 5_000_000
    version = doc["versions"][0]
    assert version["size"] == len(PDF) and len(version["sha256"]) == 64
    assert app.extensions["svc"].storage.read(version["object_name"]) == PDF
    assert [n["to"] for n in repo.list_notifications(CUONG)] == [CUONG]
    assert repo.list_notifications(DUNG) == []  # trưởng bộ phận khác không nhận


def test_two_level_approval_end_to_end(app, repo):
    doc_id = doc_id_of(Browser(app, AN).submit(amount="45.000.000"))
    Browser(app, CUONG).post(f"/documents/{doc_id}/decision", {"action": "approve"})
    assert repo.get_document(doc_id)["status"] == wf.PENDING_L2
    Browser(app, HOA).post(f"/documents/{doc_id}/decision",
                           {"action": "approve", "comment": "Đủ hồ sơ"})
    doc = repo.get_document(doc_id)
    assert doc["status"] == wf.APPROVED
    assert [a["level"] for a in doc["approvals"]] == [1, 2]
    assert [h["action"] for h in repo.list_audit(doc_id)] == ["submit", "approve", "approve"]
    messages = [n["message"] for n in repo.list_notifications(AN)]
    assert len(messages) == 2 and "Quy trình hoàn tất" in messages[0]


def test_reject_then_resubmit_creates_version_2(app, repo):
    an = Browser(app, AN)
    doc_id = doc_id_of(an.submit())
    cuong = Browser(app, CUONG)
    cuong.post(f"/documents/{doc_id}/decision", {"action": "reject"})  # thiếu lý do
    assert repo.get_document(doc_id)["status"] == wf.PENDING_L1
    cuong.post(f"/documents/{doc_id}/decision", {"action": "reject", "comment": "Sai số tiền"})
    assert repo.get_document(doc_id)["status"] == wf.REJECTED
    an.post(f"/documents/{doc_id}/resubmit",
            {"comment": "Đã sửa", "file": (io.BytesIO(PDF + b"v2"), "hoa-don-v2.pdf")})
    doc = repo.get_document(doc_id)
    assert doc["status"] == wf.PENDING_L1 and len(doc["versions"]) == 2
    assert an.get(f"/documents/{doc_id}/file/2").data == PDF + b"v2"
    assert an.get(f"/documents/{doc_id}/file/1").data == PDF  # phiên bản cũ vẫn còn


def test_access_control(app, repo):
    doc_id = doc_id_of(Browser(app, AN).submit())
    assert Browser(app, BINH).get(f"/documents/{doc_id}").status_code == 403
    assert Browser(app, BINH).get(f"/documents/{doc_id}/file/1").status_code == 403
    assert Browser(app, DUNG).get(f"/documents/{doc_id}").status_code == 403
    for email in (AN, CUONG, HOA, ADMIN):
        assert Browser(app, email).get(f"/documents/{doc_id}").status_code == 200
    # Người nộp và quản trị viên không duyệt được
    for email in (AN, ADMIN, HOA):
        Browser(app, email).post(f"/documents/{doc_id}/decision", {"action": "approve"})
    assert repo.get_document(doc_id)["status"] == wf.PENDING_L1
    assert Browser(app, AN).get("/admin/audit").status_code == 403
    assert Browser(app, HOA).get("/admin/users").status_code == 403
    assert Browser(app, ADMIN).get("/admin/users").status_code == 200


def test_a_decided_document_cannot_be_decided_twice(app, repo):
    doc_id = doc_id_of(Browser(app, AN).submit())
    cuong = Browser(app, CUONG)
    cuong.post(f"/documents/{doc_id}/decision", {"action": "approve"})
    cuong.post(f"/documents/{doc_id}/decision", {"action": "reject", "comment": "Đổi ý"})
    assert repo.get_document(doc_id)["status"] == wf.APPROVED
    assert len(repo.list_audit(doc_id)) == 2


@pytest.mark.parametrize("content, filename, amount", [
    (b"MZ\x90\x00 not a pdf", "virus.pdf", "1000"),      # nội dung không khớp phần mở rộng
    (PDF, "script.exe", "1000"),                          # phần mở rộng không cho phép
    (b"", "rong.pdf", "1000"),                            # tệp rỗng
    (PDF, "hoa-don.pdf", "mười triệu"),                   # số tiền sai
])
def test_invalid_submissions_are_rejected(app, repo, content, filename, amount):
    response = Browser(app, AN).submit(content=content, filename=filename, amount=amount)
    assert response.status_code == 400
    assert repo.list_documents() == []


def test_upload_over_10_mb_is_refused(app, repo):
    big = b"%PDF-" + b"0" * (10 * 1024 * 1024)
    assert Browser(app, AN).submit(content=big).status_code == 413
    assert repo.list_documents() == []


def test_post_without_csrf_token_is_refused(app, repo):
    client = app.test_client()
    client.post("/login", data={"email": AN, "password": DEMO_PASSWORDS[AN]})
    with client.session_transaction() as session:
        assert "email" not in session
    assert client.post("/documents", data={"title": "x"}).status_code == 400


def test_list_filters(app):
    an = Browser(app, AN)
    an.submit(title="Hóa đơn điện")
    an.submit(title="Hợp đồng bảo trì", amount="30.000.000")
    page = an.get("/documents?q=bảo+trì").get_data(as_text=True)
    assert "Hợp đồng bảo trì" in page and "Hóa đơn điện" not in page
    assert "Hóa đơn điện" in an.get("/documents?status=PENDING_L1").get_data(as_text=True)
    assert "Không có chứng từ phù hợp" in an.get("/documents?status=APPROVED").get_data(as_text=True)


def _codes(page: str) -> list[str]:
    """Số chứng từ theo đúng thứ tự xuất hiện trong bảng."""
    return re.findall(r'class="code" href="/documents/[0-9a-f]+">(CT-\d{4}-\d{4})<', page)


def test_list_sorts_filters_by_amount_and_date_and_paginates(app):
    an = Browser(app, AN)
    for amount in ("1.000.000", "9.000.000", "5.000.000"):
        an.submit(amount=amount)
    by_amount = _codes(an.get("/documents?sort=amount&dir=asc").get_data(as_text=True))
    assert [c[-1] for c in by_amount] == ["1", "3", "2"]
    ranged = an.get("/documents?min=2.000.000&max=6.000.000").get_data(as_text=True)
    assert [c[-1] for c in _codes(ranged)] == ["3"]
    assert _codes(an.get("/documents?from=2000-01-01&to=2000-12-31").get_data(as_text=True)) == []
    assert len(_codes(an.get("/documents?from=bad-date").get_data(as_text=True))) == 3  # ngày sai bị bỏ qua

    for _ in range(20):  # tổng 23 chứng từ: 2 trang
        an.submit()
    first = an.get("/documents").get_data(as_text=True)
    second = an.get("/documents?page=2").get_data(as_text=True)
    assert len(_codes(first)) == 20 and len(_codes(second)) == 3
    assert "Hiển thị 21–23 trong 23" in second
    assert len(_codes(an.get("/documents?page=99").get_data(as_text=True))) == 3  # trang vượt quá: về trang cuối


def test_export_xlsx_matches_filters_and_permissions(app):
    import zipfile
    an, binh = Browser(app, AN), Browser(app, BINH)
    an.submit(title="Hóa đơn điện", amount="1.200.000")
    an.submit(title="Hợp đồng bảo trì")
    binh.submit(title="Chứng từ của Bình")
    response = an.get("/documents/export.xlsx?q=điện")
    assert response.status_code == 200
    assert response.mimetype.endswith("spreadsheetml.sheet")
    assert "attachment" in response.headers["Content-Disposition"]
    with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode("utf-8")
    assert "Hóa đơn điện" in sheet and "<v>1200000</v>" in sheet  # số tiền là ô số, Excel tính tổng được
    assert "Hợp đồng bảo trì" not in sheet
    assert "Chứng từ của Bình" not in sheet  # không xuất chứng từ người dùng không được xem
    assert Browser(app).get("/documents/export.xlsx").status_code == 302  # cần đăng nhập


def test_export_csv_matches_filters_permissions_and_blocks_formulas(app):
    an, binh = Browser(app, AN), Browser(app, BINH)
    an.submit(title="Hóa đơn điện", amount="1.200.000")
    an.submit(title="=1+1 hợp đồng bảo trì")
    binh.submit(title="Chứng từ của Bình")
    response = an.get("/documents/export.csv?q=điện")
    assert response.status_code == 200 and response.mimetype == "text/csv"
    assert "attachment" in response.headers["Content-Disposition"] and ".csv" in response.headers["Content-Disposition"]
    assert response.data.startswith(b"\xef\xbb\xbf")
    text = response.data.decode("utf-8-sig")
    assert "Hóa đơn điện" in text and "1200000" in text
    assert "bảo trì" not in text and "Chứng từ của Bình" not in text
    everything = an.get("/documents/export.csv").data.decode("utf-8-sig")
    assert "'=1+1 hợp đồng bảo trì" in everything and ",=1+1" not in everything  # công thức bị vô hiệu
    assert "Chứng từ của Bình" not in everything                          # không xuất chứng từ không được xem
    assert Browser(app).get("/documents/export.csv").status_code == 302   # cần đăng nhập
    assert "Xuất CSV" in an.get("/documents").get_data(as_text=True)


def test_report_csv_is_limited_to_admin_and_accountant(app):
    Browser(app, AN).submit()
    for email in (AN, CUONG):
        assert Browser(app, email).get("/reports/export.csv").status_code == 403
    response = Browser(app, ADMIN).get("/reports/export.csv")
    assert response.status_code == 200 and response.mimetype == "text/csv"
    assert "Bộ phận" in response.data.decode("utf-8-sig") and "Tổng" in response.data.decode("utf-8-sig")
    assert "Xuất CSV" in Browser(app, ADMIN).get("/reports").get_data(as_text=True)


def test_cancel_form_asks_for_confirmation_with_a_static_script(app):
    an = Browser(app, AN)
    doc_id = doc_id_of(an.submit())
    an.post(f"/documents/{doc_id}/withdraw", {"comment": "Rút lại"})
    page = an.get(f"/documents/{doc_id}").get_data(as_text=True)
    code = app.extensions["svc"].repo.get_document(doc_id)["code"]
    assert f'data-confirm="Hủy chứng từ {code}? Thao tác này không hoàn tác được."' in page
    assert 'src="/static/confirm.js"' in page and "onsubmit" not in page   # CSP: không script nội tuyến
    assert an.get("/static/confirm.js").status_code == 200


def test_new_document_form_previews_the_chosen_file_without_inline_script(app):
    browser = Browser(app, AN)
    page = browser.get("/documents/new").get_data(as_text=True)
    assert "data-preview" in page and 'data-max-bytes="10485760"' in page     # khớp giới hạn tải lên của máy chủ
    assert 'class="viewer viewer-compact" hidden data-viewer data-local' in page     # ẩn cho tới khi chọn tệp
    assert 'src="/static/viewer.js"' in page and 'src="/static/newdoc-preview.js"' in page
    assert "onchange" not in page and "onsubmit" not in page                 # CSP: không script nội tuyến
    assert 'data-act="zoom-in"' in page and "Tải xuống" not in page          # dùng chung khung xem nhưng không có tệp để tải
    for path in ("/static/viewer.js", "/static/newdoc-preview.js"):
        assert browser.get(path).status_code == 200
    assert "viewer:open" in browser.get("/static/viewer.js").get_data(as_text=True)
    # Trang chi tiết vẫn dựng khung xem từ cùng macro và vẫn có nút tải xuống
    doc_id = doc_id_of(browser.submit())
    detail = browser.get(f"/documents/{doc_id}").get_data(as_text=True)
    assert 'data-act="zoom-in"' in detail and f"/documents/{doc_id}/file/1" in detail and "data-local" not in detail


def test_preview_streams_pdf_only_to_allowed_users(app):
    doc_id = doc_id_of(Browser(app, AN).submit())
    response = Browser(app, CUONG).get(f"/documents/{doc_id}/file/1/preview")
    assert response.status_code == 200 and response.data == PDF
    assert response.mimetype == "application/pdf"
    assert "attachment" not in response.headers.get("Content-Disposition", "")
    assert response.headers["X-Frame-Options"] == "SAMEORIGIN"  # chỉ nhúng được trong chính ứng dụng
    assert response.headers["Cache-Control"] == "private, no-store"  # tệp chứng từ không nằm lại trong bộ nhớ đệm
    assert "default-src 'none'" in response.headers["Content-Security-Policy"]
    assert Browser(app, BINH).get(f"/documents/{doc_id}/file/1/preview").status_code == 403
    assert Browser(app, AN).get(f"/documents/{doc_id}/file/9/preview").status_code == 404
    assert Browser(app).get(f"/documents/{doc_id}/file/1/preview").status_code == 302  # cần đăng nhập
    page = Browser(app, CUONG).get(f"/documents/{doc_id}").get_data(as_text=True)
    assert f'data-src="/documents/{doc_id}/file/1/preview"' in page and 'data-kind="pdf"' in page
    # Trang thường vẫn cấm bị nhúng vào trang khác
    assert Browser(app, CUONG).get(f"/documents/{doc_id}").headers["X-Frame-Options"] == "DENY"


def test_detail_page_loads_viewer_without_inline_script(app):
    doc_id = doc_id_of(Browser(app, AN).submit())
    browser = Browser(app, AN)
    page = browser.get(f"/documents/{doc_id}").get_data(as_text=True)
    assert '<script type="module" src="/static/viewer.js"></script>' in page
    assert not re.search(r"<script(?![^>]*\bsrc=)", page)  # CSP chặn script nội tuyến: không được có
    assert "onclick=" not in page and "onload=" not in page
    assert browser.get("/static/viewer.js").status_code == 200
    pdfjs = browser.get("/static/vendor/pdfjs/pdf.min.mjs")
    assert pdfjs.status_code == 200 and "javascript" in pdfjs.mimetype  # module script cần đúng MIME
    assert browser.get("/static/vendor/pdfjs/pdf.worker.min.mjs").status_code == 200


def test_docx_preview_is_converted_and_sandboxed(app):
    doc_id = doc_id_of(Browser(app, AN).submit(content=make_docx(), filename="hop-dong.docx"))
    response = Browser(app, CUONG).get(f"/documents/{doc_id}/file/1/preview")
    assert response.status_code == 200 and response.mimetype == "text/html"
    body = response.get_data(as_text=True)
    assert "Hợp đồng bảo trì số 01" in body and "Ô A1" in body
    csp = response.headers["Content-Security-Policy"]
    assert "sandbox" in csp and "default-src 'none'" in csp and "script-src" not in csp
    assert response.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert response.headers["Cache-Control"] == "private, no-store"
    page = Browser(app, AN).get(f"/documents/{doc_id}").get_data(as_text=True)
    assert 'data-kind="docx"' in page and "Word (DOCX)" in page
    assert Browser(app, BINH).get(f"/documents/{doc_id}/file/1/preview").status_code == 403


def test_xlsx_preview_has_all_visible_sheets(app):
    doc_id = doc_id_of(Browser(app, AN).submit(content=make_xlsx(), filename="bang-ke.xlsx"))
    response = Browser(app, CUONG).get(f"/documents/{doc_id}/file/1/preview")
    body = response.get_data(as_text=True)
    assert response.status_code == 200 and "Tổng hợp" in body and "Chi tiết" in body
    assert "Điện tháng 11" in body and "<script" not in body
    assert 'data-kind="xlsx"' in Browser(app, AN).get(f"/documents/{doc_id}").get_data(as_text=True)


def test_image_preview_and_png_signature(app):
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 30
    doc_id = doc_id_of(Browser(app, AN).submit(content=png, filename="anh.png"))
    response = Browser(app, CUONG).get(f"/documents/{doc_id}/file/1/preview")
    assert response.status_code == 200 and response.mimetype == "image/png" and response.data == png
    assert 'data-kind="image"' in Browser(app, AN).get(f"/documents/{doc_id}").get_data(as_text=True)


def test_fake_or_macro_office_files_are_rejected_on_upload(app, repo):
    an = Browser(app, AN)
    for content, name, message in [
        (b"PK\x03\x04docx", "hop-dong.docx", "Tệp bị hỏng"),                      # chữ ký zip nhưng không phải zip
        (make_xlsx(), "doi-ten.docx", "không đúng định dạng"),                       # bảng tính đổi đuôi thành docx
        (make_docx(extra={"word/vbaProject.bin": b"x"}), "macro.docx", "macro"),      # mang macro
    ]:
        response = an.submit(content=content, filename=name)
        assert response.status_code == 400 and message in response.get_data(as_text=True)
    assert repo.list_documents() == []


def test_corrupt_stored_office_file_shows_a_friendly_error(app):
    doc_id = doc_id_of(Browser(app, AN).submit(content=make_docx(), filename="hop-dong.docx"))
    storage = app.extensions["svc"].storage
    meta = app.extensions["svc"].repo.get_document(doc_id)["versions"][0]
    storage.save(meta["object_name"], b"PK\x03\x04corrupt", meta["content_type"])  # hỏng sau khi lưu
    response = Browser(app, AN).get(f"/documents/{doc_id}/file/1/preview")
    assert response.status_code == 422 and "Không xem trước được" in response.get_data(as_text=True)
    assert "sandbox" in response.headers["Content-Security-Policy"]


def test_preview_survives_missing_storage_object(app, monkeypatch):
    doc_id = doc_id_of(Browser(app, AN).submit())

    def missing(name):
        raise FileNotFoundError(name)
    monkeypatch.setattr(app.extensions["svc"].storage, "read", missing)
    response = Browser(app, AN).get(f"/documents/{doc_id}/file/1/preview")
    assert response.status_code == 502 and "kho lưu trữ" in response.get_data(as_text=True)


def test_preview_cannot_cross_documents_by_changing_ids(app):
    """Đổi id chứng từ hoặc số phiên bản trên URL không đọc được tệp của chứng từ khác."""
    an, binh = Browser(app, AN), Browser(app, BINH)
    first = doc_id_of(an.submit(title="Chứng từ của An"))
    second = doc_id_of(binh.submit(title="Chứng từ của Bình", content=PDF + b"binh", filename="binh.pdf"))
    assert an.get(f"/documents/{second}/file/1/preview").status_code == 403
    assert binh.get(f"/documents/{first}/file/1/preview").status_code == 403
    assert an.get(f"/documents/{first}/file/2/preview").status_code == 404  # phiên bản của chứng từ khác không lộ
    assert an.get(f"/documents/{first}/file/1/preview").data == PDF
    assert an.get("/documents/khong-ton-tai/file/1/preview").status_code == 404
    assert Browser(app, ADMIN).get(f"/documents/{second}/file/1/preview").data.endswith(b"binh")


def test_old_versions_can_be_previewed(app):
    an, cuong = Browser(app, AN), Browser(app, CUONG)
    doc_id = doc_id_of(an.submit())
    cuong.post(f"/documents/{doc_id}/decision", {"action": "reject", "comment": "Thiếu dấu"})
    an.post(f"/documents/{doc_id}/resubmit",
            {"comment": "Đã sửa", "file": (io.BytesIO(PDF + b"v2"), "hoa-don-v2.pdf")})
    assert cuong.get(f"/documents/{doc_id}/file/1/preview").data == PDF
    assert cuong.get(f"/documents/{doc_id}/file/2/preview").data == PDF + b"v2"
    page = cuong.get(f"/documents/{doc_id}").get_data(as_text=True)        # mặc định phiên bản mới nhất
    assert 'aria-label="Xem trước phiên bản 1"' in page and "Đang xem" in page
    assert 'aria-label="Xem trước phiên bản 2"' not in page                  # phiên bản đang xem không có nút
    old = cuong.get(f"/documents/{doc_id}?v=1").get_data(as_text=True)
    assert f'data-src="/documents/{doc_id}/file/1/preview"' in old and 'aria-label="Xem trước phiên bản 2"' in old


def test_preview_is_written_to_the_audit_log_without_noise(app, repo, monkeypatch):
    from datetime import datetime, timezone
    from app import routes
    doc_id = doc_id_of(Browser(app, AN).submit())
    cuong = Browser(app, CUONG)
    now = datetime.now(timezone.utc)
    for _ in range(3):                                   # nhiều lần tải lại trong cùng khoảng thời gian
        assert cuong.get(f"/documents/{doc_id}/file/1/preview").status_code == 200
    views = [h for h in repo.list_audit(doc_id) if h["action"] == "preview"]
    assert len(views) == 1
    assert views[0]["actor"] == CUONG and views[0]["comment"] == "Phiên bản 1: hoa-don.pdf"
    assert views[0]["from_status"] == views[0]["to_status"] == wf.PENDING_L1  # không đổi trạng thái chứng từ
    monkeypatch.setattr(routes, "utcnow", lambda: now + timedelta(minutes=11))
    cuong.get(f"/documents/{doc_id}/file/1/preview")      # quá khoảng gộp: ghi dòng mới
    Browser(app, ADMIN).get(f"/documents/{doc_id}/file/1/preview")  # người khác: ghi riêng
    assert len([h for h in repo.list_audit(doc_id) if h["action"] == "preview"]) == 3
    assert repo.get_document(doc_id)["status"] == wf.PENDING_L1
    # Người không có quyền không để lại dấu vết xem; lượt xem không lẫn vào lịch sử xử lý
    Browser(app, BINH).get(f"/documents/{doc_id}/file/1/preview")
    assert len([h for h in repo.list_audit(doc_id) if h["action"] == "preview"]) == 3
    detail = cuong.get(f"/documents/{doc_id}").get_data(as_text=True)
    assert "Xem trước</strong>" not in detail
    assert "Xem trước" in Browser(app, ADMIN).get("/admin/audit").get_data(as_text=True)


def test_download_is_audited_and_hidden_from_history(app, repo, monkeypatch):
    doc_id = doc_id_of(Browser(app, AN).submit())
    cuong = Browser(app, CUONG)
    for _ in range(2):                                   # mỗi lượt tải là một hành động chủ ý, không gộp
        assert cuong.get(f"/documents/{doc_id}/file/1").status_code in (200, 302)
    downloads = [h for h in repo.list_audit(doc_id) if h["action"] == "download"]
    assert len(downloads) == 2 and downloads[0]["actor"] == CUONG
    assert downloads[0]["comment"] == "Phiên bản 1: hoa-don.pdf"
    assert downloads[0]["from_status"] == downloads[0]["to_status"] == wf.PENDING_L1
    Browser(app, BINH).get(f"/documents/{doc_id}/file/1")  # không có quyền: không để lại dấu vết
    assert len([h for h in repo.list_audit(doc_id) if h["action"] == "download"]) == 2
    assert "Tải xuống</strong>" not in cuong.get(f"/documents/{doc_id}").get_data(as_text=True)

    def broken(entry):
        raise RuntimeError("ghi nhật ký lỗi")
    monkeypatch.setattr(app.extensions["svc"].repo, "add_audit", broken)
    assert cuong.get(f"/documents/{doc_id}/file/1").status_code in (200, 302)  # lỗi ghi không chặn tải


@pytest.mark.parametrize("state, preview_code, message", [
    ("pending", 409, "đang được quét virus"),
    ("blocked", 423, "phát hiện mã độc"),
    ("unverified", 423, "không quét được"),
])
def test_unscanned_file_is_blocked_everywhere(app, repo, monkeypatch, state, preview_code, message):
    doc_id = doc_id_of(Browser(app, AN).submit())
    storage = app.extensions["svc"].storage
    monkeypatch.setattr(storage, "scan_status", lambda name: state)
    for who in (AN, CUONG, ADMIN):                       # kể cả quản trị viên cũng không mở được
        browser = Browser(app, who)
        for path in (f"/documents/{doc_id}/file/1/preview", f"/documents/{doc_id}/file/1"):
            response = browser.get(path)
            assert response.status_code == preview_code and message in response.get_data(as_text=True)
    page = Browser(app, CUONG).get(f"/documents/{doc_id}").get_data(as_text=True)
    assert message in page and "flash-error" in page
    # Tệp bị chặn không để lại dòng "xem trước" hay "tải xuống" trong nhật ký
    assert not [h for h in repo.list_audit(doc_id) if h["action"] in wf.ACCESS_ACTIONS]
    monkeypatch.setattr(storage, "scan_status", lambda name: "clean")
    assert Browser(app, CUONG).get(f"/documents/{doc_id}/file/1/preview").data == PDF  # quét xong là mở được
    assert "đang được quét" not in Browser(app, CUONG).get(f"/documents/{doc_id}").get_data(as_text=True)


def test_file_is_blocked_when_scan_result_cannot_be_read(app, monkeypatch):
    doc_id = doc_id_of(Browser(app, AN).submit())

    def broken(name):
        raise RuntimeError("không đọc được tag")
    monkeypatch.setattr(app.extensions["svc"].storage, "scan_status", broken)
    cuong = Browser(app, CUONG)
    for path in (f"/documents/{doc_id}/file/1/preview", f"/documents/{doc_id}/file/1"):
        response = cuong.get(path)
        assert response.status_code == 502 and "Không kiểm tra được kết quả quét" in response.get_data(as_text=True)
    assert cuong.get(f"/documents/{doc_id}").status_code == 200   # trang chi tiết vẫn mở được


def test_audit_page_filters_by_action(app):
    admin = Browser(app, ADMIN)
    doc_id = doc_id_of(Browser(app, AN).submit())
    cuong = Browser(app, CUONG)
    cuong.get(f"/documents/{doc_id}/file/1/preview")
    cuong.get(f"/documents/{doc_id}/file/1")

    def actions(query=""):
        page = admin.get("/admin/audit" + query).get_data(as_text=True)
        return {label for label in wf.ACTION_LABELS.values() if f"<td>{label}</td>" in page}

    assert actions() == {"Nộp chứng từ", "Xem trước", "Tải xuống"}
    assert actions("?action=download") == {"Tải xuống"}
    assert actions("?action=process") == {"Nộp chứng từ"}
    assert actions("?action=bay-ba") == {"Nộp chứng từ", "Xem trước", "Tải xuống"}  # giá trị lạ: như "Tất cả"
    assert "Không có thao tác nào khớp bộ lọc" in admin.get("/admin/audit?action=approve").get_data(as_text=True)
    assert Browser(app, AN).get("/admin/audit?action=download").status_code == 403


def test_audit_failure_does_not_block_preview(app, monkeypatch):
    doc_id = doc_id_of(Browser(app, AN).submit())

    def broken(entry):
        raise RuntimeError("ghi nhật ký lỗi")
    monkeypatch.setattr(app.extensions["svc"].repo, "add_audit", broken)
    response = Browser(app, CUONG).get(f"/documents/{doc_id}/file/1/preview")
    assert response.status_code == 200 and response.data == PDF


def test_dashboard_shows_amounts_chart_and_overdue(app, monkeypatch):
    from datetime import timedelta
    from app import routes
    an = Browser(app, AN)
    an.submit(title="Hóa đơn chờ lâu", amount="7.000.000")
    page = Browser(app, CUONG).get("/").get_data(as_text=True)
    assert "7.000.000 ₫" in page and "<svg" in page
    assert "Không có chứng từ nào chờ quá hạn" in page
    real_now = routes.utcnow()
    monkeypatch.setattr(routes, "utcnow", lambda: real_now + timedelta(days=5))
    page = Browser(app, CUONG).get("/").get_data(as_text=True)
    assert "Hóa đơn chờ lâu" in page and "5 ngày" in page


def test_admin_can_change_roles(app, repo):
    Browser(app, ADMIN).post("/admin/users", {"email": BINH, "name": "Trần Thị Bình",
                                              "role": "accountant",
                                              "department": "Tài chính - Kế toán"})
    assert repo.get_user(BINH)["role"] == "accountant"
    Browser(app, ADMIN).post("/admin/users", {"email": ADMIN, "role": "employee",
                                              "department": "Kinh doanh"})
    assert repo.get_user(ADMIN)["role"] == "admin"  # không tự hạ quyền


def envelope(event):
    data = base64.b64encode(json.dumps(event).encode()).decode()
    return {"message": {"data": data, "messageId": "m-1"}, "subscription": "s"}


def test_pubsub_endpoint_is_closed_on_the_web_service(app):
    assert app.test_client().post("/internal/pubsub", json=envelope({})).status_code == 404


def test_pubsub_push_is_idempotent(tmp_path):
    worker_app = create_app({"BACKEND": "local", "AUTH_MODE": "demo", "ENABLE_WORKER": True,
                             "DATA_DIR": str(tmp_path), "TESTING": True})
    repo = worker_app.extensions["svc"].repo
    repo.upsert_user({"email": CUONG, "name": "Cường", "role": "manager",
                      "department": "Kinh doanh"})
    event = {"id": "e1", "type": "document.submitted", "doc_id": "d1", "code": "CT-2026-0001",
             "title": "Hóa đơn", "department": "Kinh doanh", "submitter": AN,
             "status": wf.PENDING_L1, "actor": AN, "actor_name": "An", "comment": "",
             "at": "2026-11-16T03:00:00.000Z"}
    client = worker_app.test_client()
    for _ in range(3):  # Pub/Sub giao tin ít nhất một lần: có thể trùng
        assert client.post("/internal/pubsub", json=envelope(event)).status_code == 204
    assert len(repo.list_notifications(CUONG)) == 1
    # Tin hỏng được xác nhận để không bị giao lại mãi
    bad = {"message": {"data": "khong-phai-base64!!", "messageId": "m-2"}}
    assert client.post("/internal/pubsub", json=bad).status_code == 204


# --------------------------------------------------------------------------- đăng nhập mật khẩu
BOSS, NEW = "boss@congty.vn", "nv.moi@congty.vn"
BOOT = "ma-khoi-tao-test-0123456789"  # mã khởi tạo quản trị dùng trong test (>= 16 ký tự)


@pytest.fixture
def pw_app(tmp_path):
    return create_app({"BACKEND": "local", "AUTH_MODE": "password", "DATA_DIR": str(tmp_path),
                       "TESTING": True, "SECRET_KEY": "test", "ADMIN_EMAILS": [BOSS],
                       "ADMIN_BOOTSTRAP_CODE": BOOT})


def register(browser, email, password="matkhau-123", confirm=None, name="Người Mới", code=None):
    # Email quản trị mặc định kèm đúng mã khởi tạo; truyền `code` khác để thử trường hợp sai
    if code is None:
        code = BOOT if email == BOSS else ""
    return browser.post("/register", {"email": email, "name": name, "department": "Kỹ thuật",
                                      "password": password, "confirm": confirm or password,
                                      "bootstrap_code": code})


def pw_login(browser, email, password="matkhau-123"):
    return browser.post("/login", {"email": email, "password": password})


def test_password_mode_full_flow(pw_app):
    repo = pw_app.extensions["svc"].repo
    # Email trong ADMIN_EMAILS được kích hoạt ngay làm quản trị viên
    register(Browser(pw_app), BOSS, name="Sếp")
    assert repo.get_user(BOSS)["role"] == "admin" and repo.get_user(BOSS)["status"] == "active"

    # Nhân viên đăng ký: chờ duyệt, không đăng nhập được, mật khẩu không lưu dạng thô
    register(Browser(pw_app), NEW)
    stored = repo.get_user(NEW)
    assert stored["status"] == "pending" and stored["role"] == "employee"
    assert "matkhau-123" not in json.dumps(stored)
    staff = Browser(pw_app)
    pw_login(staff, NEW)
    assert staff.get("/").status_code == 302

    # Quản trị viên duyệt và cấp quyền trưởng bộ phận
    admin = Browser(pw_app)
    pw_login(admin, BOSS)
    assert NEW in admin.get("/admin/users").get_data(as_text=True)
    admin.post("/admin/users", {"email": NEW, "name": "Người Mới", "role": "manager",
                                "department": "Kỹ thuật", "action": "approve"})
    approved = repo.get_user(NEW)
    assert approved["status"] == "active" and approved["role"] == "manager"
    assert approved["password_hash"] == stored["password_hash"]  # không mất mật khẩu

    # Sau khi duyệt, nhân viên đăng nhập bằng email + mật khẩu là vào được
    staff = Browser(pw_app)
    assert pw_login(staff, NEW).headers["Location"].endswith("/")
    assert staff.get("/").status_code == 200

    # Khóa tài khoản: phiên đang mở mất quyền ngay
    admin.post("/admin/users", {"email": NEW, "action": "lock"})
    assert staff.get("/").status_code == 302


def test_password_login_rejects_bad_credentials(pw_app):
    register(Browser(pw_app), BOSS)
    b = Browser(pw_app)
    assert pw_login(b, BOSS, "sai-mat-khau").status_code == 200
    assert b.get("/").status_code == 302
    assert pw_login(b, "khong.co@congty.vn").status_code == 200
    assert b.get("/").status_code == 302


def test_registration_validation(pw_app):
    repo = pw_app.extensions["svc"].repo
    register(Browser(pw_app), NEW, password="ngan")
    assert repo.get_user(NEW) is None
    register(Browser(pw_app), NEW, password="matkhau-123", confirm="matkhau-456")
    assert repo.get_user(NEW) is None
    register(Browser(pw_app), NEW)
    original = repo.get_user(NEW)["password_hash"]
    register(Browser(pw_app), NEW, password="mat-khau-khac")  # không ghi đè tài khoản đã có
    assert repo.get_user(NEW)["password_hash"] == original


def test_employee_cannot_approve(pw_app):
    repo = pw_app.extensions["svc"].repo
    register(Browser(pw_app), BOSS)
    register(Browser(pw_app), NEW)
    admin = Browser(pw_app)
    pw_login(admin, BOSS)
    admin.post("/admin/users", {"email": NEW, "name": "Người Mới", "role": "employee",
                                "department": "Kỹ thuật", "action": "approve"})
    register(Browser(pw_app), "khac@congty.vn")
    staff = Browser(pw_app)
    pw_login(staff, NEW)
    response = staff.post("/admin/users", {"email": "khac@congty.vn", "role": "admin",
                                           "department": "Kỹ thuật", "action": "approve"})
    assert response.status_code == 403
    assert repo.get_user("khac@congty.vn")["status"] == "pending"


def test_register_page_is_closed_outside_password_and_demo_mode():
    app = create_app({"BACKEND": "local", "AUTH_MODE": "entra", "TESTING": True, "SECRET_KEY": "t"})
    assert app.test_client().get("/register").status_code == 404


# --------------------------------------------------------------------------- bảo mật đăng nhập
def test_admin_email_cannot_be_claimed_without_the_bootstrap_code(pw_app):
    repo = pw_app.extensions["svc"].repo
    for code in ("", "sai-ma-khoi-tao-0123456789", BOOT[:-1], BOOT + "x"):
        register(Browser(pw_app), BOSS, code=code)
        assert repo.get_user(BOSS) is None  # không tạo tài khoản, người triển khai vẫn đăng ký được sau
    register(Browser(pw_app), BOSS)  # đúng mã
    assert repo.get_user(BOSS)["role"] == "admin" and repo.get_user(BOSS)["status"] == "active"


def test_admin_registration_is_refused_when_no_bootstrap_code_is_configured(tmp_path):
    app = create_app({"BACKEND": "local", "AUTH_MODE": "password", "DATA_DIR": str(tmp_path),
                      "TESTING": True, "SECRET_KEY": "test", "ADMIN_EMAILS": [BOSS],
                      "ADMIN_BOOTSTRAP_CODE": ""})
    register(Browser(app), BOSS, code="")
    assert app.extensions["svc"].repo.get_user(BOSS) is None  # chưa cấu hình thì không ai nhận quyền


def test_bootstrap_code_does_not_make_other_emails_admin(pw_app):
    repo = pw_app.extensions["svc"].repo
    register(Browser(pw_app), NEW, code=BOOT)
    assert repo.get_user(NEW)["role"] == "employee" and repo.get_user(NEW)["status"] == "pending"


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_login_is_blocked_after_repeated_failures_then_recovers(pw_app):
    register(Browser(pw_app), BOSS)
    clock = FakeClock()
    for throttle in pw_app.extensions["throttles"].values():
        throttle.clock = clock
    attacker = Browser(pw_app)
    for _ in range(10):
        assert pw_login(attacker, BOSS, "sai-mat-khau").status_code == 200
    # Mật khẩu đúng cũng bị chặn trong lúc khóa: kẻ dò không biết đã đoán trúng hay chưa
    assert pw_login(attacker, BOSS).status_code == 429
    assert attacker.get("/").status_code == 302
    clock.now += 15 * 60 + 1
    assert pw_login(attacker, BOSS).status_code == 302
    assert attacker.get("/").status_code == 200


def test_successful_login_clears_the_failure_count(pw_app):
    register(Browser(pw_app), BOSS)
    b = Browser(pw_app)
    for _ in range(9):
        pw_login(b, BOSS, "sai-mat-khau")
    assert pw_login(b, BOSS).status_code == 302  # lần thứ 10 đúng: chưa bị chặn
    b2 = Browser(pw_app)
    for _ in range(9):  # đếm lại từ 0, nên 9 lần sai nữa vẫn chưa bị chặn
        assert pw_login(b2, BOSS, "sai-mat-khau").status_code == 200


def test_unknown_email_failures_are_counted_too(pw_app):
    b = Browser(pw_app)
    for _ in range(10):
        assert pw_login(b, "khong.co@congty.vn", "mat-khau-bat-ky").status_code == 200
    assert pw_login(b, "khong.co@congty.vn").status_code == 429  # không lộ email nào có tài khoản


def test_registration_is_limited_per_ip(pw_app):
    repo = pw_app.extensions["svc"].repo
    b = Browser(pw_app)
    for i in range(10):
        register(b, f"nv{i}@congty.vn")
    assert register(b, "nv-qua-han@congty.vn").status_code == 429
    assert repo.get_user("nv-qua-han@congty.vn") is None


def test_overlong_passwords_are_refused(pw_app):
    repo = pw_app.extensions["svc"].repo
    register(Browser(pw_app), NEW, password="a" * 129)
    assert repo.get_user(NEW) is None
    register(Browser(pw_app), BOSS)
    b = Browser(pw_app)
    assert pw_login(b, BOSS, "a" * 5000).status_code == 200  # bị từ chối, không băm chuỗi khổng lồ
    assert b.get("/").status_code == 302


def test_throttle_uses_the_forwarded_client_ip_behind_a_proxy(tmp_path):
    app = create_app({"BACKEND": "local", "AUTH_MODE": "password", "DATA_DIR": str(tmp_path),
                      "TESTING": True, "SECRET_KEY": "test", "ADMIN_EMAILS": [BOSS],
                      "ADMIN_BOOTSTRAP_CODE": BOOT, "TRUST_PROXY": True})
    app.extensions["throttles"]["login_ip"].limit = 3  # hạ giới hạn cho test nhanh (scrypt tốn CPU)

    def attempt(ip, n):
        client = app.test_client()
        client.get("/login", headers={"X-Forwarded-For": ip})
        with client.session_transaction() as session:
            token = session["csrf"]
        return client.post("/login", data={"csrf_token": token, "email": f"x{n}@congty.vn",
                                           "password": "mat-khau-bat-ky"},
                           headers={"X-Forwarded-For": ip}, environ_base={"REMOTE_ADDR": "10.0.0.1"})

    for n in range(3):
        assert attempt("203.0.113.7", n).status_code == 200
    assert attempt("203.0.113.7", 4).status_code == 429   # IP thật bị chặn
    assert attempt("203.0.113.8", 5).status_code == 200   # IP khác sau cùng một proxy thì không


def test_entra_identity_uses_upn_and_ignores_the_unverified_email_claim():
    from app import auth
    assert auth.entra_email({"preferred_username": "An@Congty.vn", "email": "admin@congty.vn"}) == "an@congty.vn"
    assert auth.entra_email({"email": "admin@congty.vn"}) == ""  # chỉ có claim email: từ chối
    assert auth.entra_email({"preferred_username": "khong-phai-email"}) == ""


# --------------------------------------------------------------------------- rút lại chứng từ
def test_submitter_withdraws_a_pending_document_and_the_manager_is_told(app, repo):
    doc_id = doc_id_of(Browser(app, AN).submit())
    Browser(app, CUONG).post(f"/documents/{doc_id}/withdraw", {"comment": "Không phải của tôi"})
    assert repo.get_document(doc_id)["status"] == wf.PENDING_L1  # người khác không rút được

    an = Browser(app, AN)
    assert "Rút lại chứng từ" in an.get(f"/documents/{doc_id}").get_data(as_text=True)
    an.post(f"/documents/{doc_id}/withdraw", {"comment": "Nhầm số tiền"})
    assert repo.get_document(doc_id)["status"] == wf.WITHDRAWN
    assert [h["action"] for h in repo.list_audit(doc_id)] == ["submit", "withdraw"]
    assert any("rút lại" in n["message"] for n in repo.list_notifications(CUONG))
    assert "Đã rút lại" in an.get("/").get_data(as_text=True)  # thẻ trạng thái mới trên tổng quan

    # Đã rút thì không duyệt được nữa, nhưng người nộp sửa và nộp lại được
    Browser(app, CUONG).post(f"/documents/{doc_id}/decision", {"action": "approve"})
    assert repo.get_document(doc_id)["status"] == wf.WITHDRAWN
    an.post(f"/documents/{doc_id}/resubmit",
            {"comment": "Đã sửa", "file": (io.BytesIO(PDF + b"v2"), "hoa-don-v2.pdf")})
    doc = repo.get_document(doc_id)
    assert doc["status"] == wf.PENDING_L1 and len(doc["versions"]) == 2


def test_decided_documents_cannot_be_withdrawn(app, repo):
    doc_id = doc_id_of(Browser(app, AN).submit())
    Browser(app, CUONG).post(f"/documents/{doc_id}/decision", {"action": "approve"})
    an = Browser(app, AN)
    assert "Rút lại chứng từ" not in an.get(f"/documents/{doc_id}").get_data(as_text=True)
    an.post(f"/documents/{doc_id}/withdraw", {})
    assert repo.get_document(doc_id)["status"] == wf.APPROVED


# --------------------------------------------------------------------------- hủy chứng từ
def reject_document(app, submitter=AN):
    doc_id = doc_id_of(Browser(app, submitter).submit())
    Browser(app, CUONG).post(f"/documents/{doc_id}/decision",
                             {"action": "reject", "comment": "Thiếu hóa đơn gốc"})
    return doc_id


def test_submitter_cancels_a_rejected_document_and_it_stays_on_record(app, repo):
    doc_id = reject_document(app)
    an = Browser(app, AN)
    assert "Hủy chứng từ" in an.get(f"/documents/{doc_id}").get_data(as_text=True)
    an.post(f"/documents/{doc_id}/cancel", {"comment": "Không cần nữa"})
    doc = repo.get_document(doc_id)
    assert doc["status"] == wf.CANCELLED  # không bị xóa
    assert [h["action"] for h in repo.list_audit(doc_id)] == ["submit", "reject", "cancel"]
    assert repo.list_audit(doc_id)[-1]["comment"] == "Không cần nữa"
    page = an.get(f"/documents/{doc_id}").get_data(as_text=True)
    assert "Đã hủy" in page and "Hủy chứng từ" not in page and "Nộp lại" not in page
    assert doc_id in [d["id"] for d in repo.list_documents(submitter=AN)]
    assert "Đã hủy" in an.get("/").get_data(as_text=True)  # thẻ trạng thái trên tổng quan


def test_cancelled_document_cannot_be_resubmitted_or_decided(app, repo):
    doc_id = reject_document(app)
    an = Browser(app, AN)
    an.post(f"/documents/{doc_id}/cancel", {"comment": "Không cần nữa"})
    an.post(f"/documents/{doc_id}/resubmit",
            {"comment": "Thử lại", "file": (io.BytesIO(PDF + b"v2"), "v2.pdf")})
    Browser(app, CUONG).post(f"/documents/{doc_id}/decision", {"action": "approve"})
    doc = repo.get_document(doc_id)
    assert doc["status"] == wf.CANCELLED and len(doc["versions"]) == 1


def test_cancel_needs_a_reason_and_the_submitter(app, repo):
    doc_id = reject_document(app)
    an = Browser(app, AN)
    an.post(f"/documents/{doc_id}/cancel", {"comment": "  "})
    assert repo.get_document(doc_id)["status"] == wf.REJECTED  # thiếu lý do
    for other in (CUONG, HOA, ADMIN):
        Browser(app, other).post(f"/documents/{doc_id}/cancel", {"comment": "Hủy hộ"})
    assert repo.get_document(doc_id)["status"] == wf.REJECTED  # không phải người nộp
    assert "Hủy chứng từ" not in Browser(app, CUONG).get(f"/documents/{doc_id}").get_data(as_text=True)


def test_pending_document_must_be_withdrawn_before_it_can_be_cancelled(app, repo):
    doc_id = doc_id_of(Browser(app, AN).submit())
    an = Browser(app, AN)
    an.post(f"/documents/{doc_id}/cancel", {"comment": "Hủy luôn"})
    assert repo.get_document(doc_id)["status"] == wf.PENDING_L1
    an.post(f"/documents/{doc_id}/withdraw", {})
    an.post(f"/documents/{doc_id}/cancel", {"comment": "Không nộp lại"})
    assert repo.get_document(doc_id)["status"] == wf.CANCELLED


def test_cancelling_sends_no_notification(app, repo):
    doc_id = reject_document(app)
    before = [len(repo.list_notifications(e)) for e in (AN, CUONG, HOA, ADMIN)]
    Browser(app, AN).post(f"/documents/{doc_id}/cancel", {"comment": "Không cần nữa"})
    assert [len(repo.list_notifications(e)) for e in (AN, CUONG, HOA, ADMIN)] == before


# --------------------------------------------------------------------------- báo cáo
def test_reports_are_limited_to_admin_and_accountant(app):
    Browser(app, AN).submit(amount="7.000.000")
    for email in (AN, CUONG):
        assert Browser(app, email).get("/reports").status_code == 403
        assert Browser(app, email).get("/reports/export.xlsx").status_code == 403
    page = Browser(app, HOA).get("/reports").get_data(as_text=True)
    assert "Theo bộ phận" in page and "Theo tháng" in page and "7.000.000" in page
    assert Browser(app, ADMIN).get("/reports?year=khong-phai-so").status_code == 200


def test_report_export_is_a_spreadsheet(app):
    Browser(app, AN).submit()
    response = Browser(app, ADMIN).get("/reports/export.xlsx")
    assert response.status_code == 200 and response.data.startswith(b"PK")
    assert "spreadsheetml" in response.mimetype


# --------------------------------------------------------------------------- quản lý mật khẩu
def test_user_changes_their_own_password(pw_app):
    register(Browser(pw_app), BOSS)
    b = Browser(pw_app)
    pw_login(b, BOSS)
    new = {"password": "matkhau-moi-456", "confirm": "matkhau-moi-456"}
    assert b.post("/account/password", {"current": "sai-mat-khau", **new}).status_code == 200
    assert b.post("/account/password", {"current": "matkhau-123", **new}).status_code == 302
    assert pw_login(Browser(pw_app), BOSS).status_code == 200  # mật khẩu cũ hết hiệu lực
    assert pw_login(Browser(pw_app), BOSS, "matkhau-moi-456").status_code == 302


def test_change_password_page_exists_only_in_password_mode(app):
    assert Browser(app, AN).get("/account/password").status_code == 404


def test_admin_adds_a_user_with_a_temporary_password(pw_app):
    repo = pw_app.extensions["svc"].repo
    register(Browser(pw_app), BOSS)
    admin = Browser(pw_app)
    pw_login(admin, BOSS)
    form = {"email": NEW, "name": "Người Mới", "role": "accountant",
            "department": "Tài chính - Kế toán", "action": "save"}
    admin.post("/admin/users", form)  # thiếu mật khẩu tạm: không tạo tài khoản dùng không được
    assert repo.get_user(NEW) is None
    admin.post("/admin/users", {**form, "password": "ngan"})
    assert repo.get_user(NEW) is None
    admin.post("/admin/users", {**form, "password": "mat-khau-tam-1"})
    user = repo.get_user(NEW)
    assert user["role"] == "accountant" and user["status"] == "active"
    assert user["approved_by"] == BOSS
    assert pw_login(Browser(pw_app), NEW, "mat-khau-tam-1").status_code == 302


def test_admin_resets_a_forgotten_password(pw_app):
    repo = pw_app.extensions["svc"].repo
    register(Browser(pw_app), BOSS)
    register(Browser(pw_app), NEW)
    admin = Browser(pw_app)
    pw_login(admin, BOSS)
    base = {"email": NEW, "name": "Người Mới", "role": "employee", "department": "Kỹ thuật"}
    admin.post("/admin/users", {**base, "action": "approve"})
    admin.post("/admin/users", {**base, "action": "save", "password": "dat-lai-789"})
    assert pw_login(Browser(pw_app), NEW, "dat-lai-789").status_code == 302
    assert pw_login(Browser(pw_app), NEW).status_code == 200  # mật khẩu cũ không còn dùng được
    # Lưu vai trò mà để trống ô mật khẩu thì không đụng tới mật khẩu
    stored = repo.get_user(NEW)["password_hash"]
    admin.post("/admin/users", {**base, "action": "save", "password": ""})
    assert repo.get_user(NEW)["password_hash"] == stored


# ---------------------------------------------------------------- email thông báo
def test_notification_is_emailed_to_the_recipient(app, repo):
    app.extensions["svc"].mailer = mailer = FakeMailer()
    resp = Browser(app, AN).submit()
    assert resp.status_code == 302
    [mail] = mailer.sent
    assert mail["to"] == CUONG
    assert "cần bạn duyệt" in mail["subject"]
    [note] = repo.list_notifications(CUONG)
    assert note["message"] in mail["body"]  # cùng nội dung với thông báo trong ứng dụng


def test_failing_mailer_does_not_break_submission(app, repo):
    app.extensions["svc"].mailer = FakeMailer(fail=True)
    resp = Browser(app, AN).submit()
    assert resp.status_code == 302
    assert len(repo.list_notifications(CUONG)) == 1  # thông báo trong ứng dụng vẫn được lưu


# ---------------------------------------------------------------- quên mật khẩu
def reset_path(mail):
    match = re.search(r"https?://[^\s/]+(/reset-password/\S+)", mail["body"])
    assert match, mail["body"]
    return match.group(1)


def forgot(browser, email):
    return browser.post("/forgot-password", {"email": email})


@pytest.fixture
def mail_app(pw_app):
    pw_app.extensions["svc"].mailer = FakeMailer()
    register(Browser(pw_app), BOSS, name="Sếp")
    return pw_app


def test_forgot_password_emails_a_link_that_sets_a_new_password(mail_app):
    mailer = mail_app.extensions["svc"].mailer
    assert forgot(Browser(mail_app), BOSS).status_code == 302
    [mail] = mailer.sent
    assert mail["to"] == BOSS and "Đặt lại mật khẩu" in mail["subject"]
    path = reset_path(mail)
    page = Browser(mail_app)
    assert page.get(path).status_code == 200
    resp = page.post(path, {"password": "mat-khau-moi-1", "confirm": "mat-khau-moi-1"})
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/login")
    assert pw_login(Browser(mail_app), BOSS, "matkhau-123").status_code == 200  # mật khẩu cũ bị từ chối
    assert pw_login(Browser(mail_app), BOSS, "mat-khau-moi-1").status_code == 302


def test_reset_link_works_only_once(mail_app):
    mailer = mail_app.extensions["svc"].mailer
    forgot(Browser(mail_app), BOSS)
    path = reset_path(mailer.sent[0])
    first = Browser(mail_app).post(path, {"password": "mat-khau-moi-1", "confirm": "mat-khau-moi-1"})
    assert first.status_code == 302
    second = Browser(mail_app).post(path, {"password": "mat-khau-moi-2", "confirm": "mat-khau-moi-2"})
    assert second.status_code == 200 and "không hợp lệ" in second.get_data(as_text=True)
    assert pw_login(Browser(mail_app), BOSS, "mat-khau-moi-2").status_code == 200


def test_reset_link_expires(mail_app, monkeypatch):
    from app import routes
    mailer = mail_app.extensions["svc"].mailer
    forgot(Browser(mail_app), BOSS)
    path = reset_path(mailer.sent[0])
    real_now = routes.utcnow()
    monkeypatch.setattr(routes, "utcnow", lambda: real_now + timedelta(minutes=31))
    resp = Browser(mail_app).post(path, {"password": "mat-khau-moi-1", "confirm": "mat-khau-moi-1"})
    assert resp.status_code == 200 and "hết hạn" in resp.get_data(as_text=True)
    assert pw_login(Browser(mail_app), BOSS, "mat-khau-moi-1").status_code == 200  # chưa đổi


def test_new_reset_request_invalidates_the_previous_link(mail_app):
    mailer = mail_app.extensions["svc"].mailer
    forgot(Browser(mail_app), BOSS)
    forgot(Browser(mail_app), BOSS)
    old, new = (reset_path(m) for m in mailer.sent)
    assert old != new
    resp = Browser(mail_app).post(old, {"password": "mat-khau-moi-1", "confirm": "mat-khau-moi-1"})
    assert resp.status_code == 200
    assert Browser(mail_app).post(new, {"password": "mat-khau-moi-1",
                                        "confirm": "mat-khau-moi-1"}).status_code == 302


def test_wrong_confirmation_keeps_the_link_usable(mail_app):
    mailer = mail_app.extensions["svc"].mailer
    forgot(Browser(mail_app), BOSS)
    path = reset_path(mailer.sent[0])
    page = Browser(mail_app)
    bad = page.post(path, {"password": "mat-khau-moi-1", "confirm": "khac-hoan-toan"})
    assert bad.status_code == 200 and "không khớp" in bad.get_data(as_text=True)
    assert page.post(path, {"password": "ngan", "confirm": "ngan"}).status_code == 200
    ok = page.post(path, {"password": "mat-khau-moi-1", "confirm": "mat-khau-moi-1"})
    assert ok.status_code == 302


def test_forgot_password_does_not_reveal_which_emails_exist(mail_app):
    repo = mail_app.extensions["svc"].repo
    mailer = mail_app.extensions["svc"].mailer
    register(Browser(mail_app), NEW)  # đang chờ duyệt, chưa dùng được
    mailer.sent.clear()  # bỏ email báo admin có người đăng ký
    answers = []
    for email in (BOSS, "khong-ton-tai@congty.vn", NEW):
        resp = forgot(Browser(mail_app), email)
        answers.append((resp.status_code, resp.headers["Location"]))
        with Browser(mail_app).client.session_transaction():
            pass
    assert len(set(answers)) == 1
    assert [m["to"] for m in mailer.sent] == [BOSS]  # chỉ tài khoản đang hoạt động nhận email
    assert repo.get_user(NEW)["status"] == "pending"


def test_forgot_password_is_rate_limited_per_email(mail_app):
    mailer = mail_app.extensions["svc"].mailer
    statuses = [forgot(Browser(mail_app), BOSS).status_code for _ in range(4)]
    assert statuses == [302, 302, 302, 429]
    assert len(mailer.sent) == 3  # lần thứ 4 không gửi thêm email


def test_reset_link_uses_the_configured_public_url_not_the_host_header(mail_app):
    mail_app.config["PUBLIC_BASE_URL"] = "https://chungtu.example.com"
    mailer = mail_app.extensions["svc"].mailer
    client = mail_app.test_client()
    evil = {"Host": "ke-tan-cong.example"}
    # Cookie phiên gắn với tên miền nên toàn bộ luồng phải đi qua cùng header Host giả
    form = client.get("/forgot-password", headers=evil).get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', form).group(1)
    client.post("/forgot-password", data={"csrf_token": token, "email": BOSS}, headers=evil)
    assert mailer.sent[0]["body"].count("https://chungtu.example.com/reset-password/") == 1
    assert "ke-tan-cong" not in mailer.sent[0]["body"]


def test_mail_failure_on_forgot_password_gives_the_same_answer(mail_app):
    mail_app.extensions["svc"].mailer = FakeMailer(fail=True)
    resp = forgot(Browser(mail_app), BOSS)
    assert resp.status_code == 302  # không lộ lỗi hay việc email có tồn tại


def test_forgot_password_is_disabled_without_mail(tmp_path):
    app = create_app({"BACKEND": "local", "AUTH_MODE": "password", "DATA_DIR": str(tmp_path),
                      "TESTING": True, "SECRET_KEY": "test", "ADMIN_EMAILS": [BOSS],
                      "ADMIN_BOOTSTRAP_CODE": BOOT, "MAIL_BACKEND": "none"})
    page = Browser(app)
    assert page.get("/forgot-password").status_code == 404
    assert page.get("/reset-password/abc").status_code == 404
    assert "Quên mật khẩu" not in page.get("/login").get_data(as_text=True)


def test_login_page_links_to_forgot_password_when_mail_is_on(mail_app):
    assert "Quên mật khẩu" in Browser(mail_app).get("/login").get_data(as_text=True)


def test_reset_page_does_not_leak_the_token_through_referrer(mail_app):
    resp = Browser(mail_app).get("/reset-password/abc")
    assert resp.headers["Referrer-Policy"] == "no-referrer"
    assert "no-store" in resp.headers["Cache-Control"]


def test_reset_clears_the_login_lockout(mail_app):
    mailer = mail_app.extensions["svc"].mailer
    for _ in range(10):
        pw_login(Browser(mail_app), BOSS, "sai-mat-khau")
    assert pw_login(Browser(mail_app), BOSS).status_code == 429
    forgot(Browser(mail_app), BOSS)
    path = reset_path(mailer.sent[0])
    Browser(mail_app).post(path, {"password": "mat-khau-moi-1", "confirm": "mat-khau-moi-1"})
    assert pw_login(Browser(mail_app), BOSS, "mat-khau-moi-1").status_code == 302


# --------------------------------------------------------------------------- đăng nhập demo bằng mật khẩu giả
@pytest.mark.parametrize("email, name, role_label", [
    (AN, "Nguyễn Văn An", "Nhân viên"),
    (CUONG, "Lê Minh Cường", "Trưởng bộ phận"),
    (HOA, "Vũ Thị Hoa", "Kế toán trưởng"),
    (ADMIN, "Quản trị viên", "Quản trị viên"),
])
def test_demo_login_with_typed_email_and_password_opens_that_users_page(app, email, name, role_label):
    browser = Browser(app)
    response = browser.post("/login", {"email": email, "password": DEMO_PASSWORDS[email]})
    assert response.status_code == 302 and response.headers["Location"].endswith("/")
    page = browser.get("/").get_data(as_text=True)
    assert name in page  # thanh bên hiện đúng người vừa đăng nhập
    with browser.client.session_transaction() as session:
        assert session["email"] == email


def test_demo_login_accepts_email_with_different_case_and_spaces(app):
    browser = Browser(app)
    response = browser.post("/login", {"email": f"  {AN.upper()} ", "password": DEMO_PASSWORDS[AN]})
    assert response.status_code == 302
    with browser.client.session_transaction() as session:
        assert session["email"] == AN


@pytest.mark.parametrize("email, password", [
    (AN, "sai-mat-khau"),                 # sai mật khẩu
    (AN, DEMO_PASSWORDS[CUONG]),          # mật khẩu của người khác
    (AN, ""),                             # bỏ trống
    ("khong.co@example.com", "An@12345"),  # email không tồn tại
])
def test_demo_login_rejects_wrong_credentials(app, email, password):
    browser = Browser(app)
    response = browser.post("/login", {"email": email, "password": password})
    assert response.status_code == 200 and "Email hoặc mật khẩu không đúng" in response.get_data(as_text=True)
    with browser.client.session_transaction() as session:
        assert "email" not in session
    assert browser.get("/").status_code == 302  # vẫn phải đăng nhập


def test_demo_login_page_is_a_plain_email_password_form_without_listing_accounts(app):
    page = Browser(app).get("/login").get_data(as_text=True)
    assert 'name="email"' in page and 'name="password"' in page and "data-reveal" in page
    for email, password in DEMO_PASSWORDS.items():
        assert email not in page and password not in page  # trang đăng nhập không lộ tài khoản hay mật khẩu
    assert "user-card" not in page and "data-demo" not in page
    assert not re.search(r"<script(?![^>]*\bsrc=)", page) and "onclick=" not in page  # CSP: không script nội tuyến


def test_demo_passwords_are_valid_for_password_mode_too():
    from app import auth
    assert set(DEMO_PASSWORDS) == {email for email, *_ in __import__("app.services", fromlist=["DEMO_USERS"]).DEMO_USERS}
    assert all(auth.MIN_PASSWORD_LENGTH <= len(p) <= auth.MAX_PASSWORD_LENGTH for p in DEMO_PASSWORDS.values())


def test_demo_mode_register_then_login_waits_for_approval(app):
    page = app.test_client()
    assert "/register" in page.get("/login").get_data(as_text=True)
    browser = Browser(app)
    form = {"email": "moi@congty.vn", "name": "Người Mới", "department": wf.DEPARTMENTS[0],
            "password": "Matkhau123", "confirm": "Matkhau123"}
    assert browser.post("/register", data=form).status_code == 302
    pending = browser.post("/login", data={"email": "moi@congty.vn", "password": "Matkhau123"})
    assert "chờ quản trị viên duyệt" in pending.get_data(as_text=True)
    app.extensions["svc"].repo.upsert_user({**app.extensions["svc"].repo.get_user("moi@congty.vn"), "status": "active"})
    assert browser.post("/login", data={"email": "moi@congty.vn", "password": "Matkhau123"}).status_code == 302


def test_demo_mode_forgot_password_link_and_page(app):
    page = app.test_client()
    assert "/forgot-password" in page.get("/login").get_data(as_text=True)
    assert page.get("/forgot-password").status_code == 200


def test_demo_mode_forgot_password_resets_demo_user(app):
    sent = []
    app.extensions["svc"].mailer = type("M", (), {"send": lambda self, to, sub, body: sent.append(body)})()
    browser = Browser(app)
    browser.post("/forgot-password", data={"email": "an.nguyen@example.com"})
    path = re.search(r"http\S*(/reset-password/\S+)", sent[0]).group(1)
    browser.post(path, data={"password": "MoiMoi1234", "confirm": "MoiMoi1234"})
    assert browser.post("/login", data={"email": "an.nguyen@example.com", "password": "MoiMoi1234"}).status_code == 302


def test_register_ignores_posted_department_and_admin_assigns_it(pw_app):
    browser = Browser(pw_app)
    assert register(browser, "moi@congty.vn").status_code == 302
    assert 'name="department"' not in browser.client.get("/register").get_data(as_text=True)
    user = pw_app.extensions["svc"].repo.get_user("moi@congty.vn")
    assert user["department"] == wf.DEPARTMENTS[0] and user["department"] != "Kỹ thuật"


def test_registration_notifies_admins_by_email_and_nav_badge(pw_app):
    assert register(Browser(pw_app), BOSS).status_code == 302   # quản trị viên đầu tiên
    mailer = FakeMailer()
    pw_app.extensions["svc"].mailer = mailer
    assert register(Browser(pw_app), "moi@congty.vn").status_code == 302
    assert [m["to"] for m in mailer.sent] == [BOSS]
    assert "moi@congty.vn" in mailer.sent[0]["body"] and "/admin/users" in mailer.sent[0]["body"]
    pw_app.extensions["svc"].mailer = FakeMailer(fail=True)
    assert register(Browser(pw_app), "hai@congty.vn").status_code == 302  # lỗi email không chặn đăng ký
    admin = Browser(pw_app)
    admin.post("/login", {"email": BOSS, "password": "matkhau-123"})
    home = admin.client.get("/").get_data(as_text=True)
    assert 'aria-label="2 tài khoản chờ duyệt"' in home
    assert "Có 2 nhân viên mới đăng ký đang chờ duyệt" in home


def test_demo_mode_admin_sees_pending_registration_and_approves(app):
    guest = Browser(app)
    guest.post("/register", {"email": "moi@congty.vn", "name": "Người Mới", "password": "Matkhau123",
                             "confirm": "Matkhau123"})
    admin = Browser(app, "admin@example.com")
    page = admin.client.get("/admin/users").get_data(as_text=True)
    assert "Đăng ký chờ duyệt (1)" in page and "moi@congty.vn" in page and "Người Mới" in page
    admin.post("/admin/users", {"email": "moi@congty.vn", "name": "Người Mới", "role": "employee",
                                "department": "Kỹ thuật", "action": "approve"})
    user = app.extensions["svc"].repo.get_user("moi@congty.vn")
    assert user["status"] == "active" and user["department"] == "Kỹ thuật"
    assert guest.post("/login", {"email": "moi@congty.vn", "password": "Matkhau123"}).status_code == 302


def test_accounting_fields_are_stored_shown_and_vat_counts_toward_threshold(app, repo):
    an = Browser(app, AN)
    response = an.submit(amount="19.000.000", vat_rate="10", invoice_number="777", partner_tax_code="0101234567-001")
    doc = repo.get_document(doc_id_of(response))
    assert doc["amount_before_tax"] == 19_000_000 and doc["vat_amount"] == 1_900_000
    assert doc["amount"] == 20_900_000  # tổng thanh toán quyết định hạn mức duyệt cấp 2
    assert doc["doc_date"] == "2026-01-15" and doc["partner_tax_code"] == "0101234567-001"
    assert repo.list_audit(doc["id"])[0]["comment"].startswith("Người nộp cam kết")
    page = an.get(f"/documents/{doc['id']}").get_data(as_text=True)
    assert "Tổng thanh toán" in page and "Hai mươi triệu chín trăm nghìn đồng" in page
    assert "15/01/2026" in page and "MST 0101234567-001" in page and "1C26TAA" in page
    Browser(app, CUONG).post(f"/documents/{doc['id']}/decision", {"action": "approve"})
    assert repo.get_document(doc["id"])["status"] == wf.PENDING_L2  # 19 triệu + VAT vượt ngưỡng 20 triệu


def test_same_invoice_cannot_be_submitted_twice(app, repo):
    assert Browser(app, AN).submit(invoice_number="555").status_code == 302
    before = len(repo.list_documents())
    again = Browser(app, BINH).submit(invoice_number="555")  # người khác, bộ phận khác vẫn bị chặn
    assert again.status_code == 400
    assert "đã được nộp ở chứng từ CT-" in again.get_data(as_text=True)
    assert len(repo.list_documents()) == before
    assert Browser(app, BINH).submit(invoice_number="555", partner_tax_code="0309999999").status_code == 302


@pytest.mark.parametrize("fields, message", [
    ({"attest": ""}, "xác nhận cam kết"),
    ({"doc_date": ""}, "Ngày chứng từ"),
    ({"partner_tax_code": "123"}, "Mã số thuế"),
    ({"invoice_number": ""}, "Số hóa đơn"),
])
def test_submission_without_required_accounting_info_is_refused(app, repo, fields, message):
    response = Browser(app, AN).submit(**fields)
    assert response.status_code == 400 and message in response.get_data(as_text=True)
    assert repo.list_documents() == []


def test_submission_is_refused_when_no_one_could_approve_it(app, repo):
    """Không nhận chứng từ sẽ bị treo: thiếu trưởng bộ phận hoặc thiếu kế toán trưởng khác."""
    admin = Browser(app, ADMIN)
    # Mọi bộ phận trong dữ liệu mẫu đều có trưởng bộ phận nên chứng từ của quản trị viên được nhận
    assert admin.submit().status_code == 302
    before = len(repo.list_documents())

    admin.post("/admin/users", {"email": CUONG, "action": "lock"})
    refused = Browser(app, AN).submit()
    assert refused.status_code == 400
    assert "Bộ phận Kinh doanh chưa có trưởng bộ phận" in refused.get_data(as_text=True)
    assert len(repo.list_documents()) == before  # không tạo chứng từ treo

    hoa = Browser(app, HOA)
    big = hoa.submit(amount="25.000.000")
    assert big.status_code == 400 and "kế toán trưởng nào khác" in big.get_data(as_text=True)
    small = hoa.submit(amount="2.000.000")  # trưởng bộ phận Tài chính - Kế toán duyệt cấp 1 là đủ
    assert small.status_code == 302
    assert repo.get_document(doc_id_of(small))["status"] == wf.PENDING_L1


def test_demo_mode_locked_account_is_signed_out_and_cannot_log_in(app):
    """Nút Khóa có ở chế độ demo thì phải có tác dụng: mất quyền ngay và không đăng nhập lại được."""
    an = Browser(app, AN)
    assert an.get("/").status_code == 200
    admin = Browser(app, "admin@example.com")
    admin.post("/admin/users", {"email": AN, "action": "lock"})
    assert an.get("/").status_code == 302  # phiên đang mở mất quyền ở request kế tiếp
    blocked = Browser(app).post("/login", {"email": AN, "password": DEMO_PASSWORDS[AN]})
    assert blocked.status_code == 200 and "Tài khoản đã bị khóa" in blocked.get_data(as_text=True)
    # Form mở khóa trên trang gửi kèm vai trò và bộ phận hiện tại của người dùng
    admin.post("/admin/users", {"email": AN, "name": "Nguyễn Văn An", "role": "employee",
                                "department": "Kinh doanh", "action": "unlock"})
    assert Browser(app).post("/login", {"email": AN, "password": DEMO_PASSWORDS[AN]}).status_code == 302


def test_registration_adds_bell_notification_for_admins_without_document(pw_app):
    assert register(Browser(pw_app), BOSS).status_code == 302
    assert register(Browser(pw_app), "moi@congty.vn").status_code == 302   # không cần bật email
    repo = pw_app.extensions["svc"].repo
    (note,) = repo.list_notifications(BOSS)
    assert note["doc_id"] is None and "moi@congty.vn" in note["message"] and not note["read"]
    admin = Browser(pw_app)
    admin.post("/login", {"email": BOSS, "password": "matkhau-123"})
    page = admin.client.get("/notifications").get_data(as_text=True)
    assert "moi@congty.vn" in page and 'href="/admin/users"' in page
    assert repo.list_notifications(BOSS)[0]["read"]


def test_bell_notification_without_document_works_on_both_backends(app):
    Browser(app).post("/register", {"email": "moi@congty.vn", "name": "Người Mới", "password": "Matkhau123",
                                    "confirm": "Matkhau123"})
    (note,) = app.extensions["svc"].repo.list_notifications("admin@example.com")
    assert note["doc_id"] is None and note["code"] == "" and "moi@congty.vn" in note["message"] and "Người Mới" in note["message"]


# --------------------------------------------------------------------------- tắt email thông báo
def test_user_can_turn_off_email_but_keeps_bell_notifications(app, repo):
    app.extensions["svc"].mailer = mailer = FakeMailer()
    cuong = Browser(app, CUONG)
    page = cuong.get("/account").get_data(as_text=True)
    assert "checked" in page and "Gửi email thông báo" in page            # mặc định đang bật
    assert 'href="/account"' in cuong.get("/").get_data(as_text=True)     # có lối vào từ thanh bên
    assert cuong.post("/account", {}).status_code == 302                  # bỏ chọn ô: không gửi trường nào
    assert repo.get_user(CUONG)["email_notifications"] is False
    assert "checked" not in cuong.get("/account").get_data(as_text=True)
    Browser(app, AN).submit()
    assert mailer.sent == []                                              # không email cho người đã tắt
    [note] = repo.list_notifications(CUONG)                               # chuông vẫn có thông báo
    assert "chờ bạn duyệt" in note["message"]
    assert Browser(app, AN).get("/account").status_code == 200 and not any(m["to"] == AN for m in mailer.sent)
    cuong.post("/account", {"email_notifications": "on"})                 # bật lại
    assert repo.get_user(CUONG)["email_notifications"] is True
    Browser(app, AN).submit(title="Chứng từ thứ hai")
    assert [m["to"] for m in mailer.sent] == [CUONG]


def test_users_without_a_choice_still_get_email_and_page_needs_a_mailer(app, repo):
    assert "email_notifications" not in repo.get_user(CUONG)              # chưa từng chọn
    app.extensions["svc"].mailer = None                                   # hệ thống tắt email
    assert Browser(app, CUONG).get("/account").status_code == 404         # chưa bật email thì không có cài đặt
    assert 'href="/account"' not in Browser(app, CUONG).get("/").get_data(as_text=True)
    app.extensions["svc"].mailer = mailer = FakeMailer()
    Browser(app, AN).submit()
    assert [m["to"] for m in mailer.sent] == [CUONG]


def test_opting_out_does_not_stop_password_reset_or_other_users(mail_app):
    repo, mailer = mail_app.extensions["svc"].repo, mail_app.extensions["svc"].mailer
    boss = Browser(mail_app)
    pw_login(boss, BOSS)
    assert boss.post("/account", {}).status_code == 302
    assert repo.get_user(BOSS)["email_notifications"] is False
    mailer.sent.clear()
    register(Browser(mail_app), "moi@congty.vn")                          # admin đã tắt: không email báo đăng ký
    assert mailer.sent == [] and repo.list_notifications(BOSS)            # nhưng chuông vẫn có
    forgot(Browser(mail_app), BOSS)
    assert [m["to"] for m in mailer.sent] == [BOSS] and "Đặt lại mật khẩu" in mailer.sent[0]["subject"]


def test_email_preference_survives_a_password_change_and_admin_edit(pw_app):
    pw_app.extensions["svc"].mailer = FakeMailer()
    repo = pw_app.extensions["svc"].repo
    register(Browser(pw_app), BOSS)
    boss = Browser(pw_app)
    pw_login(boss, BOSS)
    boss.post("/account", {})
    boss.post("/account/password", {"current": "matkhau-123", "password": "matkhau-moi-456", "confirm": "matkhau-moi-456"})
    boss.post("/admin/users", {"email": BOSS, "role": "admin", "department": "Kỹ thuật", "action": "save"})
    assert repo.get_user(BOSS)["email_notifications"] is False            # các thao tác khác không ghi đè lựa chọn
