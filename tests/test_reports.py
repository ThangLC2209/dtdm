"""Kiểm thử tổng hợp báo cáo (hàm thuần, không cần hạ tầng)."""
from datetime import date

from app import reports
from app import workflow as wf


def doc(department, amount, status, created_at):
    return {"department": department, "amount": amount, "status": status, "created_at": created_at}


DOCS = [
    doc("Kinh doanh", 5_000_000, wf.APPROVED, "2026-03-10T02:00:00.000Z"),
    doc("Kinh doanh", 3_000_000, wf.PENDING_L1, "2026-03-20T02:00:00.000Z"),
    doc("Kỹ thuật", 40_000_000, wf.REJECTED, "2026-07-01T02:00:00.000Z"),
    doc("Kỹ thuật", 1_000_000, wf.WITHDRAWN, "2026-07-02T02:00:00.000Z"),
    doc("Kinh doanh", 9_000_000, wf.APPROVED, "2025-12-31T10:00:00.000Z"),  # năm khác
]


def test_summary_groups_one_year_by_department():
    summary = reports.summarize(DOCS, 2026)
    rows = {r["department"]: r for r in summary["departments"]}
    assert rows["Kinh doanh"]["count"] == 2 and rows["Kinh doanh"]["amount"] == 8_000_000
    assert rows["Kinh doanh"]["approved_amount"] == 5_000_000  # chỉ cộng chứng từ đã duyệt
    assert rows["Kỹ thuật"]["by_status"][wf.WITHDRAWN] == 1
    assert rows["Tài chính - Kế toán"]["count"] == 0  # bộ phận không có chứng từ vẫn có dòng
    assert summary["total"]["count"] == 4 and summary["total"]["amount"] == 49_000_000


def test_summary_groups_by_month_in_vietnam_time():
    summary = reports.summarize(DOCS, 2026)
    assert [m["count"] for m in summary["months"]] == [0, 0, 2, 0, 0, 0, 2, 0, 0, 0, 0, 0]
    assert summary["months"][2]["label"] == "03/2026"
    # 31/12/2025 10:00 UTC là 17:00 cùng ngày giờ Việt Nam: vẫn thuộc năm 2025
    assert reports.summarize(DOCS, 2025)["total"]["count"] == 1


def test_a_day_near_midnight_utc_counts_in_the_vietnam_month():
    late = [doc("Kinh doanh", 1, wf.APPROVED, "2026-01-31T18:00:00.000Z")]  # 01:00 ngày 1/2 giờ VN
    assert [m["count"] for m in reports.summarize(late, 2026)["months"]][:2] == [0, 1]


def test_available_years_always_include_the_current_year():
    assert reports.available_years(DOCS, date(2027, 1, 5)) == [2027, 2026, 2025]
    assert reports.available_years([], date(2026, 6, 1)) == [2026]


def test_unknown_departments_still_get_a_row():
    summary = reports.summarize([doc("Bộ phận mới", 7, wf.APPROVED, "2026-05-01T00:00:00.000Z")], 2026)
    assert any(r["department"] == "Bộ phận mới" and r["count"] == 1 for r in summary["departments"])
