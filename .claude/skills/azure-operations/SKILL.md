---
name: azure-operations
description: Vận hành Chứng từ số đang chạy trên Azure Container Apps (xem log qua Log Analytics, cập nhật nhanh image, khởi động lại, quay lại phiên bản cũ, theo dõi chi phí credit, tắt và dựng lại). Dùng khi ứng dụng trên Azure lỗi 500, cần đưa code mới lên mà không chạy lại cả script, hoặc cần kiểm soát chi phí.
---

# Vận hành trên Azure

Tên tài nguyên theo tiền tố `<tiền-tố>` của lần triển khai (ví dụ `chungtu25445`), nhóm `rg-chungtu`. Trên Windows, nếu `az` không chạy thì nạp lại PATH:
`$env:Path = [Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [Environment]::GetEnvironmentVariable("Path","User")`

## Xem log
- Cách nhanh: `az containerapp logs show -n <tiền-tố>-web -g rg-chungtu --tail 200 --format text`.
- Lệnh trên có thể hỏng với `UnicodeEncodeError ... cp1258` khi log có tiếng Việt. Khi đó truy vấn **Log Analytics** qua `az rest`:
  1. Lấy workspace: `az containerapp env show -n <tiền-tố>-env -g rg-chungtu --query properties.appLogsConfiguration.logAnalyticsConfiguration.customerId -o tsv`
  2. Ghi tệp `q.json`:
     ```json
     {"query": "ContainerAppConsoleLogs_CL | where ContainerAppName_s == '<tiền-tố>-web' | where TimeGenerated > ago(1h) | where Log_s !has 'healthz' | project TimeGenerated, Log_s | order by TimeGenerated desc | take 200"}
     ```
  3. `az rest --method post --url "https://api.loganalytics.io/v1/workspaces/<customerId>/query" --resource "https://api.loganalytics.io" --body "@q.json" --output-file la.json`
- Ứng dụng ghi log JSON (`severity`, `message`, ...). Tìm `Traceback`, `ERROR`, hoặc thông điệp tiếng Việt như `Không phát được sự kiện`. Log có độ trễ 1–3 phút.

## Đưa code mới lên (không chạy lại cả script)
Dùng khi chỉ đổi code, template, CSS; biến môi trường và secret được giữ nguyên. Cần Docker Desktop (Azure for Students chặn `az acr build`).
```powershell
$img = "<tiền-tố>acr.azurecr.io/chungtu:" + (Get-Date -Format yyyyMMddHHmmss)
az acr login --name <tiền-tố>acr
docker build --platform linux/amd64 -t $img .
docker push $img
foreach ($app in "<tiền-tố>-web","<tiền-tố>-worker") { az containerapp update -n $app -g rg-chungtu --image $img -o none }
```
- [ ] Chạy `python -m pytest -q` và commit trước khi build, để image khớp một commit.
- [ ] Kiểm tra revision mới `Running` và nhận 100% lưu lượng: `az containerapp revision list -n <tiền-tố>-web -g rg-chungtu --query "[?properties.active].{n:name, s:properties.runningState, t:properties.trafficWeight}" -o tsv`. Revision cũ còn `Deprovisioning` vài chục giây; kiểm tra quá sớm sẽ thấy nội dung cũ.
- [ ] `/healthz` trả 200, rồi thử đúng chức năng vừa sửa. Trình duyệt người dùng có thể giữ CSS cũ: nhắc Ctrl+F5.
- Đổi cấu hình hạ tầng (secret, vai trò, biến mới) thì chạy lại `deploy/azure-deploy.ps1` hoặc làm theo skill tương ứng.

## Khởi động lại và quay lại bản cũ
- Khởi động lại (ví dụ sau khi cấp quyền SQL hoặc đổi secret): `az containerapp revision restart -n <app> -g rg-chungtu --revision <tên revision>`.
- Quay lại bản trước: xem tag bằng `az acr repository show-tags -n <tiền-tố>acr --repository chungtu --orderby time_desc -o tsv`, rồi `az containerapp update --image <tag cũ>` cho cả web và worker. Lược đồ database chỉ thêm cột, nên bản cũ vẫn chạy được trên database mới.

## Chi phí (Azure for Students)
| Tài nguyên | Tốn tiền khi |
|---|---|
| Container Apps: web (1–3 bản) và worker (1 bản) | Luôn chạy, tính theo giờ: khoản lớn nhất |
| Container Registry Basic | Tính theo ngày |
| Azure SQL Serverless | Chỉ khi đang chạy; tự tạm dừng sau 60 phút không dùng |
| Service Bus Basic, Blob, Key Vault, ACS | Rất nhỏ ở mức demo |

- Xem số dư credit: trang Azure for Students, hoặc portal → **Quản lý chi phí** của subscription.
- Không demo trong nhiều ngày: xóa cả nhóm (`az group delete -n rg-chungtu --yes`) và chạy lại script khi cần. **Mất toàn bộ dữ liệu** (tài khoản, chứng từ, tệp) và ACS. Key Vault vào trạng thái xóa mềm 30 ngày nên tên `<tiền-tố>-kv` chưa dùng lại ngay được: lần sau dùng tiền tố khác hoặc `az keyvault purge`.
- Giữ dữ liệu nhưng giảm chi phí: `az containerapp update -n <tiền-tố>-web -g rg-chungtu --min-replicas 0` (lần mở đầu chậm vài giây). Worker cần chạy để nhận sự kiện, đừng hạ xuống 0.

## Bằng chứng cho báo cáo
- Portal → `rg-chungtu`: danh sách tài nguyên. **Trình xem tài nguyên** (Resource visualizer) vẽ sơ đồ liên kết.
- Ảnh ứng dụng có địa chỉ `...azurecontainerapps.io`. Che email tài khoản trên thanh địa chỉ nếu nộp cho người ngoài nhóm.
