---
name: git-workflow
description: Quy trình làm việc nhóm với git cho Chứng từ số (nhánh, kéo code, commit tiếng Việt, push, pull request). Dùng khi bắt đầu một phiên làm việc, trước khi commit hoặc push, khi gặp xung đột, hoặc khi mở pull request.
---

# Quy trình git của nhóm

Repo: `ThangLC2209/dtdm` trên GitHub. Nhiều người cùng đẩy lên một nhánh nên phải kéo code thường xuyên.

## Nhánh
| Nhánh | Vai trò |
| --- | --- |
| `feature/azure-deployment` | Nhánh phát triển hiện tại, chứa code mới nhất. Làm việc trên nhánh này |
| `feature/chungtu-setup` | Nhánh mặc định trên GitHub. Chỉ nhận code qua pull request |
| `feature/password-login`, `Chungtu_Azure` | Nhánh cũ, đã được gộp vào `feature/azure-deployment`. Không làm tiếp trên các nhánh này |

Tính năng lớn hoặc thử nghiệm thì tách nhánh riêng từ `feature/azure-deployment` (ví dụ `feature/ci-cd`) rồi mở PR ngược về.

## Bắt đầu phiên làm việc
```powershell
git status                      # phải sạch, hoặc biết rõ thay đổi nào đang dở
git pull --ff-only              # kéo code của bạn cùng nhóm
.\.venv\Scripts\pip install -r requirements-local.txt   # nhóm có thể vừa thêm thư viện
.\.venv\Scripts\python -m pytest -q
```
- Lỗi `ModuleNotFoundError` sau khi pull nghĩa là có thư viện mới, chạy lại lệnh `pip install` ở trên.
- `git pull --ff-only` báo lỗi nghĩa là hai bên cùng có commit mới: commit phần của mình trước, rồi `git pull` (tạo merge commit) hoặc `git pull --rebase`.
- Xem ai đẩy gì và lúc nào theo **giờ Việt Nam**: `git log --date=local --format="%h %ad %an %s" -10`. Mặc định git in giờ theo múi giờ người commit (thường là UTC), dễ đọc nhầm lệch 7 tiếng.

## Commit
- Chạy `python -m pytest -q` trước khi commit; không commit khi test đỏ.
- Message viết **tiếng Việt có dấu**, dòng đầu ngắn gọn, bắt đầu bằng động từ, không dấu chấm cuối. Ví dụ trong lịch sử: `Thêm hủy chứng từ và gọn bảng báo cáo`, `Chuẩn hóa lược đồ Azure SQL và thêm skill dự án`.
- Thay đổi nhiều phần thì thêm dòng trống và danh sách gạch đầu dòng mô tả từng phần.
- Mỗi commit một việc có nghĩa (một tính năng, một sửa lỗi). Không gom thay đổi không liên quan.
- Xem lại trước khi commit: `git status` và `git diff --stat`.

## Không được commit
- Dữ liệu chạy thử `data/` (đã có trong `.gitignore`), `.venv/`, `__pycache__/`.
- Bí mật thật: tệp `.env`, chuỗi kết nối, `SECRET_KEY`, mật khẩu, khóa API. Hiện `.gitignore` **chưa** có `.env`; nếu nhóm dùng tệp `.env` thì thêm dòng `.env` vào `.gitignore` trước.
- `.claude/settings.local.json` (cấu hình cá nhân của Claude Code).
- Cảnh báo `LF will be replaced by CRLF` trên Windows là bình thường, không cần xử lý.

## Push
```powershell
git push
```
- Bị từ chối (`rejected ... fetch first`) nghĩa là bạn cùng nhóm vừa đẩy lên: `git pull`, chạy lại test, rồi `git push`.
- Không dùng `git push --force` trên nhánh dùng chung; nó xóa commit của người khác.

## Xung đột khi pull
1. `git status` để xem tệp bị xung đột.
2. Mở từng tệp, giữ phần đúng của cả hai bên, xóa các dấu `<<<<<<<`, `=======`, `>>>>>>>`.
3. Chạy `python -m pytest -q`, rồi `git add <tệp>` và `git commit`.
4. Không chắc phần nào đúng thì hỏi người viết phần kia trước khi chọn.

## Pull request
- Gộp `feature/azure-deployment` vào `feature/chungtu-setup` qua PR trên GitHub, không merge thẳng trên máy rồi push.
- Mô tả PR bằng tiếng Việt: tính năng đã thêm, cách kiểm tra, việc còn lại.
- Trước khi mở PR: test xanh, đã kéo code mới nhất, đã chạy qua checklist trong skill `security-checklist` nếu PR đụng tới đăng nhập, quyền hoặc tệp.
