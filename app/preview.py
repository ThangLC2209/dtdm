"""Xem trước tệp chứng từ: kiểm tra nội dung thật và chuyển DOCX/XLSX sang HTML an toàn.

Nguyên tắc bảo mật:
- Không bao giờ sửa tệp gốc; bản xem trước được dựng lại mỗi lần từ tệp trong kho private.
- DOCX/XLSX chỉ được đọc dữ liệu (văn bản, bảng, ảnh). Macro, script và liên kết bị bỏ.
- HTML sinh ra đi qua bộ lọc `nh3` (danh sách cho phép) rồi mới được nhúng vào khung `sandbox`
  không có quyền chạy script (xem `routes.preview`).
- Tệp zip bị giới hạn số mục và dung lượng sau giải nén để chặn zip bomb.
"""
from __future__ import annotations

import base64
import datetime as dt
import html
import io
import re
import zipfile

from openpyxl.utils import get_column_letter

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# Loại nội dung -> cách hiển thị trong trình xem
KIND_BY_TYPE = {PDF: "pdf", "image/png": "image", "image/jpeg": "image", DOCX: "docx", XLSX: "xlsx"}
KIND_LABELS = {"pdf": "PDF", "image": "Hình ảnh", "docx": "Word (DOCX)", "xlsx": "Excel (XLSX)"}

MAX_ZIP_ENTRIES = 2000
MAX_UNCOMPRESSED_BYTES = 60 * 1024 * 1024
MAX_HTML_BYTES = 4 * 1024 * 1024
MAX_SHEETS = 20
MAX_ROWS = 500
MAX_COLS = 50
MAX_CELL_CHARS = 500

# Phần bắt buộc phải có để coi là đúng định dạng, và phần chứng tỏ tệp mang macro
REQUIRED_PARTS = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml"}
MACRO_PARTS = ("vbaproject.bin", "vbadata.xml", "macrosheets/", "activex/")


class PreviewError(ValueError):
    """Tệp không xem trước được; thông điệp tiếng Việt hiển thị thẳng cho người dùng."""


def kind_for(content_type: str) -> str | None:
    return KIND_BY_TYPE.get(content_type)


def open_package(data: bytes, kind: str) -> zipfile.ZipFile:
    """Mở gói Office (zip) và kiểm tra cấu trúc, giới hạn giải nén, không có macro."""
    # is_zipfile trước để ZipFile không bị tạo dở dang (gây cảnh báo khi giải phóng bộ nhớ)
    if not zipfile.is_zipfile(io.BytesIO(data)):
        raise PreviewError("Tệp bị hỏng hoặc không đúng định dạng Office.")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        infos = archive.infolist()
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError):
        raise PreviewError("Tệp bị hỏng hoặc không đúng định dạng Office.") from None
    try:
        _check_package(archive, infos, kind)
    except PreviewError:
        archive.close()
        raise
    return archive


def _check_package(archive: zipfile.ZipFile, infos: list, kind: str) -> None:
    if len(infos) > MAX_ZIP_ENTRIES or sum(i.file_size for i in infos) > MAX_UNCOMPRESSED_BYTES:
        raise PreviewError("Tệp có cấu trúc quá lớn để xem trước.")
    names = {i.filename.lower() for i in infos}
    if any(n.startswith("/") or ".." in n.split("/") for n in names):
        raise PreviewError("Tệp có đường dẫn nội bộ không hợp lệ.")
    if REQUIRED_PARTS[kind] not in names:
        raise PreviewError("Nội dung tệp không đúng định dạng " + KIND_LABELS[kind] + ".")
    if any(marker in name for name in names for marker in MACRO_PARTS):
        raise PreviewError("Tệp chứa macro nên không được chấp nhận.")


def validate_upload(ext: str, data: bytes) -> None:
    """Kiểm tra sâu khi tải lên: DOCX/XLSX phải là gói Office thật, không macro."""
    kind = {".docx": "docx", ".xlsx": "xlsx"}.get(ext)
    if kind:
        try:
            open_package(data, kind).close()
        except PreviewError as exc:
            raise ValueError(str(exc)) from None


# --------------------------------------------------------------------------- khung HTML
_PAGE = """<!doctype html>
<html lang="vi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
*{{box-sizing:border-box}}
html{{color:#1f2a27;font:15px/1.6 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}}
body{{margin:0;background:#eef1f0}}
{css}
</style></head><body class="{cls}">{body}</body></html>"""

