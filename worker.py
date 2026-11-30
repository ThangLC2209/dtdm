"""Điểm khởi chạy worker Service Bus trên Azure: python worker.py (tương đương python -m app.servicebus_worker).

Container Apps nhận lệnh qua `az containerapp create --command`, mà az hiểu "-m" là tham số của chính nó,
nên dùng tệp này để lệnh khởi chạy không có đối số bắt đầu bằng dấu gạch.
"""
from app.servicebus_worker import run

if __name__ == "__main__":
    run()
