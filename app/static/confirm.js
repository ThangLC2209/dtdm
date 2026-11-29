// Hỏi xác nhận trước khi gửi biểu mẫu có thuộc tính data-confirm (ví dụ hủy chứng từ).
// Viết ở file riêng vì CSP của ứng dụng không cho phép script nội tuyến.
document.addEventListener("submit", (event) => {
  const message = event.target.dataset && event.target.dataset.confirm;
  if (message && !window.confirm(message)) event.preventDefault();
});
