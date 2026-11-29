// Xem lại tệp ngay khi chọn ở trang nộp chứng từ, trước khi bấm Nộp.
// PDF và ảnh dựng ngay trong trình duyệt bằng trình xem của trang chi tiết (viewer.js); tệp không được
// gửi đi đâu cho tới khi bấm Nộp. DOCX/XLSX cần máy chủ chuyển đổi nên chỉ hiện tên và dung lượng.
// Viết ở file riêng vì CSP của ứng dụng không cho phép script nội tuyến.
const input = document.querySelector("input[type=file][data-preview]");
const box = document.querySelector("[data-viewer][data-local]");

if (input && box) {
  const KINDS = { pdf: "pdf", png: "image", jpg: "image", jpeg: "image" };
  const name = box.querySelector("[data-file-name]");
  const meta = box.querySelector("[data-file-meta]");
  const note = document.querySelector("[data-preview-note]");
  const maxBytes = Number(input.dataset.maxBytes) || Infinity;

  const size = (bytes) => (bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(bytes / 1024)) + " KB");
  const hide = (message) => {
    box.hidden = true;
    note.textContent = message || "";
    note.hidden = !message;
  };

  input.addEventListener("change", () => {
    const file = input.files[0];
    if (!file) return hide();
    const ext = file.name.split(".").pop().toLowerCase();
    if (file.size > maxBytes) {
      return hide(`Tệp ${size(file.size)} vượt giới hạn ${size(maxBytes)}, hệ thống sẽ từ chối khi nộp.`);
    }
    const kind = KINDS[ext];
    if (!kind) {
      return hide(`${file.name} (${size(file.size)}): định dạng ${ext.toUpperCase()} chỉ xem được sau khi nộp.`);
    }
    note.hidden = true;
    name.textContent = file.name;
    meta.textContent = `${kind === "pdf" ? "PDF" : "Ảnh"} · ${size(file.size)} · chưa nộp`;
    box.hidden = false;
    box.dispatchEvent(new CustomEvent("viewer:open", { detail: { kind, file, title: file.name } }));
  });
}
