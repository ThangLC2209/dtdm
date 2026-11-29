"""Kiểm thử chuyển đổi và kiểm tra tệp xem trước (app/preview.py), không cần HTTP."""
import io
import zipfile

import pytest

from app import preview
from tests.office import PARAGRAPH, make_docx, make_xlsx


def test_kind_by_content_type():
    assert preview.kind_for("application/pdf") == "pdf"
    assert preview.kind_for("image/png") == "image" and preview.kind_for("image/jpeg") == "image"
    assert preview.kind_for(preview.DOCX) == "docx" and preview.kind_for(preview.XLSX) == "xlsx"
    assert preview.kind_for("application/x-msdownload") is None


# --------------------------------------------------------------------------- kiểm tra gói Office
def test_valid_office_packages_are_accepted():
    preview.validate_upload(".docx", make_docx())
    preview.validate_upload(".xlsx", make_xlsx())
    preview.validate_upload(".pdf", b"%PDF-1.4")  # định dạng khác không bị kiểm tra gói


@pytest.mark.parametrize("data, ext", [
    (b"PK\x03\x04fake", ".docx"),                    # có chữ ký zip nhưng không phải zip
    (make_xlsx(), ".docx"),                            # zip thật nhưng là bảng tính
    (make_docx(), ".xlsx"),                            # zip thật nhưng là văn bản
    (b"", ".docx"),
])
def test_fake_or_mismatched_office_files_are_rejected(data, ext):
    with pytest.raises(ValueError):
        preview.validate_upload(ext, data)


def test_macro_parts_are_rejected():
    for part in ("word/vbaProject.bin", "word/activeX/activeX1.xml"):
        with pytest.raises(ValueError, match="macro"):
            preview.validate_upload(".docx", make_docx(extra={part: b"x"}))


def test_zip_bombs_and_path_traversal_are_rejected(monkeypatch):
    many = make_docx(extra={f"word/n{i}.xml": b"" for i in range(30)})
    monkeypatch.setattr(preview, "MAX_ZIP_ENTRIES", 20)
    with pytest.raises(ValueError, match="quá lớn"):
        preview.validate_upload(".docx", many)
    monkeypatch.setattr(preview, "MAX_ZIP_ENTRIES", 2000)
    monkeypatch.setattr(preview, "MAX_UNCOMPRESSED_BYTES", 1000)
    with pytest.raises(ValueError, match="quá lớn"):
        preview.validate_upload(".docx", make_docx(extra={"word/big.xml": b"0" * 5000}))
    monkeypatch.setattr(preview, "MAX_UNCOMPRESSED_BYTES", 60 * 1024 * 1024)
    with pytest.raises(ValueError, match="đường dẫn"):
        preview.validate_upload(".docx", make_docx(extra={"../evil.xml": b"x"}))


# --------------------------------------------------------------------------- DOCX
def test_docx_text_and_table_are_rendered():
    page = preview.docx_to_html(make_docx())
    assert "Hợp đồng bảo trì số 01" in page
    assert "<table>" in page and "Ô A1" in page and "Ô B1" in page
    assert page.startswith("<!doctype html>") and 'lang="vi"' in page


def test_docx_active_content_is_neutralised():
    page = preview.docx_to_html(make_docx(with_images=True))
    body = page[page.index("<body"):]
    assert "<script" not in body                       # chữ <script> trong văn bản chỉ là văn bản
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body
    assert "javascript:" not in body and "<a " not in body   # liên kết bị bỏ, giữ chữ
    assert "bấm vào đây" in body
    assert 'src="data:image/png;base64,' in body        # ảnh PNG nhúng được giữ
    assert "svg" not in body                            # ảnh SVG (có thể mang script) bị bỏ


def test_docx_unreadable_or_oversized_documents_fail_safely(monkeypatch):
    broken = make_docx(body="<w:p><w:r>")               # XML hỏng
    with pytest.raises(preview.PreviewError):
        preview.docx_to_html(broken)
    monkeypatch.setattr(preview, "MAX_HTML_BYTES", 200)
    with pytest.raises(preview.PreviewError, match="quá dài"):
        preview.docx_to_html(make_docx(body=PARAGRAPH.format("x" * 500)))


def test_empty_docx_shows_a_note():
    assert "không có nội dung" in preview.docx_to_html(make_docx(body=""))


# --------------------------------------------------------------------------- XLSX
def test_xlsx_sheets_become_css_only_tabs():
    page = preview.xlsx_to_html(make_xlsx())
    assert page.count('type="radio"') == 2 and "<script" not in page
    assert ">Tổng hợp</label>" in page and ">Chi tiết</label>" in page
    assert "Điện tháng 11" in page
    assert '<td class="num">1200000</td>' in page       # số căn phải
    assert "<th>A</th><th>B</th>" in page               # tiêu đề cột kiểu bảng tính
    assert "#s1:checked~#p1{display:block}" in page      # chuyển sheet không cần script


def test_xlsx_hides_hidden_sheets_and_escapes_cells():
    data = make_xlsx({"Công khai": [["<img src=x onerror=alert(1)>", "=1+1"]], "Bí mật": [["ẩn"]]},
                     hidden=("Bí mật",))
    page = preview.xlsx_to_html(data)
    assert "Bí mật" not in page and "ẩn" not in page
    assert "<img" not in page and "&lt;img src=x onerror=alert(1)&gt;" in page


def test_xlsx_formats_dates_and_trims_empty_edges():
    import datetime
    data = make_xlsx({"S": [["Ngày", datetime.date(2026, 11, 1), None, None], [None, None, None, None]]})
    page = preview.xlsx_to_html(data)
    assert "01/11/2026" in page
    assert "<th>C</th>" not in page            # cột trống ở cuối bị bỏ
    assert '<th class="rn">1</th>' in page and '<th class="rn">2</th>' not in page  # dòng trống ở cuối bị bỏ


def test_xlsx_large_sheets_are_truncated(monkeypatch):
    monkeypatch.setattr(preview, "MAX_ROWS", 5)
    data = make_xlsx({"Dài": [[i] for i in range(1, 50)]})
    page = preview.xlsx_to_html(data)
    assert "Chỉ hiển thị 5 dòng đầu" in page and "<td class=\"num\">5</td>" in page
    assert "<td class=\"num\">6</td>" not in page


def test_xlsx_without_visible_sheet_or_broken_file_fails_safely():
    # openpyxl không ghi được workbook toàn sheet ẩn nên sửa trực tiếp workbook.xml
    source = zipfile.ZipFile(io.BytesIO(make_xlsx()))
    patched = io.BytesIO()
    with zipfile.ZipFile(patched, "w") as out:
        for item in source.infolist():
            content = source.read(item.filename)
            if item.filename == "xl/workbook.xml":
                content = content.replace(b"<sheet ", b'<sheet state="hidden" ')
            out.writestr(item.filename, content)
    with pytest.raises(preview.PreviewError):  # openpyxl từ chối đọc, ta báo lỗi gọn thay vì lỗi 500
        preview.xlsx_to_html(patched.getvalue())
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("xl/workbook.xml", "<không đóng")
    with pytest.raises(preview.PreviewError):
        preview.xlsx_to_html(buffer.getvalue())


def test_error_page_escapes_message():
    page = preview.error_page("<script>x</script>")
    assert "<script>x" not in page and "&lt;script&gt;" in page and 'role="alert"' in page
