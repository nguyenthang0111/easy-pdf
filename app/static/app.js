"use strict";

const MM = 72 / 25.4; // 1 mm tính bằng pt
const A4_WIDTH = 595.32;
const A4_HEIGHT = 841.92;
const DEFAULT_WIDTH = 90;
const SNAP = 3; // pt: bấm gần vạch có sẵn thì dùng vạch đó
const TOUCH_SNAP = 14; // px: ngón tay kém chính xác hơn chuột
const MAX_BYTES = 50 * 1024 * 1024;

const $ = (id) => document.getElementById(id);

// lines: [{x, manual, selected, width (pt), unit}]
const state = { doc: null, lines: [], resultId: null, resultPage: 1, busy: false, version: 0 };

const round = (value, digits = 2) => Number(value.toFixed(digits));

function showError(text) {
  $("message").textContent = text || "";
  $("message").hidden = !text;
  if (text) $("message").scrollIntoView({ block: "nearest" });
}

async function api(url, options) {
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new Error("Không kết nối được máy chủ.");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = body && typeof body.detail === "string" ? body.detail : null;
    if (response.status === 413) throw new Error(detail || "Tệp vượt quá giới hạn 50 MB.");
    throw new Error(detail || `Lỗi máy chủ (${response.status}).`);
  }
  return body;
}

function setBusy(busy) {
  state.busy = busy;
  $("file").disabled = busy;
  updateSummary();
}

// Thay đổi thiết lập làm kết quả cũ không còn đúng.
function discardResult() {
  state.version += 1;
  state.resultId = null;
  $("result").hidden = true;
}

/* ---------- Tải lên ---------- */

async function upload(file) {
  if (state.busy || !file) return;
  showError("");
  if (!/\.pdf$/i.test(file.name) && file.type !== "application/pdf") {
    showError("Hãy chọn một file PDF.");
    return;
  }
  if (file.size > MAX_BYTES) {
    showError("Tệp vượt quá giới hạn 50 MB.");
    return;
  }
  const form = new FormData();
  form.append("file", file);
  const dropText = $("dropzone").innerHTML;
  $("dropzone").textContent = "Đang tải lên và phân tích…";
  setBusy(true);
  try {
    const doc = await api("api/upload", { method: "POST", body: form });
    state.doc = doc;
    state.lines = doc.vlines.map((x) => makeLine(x, false));
    discardResult();
    $("preview").src = `api/preview/${doc.id}/1?scale=2`;
    $("edit-original").href = `editor.html?id=${doc.id}`;
    $("header-enabled").checked = doc.header_height > 0;
    $("header-height").value = doc.header_height;
    $("header-height").max = Math.floor(doc.height - 1);
    $("workspace").hidden = false;
    $("dropzone").hidden = true;
    if (!doc.vlines.length) {
      showError("Không phát hiện được đường kẻ dọc. Hãy bấm lên ảnh để thêm vạch thủ công.");
    }
    renderLines();
    renderCuts();
  } catch (error) {
    showError(error.message);
  } finally {
    $("dropzone").innerHTML = dropText;
    setBusy(false);
  }
}

/* ---------- Vạch và điểm chèn ---------- */

function makeLine(x, manual) {
  return { x, manual, selected: manual, width: DEFAULT_WIDTH, unit: "pt" };
}

function toggleLine(line) {
  if (state.busy) return;
  if (line.manual && line.selected) {
    state.lines.splice(state.lines.indexOf(line), 1);
  } else {
    line.selected = !line.selected;
  }
  discardResult();
  renderLines();
  renderCuts();
}

function renderLines() {
  const overlay = $("overlay");
  overlay.replaceChildren();
  state.lines.sort((a, b) => a.x - b.x);
  state.lines.forEach((line, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "vline" + (line.manual ? " manual" : "") + (line.selected ? " selected" : "");
    button.style.left = `${(line.x / state.doc.width) * 100}%`;
    button.title = `Vạch ${index + 1} — x = ${line.x} pt`;
    button.setAttribute("aria-pressed", String(line.selected));
    const label = document.createElement("span");
    label.textContent = index + 1;
    // So le nhãn để các vạch sát nhau không che nhau.
    label.style.top = `${2 + (index % 2) * 22}px`;
    button.append(label);
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      toggleLine(line);
    });
    overlay.append(button);
  });
  const guide = document.createElement("div");
  guide.id = "header-guide";
  overlay.append(guide);
  updateHeaderGuide();
}

