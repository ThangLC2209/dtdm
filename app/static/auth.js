// Thêm nút "Hiện/Ẩn" cho các ô mật khẩu có thuộc tính data-reveal.
// Viết ở file riêng vì CSP của ứng dụng không cho phép script nội tuyến.
document.querySelectorAll("input[type=password][data-reveal]").forEach((input) => {
  const wrap = document.createElement("span");
  wrap.className = "pw-field";
  input.parentNode.insertBefore(wrap, input);
  wrap.appendChild(input);

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "pw-toggle";
  btn.textContent = "Hiện";
  btn.setAttribute("aria-label", "Hiện mật khẩu");
  btn.setAttribute("aria-pressed", "false");
  btn.addEventListener("click", () => {
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    btn.textContent = show ? "Ẩn" : "Hiện";
    btn.setAttribute("aria-label", show ? "Ẩn mật khẩu" : "Hiện mật khẩu");
    btn.setAttribute("aria-pressed", String(show));
    input.focus();
  });
  wrap.appendChild(btn);
});
