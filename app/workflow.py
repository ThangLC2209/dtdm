"""Quy tắc nghiệp vụ của quy trình phê duyệt chứng từ.

Mọi hàm ở đây đều thuần (không đọc/ghi cơ sở dữ liệu, không gọi mạng) nên:
  * kiểm thử được bằng unit test,
  * chạy an toàn bên trong transaction của Firestore (transaction có thể bị chạy lại).
"""
from __future__ import annotations

import uuid

PENDING_L1 = "PENDING_L1"
PENDING_L2 = "PENDING_L2"
APPROVED = "APPROVED"
REJECTED = "REJECTED"
WITHDRAWN = "WITHDRAWN"
CANCELLED = "CANCELLED"

STATUS_LABELS = {
    PENDING_L1: "Chờ trưởng bộ phận duyệt",
    PENDING_L2: "Chờ kế toán trưởng duyệt",
    APPROVED: "Đã duyệt",
    REJECTED: "Bị từ chối",
    WITHDRAWN: "Đã rút lại",
    CANCELLED: "Đã hủy",
}

ROLES = {
    "employee": "Nhân viên",
    "manager": "Trưởng bộ phận",
    "accountant": "Kế toán trưởng",
    "admin": "Quản trị",
}

DOC_TYPES = {
    "invoice": "Hóa đơn",
    "payment_request": "Đề nghị thanh toán",
    "receipt": "Phiếu thu",
    "payment_voucher": "Phiếu chi",
    "contract": "Hợp đồng",
    "other": "Khác",
}

DEPARTMENTS = ["Kinh doanh", "Kỹ thuật", "Hành chính - Nhân sự", "Tài chính - Kế toán"]

ACTION_LABELS = {
    "submit": "Nộp chứng từ",
    "approve": "Duyệt",
    "reject": "Từ chối",
    "resubmit": "Nộp lại",
    "withdraw": "Rút lại",
    "cancel": "Hủy",
    # Chỉ ghi nhật ký kiểm toán, không đổi trạng thái chứng từ và không hiện trong lịch sử xử lý
    "preview": "Xem trước",
    "download": "Tải xuống",
}
# Các hành động chỉ để kiểm toán truy cập tệp; phần còn lại là thao tác xử lý chứng từ
ACCESS_ACTIONS = ("preview", "download")
PROCESS_ACTIONS = tuple(a for a in ACTION_LABELS if a not in ACCESS_ACTIONS)


class WorkflowError(Exception):
    """Thao tác không hợp lệ theo quy tắc nghiệp vụ (trả về HTTP 400/403)."""


def initial_status(submitter: dict) -> str:
    """Chứng từ do trưởng bộ phận tự nộp bỏ qua cấp 1 và đi thẳng tới kế toán trưởng."""
    return PENDING_L2 if submitter["role"] == "manager" else PENDING_L1


def missing_approver(submitter: dict, amount: int, users: list[dict], threshold: int) -> str | None:
    """Lý do chứng từ sắp nộp không có người duyệt ở một bước nào đó; None nếu đủ người.

    Không nhận chứng từ mà không ai có quyền duyệt, để chứng từ không bị treo vô thời hạn.
    Người nộp không tự duyệt được, tài khoản bị khóa hoặc chưa được duyệt không tính.
    """
    approvers = [u for u in users
                 if u["email"] != submitter["email"] and u.get("status", "active") == "active"]
    if initial_status(submitter) == PENDING_L1:
        if not any(u["role"] == "manager" and u["department"] == submitter["department"]
                   for u in approvers):
            return (f"Bộ phận {submitter['department']} chưa có trưởng bộ phận để duyệt cấp 1. "
                    "Hãy liên hệ quản trị viên.")
        if amount < threshold:
            return None
    if not any(u["role"] == "accountant" for u in approvers):
        return "Chưa có kế toán trưởng nào khác để duyệt cấp 2. Hãy liên hệ quản trị viên."
    return None