function updateHeaderGuide() {
  const guide = $("header-guide");
  if (!guide || !state.doc) return;
  const height = Number($("header-height").value) || 0;
  guide.hidden = !$("header-enabled").checked || height <= 0;
  guide.style.top = `${(height / state.doc.height) * 100}%`;
}

$("overlay").addEventListener("click", (event) => {
  if (state.busy || !state.doc) return;
  const box = $("overlay").getBoundingClientRect();
  const x = round(((event.clientX - box.left) / box.width) * state.doc.width, 1);
  if (x <= 0 || x >= state.doc.width) return;
  const touchSnap = window.matchMedia("(pointer: coarse)").matches
    ? (TOUCH_SNAP * state.doc.width) / box.width : 0;
  const near = state.lines.find((line) => Math.abs(line.x - x) <= Math.max(SNAP, touchSnap));
  if (near) {
    toggleLine(near);
    return;
  }
  state.lines.push(makeLine(x, true));
  discardResult();
  renderLines();
  renderCuts();
});

function renderCuts() {
  const list = $("cuts");
  list.replaceChildren();
  state.lines.forEach((line, index) => {
    if (!line.selected) return;
    const item = document.createElement("li");

    const name = document.createElement("span");
    name.className = "name";
    name.textContent = `Vạch ${index + 1}${line.manual ? " (thủ công)" : ""} · x = ${line.x} pt`;

    const input = document.createElement("input");
    input.type = "number";
    input.step = "any";
    input.min = "0.1";
    input.required = true;
    input.setAttribute("aria-label", `Độ rộng cột trống tại vạch ${index + 1}`);
    input.value = round(line.unit === "mm" ? line.width / MM : line.width);
    input.addEventListener("input", () => {
      const value = Number(input.value);
      line.width = value * (line.unit === "mm" ? MM : 1);
      discardResult();
      updateSummary();
    });

    const unit = document.createElement("select");
    unit.setAttribute("aria-label", "Đơn vị");
    for (const name of ["pt", "mm"]) unit.add(new Option(name, name));
    unit.value = line.unit;
    unit.addEventListener("change", () => {
      line.unit = unit.value; // độ rộng thật không đổi, chỉ đổi cách hiển thị
      renderCuts();
    });

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "button small";
    remove.textContent = "Bỏ";
    remove.addEventListener("click", () => toggleLine(line));

    item.append(name, input, unit, remove);
    list.append(item);
  });
  updateSummary();
}

const selectedLines = () => state.lines.filter((line) => line.selected);
const validWidth = (width) => Number.isFinite(width) && width > 0 && width <= 2000;

function updateSummary() {
  if (!state.doc) return;
  const cuts = selectedLines();
  const valid = cuts.every((line) => validWidth(line.width));
  $("no-cuts").hidden = cuts.length > 0;
  $("create").disabled = $("study").disabled = state.busy || cuts.length === 0 || !valid;

  const width = state.doc.width + cuts.reduce((sum, l) => sum + (validWidth(l.width) ? l.width : 0), 0);
  const height = state.doc.height;
  const describe = (w, h) => `${round(w)} × ${round(h)} pt (${round(w / MM, 1)} × ${round(h / MM, 1)} mm)`;
  const fit = $("fit-a4").checked;
  let text = `Trang kết quả: ${describe(width, height)}`;
  if (fit) {
    const options = [[A4_WIDTH, A4_HEIGHT], [A4_HEIGHT, A4_WIDTH]].map(([w, h]) => ({
      w, h, scale: Math.min(w / width, h / height),
    }));
    const best = options[0].scale >= options[1].scale ? options[0] : options[1];
    const percent = Math.round(Math.min(1, best.scale) * 100);
    text = `Trang kết quả: A4 ${best.w > best.h ? "ngang" : "dọc"}, nội dung thu còn ${percent}%`;
  }
  $("size-info").textContent = text;
  // So với A4 cùng chiều với trang gốc; sai số 1 pt.
  const limit = state.doc.width > state.doc.height ? A4_HEIGHT : A4_WIDTH;
  $("size-warning").hidden = fit || width <= limit + 1;
}

