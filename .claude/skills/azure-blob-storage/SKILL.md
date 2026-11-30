---
name: azure-blob-storage
description: Lưu và phục vụ tệp chứng từ trên Azure Blob Storage của Chứng từ số (container riêng tư, managed identity, SAS ủy quyền người dùng, quét mã độc Defender). Dùng khi sửa AzureBlobStorage, luồng tải lên/xem trước/tải xuống, bật MALWARE_SCAN, hoặc tệp không xem hay tải được trên Azure.
---

# Azure Blob Storage

## Cấu hình đang dùng
- Tài khoản `<tiền-tố>st`, container `documents` với `--public-access off`.
- Tài khoản tạo với `--allow-blob-public-access false --allow-shared-key-access false`: **không có khóa tài khoản**, mọi truy cập đi bằng Entra (managed identity `<tiền-tố>-id`, vai trò **Storage Blob Data Contributor**).
- Ứng dụng đọc `AZURE_STORAGE_ACCOUNT_URL` và `AZURE_STORAGE_CONTAINER` (mặc định `documents`).

## Quy tắc trong code (`app/backends/azure.py`, `routes.py`)
- `AzureBlobStorage.save` dùng `overwrite=False`: một phiên bản tệp không bao giờ bị ghi đè. Nộp lại tạo blob mới.
- Tên blob lấy từ siêu dữ liệu phiên bản **trong chính chứng từ** sau khi kiểm quyền (`get_viewable_document`). Không bao giờ dựng tên blob từ URL hay tham số người dùng.
- Tải xuống: `signed_url` tạo SAS **ủy quyền người dùng** (user delegation key) chỉ đọc, hạn 5 phút, kèm `Content-Disposition: attachment`. Thiếu quyền tạo khóa ủy quyền thì route gửi tệp qua ứng dụng.
- Xem trước PDF và ảnh: ứng dụng đọc blob rồi trả nguyên bản; DOCX/XLSX chuyển sang HTML phía máy chủ (`app/preview.py`).

## Quét mã độc (tùy chọn, `-MalwareScan` khi triển khai)
- Bật **Defender for Storage** quét khi tải lên (giới hạn 50 GB/tháng), đặt `MALWARE_SCAN=1`. Chỉ hợp lệ với `BACKEND=azure`.
- Defender ghi index tag `Malware Scanning scan result`. `app/scan.py` đổi tag thành `clean`, `pending` (chưa có tag, 409), `blocked` (`Malicious`, 423) hoặc `unverified` (`Not scanned`/`Error`/lạ, 423).
- `routes.scan_gate` chặn cả xem trước lẫn tải xuống khi khác `clean`, kể cả khi đọc tag lỗi.
- Đọc tag cần `blobs/tags/read`, vai trò **Storage Blob Data Owner** (Contributor không có). Script tự cấp khi bật quét.
- Vượt hạn mức 50 GB thì tệp mới không được quét và bị chặn: tăng `capGBPerMonth`.
- Test giả lập bằng cách thay `scan_status` của storage, không gọi Defender thật.

## Kiểm tra trên Azure
- [ ] Mở thẳng `https://<tiền-tố>st.blob.core.windows.net/documents/<tên blob>` phải bị từ chối (409/404/403), không tải được tệp.
- [ ] Nộp tệp PDF nhỏ, xem trước được ở trang chi tiết; log web có dòng `Xem trước tệp chứng từ`.
- [ ] Bấm Tải xuống, tệp về đúng tên gốc.
- [ ] Liệt kê blob để điều tra (chỉ đọc): `az storage blob list --account-name <tiền-tố>st -c documents --auth-mode login -o table`. Tài khoản của bạn cần vai trò Storage Blob Data Reader trở lên; script đã cấp Contributor cho người chạy.

## Lỗi hay gặp
- `AuthorizationPermissionMismatch`: thiếu vai trò trên tài khoản lưu trữ, hoặc vai trò vừa cấp chưa có hiệu lực (đợi 1–5 phút).
- `KeyBasedAuthenticationNotPermitted`: đang dùng khóa tài khoản hoặc SAS thường; tài khoản này chỉ nhận Entra (`--auth-mode login`).
