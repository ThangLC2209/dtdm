# Hướng dẫn triển khai Chứng từ số lên Azure

Tài liệu này hướng dẫn triển khai ứng dụng lên Microsoft Azure bằng script `deploy/azure-deploy.ps1`.

> Script nằm trên nhánh **`feature/azure-deployment`** (đã gồm cả đăng nhập bằng mật khẩu). Nhánh này chưa được gộp vào `Chungtu_Azure`.

## Kiến trúc sau khi triển khai

| Thành phần | Dịch vụ Azure | Ghi chú |
| --- | --- | --- |
| Ứng dụng web | Container Apps (`<tiền-tố>-web`) | HTTPS công khai, 1–3 bản chạy |
| Worker thông báo | Container Apps (`<tiền-tố>-worker`) | Không mở cổng, nhận sự kiện từ Service Bus |
| Cơ sở dữ liệu | Azure SQL (serverless) | Tự tạm dừng sau 60 phút không dùng; chỉ xác thực Microsoft Entra |
| Tệp chứng từ | Blob Storage, container `documents` | Riêng tư, tắt shared key, giữ bản xóa 30 ngày, bật versioning |
| Hàng đợi sự kiện | Service Bus (Basic), queue `chungtu-events` | Chỉ dùng managed identity |
| Bí mật | Key Vault | `SECRET_KEY` sinh ngẫu nhiên |
| Image | Azure Container Registry | Build trên Azure, không cần Docker ở máy |
| Danh tính | Managed identity | Web và worker dùng chung, không có mật khẩu trong cấu hình |

## Bước 1: Chuẩn bị (làm một lần)

1. Có tài khoản Azure với subscription. Bản dùng thử miễn phí cũng được. Bạn cần quyền **Owner** trên subscription.
2. Cài Azure CLI:

   ```powershell
   winget install Microsoft.AzureCLI
   ```

3. Nên cài thêm `sqlcmd`, để script tự cấp quyền SQL và bạn bỏ qua được Bước 5:

   ```powershell
   winget install sqlcmd
   ```

4. Cài xong, đóng và mở lại PowerShell để nhận lệnh mới.

## Bước 2: Lấy code nhánh triển khai

Tải file zip của nhánh `feature/azure-deployment` trên GitHub, hoặc dùng git:

```powershell
git clone -b feature/azure-deployment https://github.com/ThangLC2209/dtdm.git
cd dtdm
```

## Bước 3: Đăng nhập Azure và lấy Subscription ID

```powershell
az login
az account list -o table
```

Ghi lại giá trị ở cột `SubscriptionId`.

## Bước 4: Chạy script triển khai

Windows mặc định chặn chạy script, nên cần mở khóa cho cửa sổ PowerShell hiện tại:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

Chạy script (thay giá trị trong `< >`):

```powershell
.\deploy\azure-deploy.ps1 -SubscriptionId <SubscriptionId> -ResourceGroup rg-chungtu -AdminEmails "email-quan-tri@congty.vn"
```

Script chạy khoảng 15–25 phút. Khi xong, nó in ra địa chỉ ứng dụng dạng `https://<tiền-tố>-web.<vùng>.azurecontainerapps.io`.

### Tham số của script

| Tham số | Bắt buộc | Mặc định | Ý nghĩa |
| --- | --- | --- | --- |
| `-SubscriptionId` | Có | | Subscription Azure |
| `-ResourceGroup` | Có | | Tên Resource Group sẽ tạo hoặc dùng lại |
| `-AdminEmails` | Có | | Email quản trị viên đầu tiên, nhiều email cách nhau bằng dấu phẩy |
| `-Location` | Không | `southeastasia` | Vùng Azure |
| `-Prefix` | Không | Tự sinh | Tiền tố tên tài nguyên, chỉ chữ thường và số, 3–12 ký tự |
| `-AuthMode` | Không | `password` | `password` (email + mật khẩu) hoặc `entra` (Microsoft Entra ID) |
| `-EntraClientId` | Khi dùng `entra` | | Application (client) ID của App registration |
| `-EntraClientSecret` | Khi dùng `entra` | | Client secret, nhập dạng SecureString |
| `-MailSender` | Khi bật email | | Địa chỉ gửi đã xác minh trong ACS, ví dụ `DoNotReply@<guid>.azurecomm.net` |
| `-AcsEmailConnectionString` | Khi bật email | | Chuỗi kết nối ACS, nhập dạng SecureString; script lưu vào Key Vault |
| `-PublicBaseUrl` | Không | Suy ra từ environment | Địa chỉ công khai dùng trong liên kết email; chỉ cần khi dùng tên miền riêng |
| `-MalwareScan` | Không | Tắt | Bật Defender for Storage và chặn xem/tải tệp chưa quét sạch (xem mục "Quét virus tệp tải lên") |
| `-LocalBuild` | Không | Tắt | Build image bằng Docker Desktop trên máy rồi đẩy lên ACR, thay cho `az acr build` |

