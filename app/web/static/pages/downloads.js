/* Downloads page: task center, filters, actions, SSE updates. */

import {
  api,
  closeModal,
  esc,
  events,
  fmtCountdown,
  icon,
  openModal,
  state,
  toast,
} from "../core.js";
import { confirmDialog } from "../core.js";
import { refreshMetadataAudit, refreshTasks, taskCountsDerived } from "../data.js";
import {
  emptyBlock,
  errorBlock,
  pageHead,
  skeletonRows,
  taskRow,
} from "../ui.js";

let rootRef = null;
let statusFilter = "active";
let platformFilter = "";
let searchText = "";
let loadError = null;
let clickHandler = null;
let inputHandler = null;

const TABS = [
  { key: "active", label: "进行中" },
  { key: "completed", label: "已完成" },
  { key: "failed", label: "失败" },
  { key: "all", label: "全部" },
];

export async function render(root) {
  rootRef = root;
  statusFilter = "active";
  platformFilter = "";
  searchText = "";
  try {
    await refreshTasks();
    loadError = null;
  } catch (err) {
    loadError = err;
  }
  try {
    await refreshMetadataAudit();
  } catch {
    /* 元数据审计失败不阻塞下载页 */
  }
  // 没有进行中的任务时直接展示「全部」，避免下载完成后进来只看到空队列
  const counts = state.taskCounts || {};
  const running = Number(counts.queued || 0) + Number(counts.downloading || 0) + Number(counts.waiting || 0);
  statusFilter = running > 0 ? "active" : "all";
  paint();
  if (state.openMetadataAudit) {
    state.openMetadataAudit = false;
    setTimeout(() => openMetadataAudit(), 250);
  }
  clickHandler = (event) => onClick(event);
  inputHandler = (event) => onInput(event);
  root.addEventListener("click", clickHandler);
  root.addEventListener("input", inputHandler);
  const onTasks = () => {
    if (state.page.name === "downloads") {
      paintList();
      paintCounts();
    }
  };
  events.addEventListener("tasks", onTasks);
  const tick = setInterval(() => {
    document.querySelectorAll("[data-countdown-to]").forEach((node) => {
      const ts = Number(node.dataset.countdownTo || 0);
      if (ts) node.textContent = fmtCountdown(ts);
    });
  }, 1000);
  return () => {
    root.removeEventListener("click", clickHandler);
    root.removeEventListener("input", inputHandler);
    events.removeEventListener("tasks", onTasks);
    clearInterval(tick);
  };
}

function tasksForTab() {
  return (state.tasks || []).filter((task) => {
    if (statusFilter === "active" && !["queued", "downloading", "waiting_for_retry"].includes(task.status)) return false;
    if (statusFilter === "completed" && !["completed", "local_exists"].includes(task.status)) return false;
    if (statusFilter === "failed" && task.status !== "failed") return false;
    if (platformFilter && task.platform !== platformFilter) return false;
    if (searchText) {
      const text = `${task.song_name || ""} ${task.artist || ""} ${task.album || ""}`.toLowerCase();
      if (!text.includes(searchText.toLowerCase())) return false;
    }
    return true;
  });
}

