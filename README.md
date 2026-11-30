# Chứng từ số

Ứng dụng web Flask để tiếp nhận, lưu trữ và phê duyệt chứng từ (hóa đơn, đề nghị thanh toán, phiếu thu, phiếu chi, hợp đồng). Hệ thống chạy được trên máy cá nhân để phát triển và được thiết kế để **triển khai trên Microsoft Azure** (Container Apps, Azure SQL, Blob Storage, Service Bus, Key Vault).

> Nhánh phát triển hiện tại: **`feature/azure-deployment`**. Đọc mục [Dành cho thành viên mới](#dành-cho-thành-viên-mới) trước khi sửa code.

## Chức năng

**Chứng từ**
- Nộp chứng từ kèm tệp PDF, PNG, JPG, DOCX hoặc XLSX (tối đa 10 MB). Hệ thống kiểm tra đuôi tệp, chữ ký đầu tệp và cấu trúc bên trong DOCX/XLSX (phải là gói Office thật, không mang macro), lưu từng phiên bản kèm mã SHA-256.
- Thông tin kế toán theo Luật Kế toán 2015 (Điều 16) và Nghị định 123/2020 về hóa đơn: ngày chứng từ, đối tác và mã số thuế (kiểm tra 10 hoặc 13 số), ký hiệu và số hóa đơn (bắt buộc với hóa đơn), tiền trước thuế và thuế suất GTGT. Hệ thống tự tính tiền thuế, tổng thanh toán, **số tiền bằng chữ**; **chặn hóa đơn nộp trùng** (cùng mã số thuế, ký hiệu, số); người nộp phải tick **cam kết** chứng từ trung thực và chưa thanh toán (lưu vào nhật ký). Hạn mức duyệt tính trên tổng thanh toán. Xuất Excel/CSV có đủ các cột này.
- Duyệt hai cấp theo vai trò và hạn mức: trưởng bộ phận duyệt cấp 1, chứng từ từ `LEVEL2_THRESHOLD` (mặc định 20.000.000 đồng) trở lên cần kế toán trưởng duyệt cấp 2. Không ai tự duyệt chứng từ của mình; từ chối phải có lý do. Hệ thống không nhận chứng từ mà không ai duyệt được (bộ phận chưa có trưởng bộ phận, hoặc kế toán trưởng tự nộp chứng từ cần duyệt cấp 2 khi không có kế toán trưởng khác) và báo rõ lý do.
- **Rút lại** chứng từ đang chờ duyệt (chỉ người nộp). Người đang được giao duyệt nhận thông báo.
- **Nộp lại** phiên bản tệp mới sau khi bị từ chối hoặc đã rút lại; quy trình duyệt bắt đầu lại.
- **Hủy** chứng từ bị từ chối hoặc đã rút lại khi không nộp lại nữa (chỉ người nộp, bắt buộc nêu lý do, không hoàn tác; trình duyệt hỏi xác nhận trước khi gửi). Chứng từ **không bị xóa**: vẫn nằm trong danh sách, báo cáo và nhật ký để đối chiếu. Chứng từ đang chờ duyệt phải rút lại trước rồi mới hủy được; chứng từ đã duyệt không rút và không hủy được.
- **Xem trước tệp** ngay trong trang chi tiết, không cần tải về (người duyệt đọc rồi duyệt hoặc từ chối tại chỗ). Mỗi phiên bản có nút "Xem trước" riêng cạnh nút "Tải".
  - **PDF:** dựng bằng pdf.js (kèm trong `app/static/vendor/pdfjs`), cuộn liên tục, chuyển trang, nhập số trang, phóng to/thu nhỏ, xoay.
  - **PNG, JPG:** phóng to, thu nhỏ, xoay 90°.
  - **DOCX:** máy chủ chuyển sang HTML (văn bản, bảng, ảnh PNG/JPEG/GIF/BMP nhúng sẵn) rồi hiển thị trong khung `sandbox`; có phóng to/thu nhỏ. Giữ cấu trúc nội dung, không giữ nguyên bố cục từng trang như Word.
  - **XLSX:** mọi trang tính hiển thị dưới dạng tab (chuyển sheet không cần script), cuộn ngang và dọc, tối đa 500 dòng × 50 cột mỗi sheet và 20 sheet; giá trị lưu sẵn trong tệp, không tính lại công thức.
  - Có toàn màn hình, trạng thái đang tải, thông báo lỗi kèm nút "Thử lại" và "Tải xuống"; dùng được trên máy tính, máy tính bảng và điện thoại. Định dạng không hỗ trợ chỉ có nút tải xuống.
  - Mỗi lượt xem trước được ghi vào nhật ký kiểm toán (hành động "Xem trước"; cùng người, cùng phiên bản trong 10 phút chỉ ghi một dòng), mỗi lượt **tải xuống** cũng được ghi (hành động "Tải xuống", luôn ghi từng lượt). Hai loại này không lẫn vào lịch sử xử lý của chứng từ.
  - **Xem lại tệp trước khi nộp:** ở trang Nộp chứng từ, vừa chọn tệp PDF hoặc ảnh là hiện ngay khung xem (phóng to, xoay, chuyển trang, toàn màn hình) dựng trong trình duyệt; tệp chưa được gửi đi cho tới khi bấm Nộp. DOCX/XLSX chỉ xem được sau khi nộp vì cần máy chủ chuyển đổi.
  - **Quét virus (tùy chọn, Azure):** chạy script với `-MalwareScan` để bật Microsoft Defender for Storage. Ứng dụng chỉ cho xem trước hoặc tải tệp khi Defender báo "No threats found"; tệp đang quét, có mã độc, không quét được hoặc không hỏi được kết quả đều bị chặn. Chi tiết và chi phí ở `docs/DEPLOY.md`.

**Tra cứu và báo cáo**
- Danh sách: tìm theo số, tiêu đề, người nộp; lọc theo trạng thái, loại, khoảng ngày, khoảng số tiền; sắp xếp; phân trang; **xuất Excel hoặc CSV** đúng danh sách đang lọc.
- Tổng quan: số chứng từ và tổng tiền theo trạng thái, biểu đồ 6 tháng gần nhất, danh sách chứng từ chờ duyệt quá hạn (`OVERDUE_DAYS`, mặc định 3 ngày).
- **Báo cáo năm** theo bộ phận và theo tháng (số chứng từ, tổng tiền, tiền đã duyệt, số theo từng trạng thái), xuất Excel hoặc CSV. Dành cho quản trị viên và kế toán trưởng.
- Thông báo trong ứng dụng và nhật ký kiểm toán cho mọi thao tác. Trang nhật ký (quản trị viên, kế toán trưởng) lọc được theo loại thao tác: tất cả, chỉ thao tác xử lý, hoặc một hành động cụ thể như "Tải xuống".
- **Thông báo qua email** tới đúng người cần xử lý (cùng nội dung với thông báo trong ứng dụng, kèm liên kết mở chứng từ). Bật khi cấu hình dịch vụ gửi email; mỗi sự kiện chỉ gửi một email dù bị giao lại.

**Người dùng và bảo mật**
- **Email thông báo tắt được:** mỗi người dùng tự bật/tắt ở biểu tượng thư trên thanh bên (trang `/account`, chỉ hiện khi hệ thống có gửi email). Tắt email không mất thông báo: chuông trong ứng dụng vẫn hiện; email đặt lại mật khẩu do chính người dùng yêu cầu vẫn được gửi.
- Ba chế độ đăng nhập: `demo` (chỉ chạy local), `password` (email và mật khẩu, mặc định khi triển khai), `entra` (Microsoft Entra ID). Ở chế độ `entra`, hồ sơ người dùng được gắn với **Object ID (`oid`)** của tài khoản Microsoft chứ không chỉ email: đổi UPN vẫn giữ quyền và chứng từ, người khác dùng lại UPN cũ bị từ chối; quản trị viên có nút "Gỡ liên kết" ở trang Người dùng khi nhân viên bị tạo lại tài khoản Microsoft.
- Trang đăng nhập, đăng ký, quên và đặt lại mật khẩu dùng chung bố cục doanh nghiệp (cột giới thiệu bên trái, thẻ biểu mẫu bên phải; trên điện thoại chỉ còn thẻ biểu mẫu). Ô mật khẩu có nút **Hiện/Ẩn**.
- Ở chế độ `password`: nhân viên tự đăng ký (không tự chọn bộ phận) và chờ duyệt; khi có người đăng ký, quản trị viên nhận **email** (nếu bật email) và thấy **số tài khoản chờ duyệt** cạnh mục Người dùng, rồi duyệt và **phân bộ phận, vai trò**; quản trị viên khóa, khóa, mở khóa; **quản trị viên đặt mật khẩu tạm** khi thêm người dùng và **đặt lại mật khẩu** khi người dùng quên; người dùng **tự đổi mật khẩu**; khi đã bật email, người dùng **tự quên mật khẩu** qua liên kết gửi về email (hiệu lực `RESET_TOKEN_MINUTES` phút, dùng một lần, mỗi email tối đa 3 yêu cầu mỗi giờ).
- Quản trị viên đầu tiên chỉ tạo được khi có **mã khởi tạo** (`ADMIN_BOOTSTRAP_CODE`, trên Azure nằm trong Key Vault).
- Chống dò mật khẩu: một email bị chặn 15 phút sau 10 lần sai, một IP sau 30 lần sai; một IP chỉ được gửi 10 lượt đăng ký mỗi giờ.
- Phân quyền kiểm tra phía máy chủ, CSRF token cho mọi form, header bảo mật, cookie `Secure` khi chạy cloud.

## Vai trò

| Vai trò | Làm được |
| --- | --- |
| Nhân viên (`employee`) | Nộp, xem, rút lại, nộp lại và hủy chứng từ của mình |
| Trưởng bộ phận (`manager`) | Như nhân viên; xem và duyệt cấp 1 chứng từ cùng bộ phận. Chứng từ do trưởng bộ phận tự nộp đi thẳng tới cấp 2 |
| Kế toán trưởng (`accountant`) | Xem mọi chứng từ, duyệt cấp 2, xem nhật ký và báo cáo |
| Quản trị (`admin`) | Xem mọi chứng từ, nhật ký, báo cáo; quản lý người dùng. Không có quyền duyệt |

Trạng thái chứng từ: `PENDING_L1` (chờ trưởng bộ phận), `PENDING_L2` (chờ kế toán trưởng), `APPROVED`, `REJECTED`, `WITHDRAWN` (đã rút lại), `CANCELLED` (đã hủy, trạng thái cuối).

## Cấu trúc mã nguồn

```
main.py                     Điểm khởi chạy (gunicorn main:app hoặc python main.py)
app/
  __init__.py               create_app(): đọc cấu hình, ProxyFix, giới hạn thử sai, chọn backend
  config.py                 Biến môi trường; validate_config() chặn cấu hình không an toàn trên cloud
  workflow.py               Quy tắc nghiệp vụ thuần (duyệt, từ chối, rút lại, nộp lại). Không đọc ghi dữ liệu
  routes.py                 Toàn bộ trang và endpoint
  auth.py                   Đăng nhập theo AUTH_MODE, băm mật khẩu, kiểm tra quyền
  services.py               build_services(): chọn backend local | azure | gcp
  worker.py                 Chọn người nhận và nội dung thông báo cho từng sự kiện
  servicebus_worker.py      Tiến trình worker trên Azure: đọc Service Bus, tạo thông báo
  reports.py                Tổng hợp báo cáo theo bộ phận và tháng (hàm thuần)
  throttle.py               Giới hạn số lần thử sai theo cửa sổ trượt (bộ nhớ, hoặc bảng throttle_hits dùng chung khi có SQL)
  mailer.py                 Gửi email: none | console (local) | acs (Azure Communication Services)
  preview.py                Kiểm tra gói DOCX/XLSX và chuyển sang HTML an toàn để xem trước (hàm thuần)
  accounting.py             Thông tin kế toán: kiểm tra mã số thuế, tính thuế và tổng thanh toán, số tiền bằng chữ, khóa chống nộp trùng hóa đơn (hàm thuần)
  scan.py                   Đổi kết quả quét mã độc của Defender for Storage thành quyết định cho xem hoặc chặn tệp (hàm thuần)
  xlsx.py                   Sinh tệp Excel không cần thư viện ngoài
  csvexport.py              Sinh CSV UTF-8 có BOM cho Excel, vô hiệu hóa ô bắt đầu bằng = + - @ (CSV injection)
  backends/
    local.py                JSON + thư mục tệp (phát triển, test)
    azure.py                Azure SQL (lược đồ chuẩn hóa), Blob Storage, Service Bus
    gcp.py                  Firestore, Cloud Storage, Pub/Sub (bản cũ, giữ để tham khảo)
  templates/, static/       Giao diện tiếng Việt. templates/_auth.html là khung chung của các trang xác thực;
                            static/auth.js thêm nút Hiện/Ẩn mật khẩu; static/confirm.js hỏi xác nhận trước khi gửi form có `data-confirm`; templates/_viewer.html là khung trình xem dùng chung; static/newdoc-preview.js xem lại tệp vừa chọn trước khi nộp; static/viewer.js là trình xem trước;
                            static/vendor/pdfjs là pdf.js. Không có script nội tuyến vì CSP chỉ cho script cùng nguồn
tests/                      pytest: workflow, HTTP, backend Azure, báo cáo, giới hạn thử sai, kế toán, quét mã độc, CSV, gắn tài khoản Entra theo oid
scripts/                    seed_demo.py (chứng từ mẫu), seed_demo_accounts.py (tài khoản demo có mật khẩu giả), migrate_sql_schema.py (đổi lược đồ SQL cũ)
deploy/azure-deploy.ps1     Script triển khai Azure (xem docs/DEPLOY.md)
docs/                       DEPLOY.md (triển khai), DATABASE.md (thiết kế cơ sở dữ liệu)
.claude/skills/             Hướng dẫn quy trình cho Claude Code (duyệt chứng từ, test, triển khai, giao diện, dữ liệu, bảo mật, git)
```

## Chạy trên máy cá nhân

Cần Python 3.11 trở lên.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-local.txt
python scripts/seed_demo.py
python main.py
```

Mở http://127.0.0.1:8080. Chế độ mặc định là `demo`: dữ liệu lưu JSON trong `data/`. Trang đăng nhập có cùng bố cục với chế độ mật khẩu: **nhập email và mật khẩu giả của một người dùng mẫu thì vào trang của người đó** (bảng bên dưới; trang đăng nhập không liệt kê tài khoản hay mật khẩu). Chỉ dùng để phát triển và trình diễn, không dùng với dữ liệu thật.

### Thử chế độ đăng nhập bằng mật khẩu

```powershell
$env:AUTH_MODE = "password"
$env:ADMIN_EMAILS = "admin@congty.vn"
$env:ADMIN_BOOTSTRAP_CODE = "<chuỗi-ngẫu-nhiên-tối-thiểu-16-ký-tự>"
$env:SECRET_KEY = "<chuỗi-ngẫu-nhiên-tối-thiểu-32-byte>"
python main.py
```

1. Quản trị viên vào `/register`, đăng ký bằng email trong `ADMIN_EMAILS` **kèm đúng mã** `ADMIN_BOOTSTRAP_CODE` ở ô "Mã khởi tạo quản trị". Sai hoặc thiếu mã thì không tạo tài khoản; chưa cấu hình mã thì không ai tạo được quản trị viên.
2. Nhân viên tự đăng ký tại `/register` (mật khẩu 8–128 ký tự) và chờ duyệt. Hoặc quản trị viên thêm trực tiếp ở trang **Người dùng** kèm mật khẩu tạm.
3. Quản trị viên vào **Người dùng**, chọn vai trò và bộ phận rồi bấm **Duyệt**. Ở đây cũng khóa, mở khóa và đặt lại mật khẩu.
4. Người dùng đăng nhập tại `/login` (hoặc dùng ngay tài khoản demo ở bảng bên dưới), đổi mật khẩu bằng biểu tượng chìa khóa ở góc dưới thanh bên.

Mật khẩu chỉ lưu dạng băm (Werkzeug `scrypt`).

**Tài khoản demo và mật khẩu giả** (định nghĩa trong `DEMO_PASSWORDS` ở `app/services.py`, chỉ để trình diễn trên máy cá nhân). Chế độ `demo` dùng ngay các mật khẩu này, không cần chuẩn bị gì thêm. Muốn thử chế độ `password` bằng cùng tài khoản: chạy `python scripts/seed_demo_accounts.py` rồi khởi động với `AUTH_MODE=password`. Script từ chối chạy khi `BACKEND` khác `local`; chạy lại sẽ đặt lại đúng mật khẩu demo.

| Email | Vai trò | Mật khẩu demo |
| --- | --- | --- |
| `admin@example.com` | Quản trị viên | `Admin@123` |
| `an.nguyen@example.com` | Nhân viên, Kinh doanh | `An@12345` |
| `binh.tran@example.com` | Nhân viên, Kỹ thuật | `Binh@123` |
| `cuong.le@example.com` | Trưởng bộ phận Kinh doanh | `Cuong@123` |
| `dung.pham@example.com` | Trưởng bộ phận Kỹ thuật | `Dung@123` |
| `hoa.vu@example.com` | Kế toán trưởng | `Hoa@1234` |
| `lan.do@example.com` | Trưởng bộ phận Tài chính - Kế toán | `Lan@1234` |
| `khoa.ngo@example.com` | Trưởng bộ phận Hành chính - Nhân sự | `Khoa@123` |

Bộ phận nào cũng có trưởng bộ phận nên chứng từ của bất kỳ ai cũng có người duyệt cấp 1. Dữ liệu tạo trước khi có hai tài khoản mới: chạy `python scripts/seed_demo_accounts.py` để bổ sung.

Các mật khẩu này công khai trong repo: không dùng trên Azure hay với dữ liệu thật.

**Email khi chạy local:** mặc định `MAIL_BACKEND=console`, hệ thống không gửi thật mà ghi nội dung email (kể cả liên kết đặt lại mật khẩu) ra log của tiến trình, nên bấm **Quên mật khẩu?** ở trang đăng nhập rồi copy liên kết từ log để thử. Đặt `MAIL_BACKEND=none` để tắt hẳn email và chức năng quên mật khẩu.

### Lưu dữ liệu vào MySQL trên máy (xem bảng bằng VS Code)

Mặc định dữ liệu nằm trong `data/db.json`. Đặt biến `LOCAL_SQL_URL` thì ứng dụng dùng **cùng lược đồ SQL như Azure SQL** (xem [docs/DATABASE.md](docs/DATABASE.md)) nhưng lưu vào MySQL trên máy; tệp chứng từ vẫn nằm trong `data/files/`. Bảng được tạo tự động khi khởi động.

1. Tạo database (một lần), trong MySQL Workbench hoặc dòng lệnh `mysql -u root -p`:
   ```sql
   CREATE DATABASE chungtu CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
   ```
2. Cài driver (đã có trong `requirements-local.txt`): `pip install -r requirements-local.txt`.
3. Chạy ứng dụng với MySQL, trong cùng một cửa sổ terminal:
   ```powershell
   $env:LOCAL_SQL_URL = "mysql+pymysql://root:<mật-khẩu-MySQL>@localhost:3306/chungtu?charset=utf8mb4"
   python scripts/seed_demo.py   # tùy chọn: tạo dữ liệu mẫu vào MySQL
   python main.py
   ```
   Mật khẩu có ký tự đặc biệt thì mã hóa URL (`@` → `%40`, `#` → `%23`, `:` → `%3A`). Biến chỉ có hiệu lực trong cửa sổ terminal đó; mở terminal mới (hoặc `Remove-Item Env:LOCAL_SQL_URL`) là quay về `data/db.json`. Hai nơi lưu độc lập, dữ liệu không tự chép qua lại.
4. Xem bảng trong VS Code: cài extension **MySQL** (Database Client, tác giả Weijan Chen) hoặc **SQLTools** kèm **SQLTools MySQL/MariaDB**, tạo kết nối `localhost`, cổng `3306`, user `root`, database `chungtu`. Các bảng chính: `users`, `documents`, `document_versions`, `approvals`, `audit_log`, `notifications`.

`LOCAL_SQL_URL` chỉ dùng cho máy cá nhân. Trên Azure ứng dụng dùng `AZURE_SQL_URL` (Azure SQL).

### Chạy kiểm thử

```powershell
python -m pytest -q
```

Test không cần tài khoản cloud: backend Azure được thử bằng SQLite và mock. Mỗi test HTTP chạy hai lần, với kho JSON và với lược đồ SQL.

## Triển khai lên Azure

Hướng dẫn từng bước: **[docs/DEPLOY.md](docs/DEPLOY.md)**. Tóm tắt:

```powershell
az login
.\deploy\azure-deploy.ps1 -SubscriptionId <subscription-id> -ResourceGroup rg-chungtu -AdminEmails "admin@congty.vn"
```

Script tạo toàn bộ hạ tầng (tên có tiền tố tự sinh, chạy lại an toàn):

| Tài nguyên | Ghi chú |
| --- | --- |
| Managed identity | Dùng chung cho web và worker; không dùng mật khẩu hay connection string |
| Azure Container Registry | Build image trên Azure bằng `az acr build`, không cần Docker trên máy |
| Storage Account + container `documents` | Riêng tư, tắt shared key, bật soft delete 30 ngày và versioning |
| Service Bus (Basic) + queue `chungtu-events` | Tắt xác thực bằng key, chỉ dùng managed identity |
| Azure SQL (serverless, tự tạm dừng sau 60 phút) | Chỉ xác thực Microsoft Entra; người chạy script là quản trị SQL |
| Key Vault | `SECRET_KEY`, `admin-bootstrap-code` sinh ngẫu nhiên (và secret Entra nếu dùng) |
| Container Apps: web + worker | Web mở HTTPS; worker `python worker.py` (gọi `app.servicebus_worker`) không mở cổng |

Sau khi chạy xong:

1. **Cấp quyền Azure SQL cho managed identity.** Nếu máy có `sqlcmd`, script tự làm. Nếu không, chạy đoạn T-SQL script in ra trong Azure Portal > SQL database > Query editor, rồi chạy lại script.
2. **Bật email (tùy chọn):** tạo Azure Communication Services Email rồi chạy lại script với `-MailSender` và `-AcsEmailConnectionString` (xem [docs/DEPLOY.md](docs/DEPLOY.md), mục "Gửi email"). Không bật thì hệ thống chạy bình thường nhưng không có email và không có chức năng quên mật khẩu; quản trị viên vẫn đặt lại mật khẩu giúp người dùng.
3. **Tạo quản trị viên đầu tiên:** lấy mã bằng `az keyvault secret show --vault-name <tiền-tố>-kv --name admin-bootstrap-code --query value -o tsv`, rồi đăng ký tại `https://<địa-chỉ>/register` bằng email trong `-AdminEmails` kèm mã đó.

Mặc định dùng `AUTH_MODE=password`. Để dùng Microsoft Entra ID: thêm `-AuthMode entra -EntraClientId <client-id> -EntraClientSecret (Read-Host -AsSecureString)`, rồi thêm Redirect URI script in ra (`https://<địa-chỉ>/auth/callback`) vào App registration dạng single-tenant.

Khi cập nhật phiên bản mới, chạy lại đúng lệnh trên. Ứng dụng tự tạo bảng mới và **tự nâng cấp ràng buộc CHECK** trên Azure SQL khi code thêm trạng thái hoặc hành động mới (ví dụ `WITHDRAWN`, `CANCELLED`), nên không cần sửa database bằng tay.

### Biến cấu hình

Script đã đặt sẵn các biến này. Bảng dùng khi cần cấu hình tay hoặc tìm hiểu.

| Biến | Mục đích |
| --- | --- |
| `BACKEND` | `local` (mặc định) hoặc `azure` |
| `LOCAL_SQL_URL` | Chỉ với `BACKEND=local`: URL SQLAlchemy của CSDL trên máy (ví dụ MySQL) thay cho `data/db.json` |
| `AUTH_MODE` | `password` hoặc `entra` khi chạy cloud; `demo` chỉ dùng local |
| `SECRET_KEY` | Khóa ký session cookie ngẫu nhiên, tối thiểu 32 ký tự |
| `ADMIN_EMAILS` | Email quản trị khởi tạo, cách nhau bằng dấu phẩy |
| `ADMIN_BOOTSTRAP_CODE` | Chỉ cho `AUTH_MODE=password`: mã (tối thiểu 16 ký tự) phải nhập khi đăng ký email quản trị |
| `MAIL_BACKEND` | `none` (mặc định khi chạy cloud), `acs`, hoặc `console` (mặc định khi chạy local; bị chặn trên cloud vì log chứa liên kết đặt lại mật khẩu) |
| `MAIL_SENDER` | Địa chỉ gửi đã xác minh trong ACS, ví dụ `DoNotReply@<guid>.azurecomm.net` (khi `MAIL_BACKEND=acs`) |
| `ACS_EMAIL_CONNECTION_STRING` | Chuỗi kết nối ACS, lấy từ Key Vault. Hoặc dùng `ACS_EMAIL_ENDPOINT` để xác thực bằng managed identity |
| `PUBLIC_BASE_URL` | Địa chỉ công khai `https://...` dùng dựng liên kết trong email; bắt buộc khi gửi email trên cloud vì không được tin header `Host` |
| `RESET_TOKEN_MINUTES` | Thời hạn liên kết đặt lại mật khẩu; mặc định `30` |
| `TRUST_PROXY` | `1` để tin `X-Forwarded-*` của ingress (IP và https thật); mặc định `1` khi chạy cloud |
| `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET` | App registration Entra (chỉ khi `AUTH_MODE=entra`) |
| `AZURE_REDIRECT_URI` | URL callback tuyệt đối, ví dụ `https://<host>/auth/callback` |
| `AZURE_POST_LOGOUT_REDIRECT_URI` | Đường dẫn sau đăng xuất; mặc định `/login` |
| `AZURE_MANAGED_IDENTITY_CLIENT_ID` | Client ID của managed identity dùng cho Blob và Service Bus |
| `AZURE_SQL_URL` | SQLAlchemy URL đến Azure SQL (ODBC Driver 18, xác thực managed identity) |
| `AZURE_STORAGE_ACCOUNT_URL` | `https://<storage>.blob.core.windows.net` |
| `AZURE_STORAGE_CONTAINER` | Container riêng tư; mặc định `documents` |
| `AZURE_SERVICEBUS_NAMESPACE` | Namespace, không gồm `.servicebus.windows.net` |
| `AZURE_SERVICEBUS_QUEUE` | Queue; mặc định `chungtu-events` |
| `MALWARE_SCAN` | `1` để chặn xem và tải tệp chưa được Defender for Storage quét sạch; chỉ dùng với `BACKEND=azure` (script bật bằng `-MalwareScan`) |
| `LEVEL2_THRESHOLD` | Hạn mức duyệt cấp 2; mặc định `20000000` |
| `OVERDUE_DAYS` | Số ngày chờ duyệt bị coi là quá hạn; mặc định `3` |

Khi chạy cloud (`BACKEND` khác `local`), ứng dụng **từ chối khởi động** nếu `SECRET_KEY` chưa đặt hoặc ngắn hơn 32 ký tự, nếu `AUTH_MODE=demo`, hoặc nếu chế độ `password` thiếu `ADMIN_EMAILS` hay `ADMIN_BOOTSTRAP_CODE`, hoặc nếu bật gửi email mà thiếu `MAIL_SENDER`, thông tin xác thực ACS hay `PUBLIC_BASE_URL` dạng https.

## Dành cho thành viên mới

**Đọc theo thứ tự:** `CLAUDE.md` (quy ước) → README này → `app/workflow.py` (nghiệp vụ) → `docs/DATABASE.md` → `docs/DEPLOY.md`. Các file trong `.claude/skills/` tóm tắt quy trình làm việc:

| Skill | Dùng khi |
| --- | --- |
| `document-approval-workflow` | Sửa quy trình nộp, duyệt, từ chối, nộp lại chứng từ |
| `test-conventions` | Thêm hoặc sửa test, chạy test trước khi commit |
| `azure-deploy-checklist` | Chuẩn bị, chạy và kiểm tra triển khai Azure |
| `ui-conventions` | Sửa template, CSS, JavaScript (tiếng Việt, CSP không có mã nội tuyến) |
| `database-change` | Thêm trường, bảng hoặc phương thức repository cho cả hai backend |
| `security-checklist` | Sửa route, đăng nhập, phân quyền, tệp tải lên; rà trước khi merge |
| `git-workflow` | Kéo code, commit tiếng Việt, push và mở pull request |

**Quy ước bắt buộc** (chi tiết trong `CLAUDE.md`):
- Giao diện, tài liệu, chú thích code và trao đổi dùng tiếng Việt có dấu; tên biến, hàm, lớp giữ tiếng Anh.
- Giữ nguyên nghiệp vụ hiện có khi sửa giao diện hoặc hạ tầng.
- Không commit secret. Secret trên Azure nằm trong Key Vault.

**Khi thêm hoặc sửa chức năng:**
1. Quy tắc nghiệp vụ đặt trong `app/workflow.py` dưới dạng hàm thuần, viết test trong `tests/test_workflow.py` trước.
2. Route trong `app/routes.py` chỉ gọi workflow và repository. Thay đổi trạng thái luôn đi qua `repo.transition(...)` để có transaction, nhật ký kiểm toán và khóa dòng.
3. Mọi backend (`local.py`, `azure.py`) phải nhận và trả về cùng dạng dict. Thêm phương thức repository thì thêm cho cả hai.
4. Thêm trạng thái hoặc hành động mới (nhớ kiểm tra nơi hiển thị `ACTION_LABELS`, ví dụ các hành động `preview`, `download` bị lọc khỏi lịch sử xử lý): cập nhật `STATUS_LABELS` hoặc `ACTION_LABELS`, thêm nhánh người nhận trong `worker.py`, thêm màu `status-<mã>` trong `style.css`. Ràng buộc CHECK của Azure SQL tự cập nhật nhờ `upgrade_check_constraints`.
5. Chạy `python -m pytest -q` và chỉ báo "xong" khi toàn bộ test qua.

**Lưu ý vận hành:** email gửi theo kiểu "gửi rồi bỏ qua": hệ thống chỉ gửi yêu cầu tới ACS, không biết email có tới hộp thư hay không, và lỗi gửi chỉ ghi log (thông báo trong ứng dụng vẫn lưu). Liên kết đặt lại mật khẩu không đăng xuất các phiên đang mở của tài khoản (phiên lưu trong cookie, chưa có kho phiên phía máy chủ). Bộ đếm chống dò mật khẩu dùng chung giữa các replica khi chạy Azure SQL (bảng `throttle_hits`); với backend local JSON hoặc GCP, bộ đếm nằm trong bộ nhớ từng tiến trình nên giới hạn thực tế là bội số của các con số ở trên. Kiểm tra rồi ghi không nằm trong một transaction, nên hai yêu cầu đồng thời có thể vượt ngưỡng vài lần. Danh sách và báo cáo đang lọc, tổng hợp bằng Python sau khi tải toàn bộ chứng từ: ổn với dữ liệu nhỏ và vừa, sẽ chậm dần khi số chứng từ lớn (chưa đo ngưỡng cụ thể).

## Việc còn lại

Theo thứ tự đề xuất:

| Việc | Ghi chú |
| --- | --- |
| Xem trước giữ nguyên bố cục DOCX, hiển thị định dạng và công thức XLSX | Hiện DOCX chỉ giữ nội dung và bảng, XLSX chỉ hiện giá trị. Bản gốc `.doc`, `.xls` chưa được nhận. Cần dịch vụ chuyển đổi riêng nếu muốn giống Word/Excel |
| Admin hủy chứng từ bị bỏ quên | Hiện chỉ người nộp hủy được; cho admin hủy là thay đổi quy tắc nghiệp vụ cần chốt trước |
| Lọc, phân trang, tổng hợp bằng SQL | Cần khi dữ liệu lớn |
| Di trú dữ liệu từ Google Cloud | Chỉ cần nếu có dữ liệu thật trên GCP; xem mục dưới |

## Chuyển dữ liệu khỏi Google Cloud

Backend GCP cũ (`app/backends/gcp.py`) và script `deploy/deploy.sh`, `deploy/cleanup.sh` được giữ tạm để không phá hệ thống cũ. Dữ liệu không tự động chuyển sang Azure. Trước khi di trú cần xuất Firestore và Cloud Storage, chuyển đổi sang Azure SQL và Blob, đối chiếu số lượng và hash, chạy thử trên bản sao rồi mới lập lịch chuyển. Không xóa tài nguyên Google trước khi xác nhận di trú thành công và có bản sao lưu phục hồi.

`scripts/migrate_sql_schema.py` **không** đọc từ Google Cloud: script này chỉ chuyển Azure SQL từ lược đồ JSON cũ sang lược đồ chuẩn hóa (xem [docs/DATABASE.md](docs/DATABASE.md)).

## Trạng thái

Toàn bộ test chạy trên máy (không cần cloud) đều qua. Chưa kiểm chứng trên Azure thật: chạy `azure-deploy.ps1` đầu-cuối, đăng nhập Entra, gửi email thật qua Azure Communication Services, và hành vi khóa dòng khi nhiều người thao tác đồng thời trên Azure SQL. Xem trước PDF, PNG, JPG, DOCX, XLSX đã được kiểm tra trên Chromium không giao diện (thu phóng, xoay, chuyển trang và sheet, toàn màn hình, các phiên bản, quyền truy cập, màn hình máy tính/tablet/điện thoại); chưa thử trên Firefox, Safari hay Azure Blob thật. Bộ đệm phông CJK của pdf.js và ảnh JPEG2000 trong PDF chưa được bật. Hãy làm theo checklist trong `docs/DEPLOY.md` sau lần triển khai đầu tiên.
