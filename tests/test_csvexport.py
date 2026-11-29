"""CSV xuất cho Excel: BOM, dấu phân cách, ngăn chèn công thức."""
import csv
import io

from app.csvexport import build_csv


def parse(data: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))


def test_csv_has_bom_and_keeps_vietnamese_commas_quotes_and_newlines():
    data = build_csv(["Tiêu đề", "Số tiền"], [["Hóa đơn, điện \"tháng 5\"\nđợt 2", 1200000], ["Không dấu", None]])
    assert data.startswith(b"\xef\xbb\xbf")                   # Excel mở đúng tiếng Việt
    assert parse(data) == [["Tiêu đề", "Số tiền"], ["Hóa đơn, điện \"tháng 5\"\nđợt 2", "1200000"], ["Không dấu", ""]]


def test_csv_neutralizes_formulas_but_keeps_numbers():
    rows = [["=HYPERLINK(\"http://x\")", "+1", "-2", "@SUM(A1)", "\tlệnh", "bình thường", -5, 0]]
    cells = parse(build_csv(["a"] * 8, rows))[1]
    assert cells[:5] == ["'=HYPERLINK(\"http://x\")", "'+1", "'-2", "'@SUM(A1)", "'\tlệnh"]
    assert cells[5:] == ["bình thường", "-5", "0"]            # số âm là số, không phải chuỗi
