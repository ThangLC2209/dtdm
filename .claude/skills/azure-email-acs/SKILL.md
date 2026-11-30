---
name: azure-email-acs
description: Gửi email của Chứng từ số qua Azure Communication Services (tạo ACS và tên miền email, chuỗi kết nối trong Key Vault, MAIL_BACKEND=acs, PUBLIC_BASE_URL, quên mật khẩu). Dùng khi bật hoặc sửa email trên Azure, sửa app/mailer.py, hoặc email không đến.
---

# Email qua Azure Communication Services

## Ứng dụng dùng email ở đâu
- Thông báo chứng từ (worker gửi cho thông báo mới, bỏ qua người tắt email ở `/account`).
- Quên mật khẩu (`/forgot-password`): chỉ hiện khi `AUTH_MODE=password` **và** có mailer. Liên kết dựng từ `PUBLIC_BASE_URL`, không từ header `Host`.
- `app/mailer.py`: `MAIL_BACKEND` là `none`, `console` (chỉ local) hoặc `acs`. `config.validate_config` chặn khởi động trên cloud khi thiếu `MAIL_SENDER`, thiếu chuỗi kết nối/endpoint, hoặc `PUBLIC_BASE_URL` không bắt đầu bằng `https://`.

## Tạo ACS (script triển khai chưa tự làm)
```powershell
az extension add -n communication
az communication email create -n <tiền-tố>-email -g rg-chungtu --location global --data-location asiapacific
az communication email domain create --domain-name AzureManagedDomain --email-service-name <tiền-tố>-email `
  -g rg-chungtu --location global --domain-management AzureManaged --query "{id:id, from:mailFromSenderDomain}" -o tsv
az communication create -n <tiền-tố>-acs -g rg-chungtu --location global --data-location asiapacific --linked-domains <id domain>
```
- Location `global` được phép với Azure for Students (policy vùng chỉ chặn vùng cụ thể).
- Người gửi: `DoNotReply@<mailFromSenderDomain>` (dạng `...azurecomm.net`).

## Gắn vào ứng dụng
1. Đưa chuỗi kết nối thẳng vào Key Vault, **không in ra màn hình hay log**:
   ```powershell
   $cs = az communication list-key -n <tiền-tố>-acs -g rg-chungtu --query primaryConnectionString -o tsv
   az keyvault secret set --vault-name <tiền-tố>-kv --name acs-email-connection-string --value $cs -o none; Remove-Variable cs
   ```
2. Cách nhanh nhất là chạy lại `deploy/azure-deploy.ps1` với `-MailSender` và `-AcsEmailConnectionString`. Hoặc gắn tay cho **cả web và worker**:
   - `az containerapp secret set ... --secrets "acs-email-connection-string=keyvaultref:<vaultUri>secrets/acs-email-connection-string,identityref:<id của <tiền-tố>-id>"`
   - `az containerapp update ... --set-env-vars MAIL_BACKEND=acs MAIL_SENDER=<người gửi> PUBLIC_BASE_URL=https://<fqdn web> ACS_EMAIL_CONNECTION_STRING=secretref:acs-email-connection-string`
3. Lấy id identity bằng `az identity list -g rg-chungtu --query "[].id" -o tsv`. Không dùng `keys(...)` trong `--query`: `az.cmd` làm hỏng dấu ngoặc.

## Kiểm tra
- [ ] Trang đăng nhập có "Quên mật khẩu?" (nằm dưới ô mật khẩu).
- [ ] Gửi yêu cầu cho email admin thật; thư `[Chứng từ số] Đặt lại mật khẩu` đến trong 1–5 phút. **Xem cả Spam**: tên miền `azurecomm.net` hay bị lọc.
- [ ] Liên kết trong thư bắt đầu bằng `PUBLIC_BASE_URL`, mở được, chỉ dùng một lần.
- [ ] Email thông báo: tạo người nhận có hộp thư thật (tài khoản `@test.local` không nhận được thư).
- [ ] Trang phản hồi luôn giống nhau dù email có tồn tại hay không; đó là cố ý, không phải dấu hiệu đã gửi.

## Lưu ý
- Tên miền do Azure cấp có giới hạn số thư mỗi giờ/ngày, đủ cho demo. Dùng thật cần tên miền riêng đã xác minh.
- Mỗi IP và mỗi email chỉ được yêu cầu đặt lại vài lần mỗi giờ (`throttle.py`).
- Xóa nhóm tài nguyên là mất ACS. Chạy lại script mà không làm lại bước trên thì email tắt và mất chức năng quên mật khẩu.
- Test không gọi ACS: thay `svc.mailer` bằng `FakeMailer`.
