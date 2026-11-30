---
name: azure-identity-keyvault
description: Định danh và bí mật của Chứng từ số trên Azure (managed identity <tiền-tố>-id, các vai trò RBAC, Key Vault, tham chiếu secret trong Container Apps, xoay vòng SECRET_KEY và mã khởi tạo). Dùng khi thêm dịch vụ Azure cần quyền, thêm hoặc đổi secret, gặp lỗi 403/AuthorizationFailed, hoặc rà soát bảo mật hạ tầng.
---

# Managed identity và Key Vault

Nguyên tắc: **ứng dụng không giữ mật khẩu hay khóa truy cập nào**. Mọi dịch vụ được truy cập bằng managed identity; bí mật còn lại nằm trong Key Vault và được Container Apps đọc qua tham chiếu.

## Managed identity `<tiền-tố>-id` (user-assigned, gắn cho cả web và worker)
| Vai trò | Phạm vi | Dùng cho |
|---|---|---|
| AcrPull | `<tiền-tố>acr` | Kéo image khi tạo revision |
| Storage Blob Data Contributor | `<tiền-tố>st` | Đọc/ghi tệp, tạo SAS ủy quyền người dùng |
| Storage Blob Data Owner | `<tiền-tố>st` | Chỉ khi bật quét mã độc: đọc index tag |
| Azure Service Bus Data Sender / Receiver | `<tiền-tố>-bus` | Web gửi sự kiện, worker nhận |
| Key Vault Secrets User | `<tiền-tố>-kv` | Đọc secret |
| Người dùng database (`db_datareader`, `db_datawriter`, `db_ddladmin`) | database `chungtu` | Cấp bằng T-SQL, xem skill `azure-sql` |

- Ứng dụng chọn identity bằng `AZURE_MANAGED_IDENTITY_CLIENT_ID`. `_credential()` bỏ `EnvironmentCredential` vì `AZURE_CLIENT_ID`/`AZURE_CLIENT_SECRET` dành cho đăng nhập Entra của người dùng (`AUTH_MODE=entra`).
- Người chạy script được cấp **Key Vault Secrets Officer** và **Storage Blob Data Contributor** để tạo secret và container.
- Vai trò mới có thể mất 1–5 phút mới có hiệu lực; script đợi 30 giây sau khi cấp quyền Storage.
- `Grant-Role` trong script kiểm tra trước khi cấp nên chạy lại script không tạo trùng.

## Key Vault `<tiền-tố>-kv`
- Bật **RBAC** (`--enable-rbac-authorization true`), không dùng access policy. Xóa mềm giữ 30 ngày.
- Secret hiện có:

  | Secret | Biến môi trường | Ghi chú |
  |---|---|---|
  | `secret-key` | `SECRET_KEY` | Ký session; script tạo ngẫu nhiên lần đầu, không ghi đè |
  | `admin-bootstrap-code` | `ADMIN_BOOTSTRAP_CODE` | Chỉ khi `AUTH_MODE=password`; cần để đăng ký email quản trị |
  | `entra-client-secret` | `AZURE_CLIENT_SECRET` | Chỉ khi `AUTH_MODE=entra` |
  | `acs-email-connection-string` | `ACS_EMAIL_CONNECTION_STRING` | Khi bật email, xem skill `azure-email-acs` |

- Container App khai báo secret dạng `tên=keyvaultref:<vaultUri>secrets/<tên>,identityref:<id identity>`, rồi biến môi trường trỏ tới `secretref:<tên>`. Môi trường Container Apps phải là **WorkloadProfiles**: chế độ Express báo `ExpressKeyVaultSecretsNotSupported`.

## Thêm secret mới
1. `az keyvault secret set --vault-name <tiền-tố>-kv --name <tên> --value $giaTri -o none`. Đọc giá trị từ biến, không gõ thẳng lên dòng lệnh khi đang chia sẻ màn hình.
2. `az containerapp secret set` cho **cả web và worker**, rồi `az containerapp update --set-env-vars <BIẾN>=secretref:<tên>`.
3. Thêm cùng bước đó vào `deploy/azure-deploy.ps1` để lần triển khai sau không mất.

## Xoay vòng
- Đặt giá trị mới bằng `az keyvault secret set` (tạo phiên bản mới). Tham chiếu không ghi phiên bản nên Container Apps tự lấy bản mới trong khoảng 30 phút; muốn ngay thì khởi động lại revision: `az containerapp revision restart -n <app> -g rg-chungtu --revision <tên revision>`.
- Đổi `secret-key` làm **mọi người bị đăng xuất** (session cũ hết hợp lệ). Làm ngoài giờ demo.
- Đổi `admin-bootstrap-code` sau khi đã tạo xong quản trị viên để mã cũ lộ ra cũng vô dụng.

## Không được
- In giá trị secret ra màn hình, log, commit hay ảnh chụp báo cáo. Khi cần xem, chỉ người có quyền chạy `az keyvault secret show ... --query value -o tsv` trên máy mình.
- Dùng chuỗi kết nối Storage/Service Bus: cả hai đã tắt xác thực bằng khóa (`--allow-shared-key-access false`, `--disable-local-auth true`).
- Cấp vai trò Owner/Contributor cấp subscription cho identity của ứng dụng; chỉ cấp vai trò dữ liệu trên đúng tài nguyên.
