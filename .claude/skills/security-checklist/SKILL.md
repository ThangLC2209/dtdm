---
name: security-checklist
description: Checklist bảo mật mức code của Chứng từ số (đăng nhập, phân quyền, CSRF, tệp tải lên, bí mật, header). Dùng khi thêm hoặc sửa route, biểu mẫu, xác thực, phân quyền, xử lý tệp, cấu hình, hoặc trước khi merge một thay đổi có ảnh hưởng tới dữ liệu người dùng.
---

# Checklist bảo mật

Các lớp bảo vệ dưới đây **đã có sẵn**. Việc của người sửa code là không làm mất chúng và áp dụng đúng cho phần mới.

## 1. Đăng nhập và phiên
- Route mới cần đăng nhập phải có `@auth.login_required`, hoặc `@auth.roles_required(...)` nếu chỉ dành cho một số vai trò.
- Chỉ thêm endpoint vào `PUBLIC_ENDPOINTS` (`app/routes.py`) khi nó thật sự công khai (hiện chỉ `healthz`, `pubsub_push`, `static`). Endpoint trong danh sách này **bỏ qua cả xác thực lẫn CSRF**.
- Đăng nhập thành công phải gọi `session.clear()` trước khi gán `session["email"]` (chống cố định phiên), như các nhánh đăng nhập hiện có.
- Thông báo lỗi đăng nhập luôn chung chung ("Email hoặc mật khẩu không đúng"), không cho biết email có tồn tại hay không. `auth.verify_password` so với hash giả khi không có người dùng để thời gian phản hồi như nhau.
- Mật khẩu: tối thiểu `MIN_PASSWORD_LENGTH`, tối đa `MAX_PASSWORD_LENGTH` (chặn chuỗi dài làm tốn CPU khi băm), lưu bằng `auth.hash_password`, không bao giờ ghi ra log.
- Chức năng có thể bị dò (đăng nhập, đăng ký, quên mật khẩu) phải qua `Throttle` trong `app.extensions["throttles"]`. Lưu ý: bộ đếm nằm trong bộ nhớ từng tiến trình, chạy nhiều bản thì giới hạn lỏng theo số bản.
- So sánh bí mật (CSRF, mã khởi tạo, mật khẩu demo) bằng `hmac.compare_digest`, không dùng `==`.
- Token đặt lại mật khẩu chỉ lưu dạng băm (`token_hash`), dùng một lần. Liên kết trong email dựng từ `PUBLIC_BASE_URL`, không từ header `Host`.

## 2. Phân quyền
- **Mọi** kiểm tra quyền làm ở máy chủ bằng `wf.can_view`, `wf.can_decide`, `wf.can_resubmit`, `wf.can_withdraw`, `wf.can_cancel`. Ẩn nút trên giao diện không phải là phân quyền.
- Lấy chứng từ theo id từ URL luôn qua `get_viewable_document(doc_id)` (trả 404/403), không gọi thẳng `repo.get_document` trong route.
- Không ai duyệt chứng từ của chính mình; trưởng bộ phận chỉ duyệt chứng từ cùng bộ phận (xem skill `document-approval-workflow`).
- Danh sách và tệp Excel dùng `visible_documents`/`filtered_documents`, nên người dùng chỉ thấy chứng từ được phép. Thêm trang liệt kê mới thì dùng lại hai hàm này.
- Có thao tác thay đổi dữ liệu thì viết test cho trường hợp **bị từ chối** (người không có quyền nhận 403), không chỉ trường hợp thành công.

## 3. CSRF và biểu mẫu
- Mọi POST đều bị `before_request` kiểm tra trường `csrf_token`. Biểu mẫu mới phải có trường ẩn `csrf_token`.
- Thao tác thay đổi dữ liệu dùng POST, không dùng GET.
- Kiểm tra đầu vào ở máy chủ: độ dài tối đa, kiểu số (`parse_amount`), giá trị thuộc tập cho phép (`wf.DOC_TYPES`, `wf.STATUS_LABELS`, `SORT_KEYS`).

## 4. Tệp tải lên và tải xuống
- Tệp đi qua `read_upload`: chỉ nhận đuôi trong `ALLOWED_FILES`, kiểm chữ ký đầu tệp khớp đuôi, `previews.validate_upload` kiểm gói Office thật và từ chối macro, giới hạn 10 MB (`MAX_CONTENT_LENGTH`).
- Tên đối tượng lưu trữ tự sinh (`documents/<doc_id>/<uuid>/<tên đã secure_filename>`). Không bao giờ dựng đường dẫn Blob hay đường dẫn tệp từ dữ liệu người dùng gửi lên.
- Phiên bản tệp chỉ được tìm trong chính chứng từ đã kiểm quyền.
- Xem trước DOCX/XLSX: HTML sinh ra được lọc bằng `nh3` (`app/preview.py`), phục vụ với CSP có `sandbox` và `default-src 'none'` (`preview_headers` trong `app/routes.py`), rồi nhúng trong iframe `sandbox=""` (`app/static/viewer.js`). Đổi trình xem trước thì giữ đủ ba lớp này.

## 5. Header và trình duyệt
- `security_headers` đặt `Content-Security-Policy`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`. Chỉ nới lỏng cho từng response cụ thể (như route xem trước), không nới lỏng toàn cục.
- Jinja tự escape HTML. Không dùng `|safe` hay `Markup` với dữ liệu người dùng nhập.
- Cookie phiên: `HttpOnly`, `SameSite=Lax`, `Secure` khi chạy cloud (`config.py`).

## 6. Bí mật và cấu hình
- Không commit bí mật thật. Trên Azure, `SECRET_KEY`, mã khởi tạo quản trị, chuỗi kết nối email nằm trong Key Vault và được nạp qua `secretref`.
- `DEMO_PASSWORDS` trong `app/services.py` là mật khẩu **công khai**, chỉ dành cho máy cá nhân.
- `config.validate_config` chặn khởi động trên cloud khi cấu hình không an toàn (khóa yếu, chế độ demo, email console, thiếu `PUBLIC_BASE_URL`). Thêm cấu hình nhạy cảm mới thì thêm kiểm tra vào đây. Lưu ý hàm bỏ qua kiểm tra khi `BACKEND=local`, nên không bao giờ mở bản `local` ra Internet.
- Log (`services.log`) không chứa mật khẩu, token, liên kết đặt lại mật khẩu hay nội dung tệp.

## Trước khi merge
- [ ] `python -m pytest -q` qua toàn bộ, có test cho trường hợp bị từ chối của tính năng mới.
- [ ] Đã đọc lại diff theo 6 mục trên.
- [ ] Có thể chạy thêm `/security-review` để rà tự động.
