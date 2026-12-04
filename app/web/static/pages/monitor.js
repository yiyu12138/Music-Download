/* Monitor page: playlists, health, add drawer, per-playlist settings. */

import {
  api,
  coverHTML,
  esc,
  events,
  fmtDateTime,
  fmtRelative,
  icon,
  openModal,
  closeModal,
  platformBadge,
  platformName,
  state,
  toast,
} from "../core.js";
import { closeModal as closeModalCore, confirmDialog } from "../core.js";
import { refreshMonitor, refreshTasks, scheduleDashboardRefresh } from "../data.js";
import { openPlatformLogin } from "../platform-login.js";
import {
  emptyBlock,
  errorBlock,
  loadingBlock,
  pageHead,
  skeletonRows,
} from "../ui.js";

let rootRef = null;
let platformFilter = "";
let searchText = "";
let loadError = null;
let cleanupEvents = null;
let clickHandler = null;

export async function render(root) {
  rootRef = root;
  platformFilter = "";
  searchText = "";
  try {
    await refreshMonitor();
    loadError = null;
  } catch (err) {
    loadError = err;
  }
  paint();
  clickHandler = (event) => onClick(event);
  root.addEventListener("click", clickHandler);
  root.addEventListener("input", onInput);
  root.addEventListener("change", onChange);
  const onMonitor = () => paint();
  events.addEventListener("monitor", onMonitor);
  return () => {
    root.removeEventListener("click", clickHandler);
    root.removeEventListener("input", onInput);
    root.removeEventListener("change", onChange);
    events.removeEventListener("monitor", onMonitor);
  };
}

function currentPlaylists() {
  const list = state.monitor?.playlists || [];
  return list.filter(
    (pl) =>
      (!platformFilter || pl.platform === platformFilter) &&
      (!searchText ||
        String(pl.title || "").toLowerCase().includes(searchText.toLowerCase()) ||
        String(pl.resolved_dir || pl.download_dir || "").toLowerCase().includes(searchText.toLowerCase()))
  );
}

function paint() {
  if (!rootRef) return;
  const data = state.monitor;
  if (!data) {
    rootRef.innerHTML = `${pageHead({ eyebrow: "Monitor 歌单监控", title: "自动<em>监控</em>" })}${errorBlock(loadError || new Error("没有读到监控数据"))}`;
    rootRef.querySelector("[data-retry]")?.addEventListener("click", () => render(rootRef));
    return;
  }
  const all = data.playlists || [];
  const qqCount = all.filter((p) => p.platform === "qq").length;
  const neCount = all.filter((p) => p.platform === "netease").length;
  const health = data.health || {};
  rootRef.innerHTML = `
    ${pageHead({
      eyebrow: `Monitor <span class="cn">歌单监控</span>`,
      title: "自动<em>监控</em>",
      sub: `<b>${all.length}</b> 个歌单在监控 · 新歌自动入库 · 上次检查 <span class="mono">${esc(fmtDateTime(Math.max(0, ...Object.values(health).map((h) => Number(h.last_check_at || 0)))))}</span>`,
      actions: `<button class="btn btn-primary" type="button" data-action="download-all" title="一键下载全部歌曲">${icon("download")}全部下载</button><button class="btn btn-ghost" type="button" data-action="check-now">${icon("refresh")}全部检查</button><button class="btn btn-ghost" type="button" data-action="add-monitor">${icon("plus")}添加监控</button>`,
    })}
    <div class="mon-health">
      ${["qq", "netease"].map((p) => healthCard(p, health[p])).join("")}
    </div>
    <div class="toolbar" style="margin-top:14px">
      <button class="chip" type="button" data-platform="" aria-pressed="${!platformFilter}">全部 <span class="count">${all.length}</span></button>
      <button class="chip" type="button" data-platform="qq" aria-pressed="${platformFilter === "qq"}">QQ 音乐 <span class="count">${qqCount}</span></button>
      <button class="chip" type="button" data-platform="netease" aria-pressed="${platformFilter === "netease"}">网易云 <span class="count">${neCount}</span></button>
      <div class="search-pill" style="margin-left:auto">
        ${icon("search")}
        <input id="monitor-search" type="search" placeholder="筛选歌单或目录" aria-label="筛选歌单" value="${esc(searchText)}" style="border:0;background:transparent;outline:0;color:var(--text);font-size:11px;width:100%">
      </div>
    </div>
    <div class="card card--flush" style="margin-top:10px" id="mon-list">
      ${loadingBlock("正在读取监控歌单…")}
    </div>`;
  paintList();
}

