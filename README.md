# Chứng từ số

Ứng dụng web Flask để tiếp nhận, lưu trữ và phê duyệt chứng từ (hóa đơn, đề nghị thanh toán, phiếu thu, phiếu chi, hợp đồng). Hệ thống chạy được trên máy cá nhân để phát triển và được thiết kế để **triển khai trên Microsoft Azure** (Container Apps, Azure SQL, Blob Storage, Service Bus, Key Vault).

> Nhánh phát triển hiện tại: **`feature/azure-deployment`**. Đọc mục [Dành cho thành viên mới](#dành-cho-thành-viên-mới) trước khi sửa code.

## Chức năng

**Chứng từ**
- Nộp chứng từ kèm tệp PDF, PNG, JPG, DOCX hoặc XLSX (tối đa 10 MB). Hệ thống kiểm tra đuôi tệp và chữ ký đầu tệp, lưu từng phiên bản kèm mã SHA-256.
- Duyệt hai cấp theo vai trò và hạn mức: trưởng bộ phận duyệt cấp 1, chứng từ từ `LEVEL2_THRESHOLD` (mặc định 20.000.000 đồng) trở lên cần kế toán trưởng duyệt cấp 2. Không ai tự duyệt chứng từ của mình; từ chối phải có lý do.
- **Rút lại** chứng từ đang chờ duyệt (chỉ người nộp). Người đang được giao duyệt nhận thông báo.
- **Nộp lại** phiên bản tệp mới sau khi bị từ chối hoặc đã rút lại; quy trình duyệt bắt đầu lại.
- Xem trước PDF và ảnh ngay trong trang chi tiết; tải được mọi phiên bản cũ.

**Tra cứu và báo cáo**
- Danh sách: tìm theo số, tiêu đề, người nộp; lọc theo trạng thái, loại, khoảng ngày, khoảng số tiền; sắp xếp; phân trang; **xuất Excel** đúng danh sách đang lọc.
- Tổng quan: số chứng từ và tổng tiền theo trạng thái, biểu đồ 6 tháng gần nhất, danh sách chứng từ chờ duyệt quá hạn (`OVERDUE_DAYS`, mặc định 3 ngày).
- **Báo cáo năm** theo bộ phận và theo tháng (số chứng từ, tổng tiền, tiền đã duyệt, số theo từng trạng thái), xuất Excel. Dành cho quản trị viên và kế toán trưởng.
- Thông báo trong ứng dụng và nhật ký kiểm toán cho mọi thao tác.

**Người dùng và bảo mật**
- Ba chế độ đăng nhập: `demo` (chỉ chạy local), `password` (email và mật khẩu, mặc định khi triển khai), `entra` (Microsoft Entra ID).
- Ở chế độ `password`: nhân viên tự đăng ký và chờ duyệt; quản trị viên duyệt, khóa, mở khóa; **quản trị viên đặt mật khẩu tạm** khi thêm người dùng và **đặt lại mật khẩu** khi người dùng quên; người dùng **tự đổi mật khẩu**.
- Quản trị viên đầu tiên chỉ tạo được khi có **mã khởi tạo** (`ADMIN_BOOTSTRAP_CODE`, trên Azure nằm trong Key Vault).
- Chống dò mật khẩu: một email bị chặn 15 phút sau 10 lần sai, một IP sau 30 lần sai; một IP chỉ được gửi 10 lượt đăng ký mỗi giờ.
- Phân quyền kiểm tra phía máy chủ, CSRF token cho mọi form, header bảo mật, cookie `Secure` khi chạy cloud.

## Vai trò

| Vai trò | Làm được |
| --- | --- |
| Nhân viên (`employee`) | Nộp, xem, rút lại và nộp lại chứng từ của mình |
| Trưởng bộ phận (`manager`) | Như nhân viên; xem và duyệt cấp 1 chứng từ cùng bộ phận. Chứng từ do trưởng bộ phận tự nộp đi thẳng tới cấp 2 |
| Kế toán trưởng (`accountant`) | Xem mọi chứng từ, duyệt cấp 2, xem nhật ký và báo cáo |
| Quản trị (`admin`) | Xem mọi chứng từ, nhật ký, báo cáo; quản lý người dùng. Không có quyền duyệt |

Trạng thái chứng từ: `PENDING_L1` (chờ trưởng bộ phận), `PENDING_L2` (chờ kế toán trưởng), `APPROVED`, `REJECTED`, `WITHDRAWN` (đã rút lại).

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
  throttle.py               Giới hạn số lần thử sai theo cửa sổ trượt
  xlsx.py                   Sinh tệp Excel không cần thư viện ngoài
  backends/
    local.py                JSON + thư mục tệp (phát triển, test)
    azure.py                Azure SQL (lược đồ chuẩn hóa), Blob Storage, Service Bus
    gcp.py                  Firestore, Cloud Storage, Pub/Sub (bản cũ, giữ để tham khảo)
  templates/, static/       Giao diện tiếng Việt
tests/                      pytest: workflow, HTTP, backend Azure, báo cáo, giới hạn thử sai
scripts/                    seed_demo.py (dữ liệu mẫu), migrate_sql_schema.py (đổi lược đồ SQL cũ)
deploy/azure-deploy.ps1     Script triển khai Azure (xem docs/DEPLOY.md)
docs/                       DEPLOY.md (triển khai), DATABASE.md (thiết kế cơ sở dữ liệu)
.claude/skills/             Hướng dẫn quy trình cho Claude Code (duyệt chứng từ, test, triển khai)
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

Mở http://127.0.0.1:8080. Chế độ mặc định là `demo`: dữ liệu lưu JSON trong `data/`, chọn tài khoản mẫu không cần mật khẩu. Chỉ dùng để phát triển và trình diễn, không dùng với dữ liệu thật.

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
4. Người dùng đăng nhập tại `/login`, đổi mật khẩu bằng biểu tượng chìa khóa ở góc dưới thanh bên.

Mật khẩu chỉ lưu dạng băm (Werkzeug `scrypt`). Chưa có chức năng tự khôi phục mật khẩu qua email; người quên mật khẩu nhờ quản trị viên đặt lại.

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
| Container Apps: web + worker | Web mở HTTPS; worker `python -m app.servicebus_worker` không mở cổng |

Sau khi chạy xong:

1. **Cấp quyền Azure SQL cho managed identity.** Nếu máy có `sqlcmd`, script tự làm. Nếu không, chạy đoạn T-SQL script in ra trong Azure Portal > SQL database > Query editor, rồi chạy lại script.
2. **Tạo quản trị viên đầu tiên:** lấy mã bằng `az keyvault secret show --vault-name <tiền-tố>-kv --name admin-bootstrap-code --query value -o tsv`, rồi đăng ký tại `https://<địa-chỉ>/register` bằng email trong `-AdminEmails` kèm mã đó.

Mặc định dùng `AUTH_MODE=password`. Để dùng Microsoft Entra ID: thêm `-AuthMode entra -EntraClientId <client-id> -EntraClientSecret (Read-Host -AsSecureString)`, rồi thêm Redirect URI script in ra (`https://<địa-chỉ>/auth/callback`) vào App registration dạng single-tenant.

Khi cập nhật phiên bản mới, chạy lại đúng lệnh trên. Ứng dụng tự tạo bảng mới và **tự nâng cấp ràng buộc CHECK** trên Azure SQL khi code thêm trạng thái hoặc hành động mới (ví dụ `WITHDRAWN`), nên không cần sửa database bằng tay.

### Biến cấu hình

Script đã đặt sẵn các biến này. Bảng dùng khi cần cấu hình tay hoặc tìm hiểu.

| Biến | Mục đích |
| --- | --- |
| `BACKEND` | `local` (mặc định) hoặc `azure` |
| `AUTH_MODE` | `password` hoặc `entra` khi chạy cloud; `demo` chỉ dùng local |
| `SECRET_KEY` | Khóa ký session cookie ngẫu nhiên, tối thiểu 32 ký tự |
| `ADMIN_EMAILS` | Email quản trị khởi tạo, cách nhau bằng dấu phẩy |
| `ADMIN_BOOTSTRAP_CODE` | Chỉ cho `AUTH_MODE=password`: mã (tối thiểu 16 ký tự) phải nhập khi đăng ký email quản trị |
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
| `LEVEL2_THRESHOLD` | Hạn mức duyệt cấp 2; mặc định `20000000` |
| `OVERDUE_DAYS` | Số ngày chờ duyệt bị coi là quá hạn; mặc định `3` |

Khi chạy cloud (`BACKEND` khác `local`), ứng dụng **từ chối khởi động** nếu `SECRET_KEY` chưa đặt hoặc ngắn hơn 32 ký tự, nếu `AUTH_MODE=demo`, hoặc nếu chế độ `password` thiếu `ADMIN_EMAILS` hay `ADMIN_BOOTSTRAP_CODE`.

## Dành cho thành viên mới

**Đọc theo thứ tự:** `CLAUDE.md` (quy ước) → README này → `app/workflow.py` (nghiệp vụ) → `docs/DATABASE.md` → `docs/DEPLOY.md`. Các file trong `.claude/skills/` tóm tắt quy trình duyệt, quy ước test và checklist triển khai.

**Quy ước bắt buộc** (chi tiết trong `CLAUDE.md`):
- Giao diện, tài liệu, chú thích code và trao đổi dùng tiếng Việt có dấu; tên biến, hàm, lớp giữ tiếng Anh.
- Giữ nguyên nghiệp vụ hiện có khi sửa giao diện hoặc hạ tầng.
- Không commit secret. Secret trên Azure nằm trong Key Vault.

**Khi thêm hoặc sửa chức năng:**
1. Quy tắc nghiệp vụ đặt trong `app/workflow.py` dưới dạng hàm thuần, viết test trong `tests/test_workflow.py` trước.
2. Route trong `app/routes.py` chỉ gọi workflow và repository. Thay đổi trạng thái luôn đi qua `repo.transition(...)` để có transaction, nhật ký kiểm toán và khóa dòng.
3. Mọi backend (`local.py`, `azure.py`) phải nhận và trả về cùng dạng dict. Thêm phương thức repository thì thêm cho cả hai.
4. Thêm trạng thái hoặc hành động mới: cập nhật `STATUS_LABELS` hoặc `ACTION_LABELS`, thêm nhánh người nhận trong `worker.py`, thêm màu `status-<mã>` trong `style.css`. Ràng buộc CHECK của Azure SQL tự cập nhật nhờ `upgrade_check_constraints`.
5. Chạy `python -m pytest -q` và chỉ báo "xong" khi toàn bộ test qua.

**Lưu ý vận hành:** bộ đếm chống dò mật khẩu nằm trong bộ nhớ từng tiến trình, nên khi chạy nhiều bản giới hạn thực tế là bội số của các con số ở trên. Danh sách và báo cáo đang lọc, tổng hợp bằng Python sau khi tải toàn bộ chứng từ: ổn với dữ liệu nhỏ và vừa, sẽ chậm dần khi số chứng từ lớn (chưa đo ngưỡng cụ thể).

## Việc còn lại

Theo thứ tự đề xuất:

| Việc | Ghi chú |
| --- | --- |
| Thông báo qua email | Cần chọn dịch vụ gửi mail, ví dụ Azure Communication Services. Khi có, làm thêm khôi phục mật khẩu tự phục vụ |
| Quét virus tệp tải lên | Ví dụ Microsoft Defender for Storage. Hiện chỉ kiểm tra đuôi và chữ ký đầu tệp |
| Lọc, phân trang, tổng hợp bằng SQL | Cần khi dữ liệu lớn |
| Bộ đếm chống dò mật khẩu dùng chung | Lưu trong database hoặc Redis để chính xác khi chạy nhiều bản |
| Gắn tài khoản Entra theo `oid` | Cần thêm cột và migration |
| Di trú dữ liệu từ Google Cloud | Chỉ cần nếu có dữ liệu thật trên GCP; xem mục dưới |

## Chuyển dữ liệu khỏi Google Cloud

Backend GCP cũ (`app/backends/gcp.py`) và script `deploy/deploy.sh`, `deploy/cleanup.sh` được giữ tạm để không phá hệ thống cũ. Dữ liệu không tự động chuyển sang Azure. Trước khi di trú cần xuất Firestore và Cloud Storage, chuyển đổi sang Azure SQL và Blob, đối chiếu số lượng và hash, chạy thử trên bản sao rồi mới lập lịch chuyển. Không xóa tài nguyên Google trước khi xác nhận di trú thành công và có bản sao lưu phục hồi.

`scripts/migrate_sql_schema.py` **không** đọc từ Google Cloud: script này chỉ chuyển Azure SQL từ lược đồ JSON cũ sang lược đồ chuẩn hóa (xem [docs/DATABASE.md](docs/DATABASE.md)).

## Trạng thái

Toàn bộ test chạy trên máy (không cần cloud) đều qua. Chưa kiểm chứng trên Azure thật: chạy `azure-deploy.ps1` đầu-cuối, đăng nhập Entra, và hành vi khóa dòng khi nhiều người thao tác đồng thời trên Azure SQL. Hãy làm theo checklist trong `docs/DEPLOY.md` sau lần triển khai đầu tiên.
