// Hỏi xác nhận trước khi gửi biểu mẫu: thuộc tính data-confirm đặt trên nút bấm (áp dụng riêng cho
// nút đó) hoặc trên cả biểu mẫu (ví dụ hủy chứng từ, gỡ liên kết tài khoản Microsoft).
// Viết ở file riêng vì CSP của ứng dụng không cho phép script nội tuyến.
document.addEventListener("submit", (event) => {
  const source = event.submitter && event.submitter.dataset.confirm ? event.submitter : event.target;
  const message = source.dataset && source.dataset.confirm;
  if (message && !window.confirm(message)) event.preventDefault();
});