function healthCard(platform, h = {}) {
  const failures = Number(h.consecutive_failures || 0);
  const stale = h.last_check_at ? fmtRelative(h.last_check_at) : "尚未检查";
  const needsLogin = Boolean(h.last_error) && !h.last_success_at;
  const warn = failures > 0 || needsLogin || Boolean(h.last_error);
  const label = failures ? `连续失败 ${failures} 次` : needsLogin ? "未登录" : h.last_error ? "需注意" : "正常";
  return `<div class="card mon-health-card">
    <span class="plat plat--${platform === "qq" ? "qq" : "ne"}" aria-hidden="true">${platform === "qq" ? "QQ" : "NE"}</span>
    <div class="mon-health-main"><b>${platformName(platform)}</b><span>上次检查 ${esc(stale)} · 上次成功 ${esc(fmtRelative(h.last_success_at))}</span>${h.last_error && !needsLogin ? `<span class="text-bad" style="display:block;margin-top:2px">${esc(h.last_error)}</span>` : ""}</div>
    <span class="status status--${warn ? "wait" : "ok"}"><span class="dot"></span>${label}</span>
  </div>`;
}

function paintList() {
  const listNode = rootRef?.querySelector("#mon-list");
  if (!listNode) return;
  const rows = currentPlaylists();
  if (!rows.length) {
    listNode.innerHTML = emptyBlock({
      iconName: "radar",
      title: searchText || platformFilter ? "没有匹配的歌单" : "还没有监控歌单",
      text: searchText || platformFilter
        ? "换个平台或关键词试试。"
        : "从平台账号里选几张唱片，新歌会自动落到对应目录。",
      actions: `<button class="btn btn-primary btn-sm" type="button" data-action="add-monitor">${icon("plus")}添加监控</button>`,
    });
    return;
  }
  listNode.innerHTML = `<div class="mon-list">${rows.map(monRow).join("")}</div>`;
}

function monRow(pl) {
  const dir = pl.resolved_dir || pl.download_dir || "使用默认目录";
  return `<div class="mon-row" data-mon-id="${pl.id}" data-platform="${esc(pl.platform)}" data-pid="${esc(pl.platform_playlist_id)}">
    ${coverHTML(`${pl.platform}:${pl.platform_playlist_id || pl.id}`, "", `MM-${String(pl.id).padStart(3, "0")}`, pl.cover_url || "")}
    <div class="mon-main">
      <div class="mon-title"><b>${esc(pl.title || "未命名歌单")}</b>${platformBadge(pl.platform)}<span class="mono-inline">${Number(pl.track_count || 0)} 首</span></div>
      <div class="mon-dir">${icon("folder")}<span title="${esc(dir)}">${esc(dir)}</span></div>
      ${pl.last_error ? `<div class="mon-error">${icon("alert")}<span>${esc(pl.last_error)}</span></div>` : ""}
    </div>
    <div class="mon-check"><span>上次检查</span><b>${esc(fmtRelative(pl.last_check_at))}</b></div>
    <div class="mon-date"><label class="switch"><input type="checkbox" data-mon-date="${pl.id}" ${pl.date_folder ? "checked" : ""} aria-label="${esc(pl.title)} 按日期归档"><span class="track" aria-hidden="true"></span><span class="sw-label">按日期</span></label></div>
    <div class="mon-actions">
      <button class="icon-btn" type="button" data-mon-download title="补齐整个歌单（本地已有会跳过）" aria-label="补齐歌单 ${esc(pl.title)}">${icon("download")}</button>
      <button class="icon-btn" type="button" data-mon-check title="触发一次全部巡检" aria-label="立即检查 ${esc(pl.title)}">${icon("refresh")}</button>
      <button class="icon-btn" type="button" data-mon-settings aria-label="设置 ${esc(pl.title)}">${icon("sliders")}</button>
      <button class="icon-btn" type="button" data-mon-more aria-label="取消监控 ${esc(pl.title)}">${icon("more")}</button>
    </div>
  </div>`;
}

function onInput(event) {
  if (event.target.id === "monitor-search") {
    searchText = event.target.value.trim();
    paintList();
  }
}