def can_view(user: dict, doc: dict) -> bool:
    if user["role"] in ("admin", "accountant"):
        return True
    if doc["submitter"] == user["email"]:
        return True
    return user["role"] == "manager" and doc["department"] == user["department"]


def can_decide(user: dict, doc: dict) -> bool:
    """Người dùng có được duyệt/từ chối chứng từ ở trạng thái hiện tại không."""
    if doc["submitter"] == user["email"]:
        return False  # tách biệt nhiệm vụ: không ai tự duyệt chứng từ của mình
    if doc["status"] == PENDING_L1:
        return user["role"] == "manager" and user["department"] == doc["department"]
    if doc["status"] == PENDING_L2:
        return user["role"] == "accountant"
    return False


def can_resubmit(user: dict, doc: dict) -> bool:
    """Người nộp sửa và nộp lại chứng từ bị từ chối hoặc chứng từ chính mình đã rút lại."""
    return doc["status"] in (REJECTED, WITHDRAWN) and doc["submitter"] == user["email"]


def can_withdraw(user: dict, doc: dict) -> bool:
    """Chỉ người nộp được rút lại, và chỉ khi chứng từ còn đang chờ duyệt."""
    return doc["status"] in (PENDING_L1, PENDING_L2) and doc["submitter"] == user["email"]


def can_cancel(user: dict, doc: dict) -> bool:
    """Người nộp hủy hẳn chứng từ bị từ chối hoặc đã rút lại mà không định nộp lại nữa."""
    return doc["status"] in (REJECTED, WITHDRAWN) and doc["submitter"] == user["email"]


def _audit(doc: dict, user: dict, action: str, from_status: str | None, to_status: str,
           comment: str, now: str) -> dict:
    return {
        "id": uuid.uuid4().hex,
        "doc_id": doc["id"],
        "code": doc["code"],
        "at": now,
        "actor": user["email"],
        "actor_name": user["name"],
        "actor_role": user["role"],
        "action": action,
        "from_status": from_status,
        "to_status": to_status,
        "comment": comment,
    }


def file_access_audit(action: str, doc: dict, user: dict, version: dict, now: str) -> dict:
    """Bản ghi kiểm toán cho lượt xem trước hoặc tải xuống tệp; trạng thái chứng từ giữ nguyên."""
    assert action in ACCESS_ACTIONS
    comment = f"Phiên bản {version['version']}: {version['filename']}"[:1000]
    return _audit(doc, user, action, doc["status"], doc["status"], comment, now)


def preview_audit(doc: dict, user: dict, version: dict, now: str) -> dict:
    return file_access_audit("preview", doc, user, version, now)


def _event(event_type: str, doc: dict, user: dict, status: str, comment: str, now: str) -> dict:
    return {
        "id": uuid.uuid4().hex,
        "type": event_type,
        "doc_id": doc["id"],
        "code": doc["code"],
        "title": doc["title"],
        "department": doc["department"],
        "submitter": doc["submitter"],
        "status": status,
        "actor": user["email"],
        "actor_name": user["name"],
        "comment": comment,
        "at": now,
    }


def submit(doc: dict, user: dict, now: str, note: str = "") -> tuple[dict, dict]:
    """Trả về (bản ghi nhật ký, sự kiện) cho một chứng từ vừa được tạo. `note`: lời cam kết lưu vào nhật ký."""
    return (
        _audit(doc, user, "submit", None, doc["status"], note, now),
        _event("document.submitted", doc, user, doc["status"], "", now),
    )


