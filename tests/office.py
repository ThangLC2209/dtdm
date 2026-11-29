"""Dựng tệp DOCX/XLSX nhỏ cho test (không cần cài thư viện soạn thảo Word)."""
import io
import zipfile

_CONTENT_TYPES = (
    '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Default Extension="png" ContentType="image/png"/><Default Extension="svg" ContentType="image/svg+xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
_ROOT_RELS = (
    '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
    'officeDocument" Target="word/document.xml"/></Relationships>')
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_DOC_RELS = (
    '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    f'<Relationship Id="rIdL" Type="{_REL}/hyperlink" Target="javascript:alert(1)" TargetMode="External"/>'
    f'<Relationship Id="rIdP" Type="{_REL}/image" Target="media/pic.png"/>'
    f'<Relationship Id="rIdS" Type="{_REL}/image" Target="media/pic.svg"/></Relationships>')
# PNG 1x1 hợp lệ
PNG_PIXEL = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360f8cfc0"
    "f01f0005000201a5f645400000000049454e44ae426082")

PARAGRAPH = "<w:p><w:r><w:t>{}</w:t></w:r></w:p>"
BODY = (
    PARAGRAPH.format("Hợp đồng bảo trì số 01") +
    PARAGRAPH.format("&lt;script&gt;alert(1)&lt;/script&gt;") +
    '<w:p><w:hyperlink r:id="rIdL"><w:r><w:t>bấm vào đây</w:t></w:r></w:hyperlink></w:p>'
    '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Ô A1</w:t></w:r></w:p></w:tc>'
    '<w:tc><w:p><w:r><w:t>Ô B1</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
)


def drawing(rid: str) -> str:
    return ('<w:p><w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/'
            'wordprocessingDrawing"><a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:blipFill>'
            f'<a:blip r:embed="{rid}"/></pic:blipFill></pic:pic></a:graphicData></a:graphic></wp:inline>'
            '</w:drawing></w:r></w:p>')


def make_docx(body: str = BODY, extra: dict | None = None, with_images: bool = False) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _CONTENT_TYPES)
        archive.writestr("_rels/.rels", _ROOT_RELS)
        archive.writestr("word/_rels/document.xml.rels", _DOC_RELS)
        if with_images:
            body += drawing("rIdP") + drawing("rIdS")
            archive.writestr("word/media/pic.png", PNG_PIXEL)
            archive.writestr("word/media/pic.svg",
                             '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
        archive.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            f'xmlns:r="{_REL}"><w:body>{body}</w:body></w:document>')
        for name, content in (extra or {}).items():
            archive.writestr(name, content)
    return buffer.getvalue()


def make_xlsx(sheets: dict | None = None, hidden: tuple = ()) -> bytes:
    """`sheets`: tên trang tính -> danh sách dòng (mỗi dòng là danh sách ô)."""
    import openpyxl
    sheets = sheets or {"Tổng hợp": [["Mô tả", "Số tiền"], ["Điện tháng 11", 1200000]], "Chi tiết": [["a", "b"]]}
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for name, rows in sheets.items():
        sheet = workbook.create_sheet(name)
        for row in rows:
            sheet.append(row)
        if name in hidden:
            sheet.sheet_state = "hidden"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
