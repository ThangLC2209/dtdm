---
name: azure-service-bus-worker
description: Luồng sự kiện chứng từ qua Azure Service Bus tới worker tạo thông báo và gửi email trong Chứng từ số (publisher, queue chungtu-events, worker.py, dead-letter, giao lại). Dùng khi sửa app/servicebus_worker.py, app/worker.py, AzureServiceBusPublisher, hoặc khi thông báo/email không đến trên Azure.
---

# Service Bus và worker

## Luồng
1. Route đổi trạng thái chứng từ trong transaction (`repo.transition`), **commit xong** mới gọi `publish(event)`. Lỗi phát chỉ ghi log, không làm hỏng thao tác đã lưu.
2. `AzureServiceBusPublisher` gửi vào queue `chungtu-events` với `message_id = event["id"]`.
3. Container App `<tiền-tố>-worker` chạy `python worker.py` (gọi `app.servicebus_worker.run`), không có ingress, luôn 1 bản.
4. Worker gọi `worker.handle_event(repo, event, mailer, PUBLIC_BASE_URL)`: chọn người nhận, ghi thông báo id `"{event_id}__{email}"`, gửi email cho thông báo **mới** nếu người nhận bật email.

## Cấu hình đang dùng
- Namespace `<tiền-tố>-bus` (gói Basic, `--disable-local-auth true`: không có chuỗi kết nối SAS), queue `chungtu-events`, `max-delivery-count 10`.
- Managed identity `<tiền-tố>-id` có **Azure Service Bus Data Sender** (web) và **Data Receiver** (worker). Ứng dụng đọc `AZURE_SERVICEBUS_NAMESPACE` và `AZURE_SERVICEBUS_QUEUE`. `servicebus_client` ưu tiên managed identity; connection string chỉ dùng khi cấu hình rõ.
- Tên namespace không được kết thúc bằng `-sb` (Azure trả `NamespaceUnavailable`).
- Worker khởi chạy bằng `worker.py` ở gốc repo vì `az containerapp create --command` hiểu `-m` là tham số của az.

## Xử lý tin nhắn trong worker
| Tình huống | Hành động |
|---|---|
| Xử lý xong | `complete_message` |
| JSON hỏng, thiếu trường (`ValueError`, `KeyError`) | `dead_letter_message(reason="invalid-event")`: không bao giờ xử lý được nên không thử lại |
| Lỗi khác (database tạm dừng, mạng) | `abandon_message`: Service Bus giao lại, tối đa 10 lần rồi vào dead-letter |
| Mất kết nối Service Bus | Ghi log, đợi 10 giây rồi kết nối lại |

Giao lại an toàn vì `repo.add_notification` chỉ trả `True` khi tạo mới: không có thông báo hay email trùng. Giữ tính chất này khi sửa `worker.py`.

## Thông báo không đến: kiểm tra theo thứ tự
1. Revision worker đang chạy: `az containerapp revision list -n <tiền-tố>-worker -g rg-chungtu --query "[?properties.active].{n:name, s:properties.runningState}" -o tsv`.
2. Log worker có `Worker Service Bus bắt đầu` và `Đã xử lý sự kiện` (xem log: skill `azure-operations`).
3. Đếm tin nhắn: `az servicebus queue show -g rg-chungtu --namespace-name <tiền-tố>-bus -n chungtu-events --query countDetails`. `activeMessageCount` tăng dần nghĩa là worker không nhận; `deadLetterMessageCount` > 0 nghĩa là có sự kiện hỏng hoặc lỗi lặp lại 10 lần.
4. Xem nội dung dead-letter: portal → namespace → queue → **Service Bus Explorer** → Dead-letter → Peek. Vì đã tắt local auth, tài khoản của bạn cần vai trò **Azure Service Bus Data Receiver** (hoặc Data Owner) trên namespace.
5. Log web có `Không phát được sự kiện`: web không gửi được (thiếu Data Sender hoặc sai namespace).
6. Người nhận đúng chưa: trưởng bộ phận phải **cùng bộ phận** với người nộp và đang hoạt động (`worker.recipients`).

## Test
Không gọi Service Bus thật. Publisher và client được mock trong `tests/test_azure.py`; `worker.handle_event` có test thuần (gửi email một lần, giao lại không tạo bản sao, lỗi email chỉ ghi log).