_DOC_CSS = """
.page{max-width:820px;margin:16px auto;padding:40px 48px;background:#fff;box-shadow:0 2px 12px #0002;overflow-wrap:anywhere}
.page img{max-width:100%;height:auto}
.page table{border-collapse:collapse;margin:12px 0;max-width:100%}
.page td,.page th{border:1px solid #b8c2be;padding:4px 8px;vertical-align:top}
.page h1,.page h2,.page h3,.page h4,.page h5,.page h6{line-height:1.3;margin:1.2em 0 .5em}
.page p{margin:.6em 0}
.page .empty{color:#6b7773;text-align:center}
@media (max-width:640px){.page{margin:0;padding:20px 16px;box-shadow:none}}
"""

_SHEET_CSS = """
.xl{position:relative;height:100vh;display:flex;flex-direction:column;background:#fff}
.xl>input{position:absolute;opacity:0;pointer-events:none}
.tabs{display:flex;gap:2px;overflow-x:auto;flex:none;background:#e3e8e6;padding:6px 8px 0;border-bottom:1px solid #b8c2be}
.tabs label{padding:6px 14px;border-radius:6px 6px 0 0;cursor:pointer;white-space:nowrap;font-size:13px;color:#4a5753;max-width:220px;overflow:hidden;text-overflow:ellipsis}
.tabs label:hover{background:#f1f4f3}
.panel{display:none;flex:1;min-height:0;overflow:auto}
.panel table{border-collapse:collapse;font-size:13px}
.panel th{position:sticky;top:0;z-index:1;background:#f1f4f3;color:#4a5753;font-weight:600}
.panel th,.panel td{border:1px solid #d3dbd8;padding:3px 8px;white-space:pre-wrap;vertical-align:top;max-width:360px}
.panel th.rn{left:0;z-index:2;text-align:center}
.panel td.num{text-align:right;font-variant-numeric:tabular-nums}
.panel .more{padding:8px 12px;color:#7a6200;background:#fff7e0}
.empty{padding:32px;color:#6b7773;text-align:center}
"""


def wrap_page(body: str, css: str, cls: str) -> str:
    return _PAGE.format(css=css, body=body, cls=cls)


def error_page(message: str) -> str:
    """Trang lỗi gọn hiển thị trong khung xem trước (không chứa dữ liệu từ tệp)."""
    css = ("body{display:grid;place-items:center;min-height:100vh;background:#fafcfb}"
           ".err{max-width:420px;padding:24px;text-align:center;color:#6b7773}"
           ".err strong{display:block;color:#a12b2b;margin-bottom:6px}")
    body = f'<div class="err" role="alert"><strong>Không xem trước được</strong>{html.escape(message)}</div>'
    return wrap_page(body, css, "err-page")


# --------------------------------------------------------------------------- DOCX
_ALLOWED_TAGS = {"p", "br", "h1", "h2", "h3", "h4", "h5", "h6", "strong", "em", "u", "s", "sub", "sup",
                 "ul", "ol", "li", "table", "thead", "tbody", "tr", "th", "td", "img", "blockquote", "span"}
_ALLOWED_ATTRS = {"img": {"src", "alt"}, "td": {"colspan", "rowspan"}, "th": {"colspan", "rowspan"}}
_IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/bmp"}
_DATA_IMAGE = re.compile(r"^data:image/(png|jpeg|gif|bmp);base64,[A-Za-z0-9+/=]+$")


def _attribute_filter(tag: str, attr: str, value: str):
    """Ảnh chỉ được là ảnh nhúng (data URI); mọi liên kết ngoài bị bỏ."""
    if tag == "img" and attr == "src":
        return value if _DATA_IMAGE.match(value) else None
    if attr in ("colspan", "rowspan"):
        return value if value.isdigit() and int(value) <= 1000 else None
    return value


def _image_attributes(image) -> dict:
    with image.open() as stream:
        encoded = base64.b64encode(stream.read()).decode("ascii")
    return {"src": f"data:{image.content_type.lower()};base64,{encoded}"}


def _convert_image(image) -> list:
    """Chỉ nhúng ảnh PNG/JPEG/GIF/BMP; bỏ hẳn ảnh dạng khác (SVG, EMF...) vì có thể mang mã."""
    import mammoth
    if (image.content_type or "").lower() not in _IMAGE_TYPES:
        return []
    return mammoth.images.img_element(_image_attributes)(image)


def docx_to_html(data: bytes) -> str:
    """Chuyển DOCX sang trang HTML đã lọc. Ném PreviewError khi tệp lỗi hoặc quá lớn."""
    import mammoth
    import nh3
    open_package(data, "docx").close()
    try:
        result = mammoth.convert_to_html(io.BytesIO(data), convert_image=_convert_image)
    except Exception:
        raise PreviewError("Không đọc được nội dung tài liệu Word này.") from None
    cleaned = nh3.clean(result.value, tags=_ALLOWED_TAGS, attributes=_ALLOWED_ATTRS,
                        attribute_filter=_attribute_filter,
                        url_schemes={"data"}, link_rel=None, strip_comments=True)
    if len(cleaned.encode("utf-8")) > MAX_HTML_BYTES:
        raise PreviewError("Tài liệu quá dài để xem trước. Hãy tải xuống để đọc.")
    if not cleaned.strip():
        cleaned = '<p class="empty">Tài liệu không có nội dung văn bản.</p>'
    return wrap_page(f'<main class="page">{cleaned}</main>', _DOC_CSS, "docx")


