---
name: document-approval-workflow
description: Quy trình nộp, duyệt, từ chối và nộp lại chứng từ trong Chứng từ số, gồm vai trò, hạn mức và quy tắc tách nhiệm vụ. Dùng khi sửa app/workflow.py, routes liên quan đến duyệt, hoặc viết test nghiệp vụ.
---

# Quy trình phê duyệt chứng từ

Nguồn chính thức là `app/workflow.py`. Khi có mâu thuẫn, code thắng tài liệu này. Hãy cập nhật skill nếu quy tắc thay đổi.

## Trạng thái
| Mã | Nhãn hiển thị |
| --- | --- |
| `PENDING_L1` | Chờ trưởng bộ phận duyệt |
| `PENDING_L2` | Chờ kế toán trưởng duyệt |
| `APPROVED` | Đã duyệt |
| `REJECTED` | Bị từ chối |
| `WITHDRAWN` | Đã rút lại |
| `CANCELLED` | Đã hủy (trạng thái cuối) |

## Vai trò
- `employee`: nhân viên. Nộp chứng từ, xem chứng từ của mình, nộp lại khi bị từ chối.
- `manager`: trưởng bộ phận. Duyệt cấp 1 cho chứng từ cùng bộ phận. Chứng từ do chính trưởng bộ phận nộp đi thẳng tới `PENDING_L2`.
- `accountant`: kế toán trưởng. Duyệt cấp 2 và xem mọi chứng từ.
- `admin`: quản trị. Xem mọi chứng từ, quản lý người dùng. Không có quyền duyệt theo `can_decide`.

## Luồng
1. Nộp: trạng thái ban đầu là `PENDING_L1`, hoặc `PENDING_L2` nếu người nộp là trưởng bộ phận.
2. Cấp 1 (`PENDING_L1`): trưởng cùng bộ phận duyệt hoặc từ chối.
   - Từ chối: chuyển sang `REJECTED`.
   - Duyệt và `amount >= LEVEL2_THRESHOLD` (mặc định `20000000`): chuyển sang `PENDING_L2`.
   - Duyệt và số tiền nhỏ hơn hạn mức: chuyển sang `APPROVED`.
3. Cấp 2 (`PENDING_L2`): kế toán trưởng duyệt (`APPROVED`) hoặc từ chối (`REJECTED`).
4. Bị từ chối: chỉ người nộp được nộp lại (`resubmit`).
5. Rút lại (`withdraw`): chỉ người nộp, chỉ khi đang `PENDING_L1` hoặc `PENDING_L2`; chuyển sang `WITHDRAWN`, lý do không bắt buộc. Sự kiện `document.withdrawn` mang `from_status` để worker báo đúng người đang được giao duyệt. Chứng từ đã rút được nộp lại như chứng từ bị từ chối.
6. Hủy (`cancel`): chỉ người nộp, chỉ khi đang `REJECTED` hoặc `WITHDRAWN`, bắt buộc có lý do; chuyển sang `CANCELLED` (trạng thái cuối: không duyệt, rút, nộp lại được). Chứng từ không bị xóa nên vẫn hiện trong danh sách, báo cáo và nhật ký. Chứng từ đang chờ duyệt phải rút lại trước; chứng từ đã duyệt không rút và không hủy được. Sự kiện `document.cancelled` không có người nhận thông báo vì không ai đang chờ xử lý.

## Quy tắc bắt buộc
- Không ai tự duyệt chứng từ của mình (`can_decide` kiểm tra người nộp trước tiên).
- Không nhận chứng từ sẽ bị treo: `missing_approver` kiểm tra mọi bước duyệt đều có người hợp lệ (đang hoạt động, không phải người nộp) trước khi nộp và nộp lại. Route gọi nó **trước** `read_upload` để không lưu tệp của chứng từ bị từ chối.
- Từ chối phải có lý do. Chuỗi rỗng hoặc khoảng trắng bị từ chối với `WorkflowError`.
- Mọi thay đổi trạng thái tạo một bản ghi nhật ký kiểm toán (`_audit`) và một sự kiện (`_event`).
- Hàm trong `workflow.py` phải thuần: không đọc ghi cơ sở dữ liệu, không gọi mạng.
- Ngưỡng và vai trò lấy từ cấu hình, không được hard-code mới.

## Khi sửa quy trình
1. Viết test thuần trong `tests/test_workflow.py` trước: trường hợp đúng, trường hợp sai quyền, và biên hạn mức.
2. Chạy `python -m pytest -q`.
3. Kiểm tra nhật ký kiểm toán và thông báo vẫn được ghi.
4. Giữ nguyên nghiệp vụ hiện có, trừ khi người dùng yêu cầu đổi.
