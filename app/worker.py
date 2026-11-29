"""Xử lý sự kiện chứng từ: tạo thông báo cho đúng người nhận.

Trên Google Cloud, hàm này chạy trong dịch vụ Cloud Run "worker", được Pub/Sub gọi qua
push subscription. Trên máy cá nhân, nó được gọi trực tiếp trong cùng tiến trình.
"""
from __future__ import annotations

from . import workflow as wf

# Tiêu đề email theo loại sự kiện; "{code}" là số chứng từ
SUBJECTS = {
    "document.submitted": "{code}: cần bạn duyệt",
    "document.resubmitted": "{code}: được nộp lại, cần bạn duyệt",
    "document.approved": "{code}: đã được duyệt",
    "document.rejected": "{code}: bị từ chối",
    "document.withdrawn": "{code}: đã được rút lại",
    "document.cancelled": "{code}: đã được hủy",
}


def wants_email(user: dict) -> bool:
    """Chưa từng chọn (thiếu trường hoặc None) nghĩa là vẫn nhận email như trước."""
    return user.get("email_notifications") is not False


def recipients(users: list[dict], event: dict) -> list[str]:
    status = event["status"]
    submitter = event["submitter"]
    if status == wf.WITHDRAWN:
        # Báo cho người đang được giao duyệt rằng không cần xử lý nữa
        previous = event.get("from_status")
        if previous == wf.PENDING_L1:
            return [u["email"] for u in users
                    if u["role"] == "manager" and u["department"] == event["department"]
                    and u["email"] != submitter]
        if previous == wf.PENDING_L2:
            return [u["email"] for u in users if u["role"] == "accountant" and u["email"] != submitter]
        return []
    if status == wf.CANCELLED:
        return []  # chỉ người nộp tự hủy chứng từ đã đóng: không ai đang chờ xử lý
    if status == wf.PENDING_L1:
        return [u["email"] for u in users
                if u["role"] == "manager" and u["department"] == event["department"]
                and u["email"] != submitter]
    if status == wf.PENDING_L2:
        to = [u["email"] for u in users if u["role"] == "accountant" and u["email"] != submitter]
        if event["type"] == "document.forwarded":
            to.append(submitter)  # báo cho người nộp biết chứng từ đã qua cấp 1
        return to
    return [submitter]  # APPROVED / REJECTED


def message_for(event: dict, to: str) -> str:
    code, title, actor = event["code"], event["title"], event["actor_name"]
    kind = event["type"]
    if kind == "document.submitted":
        return f"{actor} vừa nộp chứng từ {code} - {title}. Chứng từ đang chờ bạn duyệt."
    if kind == "document.resubmitted":
        return f"{actor} đã nộp lại chứng từ {code} - {title}. Chứng từ đang chờ bạn duyệt."
    if kind == "document.forwarded":
        if to == event["submitter"]:
            return f"Chứng từ {code} đã được {actor} duyệt cấp 1 và chuyển tới kế toán trưởng."
        return f"Chứng từ {code} - {title} đã qua cấp 1 và đang chờ bạn duyệt cấp 2."
    if kind == "document.approved":
        return f"Chứng từ {code} - {title} đã được {actor} duyệt. Quy trình hoàn tất."
    if kind == "document.withdrawn":
        reason = f" Lý do: {event['comment']}" if event.get("comment") else ""
        return f"{actor} đã rút lại chứng từ {code} - {title}. Bạn không cần duyệt nữa.{reason}"
    if kind == "document.cancelled":
        return f"{actor} đã hủy chứng từ {code} - {title}. Lý do: {event['comment']}"
    if kind == "document.rejected":
        return f"Chứng từ {code} - {title} bị {actor} từ chối. Lý do: {event['comment']}"
    return f"Chứng từ {code} có cập nhật mới."


def subject_for(event: dict, to: str) -> str:
    if event["type"] == "document.forwarded":
        suffix = "đã qua cấp 1" if to == event["submitter"] else "cần bạn duyệt cấp 2"
        return f"[Chứng từ số] {event['code']}: {suffix}"
    template = SUBJECTS.get(event["type"], "{code}: có cập nhật mới")
    return "[Chứng từ số] " + template.format(code=event["code"])


def email_body(event: dict, to: str, base_url: str = "") -> str:
    """Nội dung email: câu thông báo như trong ứng dụng, kèm liên kết mở chứng từ nếu biết địa chỉ."""
    lines = [message_for(event, to), ""]
    if base_url:
        lines += [f"Mở chứng từ: {base_url.rstrip('/')}/documents/{event['doc_id']}", ""]
    lines.append("Đây là email tự động từ hệ thống Chứng từ số.")
    return "\n".join(lines)


def handle_event(repo, event: dict, mailer=None, base_url: str = "") -> int:
    """Trả về số thông báo đã ghi. Gọi lại nhiều lần với cùng sự kiện cho cùng kết quả.

    Email chỉ gửi cho thông báo mới tạo, nên sự kiện bị giao lại không gửi email lần nữa.
    Gửi email lỗi chỉ ghi log: thông báo trong ứng dụng đã lưu và không được thử lại vô hạn.
    """
    from .services import log  # import trễ: services.py import module này khi khởi động
    count = 0
    users = {u["email"]: u for u in repo.list_users()}
    for email in recipients(list(users.values()), event):
        message = message_for(event, email)
        created = repo.add_notification({
            "id": f"{event['id']}__{email}",
            "to": email,
            "doc_id": event["doc_id"],
            "code": event["code"],
            "message": message,
            "at": event["at"],
            "read": False,
        })
        count += 1
        if (mailer is not None and created and users[email].get("status", "active") == "active"
                and wants_email(users[email])):
            try:
                mailer.send(email, subject_for(event, email), email_body(event, email, base_url))
            except Exception as exc:
                log("ERROR", "Không gửi được email thông báo", to=email,
                    event_type=event["type"], error=str(exc))
    return count