**Azure for Students:** subscription này có policy "Allowed resource deployment regions" chỉ cho một số vùng (ví dụ `eastasia`, `japaneast`, `koreacentral`), nên `southeastasia` mặc định bị chặn. Xem danh sách bằng `az policy assignment list --query "[].parameters"` rồi truyền `-Location eastasia`. Subscription này cũng chặn ACR Tasks (lỗi `TasksOperationsNotAllowed` ở bước build), nên chạy Docker Desktop và thêm `-LocalBuild`.

## Bước 5: Cấp quyền SQL cho managed identity

Bước này chỉ cần khi script in ra dòng **"BƯỚC BẮT BUỘC CÒN LẠI"**, tức là máy chưa có `sqlcmd`.

1. Vào Azure Portal, mở SQL database **`chungtu`**, chọn **Query editor**.
2. Đăng nhập bằng tài khoản Microsoft đã dùng để chạy script.
3. Dán đoạn T-SQL mà script in ra, rồi bấm **Run**. Đoạn đó có dạng:

   ```sql
   CREATE USER [<tiền-tố>-id] FROM EXTERNAL PROVIDER;
   ALTER ROLE db_datareader ADD MEMBER [<tiền-tố>-id];
   ALTER ROLE db_datawriter ADD MEMBER [<tiền-tố>-id];
   ALTER ROLE db_ddladmin ADD MEMBER [<tiền-tố>-id];
   ```

4. Chạy lại lệnh ở Bước 4 để ứng dụng khởi động lại với quyền mới.

## Bước 6: Tạo tài khoản quản trị

1. Lấy mã khởi tạo quản trị từ Key Vault (script đã tạo sẵn và giao cho ứng dụng; chỉ người có quyền đọc Key Vault xem được):

   ```powershell
   az keyvault secret show --vault-name <tiền-tố>-kv --name admin-bootstrap-code --query value -o tsv
   ```

2. Mở `https://<địa-chỉ>/register`, đăng ký bằng đúng email đã truyền vào `-AdminEmails` và dán mã vào ô **Mã khởi tạo quản trị**. Tài khoản này được kích hoạt với quyền quản trị.

> Không có mã thì không ai nhận được quyền quản trị, kể cả khi biết hoặc đăng ký trước bằng email quản trị. Đừng chia sẻ mã này; nó chỉ cần dùng một lần cho tài khoản quản trị đầu tiên.

Sau đó:
- Nhân viên tự đăng ký tại `/register`. Tài khoản ở trạng thái **Chờ duyệt**.
- Quản trị viên vào trang **Người dùng**, chọn vai trò và bộ phận, rồi bấm **Duyệt**.
- Nhân viên đăng nhập tại `/login` bằng email và mật khẩu đã đăng ký.

## Bước 7: Kiểm tra

- Mở `https://<địa-chỉ>/healthz`. Nếu thấy `{"status": "ok"}` là ứng dụng đang chạy.
- Xem log ứng dụng web:

  ```powershell
  az containerapp logs show --name <tiền-tố>-web --resource-group rg-chungtu --follow
  ```

- Xem log worker (kiểm tra thông báo có được tạo không):

  ```powershell
  az containerapp logs show --name <tiền-tố>-worker --resource-group rg-chungtu --follow
  ```