def decide(doc: dict, user: dict, action: str, comment: str, threshold: int,
           now: str) -> tuple[dict, dict, dict]:
    """Duyệt hoặc từ chối. Trả về (các trường cần cập nhật, bản ghi nhật ký, sự kiện)."""
    if action not in ("approve", "reject"):
        raise WorkflowError("Thao tác không hợp lệ.")
    if not can_decide(user, doc):
        raise WorkflowError("Bạn không có quyền xử lý chứng từ này ở trạng thái hiện tại.")
    comment = (comment or "").strip()
    if action == "reject" and not comment:
        raise WorkflowError("Cần nêu lý do khi từ chối.")

    current = doc["status"]
    level = 1 if current == PENDING_L1 else 2
    if action == "reject":
        new_status, event_type = REJECTED, "document.rejected"
    elif level == 1 and doc["amount"] >= threshold:
        new_status, event_type = PENDING_L2, "document.forwarded"
    else:
        new_status, event_type = APPROVED, "document.approved"

    decision = {
        "level": level,
        "decision": action,
        "by": user["email"],
        "by_name": user["name"],
        "at": now,
        "comment": comment,
    }
    updates = {
        "status": new_status,
        "updated_at": now,
        "approvals": list(doc.get("approvals", [])) + [decision],
    }
    return (
        updates,
        _audit(doc, user, action, current, new_status, comment, now),
        _event(event_type, doc, user, new_status, comment, now),
    )


def withdraw(doc: dict, user: dict, reason: str, now: str) -> tuple[dict, dict, dict]:
    """Người nộp rút lại chứng từ đang chờ duyệt. Trả về (cập nhật, nhật ký, sự kiện).

    Sự kiện mang thêm `from_status` để worker báo đúng người đang được giao duyệt.
    """
    if not can_withdraw(user, doc):
        raise WorkflowError("Chỉ người nộp được rút lại chứng từ đang chờ duyệt.")
    reason = (reason or "").strip()
    current = doc["status"]
    updates = {"status": WITHDRAWN, "updated_at": now}
    event = _event("document.withdrawn", doc, user, WITHDRAWN, reason, now)
    event["from_status"] = current
    return (
        updates,
        _audit(doc, user, "withdraw", current, WITHDRAWN, reason, now),
        event,
    )


def cancel(doc: dict, user: dict, reason: str, now: str) -> tuple[dict, dict, dict]:
    """Hủy hẳn chứng từ: trạng thái cuối, không nộp lại được. Trả về (cập nhật, nhật ký, sự kiện).

    Chứng từ không bị xóa: vẫn nằm trong danh sách và nhật ký để đối chiếu và kiểm toán.
    Không ai đang chờ xử lý (chứng từ đã bị từ chối hoặc rút lại) nên không có người nhận thông báo.
    """
    if not can_cancel(user, doc):
        raise WorkflowError("Chỉ người nộp được hủy chứng từ đã bị từ chối hoặc đã rút lại.")
    reason = (reason or "").strip()
    if not reason:
        raise WorkflowError("Cần nêu lý do khi hủy chứng từ.")
    current = doc["status"]
    updates = {"status": CANCELLED, "updated_at": now}
    event = _event("document.cancelled", doc, user, CANCELLED, reason, now)
    event["from_status"] = current
    return (
        updates,
        _audit(doc, user, "cancel", current, CANCELLED, reason, now),
        event,
    )


def resubmit(doc: dict, user: dict, file_meta: dict, note: str,
             now: str) -> tuple[dict, dict, dict]:
    """Người nộp tải phiên bản tệp mới sau khi bị từ chối hoặc đã rút; quy trình duyệt bắt đầu lại."""
    if not can_resubmit(user, doc):
        raise WorkflowError("Chỉ người nộp mới được nộp lại chứng từ đã bị từ chối hoặc đã rút lại.")
    note = (note or "").strip()
    new_status = initial_status(user)
    versions = list(doc.get("versions", []))
    versions.append({**file_meta, "version": len(versions) + 1, "uploaded_at": now,
                     "uploaded_by": user["email"]})
    updates = {"status": new_status, "updated_at": now, "versions": versions}
    return (
        updates,
        _audit(doc, user, "resubmit", doc["status"], new_status, note, now),
        _event("document.resubmitted", doc, user, new_status, note, now),
    )
