---
name: database-change
description: Checklist khi thay đổi dữ liệu của Chứng từ số (thêm trường, bảng, phương thức repository, giá trị trạng thái). Dùng khi sửa app/backends/local.py, app/backends/azure.py, docs/DATABASE.md hoặc khi tính năng mới cần lưu thêm thông tin.
---

# Thay đổi dữ liệu

Dự án có **một giao diện repository, nhiều backend**. Routes, workflow và worker chỉ thấy dict, không biết backend nào đang chạy. Mọi thay đổi dữ liệu phải giữ điều đó.

## Nguyên tắc
- Thêm hoặc đổi phương thức repository thì làm cho **cả** `LocalRepo` (`app/backends/local.py`) và `AzureSQLRepo` (`app/backends/azure.py`). `FirestoreRepo` (`gcp.py`) là bản cũ, chỉ sửa khi cần giữ nó chạy.
- Hai backend phải trả về **cùng dạng dict**: chứng từ có `versions` và `approvals` lồng bên trong, thời gian là chuỗi ISO UTC dạng `2026-11-16T03:00:00.000Z` (dùng `to_iso`/`now_iso` trong `app/services.py`).
- Đổi trạng thái chứng từ luôn đi qua `repo.transition(doc_id, change)` để đọc có khóa dòng và ghi cùng nhật ký trong một transaction. Không ghi thẳng vào bảng `documents` từ route.
- Dữ liệu cũ không có trường mới: đọc bằng `doc.get("field", mặc_định)` để chứng từ đã tạo trước đó vẫn hiển thị được.

## Azure SQL: những điểm dễ sai
- `metadata.create_all` **chỉ tạo bảng còn thiếu, không thêm cột** vào bảng đã có. Database đang chạy trên Azure sẽ không tự có cột mới. Cần một trong hai cách:
  - Thêm bước `ALTER TABLE ... ADD <cột> NULL` chạy khi khởi động, chỉ khi cột chưa tồn tại (kiểm tra bằng `inspect(engine).get_columns`), theo cách `upgrade_check_constraints` đang làm.
  - Hoặc viết script trong `scripts/` như `migrate_sql_schema.py` và ghi bước chạy vào `docs/DEPLOY.md`.
- Cột mới nên cho phép `NULL` (hoặc có `server_default`) để không hỏng dữ liệu cũ.
- Chuỗi dùng `Unicode`/`NVARCHAR` để lưu tiếng Việt; thời gian dùng kiểu `DateTime().with_variant(mssql.DATETIME2(3), "mssql")` và chuyển đổi qua `_to_dt`/`_from_dt`.
- Giá trị trạng thái và hành động có ràng buộc `CHECK` sinh từ `wf.STATUS_LABELS`/`wf.ACTION_LABELS`. Thêm giá trị mới thì `upgrade_check_constraints` tự thay ràng buộc trên SQL Server khi khởi động; không cần sửa tay.
- SQLAlchemy bỏ qua `with_for_update()` trên SQL Server: khóa dòng phải dùng `documents_lock_query`/`counter_lock_query`.
- Tiền là `BIGINT` (đồng, không có phần lẻ). Không dùng `Float` cho tiền.

## Local (JSON)
- Toàn bộ dữ liệu nằm trong `data/db.json`, ghi lại cả tệp qua `_save`. Thêm trường chỉ cần ghi vào dict; không cần migration.
- `data/` đã nằm trong `.gitignore`; không commit dữ liệu chạy thử.

## Các nơi phải cập nhật cùng lúc
- [ ] `app/backends/local.py` và `app/backends/azure.py` (bảng, cột, ghép dict trong `_load_documents`/`_user_from_row`).
- [ ] `docs/DATABASE.md`: sơ đồ ERD mermaid và mục quyết định thiết kế.
- [ ] Biểu mẫu và route nhận dữ liệu (kiểm tra đầu vào phía máy chủ, giới hạn độ dài khớp với độ dài cột).
- [ ] Template hiển thị (`detail.html`, danh sách, tệp Excel xuất trong `export_documents` nếu cần).
- [ ] Nếu là trạng thái hoặc hành động mới: làm theo mục "Khi thêm trạng thái hoặc hành động mới" trong `CLAUDE.md`.
- [ ] Bước nâng cấp cho database Azure đang chạy (xem phần trên) và ghi vào `docs/DEPLOY.md`.

## Test
- [ ] Test HTTP trong `tests/test_app.py` tự chạy với cả `local` và `sql` (fixture `app` có tham số), nên một test là kiểm cả hai backend.
- [ ] Test riêng cho SQL trong `tests/test_azure.py` (SQLite có bật khóa ngoại, helper `make_doc`): vòng đọc ghi, ràng buộc `CHECK`/khóa ngoại báo `IntegrityError`, rollback khi `WorkflowError`.
- [ ] Nếu có bước nâng cấp lược đồ: test tạo bảng theo lược đồ cũ rồi chạy nâng cấp và kiểm dữ liệu cũ còn nguyên.
- [ ] `python -m pytest -q` qua toàn bộ trước khi commit.
