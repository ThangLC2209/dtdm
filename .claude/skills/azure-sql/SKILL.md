---
name: azure-sql
description: Vận hành và sửa code Azure SQL của Chứng từ số (AzureSQLRepo, đăng nhập bằng managed identity, cấp quyền, nâng cấp lược đồ, khác biệt SQLite và SQL Server). Dùng khi sửa app/backends/azure.py, gặp lỗi kết nối hoặc lỗi cú pháp SQL trên Azure, hoặc cần truy vấn database đang chạy.
---

# Azure SQL

Thiết kế lược đồ: `docs/DATABASE.md`. Thêm cột, bảng, phương thức repository: xem skill `database-change`. Skill này lo phần chạy thật trên Azure.

## Cấu hình đang dùng
- Server `<tiền-tố>-sql`, database `chungtu`, gói **General Purpose Serverless** (Gen5, 1 vCore, tự tạm dừng sau 60 phút không dùng, sao lưu Local).
- **Chỉ xác thực Microsoft Entra** (`--enable-ad-only-auth`), không có tài khoản hay mật khẩu SQL. Người chạy script là admin Entra của server.
- Firewall `AllowAzureServices` (0.0.0.0) cho Container Apps vào; vẫn phải có token Entra hợp lệ.
- Ứng dụng nhận `AZURE_SQL_URL` dạng `mssql+pyodbc:///?odbc_connect=...` với `Authentication=ActiveDirectoryMsi;UID=<clientId của <tiền-tố>-id>`.

## Đăng nhập bằng managed identity (đã sửa, đừng đổi lại)
- ODBC Driver 18 tự lấy token qua IMDS, mà Container Apps **không có IMDS** (dùng `IDENTITY_ENDPOINT`). Hậu quả: `HYT00 Login timeout expired`.
- Cách sửa trong `app/backends/azure.py`: `_use_managed_identity_token(engine)` gắn sự kiện `do_connect`, bỏ `Authentication`/`UID` khỏi chuỗi ODBC (`_strip_msi`), lấy token bằng `azure-identity` cho `https://database.windows.net/.default` rồi truyền qua `attrs_before={1256: _token_struct(token)}`.
- Chỉ chạy với dialect `mssql` và khi chuỗi kết nối có `ActiveDirectoryMsi`; SQLite trong test không bị ảnh hưởng. Test: `test_managed_identity_token_replaces_odbc_msi_login`.
- `_credential()` bỏ `EnvironmentCredential` vì `AZURE_CLIENT_ID` dành cho đăng nhập Entra của người dùng; managed identity chọn bằng `AZURE_MANAGED_IDENTITY_CLIENT_ID`.

## Cấp quyền cho ứng dụng
Script tự chạy bằng `sqlcmd --authentication-method ActiveDirectoryDefault` (mở firewall tạm cho IP máy rồi xóa). Nếu không có `sqlcmd`, chạy trong **Query editor** của database trên portal:
```sql
CREATE USER [<tiền-tố>-id] FROM EXTERNAL PROVIDER;
ALTER ROLE db_datareader ADD MEMBER [<tiền-tố>-id];
ALTER ROLE db_datawriter ADD MEMBER [<tiền-tố>-id];
ALTER ROLE db_ddladmin  ADD MEMBER [<tiền-tố>-id];   -- cần cho create_all và các bước nâng cấp khi khởi động
```
Sau đó khởi động lại revision của web và worker.

## Lược đồ tự nâng cấp khi khởi động
`AzureSQLRepo.__init__` chạy `create_all` rồi `upgrade_check_constraints`, `upgrade_notification_doc_id`, `upgrade_document_columns`, `upgrade_users_columns`. Cột mới phải cho phép `NULL` hoặc có `server_default`. Phát hiện lược đồ JSON cũ (cột `payload`) thì từ chối chạy: dùng `scripts/migrate_sql_schema.py`.

## SQLite dễ dãi hơn SQL Server
Test `sql` chạy trên SQLite nên có thể qua hết dù câu lệnh hỏng trên Azure.
- `col.is_(False)` sinh `IS 0`: SQL Server báo `Incorrect syntax near '0'` (đã gây lỗi 500 ở `/notifications`). Dùng `col == False  # noqa: E712`.
- `with_for_update()` bị SQL Server bỏ qua: khóa dòng dùng `documents_lock_query` / `counter_lock_query` (gợi ý `UPDLOCK, ROWLOCK, HOLDLOCK`).
- Truy vấn mới có boolean, khóa, `LIMIT/OFFSET` hay hàm riêng: thêm test `stmt.compile(dialect=mssql.dialect())` như `test_mark_notifications_read_compiles_for_sql_server`.

## Truy vấn database đang chạy
- Portal: database `chungtu` → **Query editor** → đăng nhập Entra. Thêm IP máy vào firewall nếu bị chặn.
- Database tạm dừng thì truy vấn đầu tiên mất khoảng 1 phút để khởi động lại; trang web lần đầu có thể chậm, không phải lỗi.
- Chỉ đọc khi điều tra. Sửa dữ liệu trực tiếp phải giữ ràng buộc `CHECK` và khóa ngoại, và không bỏ qua nhật ký kiểm toán.
