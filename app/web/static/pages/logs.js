/* Logs page: incremental polling, level filter, autoscroll. */

import {
  api,
  esc,
  icon,
  toast,
} from "../core.js";
import { confirmDialog } from "../core.js";
import { errorBlock, pageHead } from "../ui.js";

let rootRef = null;
let level = "";
let autoScroll = true;
let logs = [];
let lastSeq = 0;
let stopped = false;
let timer = 0;
let loading = true;
let error = null;
let clickHandler = null;

const LEVELS = [
  ["", "全部"],
  ["INFO", "信息"],
  ["WARNING,ERROR", "警告 / 错误"],
  ["ERROR", "错误"],
];

export async function render(root) {
  rootRef = root;
  level = "";
  autoScroll = true;
  logs = [];
  lastSeq = 0;
  stopped = false;
  loading = true;
  error = null;
  paint();
  clickHandler = (event) => onClick(event);
  root.addEventListener("click", clickHandler);
  root.addEventListener("change", onChange);
  await load(true);
  schedulePoll();
  return () => {
    stopped = true;
    clearTimeout(timer);
    root.removeEventListener("click", clickHandler);
    root.removeEventListener("change", onChange);
  };
}

function paint() {
  if (!rootRef) return;
  rootRef.innerHTML = `
    ${pageHead({
      eyebrow: `Logs <span class="cn">运行日志</span>`,
      title: "店里的<em>监控录像</em>",
      sub: `保留最近 5000 条 · 每 2.5 秒增量轮询 · <span id="log-count">${logs.length} 条</span>`,
      actions: `<button class="btn btn-ghost" type="button" data-log-action="refresh">${icon("refresh")}刷新</button><button class="btn btn-ghost" type="button" data-log-action="clear">${icon("trash")}清空</button>`,
    })}
    <div class="log-toolbar" style="margin-top:14px">
      ${LEVELS.map(([value, label]) => `<button class="chip" type="button" data-log-level="${value}" aria-pressed="${level === value}">${label}</button>`).join("")}
      <span class="log-status" style="margin-left:auto"><span class="beacon" id="log-beacon"></span><span id="log-status">连接中…</span></span>
      <span class="mini-switch" style="margin-left:10px"><label class="switch switch--sm"><input type="checkbox" id="log-autoscroll" ${autoScroll ? "checked" : ""}><span class="track"></span></label>自动滚动</span>
    </div>
    <div class="log-terminal">
      <div class="log-scroll" id="log-scroll">
        ${logs.length ? logs.map(logLine).join("") : `<div class="log-empty">${loading ? "正在读取日志…" : error ? `读取失败：${esc(error.message)}` : "还没有日志"}</div>`}
      </div>
    </div>
    <div class="dl-foot" style="border:0;padding-left:0"><span class="mono-inline" id="log-kept">—</span><span class="right"><a class="link" href="#/settings">${icon("sliders")}配置</a><a class="link" href="#/downloads">${icon("download")}任务</a></span></div>`;
  requestAnimationFrame(scrollBottom);
}

function cleanMessage(message) {
  return String(message || "").replace(/^\d{2}:\d{2}:\d{2}\s+(DEBUG|INFO|WARNING|ERROR|CRITICAL)\s+[^:]+:\s*/, "");
}

function logLine(entry) {
  const time = new Date(Number(entry.ts || 0) * 1000).toLocaleTimeString("zh-CN", { hour12: false });
  return `<div class="log-line"><span class="log-time">${esc(time)}</span><span class="log-level ${esc(entry.level || "INFO")}">${esc(entry.level || "INFO")}</span><span class="log-source" title="${esc(entry.source || "")}">${esc(entry.source || "")}</span><span class="log-msg">${esc(cleanMessage(entry.message))}</span></div>`;
}

function scrollBottom() {
  if (!autoScroll) return;
  const node = rootRef?.querySelector("#log-scroll");
  if (node) node.scrollTop = node.scrollHeight;
}

async function load(initial = false) {
  if (stopped) return;
  const params = new URLSearchParams({ limit: "500" });
  if (!initial && lastSeq) params.set("after", String(lastSeq));
  if (level) params.set("level", level);
  try {
    const data = await api(`/api/logs?${params}`);
    if (stopped) return;
    const incoming = Array.isArray(data.logs) ? data.logs : [];
    if (initial) logs = incoming;
    else {
      const seen = new Set(logs.map((l) => l.seq));
      incoming.forEach((line) => {
        if (!seen.has(line.seq)) logs.push(line);
      });
    }
    if (Number(data.last_seq || 0) > lastSeq) lastSeq = Number(data.last_seq);
    if (logs.length > 1200) logs = logs.slice(-1200);
    loading = false;
    error = null;
    renderLogs();
    updateStatus(data);
  } catch (err) {
    loading = false;
    error = err;
    updateStatus(null, err);
    if (err.status === 401) stopped = true;
  }
}

function renderLogs() {
  const node = rootRef?.querySelector("#log-scroll");
  if (!node) return;
  node.innerHTML = logs.length ? logs.map(logLine).join("") : `<div class="log-empty">${loading ? "正在读取日志…" : error ? `读取失败：${esc(error.message)}` : "当前筛选下没有日志"}</div>`;
  const count = rootRef.querySelector("#log-count");
  if (count) count.textContent = `${logs.length} 条`;
  scrollBottom();
}

function updateStatus(data, err = null) {
  const status = rootRef?.querySelector("#log-status");
  const beacon = rootRef?.querySelector("#log-beacon");
  const kept = rootRef?.querySelector("#log-kept");
  if (status) status.textContent = err ? `读取失败：${err.message}` : data ? "轮询中 · 增量" : "连接中…";
  if (beacon) {
    beacon.className = `beacon ${err ? "beacon--bad" : "beacon--ok"}`;
  }
  if (kept && data) kept.textContent = `缓冲 ${Number(data.kept || 0)} / ${Number(data.max_records || 5000)} 条`;
}

function schedulePoll() {
  if (stopped) return;
  clearTimeout(timer);
  timer = setTimeout(async () => {
    if (stopped) return;
    await load(false);
    schedulePoll();
  }, 2500);
}

async function onClick(event) {
  const levelButton = event.target.closest("[data-log-level]");
  if (levelButton) {
    level = levelButton.dataset.logLevel || "";
    rootRef.querySelectorAll("[data-log-level]").forEach((b) => b.setAttribute("aria-pressed", String((b.dataset.logLevel || "") === level)));
    logs = [];
    lastSeq = 0;
    loading = true;
    renderLogs();
    await load(true);
    return;
  }
  if (event.target.closest('[data-log-action="refresh"]')) {
    await load(false);
    return;
  }
  if (event.target.closest('[data-log-action="clear"]')) {
    const ok = await confirmDialog({
      title: "清空日志缓冲",
      message: "清空内存中的日志缓冲？磁盘上的 app.log 不会被删除。",
      confirmText: "清空缓冲",
      danger: true,
    });
    if (!ok) return;
    try {
      const data = await api("/api/logs", { method: "DELETE" });
      logs = [];
      lastSeq = 0;
      toast(`已清空 ${data.cleared ?? 0} 条日志`, "success");
      renderLogs();
      updateStatus(null);
    } catch (err) {
      toast(err.message, "error");
    }
  }
}

function onChange(event) {
  if (event.target.id === "log-autoscroll") {
    autoScroll = event.target.checked;
    if (autoScroll) scrollBottom();
  }
}