### Kiểm tra xem trước tệp

Sau khi có tài khoản, nộp thử một chứng từ PDF, một ảnh, một DOCX và một XLSX rồi mở trang chi tiết:

- Tệp hiện ra trong khung xem, nút phóng to/thu nhỏ và toàn màn hình hoạt động.
- Trang **Nhật ký** (quản trị viên) có dòng "Xem trước" cho mỗi lượt xem.
- Container lưu trữ vẫn ở chế độ private: trình duyệt luôn nhận tệp qua ứng dụng (đã kiểm tra quyền xem), không có liên kết công khai tới Blob. Xem trước không cần cấp thêm quyền hay tài nguyên Azure nào; image chứa sẵn pdf.js nên không gọi CDN hay dịch vụ ngoài.
- Nếu DOCX/XLSX báo "Không xem trước được", tải tệp xuống để kiểm tra; ứng dụng từ chối tệp có macro, cấu trúc quá lớn hoặc hỏng. Lần khởi động đầu sau khi nâng cấp, ứng dụng tự mở rộng ràng buộc CHECK của `audit_log.action` để nhận các hành động mới `preview` và `download`.

## Quét virus tệp tải lên (tùy chọn)

Thêm `-MalwareScan` khi chạy script để bật **Microsoft Defender for Storage** (quét mã độc khi tải lên) trên Storage Account và đặt `MALWARE_SCAN=1` cho ứng dụng. Script đặt hạn mức quét 50 GB mỗi tháng và cấp thêm vai trò **Storage Blob Data Owner** cho managed identity, vì đọc kết quả quét (index tag của blob) cần quyền `blobs/tags/read` mà Blob Data Contributor không có.

Cách hoạt động:

- Defender quét blob sau khi tải lên rồi gắn tag `Malware Scanning scan result`. Ứng dụng chỉ cho xem trước hoặc tải tệp khi tag là `No threats found`.
- Tệp **chưa có tag** (đang quét, thường vài giây đến vài phút): người dùng thấy "Tệp đang được quét virus, hãy thử lại sau ít phút".
- Tag `Malicious`, `Not scanned` hoặc `Error` (phát hiện mã độc, định dạng không quét được, vượt hạn mức): tệp bị chặn hoàn toàn, kể cả với quản trị viên. Người nộp cần nộp lại tệp khác.
- Không hỏi được kết quả quét (lỗi mạng, thiếu quyền): cũng chặn và báo lỗi, không cho xem tệp chưa kiểm chứng.
- Chứng từ vẫn nộp và duyệt được trong lúc tệp chờ quét; người duyệt chỉ không mở được tệp cho tới khi quét xong.

