# Thiết kế cơ sở dữ liệu (Azure SQL)

Tài liệu này mô tả lược đồ quan hệ mà backend Azure (`app/backends/azure.py`) dùng. Backend `local` (JSON) và `gcp` (Firestore) không dùng lược đồ này.

## Sơ đồ quan hệ

```mermaid
erDiagram
    departments ||--o{ users : "thuộc"
    departments ||--o{ documents : "của"
    users ||--o{ documents : "nộp"
    users ||--o{ users : "duyệt tài khoản"
    documents ||--|{ document_versions : "có"
    users ||--o{ document_versions : "tải lên"
    documents ||--o{ approvals : "được xử lý"
    users ||--o{ approvals : "xử lý"
    documents ||--o{ audit_log : "ghi nhật ký"
    users ||--o{ audit_log : "thực hiện"
    documents ||--o{ notifications : "liên quan"
    users ||--o{ notifications : "nhận"
    users ||--o{ password_resets : "yêu cầu đặt lại mật khẩu"

    departments {
        nvarchar name PK
    }
    users {
        nvarchar email PK
        nvarchar name
        varchar role "employee | manager | accountant | admin"
        nvarchar department FK
        varchar status "NULL | pending | active | rejected"
        varchar password_hash "NULL nếu dùng Entra/demo"
        varchar oid UK "Object ID Entra, NULL nếu chưa đăng nhập Entra"
        bit email_notifications "NULL hoặc 1: nhận email; 0: đã tắt"
        datetime2 registered_at
        nvarchar approved_by FK
        datetime2 approved_at
    }
    documents {
        varchar id PK
        varchar code UK "CT-năm-số"
        nvarchar title
        varchar type
        bigint amount "tổng thanh toán, đồng"
        nvarchar description
        nvarchar department FK
        nvarchar submitter_email FK
        varchar status
        datetime2 created_at
        datetime2 updated_at
        date doc_date "ngày chứng từ"
        nvarchar partner_name
        varchar partner_tax_code "MST"
        varchar invoice_symbol
        varchar invoice_number
        bigint amount_before_tax
        int vat_rate "NULL: không áp dụng"
        bigint vat_amount
    }
    document_versions {
        varchar doc_id PK,FK
        int version PK
        nvarchar object_name
        nvarchar filename
        varchar content_type
        bigint size
        char sha256
        datetime2 uploaded_at
        nvarchar uploaded_by FK
    }
    approvals {
        int id PK
        varchar doc_id FK
        int level "1 hoặc 2"
        varchar decision "approve | reject"
        nvarchar by_email FK
        datetime2 at
        nvarchar comment
    }
    audit_log {
        varchar id PK
        varchar doc_id FK
        datetime2 at
        nvarchar actor_email FK
        nvarchar actor_name "ảnh chụp lúc thao tác"
        varchar actor_role "ảnh chụp lúc thao tác"
        varchar action
        varchar from_status
        varchar to_status
        nvarchar comment
    }
    notifications {
        nvarchar id PK "id sự kiện + người nhận"
        nvarchar recipient FK
        varchar doc_id FK "trống nếu thông báo không gắn chứng từ"
        nvarchar message
        datetime2 at
        bit is_read
    }
    password_resets {
        char token_hash PK "SHA-256 của token, không lưu token"
        nvarchar email FK
        datetime2 expires_at
        datetime2 used_at "NULL nếu chưa dùng"
    }
    throttle_hits {
        int id PK
        char bucket "SHA-256 của tên bộ đếm và khóa"
        float at "epoch giây"
    }
    counters {
        varchar name PK
        int value
    }
```

## Các quyết định thiết kế

