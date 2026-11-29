// Trình xem trước tệp chứng từ trên trang chi tiết.
// - PDF: dựng bằng pdf.js (kèm trong static/vendor), cuộn liên tục, dựng từng trang khi cần.
// - Ảnh: vẽ lên canvas để phóng to và xoay.
// - DOCX/XLSX: máy chủ chuyển sang HTML đã lọc, hiển thị trong iframe sandbox (không chạy script).
// Trang nộp chứng từ dùng lại trình xem này cho tệp vừa chọn (chưa lưu): khung có thuộc tính data-local,
// không tự tải; newdoc-preview.js gửi sự kiện "viewer:open" kèm đối tượng File, tệp không rời trình duyệt.
// Không dùng script nội tuyến vì CSP chỉ cho phép script cùng nguồn.

const root = document.querySelector("[data-viewer]");
if (root) start(root);

class ViewerError extends Error {}

function start(root) {
  let kind = root.dataset.kind;
  const src = root.dataset.src;
  let local = null; // File người dùng vừa chọn ở trang nộp chứng từ (chỉ PDF và ảnh)
  const $ = (selector) => root.querySelector(selector);
  const stage = $("[data-stage]");
  const content = $("[data-content]");
  const status = $("[data-status]");
  const errorBox = $("[data-error]");
  const errorText = $("[data-error-text]");
  const tools = $("[data-tools]");
  const zoomLabel = $("[data-zoom-label]");
  const pageInput = $("[data-page]");
  const pagesLabel = $("[data-pages]");
  const buttons = tools.querySelectorAll("[data-act]");

  const ZOOM_STEPS = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 3, 4];
  const state = { zoom: 1, rotation: 0, page: 1, pages: 1 };
  let engine = null;
  let booting = 0;

  // Chỉ hiện các nhóm nút phù hợp với loại tệp
  function applyKind() {
    tools.querySelectorAll("[data-only]").forEach((group) => {
      group.hidden = !group.dataset.only.split(" ").includes(kind);
    });
    tools.hidden = false;
  }
  applyKind();

  function setBusy(message) {
    status.querySelector("[data-status-text]").textContent = message;
    status.hidden = false;
    errorBox.hidden = true;
  }

  function setReady() {
    status.hidden = true;
    errorBox.hidden = true;
    buttons.forEach((button) => { button.disabled = false; });
    pageInput.disabled = kind !== "pdf";
    updateControls();
  }

  function showError(message) {
    status.hidden = true;
    errorText.textContent = message;
    errorBox.hidden = false;
    content.replaceChildren();
    buttons.forEach((button) => { button.disabled = button.dataset.act !== "fullscreen"; });
    pageInput.disabled = true;
  }

  function updateControls() {
    zoomLabel.textContent = Math.round(state.zoom * 100) + "%";
    pageInput.value = state.page;
    pageInput.max = state.pages;
    pagesLabel.textContent = kind === "pdf" ? state.pages : "–";
    const set = (act, disabled) => {
      const button = tools.querySelector(`[data-act="${act}"]`);
      if (button) button.disabled = disabled;
    };
    set("prev", state.page <= 1);
    set("next", state.page >= state.pages);
    set("zoom-out", state.zoom <= ZOOM_STEPS[0]);
    set("zoom-in", state.zoom >= ZOOM_STEPS[ZOOM_STEPS.length - 1]);
  }

  // ------------------------------------------------------------------ tải dữ liệu
  function messageForStatus(code) {
    if (code === 401 || code === 403) return "Bạn không có quyền xem tệp này.";
    if (code === 409) return "Tệp đang được quét virus. Hãy thử lại sau ít phút.";
    if (code === 423) return "Tệp bị chặn vì quét virus phát hiện mã độc hoặc không quét được.";
    if (code === 404) return "Không tìm thấy tệp hoặc phiên bản này.";
    if (code === 502) return "Không đọc được tệp từ kho lưu trữ. Hãy thử lại sau.";
    return `Máy chủ gặp lỗi (mã ${code}). Hãy thử lại sau.`;
  }

  async function load(url) {
    let response;
    try {
      response = await fetch(url, { credentials: "same-origin" });
    } catch (error) {
      throw new ViewerError("Không kết nối được máy chủ. Hãy kiểm tra mạng và thử lại.");
    }
    // Phiên hết hạn: máy chủ chuyển sang trang đăng nhập (HTML), không phải tệp
    if (response.redirected) throw new ViewerError("Phiên đăng nhập đã hết hạn. Hãy tải lại trang để đăng nhập.");
    if (!response.ok) throw new ViewerError(messageForStatus(response.status));
    return response;
  }

  // ------------------------------------------------------------------ ảnh
  async function openImage() {
    const blob = local || await (await load(src)).blob();
    let bitmap;
    try {
      bitmap = await createImageBitmap(blob);
    } catch (error) {
      throw new ViewerError("Tệp ảnh bị hỏng hoặc trình duyệt không đọc được.");
    }
    const canvas = document.createElement("canvas");
    canvas.className = "viewer-canvas";
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", root.dataset.title);
    content.replaceChildren(canvas);

    function draw() {
      const turned = state.rotation % 180 !== 0;
      const width = turned ? bitmap.height : bitmap.width;
      const height = turned ? bitmap.width : bitmap.height;
      // Mức 100% là vừa chiều ngang khung, không phóng quá kích thước gốc
      const scale = Math.min(1, (stage.clientWidth - 32) / width) * state.zoom;
      const cssWidth = width * scale;
      const cssHeight = height * scale;
      const ratio = Math.min(window.devicePixelRatio || 1, 2, 8192 / Math.max(cssWidth, cssHeight));
      canvas.width = Math.max(1, Math.round(cssWidth * ratio));
      canvas.height = Math.max(1, Math.round(cssHeight * ratio));
      canvas.style.width = cssWidth + "px";
      canvas.style.height = cssHeight + "px";
      const context = canvas.getContext("2d");
      context.save();
      context.translate(canvas.width / 2, canvas.height / 2);
      context.rotate((state.rotation * Math.PI) / 180);
      context.scale(scale * ratio, scale * ratio);
      context.drawImage(bitmap, -bitmap.width / 2, -bitmap.height / 2);
      context.restore();
    }
    draw();
    return { relayout: draw, goto() {}, dispose() { bitmap.close(); } };
  }

  // ------------------------------------------------------------------ PDF
  async function openPdf() {
    const data = new Uint8Array(await (local ? local.arrayBuffer() : (await load(src)).arrayBuffer()));
    const pdfjs = await import(root.dataset.pdfjs);
    pdfjs.GlobalWorkerOptions.workerSrc = root.dataset.worker;
    let pdf;
    try {
      // isEvalSupported=false: không cho pdf.js tạo hàm bằng eval khi xử lý phông chữ trong tệp
      pdf = await pdfjs.getDocument({ data, isEvalSupported: false, enableXfa: false }).promise;
    } catch (error) {
      if (error && error.name === "PasswordException") {
        throw new ViewerError("Tệp PDF được bảo vệ bằng mật khẩu nên không xem trước được. Hãy tải xuống.");
      }
      throw new ViewerError("Tệp PDF bị hỏng hoặc không đọc được.");
    }
    state.pages = pdf.numPages;

    const first = await pdf.getPage(1);
    const sizes = new Map(); // số trang -> kích thước ở tỉ lệ 1 (đã tính xoay)
    const baseSize = (page) => {
      const view = page.getViewport({ scale: 1, rotation: (page.rotate + state.rotation) % 360 });
      return { width: view.width, height: view.height };
    };
    sizes.set(1, baseSize(first));

    const wrap = document.createElement("div");
    wrap.className = "pdf-pages";
    const pages = [];
    for (let number = 1; number <= pdf.numPages; number += 1) {
      const element = document.createElement("div");
      element.className = "pdf-page";
      element.dataset.page = number;
      wrap.append(element);
      pages.push({ element, number, task: null, promise: null });
    }
    content.replaceChildren(wrap);

    let generation = 0;
    const fitScale = () => Math.max(0.1, (stage.clientWidth - 32) / sizes.get(1).width);

    function placeholder(entry) {
      const size = sizes.get(entry.number) || sizes.get(1);
      const scale = fitScale() * state.zoom;
      entry.element.style.width = Math.floor(size.width * scale) + "px";
      entry.element.style.height = Math.floor(size.height * scale) + "px";
    }

    // Mỗi trang chỉ dựng một lần cho mỗi lần bố cục; gọi lại trả về chính lượt đang chạy
    function renderPage(entry) {
      if (!entry.promise) entry.promise = drawPage(entry);
      return entry.promise;
    }

    async function drawPage(entry) {
      const mine = generation;
      try {
        const page = await pdf.getPage(entry.number);
        if (mine !== generation) return;
        sizes.set(entry.number, baseSize(page));
        const scale = fitScale() * state.zoom;
        const viewport = page.getViewport({ scale, rotation: (page.rotate + state.rotation) % 360 });
        const ratio = Math.min(window.devicePixelRatio || 1, 2, Math.sqrt(16e6 / (viewport.width * viewport.height)));
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.floor(viewport.width * ratio));
        canvas.height = Math.max(1, Math.floor(viewport.height * ratio));
        canvas.style.width = Math.floor(viewport.width) + "px";
        canvas.style.height = Math.floor(viewport.height) + "px";
        entry.element.style.width = canvas.style.width;
        entry.element.style.height = canvas.style.height;
        entry.task = page.render({
          canvasContext: canvas.getContext("2d"),
          viewport,
          transform: ratio !== 1 ? [ratio, 0, 0, ratio, 0, 0] : null,
        });
        await entry.task.promise;
        if (mine !== generation) return;
        entry.element.replaceChildren(canvas);
      } catch (error) {
        if (error && error.name === "RenderingCancelledException") return;
        if (mine === generation) {
          entry.element.textContent = "Không hiển thị được trang này.";
          entry.element.classList.add("is-failed");
        }
      }
    }

    const observer = new IntersectionObserver((records) => {
      records.forEach((record) => {
        if (record.isIntersecting) renderPage(pages[Number(record.target.dataset.page) - 1]);
      });
    }, { root: stage, rootMargin: "800px 0px" });

    let sizedFor = state.rotation;
    function relayout() {
      generation += 1;
      if (sizedFor !== state.rotation) {
        // Xoay đổi chiều rộng/cao: kích thước đã nhớ không còn đúng, trang 1 tính lại ngay
        sizedFor = state.rotation;
        sizes.clear();
        sizes.set(1, baseSize(first));
      }
      const ratio = stage.scrollTop / Math.max(1, content.scrollHeight);
      pages.forEach((entry) => {
        if (entry.task) entry.task.cancel();
        entry.task = null;
        entry.promise = null;
        entry.element.replaceChildren();
        entry.element.classList.remove("is-failed");
        placeholder(entry);
        observer.unobserve(entry.element);
        observer.observe(entry.element);
      });
      stage.scrollTop = ratio * content.scrollHeight;
    }

    // Trang hiện tại: trang cuối cùng có mép trên nằm trong 1/3 phía trên của khung nhìn
    let ticking = false;
    function trackPage() {
      ticking = false;
      const probe = stage.scrollTop + stage.clientHeight / 3;
      let current = 1;
      for (const entry of pages) {
        if (entry.element.offsetTop <= probe) current = entry.number; else break;
      }
      if (current !== state.page) { state.page = current; updateControls(); }
    }
    const onScroll = () => { if (!ticking) { ticking = true; requestAnimationFrame(trackPage); } };
    stage.addEventListener("scroll", onScroll, { passive: true });

    function goto(number) {
      const target = Math.min(Math.max(1, Number(number) || 1), pdf.numPages);
      state.page = target;
      stage.scrollTo({ top: pages[target - 1].element.offsetTop - 12, behavior: "auto" });
      updateControls();
    }

    relayout();
    await renderPage(pages[0]); // giữ vòng quay "đang tải" đến khi trang đầu hiện ra
    return {
      relayout, goto,
      dispose() {
        stage.removeEventListener("scroll", onScroll);
        observer.disconnect();
        pdf.destroy();
      },
    };
  }

  // ------------------------------------------------------------------ DOCX và XLSX
  function openHtml() {
    return new Promise((resolve) => {
      const frame = document.createElement("iframe");
      frame.className = "viewer-doc";
      frame.setAttribute("sandbox", ""); // không script, không form, không điều hướng
      frame.setAttribute("referrerpolicy", "no-referrer");
      frame.title = "Xem trước " + root.dataset.title;
      const box = document.createElement("div");
      box.className = "viewer-scale";
      const relayout = () => box.style.setProperty("--z", state.zoom);
      frame.addEventListener("load", () => resolve({ relayout, goto() {}, dispose() {} }), { once: true });
      frame.src = src;
      box.append(frame);
      content.replaceChildren(box);
      relayout();
    });
  }

  // ------------------------------------------------------------------ điều khiển
  async function boot() {
    const mine = ++booting;
    if (engine) { engine.dispose(); engine = null; }
    state.page = 1;
    setBusy("Đang tải bản xem trước…");
    try {
      const opener = { pdf: openPdf, image: openImage, docx: openHtml, xlsx: openHtml }[kind];
      const opened = await opener();
      if (mine !== booting) { opened.dispose(); return; }
      engine = opened;
      setReady();
    } catch (error) {
      if (mine !== booting) return;
      if (!(error instanceof ViewerError)) console.error("Lỗi trình xem trước", error);
      showError(error instanceof ViewerError ? error.message : "Không hiển thị được bản xem trước. Hãy thử tải xuống tệp.");
    }
  }

  function setZoom(value) {
    state.zoom = Math.min(ZOOM_STEPS[ZOOM_STEPS.length - 1], Math.max(ZOOM_STEPS[0], value));
    if (engine) engine.relayout();
    updateControls();
  }
  function stepZoom(direction) {
    const epsilon = 1e-9;
    const next = direction > 0
      ? ZOOM_STEPS.find((step) => step > state.zoom + epsilon)
      : [...ZOOM_STEPS].reverse().find((step) => step < state.zoom - epsilon);
    if (next !== undefined) setZoom(next);
  }

  // Toàn màn hình: dùng Fullscreen API; trình duyệt không hỗ trợ (iPhone) thì phủ kín cửa sổ
  function isFullscreen() { return document.fullscreenElement === root || root.classList.contains("is-expanded"); }
  function syncFullscreen() {
    const on = isFullscreen();
    $("[data-fs-on]").hidden = on;
    $("[data-fs-off]").hidden = !on;
    const label = on ? "Thoát toàn màn hình" : "Toàn màn hình";
    const button = $('[data-act="fullscreen"]');
    button.setAttribute("aria-label", label);
    button.title = label;
    if (engine) engine.relayout();
  }
  function expand() {
    root.classList.add("is-expanded");
    document.body.classList.add("viewer-open");
    syncFullscreen();
  }
  function toggleFullscreen() {
    if (isFullscreen()) {
      if (document.fullscreenElement) document.exitFullscreen();
      root.classList.remove("is-expanded");
      document.body.classList.remove("viewer-open");
      syncFullscreen();
    } else if (root.requestFullscreen) {
      root.requestFullscreen().catch(expand);
    } else {
      expand();
    }
  }
  document.addEventListener("fullscreenchange", syncFullscreen);

  tools.addEventListener("click", (event) => {
    const button = event.target.closest("[data-act]");
    if (!button || button.disabled) return;
    const actions = {
      "zoom-in": () => stepZoom(1),
      "zoom-out": () => stepZoom(-1),
      "zoom-reset": () => setZoom(1),
      rotate: () => { state.rotation = (state.rotation + 90) % 360; if (engine) engine.relayout(); },
      prev: () => engine && engine.goto(state.page - 1),
      next: () => engine && engine.goto(state.page + 1),
      fullscreen: toggleFullscreen,
    };
    (actions[button.dataset.act] || (() => {}))();
  });
  $('[data-act="retry"]').addEventListener("click", boot);
  pageInput.addEventListener("change", () => engine && engine.goto(pageInput.value));

  stage.addEventListener("keydown", (event) => {
    if (event.key === "+" || event.key === "=") stepZoom(1);
    else if (event.key === "-") stepZoom(-1);
    else if (event.key === "0") setZoom(1);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && root.classList.contains("is-expanded")) toggleFullscreen();
  });

  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => engine && engine.relayout(), 150);
  });

  // Trang nộp chứng từ: mở lại với tệp khác mỗi lần người dùng chọn tệp
  root.addEventListener("viewer:open", (event) => {
    kind = event.detail.kind;
    local = event.detail.file;
    root.dataset.kind = kind;
    root.dataset.title = event.detail.title;
    state.zoom = 1;
    state.rotation = 0;
    applyKind();
    boot();
  });

  buttons.forEach((button) => { button.disabled = !["fullscreen", "retry"].includes(button.dataset.act); });
  pageInput.disabled = true;
  if (src) boot(); // khung data-local chưa có tệp thì chờ sự kiện viewer:open
}