function paint() {
  if (!rootRef) return;
  if (loadError && !state.tasks.length) {
    rootRef.innerHTML = `${pageHead({ eyebrow: "Downloads 下载任务", title: "下载<em>任务</em>" })}${errorBlock(loadError)}`;
    rootRef.querySelector("[data-retry]")?.addEventListener("click", () => render(rootRef));
    return;
  }
  const counts = taskCountsDerived();
  rootRef.innerHTML = `
    ${pageHead({
      eyebrow: `Downloads <span class="cn">下载任务</span>`,
      title: "下载<em>任务</em>",
      sub: `<b>${counts.active}</b> 首进行中 · <b>${counts.waiting}</b> 首等待重试 · 已入库 <b>${counts.completed}</b> 首 · 失败 <b>${counts.failed}</b> 首`,
      actions: `<button class="btn btn-ghost" type="button" data-action="metadata-audit">${icon("tag")}${Number(state.metadataAudit?.count || 0) ? `元数据 ${Number(state.metadataAudit.count)}` : "元数据检查"}</button><button class="btn btn-ghost" type="button" data-action="retry-failed" ${counts.failed ? "" : "disabled"}>${icon("refresh")}重试全部失败</button><button class="btn btn-ghost" type="button" data-action="clear-finished">${icon("trash")}清理已完成</button>`,
    })}
    <div class="card card--flush queue-strip" style="margin-top:14px">
      <div class="qs"><div class="k"><span class="beacon beacon--gold"></span>并发下载</div><div class="v gold">${state.taskCounts.downloading || 0}<small>/ 队列</small></div><div class="slots"><i class="on"></i><i class="on"></i><i></i></div></div>
      <div class="qs"><div class="k">等待队列</div><div class="v">${state.taskCounts.queued || 0}<small>首</small></div><div class="slots"><i class="on"></i><i></i><i></i></div></div>
      <div class="qs"><div class="k">等待重试</div><div class="v warn">${counts.waiting}<small>首</small></div><div class="slots"><i class="on" style="background:var(--warn)"></i><i></i><i></i></div></div>
      <div class="qs"><div class="k">已入库 / 失败</div><div class="v">${counts.completed}<small>/ <span class="text-bad">${counts.failed}</span></small></div><div class="slots"><i class="on"></i><i class="on" style="background:var(--bad)"></i><i></i></div></div>
    </div>
    <div class="tabs-row" style="margin-top:14px">
      <div class="tabs" role="tablist" aria-label="任务状态">
        ${TABS.map((tab) => `<button class="tab" type="button" role="tab" data-status="${tab.key}" aria-selected="${statusFilter === tab.key}">${tab.label} <span class="n" data-tab-count="${tab.key}">${tabCount(tab.key, counts)}</span></button>`).join("")}
      </div>
      <div class="filter-bar">
        <button class="chip" type="button" data-platform="" aria-pressed="${!platformFilter}">全部</button>
        <button class="chip" type="button" data-platform="qq" aria-pressed="${platformFilter === "qq"}">QQ</button>
        <button class="chip" type="button" data-platform="netease" aria-pressed="${platformFilter === "netease"}">网易云</button>
        <div class="search-pill" style="width:170px">${icon("search")}<input id="task-search" type="search" placeholder="搜索任务" aria-label="搜索任务" value="${esc(searchText)}" style="border:0;background:transparent;outline:0;color:var(--text);font-size:10.5px;width:100%"></div>
      </div>
    </div>
    <div class="card card--flush" style="margin-top:10px" id="task-list"></div>
    <div class="dl-foot" style="border:0;padding-left:0;padding-right:0"><span class="status status--ok"><span class="dot"></span>SSE 实时推送</span><span class="mono-inline">断线后自动以 ?since= 补齐</span><span class="right mono-inline" id="sse-status">${state.sse.connected ? "SSE 已连接" : "SSE 连接中"}</span></div>`;
  paintList();
}


function metaIssueHTML(issue) {
  const labels = (issue.labels || []).map((label) => `<span class="badge badge--warn">${esc(label)}</span>`).join("");
  return `<div class="meta-issue">
    <div class="meta-issue-main">
      <b>${esc(issue.title || "未命名")}</b>
      <span>${esc(issue.artist || "")}</span>
      <p class="meta-path">${esc(issue.path || "")}</p>
      <div class="meta-tags">${labels || `<span class="badge badge--warn">需要处理</span>`}</div>
    </div>
    <div class="meta-issue-actions">
      <button class="btn btn-ghost btn-sm" type="button" data-meta-refresh="${esc(issue.path)}">刷新</button>
      <button class="btn btn-ghost btn-sm" type="button" data-meta-edit="${esc(issue.path)}">编辑</button>
    </div>
  </div>`;
}

async function openMetadataAudit() {
  let data = state.metadataAudit;
  if (!data) {
    try {
      data = await refreshMetadataAudit();
    } catch (err) {
      toast(err.message, "error");
      return;
    }
  }
  const issues = data?.issues || [];
  if (!issues.length) {
    toast("元数据都正常，没有需要处理的歌曲", "success");
    return;
  }
  openModal({
    title: "元数据检查",
    subtitle: `${issues.length} 首需要处理`,
    width: "680px",
    body: `<div class="meta-list">${issues.map(metaIssueHTML).join("")}</div>`,
    footer: `<button class="btn btn-ghost" type="button" data-meta-refresh-all>${icon("refresh")}刷新全部异常</button>`,
    onMount: (card) => {
      card.addEventListener("click", async (event) => {
        const edit = event.target.closest("[data-meta-edit]");
        if (edit) {
          openMetadataEditor(edit.dataset.metaEdit);
          return;
        }
        const refresh = event.target.closest("[data-meta-refresh]");
        if (refresh) {
          await refreshMetadataPath(refresh.dataset.metaRefresh, refresh);
          return;
        }
        if (event.target.closest("[data-meta-refresh-all]")) {
          await refreshAllMetadata(event.target.closest("[data-meta-refresh-all]"));
        }
      });
    },
  });
}

