"""Tổng hợp số liệu chứng từ cho trang báo cáo (hàm thuần, không đọc ghi dữ liệu).

Dùng chung cho mọi backend: nhận danh sách chứng từ dạng dict giống nhau từ repository.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from . import workflow as wf

VN_TZ = timezone(timedelta(hours=7))


def local_date(iso: str) -> date:
    """Ngày theo giờ Việt Nam của mốc thời gian ISO (UTC)."""
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(VN_TZ).date()


def _empty_row(**extra) -> dict:
    return {**extra, "count": 0, "amount": 0, "approved_amount": 0,
            "by_status": {status: 0 for status in wf.STATUS_LABELS}}


def _add(row: dict, doc: dict) -> None:
    row["count"] += 1
    row["amount"] += doc["amount"]
    row["by_status"][doc["status"]] += 1
    if doc["status"] == wf.APPROVED:
        row["approved_amount"] += doc["amount"]


def available_years(docs: list[dict], today: date) -> list[int]:
    """Các năm có chứng từ (mới nhất trước), luôn gồm năm hiện tại."""
    return sorted({local_date(d["created_at"]).year for d in docs} | {today.year}, reverse=True)


def summarize(docs: list[dict], year: int) -> dict:
    """Số chứng từ, tổng tiền và số theo trạng thái của một năm, chia theo bộ phận và theo tháng.

    Ngày được tính theo ngày nộp (giờ Việt Nam). Mọi bộ phận chuẩn đều có dòng, kể cả khi bằng 0.
    """
    in_year = [d for d in docs if local_date(d["created_at"]).year == year]

    departments = {name: _empty_row(department=name) for name in wf.DEPARTMENTS}
    months = [_empty_row(month=m, label=f"{m:02d}/{year}") for m in range(1, 13)]
    total = _empty_row()
    for doc in in_year:
        row = departments.setdefault(doc["department"], _empty_row(department=doc["department"]))
        _add(row, doc)
        _add(months[local_date(doc["created_at"]).month - 1], doc)
        _add(total, doc)
    return {"year": year, "departments": list(departments.values()), "months": months,
            "total": total}
