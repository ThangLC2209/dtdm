// Ô tiền ở trang Nộp chứng từ: chèn dấu chấm hàng nghìn khi gõ và hiện ngay tiền thuế, tổng thanh toán, số tiền bằng chữ.
// Máy chủ (routes.parse_amount) bỏ dấu chấm trước khi kiểm tra và tự tính lại mọi con số, nên phần này chỉ để xem trước.

const DIGITS = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"];
const GROUPS = ["", "nghìn", "triệu", "tỷ", "nghìn tỷ"];

// Cùng thuật toán với accounting._read_group / amount_in_words để chữ hiển thị khớp trang chi tiết
function readGroup(number, full) {
  const hundreds = Math.floor(number / 100), tens = Math.floor(number / 10) % 10, units = number % 10;
  const words = [];
  if (hundreds || full) words.push(DIGITS[hundreds], "trăm");
  if (tens === 0) {
    if (units && words.length) words.push("linh");
  } else if (tens === 1) {
    words.push("mười");
  } else {
    words.push(DIGITS[tens], "mươi");
  }
  if (units) {
    if (units === 1 && tens >= 2) words.push("mốt");
    else if (units === 5 && tens >= 1) words.push("lăm");
    else words.push(DIGITS[units]);
  }
  return words;
}

export function amountInWords(amount) {
  if (amount === 0) return "Không đồng";
  const groups = [];
  while (amount) {
    groups.push(amount % 1000);
    amount = Math.floor(amount / 1000);
  }
  const words = [];
  for (let i = groups.length - 1; i >= 0; i--) {
    if (groups[i] === 0) continue;
    words.push(...readGroup(groups[i], words.length > 0));
    if (GROUPS[i]) words.push(GROUPS[i]);
  }
  const text = words.join(" ") + " đồng";
  return text[0].toUpperCase() + text.slice(1);
}

export const groupDigits = (n) => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ".");

// Làm tròn tới đồng như accounting.py: (tiền * thuế suất + 50) // 100
export const vatAmount = (amount, rate) => Math.floor((amount * rate + 50) / 100);

function setup(input) {
  const form = input.form;
  const rateSelect = form.querySelector("select[name=vat_rate]");
  const summary = form.querySelector("[data-money-summary]");

  function render() {
    const digits = input.value.replace(/\D/g, "");
    summary.replaceChildren();
    if (!digits) return;
    const amount = Number(digits);
    const rate = rateSelect && rateSelect.value !== "" ? Number(rateSelect.value) : null;
    const vat = rate === null ? 0 : vatAmount(amount, rate);
    const lines = rate === null
      ? [`Tổng thanh toán: ${groupDigits(amount)} ₫ (không áp dụng thuế GTGT)`]
      : [`Tiền thuế ${rate}%: ${groupDigits(vat)} ₫ · Tổng thanh toán: ${groupDigits(amount + vat)} ₫`];
    lines.push(`Bằng chữ: ${amountInWords(amount + vat)}`);
    for (const text of lines) {
      const span = document.createElement("span");
      span.textContent = text;
      summary.append(span);
    }
  }

  input.addEventListener("input", () => {
    // Giữ con trỏ sau đúng số chữ số đã gõ khi chèn lại dấu chấm
    const caret = input.selectionStart ?? input.value.length;
    const digitsBefore = input.value.slice(0, caret).replace(/\D/g, "").length;
    const digits = input.value.replace(/\D/g, "").replace(/^0+(?=\d)/, "").slice(0, 13);
    input.value = digits ? groupDigits(digits) : "";
    let pos = 0, seen = 0;
    while (pos < input.value.length && seen < digitsBefore) {
      if (/\d/.test(input.value[pos])) seen++;
      pos++;
    }
    input.setSelectionRange(pos, pos);
    render();
  });
  if (rateSelect) rateSelect.addEventListener("change", render);
  // Giá trị cũ khi form bị trả lại vì lỗi
  const initial = input.value.replace(/\D/g, "");
  if (initial) input.value = groupDigits(initial);
  render();
}

if (typeof document !== "undefined") {
  document.querySelectorAll("input[data-money]").forEach(setup);
}