function openMetadataEditor(path) {
  const issue = (state.metadataAudit?.issues || []).find((item) => item.path === path) || {};
  const fields = issue.fields || {};
  openModal({
    title: "编辑元数据",
    subtitle: issue.title || path,
    width: "560px",
    body: `
      <div class="meta-form">
        <label class="form-label">专辑<input class="input" id="meta-album" value="${esc(fields.album || "")}" autocomplete="off"></label>
        <label class="form-label">专辑艺人<input class="input" id="meta-albumartist" value="${esc(fields.albumartist || "")}" autocomplete="off"></label>
        <div class="meta-form-row">
          <label class="form-label">发行日期<input class="input" id="meta-date" value="${esc(fields.date || "")}" placeholder="2015-07-17" autocomplete="off"></label>
          <label class="form-label">曲目号<input class="input" id="meta-track" value="${esc(fields.tracknumber || "")}" autocomplete="off"></label>
          <label class="form-label">总曲目<input class="input" id="meta-tracktotal" value="${esc(fields.tracktotal || "")}" autocomplete="off"></label>
        </div>
        <label class="form-label">封面 URL<input class="input" id="meta-cover" value="${esc(fields.cover_url || "")}" placeholder="留空保留当前封面" autocomplete="off"></label>
        <div class="settings-note">${icon("info")}<span>留空字段会清除原值；封面 URL 会下载并写入音频、同名 jpg（如果开启）。</span></div>
      </div>`,
    footer: `<button class="btn btn-ghost" type="button" data-modal-close>取消</button><button class="btn btn-primary" type="button" data-meta-save>${icon("check")}保存</button>`,
    onMount: (card) => {
      card.querySelector("[data-meta-save]")?.addEventListener("click", async (event) => {
        const button = event.currentTarget;
        button.disabled = true;
        try {
          const data = await api("/api/metadata/file", {
            method: "PATCH",
            body: {
              path,
              album: card.querySelector("#meta-album")?.value || "",
              albumartist: card.querySelector("#meta-albumartist")?.value || "",
              date: card.querySelector("#meta-date")?.value || "",
              tracknumber: card.querySelector("#meta-track")?.value || "",
              tracktotal: card.querySelector("#meta-tracktotal")?.value || "",
              cover_url: card.querySelector("#meta-cover")?.value || "",
            },
          });
          toast(data.status === "ok" ? "元数据已保存" : "已保存，但仍有字段需要处理", data.status === "ok" ? "success" : "warn", 6000);
          closeModal();
          await refreshMetadataAudit().catch(() => {});
          await refreshTasks();
          paint();
          if (Number(state.metadataAudit?.count || 0)) setTimeout(() => openMetadataAudit(), 300);
        } catch (err) {
          toast(err.message, "error");
          button.disabled = false;
        }
      });
    },
  });
}

async function refreshMetadataPath(path, button) {
  button.disabled = true;
  try {
    const data = await api("/api/metadata/refresh", { method: "POST", body: { paths: [path] } });
    const item = (data.results || [])[0] || {};
    toast(item.message || (item.status === "ok" ? "元数据已刷新" : "需要手动处理"), item.status === "ok" ? "success" : "warn", 6000);
    closeModal();
    await refreshMetadataAudit().catch(() => {});
    await refreshTasks();
    paint();
    if (Number(state.metadataAudit?.count || 0)) setTimeout(() => openMetadataAudit(), 300);
  } catch (err) {
    toast(err.message, "error");
    button.disabled = false;
  }
}

async function refreshAllMetadata(button) {
  const paths = (state.metadataAudit?.issues || []).map((item) => item.path);
  if (!paths.length) {
    toast("没有需要刷新的歌曲", "success");
    return;
  }
  button.disabled = true;
  const old = button.innerHTML;
  button.innerHTML = `${icon("refresh")}刷新中…`;
  try {
    const data = await api("/api/metadata/refresh", { method: "POST", body: { paths } });
    toast(
      `刷新 ${data.count || 0} 首：成功 ${data.ok || 0}，需手动 ${data.needs_manual || 0}，失败 ${data.failed || 0}`,
      data.failed ? "warn" : "success",
      8000,
    );
    closeModal();
    await refreshMetadataAudit().catch(() => {});
    await refreshTasks();
    paint();
    if (Number(state.metadataAudit?.count || 0)) setTimeout(() => openMetadataAudit(), 300);
  } catch (err) {
    toast(err.message, "error");
    button.disabled = false;
    button.innerHTML = old;
  }
}

function tabCount(key, counts) {
  if (key === "active") return counts.active + counts.waiting;
  if (key === "completed") return counts.completed;
  if (key === "failed") return counts.failed;
  return counts.total;
}

function paintCounts() {
  const counts = taskCountsDerived();
  document.querySelectorAll("[data-tab-count]").forEach((node) => {
    node.textContent = tabCount(node.dataset.tabCount, counts);
  });
}

