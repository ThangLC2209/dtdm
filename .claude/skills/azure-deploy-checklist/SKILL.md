---
name: azure-deploy-checklist
description: Checklist triển khai Chứng từ số lên Azure bằng deploy/azure-deploy.ps1 và kiểm tra sau triển khai. Dùng khi chuẩn bị, chạy, hoặc xác minh một lần triển khai Azure.
---

# Checklist triển khai Azure

Nguồn chi tiết: `docs/DEPLOY.md` và `deploy/azure-deploy.ps1`. Skill này chỉ liệt kê các bước kiểm tra.

## A. Trước khi chạy
- [ ] Có quyền **Owner** trên subscription đích. Kiểm tra bằng `az account show`.
- [ ] Đã `az login` và đúng subscription (`az account list -o table`).
- [ ] Đã cài Azure CLI. Nên cài `sqlcmd` để script tự cấp quyền SQL.
- [ ] Chọn `-Prefix` (chữ thường và số, 3–12 ký tự) nếu muốn tên cố định.
- [ ] Xác định `-AdminEmails` là email tổ chức thật của quản trị viên.
- [ ] Chọn `-AuthMode`: `password` (mặc định) hoặc `entra`. Nếu dùng `entra`, chuẩn bị Client ID và Client Secret.
- [ ] Chạy trên nhánh đã được duyệt. Không chạy từ nhánh có thay đổi chưa commit.

### Azure for Students và Windows PowerShell 5.1
- [ ] Policy chỉ cho tạo tài nguyên ở `koreacentral`, `japanwest`, `japaneast`, `eastasia`, `indiasouthcentral`. Truyền `-Location eastasia`; vùng khác báo `RequestDisallowedByAzure`.
- [ ] ACR Tasks bị chặn (`TasksOperationsNotAllowed`), nên `az acr build` không dùng được. Bật Docker Desktop và thêm `-LocalBuild`.
- [ ] Mở cửa sổ PowerShell mới sau khi cài Azure CLI. Hoặc nạp lại PATH: `$env:Path = [Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [Environment]::GetEnvironmentVariable("Path","User")`.
- [ ] Script phải lưu UTF-8 **có BOM**, nếu không PowerShell 5.1 đọc sai tiếng Việt.
- [ ] `az` trên Windows là `az.cmd`. Đối số có dấu ngoặc tròn (ví dụ `--query "length(@)"`, `keys(...)`) bị cmd.exe hiểu sai, nên dùng dạng `[].id`.
- [ ] Tên Service Bus không được kết thúc bằng `-sb` (script dùng `-bus`). Môi trường Container Apps phải là `WorkloadProfiles`, vì chế độ Express không đọc được secret Key Vault.

## B. Khi chạy script
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\deploy\azure-deploy.ps1 -SubscriptionId <id> -ResourceGroup rg-chungtu -AdminEmails "<email>"
```
- [ ] Script chạy khoảng 15–25 phút. Đọc kỹ cảnh báo nếu có.
- [ ] Ghi lại địa chỉ `https://<tiền-tố>-web...azurecontainerapps.io` script in ra.
- [ ] Nếu script in T-SQL để cấp quyền database, chạy đoạn đó trong Query editor, rồi restart Container App.

## C. Sau khi chạy
- [ ] Mở `https://<địa-chỉ>/healthz`. Phải trả về trạng thái sống.
- [ ] Lấy mã từ Key Vault (secret `admin-bootstrap-code`), rồi đăng ký bằng email trong `-AdminEmails` tại `/register` kèm mã đó. Không có mã thì không tạo được quản trị viên.
- [ ] Đăng nhập thử bằng tài khoản quản trị, kiểm tra trang Người dùng.
- [ ] Nộp một chứng từ thử với tệp PDF nhỏ, kiểm tra xuất hiện trong danh sách.
- [ ] Duyệt chứng từ thử qua cấp 1 (và cấp 2 nếu số tiền vượt hạn mức).
- [ ] Kiểm tra worker: thông báo phải xuất hiện sau khi duyệt. Nếu không, xem log của `<tiền-tố>-worker`.
- [ ] Kiểm tra Blob `documents` không công khai (truy cập URL trực tiếp phải bị từ chối).
- [ ] Nếu bật email (`-MailSender`, `-AcsEmailConnectionString`): nộp chứng từ thử và xác nhận trưởng bộ phận nhận email; thử "Quên mật khẩu?" và mở liên kết nhận được (kiểm tra liên kết trỏ đúng `PUBLIC_BASE_URL`). Không bật email thì nút "Quên mật khẩu?" không xuất hiện.
- [ ] Ghi lại giá trị `LEVEL2_THRESHOLD` và cấu hình đã dùng.

## C2. Skill theo từng dịch vụ
Chi tiết vận hành và xử lý lỗi nằm ở các skill riêng:
- `azure-sql`: đăng nhập managed identity, cấp quyền SQL, nâng cấp lược đồ, khác biệt SQLite và SQL Server.
- `azure-blob-storage`: container riêng tư, SAS tải xuống, quét mã độc Defender.
- `azure-service-bus-worker`: queue, worker, dead-letter, thông báo không đến.
- `azure-email-acs`: tạo ACS và bật email (script chưa tự làm bước này).
- `azure-identity-keyvault`: vai trò RBAC, secret trong Key Vault, xoay vòng.
- `azure-operations`: xem log khi lỗi 500, đưa code mới lên nhanh, quay lại bản cũ, chi phí.

## D. Bảo mật
- [ ] `SECRET_KEY` nằm trong Key Vault, không nằm trong mã nguồn hay log.
- [ ] Chuỗi kết nối ACS (`acs-email-connection-string`) nằm trong Key Vault, không nằm trong mã nguồn hay log.
- [ ] Không commit secret. Kiểm tra `git status` trước khi push.
- [ ] Nếu dùng `entra`, Redirect URI phải khớp `https://<host>/auth/callback`.
- [ ] Xóa dữ liệu thử sau khi kiểm tra xong, nếu không cần giữ.

## E. Báo cáo
Khi báo cáo kết quả, nêu rõ:
- Bước nào đã kiểm tra thật trên Azure.
- Bước nào chưa kiểm tra được và lý do (ví dụ thiếu quyền, thiếu tenant).
- Không được khẳng định "triển khai thành công" nếu chưa mở được `/healthz`.
