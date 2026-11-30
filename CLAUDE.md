# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Hướng dẫn làm việc

- Trao đổi, giải thích và báo cáo tiến độ với người dùng bằng tiếng Việt.
- Viết kế hoạch triển khai, README, hướng dẫn cài đặt và triển khai Azure bằng tiếng Việt.
- Viết chú thích trong source code bằng tiếng Việt.
- Giao diện ứng dụng dùng tiếng Việt có dấu.
- Giữ tên biến, hàm, lớp và thuật ngữ kỹ thuật bằng tiếng Anh.
- Bảo toàn chức năng nghiệp vụ hiện có khi thay đổi giao diện hoặc hạ tầng.
- Mục tiêu triển khai là Microsoft Azure. Nhánh phát triển hiện tại: `feature/azure-deployment`.

## Lệnh thường dùng

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements-local.txt              # đủ để chạy local và toàn bộ test
python -m pytest -q                                # toàn bộ test (không cần cloud)
python -m pytest tests/test_app.py -q -k withdraw  # lọc theo tên test
python -m pytest "tests/test_app.py::test_access_control[sql]" -q   # một test, một backend
python scripts/seed_demo.py && python main.py      # chạy local: http://127.0.0.1:8080, AUTH_MODE=demo
```

Chạy thử chế độ mật khẩu: đặt `AUTH_MODE=password`, `ADMIN_EMAILS`, `ADMIN_BOOTSTRAP_CODE` (≥16 ký tự), `SECRET_KEY`. Dự án chưa cấu hình linter. `requirements.txt` (bản container) có thêm Azure SDK, `pyodbc`, `gunicorn` và các gói GCP cũ; test backend Azure không cần cài chúng vì SDK được import trễ hoặc được mock.

Triển khai: `deploy/azure-deploy.ps1` (PowerShell, cần `az login`), hướng dẫn trong `docs/DEPLOY.md`. `deploy/deploy.sh` và `deploy/cleanup.sh` là script GCP cũ.

## Kiến trúc

**Một giao diện repository, ba backend.** `services.build_services(config)` chọn theo `BACKEND` và trả `Services(repo, storage, publisher)`: `backends/local.py` (JSON + thư mục tệp; đặt `LOCAL_SQL_URL` thì local dùng `AzureSQLRepo` trên MySQL/SQLite của máy), `backends/azure.py` (Azure SQL, Blob, Service Bus), `backends/gcp.py` (bản cũ). Mọi repository nhận và trả về **cùng dạng dict** (ví dụ chứng từ có `versions` và `approvals` lồng bên trong, thời gian là chuỗi ISO UTC dạng `2026-11-16T03:00:00.000Z`). Routes, workflow và worker không biết backend nào đang chạy. Thêm phương thức repository thì phải thêm cho cả `LocalRepo` và `AzureSQLRepo`.

**Luồng đổi trạng thái chứng từ** (nộp, duyệt, từ chối, rút lại, nộp lại, hủy):
1. `workflow.py` chứa hàm thuần, trả về `(updates, audit, event)` và ném `WorkflowError` khi sai quy tắc. Không đọc ghi dữ liệu.
2. Route bọc hàm workflow trong closure `change(doc)` trả `(updates, audit)` rồi gọi `repo.transition(doc_id, change)`. Repository đọc chứng từ có khóa dòng, gọi closure, ghi cập nhật và nhật ký trong cùng transaction. Sự kiện được giữ qua `events[:] = [event]` vì transaction có thể chạy lại.
3. Sau khi commit, route gọi `publish(event)`. Lỗi phát sự kiện chỉ ghi log, không làm hỏng thao tác đã lưu.

**Sự kiện thành thông báo.** `worker.handle_event(repo, event, mailer, base_url)` chọn người nhận (`worker.recipients`) và ghi thông báo với id `"{event_id}__{email}"`, nên giao lại sự kiện không tạo bản sao. `repo.add_notification` trả `True` khi tạo mới; email (`app/mailer.py`, `MAIL_BACKEND` none|console|acs) chỉ gửi cho thông báo mới, bỏ qua người đã tắt (`users.email_notifications`, `worker.wants_email`; trang `/account`), và lỗi gửi chỉ ghi log. Email đặt lại mật khẩu không phụ thuộc lựa chọn này. `Services.mailer` là `None` khi tắt email. Local gọi thẳng trong tiến trình; Azure đi qua Service Bus tới tiến trình riêng `python worker.py` (gọi `app.servicebus_worker.run`); GCP dùng Pub/Sub push vào `/internal/pubsub` (chỉ mở khi `ENABLE_WORKER`).

**Xem trước tệp** (`routes.preview`, `app/preview.py`, `app/static/viewer.js`): quyền kiểm tra bằng `get_viewable_document`, rồi phiên bản chỉ được tìm trong chính chứng từ đó (không bao giờ dựng đường dẫn Blob từ URL). PDF và ảnh được trả nguyên bản qua ứng dụng và dựng ở trình duyệt (pdf.js trong `static/vendor/pdfjs`, ảnh vẽ lên canvas). DOCX/XLSX được `preview.render_html` chuyển sang HTML (mammoth + nh3 cho DOCX, openpyxl chế độ chỉ đọc cho XLSX) và phục vụ với CSP `sandbox; default-src 'none'`, nhúng vào iframe `sandbox=""`. `preview.validate_upload` kiểm tra cấu trúc gói Office và từ chối macro khi tải lên. Mỗi lượt xem ghi một dòng kiểm toán `preview` qua `repo.add_audit` (gộp trong 10 phút, lỗi ghi chỉ log); dòng này bị lọc khỏi lịch sử xử lý ở trang chi tiết. CSP của trang chỉ cho script cùng nguồn nên trình xem là tệp tĩnh riêng, không có script nội tuyến. Khung HTML của trình xem là macro `viewer_stage` trong `templates/_viewer.html`, dùng chung cho trang chi tiết và trang nộp chứng từ. Ở trang nộp, `static/newdoc-preview.js` gửi sự kiện `viewer:open` kèm đối tượng `File` cho `viewer.js` (khung `data-local`): PDF và ảnh được dựng ngay trong trình duyệt, tệp không gửi lên máy chủ trước khi bấm Nộp; DOCX/XLSX cần máy chủ chuyển đổi nên chỉ hiện ghi chú.

**Quét mã độc** (`app/scan.py`, `storage.scan_status`, `routes.scan_gate`): chỉ bật khi `MALWARE_SCAN=1` và `BACKEND=azure`. Defender for Storage gắn index tag lên blob; `preview` và `download` chặn mọi trạng thái khác `No threats found` (kể cả lỗi khi đọc tag). Local và GCP luôn trả `clean`; test giả lập bằng cách thay `scan_status` của storage.

**Azure SQL** (`backends/azure.py`, thiết kế trong `docs/DATABASE.md`): lược đồ chuẩn hóa, repository tự ghép lại dict. `transition` chỉ chèn phần tử mới ở cuối `versions`/`approvals`. Ràng buộc `CHECK` sinh từ `wf.STATUS_LABELS`/`wf.ACTION_LABELS`, và `upgrade_check_constraints` thay ràng buộc cũ khi khởi động. SQLAlchemy bỏ qua `with_for_update()` trên SQL Server, nên khóa dòng dùng gợi ý bảng (`documents_lock_query`, `counter_lock_query`). Khởi động sẽ từ chối nếu phát hiện lược đồ JSON cũ (cột `payload`); khi đó cần chạy `scripts/migrate_sql_schema.py`.

**Xác thực và bảo mật** (`auth.py`, `routes.py`, `config.py`):
- `AUTH_MODE` là `demo` (chỉ local; đăng nhập bằng email và mật khẩu giả trong `DEMO_PASSWORDS` ở `services.py`, test dùng `Browser(app, email)` đã tự gửi mật khẩu đó), `password` hoặc `entra`. `config.validate_config` chặn khởi động khi chạy cloud với cấu hình không an toàn.
- Chế độ `entra` định danh bằng `oid` (`auth.resolve_entra_user`): tìm hồ sơ theo `oid` trước (`repo.get_user_by_oid`), chỉ gắn hồ sơ cùng UPN khi hồ sơ đó chưa có `oid`, từ chối khi UPN đã gắn `oid` khác, thiếu `oid` hợp lệ thì không đăng nhập. Admin gỡ liên kết bằng action `unlink` ở `/admin/users`.
- `before_request` gắn `g.user` và kiểm tra CSRF cho mọi POST (`session["csrf"]` so với trường form `csrf_token`), trừ `PUBLIC_ENDPOINTS`.
- Đăng ký email quản trị cần `ADMIN_BOOTSTRAP_CODE`. Giới hạn thử sai (`throttle.py`, lưu trong `app.extensions["throttles"]`): `make_throttle` dùng `SharedThrottle` (bảng `throttle_hits`, dùng chung mọi replica) khi repository có `throttle_hits` (Azure SQL, local với `LOCAL_SQL_URL`), ngược lại `Throttle` trong bộ nhớ từng tiến trình. Test đổi đồng hồ bằng thuộc tính `clock`; bộ đếm dùng chung dùng epoch (`time.time`).
- Quên mật khẩu (`/forgot-password`, `/reset-password/<token>`) chỉ bật ở chế độ `password` khi có mailer. Token lưu dạng băm SHA-256 qua `repo.create_password_reset`/`consume_password_reset` (dùng một lần). Liên kết trong email dựng từ `PUBLIC_BASE_URL`, không từ header `Host`; trên cloud cấu hình thiếu giá trị này bị chặn khởi động.
- Quyền xem và duyệt luôn kiểm tra phía máy chủ bằng `wf.can_view`, `wf.can_decide`, `wf.can_withdraw`, `wf.can_resubmit`, `wf.can_cancel`.

## Khi thêm trạng thái hoặc hành động mới

Cập nhật `STATUS_LABELS`/`ACTION_LABELS` trong `workflow.py`, thêm nhánh người nhận và nội dung trong `worker.py`, thêm class `status-<mã viết thường>` và `stat-<mã>` trong `app/static/style.css`, và kiểm tra số cột lưới `.stats` (dashboard hiển thị một ô cho mỗi trạng thái, hiện 4 cột). Thêm tiêu đề cột ngắn cho trạng thái mới trong `short_status` của `app/templates/reports.html` (thiếu thì bảng dùng tên đầy đủ và tràn ngang). Nhớ thêm `can_<hành động>` vào quyền kiểm tra phía máy chủ. Hành động chỉ để kiểm toán truy cập tệp (`preview`, `download`, gom trong `wf.ACCESS_ACTIONS`) phải bị lọc khỏi `history` trong `document_detail`.

## Test

- Fixture `app` trong `tests/test_app.py` có tham số `local` và `sql`: mỗi test HTTP chạy với `LocalRepo` và với `AzureSQLRepo` trên SQLite (đã bật khóa ngoại). Lớp `Browser` tự gắn CSRF token; `pw_app` là app ở chế độ mật khẩu.
- `tests/office.py` dựng DOCX/XLSX nhỏ (kể cả bản mang macro, ảnh SVG, liên kết `javascript:`) cho test xem trước; test chuyển đổi thuần nằm ở `tests/test_preview.py`.
- Cấu hình test truyền qua `create_app(overrides)`. Test thay `app.extensions["svc"].mailer` bằng `FakeMailer` (trong `tests/test_app.py`) để kiểm tra email. Throttle có thuộc tính `clock` để test thay bằng đồng hồ giả, không dùng `sleep`.
- Logic nghiệp vụ mới viết test thuần trong `tests/test_workflow.py` trước. Quy ước chi tiết ở skill `.claude/skills/test-conventions/SKILL.md`; quy trình duyệt ở `document-approval-workflow`; checklist triển khai ở `azure-deploy-checklist`; vận hành từng dịch vụ Azure ở `azure-sql`, `azure-blob-storage`, `azure-service-bus-worker`, `azure-email-acs`, `azure-identity-keyvault`, `azure-operations`.