- **Chuẩn hóa dạng 3NF.** Tên người nộp (`submitter_name`), tên người duyệt (`by_name`) và số chứng từ trong nhật ký, thông báo được lấy bằng phép nối với `users` và `documents`, không lưu lặp lại.
- **Ngoại lệ có chủ đích:** `audit_log.actor_name` và `audit_log.actor_role` lưu giá trị *tại thời điểm thao tác*. Nhật ký kiểm toán phải giữ đúng lịch sử, kể cả khi người dùng đổi tên hoặc đổi vai trò sau này.
- **Phiên bản tệp và lượt duyệt là bảng con** (`document_versions`, `approvals`) thay vì mảng JSON. Nhờ đó có thể truy vấn, ví dụ "ai đã duyệt bao nhiêu chứng từ trong tháng".
- **Ràng buộc CHECK** cho `role`, `status`, `type`, `decision`, `action`, `level`, `amount >= 0`, để dữ liệu sai bị chặn ngay ở tầng cơ sở dữ liệu. Ràng buộc `ck_documents_status` và `ck_audit_action` được sinh từ `STATUS_LABELS` và `ACTION_LABELS` trong `app/workflow.py`. Khi code thêm giá trị mới (ví dụ trạng thái `WITHDRAWN`, `CANCELLED` và hành động `withdraw`, `cancel`, `preview`, `download`), ứng dụng tự thay hai ràng buộc này lúc khởi động trên SQL Server (`upgrade_check_constraints` trong `app/backends/azure.py`), nên database đã triển khai không cần sửa tay.
- **Không có ON DELETE CASCADE.** Ứng dụng không xóa chứng từ, và SQL Server không cho nhiều đường cascade tới cùng một bảng.
- **`users.oid`** là Object ID (GUID) của tài khoản Microsoft Entra, định danh bất biến dùng để nhận diện người dùng khi `AUTH_MODE=entra`; email chỉ còn là khóa hồ sơ. Chỉ mục duy nhất `ux_users_oid` bảo đảm mỗi `oid` gắn với một hồ sơ; trên SQL Server chỉ mục lọc `WHERE oid IS NOT NULL` vì SQL Server coi các NULL là trùng nhau. Khi khởi động, `upgrade_users_oid` thêm cột và chỉ mục vào database cũ (chạy lại không đổi gì).
- **`users.email_notifications`** lưu lựa chọn nhận email thông báo của từng người; NULL (chưa chọn) được hiểu là vẫn nhận. Chỉ ảnh hưởng email, thông báo trong ứng dụng (`notifications`) luôn được ghi. `upgrade_users_columns` thêm cột này cùng `oid` vào database cũ khi khởi động.
- **`throttle_hits`** là bộ đếm chống dò mật khẩu dùng chung giữa mọi replica: mỗi lần thử sai là một dòng, `bucket` là SHA-256 của `<tên bộ đếm>:<email hoặc IP>` nên bảng không chứa email hay IP. Hàng hết hạn bị xóa mỗi lần ghi cùng bucket; thỉnh thoảng (1%) cả hàng cũ hơn 24 giờ bị dọn. Bảng do `create_all` tự tạo, database cũ không cần sửa tay.
- **Hành động `preview`** trong `audit_log` ghi lượt xem trước tệp: `from_status` và `to_status` đều bằng trạng thái hiện tại (chứng từ không đổi), `comment` là "Phiên bản N: tên tệp". Ghi bằng `add_audit`, không qua `transition`, nên không khóa dòng chứng từ.
- **Hành động `download`** ghi mỗi lượt tải tệp xuống (cùng dạng với `preview`, nhưng không gộp lượt trùng vì tải xuống là thao tác chủ ý). Trang Nhật ký lọc theo loại thao tác ngay trong truy vấn (`list_audit(actions=...)`), nên lượt xem và tải không đẩy thao tác xử lý ra khỏi 200 dòng gần nhất.
- **Nâng cấp tự động:** `notifications.doc_id` cho phép để trống (thông báo "nhân viên mới đăng ký" gửi admin không có chứng từ). Khi khởi động, `upgrade_notification_doc_id` nới cột NOT NULL cũ trên SQL Server/MySQL, chạy lại không đổi gì; không cần chạy migration thủ công.
- **Thông tin kế toán trên chứng từ** (theo Luật Kế toán 2015 Điều 16 và Nghị định 123/2020 về hóa đơn): `doc_date`, `partner_name`, `partner_tax_code`, `invoice_symbol`, `invoice_number`, `amount_before_tax`, `vat_rate`, `vat_amount`. Kiểm tra đầu vào nằm ở `app/accounting.py`. `amount` vẫn là tổng thanh toán (trước thuế + thuế) vì hạn mức duyệt cấp 2 tính trên số này; số tiền bằng chữ sinh khi hiển thị, không lưu. Các cột cho phép NULL nên chứng từ tạo trước đó vẫn đọc được; repository chỉ trả về khóa có giá trị, giống backend JSON. Khi khởi động, `upgrade_document_columns` thêm các cột còn thiếu (`ALTER TABLE ... ADD ... NULL`) trên Azure SQL, MySQL và SQLite, chạy lại không đổi gì.
- **Chống trùng hóa đơn:** chỉ mục `ix_documents_invoice (partner_tax_code, invoice_number)`. Ứng dụng từ chối nộp hóa đơn trùng mã số thuế, ký hiệu và số với một chứng từ chưa hủy. Không dùng ràng buộc UNIQUE vì chứng từ đã hủy được phép nộp lại cùng hóa đơn; hai yêu cầu đồng thời cùng một hóa đơn vẫn có thể lọt qua (rất hiếm, kế toán phát hiện khi đối chiếu).
- **Chỉ mục** cho các cột hay lọc: `documents(status)`, `documents(department)`, `documents(submitter_email)`, `documents(created_at)`, `audit_log(doc_id, at)`, `notifications(recipient, at)`.
- **Kiểu dữ liệu:** chuỗi tiếng Việt dùng `NVARCHAR` để không mất dấu. Thời gian lưu `DATETIME2(3)` theo UTC. Ứng dụng vẫn nhận và trả về chuỗi ISO như `2026-11-16T03:00:00.000Z`.
- **`password_resets`** lưu liên kết đặt lại mật khẩu dưới dạng băm SHA-256: lộ bảng này cũng không dùng được liên kết. Mỗi tài khoản chỉ có một dòng còn hiệu lực (yêu cầu mới xóa dòng cũ). Dùng token là một câu `UPDATE ... WHERE used_at IS NULL AND expires_at > now` nên hai yêu cầu cùng lúc chỉ một yêu cầu thành công. Bảng được `create_all` tự tạo khi khởi động, database đã triển khai không cần sửa tay.
- **`counters`** sinh số chứng từ tăng dần theo năm, khóa dòng trong transaction để hai người nộp cùng lúc không trùng số.

Kết quả quét mã độc không nằm trong database: Defender for Storage ghi vào index tag của blob, ứng dụng đọc trực tiếp từ Blob mỗi lần xem hoặc tải (xem `docs/DEPLOY.md`).

## Chuyển từ lược đồ cũ

Phiên bản trước lưu mỗi bản ghi thành một chuỗi JSON trong cột `payload`. Khi khởi động, ứng dụng phát hiện lược đồ cũ và **từ chối chạy** kèm hướng dẫn, để không ghi lẫn hai kiểu dữ liệu.

Để chuyển dữ liệu:

```powershell
$env:AZURE_SQL_URL = "<SQLAlchemy URL tới Azure SQL>"
python scripts/migrate_sql_schema.py
```

Script đổi tên các bảng cũ thành `legacy_users`, `legacy_documents`, `legacy_audit_log`, `legacy_notifications`, tạo lược đồ mới và chép dữ liệu sang trong một transaction. Nếu có lỗi, toàn bộ được hoàn tác. Bảng `legacy_*` được giữ lại để đối chiếu, chỉ xóa thủ công sau khi đã kiểm tra.

Nên sao lưu database trước khi chạy (Azure Portal > SQL database > Export, hoặc dùng bản point-in-time restore).
