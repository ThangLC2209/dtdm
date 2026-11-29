"""Thông tin kế toán trên chứng từ.

Bám theo Luật Kế toán 2015 (Điều 16: ngày lập, bên lập/nhận, số tiền bằng số và bằng chữ) và
Nghị định 123/2020/NĐ-CP về hóa đơn (ký hiệu, số hóa đơn, mã số thuế, thuế suất và tiền thuế GTGT).
Hàm thuần: không đọc ghi dữ liệu, để kiểm thử độc lập với hạ tầng.
"""
from __future__ import annotations

import re
from datetime import date

from . import workflow as wf

# Thuế suất GTGT phổ biến; "" là không chịu thuế hoặc không áp dụng (đề nghị thanh toán, tạm ứng...)
VAT_RATES = {"": "Không áp dụng", "0": "0%", "5": "5%", "8": "8%", "10": "10%"}
# Lời cam kết của người nộp, lưu vào nhật ký kiểm toán cùng thao tác nộp
ATTESTATION = "Người nộp cam kết chứng từ trung thực, hợp lệ và chưa được thanh toán."

# Mã số thuế: 10 số (doanh nghiệp) hoặc 10 số kèm "-" và 3 số (chi nhánh, đơn vị phụ thuộc)
_TAX_CODE = re.compile(r"\d{10}(-\d{3})?")
# Ký hiệu hóa đơn điện tử như 1C26TAA (Thông tư 78/2021); cho phép cả dạng cũ có "/" như AA/22E
_INVOICE_SYMBOL = re.compile(r"[0-9A-Z/]{1,10}")
_INVOICE_NUMBER = re.compile(r"\d{1,8}")

_DIGITS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]
# Nhóm 3 chữ số từ phải sang; giới hạn số tiền của hệ thống là 10^12 nên dừng ở "nghìn tỷ"
_GROUPS = ["", "nghìn", "triệu", "tỷ", "nghìn tỷ"]


def _read_group(number: int, full: bool) -> list[str]:
    """Đọc một nhóm 3 chữ số. `full`: đọc đủ "không trăm", "linh" khi không phải nhóm đầu."""
    hundreds, tens, units = number // 100, number // 10 % 10, number % 10
    words = []
    if hundreds or full:
        words += [_DIGITS[hundreds], "trăm"]
    if tens == 0:
        if units and words:
            words.append("linh")
    elif tens == 1:
        words.append("mười")
    else:
        words += [_DIGITS[tens], "mươi"]
    if units:
        if units == 1 and tens >= 2:
            words.append("mốt")
        elif units == 5 and tens >= 1:
            words.append("lăm")
        else:
            words.append(_DIGITS[units])
    return words


def amount_in_words(amount: int) -> str:
    """Số tiền (đồng) bằng chữ, ví dụ 1_500_000 -> "Một triệu năm trăm nghìn đồng"."""
    if amount == 0:
        return "Không đồng"
    groups = []
    while amount:
        groups.append(amount % 1000)
        amount //= 1000
    words: list[str] = []
    for index in range(len(groups) - 1, -1, -1):
        if groups[index] == 0:
            continue
        words += _read_group(groups[index], full=bool(words))
        if _GROUPS[index]:
            words.append(_GROUPS[index])
    text = " ".join(words) + " đồng"
    return text[0].upper() + text[1:]


def parse_fields(form, doc_type: str, amount_before_tax: int, today: date) -> dict:
    """Kiểm tra và chuẩn hóa thông tin kế toán từ biểu mẫu. Ném ValueError kèm lý do tiếng Việt.

    Trả về các trường lưu cùng chứng từ; `amount` là tổng thanh toán (trước thuế + tiền thuế),
    dùng cho hạn mức duyệt cấp 2.
    """
    try:
        doc_date = date.fromisoformat((form.get("doc_date") or "").strip())
    except ValueError:
        raise ValueError("Ngày chứng từ không hợp lệ (ngày ghi trên hóa đơn hoặc chứng từ gốc).") from None
    if doc_date > today:
        raise ValueError("Ngày chứng từ không được sau ngày hôm nay.")

    partner_name = (form.get("partner_name") or "").strip()[:200] or None
    if partner_name is None and doc_type != "other":
        raise ValueError("Hãy nhập tên đối tác (người bán, người nhận tiền hoặc bên ký hợp đồng).")

    tax_code = re.sub(r"\s", "", form.get("partner_tax_code") or "") or None
    if tax_code is None and doc_type == "invoice":
        raise ValueError("Mã số thuế người bán là bắt buộc với hóa đơn.")
    if tax_code is not None and not _TAX_CODE.fullmatch(tax_code):
        raise ValueError("Mã số thuế gồm 10 chữ số, hoặc 10 chữ số kèm '-' và 3 chữ số (ví dụ 0101234567-001).")

    symbol = number = None
    if doc_type == "invoice":
        symbol = (form.get("invoice_symbol") or "").strip().upper()
        number = (form.get("invoice_number") or "").strip()
        if not _INVOICE_SYMBOL.fullmatch(symbol):
            raise ValueError("Ký hiệu hóa đơn không hợp lệ (ví dụ 1C26TAA).")
        if not _INVOICE_NUMBER.fullmatch(number):
            raise ValueError("Số hóa đơn gồm 1 đến 8 chữ số.")

    rate_text = (form.get("vat_rate") or "").strip()
    if rate_text not in VAT_RATES:
        raise ValueError("Thuế suất GTGT không hợp lệ.")
    vat_rate = int(rate_text) if rate_text else None
    # Làm tròn tới đồng (nửa đồng làm tròn lên), tiền là số nguyên nên không dùng số thực
    vat_amount = (amount_before_tax * vat_rate + 50) // 100 if vat_rate else 0

    return {
        "doc_date": doc_date.isoformat(),
        "partner_name": partner_name,
        "partner_tax_code": tax_code,
        "invoice_symbol": symbol,
        "invoice_number": number,
        "amount_before_tax": amount_before_tax,
        "vat_rate": vat_rate,
        "vat_amount": vat_amount,
        "amount": amount_before_tax + vat_amount,
    }


def find_duplicate_invoice(docs: list[dict], fields: dict) -> dict | None:
    """Chứng từ đã nộp cùng hóa đơn (cùng MST người bán, ký hiệu và số hóa đơn), trừ chứng từ đã hủy.

    Chặn việc một hóa đơn được nộp và thanh toán hai lần.
    """
    key = (fields.get("partner_tax_code"), fields.get("invoice_symbol"), fields.get("invoice_number"))
    if None in key:
        return None
    for doc in docs:
        if doc["status"] != wf.CANCELLED and (
                doc.get("partner_tax_code"), doc.get("invoice_symbol"), doc.get("invoice_number")) == key:
            return doc
    return None