Kiểm tra sau khi bật: tải lên tệp thử [EICAR](https://www.eicar.org/download-anti-malware-testfile/) đổi đuôi cho đúng loại được nhận (ví dụ PDF thật có chứa chuỗi EICAR), chờ vài phút rồi mở chứng từ. Tệp phải bị chặn, và trong Azure Portal blob phải có tag `Malware Scanning scan result = Malicious`.

Lưu ý: Defender for Storage tính phí theo dung lượng quét. Index tag không chống giả mạo với người có quyền ghi tag, nên đây là lớp chặn ở ứng dụng; tài khoản nào được cấp Blob Data Owner trên Storage Account có thể sửa tag.

## Gửi email (tùy chọn)

Bật email thì hệ thống gửi thông báo chứng từ tới đúng người cần xử lý và mở chức năng **Quên mật khẩu** (chế độ `password`). Không bật thì mọi thứ vẫn chạy, chỉ không có email và không có quên mật khẩu.

Tên và vị trí menu trên Azure Portal có thể đổi theo thời gian; các bước dưới đây là trình tự cần làm:

1. Azure Portal > tạo **Email Communication Services** trong cùng Resource Group.
2. Trong tài nguyên đó: **Provision domains** > **Add domain** > **Azure subdomain** (miền do Azure quản lý, dùng được ngay). Muốn gửi từ tên miền công ty thì chọn **Custom domain** và thêm các bản ghi DNS (SPF, DKIM) Azure yêu cầu.
3. Tạo **Communication Services**, rồi vào **Email** > **Domains** > **Connect domain** để nối miền ở bước 2.
4. Lấy **chuỗi kết nối** ở Communication Services > **Keys**, và **địa chỉ gửi** (MailFrom) ở trang miền (dạng `DoNotReply@<guid>.azurecomm.net`).
5. Chạy lại script, thêm hai tham số:

```powershell
.\deploy\azure-deploy.ps1 -SubscriptionId <id> -ResourceGroup rg-chungtu -AdminEmails "admin@congty.vn" `
  -MailSender "DoNotReply@<guid>.azurecomm.net" -AcsEmailConnectionString (Read-Host -AsSecureString)
```

Script lưu chuỗi kết nối vào Key Vault (`acs-email-connection-string`), đặt `MAIL_BACKEND=acs`, `MAIL_SENDER` và `PUBLIC_BASE_URL` cho cả web lẫn worker. Địa chỉ `PUBLIC_BASE_URL` được suy ra từ Container Apps Environment (`https://<tiền-tố>-web.<defaultDomain>`); nếu khác địa chỉ ứng dụng script in ra, chạy lại với `-PublicBaseUrl`.

Kiểm tra: nộp một chứng từ bằng tài khoản nhân viên và xem trưởng bộ phận có nhận email; thử **Quên mật khẩu?** ở trang đăng nhập. Hệ thống chỉ gửi yêu cầu tới ACS, không biết email có tới hộp thư hay chưa: nếu không thấy email, xem log web/worker (dòng "Không gửi được email...") và trạng thái gửi trong Azure Portal > Communication Services > Email > Insights.

## Dùng Microsoft Entra ID thay cho mật khẩu (tùy chọn)

1. Trong Microsoft Entra admin center, tạo **App registration** dạng single-tenant và tạo một client secret.
2. Chạy script với tham số Entra:

   ```powershell
   .\deploy\azure-deploy.ps1 -SubscriptionId <SubscriptionId> -ResourceGroup rg-chungtu -AdminEmails "email-quan-tri@congty.vn" -AuthMode entra -EntraClientId <client-id> -EntraClientSecret (Read-Host -AsSecureString)
   ```

3. Thêm Redirect URI mà script in ra (`https://<địa-chỉ>/auth/callback`) vào App registration, kiểu **Web**.

**Liên kết theo `oid`.** Ứng dụng nhận diện người dùng bằng claim `oid` (Object ID bất biến của tài khoản trong tenant), không chỉ bằng email (UPN) vì UPN có thể đổi tên hoặc được cấp lại cho người khác:

- Lần đăng nhập Entra đầu tiên, hồ sơ cùng email chưa có `oid` (tạo trước hoặc từ bản cũ) được gắn với `oid` của người đăng nhập. Hồ sơ chưa có thì tạo mới (chỉ email trong `-AdminEmails` là quản trị viên).
- Đã gắn `oid`: đổi UPN vẫn vào đúng hồ sơ (hồ sơ giữ email cũ làm khóa nên chứng từ cũ không mất). Người khác dùng lại UPN cũ bị từ chối và ghi log `WARNING`.
- Nhân viên bị xóa rồi tạo lại tài khoản Microsoft (cùng email, `oid` mới) sẽ bị từ chối cho tới khi quản trị viên bấm **Gỡ liên kết** ở trang **Người dùng**; lần đăng nhập sau gắn lại theo email.
- Khi khởi động, ứng dụng tự thêm cột `users.oid` (cùng cột `users.email_notifications` cho lựa chọn tắt email) và chỉ mục duy nhất `ux_users_oid` vào database cũ, đồng thời tạo bảng `throttle_hits` cho bộ đếm chống dò mật khẩu dùng chung, không cần migration thủ công. Phiên đăng nhập Entra đang mở trước lần nâng cấp này thiếu `oid` nên người dùng phải đăng nhập lại một lần.
- Gắn lần đầu theo UPN chỉ an toàn nếu tenant bảo đảm người đang giữ UPN đó là đúng người; nếu nghi ngờ hồ sơ nào, kiểm tra cột **Tài khoản Microsoft** ở trang Người dùng.

## Cập nhật phiên bản mới

Khi code thay đổi, chạy lại lệnh ở Bước 4. Script giữ nguyên dữ liệu và tài nguyên, chỉ build image mới và cập nhật Container Apps.

Lần khởi động đầu sau khi nâng cấp, ứng dụng tự thêm các cột còn thiếu vào Azure SQL (ví dụ các cột thông tin kế toán của bảng `documents`: ngày chứng từ, đối tác, mã số thuế, hóa đơn, thuế GTGT). Cột mới cho phép NULL nên chứng từ cũ giữ nguyên; không cần chạy migration thủ công. Managed identity đã có quyền `db_ddladmin` (Bước 5) nên thao tác này thực hiện được. Nên sao lưu database trước khi nâng cấp phiên bản lớn.

## Xử lý sự cố thường gặp

| Hiện tượng | Nguyên nhân thường gặp | Cách xử lý |
| --- | --- | --- |
| Script báo không chạy được file `.ps1` | Windows chặn script | Chạy lệnh `Set-ExecutionPolicy` ở Bước 4 |
| Lỗi quyền khi tạo role assignment | Tài khoản không phải Owner | Nhờ người có quyền Owner chạy, hoặc cấp thêm quyền User Access Administrator |
| Trang web lỗi 500, log báo lỗi đăng nhập SQL | Chưa cấp quyền SQL | Làm Bước 5 |
| Log báo `Cấu hình không hợp lệ` | Thiếu `SECRET_KEY`, `ADMIN_EMAILS` hoặc `ADMIN_BOOTSTRAP_CODE` | Chạy lại script, kiểm tra tham số `-AdminEmails` |
| Đăng ký email quản trị báo cần mã khởi tạo | Chưa nhập hoặc nhập sai mã | Lấy lại mã bằng lệnh ở Bước 6 |
| Đăng nhập báo "thử sai quá nhiều lần" (HTTP 429) | Email bị chặn 15 phút sau 10 lần sai, IP sau 30 lần | Chờ hết thời gian chặn rồi thử lại |
| Không có thông báo khi nộp hoặc duyệt chứng từ | Worker không chạy | Xem log worker ở Bước 7 |
| Có thông báo trong ứng dụng nhưng không có email | Chưa bật email, sai chuỗi kết nối hoặc địa chỉ gửi, hoặc email vào thư rác | Xem mục "Gửi email"; tìm dòng "Không gửi được email" trong log |
| Không thấy nút "Quên mật khẩu?" | Email chưa bật hoặc `AUTH_MODE` không phải `password` | Bật email như mục "Gửi email" |
| Ứng dụng không khởi động, log nhắc `PUBLIC_BASE_URL` | Bật email nhưng thiếu địa chỉ https | Chạy lại script với `-PublicBaseUrl https://...` |
| Khung xem trước báo lỗi hoặc trống với PDF | Trình duyệt chặn tải `pdf.min.mjs` (proxy hoặc CSP tùy chỉnh phía trước ứng dụng), hoặc tệp bị hỏng | Mở công cụ phát triển, tab Network/Console; đảm bảo đường dẫn `/static/vendor/pdfjs/` trả về `text/javascript` |
| Tên tài nguyên bị trùng | Tên toàn cầu (Storage, ACR, Key Vault) đã có người dùng | Chạy lại với `-Prefix` khác |

## Chi phí và dọn dẹp

- SQL serverless tự tạm dừng khi không dùng, nên tốn ít khi để không.
- Hai Container Apps chạy tối thiểu mỗi cái 1 bản, nên có chi phí cố định hằng tháng.
- Xóa toàn bộ để dừng tính phí. **Lệnh này xóa cả dữ liệu và không hoàn tác được:**

  ```powershell
  az group delete --name rg-chungtu
  ```

> Lưu ý: Key Vault sau khi xóa được giữ ở trạng thái "đã xóa mềm" 30 ngày. Nếu muốn tạo lại với cùng tên trước thời hạn đó, cần purge trong Azure Portal hoặc dùng `-Prefix` khác.
