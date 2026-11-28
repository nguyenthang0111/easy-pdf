"use strict";

// Phải khớp với app/annotate.py
const LINE_HEIGHT = 1.35;
const BASELINE = 1.05;
const NOTE_PADDING = 5;

const NOTE_WIDTH = 150;
const MARKER_OPACITY = 0.35;
const IMAGE_MAX_PIXELS = 1600; // cạnh dài nhất của ảnh được chèn
const DOUBLE_TAP_MS = 400;
const TAP_SLOP = 8; // px: di chuyển ít hơn thì vẫn tính là chạm
const MIN_ZOOM = 0.25;
const MAX_ZOOM = 5;
const PHONE_WIDTH = 600; // px
// Khi tắt "vẽ bằng ngón tay", ngón tay không dùng được các công cụ này (chỉ cuộn).
const DRAWING_TOOLS = new Set(["pen", "marker", "line", "rect", "ellipse", "eraser"]);
const COARSE = window.matchMedia("(pointer: coarse)").matches; // màn hình cảm ứng
const SWATCHES = ["#1d3fbf", "#d00000", "#111111", "#137a36", "#e8710a", "#7b2fbf", "#ffd600"];
const KEEPALIVE_MS = 10 * 60 * 1000;
const FONT_STACK = '"NoteLatin", "NoteJP", sans-serif';
const SVG = "http://www.w3.org/2000/svg";

const $ = (id) => document.getElementById(id);
const docId = new URLSearchParams(location.search).get("id") || "";
const layer = $("layer");

// Mỗi đối tượng là bất biến: khi sửa thì thay bằng đối tượng mới,
// nhờ vậy lịch sử hoàn tác chỉ cần chép nông.
const state = {
  doc: null,
  pages: {},          // {"1": [item, ...]}
  page: 1,
  zoom: 1,
  tool: "pen",
  selected: null,     // id
  undo: [],
  redo: [],
  gesture: null,      // thao tác kéo đang diễn ra
  editor: null,       // ô nhập chữ đang mở
  lastTap: null,      // {id, time}: để nhận ra nhấp đúp / chạm hai lần
  fingerDraws: true,  // false: ngón tay chỉ cuộn, vẽ bằng bút cảm ứng
  fingerChosen: false, // đã chọn (tự động hoặc bằng tay) thì không tự đổi nữa
};

