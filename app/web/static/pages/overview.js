/* Overview page. */

import {
  api,
  coverHTML,
  esc,
  events,
  fmtCountdown,
  fmtDateTime,
  fmtRelative,
  go,
  icon,
  platformBadge,
  state,
  toast,
} from "../core.js";
import { confirmDialog } from "../core.js";
import { refreshAccounts, refreshDashboard, scheduleDashboardRefresh } from "../data.js";
import { openPlatformLogin } from "../platform-login.js";
import {
  accountCard,
  emptyBlock,
  errorBlock,
  healthStrip,
  pageHead,
  playlistMiniRow,
  sectionHead,
  skeletonRows,
  taskMiniRow,
} from "../ui.js";

let rootRef = null;
let handler = null;

export async function render(root) {
  rootRef = root;
  try {
    await refreshDashboard();
  } catch (err) {
    root.innerHTML = `${pageHead({ eyebrow: "Overview 总览", title: "今晚的<em>唱片架</em>" })}${errorBlock(err)}`;
    root.querySelector("[data-retry]")?.addEventListener("click", () => render(root));
    return;
  }
  paint();
  handler = () => paint();
  events.addEventListener("dashboard", handler);
  const tick = setInterval(updateCountdowns, 1000);
  const click = (event) => onClick(event);
  root.addEventListener("click", click);
  return () => {
    events.removeEventListener("dashboard", handler);
    clearInterval(tick);
    root.removeEventListener("click", click);
  };
}

function updateCountdowns() {
  document.querySelectorAll("[data-countdown-to]").forEach((node) => {
    const ts = Number(node.dataset.countdownTo || 0);
    if (ts) node.textContent = fmtCountdown(ts);
  });
}

