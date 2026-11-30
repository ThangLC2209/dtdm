---
name: test-conventions
description: Quy ước viết và chạy test cho dự án Chứng từ số (Flask, pytest). Dùng khi thêm hoặc sửa test, hoặc khi cần chạy kiểm thử trước khi commit.
---

# Quy ước kiểm thử Chứng từ số

## Cấu trúc
- `tests/test_workflow.py`: quy tắc nghiệp vụ thuần trong `app/workflow.py`. Không cần hạ tầng, không gọi mạng. Dùng hằng `NOW`, `THRESHOLD` và các dict người dùng `AN`, `CUONG`, `HOA`, `ADMIN`, `DUNG`.
- `tests/test_app.py`: kiểm thử HTTP đầu-cuối. Fixture `app` có tham số `local` và `sql`, nên mỗi test chạy hai lần: với kho JSON và với lược đồ SQL chuẩn hóa (`AzureSQLRepo` trên SQLite). Dùng lớp `Browser` để tự gắn CSRF token như biểu mẫu thật.
- `tests/test_preview.py` và `tests/office.py`: chuyển đổi và kiểm tra gói DOCX/XLSX cho chức năng xem trước. `office.py` dựng tệp Office nhỏ tại chỗ (có thể gắn macro, ảnh SVG, liên kết `javascript:`) nên không cần tệp mẫu hay thư viện soạn thảo Word. Chuỗi bytes trong test chỉ được chứa ký tự ASCII.
- `tests/test_azure.py`: backend Azure. Lược đồ SQL được thử trên SQLite đã bật khóa ngoại; Service Bus dùng mock. Không gọi Azure thật. Dữ liệu test phải hợp lệ với khóa ngoại: tạo người dùng và chứng từ trước (hàm `make_doc`).
- `tests/test_reports.py`: tổng hợp báo cáo trong `app/reports.py` (hàm thuần).
- Email: test thay `svc.mailer` bằng `FakeMailer` (ghi lại thay vì gửi); kiểm tra gửi một lần cho mỗi sự kiện, lỗi gửi không làm hỏng thao tác, liên kết đặt lại mật khẩu dùng một lần và hết hạn (giả `routes.utcnow`). Không gọi ACS thật.
- `tests/test_throttle.py`: bộ giới hạn thử sai trong `app/throttle.py`; dùng đồng hồ giả, không `sleep`.
- `tests/conftest.py`: chỉ thêm thư mục gốc vào `sys.path`. Không thêm logic test vào đây.

## Quy tắc viết
1. Đặt tên hàm theo hành vi: `test_<điều kiện>_<kết quả>`, ví dụ `test_amount_at_threshold_goes_to_level_2`.
2. Logic nghiệp vụ mới phải có test thuần trong `test_workflow.py` trước khi có test HTTP.
3. Test HTTP chỉ kiểm tra tích hợp (route, quyền, redirect, lưu dữ liệu). Không lặp lại toàn bộ quy tắc nghiệp vụ ở đây.
4. Mỗi test độc lập. Dùng `tmp_path` cho dữ liệu local, không ghi vào `data/` thật.
5. Không đưa secret, email thật hay tên tài khoản Azure thật vào test. Dùng email `@example.com`.
6. Thông báo và chú thích trong test viết bằng tiếng Việt. Tên hàm và biến giữ tiếng Anh.
7. **SQLite dễ dãi hơn SQL Server.** Test `sql` chạy trên SQLite nên có thể qua hết dù câu SQL hỏng trên Azure SQL. Ví dụ `.is_(False)` sinh ra `IS 0`, SQLite nhận nhưng SQL Server báo lỗi cú pháp, gây lỗi 500 ở trang Thông báo. Khi viết truy vấn mới trong `app/backends/azure.py` có so sánh boolean, gợi ý khóa, `LIMIT/OFFSET` hay hàm riêng của một hệ, thêm test dịch câu SQL sang dialect `mssql` (`stmt.compile(dialect=mssql.dialect())`). Xem `test_mark_notifications_read_compiles_for_sql_server` và `test_sql_server_row_locks_are_emitted_for_documents_and_counters` trong `tests/test_azure.py`. Với cột boolean, dùng `col == False` (kèm `# noqa: E712`) thay cho `col.is_(False)`.

## Cách chạy
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-local.txt
python -m pytest -q
```

Nếu lỗi `ModuleNotFoundError`, thường là môi trường chưa cài `requirements-local.txt`. Hãy kiểm tra môi trường trước khi sửa code.

## Trước khi báo "xong"
- Chạy `python -m pytest -q` và báo đúng kết quả, kể cả khi có test lỗi.
- Nếu không chạy được, nói rõ lý do và không được khẳng định test đã pass.