const items = () => state.pages[state.page] || [];
const findItem = (id) => items().find((item) => item.id === id);
const newId = () => `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
const round = (value) => Math.round(value * 100) / 100;
const clamp = (value, low, high) => Math.min(Math.max(value, low), high);

function showError(text) {
  $("message").textContent = text || "";
  $("message").hidden = !text;
}

/* ---------- Lưu trong trình duyệt (IndexedDB) ---------- */

let database = null;
let saveTimer = null;

function request(operation) {
  return new Promise((resolve, reject) => {
    operation.onsuccess = () => resolve(operation.result);
    operation.onerror = () => reject(operation.error);
  });
}

async function openDatabase() {
  const open = indexedDB.open("pdf-column-inserter", 1);
  open.onupgradeneeded = () => open.result.createObjectStore("notes");
  return request(open);
}

const store = (mode) => database.transaction("notes", mode).objectStore("notes");

async function save() {
  clearTimeout(saveTimer);
  saveTimer = null;
  if (!database || !state.doc) return;
  try {
    const record = { pages: state.pages, filename: state.doc.filename, updated: Date.now() };
    await request(store("readwrite").put(record, state.doc.fingerprint));
    $("save-state").textContent = "Đã lưu trong trình duyệt";
  } catch {
    $("save-state").textContent = "⚠ Không lưu được, hãy tải PDF về";
  }
}

function scheduleSave() {
  $("save-state").textContent = "Đang lưu…";
  clearTimeout(saveTimer);
  saveTimer = setTimeout(save, 400);
}

/* ---------- Lịch sử và thay đổi ---------- */

const snapshot = () => ({ page: state.page, items: items() });

function remember(before = snapshot()) {
  state.undo.push(before);
  if (state.undo.length > 200) state.undo.shift();
  state.redo = [];
}

function setItems(list) {
  state.pages = { ...state.pages, [state.page]: list };
}

function commit(list) {
  remember();
  setItems(list);
  scheduleSave();
  render();
}

function replaceItem(item) {
  return items().map((other) => (other.id === item.id ? item : other));
}

function travel(from, to) {
  const entry = from.pop();
  if (!entry) return;
  to.push({ page: entry.page, items: state.pages[entry.page] || [] });
  const moved = entry.page !== state.page;
  state.page = entry.page;
  state.selected = null;
  setItems(entry.items);
  scheduleSave();
  if (moved) showPage(entry.page);
  else render();
}

function deleteSelected() {
  if (!state.selected) return;
  const list = items().filter((item) => item.id !== state.selected);
  state.selected = null;
  commit(list);
}

/* ---------- Chữ ---------- */

const measureContext = document.createElement("canvas").getContext("2d");

function textWidth(text, size) {
  measureContext.font = `100px ${FONT_STACK}`;
  if ("fontKerning" in measureContext) measureContext.fontKerning = "none";
  return (measureContext.measureText(text).width * size) / 100;
}

// Chữ Nhật được ngắt ở bất kỳ ký tự nào; chữ Latin ngắt theo từ.
const TOKENS = /\s|[　-鿿豈-﫿＀-￯]|[^\s　-鿿豈-﫿＀-￯]+/gu;

function wrap(text, size, maxWidth) {
  const lines = [];
  for (const paragraph of text.split("\n")) {
    let line = "";
    for (const token of paragraph.match(TOKENS) || []) {
      if (textWidth(line + token, size) <= maxWidth) {
        line += token;
        continue;
      }
      if (line.trim()) lines.push(line.trimEnd());
      line = "";
      if (!token.trim()) continue;
      for (const char of token) { // từ dài hơn cả dòng
        if (line && textWidth(line + char, size) > maxWidth) {
          lines.push(line);
          line = "";
        }
        line += char;
      }
    }
    lines.push(line);
  }
  return lines;
}

function layoutText(item) {
  const lines = item.type === "note"
    ? wrap(item.text, item.size, item.w - 2 * NOTE_PADDING)
    : item.text.split("\n");
  return { ...item, lines };
}

const noteHeight = (note) => Math.max(1, note.lines.length) * note.size * LINE_HEIGHT + 2 * NOTE_PADDING;

/* ---------- Hình học ---------- */

function bounds(item) {
  switch (item.type) {
    case "text": {
      const width = Math.max(4, ...item.lines.map((line) => textWidth(line, item.size)));
      return { x: item.x, y: item.y, w: width, h: item.lines.length * item.size * LINE_HEIGHT };
    }
    case "note":
      return { x: item.x, y: item.y, w: item.w, h: noteHeight(item) };
    case "image":
      return { x: item.x, y: item.y, w: item.w, h: item.h };
    case "pen": {
      let [left, top] = item.points[0];
      let [right, bottom] = item.points[0];
      for (const [x, y] of item.points) {
        left = Math.min(left, x); right = Math.max(right, x);
        top = Math.min(top, y); bottom = Math.max(bottom, y);
      }
      return { x: left, y: top, w: right - left, h: bottom - top };
    }
    default:
      return {
        x: Math.min(item.x1, item.x2), y: Math.min(item.y1, item.y2),
        w: Math.abs(item.x2 - item.x1), h: Math.abs(item.y2 - item.y1),
      };
  }
}

function moved(item, dx, dy) {
  if (item.type === "pen") {
    return { ...item, points: item.points.map(([x, y]) => [round(x + dx), round(y + dy)]) };
  }
  if ("x1" in item) {
    return {
      ...item,
      x1: round(item.x1 + dx), y1: round(item.y1 + dy),
      x2: round(item.x2 + dx), y2: round(item.y2 + dy),
    };
  }
  return { ...item, x: round(item.x + dx), y: round(item.y + dy) };
}

// Kéo nút ở góc dưới phải: góc trên trái đứng yên.
function resized(item, box, dx, dy) {
  const sx = box.w > 0.5 ? Math.max(4, box.w + dx) / box.w : 1;
  const sy = box.h > 0.5 ? Math.max(4, box.h + dy) / box.h : 1;
  const mapX = (x) => round(box.x + (x - box.x) * sx);
  const mapY = (y) => round(box.y + (y - box.y) * sy);
  switch (item.type) {
    case "text":
      return { ...item, size: round(clamp(item.size * sy, 4, 300)) };
    case "note":
      return layoutText({ ...item, w: round(Math.max(40, item.w + dx)) });
    case "image": { // giữ tỉ lệ ảnh
      const scale = Math.max(sx, sy);
      return { ...item, w: round(item.w * scale), h: round(item.h * scale) };
    }
    case "pen":
      return { ...item, points: item.points.map(([x, y]) => [mapX(x), mapY(y)]) };
    default:
      return { ...item, x1: mapX(item.x1), y1: mapY(item.y1), x2: mapX(item.x2), y2: mapY(item.y2) };
  }
}

/* ---------- Vẽ lớp SVG ---------- */

function svg(tag, attributes, ...children) {
  const node = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

function textNodes(item, x, y) {
  return item.lines.map((line, index) => {
    const node = svg("text", {
      x, y: y + item.size * (BASELINE + index * LINE_HEIGHT),
      "font-size": item.size, fill: item.color,
    });
    node.textContent = line;
    return node;
  });
}

// Hình chỉ có viền: thêm một nét trong suốt dày hơn để dễ chạm trúng.
function strokeNodes(tag, geometry, item) {
  const common = {
    ...geometry, fill: "none", "stroke-linecap": "round", "stroke-linejoin": "round",
  };
  return [
    svg(tag, {
      ...common, stroke: item.color, "stroke-width": item.width,
      "stroke-opacity": item.opacity ?? 1,
    }),
    svg(tag, { ...geometry, class: "hit", "stroke-width": Math.max(item.width, (COARSE ? 22 : 10) / state.zoom) }),
  ];
}

function draw(item) {
  const group = svg("g", { class: "item", "data-id": item.id });
  const box = bounds(item);
  const area = () => svg("rect", { x: box.x, y: box.y, width: box.w, height: box.h, class: "hit-area" });
  switch (item.type) {
    case "text":
      group.append(area(), ...textNodes(item, item.x, item.y));
      break;
    case "note":
      group.append(
        svg("rect", {
          x: item.x, y: item.y, width: item.w, height: noteHeight(item),
          fill: "#fff3a8", stroke: "#d9b400", "stroke-width": 0.8,
        }),
        ...textNodes(item, item.x + NOTE_PADDING, item.y + NOTE_PADDING),
      );
      break;
    case "image":
      group.append(svg("image", {
        x: item.x, y: item.y, width: item.w, height: item.h,
        href: item.data, preserveAspectRatio: "none",
      }));
      break;
    case "pen": {
      const points = item.points.length > 1
        ? item.points
        : [item.points[0], [item.points[0][0] + 0.01, item.points[0][1]]];
      group.append(...strokeNodes("polyline", { points: points.join(" ") }, item));
      break;
    }
    case "line":
      group.append(...strokeNodes("line", { x1: item.x1, y1: item.y1, x2: item.x2, y2: item.y2 }, item));
      break;
    case "rect":
      group.append(...strokeNodes("rect", { x: box.x, y: box.y, width: box.w, height: box.h }, item));
      break;
    case "ellipse":
      group.append(...strokeNodes("ellipse", {
        cx: box.x + box.w / 2, cy: box.y + box.h / 2, rx: box.w / 2, ry: box.h / 2,
      }, item));
      break;
  }
  return group;
}

function render() {
  const nodes = items()
    .filter((item) => !state.editor || item.id !== state.editor.id)
    .map(draw);
  if (state.gesture?.draft) nodes.push(draw(state.gesture.draft));

  const selected = state.selected && findItem(state.selected);
  if (selected && !state.editor) {
    const box = bounds(selected);
    const pad = 3 / state.zoom;
    const knob = (COARSE ? 26 : 12) / state.zoom;
    nodes.push(
      svg("rect", {
        class: "selection", x: box.x - pad, y: box.y - pad,
        width: box.w + 2 * pad, height: box.h + 2 * pad,
      }),
      svg("rect", {
        class: "handle", x: box.x + box.w + pad - knob / 2, y: box.y + box.h + pad - knob / 2,
        width: knob, height: knob,
      }),
    );
  }
  layer.replaceChildren(...nodes);

  $("delete").hidden = !selected;
  $("undo").disabled = !state.undo.length;
  $("redo").disabled = !state.redo.length;
  $("clear-page").disabled = !items().length;
}

/* ---------- Ô nhập chữ ---------- */

function openEditor(item) {
  const area = document.createElement("textarea");
  area.value = item.text;
  area.className = item.type;
  area.spellcheck = false;
  area.setAttribute("aria-label", item.type === "note" ? "Nội dung ghi chú" : "Nội dung chữ");
  area.placeholder = item.type === "note" ? "Ghi chú…" : "";
  if (item.type === "text") area.wrap = "off";
  state.editor = { id: item.id, item, area };
  state.selected = null;
  $("page").append(area);
  styleEditor();
  area.addEventListener("input", styleEditor);
  area.addEventListener("blur", (event) => {
    // Chuyển sang chọn màu/cỡ chữ thì chưa đóng ô nhập.
    if (["color", "font-size"].includes(event.relatedTarget?.id)) return;
    closeEditor();
  });
  area.addEventListener("keydown", (event) => {
    if (event.isComposing) return; // đang gõ bằng bộ gõ tiếng Nhật
    if (event.key === "Escape" || (event.key === "Enter" && event.ctrlKey)) {
      event.preventDefault();
      closeEditor();
    }
  });
  area.focus();
  render();
}

function styleEditor() {
  const { item, area } = state.editor;
  const zoom = state.zoom;
  const note = item.type === "note";
  Object.assign(area.style, {
    left: `${item.x * zoom}px`,
    top: `${item.y * zoom}px`,
    fontSize: `${item.size * zoom}px`,
    color: item.color,
    padding: note ? `${NOTE_PADDING * zoom}px` : "0",
  });
  if (note) {
    area.style.width = `${item.w * zoom}px`;
  } else {
    const widest = Math.max(0, ...area.value.split("\n").map((line) => textWidth(line, item.size)));
    area.style.width = `${(widest + item.size * 2) * zoom}px`;
  }
  area.style.height = "0";
  area.style.height = `${area.scrollHeight}px`;
}

function closeEditor() {
  if (!state.editor) return;
  const { item, area } = state.editor;
  state.editor = null;
  const text = area.value.replace(/\s+$/, "");
  area.remove();
  const existing = findItem(item.id);
  if (!text) {
    if (existing) commit(items().filter((other) => other.id !== item.id));
    else render();
    return;
  }
  const updated = layoutText({ ...item, text });
  if (!existing) {
    commit([...items(), updated]);
  } else if (["text", "size", "color"].some((key) => existing[key] !== updated[key])) {
    commit(replaceItem(updated));
  } else {
    render();
  }
}

/* ---------- Thao tác bằng chuột, ngón tay và bút cảm ứng ---------- */

// Mọi cử chỉ do app tự xử lý (CSS đặt touch-action: none), để:
//  - hai ngón luôn là phóng to + cuộn, không để lại nét;
//  - khi dùng bút cảm ứng, bàn tay tì lên màn hình không vẽ gì.
const touches = new Map(); // pointerId -> {x, y} của các ngón đang chạm
let pinch = null;
let momentum = 0;

function pointOf(event) {
  const box = layer.getBoundingClientRect();
  const size = state.doc.pages[state.page - 1];
  return [
    round(clamp((event.clientX - box.left) / state.zoom, 0, size.width)),
    round(clamp((event.clientY - box.top) / state.zoom, 0, size.height)),
  ];
}

const color = () => $("color").value;
const numberFrom = (id, low, high, fallback) =>
  clamp(Number($(id).value) || fallback, low, high);
const fontSize = () => numberFrom("font-size", 4, 300, 14);
const strokeWidth = () => numberFrom("stroke-width", 0.5, 100, 1.5);

function eraseAt(event) {
  const node = document.elementFromPoint(event.clientX, event.clientY)?.closest(".item");
  if (!node || !layer.contains(node)) return;
  if (!state.gesture.erased) {
    remember(state.gesture.before); // cả lần quét là một bước hoàn tác
    state.gesture.erased = true;
  }
  setItems(items().filter((item) => item.id !== node.dataset.id));
  render();
}

// Bỏ thao tác đang dở (ví dụ ngón thứ hai chạm vào), trả lại như trước đó.
function abortGesture() {
  const gesture = state.gesture;
  if (!gesture) return;
  state.gesture = null;
  if (gesture.erased) state.undo.pop();
  if (gesture.erased || gesture.changed) setItems(gesture.before.items);
  render();
}

function stopMomentum() {
  cancelAnimationFrame(momentum);
  momentum = 0;
}

// Cuộn theo đà sau khi vuốt.
function glide(vx, vy) {
  const scroller = $("scroller");
  let last = performance.now();
  const step = (now) => {
    const elapsed = clamp(now - last, 0, 40);
    last = now;
    scroller.scrollLeft -= vx * elapsed;
    scroller.scrollTop -= vy * elapsed;
    const decay = Math.pow(0.995, elapsed);
    vx *= decay;
    vy *= decay;
    momentum = Math.hypot(vx, vy) > 0.03 ? requestAnimationFrame(step) : 0;
  };
  momentum = requestAnimationFrame(step);
}

function startPan(gesture, point, time) {
  Object.assign(gesture, { mode: "pan", last: point, time, velocity: [0, 0] });
}

function touchPair() {
  const [a, b] = [...touches.values()];
  return {
    x: (a.x + b.x) / 2,
    y: (a.y + b.y) / 2,
    distance: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)),
  };
}

function startPinch() {
  closeEditor();
  const { x, y, distance } = touchPair();
  pinch = { distance, zoom: state.zoom, anchor: pagePointAt(x, y) };
}

function movePinch() {
  const { x, y, distance } = touchPair();
  state.zoom = clamp(pinch.zoom * (distance / pinch.distance), MIN_ZOOM, MAX_ZOOM);
  sizePage();
  scrollSoThat(pinch.anchor, x, y);
}

// Tọa độ (pt) trên trang tại vị trí (x, y) của màn hình.
function pagePointAt(x, y) {
  const box = layer.getBoundingClientRect();
  return [(x - box.left) / state.zoom, (y - box.top) / state.zoom];
}

// Cuộn sao cho điểm `anchor` trên trang nằm tại vị trí (x, y) của màn hình.
function scrollSoThat([px, py], x, y) {
  const box = layer.getBoundingClientRect();
  $("scroller").scrollLeft += box.left + px * state.zoom - x;
  $("scroller").scrollTop += box.top + py * state.zoom - y;
}

function sawStylus() {
  if (state.fingerChosen) return;
  state.fingerChosen = true;
  setFingerDraws(false);
  toast("Đã nhận bút cảm ứng: ngón tay giờ dùng để cuộn. Đổi lại trong “Tùy chỉnh”.");
}

function startGesture(event) {
  const tool = state.tool;
  const finger = event.pointerType === "touch";
  const onPage = layer.contains(event.target);
  const id = onPage ? event.target.closest(".item")?.dataset.id : null;
  const client = [event.clientX, event.clientY];
  const gesture = {
    pointer: event.pointerId,
    pointerType: event.pointerType,
    client,
    before: snapshot(),
  };

  if (tool === "pan" || !onPage || (finger && !state.fingerDraws && DRAWING_TOOLS.has(tool))) {
    startPan(gesture, client, event.timeStamp);
  } else if (tool === "text" || tool === "note") {
    // Mở ô chữ khi nhấc tay (iPad chỉ hiện bàn phím lúc đó); kéo đi thì là cuộn.
    Object.assign(gesture, { mode: "tap", at: pointOf(event), id });
  } else if (tool === "select") {
    const start = pointOf(event);
    if (event.target.classList.contains("handle")) {
      const item = findItem(state.selected);
      Object.assign(gesture, { mode: "resize", item, box: bounds(item), start });
    } else if (id) {
      // Không dùng sự kiện dblclick: lớp SVG được vẽ lại ngay ở lần bấm đầu.
      const again = state.lastTap?.id === id && event.timeStamp - state.lastTap.time < DOUBLE_TAP_MS;
      state.lastTap = { id, time: event.timeStamp };
      state.selected = id;
      Object.assign(gesture, { mode: "move", item: findItem(id), start, again });
      syncControls(gesture.item);
    } else {
      state.selected = null;
      startPan(gesture, client, event.timeStamp);
      render();
    }
  } else if (tool === "eraser") {
    gesture.mode = "erase";
  } else {
    const [x, y] = pointOf(event);
    const style = { id: newId(), color: color() };
    if (tool === "pen" || tool === "marker") {
      gesture.mode = "pen";
      gesture.draft = {
        ...style, type: "pen", points: [[x, y]],
        width: tool === "marker" ? Math.max(10, strokeWidth() * 6) : strokeWidth(),
        opacity: tool === "marker" ? MARKER_OPACITY : 1,
      };
    } else {
      gesture.mode = "shape";
      gesture.draft = { ...style, type: tool, x1: x, y1: y, x2: x, y2: y, width: strokeWidth() };
    }
  }

  state.gesture = gesture;
  $("scroller").setPointerCapture(event.pointerId);
  if (gesture.mode === "erase") eraseAt(event);
  else if (gesture.mode !== "pan" && gesture.mode !== "tap") render();
}

$("scroller").addEventListener("pointerdown", (event) => {
  if (!state.doc || event.target.closest("textarea")) return;
  stopMomentum();
  togglePanel(false);

  if (event.pointerType === "touch") {
    if (state.gesture?.pointerType === "pen") return; // bàn tay tì khi đang viết bằng bút
    touches.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (touches.size === 2) {
      abortGesture();
      startPinch();
      return;
    }
    if (touches.size > 2 || pinch) return;
  } else {
    if (event.button !== 0) return;
    if (event.pointerType === "pen") {
      sawStylus();
      abortGesture(); // bỏ việc bàn tay vừa chạm vào gây ra
      touches.clear();
      pinch = null;
    } else if (state.gesture) {
      return;
    }
  }

  event.preventDefault();
  if (state.editor) { // chạm ra ngoài chỉ để hoàn tất ô chữ
    closeEditor();
    return;
  }
  startGesture(event);
});

$("scroller").addEventListener("pointermove", (event) => {
  if (touches.has(event.pointerId)) {
    touches.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (pinch) {
      if (touches.size >= 2) movePinch();
      return;
    }
  }
  const gesture = state.gesture;
  if (!gesture || event.pointerId !== gesture.pointer) return;
  const travelled = Math.hypot(event.clientX - gesture.client[0], event.clientY - gesture.client[1]);

  if (gesture.mode === "tap") {
    if (travelled < TAP_SLOP) return;
    startPan(gesture, gesture.client, event.timeStamp);
  }
  if (gesture.mode === "pan") {
    const dx = event.clientX - gesture.last[0];
    const dy = event.clientY - gesture.last[1];
    const elapsed = Math.max(1, event.timeStamp - gesture.time);
    $("scroller").scrollLeft -= dx;
    $("scroller").scrollTop -= dy;
    gesture.velocity = [dx / elapsed, dy / elapsed];
    gesture.last = [event.clientX, event.clientY];
    gesture.time = event.timeStamp;
    return;
  }
  if (gesture.mode === "erase") {
    eraseAt(event);
    return;
  }
  const [x, y] = pointOf(event);
  if (gesture.mode === "pen") {
    // Lấy cả các điểm trung gian để nét viết nhanh vẫn mượt.
    const samples = event.getCoalescedEvents?.() ?? [];
    for (const sample of samples.length ? samples : [event]) {
      const [px, py] = pointOf(sample);
      const [lastX, lastY] = gesture.draft.points.at(-1);
      if (Math.hypot(px - lastX, py - lastY) >= 0.4 && gesture.draft.points.length < 20000) {
        gesture.draft.points.push([px, py]);
      }
    }
  } else if (gesture.mode === "shape") {
    gesture.draft.x2 = x;
    gesture.draft.y2 = y;
  } else {
    if (!gesture.changed && travelled < TAP_SLOP / 2) return;
    gesture.changed = true;
    const dx = x - gesture.start[0];
    const dy = y - gesture.start[1];
    setItems(replaceItem(gesture.mode === "move"
      ? moved(gesture.item, dx, dy)
      : resized(gesture.item, gesture.box, dx, dy)));
  }
  render();
});

function endPointer(event) {
  const cancelled = event.type === "pointercancel";
  if (touches.delete(event.pointerId) && pinch) {
    if (!touches.size) { // đợi nhấc hết tay rồi mới nhận thao tác mới
      pinch = null;
      render();
    }
    return;
  }
  const gesture = state.gesture;
  if (!gesture || event.pointerId !== gesture.pointer) return;
  if (cancelled) {
    abortGesture();
    return;
  }
  state.gesture = null;

  if (gesture.mode === "pan") {
    // Ngón tay còn đang chuyển động lúc nhấc lên thì trang trôi tiếp.
    if (event.pointerType !== "mouse" && event.timeStamp - gesture.time < 80) glide(...gesture.velocity);
    render();
    return;
  }
  if (gesture.mode === "tap") {
    placeText(gesture);
    return;
  }
  const draft = gesture.draft;
  if (draft) {
    const box = bounds(draft);
    if (draft.type === "pen" || Math.max(box.w, box.h) > 2) commit([...items(), draft]);
    else render();
    return;
  }
  if (gesture.erased) scheduleSave();
  if (gesture.changed) {
    remember(gesture.before);
    scheduleSave();
  } else if (gesture.again && (gesture.item.type === "text" || gesture.item.type === "note")) {
    state.lastTap = null;
    openEditor(gesture.item);
    return;
  }
  render();
}
$("scroller").addEventListener("pointerup", endPointer);
$("scroller").addEventListener("pointercancel", endPointer);

function placeText(gesture) {
  const hit = gesture.id && findItem(gesture.id);
  if (hit && (hit.type === "text" || hit.type === "note")) {
    openEditor(hit);
    return;
  }
  const [x, y] = gesture.at;
  const pageWidth = state.doc.pages[state.page - 1].width;
  const item = {
    id: newId(), type: state.tool, x, y, size: fontSize(), color: color(), text: "", lines: [""],
  };
  if (item.type === "note") {
    item.w = Math.min(NOTE_WIDTH, pageWidth);
    item.x = Math.min(x, pageWidth - item.w);
  }
  openEditor(item);
}

// Safari trên iPad/iPhone: chặn kính lúp, chọn chữ và phóng to cả trang web.
for (const type of ["touchstart", "touchmove"]) {
  $("scroller").addEventListener(type, (event) => {
    if (!event.target.closest("textarea")) event.preventDefault();
  }, { passive: false });
}
document.addEventListener("gesturestart", (event) => event.preventDefault());

// Chuột: lăn để cuộn như thường; Ctrl + lăn (hoặc chụm trên bàn di chuột) để phóng to.
$("scroller").addEventListener("wheel", (event) => {
  stopMomentum();
  if (!event.ctrlKey || !state.doc) return;
  event.preventDefault();
  zoomBy(Math.exp(-event.deltaY / 300), event.clientX, event.clientY);
}, { passive: false });

// Bàn phím ảo che màn hình: co giao diện lại và đưa ô đang gõ vào tầm nhìn.
window.visualViewport?.addEventListener("resize", () => {
  if (window.visualViewport.scale > 1.01) return;
  document.body.style.height = `${window.visualViewport.height}px`;
  window.scrollTo(0, 0);
  state.editor?.area.scrollIntoView({ block: "center", inline: "nearest" });
});

/* ---------- Ảnh ---------- */

async function readImage(file) {
  const bitmap = await createImageBitmap(file);
  const scale = Math.min(1, IMAGE_MAX_PIXELS / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(bitmap.width * scale));
  canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  const type = file.type === "image/jpeg" ? "image/jpeg" : "image/png";
  return { data: canvas.toDataURL(type, 0.9), width: canvas.width, height: canvas.height };
}

async function insertImage(file) {
  if (!file || !state.doc) return;
  showError("");
  closeEditor();
  try {
    const image = await readImage(file);
    const size = state.doc.pages[state.page - 1];
    // Đặt vào giữa phần trang đang nhìn thấy.
    const view = $("scroller").getBoundingClientRect();
    const box = layer.getBoundingClientRect();
    const centerX = (view.left + view.width / 2 - box.left) / state.zoom;
    const centerY = (view.top + view.height / 2 - box.top) / state.zoom;
    const scale = Math.min(0.75, (size.width * 0.5) / image.width, (size.height * 0.5) / image.height);
    const w = round(image.width * scale);
    const h = round(image.height * scale);
    const item = {
      id: newId(), type: "image", data: image.data, w, h,
      x: round(clamp(centerX - w / 2, 0, size.width - w)),
      y: round(clamp(centerY - h / 2, 0, size.height - h)),
    };
    setTool("select");
    state.selected = item.id;
    commit([...items(), item]);
  } catch {
    showError("Không đọc được ảnh. Hãy chọn file PNG hoặc JPEG.");
  }
}

/* ---------- Thanh công cụ ---------- */

function setTool(tool) {
  closeEditor();
  togglePanel(false);
  state.tool = tool;
  if (tool !== "select") state.selected = null;
  layer.dataset.tool = tool;
  $("scroller").dataset.tool = tool;
  for (const button of document.querySelectorAll("[data-tool]")) {
    if (button.tagName === "BUTTON") button.setAttribute("aria-pressed", String(button.dataset.tool === tool));
  }
  if (state.doc) render();
}

function syncControls(item) {
  if (item.color) $("color").value = item.color;
  if (item.size) $("font-size").value = item.size;
  if (item.width && item.type !== "image") $("stroke-width").value = item.width;
  showStyle();
}

function showStyle() {
  $("font-size-value").textContent = $("font-size").value;
  $("stroke-width-value").textContent = $("stroke-width").value;
  $("color-dot").style.background = color();
  for (const swatch of $("swatches").children) {
    swatch.setAttribute("aria-pressed", String(swatch.dataset.color === color()));
  }
}

function togglePanel(open = $("panel").hidden) {
  $("panel").hidden = !open;
  $("settings").setAttribute("aria-expanded", String(open));
}

function setFingerDraws(value) {
  state.fingerDraws = value;
  $("finger-draws").checked = value;
  try {
    localStorage.setItem("pdfci-finger-draws", value ? "1" : "0");
  } catch { /* trình duyệt chặn lưu: chỉ áp dụng cho lần này */ }
}

let toastTimer = 0;
function toast(text) {
  $("toast").textContent = text;
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, 6000);
}

for (const value of SWATCHES) {
  const swatch = document.createElement("button");
  swatch.type = "button";
  swatch.className = "swatch";
  swatch.dataset.color = value;
  swatch.style.background = value;
  swatch.setAttribute("aria-label", `Màu ${value}`);
  swatch.addEventListener("click", () => {
    $("color").value = value;
    showStyle();
    applyStyle("color", value);
  });
  $("swatches").append(swatch);
}
$("settings").addEventListener("click", () => togglePanel());
$("finger-draws").addEventListener("change", (event) => {
  state.fingerChosen = true;
  setFingerDraws(event.target.checked);
});
for (const id of ["color", "font-size", "stroke-width"]) $(id).addEventListener("input", showStyle);

// Đổi màu / cỡ / nét áp dụng cho ô chữ đang gõ hoặc đối tượng đang chọn.
function applyStyle(property, value) {
  if (state.editor) {
    if (property !== "width") {
      state.editor.item = { ...state.editor.item, [property]: value };
      styleEditor();
    }
    return;
  }
  const item = state.selected && findItem(state.selected);
  if (!item || !(property in item) || item.type === "image" || item[property] === value) return;
  if (property === "width" && !["pen", "line", "rect", "ellipse"].includes(item.type)) return;
  const updated = { ...item, [property]: value };
  commit(replaceItem("text" in updated ? layoutText(updated) : updated));
}

$("color").addEventListener("change", () => applyStyle("color", color()));
$("font-size").addEventListener("change", () => applyStyle("size", fontSize()));
$("stroke-width").addEventListener("change", () => applyStyle("width", strokeWidth()));
for (const id of ["color", "font-size"]) {
  $(id).addEventListener("blur", (event) => {
    if (!state.editor) return;
    if (["color", "font-size"].includes(event.relatedTarget?.id)) return;
    state.editor.area.focus();
  });
}

for (const button of document.querySelectorAll("button[data-tool]")) {
  button.addEventListener("click", () => setTool(button.dataset.tool));
}
$("add-image").addEventListener("click", () => $("image-file").click());
$("image-file").addEventListener("change", (event) => {
  insertImage(event.target.files[0]);
  event.target.value = "";
});
$("undo").addEventListener("click", () => { closeEditor(); travel(state.undo, state.redo); });
$("redo").addEventListener("click", () => { closeEditor(); travel(state.redo, state.undo); });
$("delete").addEventListener("click", deleteSelected);
$("clear-page").addEventListener("click", () => {
  closeEditor();
  togglePanel(false);
  if (items().length && confirm(`Xóa mọi thứ bạn đã thêm trên trang ${state.page}?`)) {
    state.selected = null;
    commit([]);
  }
});

const SHORTCUTS = {
  v: "select", t: "text", n: "note", p: "pen", h: "marker",
  l: "line", r: "rect", o: "ellipse", e: "eraser",
};

window.addEventListener("keydown", (event) => {
  if (!state.doc || event.isComposing || event.target.matches("input, textarea")) return;
  const key = event.key.toLowerCase();
  if (event.ctrlKey || event.metaKey) {
    if (key === "z" || key === "y") {
      event.preventDefault();
      if (key === "y" || event.shiftKey) travel(state.redo, state.undo);
      else travel(state.undo, state.redo);
    }
  } else if (key === "delete" || key === "backspace") {
    event.preventDefault();
    deleteSelected();
  } else if (key === "escape") {
    state.selected = null;
    render();
  } else if (!event.altKey && SHORTCUTS[key]) {
    setTool(SHORTCUTS[key]);
  }
});

/* ---------- Trang và phóng to ---------- */

function sizePage() {
  const size = state.doc.pages[state.page - 1];
  $("page").style.width = `${size.width * state.zoom}px`;
  $("page").style.height = `${size.height * state.zoom}px`;
  $("zoom-label").textContent = `${Math.round(state.zoom * 100)}%`;
}

function applyZoom() {
  sizePage();
  if (state.editor) styleEditor();
  render();
}

function fitWidthZoom() {
  const scroller = $("scroller");
  const padding = parseFloat(getComputedStyle(scroller).paddingLeft) * 2;
  const width = state.doc.pages[state.page - 1].width;
  return clamp((scroller.clientWidth - padding) / width, MIN_ZOOM, MAX_ZOOM);
}

function showPage(number) {
  closeEditor();
  const count = state.doc.pages.length;
  state.page = clamp(Math.round(number) || 1, 1, count);
  state.selected = null;
  const size = state.doc.pages[state.page - 1];
  layer.setAttribute("viewBox", `0 0 ${size.width} ${size.height}`);
  $("background").src = `api/doc/${docId}/preview/${state.page}?scale=3`;
  $("page-number").value = state.page;
  $("prev").disabled = state.page === 1;
  $("next").disabled = state.page === count;
  stopMomentum();
  $("scroller").scrollTop = 0;
  applyZoom();
}

// Phóng to quanh điểm (x, y) trên màn hình; mặc định là giữa vùng đang xem.
function zoomBy(factor, x, y) {
  closeEditor();
  const view = $("scroller").getBoundingClientRect();
  const cx = x ?? view.left + view.width / 2;
  const cy = y ?? view.top + view.height / 2;
  const anchor = pagePointAt(cx, cy);
  state.zoom = clamp(state.zoom * factor, MIN_ZOOM, MAX_ZOOM);
  applyZoom();
  scrollSoThat(anchor, cx, cy);
}

// Trên điện thoại, cả trang quá nhỏ để viết: phóng vào cột trống đầu tiên,
// chừa bên trái một đoạn để vẫn thấy chữ cần học.
function firstView() {
  const [x, width] = (new URLSearchParams(location.search).get("col") || "").split(":").map(Number);
  const scroller = $("scroller");
  if (scroller.clientWidth >= PHONE_WIDTH || !(x > 0 && width > 0)) {
    return { zoom: Math.min(fitWidthZoom(), 1.6), left: 0 };
  }
  const before = Math.min(x, 105);
  const zoom = clamp(scroller.clientWidth / (before + width + 35), fitWidthZoom(), 2);
  return { zoom, left: (x - before) * zoom };
}

$("zoom-label").addEventListener("click", () => zoomBy(fitWidthZoom() / state.zoom));
$("prev").addEventListener("click", () => showPage(state.page - 1));
$("next").addEventListener("click", () => showPage(state.page + 1));
$("page-number").addEventListener("change", (event) => showPage(Number(event.target.value)));
$("zoom-in").addEventListener("click", () => zoomBy(1.2));
$("zoom-out").addEventListener("click", () => zoomBy(1 / 1.2));
$("background").addEventListener("error", () => showError(
  "Không tải được ảnh trang. File trên máy chủ có thể đã hết hạn: hãy tải lại PDF ở trang chính. " +
  "Nội dung bạn đã viết vẫn được lưu trong trình duyệt.",
));

/* ---------- Máy chủ ---------- */

async function checkedFetch(url, options) {
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new Error("Không kết nối được máy chủ.");
  }
  if (response.ok) return response;
  const body = await response.json().catch(() => null);
  if (response.status === 404) {
    throw new Error(
      "File trên máy chủ đã hết hạn. Hãy tải lại đúng PDF đó ở trang chính (với cùng thiết lập cột) " +
      "rồi mở lại trang viết: nội dung đã lưu trong trình duyệt sẽ hiện ra.",
    );
  }
  if (response.status === 413) throw new Error("Nội dung thêm vào quá lớn. Hãy bớt ảnh.");
  throw new Error(typeof body?.detail === "string" ? body.detail : `Lỗi máy chủ (${response.status}).`);
}

$("export").addEventListener("click", async () => {
  if (!state.doc) return;
  closeEditor();
  showError("");
  $("export").disabled = true;
  try {
    await save();
    const response = await checkedFetch(`api/annotate/${docId}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pages: state.pages }),
    });
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = `${state.doc.filename.replace(/\.pdf$/i, "")}-ghi-chu.pdf`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch (error) {
    showError(error.message);
  } finally {
    $("export").disabled = false;
  }
});

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden" && saveTimer) save();
});
window.addEventListener("pagehide", () => { // Safari trên iOS không luôn gọi beforeunload
  closeEditor();
  if (saveTimer) save();
});
window.addEventListener("beforeunload", (event) => {
  if (saveTimer || state.editor?.area.value) event.preventDefault(); // còn nội dung chưa lưu
});

