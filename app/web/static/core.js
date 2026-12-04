/* Core store, API client and shared UI primitives. */

export const state = {
  csrf: "",
  auth: { needs_setup: false, authenticated: false },
  accounts: {},
  dashboard: null,
  tasks: [],
  taskCounts: {},
  taskActive: {},
  lastTaskUpdate: 0,
  monitor: null,
  recommendations: null,
  settings: null,
  settingsPaths: {},
  sources: [],
  sourcesAvailable: true,
  themeMode: "light",
  clockOffset: 0,
  page: { name: "overview", query: {}, cleanup: null },
  player: {
    queue: [],
    index: -1,
    platform: "",
    track: null,
    playing: false,
    loading: false,
    quality: "",
    volume: 0.72,
    muted: false,
  },
  sse: { controller: null, timer: null, connected: false, attempt: 0 },
};

export const events = new EventTarget();
export const PLATFORMS = ["qq", "netease"];

// fnOS micro_app 在 /app/<appname>/ 下通过 iframe 打开；直连端口时前缀为空。
export const APP_BASE = (() => {
  const match = window.location.pathname.match(/^\/app\/[^/]+/);
  return match ? match[0] : "";
})();

export function withBase(path) {
  if (!path) return path;
  if (/^(?:[a-z]+:)?\/\//i.test(path) || path.startsWith("data:") || path.startsWith("blob:")) {
    return path;
  }
  const normalized = path.startsWith("/") ? path : `/${path}`;
  return `${APP_BASE}${normalized}`;
}

let unauthorizedHandler = null;
let csrfPromise = null;
let activeModal = null;
let lastFocused = null;

export function setUnauthorizedHandler(fn) {
  unauthorizedHandler = fn;
}

export function setCsrf(token) {
  if (token) state.csrf = token;
}

export function emit(name, detail) {
  events.dispatchEvent(new CustomEvent(name, { detail }));
}

