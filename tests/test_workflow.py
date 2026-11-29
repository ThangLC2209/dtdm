"""Kiểm thử quy tắc nghiệp vụ (hàm thuần, không cần hạ tầng)."""
import pytest

from app import workflow as wf

NOW = "2026-11-16T03:00:00.000Z"
THRESHOLD = 20_000_000

AN = {"email": "an@example.com", "name": "An", "role": "employee", "department": "Kinh doanh"}
CUONG = {"email": "cuong@example.com", "name": "Cường", "role": "manager", "department": "Kinh doanh"}
DUNG = {"email": "dung@example.com", "name": "Dung", "role": "manager", "department": "Kỹ thuật"}
HOA = {"email": "hoa@example.com", "name": "Hoa", "role": "accountant", "department": "Tài chính - Kế toán"}
ADMIN = {"email": "admin@example.com", "name": "Admin", "role": "admin", "department": "Hành chính - Nhân sự"}


def make_doc(submitter=AN, amount=5_000_000, status=None):
    return {"id": "d1", "code": "CT-2026-0001", "title": "Hóa đơn", "amount": amount,
            "department": submitter["department"], "submitter": submitter["email"],
            "status": status or wf.initial_status(submitter), "versions": [{"version": 1}],
            "approvals": []}


def test_small_amount_is_approved_after_level_1():
    updates, audit, event = wf.decide(make_doc(), CUONG, "approve", "", THRESHOLD, NOW)
    assert updates["status"] == wf.APPROVED
    assert audit["from_status"] == wf.PENDING_L1 and audit["to_status"] == wf.APPROVED
    assert event["type"] == "document.approved"


def test_amount_at_threshold_goes_to_level_2():
    updates, _, event = wf.decide(make_doc(amount=THRESHOLD), CUONG, "approve", "", THRESHOLD, NOW)
    assert updates["status"] == wf.PENDING_L2
    assert event["type"] == "document.forwarded"


def test_level_2_approval_completes_the_flow():
    doc = make_doc(amount=50_000_000, status=wf.PENDING_L2)
    updates, _, _ = wf.decide(doc, HOA, "approve", "Đủ hồ sơ", THRESHOLD, NOW)
    assert updates["status"] == wf.APPROVED
    assert updates["approvals"][-1]["level"] == 2


def test_reject_requires_a_reason():
    with pytest.raises(wf.WorkflowError):
        wf.decide(make_doc(), CUONG, "reject", "   ", THRESHOLD, NOW)
    updates, _, event = wf.decide(make_doc(), CUONG, "reject", "Thiếu chữ ký", THRESHOLD, NOW)
    assert updates["status"] == wf.REJECTED and event["comment"] == "Thiếu chữ ký"


@pytest.mark.parametrize("actor", [AN, DUNG, HOA, ADMIN])
def test_only_the_department_manager_decides_at_level_1(actor):
    with pytest.raises(wf.WorkflowError):
        wf.decide(make_doc(), actor, "approve", "", THRESHOLD, NOW)


@pytest.mark.parametrize("actor", [AN, CUONG, ADMIN])
def test_only_the_accountant_decides_at_level_2(actor):
    with pytest.raises(wf.WorkflowError):
        wf.decide(make_doc(status=wf.PENDING_L2), actor, "approve", "", THRESHOLD, NOW)


def test_nobody_approves_their_own_document():
    doc = make_doc(submitter=CUONG)
    assert doc["status"] == wf.PENDING_L2  # chứng từ của trưởng bộ phận đi thẳng tới cấp 2
    assert not wf.can_decide(CUONG, doc)
    own = make_doc(submitter=HOA, status=wf.PENDING_L2)
    assert not wf.can_decide(HOA, own)


@pytest.mark.parametrize("status", [wf.APPROVED, wf.REJECTED])
def test_finished_documents_cannot_be_decided_again(status):
    with pytest.raises(wf.WorkflowError):
        wf.decide(make_doc(status=status), CUONG, "approve", "", THRESHOLD, NOW)


def test_resubmit_adds_a_version_and_restarts_the_flow():
    doc = make_doc(status=wf.REJECTED)
    updates, audit, event = wf.resubmit(doc, AN, {"filename": "v2.pdf"}, "Đã bổ sung", NOW)
    assert updates["status"] == wf.PENDING_L1
    assert [v["version"] for v in updates["versions"]] == [1, 2]
    assert audit["action"] == "resubmit" and event["type"] == "document.resubmitted"


def test_resubmit_is_limited_to_the_submitter_of_a_rejected_document():
    with pytest.raises(wf.WorkflowError):
        wf.resubmit(make_doc(status=wf.REJECTED), CUONG, {}, "", NOW)
    with pytest.raises(wf.WorkflowError):
        wf.resubmit(make_doc(status=wf.PENDING_L1), AN, {}, "", NOW)