# --------------------------------------------------------------------------- XLSX
def _format_cell(value) -> tuple[str, bool]:
    """Trả về (văn bản, là số)."""
    if value is None:
        return "", False
    if isinstance(value, bool):
        return "Đúng" if value else "Sai", False
    if isinstance(value, int):
        return str(value), True
    if isinstance(value, float):
        return f"{value:.10g}", True
    if isinstance(value, dt.datetime):
        pattern = "%d/%m/%Y" if value.time() == dt.time(0) else "%d/%m/%Y %H:%M"
        return value.strftime(pattern), False
    if isinstance(value, dt.date):
        return value.strftime("%d/%m/%Y"), False
    if isinstance(value, dt.time):
        return value.strftime("%H:%M:%S"), False
    text = str(value)
    return (text[:MAX_CELL_CHARS] + "…" if len(text) > MAX_CELL_CHARS else text), False


def _sheet_table(sheet) -> str:
    rows = []
    iterator = sheet.iter_rows(values_only=True)
    for row in iterator:
        rows.append(list(row[:MAX_COLS]))
        if len(rows) >= MAX_ROWS:
            break
    truncated = len(rows) >= MAX_ROWS and next(iterator, None) is not None
    while rows and not any(cell not in (None, "") for cell in rows[-1]):
        rows.pop()  # bỏ dòng trống ở cuối
    width = max((len(r) for r in rows), default=0)
    while width and not any(len(r) >= width and r[width - 1] not in (None, "") for r in rows):
        width -= 1  # bỏ cột trống ở cuối
    if not rows or not width:
        return '<p class="empty">Trang tính trống.</p>'
    head = "".join(f"<th>{get_column_letter(i + 1)}</th>" for i in range(width))
    body = []
    for number, row in enumerate(rows, 1):
        cells = []
        for index in range(width):
            text, is_number = _format_cell(row[index] if index < len(row) else None)
            cells.append(f'<td class="num">{html.escape(text)}</td>' if is_number else f"<td>{html.escape(text)}</td>")
        body.append(f'<tr><th class="rn">{number}</th>{"".join(cells)}</tr>')
    note = (f'<div class="more">Chỉ hiển thị {MAX_ROWS} dòng đầu. Hãy tải xuống để xem đầy đủ.</div>'
            if truncated else "")
    return f'<table><thead><tr><th class="rn"></th>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>{note}'


def xlsx_to_html(data: bytes) -> str:
    """Chuyển XLSX (các trang tính hiển thị) sang HTML; chuyển sheet bằng CSS thuần, không cần script."""
    from openpyxl import load_workbook
    open_package(data, "xlsx").close()
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise PreviewError("Không đọc được nội dung bảng tính này.") from None
    try:
        sheets = [s for s in workbook.worksheets if s.sheet_state == "visible"][:MAX_SHEETS]
        if not sheets:
            raise PreviewError("Bảng tính không có trang tính nào để hiển thị.")
        radios, labels, panels, rules = [], [], [], []
        for index, sheet in enumerate(sheets):
            try:
                table = _sheet_table(sheet)
            except Exception:
                table = '<p class="empty">Không đọc được trang tính này.</p>'
            title = html.escape(sheet.title)
            checked = " checked" if index == 0 else ""
            radios.append(f'<input type="radio" name="sheet" id="s{index}"{checked} aria-label="{title}">')
            labels.append(f'<label for="s{index}" title="{title}">{title}</label>')
            panels.append(f'<div class="panel" id="p{index}">{table}</div>')
            rules.append(f"#s{index}:checked~.tabs label[for=s{index}]{{background:#fff;color:#1f2a27;font-weight:600}}"
                         f"#s{index}:checked~#p{index}{{display:block}}"
                         f"#s{index}:focus-visible~.tabs label[for=s{index}]{{outline:2px solid #2f6f5e}}")
        body = (f'<div class="xl">{"".join(radios)}<div class="tabs">{"".join(labels)}</div>'
                f'{"".join(panels)}</div>')
    finally:
        workbook.close()
    page = wrap_page(body, _SHEET_CSS + "".join(rules), "xlsx")
    if len(page.encode("utf-8")) > MAX_HTML_BYTES:
        raise PreviewError("Bảng tính quá lớn để xem trước. Hãy tải xuống để đọc.")
    return page


def render_html(kind: str, data: bytes) -> str:
    return docx_to_html(data) if kind == "docx" else xlsx_to_html(data)