async function start() {
  let stored = null;
  try {
    stored = localStorage.getItem("pdfci-finger-draws");
  } catch { /* bỏ qua */ }
  if (stored !== null) {
    state.fingerDraws = stored === "1";
    state.fingerChosen = true;
  }
  $("finger-draws").checked = state.fingerDraws;
  showStyle();
  setTool("pen");
  try {
    const doc = await (await checkedFetch(`api/doc/${encodeURIComponent(docId)}`)).json();
    await Promise.all([
      document.fonts.load('16px "NoteLatin"', "Việt"),
      document.fonts.load('16px "NoteJP"', "漢字"),
    ]);
    try {
      database = await openDatabase();
      const saved = await request(store("readonly").get(doc.fingerprint));
      if (saved) state.pages = saved.pages;
      $("save-state").textContent = saved ? "Đã mở lại nội dung đã lưu" : "";
    } catch {
      showError("Trình duyệt không cho lưu dữ liệu. Hãy tải PDF về trước khi đóng trang.");
    }
    state.doc = doc;
    document.title = `✎ ${doc.filename}`;
    $("page-count").textContent = doc.pages.length;
    $("page-number").max = doc.pages.length;
    $("page").hidden = false;
    const view = firstView();
    state.zoom = view.zoom;
    showPage(1);
    $("scroller").scrollLeft = view.left;
    // Giữ tệp trên máy chủ trong lúc đang viết.
    setInterval(() => fetch(`api/doc/${docId}`).catch(() => {}), KEEPALIVE_MS);
  } catch (error) {
    showError(error.message);
  }
}

start();