def test_visibility_follows_role_and_department():
    doc = make_doc()
    assert wf.can_view(AN, doc) and wf.can_view(CUONG, doc)
    assert wf.can_view(HOA, doc) and wf.can_view(ADMIN, doc)
    assert not wf.can_view(DUNG, doc)
    other = {**AN, "email": "khac@example.com"}
    assert not wf.can_view(other, doc)


# ---------------------------------------------------------------------------- rút lại
@pytest.mark.parametrize("status", [wf.PENDING_L1, wf.PENDING_L2])
def test_submitter_can_withdraw_a_pending_document(status):
    updates, audit, event = wf.withdraw(make_doc(status=status), AN, " Nhầm số tiền ", NOW)
    assert updates == {"status": wf.WITHDRAWN, "updated_at": NOW}
    assert audit["action"] == "withdraw" and audit["from_status"] == status
    assert audit["comment"] == "Nhầm số tiền"
    assert event["type"] == "document.withdrawn" and event["from_status"] == status


@pytest.mark.parametrize("actor", [CUONG, HOA, ADMIN, DUNG])
def test_only_the_submitter_can_withdraw(actor):
    with pytest.raises(wf.WorkflowError):
        wf.withdraw(make_doc(), actor, "", NOW)


@pytest.mark.parametrize("status", [wf.APPROVED, wf.REJECTED, wf.WITHDRAWN])
def test_finished_or_withdrawn_documents_cannot_be_withdrawn(status):
    assert not wf.can_withdraw(AN, make_doc(status=status))
    with pytest.raises(wf.WorkflowError):
        wf.withdraw(make_doc(status=status), AN, "", NOW)


def test_withdrawn_document_cannot_be_decided_but_can_be_resubmitted():
    doc = make_doc(status=wf.WITHDRAWN)
    assert not wf.can_decide(CUONG, doc)
    updates, audit, _ = wf.resubmit(doc, AN, {"filename": "v2.pdf"}, "Đã sửa", NOW)
    assert updates["status"] == wf.PENDING_L1 and audit["from_status"] == wf.WITHDRAWN
    assert not wf.can_resubmit(CUONG, doc)  # chỉ người nộp


# ---------------------------------------------------------------------------- hủy
@pytest.mark.parametrize("status", [wf.REJECTED, wf.WITHDRAWN])
def test_submitter_can_cancel_a_closed_document_with_a_reason(status):
    updates, audit, event = wf.cancel(make_doc(status=status), AN, " Không nộp lại nữa ", NOW)
    assert updates == {"status": wf.CANCELLED, "updated_at": NOW}
    assert audit["action"] == "cancel" and audit["from_status"] == status
    assert audit["to_status"] == wf.CANCELLED and audit["comment"] == "Không nộp lại nữa"
    assert event["type"] == "document.cancelled" and event["from_status"] == status


@pytest.mark.parametrize("reason", ["", "   ", None])
def test_cancel_requires_a_reason(reason):
    with pytest.raises(wf.WorkflowError, match="lý do"):
        wf.cancel(make_doc(status=wf.REJECTED), AN, reason, NOW)


@pytest.mark.parametrize("actor", [CUONG, HOA, ADMIN, DUNG])
def test_only_the_submitter_can_cancel(actor):
    with pytest.raises(wf.WorkflowError):
        wf.cancel(make_doc(status=wf.REJECTED), actor, "Lý do", NOW)


@pytest.mark.parametrize("status", [wf.PENDING_L1, wf.PENDING_L2, wf.APPROVED, wf.CANCELLED])
def test_only_rejected_or_withdrawn_documents_can_be_cancelled(status):
    # Đang chờ duyệt phải rút lại trước; đã duyệt và đã hủy là trạng thái cuối
    assert not wf.can_cancel(AN, make_doc(status=status))
    with pytest.raises(wf.WorkflowError):
        wf.cancel(make_doc(status=status), AN, "Lý do", NOW)


def test_cancelled_document_is_final():
    doc = make_doc(status=wf.CANCELLED)
    assert not wf.can_decide(CUONG, doc) and not wf.can_decide(HOA, doc)
    assert not wf.can_resubmit(AN, doc) and not wf.can_withdraw(AN, doc)
    with pytest.raises(wf.WorkflowError):
        wf.resubmit(doc, AN, {"filename": "v2.pdf"}, "", NOW)
    assert wf.can_view(AN, doc) and wf.can_view(ADMIN, doc)  # vẫn xem được để đối chiếu


@pytest.mark.parametrize("status", [wf.PENDING_L1, wf.APPROVED, wf.REJECTED, wf.CANCELLED])
def test_preview_audit_never_changes_the_document_status(status):
    doc = make_doc(status=status)
    entry = wf.preview_audit(doc, CUONG, {"version": 2, "filename": "hoa-don.pdf"}, NOW)
    assert entry["action"] == "preview" and entry["actor"] == CUONG["email"] and entry["at"] == NOW
    assert entry["from_status"] == entry["to_status"] == status
    assert entry["comment"] == "Phiên bản 2: hoa-don.pdf" and "preview" in wf.ACTION_LABELS
