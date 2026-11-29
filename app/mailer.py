"""Gửi email: thông báo chứng từ và liên kết đặt lại mật khẩu.

Ba chế độ, chọn bằng MAIL_BACKEND:
- none:    không gửi email (mặc định khi chạy cloud nếu chưa cấu hình). Tính năng quên mật khẩu tắt.
- console: chỉ ghi nội dung email ra log, dùng khi chạy thử trên máy. Bị chặn khi chạy cloud vì
           log sẽ chứa liên kết đặt lại mật khẩu.
- acs:     Azure Communication Services Email. Xác thực bằng chuỗi kết nối (secret trong Key Vault)
           hoặc bằng managed identity qua ACS_EMAIL_ENDPOINT.

`send` chỉ gửi yêu cầu tới dịch vụ rồi trả về, không chờ email tới hộp thư người nhận.
Người gọi tự bắt lỗi: gửi email hỏng không được làm hỏng thao tác nghiệp vụ.
"""
from __future__ import annotations

from .services import log

MAIL_BACKENDS = ("none", "console", "acs")


class ConsoleMailer:
    def send(self, to: str, subject: str, body: str) -> None:
        log("INFO", "Email (console, không gửi thật)", to=to, subject=subject, body=body)


class AcsMailer:
    def __init__(self, sender: str, connection_string: str | None = None,
                 endpoint: str | None = None):
        if not sender:
            raise ValueError("Cần cấu hình MAIL_SENDER (địa chỉ gửi đã xác minh trong ACS).")
        if not (connection_string or endpoint):
            raise ValueError("Cần ACS_EMAIL_CONNECTION_STRING hoặc ACS_EMAIL_ENDPOINT.")
        self.sender = sender
        self._connection_string = connection_string
        self._endpoint = endpoint
        self._client = None

    def _get_client(self):
        if self._client is None:
            from azure.communication.email import EmailClient
            if self._connection_string:
                self._client = EmailClient.from_connection_string(self._connection_string)
            else:
                from .backends.azure import _credential
                self._client = EmailClient(self._endpoint, _credential())
        return self._client

    def send(self, to: str, subject: str, body: str) -> None:
        message = {
            "senderAddress": self.sender,
            "recipients": {"to": [{"address": to}]},
            "content": {"subject": subject, "plainText": body},
        }
        self._get_client().begin_send(message)


def build_mailer(config: dict):
    """Trả về đối tượng gửi email theo cấu hình, hoặc None khi tắt gửi email."""
    kind = config.get("MAIL_BACKEND", "none")
    if kind == "none":
        return None
    if kind == "console":
        return ConsoleMailer()
    if kind == "acs":
        return AcsMailer(config.get("MAIL_SENDER") or "",
                         config.get("ACS_EMAIL_CONNECTION_STRING") or None,
                         config.get("ACS_EMAIL_ENDPOINT") or None)
    raise ValueError(f"MAIL_BACKEND không hợp lệ: {kind!r} (chọn một trong {', '.join(MAIL_BACKENDS)}).")