async function onClick(event) {
  const add = event.target.closest('[data-action="add-monitor"]');
  if (add) {
    openAddMonitor();
    return;
  }
  if (event.target.closest('[data-action="download-all"]')) {
    await downloadAll(event.target.closest("button"));
    return;
  }
  if (event.target.closest('[data-action="check-now"]')) {
    await checkNow(event.target.closest("button"));
    return;
  }
  const chip = event.target.closest("[data-platform]");
  if (chip && !chip.closest(".mon-row")) {
    platformFilter = chip.dataset.platform || "";
    rootRef.querySelectorAll(".toolbar [data-platform]").forEach((b) => b.setAttribute("aria-pressed", String((b.dataset.platform || "") === platformFilter)));
    paintList();
    return;
  }
  const row = event.target.closest(".mon-row");
  if (!row) return;
  const id = Number(row.dataset.monId);
  const pl = (state.monitor?.playlists || []).find((p) => Number(p.id) === id);
  if (!pl) return;
  if (event.target.closest("[data-mon-download]")) {
    const button = event.target.closest("button");
    const ok = await confirmDialog({
      title: "补齐整个歌单",
      message: `把「${pl.title}」当前 ${Number(pl.track_count || 0)} 首歌曲里本地缺少的加入下载队列？本地已有或已在队列中的会自动跳过。`,
      confirmText: "开始下载",
    });
    if (!ok) return;
    button.disabled = true;
    try {
      const data = await api(
        `/api/playlists/${encodeURIComponent(pl.platform)}/${encodeURIComponent(pl.platform_playlist_id)}/download`,
        { method: "POST" },
      );
      toast(data.message || "已加入下载队列", "success");
      await refreshTasks().catch(() => {});
      scheduleDashboardRefresh(300);
    } catch (err) {
      toast(err.message, "error");
    } finally {
      button.disabled = false;
    }
    return;
  }
  if (event.target.closest("[data-mon-check]")) {
    await checkNow(event.target.closest("button"));
    return;
  }
  if (event.target.closest("[data-mon-settings]")) {
    openMonitorSettings(pl);
    return;
  }
  if (event.target.closest("[data-mon-more]")) {
    const ok = await confirmDialog({
      title: "取消监控",
      message: `停止监控「${pl.title}」？已下载的文件不会被删除，之后可以再次添加。`,
      confirmText: "取消监控",
      danger: true,
    });
    if (!ok) return;
    try {
      const data = await api(`/api/monitor/${encodeURIComponent(pl.platform)}/${encodeURIComponent(pl.platform_playlist_id)}/toggle`, { method: "POST" });
      toast(data.message || "已取消监控", "success");
      await refreshMonitor();
      scheduleDashboardRefresh(300);
    } catch (err) {
      toast(err.message, "error");
    }
    return;
  }
}

async function onChange(event) {
  const dateSwitch = event.target.closest("[data-mon-date]");
  if (!dateSwitch) return;
  const row = dateSwitch.closest(".mon-row");
  const id = Number(row?.dataset.monId);
  const checked = dateSwitch.checked;
  try {
    await api(`/api/monitor/${id}`, { method: "PATCH", body: { date_folder: checked } });
    toast(checked ? "已开启按日期归档" : "已关闭按日期归档", "success");
    const pl = (state.monitor?.playlists || []).find((p) => Number(p.id) === id);
    if (pl) pl.date_folder = checked;
    scheduleDashboardRefresh(300);
  } catch (err) {
    dateSwitch.checked = !checked;
    toast(err.message, "error");
  }
}

async function downloadAll(button) {
  const playlists = state.monitor?.playlists || [];
  if (!playlists.length) {
    toast("还没有监控歌单，先添加监控", "error");
    return;
  }
  const total = playlists.reduce((sum, pl) => sum + Number(pl.track_count || 0), 0);
  const ok = await confirmDialog({
    title: "一键下载全部",
    message: `将检查 ${playlists.length} 个监控歌单（共 ${total} 首），把本地缺失的歌曲加入下载队列。\n本地已有或已在队列中的会自动跳过；下载完成后，之后新加进歌单的歌仍会自动下载。`,
    confirmText: "开始下载",
  });
  if (!ok) return;
  const old = button.innerHTML;
  button.disabled = true;
  button.innerHTML = `${icon("download")}检查中…`;
  try {
    const data = await api("/api/monitor/download-all", { method: "POST", body: {} });
    toast(
      data.message || `已加入 ${data.total_added || 0} 首，跳过 ${data.total_skipped || 0} 首`,
      data.total_added ? "success" : "info",
      6000,
    );
    await refreshTasks().catch(() => {});
    await refreshMonitor().catch(() => {});
    scheduleDashboardRefresh(300);
  } catch (err) {
    toast(err.message, "error");
  } finally {
    button.disabled = false;
    button.innerHTML = old;
  }
}