function paintList() {
  const node = rootRef?.querySelector("#task-list");
  if (!node) return;
  const rows = tasksForTab();
  if (!rows.length) {
    node.innerHTML = emptyBlock({
      iconName: "download",
      title: searchText || platformFilter ? "没有匹配的任务" : statusFilter === "active" ? "队列是空的" : "这个分组还没有任务",
      text: searchText || platformFilter ? "清空筛选或换个关键词试试。" : "去发现或搜索里挑一首歌，任务会实时出现在这里。",
      actions: `<a class="btn btn-primary btn-sm" href="#/discover">${icon("discover")}去发现</a><a class="btn btn-ghost btn-sm" href="#/search">${icon("search")}去搜索</a>`,
    });
    return;
  }
  node.innerHTML = rows.map((task) => taskRow(task)).join("") + `<div class="dl-foot"><span>显示 ${rows.length} / ${(state.tasks || []).length} 条</span><span class="right mono-inline">${esc(new Date().toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" }))} 更新</span></div>`;
}

function onInput(event) {
  if (event.target.id === "task-search") {
    searchText = event.target.value.trim();
    paintList();
  }
}

async function onClick(event) {
  const statusTab = event.target.closest("[data-status]");
  if (statusTab) {
    statusFilter = statusTab.dataset.status;
    rootRef.querySelectorAll("[data-status]").forEach((b) => b.setAttribute("aria-selected", String(b === statusTab)));
    paintList();
    return;
  }
  const platform = event.target.closest("[data-platform]");
  if (platform && platform.closest(".filter-bar")) {
    platformFilter = platform.dataset.platform || "";
    rootRef.querySelectorAll(".filter-bar [data-platform]").forEach((b) => b.setAttribute("aria-pressed", String((b.dataset.platform || "") === platformFilter)));
    paintList();
    return;
  }
  if (event.target.closest('[data-action="metadata-audit"]')) {
    await openMetadataAudit();
    return;
  }
  if (event.target.closest('[data-action="retry-failed"]')) {
    const button = event.target.closest("button");
    button.disabled = true;
    try {
      const data = await api("/api/tasks/retry-failed", { method: "POST" });
      toast(data.message || "已重试失败任务", "success");
      await refreshTasks();
      paint();
    } catch (err) {
      toast(err.message, "error");
      button.disabled = false;
    }
    return;
  }
  if (event.target.closest('[data-action="clear-finished"]')) {
    const ok = await confirmDialog({
      title: "清理已完成",
      message: "清理已完成、本地已存在和已取消的任务记录？本地文件不会被删除。",
      confirmText: "清理记录",
    });
    if (!ok) return;
    try {
      const data = await api("/api/tasks/clear?kind=finished", { method: "POST" });
      toast(data.message || "已清理", "success");
      await refreshTasks();
      paint();
    } catch (err) {
      toast(err.message, "error");
    }
    return;
  }
  const action = event.target.closest("[data-task-action]");
  if (action) {
    const id = Number(action.dataset.taskId);
    const task = (state.tasks || []).find((t) => Number(t.id) === id);
    if (!task) return;
    const kind = action.dataset.taskAction;
    if (kind === "refresh-metadata") {
      const path = action.dataset.taskPath || task.file_path;
      if (!path) {
        toast("这条任务没有文件路径", "error");
        return;
      }
      action.disabled = true;
      try {
        const data = await api("/api/metadata/refresh", { method: "POST", body: { paths: [path] } });
        const item = (data.results || [])[0] || {};
        toast(
          item.message || (item.status === "ok" ? "元数据已刷新" : "需要手动处理"),
          item.status === "ok" ? "success" : "warn",
          6000,
        );
        await refreshMetadataAudit().catch(() => {});
        await refreshTasks();
        paint();
        if (item.status === "needs_manual") setTimeout(() => openMetadataAudit(), 350);
      } catch (err) {
        toast(err.message, "error");
        action.disabled = false;
      }
      return;
    }
    if (kind === "remove") {
      const ok = await confirmDialog({
        title: "移除任务",
        message: `从列表移除「${task.song_name}」？本地文件不会被删除。`,
        confirmText: "移除记录",
        danger: true,
      });
      if (!ok) return;
    }
    action.disabled = true;
    try {
      if (kind === "cancel") {
        const data = await api(`/api/tasks/${id}/cancel`, { method: "POST" });
        toast(data.message || "任务已取消", "success");
      } else if (kind === "retry") {
        const data = await api(`/api/tasks/${id}/retry`, { method: "POST" });
        toast(data.message || "已重新加入队列", "success");
      } else if (kind === "remove") {
        const data = await api(`/api/tasks/${id}`, { method: "DELETE", body: { delete_file: false } });
        toast(data.message || "任务已移除", "success");
      }
      await refreshTasks();
      paint();
    } catch (err) {
      toast(err.message, "error");
      action.disabled = false;
    }
  }
}