for (const id of ["header-enabled", "header-height", "fit-a4"]) {
  $(id).addEventListener("input", () => {
    discardResult();
    updateHeaderGuide();
    updateSummary();
  });
}

/* ---------- Tạo PDF ---------- */

// study = true: tạo xong thì vào thẳng trang viết trên bản đã có cột trống.
async function createPdf(study) {
  showError("");
  discardResult();
  const version = state.version;
  const heightText = $("header-height").value;
  const body = {
    id: state.doc.id,
    cuts: selectedLines().map((line) => ({ x: line.x, width: round(line.width, 4) })),
    header_band: {
      enabled: $("header-enabled").checked,
      height: heightText === "" ? null : Number(heightText),
    },
    fit_a4: $("fit-a4").checked,
  };
  const bar = $("progress-bar");
  bar.removeAttribute("value");
  $("progress-text").textContent = "Đang chuẩn bị…";
  $("progress").hidden = false;
  setBusy(true);
  try {
    const { result_id: id } = await api("api/process", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    for (;;) {
      const job = await api(`api/progress/${id}`);
      if (job.status === "error") throw new Error(job.error);
      if (job.total) {
        bar.max = job.total;
        bar.value = job.done;
        $("progress-text").textContent = `Đang xử lý trang ${job.done}/${job.total}`;
      }
      if (job.status === "done") break;
      await new Promise((resolve) => setTimeout(resolve, 300));
    }
    // Người dùng đổi thiết lập trong lúc chờ thì bỏ qua kết quả này.
    if (version !== state.version) return;
    if (study) {
      // col: vị trí cột trống đầu tiên, để điện thoại phóng thẳng vào đó.
      const first = [...body.cuts].sort((a, b) => a.x - b.x)[0];
      const column = body.fit_a4 ? "" : `&col=${first.x}:${first.width}`;
      location.assign(`editor.html?id=${id}${column}`);
      return;
    }
    state.resultId = id;
    $("download").href = `api/result/${id}`;
    showResultPage(1);
    $("result").hidden = false;
    $("result").scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (error) {
    showError(error.message);
  } finally {
    $("progress").hidden = true;
    setBusy(false);
  }
}

function showResultPage(page) {
  state.resultPage = Math.min(Math.max(page, 1), state.doc.pages);
  $("result-image").src = `api/result-preview/${state.resultId}/${state.resultPage}?scale=1.5`;
  $("page-label").textContent = `Trang ${state.resultPage}/${state.doc.pages}`;
  $("prev").disabled = state.resultPage === 1;
  $("next").disabled = state.resultPage === state.doc.pages;
}

$("study").addEventListener("click", () => createPdf(true));
$("create").addEventListener("click", () => createPdf(false));
$("prev").addEventListener("click", () => showResultPage(state.resultPage - 1));
$("next").addEventListener("click", () => showResultPage(state.resultPage + 1));
$("preview").addEventListener("error", () => showError("Không tải được ảnh xem trước."));

/* ---------- Kéo thả ---------- */

$("file").addEventListener("change", (event) => {
  upload(event.target.files[0]);
  event.target.value = "";
});

let dragDepth = 0;
const hasFiles = (event) => event.dataTransfer && event.dataTransfer.types.includes("Files");

window.addEventListener("dragenter", (event) => {
  if (!hasFiles(event)) return;
  event.preventDefault();
  dragDepth += 1;
  document.body.classList.add("dragging");
});
window.addEventListener("dragover", (event) => {
  if (hasFiles(event)) event.preventDefault();
});
window.addEventListener("dragleave", (event) => {
  if (!hasFiles(event)) return;
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) document.body.classList.remove("dragging");
});
window.addEventListener("drop", (event) => {
  if (!hasFiles(event)) return;
  event.preventDefault();
  dragDepth = 0;
  document.body.classList.remove("dragging");
  upload(event.dataTransfer.files[0]);
});