export function parseHash() {
  const raw = (location.hash || "#/overview").replace(/^#\/?/, "");
  const [path, queryString = ""] = raw.split("?");
  const query = {};
  new URLSearchParams(queryString).forEach((value, key) => {
    query[key] = value;
  });
  const route = (path || "overview").split("/")[0] || "overview";
  return { route, query };
}

export function go(route, query = {}) {
  const params = new URLSearchParams();
  Object.entries(query).forEach(([key, value]) => {
    if (value !== "" && value !== undefined && value !== null) params.set(key, String(value));
  });
  const suffix = params.toString() ? `?${params}` : "";
  const next = `#/${route}${suffix}`;
  if (location.hash === next) emit("route", { route, query });
  else location.hash = next;
}

/* ---------- format helpers ---------- */
export function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function now() {
  return Math.floor(Date.now() / 1000 + state.clockOffset);
}

export function syncClock(data) {
  if (data && Number.isFinite(Number(data.server_time))) {
    state.clockOffset = Number(data.server_time) - Date.now() / 1000;
  }
}

export function fmtRelative(ts) {
  const value = Number(ts || 0);
  if (!value) return "从未";
  const diff = Math.max(0, now() - value);
  if (diff < 45) return "刚刚";
  if (diff < 3600) return `${Math.round(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.round(diff / 3600)} 小时前`;
  return fmtDateTime(value);
}

export function fmtCountdown(ts) {
  const value = Number(ts || 0);
  if (!value) return "—";
  const diff = Math.floor(value - now());
  if (diff <= 0) return "即将重试";
  const h = Math.floor(diff / 3600);
  const m = Math.floor((diff % 3600) / 60);
  const s = diff % 60;
  return h > 0
    ? `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`
    : `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export function fmtDateTime(ts) {
  const value = Number(ts || 0);
  if (!value) return "—";
  const d = new Date(value * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function fmtClock(ts) {
  const d = new Date(Number(ts || 0) * 1000);
  if (!Number(ts)) return "—";
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function fmtSize(bytes) {
  const n = Number(bytes || 0);
  if (!n) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

export function fmtDuration(seconds) {
  const n = Math.max(0, Math.round(Number(seconds || 0)));
  return `${Math.floor(n / 60)}:${String(n % 60).padStart(2, "0")}`;
}

export function fmtNumber(n) {
  return Number(n || 0).toLocaleString("zh-CN");
}

export function truncate(text, size = 80) {
  const s = String(text || "");
  return s.length > size ? `${s.slice(0, size - 1)}…` : s;
}

export function initials(name) {
  const s = String(name || "").trim();
  if (!s) return "·";
  return s.slice(0, 1);
}

export function platformName(platform) {
  return platform === "qq" ? "QQ 音乐" : platform === "netease" ? "网易云" : platform || "未知平台";
}

export function platformShort(platform) {
  return platform === "qq" ? "QQ" : platform === "netease" ? "NE" : "?";
}

export function statusMeta(status) {
  const map = {
    queued: { label: "排队中", tone: "muted", icon: "clock" },
    downloading: { label: "下载中", tone: "run", icon: "download" },
    completed: { label: "已完成", tone: "ok", icon: "check" },
    local_exists: { label: "本地已存在", tone: "ok", icon: "check" },
    failed: { label: "失败", tone: "bad", icon: "alert" },
    waiting_for_retry: { label: "等待重试", tone: "wait", icon: "clock" },
    cancelled: { label: "已取消", tone: "muted", icon: "x" },
    skipped: { label: "已跳过", tone: "muted", icon: "check" },
    reported: { label: "已汇总", tone: "ok", icon: "check" },
    running: { label: "进行中", tone: "run", icon: "refresh" },
  };
  return map[status] || { label: status || "未知", tone: "muted", icon: "info" };
}

export function isActiveTask(task) {
  return ["queued", "downloading"].includes(task?.status);
}

export function isTerminalTask(task) {
  return ["completed", "local_exists", "failed", "cancelled"].includes(task?.status);
}

/* ---------- icons & art ---------- */
export function icon(name, cls = "") {
  return `<svg class="ic ${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
}

export function artIndex(seed) {
  const s = String(seed ?? "mm");
  let h = 2166136261;
  for (let i = 0; i < s.length; i += 1) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (Math.abs(h) % 12) + 1;
}

export function artClass(seed) {
  return `art-${artIndex(seed)}`;
}

export function coverHTML(seed, cls = "", label = "") {
  const tag = label || `MM-${String(artIndex(seed)).padStart(3, "0")}`;
  return `<div class="cover ${cls} ${artClass(seed)}"><span class="cv-tag">${esc(tag)}</span></div>`;
}

export function platformBadge(platform) {
  return `<span class="badge badge--${platform === "qq" ? "qq" : "ne"}">${platformName(platform)}</span>`;
}

export function platformMark(platform) {
  return `<span class="plat plat--${platform === "qq" ? "qq" : "ne"}" aria-hidden="true">${platformShort(platform)}</span>`;
}

export function statusTag(status) {
  const meta = statusMeta(status);
  return `<span class="status status--${meta.tone}"><span class="dot" aria-hidden="true"></span>${esc(meta.label)}</span>`;
}

/* ---------- theme ---------- */
export function themeMode() {
  try {
    return localStorage.getItem("mm-theme") || "light";
  } catch {
    return "auto";
  }
}

export function resolvedTheme(mode = state.themeMode) {
  if (mode === "light" || mode === "dark") return mode;
  return window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

export function applyTheme(mode = themeMode()) {
  state.themeMode = ["auto", "light", "dark"].includes(mode) ? mode : "light";
  try {
    localStorage.setItem("mm-theme", state.themeMode);
  } catch {
    /* private mode */
  }
  const resolved = resolvedTheme(state.themeMode);
  document.documentElement.dataset.theme = resolved;
  document.documentElement.dataset.themeMode = state.themeMode;
  document.querySelectorAll("[data-theme-mode]").forEach((button) => {
    const active = button.dataset.themeMode === state.themeMode;
    button.setAttribute("aria-pressed", active ? "true" : "false");
  });
  const themeBtn = document.getElementById("theme-btn");
  if (themeBtn) {
    themeBtn.innerHTML = icon(resolved === "dark" ? "moon" : "sun");
    themeBtn.setAttribute("aria-label", `主题：${state.themeMode === "auto" ? "跟随系统" : state.themeMode === "dark" ? "夜间" : "日间"}（点击切换）`);
  }
  emit("theme", { resolved, mode: state.themeMode });
}

export function cycleTheme() {
  const order = ["auto", "light", "dark"];
  const next = order[(order.indexOf(state.themeMode) + 1) % order.length];
  applyTheme(next);
}

export function initTheme() {
  applyTheme(themeMode());
  if (window.matchMedia) {
    const mq = window.matchMedia("(prefers-color-scheme: light)");
    const handler = () => {
      if (state.themeMode === "auto") applyTheme("auto");
    };
    if (mq.addEventListener) mq.addEventListener("change", handler);
    else mq.addListener(handler);
  }
}

/* ---------- api ---------- */
export class ApiError extends Error {
  constructor(message, status = 0, data = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.data = data;
  }
}

async function ensureCsrf() {
  if (state.csrf) return state.csrf;
  if (!csrfPromise) {
    csrfPromise = fetch(withBase("/api/auth/status"), { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then((res) => res.json())
      .then((data) => {
        if (data?.csrf_token) state.csrf = data.csrf_token;
        return state.csrf;
      })
      .catch(() => "")
      .finally(() => {
        csrfPromise = null;
      });
  }
  return csrfPromise;
}

export async function api(path, options = {}) {
  const method = String(options.method || "GET").toUpperCase();
  const write = !["GET", "HEAD", "OPTIONS"].includes(method);
  const headers = { Accept: "application/json", ...(options.headers || {}) };
  let body = options.body;
  if (write && !options.form) {
    await ensureCsrf();
    if (state.csrf) headers["X-CSRF-Token"] = state.csrf;
  }
  if (body !== undefined && !(body instanceof FormData) && !options.form) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(withBase(path), {
      method,
      headers,
      body,
      credentials: "same-origin",
      signal: options.signal,
    });
  } catch (err) {
    if (err?.name === "AbortError") throw err;
    throw new ApiError("网络连接失败，请检查 NAS 是否在线", 0);
  }
  const contentType = res.headers.get("content-type") || "";
  let data = null;
  try {
    data = contentType.includes("application/json") ? await res.json() : await res.text();
  } catch {
    data = null;
  }
  if (res.status === 401 && !options.silent) {
    if (unauthorizedHandler) unauthorizedHandler();
  }
  if (!res.ok) {
    const message =
      (data && typeof data === "object" && data.error?.message) ||
      (typeof data === "string" && data.trim() && !data.trim().startsWith("<") ? data.trim() : "") ||
      `请求失败（HTTP ${res.status}）`;
    throw new ApiError(message, res.status, data);
  }
  if (data && typeof data === "object" && !Array.isArray(data)) syncClock(data);
  return data;
}

export async function apiUpload(path, file, fields = {}) {
  const form = new FormData();
  form.append("file", file);
  Object.entries(fields).forEach(([key, value]) => form.append(key, value));
  await ensureCsrf();
  return api(path, { method: "POST", body: form, form: true, headers: state.csrf ? { "X-CSRF-Token": state.csrf } : {} });
}

export function errorMessage(err) {
  if (!err) return "未知错误";
  if (err instanceof ApiError) return err.message || `请求失败（HTTP ${err.status}）`;
  return err.message || String(err);
}

/* ---------- toast ---------- */
export function toast(message, tone = "info", timeout = 4200) {
  const root = document.getElementById("toast-root");
  if (!root) return;
  const el = document.createElement("div");
  el.className = `toast toast--${tone}`;
  el.setAttribute("role", tone === "error" ? "alert" : "status");
  const iconName = tone === "error" ? "alert" : tone === "success" ? "check" : tone === "warn" ? "clock" : "info";
  el.innerHTML = `${icon(iconName)}<span></span>`;
  el.querySelector("span").textContent = String(message || "");
  root.appendChild(el);
  while (root.children.length > 4) root.firstElementChild.remove();
  const remove = () => {
    el.style.opacity = "0";
    el.style.transform = "translateY(-4px)";
    el.style.transition = "opacity 140ms ease, transform 140ms ease";
    setTimeout(() => el.remove(), 160);
  };
  el.addEventListener("click", remove);
  setTimeout(remove, timeout);
}

/* ---------- modal ---------- */
function focusables(root) {
  return [...root.querySelectorAll("button,[href],input,select,textarea,[tabindex]:not([tabindex='-1'])")].filter(
    (el) => !el.disabled && el.offsetParent !== null
  );
}

function onModalKeydown(event) {
  if (!activeModal) return;
  if (event.key === "Escape" && activeModal.dismissible !== false) {
    event.preventDefault();
    closeModal();
  }
  if (event.key === "Tab") {
    const nodes = focusables(activeModal.card);
    if (!nodes.length) return;
    const first = nodes[0];
    const last = nodes[nodes.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }
}

export function closeModal(value) {
  if (!activeModal) return;
  const { onClose, resolve, root } = activeModal;
  const current = activeModal;
  activeModal = null;
  document.removeEventListener("keydown", onModalKeydown);
  root.hidden = true;
  root.innerHTML = "";
  if (lastFocused && typeof lastFocused.focus === "function") lastFocused.focus();
  lastFocused = null;
  if (resolve) resolve(value);
  if (onClose) onClose(value, current);
}

export function openModal({
  title,
  subtitle = "",
  body = "",
  footer = "",
  width = "560px",
  dismissible = true,
  className = "",
  onMount,
  onClose,
} = {}) {
  closeModal();
  const root = document.getElementById("modal-root");
  if (!root) return null;
  lastFocused = document.activeElement;
  root.hidden = false;
  root.innerHTML = `
    <div class="modal-backdrop" data-modal-close></div>
    <div class="modal-card ${className}" role="dialog" aria-modal="true" aria-labelledby="modal-title" tabindex="-1" style="--modal-w:${esc(width)}">
      <div class="modal-head">
        <div class="modal-title"><h2 id="modal-title">${esc(title || "")}</h2>${subtitle ? `<p>${esc(subtitle)}</p>` : ""}</div>
        <button class="icon-btn modal-close" type="button" data-modal-close aria-label="关闭">${icon("x")}</button>
      </div>
      <div class="modal-body">${body}</div>
      ${footer ? `<div class="modal-foot">${footer}</div>` : ""}
    </div>`;
  const card = root.querySelector(".modal-card");
  activeModal = { root, card, dismissible, onClose };
  root.querySelectorAll("[data-modal-close]").forEach((node) => {
    node.addEventListener("click", () => closeModal());
  });
  document.addEventListener("keydown", onModalKeydown);
  const target = card.querySelector("input,select,textarea,button:not(.modal-close)") || card;
  setTimeout(() => target.focus?.(), 30);
  if (onMount) onMount(card);
  return { card, close: closeModal };
}

export function confirmDialog({
  title = "确认操作",
  message = "",
  confirmText = "确认",
  cancelText = "取消",
  danger = false,
  checkbox = "",
} = {}) {
  return new Promise((resolve) => {
    const modal = openModal({
      title,
      width: "440px",
      dismissible: true,
      body: `
        <div class="confirm-message">${esc(message)}</div>
        ${checkbox ? `<label class="modal-check" style="margin-top:12px"><input type="checkbox" id="confirm-checkbox"><span>${esc(checkbox)}</span></label>` : ""}`,
      footer: `
        <button class="btn btn-ghost" type="button" data-modal-close>${esc(cancelText)}</button>
        <button class="btn ${danger ? "btn-danger" : "btn-primary"}" type="button" id="confirm-ok">${esc(confirmText)}</button>`,
      onMount: (root) => {
        root.querySelector("#confirm-ok")?.addEventListener("click", () => {
          const checked = root.querySelector("#confirm-checkbox")?.checked ?? false;
          closeModal(checked);
        });
      },
    });
    if (!modal) {
      resolve(false);
      return;
    }
    activeModal.resolve = resolve;
  });
}
