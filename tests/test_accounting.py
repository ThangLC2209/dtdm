"""Kiểm thử thông tin kế toán trên chứng từ (hàm thuần, không cần hạ tầng)."""
from datetime import date

import pytest

from app import accounting as acc
from app import workflow as wf

TODAY = date(2026, 11, 30)
INVOICE = {"doc_date": "2026-11-28", "partner_name": " Công ty TNHH Sao Mai ", "partner_tax_code": "0101234567",
           "invoice_symbol": "1c26taa", "invoice_number": "123", "vat_rate": "10"}


def parse(form=None, doc_type="invoice", before=1_000_000):
    return acc.parse_fields({**INVOICE, **(form or {})}, doc_type, before, TODAY)


@pytest.mark.parametrize("amount, words", [
    (0, "Không đồng"),
    (15, "Mười lăm đồng"),
    (21, "Hai mươi mốt đồng"),
    (105, "Một trăm linh năm đồng"),
    (2_014, "Hai nghìn không trăm mười bốn đồng"),
    (1_500_000, "Một triệu năm trăm nghìn đồng"),
    (1_000_001, "Một triệu không trăm linh một đồng"),
    (20_000_000, "Hai mươi triệu đồng"),
    (45_250_000, "Bốn mươi lăm triệu hai trăm năm mươi nghìn đồng"),
    (1_000_000_000_000, "Một nghìn tỷ đồng"),
])
def test_amount_in_words_follows_vietnamese_reading(amount, words):
    assert acc.amount_in_words(amount) == words


def test_invoice_fields_are_normalized_and_vat_is_computed():
    fields = parse()
    assert fields["doc_date"] == "2026-11-28"
    assert fields["partner_name"] == "Công ty TNHH Sao Mai"
    assert fields["invoice_symbol"] == "1C26TAA" and fields["invoice_number"] == "123"
    assert fields["amount_before_tax"] == 1_000_000 and fields["vat_rate"] == 10
    assert fields["vat_amount"] == 100_000 and fields["amount"] == 1_100_000  # tổng thanh toán


def test_vat_is_rounded_to_the_nearest_dong():
    fields = parse({"vat_rate": "8"}, before=1_234_567)
    assert fields["vat_amount"] == 98_765 and fields["amount"] == 1_333_332


def test_no_vat_keeps_amount_unchanged():
    fields = parse({"vat_rate": ""}, doc_type="payment_request", before=3_200_000)
    assert fields["vat_rate"] is None and fields["vat_amount"] == 0 and fields["amount"] == 3_200_000


@pytest.mark.parametrize("tax_code", ["0101234567", "0101234567-001", " 0101234567 "])
def test_valid_tax_codes(tax_code):
    assert parse({"partner_tax_code": tax_code})["partner_tax_code"] == tax_code.strip()


@pytest.mark.parametrize("tax_code", ["123", "01012345678", "0101234567-1", "abcdefghij"])
def test_invalid_tax_codes_are_rejected(tax_code):
    with pytest.raises(ValueError, match="Mã số thuế"):
        parse({"partner_tax_code": tax_code})


@pytest.mark.parametrize("form, message", [
    ({"doc_date": ""}, "Ngày chứng từ"),
    ({"doc_date": "28/11/2026"}, "Ngày chứng từ"),
    ({"doc_date": "2026-12-01"}, "sau ngày hôm nay"),
    ({"partner_name": "  "}, "đối tác"),
    ({"partner_tax_code": ""}, "Mã số thuế"),     # hóa đơn bắt buộc có MST người bán
    ({"invoice_symbol": ""}, "Ký hiệu hóa đơn"),
    ({"invoice_number": "12a"}, "Số hóa đơn"),
    ({"invoice_number": "123456789"}, "Số hóa đơn"),
    ({"vat_rate": "7"}, "Thuế suất"),
])
def test_required_and_malformed_fields_are_rejected(form, message):
    with pytest.raises(ValueError, match=message):
        parse(form)


def test_non_invoice_documents_do_not_need_invoice_number_or_tax_code():
    fields = parse({"invoice_symbol": "", "invoice_number": "", "partner_tax_code": ""}, doc_type="payment_request")
    assert fields["invoice_symbol"] is None and fields["invoice_number"] is None
    assert fields["partner_tax_code"] is None


def test_other_documents_may_have_no_partner():
    assert parse({"partner_name": "", "partner_tax_code": ""}, doc_type="other")["partner_name"] is None


def doc(code, status=wf.PENDING_L1, tax="0101234567", symbol="1C26TAA", number="123"):
    return {"code": code, "status": status, "partner_tax_code": tax, "invoice_symbol": symbol,
            "invoice_number": number}


def test_same_invoice_from_same_seller_is_a_duplicate():
    docs = [doc("CT-1", tax="0309999999"), doc("CT-2")]
    assert acc.find_duplicate_invoice(docs, parse())["code"] == "CT-2"


def test_cancelled_or_other_invoices_are_not_duplicates():
    docs = [doc("CT-1", status=wf.CANCELLED), doc("CT-2", number="124"), doc("CT-3", symbol="1C26TBB"),
            {"code": "CT-4", "status": wf.APPROVED}]  # chứng từ cũ chưa có thông tin hóa đơn
    assert acc.find_duplicate_invoice(docs, parse()) is None


def test_documents_without_invoice_number_are_never_duplicates():
    fields = parse({"invoice_symbol": "", "invoice_number": ""}, doc_type="payment_request")
    assert acc.find_duplicate_invoice([doc("CT-1")], fields) is None