function paint() {
  if (!rootRef) return;
  const d = state.dashboard;
  if (!d) return;
  const counts = d.tasks?.counts || {};
  const active = (counts.queued || 0) + (counts.downloading || 0);
  const completed = (counts.completed || 0) + (counts.local_exists || 0);
  const playlists = d.monitor?.playlists || [];
  const tasks = d.tasks?.recent || [];
  const accounts = state.accounts || d.accounts || {};
  const batches = d.batches || [];
  const hasAccounts = Object.keys(accounts).length > 0;
  rootRef.innerHTML = `
    ${pageHead({
      eyebrow: `Overview <span class="cn">总览</span>`,
      title: "今晚的<em>唱片架</em>",
      sub: `<b>${Number(d.monitor?.count || 0)}</b> 个歌单在听 · 队列 <b>${active}</b> 首 · 已入库 <b>${completed}</b> 首 · 曲库 <b>${Number(d.library_count || 0)}</b> 首`,
      actions: `
        <a class="btn btn-ghost" href="#/monitor">${icon("plus")}添加监控</a>
        <button class="btn btn-primary" type="button" data-action="check-now">${icon("refresh")}立即检查全部</button>`,
    })}
    <div style="margin-top:14px">${healthStrip(d)}</div>
    <div class="ov-layout">
      <div class="ov-main">
        <section class="ov-section">
          ${sectionHead("监控歌单", `<span class="count">${String(Number(d.monitor?.count || 0)).padStart(2, "0")}</span>`, `<a class="link" href="#/monitor">管理全部 ${icon("chevron-right")}</a>`)}
          <div class="card card--flush playlist-mini-list">
            ${playlists.length ? playlists.map(playlistMiniRow).join("") : emptyBlock({
              iconName: "radar",
              title: "还没有监控歌单",
              text: "从平台账号选几张唱片，之后新歌会自动入库。",
              actions: `<a class="btn btn-primary btn-sm" href="#/monitor">去监控页添加</a>`,
            })}
          </div>
        </section>

        <section class="ov-section">
          ${sectionHead("最近任务", `<span class="count">LIVE</span>`, `<a class="link" href="#/downloads">全部任务 ${icon("chevron-right")}</a>`)}
          <div class="card card--flush">
            ${tasks.length ? tasks.slice(0, 6).map(taskMiniRow).join("") : emptyBlock({
              iconName: "download",
              title: "队列是空的",
              text: "从发现或搜索里挑一首歌，下载进度会实时出现在这里。",
              actions: `<a class="btn btn-ghost btn-sm" href="#/discover">去发现</a>`,
            })}
          </div>
        </section>

        ${batches.length ? `<section class="ov-section">
          ${sectionHead("最近批次", `<span class="count">${batches.length}</span>`, `<a class="link" href="#/logs">查看日志 ${icon("chevron-right")}</a>`)}
          <div class="card card--flush batch-list">
            ${batches.slice(0, 4).map((b) => `<div class="batch-row"><span class="beacon ${b.status === "reported" ? "" : "beacon--warn"}" aria-hidden="true"></span><b>${esc(b.title || "未命名批次")}</b><span>${esc((b.platform || "").toUpperCase())}</span><span class="right">${b.finished_at ? fmtDateTime(b.finished_at) : "进行中"}</span></div>`).join("")}
          </div>
        </section>` : ""}
      </div>

      <aside class="ov-side">
        <section class="ov-section">
          ${sectionHead("平台账号", `<span class="count">${hasAccounts ? "02" : "—"}</span>`, `<a class="link" href="#/settings?section=accounts">账号设置 ${icon("chevron-right")}</a>`)}
          <div class="account-grid">
            ${hasAccounts ? Object.entries(accounts).map(([platform, account]) => accountCard(account, platform)).join("") : emptyBlock({ iconName: "user", title: "还没有账号状态", text: "打开配置页查看两个平台的登录状态。", actions: `<a class="btn btn-ghost btn-sm" href="#/settings?section=accounts">打开配置</a>` })}
          </div>
        </section>

        <section class="ov-section">
          ${sectionHead("快捷操作")}
          <div class="quick-4">
            <button type="button" data-action="check-now">${icon("radar")}<b>立即巡检</b><span>后台异步执行</span></button>
            <a class="quick-link" href="#/monitor">${icon("plus")}<b>添加监控</b><span>从账号歌单选择</span></a>
            <a class="quick-link" href="#/downloads">${icon("download")}<b>打开下载</b><span>${active} 个任务在队列</span></a>
            <a class="quick-link" href="#/logs">${icon("terminal")}<b>查看日志</b><span>增量轮询</span></a>
          </div>
        </section>

        <section class="ov-section">
          ${sectionHead("队列快照", `<span class="count">SSE</span>`, `<a class="link" href="#/downloads">下载台 ${icon("chevron-right")}</a>`)}
          <div class="card card--flush">
            <div class="queue">
              <div class="queue-row"><span class="status status--run"><span class="dot"></span>正在下载</span><div class="bar"><i style="width:${active ? "60%" : "0"}"></i></div><strong>${counts.downloading || 0} 首</strong></div>
              <div class="queue-row"><span class="status status--muted"><span class="dot"></span>等待队列</span><div class="bar"><i style="width:0"></i></div><strong>${counts.queued || 0} 首</strong></div>
              <div class="queue-row"><span class="status status--wait"><span class="dot"></span>等待重试</span><div class="bar"><i style="width:20%;background:var(--warn)"></i></div><strong>${counts.waiting_for_retry || 0} 首</strong></div>
              <div class="queue-row"><span class="status status--ok"><span class="dot"></span>已入库</span><div class="bar"><i style="width:100%;background:var(--ok)"></i></div><strong>${completed} 首</strong></div>
            </div>
          </div>
        </section>
      </aside>
    </div>`;
  updateCountdowns();
}

async function onClick(event) {
  const check = event.target.closest('[data-action="check-now"]');
  if (check) {
    check.disabled = true;
    const old = check.innerHTML;
    check.innerHTML = `${icon("refresh")}检查中…`;
    try {
      const data = await api("/api/monitor/check-now", { method: "POST" });
      toast(data.message || "已触发检查", "success");
      scheduleDashboardRefresh(1200);
      setTimeout(() => refreshDashboard().catch(() => {}), 2500);
    } catch (err) {
      toast(err.message, "error");
    } finally {
      check.disabled = false;
      check.innerHTML = old;
    }
    return;
  }
  const login = event.target.closest("[data-account-login], [data-account-relogin]");
  if (login) {
    const platform = login.dataset.accountLogin || login.dataset.accountRelogin;
    openPlatformLogin(platform);
    return;
  }
  const logout = event.target.closest("[data-account-logout]");
  if (logout) {
    const platform = logout.dataset.accountLogout;
    const ok = await confirmDialog({
      title: "退出平台账号",
      message: `确定退出${platform === "qq" ? "QQ 音乐" : "网易云音乐"}吗？退出后监控和搜索会暂停，直到重新登录。`,
      confirmText: "退出登录",
      danger: true,
    });
    if (!ok) return;
    try {
      await api(`/api/accounts/${platform}/logout`, { method: "POST" });
      toast("已退出平台账号", "success");
      await refreshAccounts();
      await refreshDashboard();
    } catch (err) {
      toast(err.message, "error");
    }
  }
  const retry = event.target.closest("[data-retry]");
  if (retry) {
    try {
      await refreshDashboard();
    } catch (err) {
      toast(err.message, "error");
    }
  }
}