async function checkNow(button) {
  if (button) {
    button.disabled = true;
    const old = button.innerHTML;
    button.innerHTML = `${icon("refresh")}检查中…`;
    try {
      const data = await api("/api/monitor/check-now", { method: "POST" });
      toast(data.message || "已触发检查", "success");
      setTimeout(() => refreshMonitor().catch(() => {}), 1500);
    } catch (err) {
      toast(err.message, "error");
    } finally {
      button.disabled = false;
      button.innerHTML = old;
    }
  }
}

function openMonitorSettings(pl) {
  const id = pl.id;
  const modal = openModal({
    title: "监控设置",
    subtitle: `${pl.title} · ${platformName(pl.platform)} · ${Number(pl.track_count || 0)} 首`,
    width: "500px",
    body: `
      <div class="form-field">
        <label class="form-label" for="mon-dir">下载目录 <small>留空 = 使用默认规则</small></label>
        <input class="input" id="mon-dir" value="${esc(pl.download_dir || "")}" placeholder="${esc(pl.resolved_dir || "默认目录")}" autocomplete="off">
        <p class="form-hint">绝对路径；留空时会按「歌单根目录 / 歌单名」解析。</p>
      </div>
      <div class="cfg-row" style="border-top:0">
        <div class="cfg-label"><b>按日期归档</b><small>新歌放进 YYYY-MM-DD 子目录</small></div>
        <label class="switch"><input type="checkbox" id="mon-date" ${pl.date_folder ? "checked" : ""} aria-label="按日期归档"><span class="track" aria-hidden="true"></span></label>
      </div>
      <div class="settings-note">${icon("info")}<span>保存后立即生效。取消监控不会删除已下载文件。</span></div>`,
    footer: `
      <button class="btn btn-danger btn-sm" type="button" id="mon-cancel">取消监控</button>
      <span style="flex:1"></span>
      <button class="btn btn-ghost" type="button" data-modal-close>取消</button>
      <button class="btn btn-primary" type="button" id="mon-save">保存设置</button>`,
    onMount: (root) => {
      root.querySelector("#mon-save")?.addEventListener("click", async () => {
        const dir = root.querySelector("#mon-dir").value.trim();
        const dateFolder = root.querySelector("#mon-date").checked;
        const button = root.querySelector("#mon-save");
        button.disabled = true;
        button.textContent = "保存中…";
        try {
          await api(`/api/monitor/${id}`, { method: "PATCH", body: { download_dir: dir, date_folder: dateFolder } });
          toast("监控设置已保存", "success");
          closeModal();
          await refreshMonitor();
          scheduleDashboardRefresh(300);
        } catch (err) {
          toast(err.message, "error");
          button.disabled = false;
          button.textContent = "保存设置";
        }
      });
      root.querySelector("#mon-cancel")?.addEventListener("click", async () => {
        const ok = await confirmDialog({
          title: "取消监控",
          message: `停止监控「${pl.title}」？已下载文件会保留。`,
          confirmText: "取消监控",
          danger: true,
        });
        if (!ok) return;
        try {
          await api(`/api/monitor/${encodeURIComponent(pl.platform)}/${encodeURIComponent(pl.platform_playlist_id)}/toggle`, { method: "POST" });
          toast("已取消监控", "success");
          closeModal();
          await refreshMonitor();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    },
  });
  return modal;
}

function openAddMonitor() {
  let active = "qq";
  let playlists = [];
  let selected = new Set();
  let loading = false;
  let error = null;

  const modal = openModal({
    title: "添加监控",
    subtitle: "选择平台账号里的歌单；已监控的不可重复选择。",
    width: "760px",
    body: `
      <div class="drawer-steps" style="margin-bottom:10px">
        <span class="step is-current"><span class="n">1</span>平台</span><span class="step-line"></span>
        <span class="step"><span class="n">2</span>选择</span><span class="step-line"></span>
        <span class="step"><span class="n">3</span>写入</span>
      </div>
      <div class="drawer-tabs" role="tablist" aria-label="平台">
        <button type="button" role="tab" data-add-platform="qq" aria-selected="true">QQ 音乐</button>
        <button type="button" role="tab" data-add-platform="netease" aria-selected="false">网易云音乐</button>
      </div>
      <div class="drawer-search"><div class="search-pill" style="width:100%">${icon("search")}<input id="add-search" type="search" placeholder="搜索账号里的歌单" aria-label="搜索账号里的歌单" style="border:0;background:transparent;outline:0;color:var(--text);font-size:11px;width:100%"></div></div>
      <div id="add-list" class="drawer-list">${loadingBlock("正在读取账号歌单…")}</div>`,
    footer: `
      <span class="left" id="add-count">已选 0 个歌单</span>
      <button class="btn btn-ghost" type="button" data-modal-close>取消</button>
      <button class="btn btn-primary" type="button" id="add-confirm" disabled>${icon("check")}开始监控</button>`,
    onMount: (root) => {
      const list = root.querySelector("#add-list");
      const render = () => {
        if (loading) {
          list.innerHTML = loadingBlock("正在读取账号歌单…");
          return;
        }
        if (error) {
          list.innerHTML = errorBlock(error, {
            actions: `<button class="btn btn-ghost btn-sm" type="button" id="add-login">${icon("key")}去登录</button>`,
          });
          list.querySelector("#add-login")?.addEventListener("click", () => {
            closeModal();
            openPlatformLogin(active, { onSuccess: () => openAddMonitor() });
          });
          list.querySelector("[data-retry]")?.addEventListener("click", () => load());
          return;
        }
        if (!playlists.length) {
          list.innerHTML = `<div class="pick-empty">这个账号没有返回歌单。请确认已登录，或稍后重试。</div>`;
          return;
        }
        const keyword = (root.querySelector("#add-search")?.value || "").toLowerCase();
        const visible = playlists.filter((p) => !keyword || String(p.title).toLowerCase().includes(keyword));
        list.innerHTML = visible.length
          ? visible
              .map((p) => {
                const key = `${active}:${p.id}`;
                const checked = selected.has(key) || p.monitored;
                return `<label class="pick ${p.monitored ? "is-monitored" : ""}">
                  ${coverHTML(`${active}:${p.id}`, "cover--sm", "PL", p.cover || "")}
                  <div class="pick-main"><b>${esc(p.title)}</b><span>${Number(p.track_count || 0)} 首 · ${esc(p.kind || platformName(active))}</span></div>
                  ${p.monitored ? `<span class="badge">已监控</span>` : `<input type="checkbox" data-pick="${esc(key)}" ${checked ? "checked" : ""} aria-label="选择 ${esc(p.title)}"><span class="pick-check">${icon("check")}</span>`}
                </label>`;
              })
              .join("")
          : `<div class="pick-empty">没有匹配「${esc(keyword)}」的歌单</div>`;
        list.querySelectorAll("[data-pick]").forEach((input) => {
          input.addEventListener("change", () => {
            if (input.checked) selected.add(input.dataset.pick);
            else selected.delete(input.dataset.pick);
            updateCount();
          });
        });
        updateCount();
      };
      const updateCount = () => {
        const count = selected.size;
        const countNode = root.querySelector("#add-count");
        if (countNode) countNode.textContent = `已选 ${count} 个歌单`;
        const confirm = root.querySelector("#add-confirm");
        if (confirm) confirm.disabled = count === 0;
      };
      const load = async () => {
        loading = true;
        error = null;
        render();
        try {
          const data = await api(`/api/playlists?platform=${encodeURIComponent(active)}`);
          playlists = Array.isArray(data.playlists) ? data.playlists : [];
          loading = false;
          render();
        } catch (err) {
          loading = false;
          error = err;
          render();
        }
      };
      root.querySelectorAll("[data-add-platform]").forEach((button) => {
        button.addEventListener("click", () => {
          active = button.dataset.addPlatform;
          selected = new Set();
          playlists = [];
          root.querySelectorAll("[data-add-platform]").forEach((b) => b.setAttribute("aria-selected", String(b === button)));
          load();
        });
      });
      root.querySelector("#add-search")?.addEventListener("input", render);
      root.querySelector("#add-confirm")?.addEventListener("click", async () => {
        if (!selected.size) return;
        const confirm = root.querySelector("#add-confirm");
        confirm.disabled = true;
        confirm.innerHTML = `${icon("refresh")}添加中…`;
        const failures = [];
        for (const key of [...selected]) {
          const [p, pid] = key.split(":");
          try {
            await api(`/api/monitor/${encodeURIComponent(p)}/${encodeURIComponent(pid)}/toggle`, { method: "POST" });
          } catch (err) {
            failures.push(err.message);
          }
        }
        await refreshMonitor().catch(() => {});
        scheduleDashboardRefresh(300);
        closeModal();
        if (failures.length) toast(`部分歌单添加失败：${failures[0]}`, "warn", 6000);
        else toast(`已开始监控 ${selected.size} 个歌单`, "success");
      });
      load();
    },
  });
  return modal;
}
