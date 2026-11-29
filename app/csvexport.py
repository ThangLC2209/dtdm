"""Sinh tệp CSV cho Excel: UTF-8 có BOM để mở đúng tiếng Việt, chặn chèn công thức."""
from __future__ import annotations

import csv
import io

# Ô văn bản bắt đầu bằng các ký tự này bị Excel/LibreOffice hiểu là công thức (CSV injection)
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _safe(value):
    """Số giữ nguyên để Excel tính tổng; chuỗi nguy hiểm được thêm dấu ' phía trước."""
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return "" if value is None else value


def build_csv(headers: list[str], rows: list[list]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(headers)
    writer.writerows([_safe(v) for v in row] for row in rows)
    return buffer.getvalue().encode("utf-8-sig")
