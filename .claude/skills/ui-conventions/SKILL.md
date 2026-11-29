---
name: ui-conventions
description: Quy ước giao diện của Chứng từ số (Jinja2 + CSS thuần, tiếng Việt, CSP nghiêm ngặt). Dùng khi thêm hoặc sửa template trong app/templates, CSS trong app/static/style.css, hoặc JavaScript trong app/static.
---

# Quy ước giao diện

## Ngôn ngữ
- Mọi chữ hiển thị là **tiếng Việt có dấu**. Tên biến, class CSS, endpoint giữ tiếng Anh.
- Số tiền dùng filter `|money` (`1.500.000 ₫`), thời gian dùng `|vntime` (giờ Việt Nam), dung lượng dùng `|filesize`. Không tự định dạng trong template.
- Nhãn trạng thái, vai trò, loại chứng từ lấy từ biến toàn cục `STATUS_LABELS`, `ROLES`, `DOC_TYPES`, `ACTION_LABELS` (do `inject_globals` trong `app/routes.py` cung cấp), không viết cứng.

## CSP: không có mã nội tuyến
Header mặc định là `default-src 'self'; frame-ancestors 'none'` (`security_headers` trong `app/routes.py`), nên trình duyệt **chặn**:
- `<script>...</script>` viết trong trang, thuộc tính `onclick=`, `onsubmit=`, `href="javascript:..."`.
- Thuộc tính `style="..."` và thẻ `<style>`.
- Tài nguyên từ CDN hay domain khác (font, thư viện JS, ảnh).

Cách làm đúng:
- JavaScript đặt ở tệp riêng trong `app/static/` (ví dụ `auth.js`, `viewer.js`) và nạp bằng `<script src="{{ url_for('static', filename='...') }}" defer>` trong `{% block scripts %}`.
- Đánh dấu phần tử cần JS bằng thuộc tính `data-*` (ví dụ `data-reveal` cho ô mật khẩu), JS tự tìm và gắn sự kiện.
- Kiểu dáng viết thành class trong `app/static/style.css`. Thư viện bên thứ ba phải tải về `app/static/vendor/`.

## Bố cục template
- Trang trong ứng dụng: `{% extends "base.html" %}` và viết nội dung trong `{% block content %}`. Menu dọc (`.sidebar`) chỉ hiện khi đã đăng nhập.
- Trang xác thực (đăng nhập, đăng ký, quên/đặt lại mật khẩu): `{% extends "_auth.html" %}` và viết trong `{% block auth_card %}`.
- Bảng chứng từ dùng macro `doc_table` trong `_macros.html`; huy hiệu trạng thái dùng `status_badge`. Mỗi `<td>` cần `data-label` để hiển thị dạng thẻ trên điện thoại.
- Biểu mẫu POST luôn có `<input type="hidden" name="csrf_token" value="{{ csrf_token }}">`, thiếu sẽ bị lỗi 400.
- Thông báo dùng `flash(message, "success")` hoặc `flash(message, "error")`; chỉ có hai loại này có CSS (`.flash-success`, `.flash-error`).

## CSS
- Dùng biến màu có sẵn trong `:root` (`--brand`, `--ink`, `--muted`, `--line`, `--amber`, `--violet`, `--green`, `--red` và bản `-tint`), không thêm mã màu mới nếu biến đã có.
- Thành phần có sẵn: `.card`, `.btn` (`btn-primary`, `btn-danger`, `btn-ghost`, `btn-sm`, `btn-block`), `.pill`, `.status-*`, `.form`, `.filters`, `.facts`, `.timeline`.
- Lưới co giãn dùng `minmax(0, 1fr)` thay cho `1fr` để nội dung dài không kéo tràn trang.
- Điểm ngắt màn hình: `1200px` (laptop nhỏ), `900px` (tablet, menu thành thanh ngang, bảng thành thẻ), `480px` (điện thoại).
- Thêm trạng thái chứng từ mới thì thêm cả `.status-<mã thường>` và `.stat-<mã thường>` (xem CLAUDE.md).

## Khả năng truy cập
- Nút chỉ có icon phải có `aria-label` (và `title` để hiện chú thích).
- Trang đang chọn trong menu có `aria-current="page"`.
- Ảnh có `alt` mô tả; SVG trang trí có `aria-hidden="true"`.

## Kiểm tra trước khi commit
- [ ] `python -m pytest -q` vẫn qua (test kiểm tra nhiều chuỗi tiếng Việt trên trang).
- [ ] Mở trang ở bề rộng 1440px và 375px: không tràn ngang (`document.documentElement.scrollWidth` bằng `innerWidth`).
- [ ] Console trình duyệt không có lỗi CSP (`Refused to execute inline script`, `Refused to apply inline style`).
- [ ] Đã thử khi đăng nhập bằng ít nhất hai vai trò khác nhau nếu trang hiển thị theo quyền.
- [ ] Server local không tự nạp lại template (`debug=False`): khởi động lại `python main.py` rồi `Ctrl + F5`.
