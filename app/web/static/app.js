/* Application bootstrap: auth, shell, hash router, theme, shortcuts. */

import {
  api,
  applyTheme,
  closeModal,
  cycleTheme,
  emit,
  esc,
  events,
  go,
  icon,
  initTheme,
  openModal,
  parseHash,
  resolvedTheme,
  setCsrf,
  setUnauthorizedHandler,
  state,
  toast,
} from "./core.js";
import {
  refreshAccounts,
  refreshDashboard,
  refreshTasks,
  startSSE,
  stopSSE,
} from "./data.js";
import { initPlayer } from "./player.js";
import * as overview from "./pages/overview.js";
import * as discover from "./pages/discover.js";
import * as monitor from "./pages/monitor.js";
import * as downloads from "./pages/downloads.js";
import * as search from "./pages/search.js";
import * as settings from "./pages/settings.js";
import * as logs from "./pages/logs.js";

const routes = { overview, discover, monitor, downloads, search, settings, logs };
const routeLabels = {
  overview: "总览",
  discover: "发现",
  monitor: "监控",
  downloads: "下载",
  search: "搜索",
  settings: "配置",
  logs: "日志",
};
let routeToken = 0;
let currentCleanup = null;
let authMode = "login";

const appShell = document.getElementById("app-shell");
const authRoot = document.getElementById("auth-root");
const pageRoot = document.getElementById("page-root");
const mobileNav = document.getElementById("mobile-nav");

function authLoading() {
  authRoot.innerHTML = `<div class="auth-loading"><span class="mini-spinner" aria-hidden="true"></span><span>正在检查会话…</span></div>`;
}

function showAuth(mode = "login", message = "") {
  authMode = mode === "setup" ? "setup" : "login";
  authRoot.hidden = false;
  appShell.hidden = true;
  if (mobileNav) mobileNav.hidden = true;
  document.getElementById("player-bar").hidden = true;
  document.getElementById("mobile-mini").hidden = true;
  document.getElementById("user-menu").hidden = true;
  stopSSE();
  const setup = authMode === "setup";
  authRoot.innerHTML = `
    <div class="auth-screen">
      <div class="auth-hero">
        <div class="eyebrow">Music Monitor <span class="cn">深夜唱片店</span></div>
        <h1>深夜<br><em>唱片店</em></h1>
        <p class="lead">歌单在后台安静地巡检，新歌落下时自动入库。<b>单用户、自托管、局域网。</b>登录后，所有下载、监控和推荐都在同一张试听台上。</p>
        <div class="auth-art" aria-hidden="true">
          <div class="cover art-hero sleeve"><span class="cv-tag">MM-041</span></div>
          <div class="vinyl"></div>
          <div class="auth-stamp"><div>OPEN<br>24 HOURS<br>LISTENING</div></div>
        </div>
      </div>
      <div class="auth-card">
        <div class="eyebrow">${setup ? "First Run" : "Welcome Back"} <span class="cn">${setup ? "首次设置" : "登录"}</span></div>
        <h2>${setup ? "给店门上把锁" : "欢迎回来"}</h2>
        <p class="sub">${setup ? "设置一个应用密码。它只保护这台 NAS 上的 Music Monitor，不会上传到任何地方。" : "输入应用密码继续。会话默认保留 30 天。"}</p>
        <form class="auth-form" id="auth-form" autocomplete="on">
          <div class="form-field">
            <label class="form-label" for="auth-password">${setup ? "设置应用密码" : "应用密码"} <small>${setup ? "至少 8 位" : "单用户"}</small></label>
            <input class="input" id="auth-password" name="password" type="password" autocomplete="${setup ? "new-password" : "current-password"}" placeholder="••••••••" required autofocus>
          </div>
          ${setup ? `<div class="form-field"><label class="form-label" for="auth-confirm">再输入一次 <small>确认</small></label><input class="input" id="auth-confirm" type="password" autocomplete="new-password" placeholder="••••••••" required></div>` : ""}
          <div class="form-error" id="auth-error" role="alert">${icon("alert")}<span>${esc(message)}</span></div>
          <button class="btn btn-primary auth-submit" type="submit" id="auth-submit">${setup ? "设置并进入" : "登录"}</button>
        </form>
        <div class="auth-meta"><span>local-first · no cdn</span><span id="auth-version">Music Monitor v2</span></div>
      </div>
    </div>`;
  const form = document.getElementById("auth-form");
  const password = document.getElementById("auth-password");
  const errorBox = document.getElementById("auth-error");
  const submit = document.getElementById("auth-submit");
  const showError = (text) => {
    errorBox.classList.toggle("is-visible", Boolean(text));
    errorBox.querySelector("span").textContent = text || "";
  };
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const pwd = password.value;
    if (!pwd) {
      showError("请输入密码");
      return;
    }
    if (setup) {
      if (pwd.length < 8) {
        showError("密码至少 8 位");
        return;
      }
      const confirm = document.getElementById("auth-confirm").value;
      if (pwd !== confirm) {
        showError("两次输入的密码不一致");
        return;
      }
    }
    submit.disabled = true;
    submit.textContent = setup ? "正在创建…" : "正在登录…";
    showError("");
    try {
      const data = await api(`/api/auth/${setup ? "setup" : "login"}`, {
        method: "POST",
        body: { password: pwd },
        silent: true,
      });
      setCsrf(data.csrf_token);
      state.auth.authenticated = true;
      state.auth.needs_setup = false;
      await bootApp();
    } catch (err) {
      showError(err.message || "登录失败");
    } finally {
      submit.disabled = false;
      submit.textContent = setup ? "设置并进入" : "登录";
    }
  });
  setTimeout(() => password?.focus(), 80);
  document.getElementById("auth-version").textContent = `Music Monitor v2 · ${setup ? "首次设置" : "本地会话"}`;
}

async function boot() {
  authLoading();
  initTheme();
  try {
    const status = await api("/api/auth/status", { silent: true });
    state.auth = status;
    setCsrf(status.csrf_token);
    if (status.needs_setup) {
      showAuth("setup");
      return;
    }
    if (!status.authenticated) {
      showAuth("login");
      return;
    }
    await bootApp();
  } catch (err) {
    authRoot.innerHTML = `
      <div class="auth-loading" style="flex-direction:column">
        <span class="empty-ico">${icon("alert")}</span>
        <b style="font-family:var(--font-serif);font-size:18px;color:var(--text)">无法连接后端</b>
        <span>${esc(err.message || "网络连接失败")}</span>
        <button class="btn btn-ghost btn-sm" type="button" id="boot-retry">${icon("refresh")}重试</button>
      </div>`;
    document.getElementById("boot-retry")?.addEventListener("click", boot);
  }
}

async function bootApp() {
  authRoot.hidden = true;
  appShell.hidden = false;
  if (mobileNav) mobileNav.hidden = false;
  document.getElementById("side-version").textContent = "v2.0.1";
  await Promise.allSettled([refreshDashboard(), refreshTasks(), refreshAccounts()]);
  startSSE();
  initPlayer();
  const route = parseHash();
  if (!location.hash || !routes[route.route]) go("overview");
  else renderRoute();
  updateShellData();
  if (!bootApp.clockBound) {
    bootApp.clockBound = true;
    setInterval(updateClock, 20000);
  }
  updateClock();
}

function updateClock() {
  const date = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  const node = document.getElementById("topbar-clock");
  if (node) {
    node.textContent = `${date.getFullYear()}.${pad(date.getMonth() + 1)}.${pad(date.getDate())} · ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }
}

function updateShellData() {
  const d = state.dashboard;
  const counts = state.taskCounts || {};
  const active = (counts.queued || 0) + (counts.downloading || 0);
  const monitorCount = Number(d?.monitor?.count || 0);
  const dlBadge = document.getElementById("nav-download-count");
  if (dlBadge) {
    dlBadge.textContent = String(active);
    dlBadge.hidden = !active;
  }
  const monBadge = document.getElementById("nav-monitor-count");
  if (monBadge) {
    monBadge.textContent = String(monitorCount);
    monBadge.hidden = !monitorCount;
  }
  const side = document.getElementById("side-health");
  if (side) {
    const health = d?.monitor?.health || {};
    const values = Object.values(health);
    const latest = values.reduce((m, h) => Math.max(m, Number(h?.last_check_at || 0)), 0);
    const failures = values.reduce((s, h) => s + Number(h?.consecutive_failures || 0), 0);
    side.innerHTML = `<span class="beacon ${failures || !latest ? "beacon--warn" : ""}" aria-hidden="true"></span><div><b>上次检查 · ${latest ? relativeText(latest) : "尚未检查"}</b><span>${failures ? `连续失败 ${failures} 次` : "监控进程运行中"}</span></div>`;
  }
}

function relativeText(ts) {
  const diff = Math.max(0, Math.floor(Date.now() / 1000 - Number(ts || 0)));
  if (diff < 60) return "刚刚";
  if (diff < 3600) return `${Math.round(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.round(diff / 3600)} 小时前`;
  return "超过一天";
}

function updateNav(route) {
  document.querySelectorAll("[data-route]").forEach((link) => {
    const active = link.dataset.route === route;
    if (active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  const labels = routeLabels;
  const context = document.getElementById("page-context");
  if (context) context.textContent = labels[route] || "总览";
  document.querySelectorAll("#mobile-nav [data-route]").forEach((link) => {
    if (link.dataset.route === route) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
}

async function renderRoute() {
  if (!state.auth.authenticated) return;
  const { route, query } = parseHash();
  const name = routes[route] ? route : "overview";
  if (!routes[route]) {
    go("overview");
    return;
  }
  const token = ++routeToken;
  if (typeof currentCleanup === "function") {
    try {
      currentCleanup();
    } catch {
      /* ignore */
    }
  }
  currentCleanup = null;
  state.page = { name, query };
  updateNav(name);
  pageRoot.innerHTML = `<div class="loading-block"><span class="spinner-lg" aria-hidden="true"></span><span>正在打开${routeLabels[name]}…</span></div>`;
  try {
    const cleanup = await routes[name].render(pageRoot, query);
    if (token !== routeToken) {
      if (typeof cleanup === "function") cleanup();
      return;
    }
    currentCleanup = typeof cleanup === "function" ? cleanup : null;
  } catch (err) {
    if (token !== routeToken) return;
    pageRoot.innerHTML = `<div class="error-state"><span class="empty-ico">${icon("alert")}</span><h3>页面加载失败</h3><p>${esc(err.message || "未知错误")}</p><div class="actions"><button class="btn btn-ghost btn-sm" type="button" id="page-retry">${icon("refresh")}重试</button></div></div>`;
    document.getElementById("page-retry")?.addEventListener("click", renderRoute);
  }
  document.querySelector(".main")?.scrollTo({ top: 0, behavior: "instant" });
  applyTheme(state.themeMode);
}

function handleUnauthorized() {
  if (!state.auth.authenticated && authRoot && !authRoot.hidden) return;
  state.auth.authenticated = false;
  stopSSE();
  closeModal();
  showAuth("login", "会话已过期，请重新登录");
}

function openIssues() {
  const count = state.taskCounts || {};
  const failed = Number(count.failed || 0);
  const health = state.dashboard?.monitor?.health || {};
  const healthIssues = Object.entries(health).filter(([, h]) => Number(h?.consecutive_failures || 0) > 0);
  const tasks = (state.tasks || []).filter((t) => t.status === "failed").slice(0, 6);
  const body = `
    <div class="issue-list">
      ${failed ? `<div class="issue-row"><span class="status status--bad"><span class="dot"></span>${failed} 个下载失败</span><a href="#/downloads" data-modal-close class="link">去下载页处理 ${icon("chevron-right")}</a></div>` : ""}
      ${healthIssues.length ? healthIssues.map(([p, h]) => `<div class="issue-row"><span class="status status--wait"><span class="dot"></span>${esc(p === "qq" ? "QQ 音乐" : "网易云")} 连续失败 ${h.consecutive_failures} 次</span><span class="mono-inline">${esc(h.last_error || "")}</span></div>`).join("") : ""}
      ${tasks.map((task) => `<div class="issue-row"><span class="status status--bad"><span class="dot"></span>${esc(task.song_name)}</span><span class="mono-inline">${esc(task.error || "下载失败")}</span></div>`).join("")}
      ${!failed && !healthIssues.length ? `<div class="empty-state" style="min-height:120px"><span class="empty-ico">${icon("check")}</span><h3>没有需要处理的事项</h3><p>下载队列与巡检都正常。</p></div>` : ""}
    </div>`;
  openModal({
    title: "需要处理",
    subtitle: "失败任务与巡检异常都会在这里汇总。",
    body,
    width: "520px",
    footer: `<button class="btn btn-ghost" type="button" data-modal-close>关闭</button>`,
  });
}

function bindShell() {
  window.addEventListener("hashchange", renderRoute);
  events.addEventListener("route", renderRoute);
  document.addEventListener("click", (event) => {
    const themeButton = event.target.closest("[data-theme-mode]");
    if (themeButton) applyTheme(themeButton.dataset.themeMode);
  });
  document.getElementById("theme-btn")?.addEventListener("click", cycleTheme);
  const userBtn = document.getElementById("user-btn");
  const userMenu = document.getElementById("user-menu");
  userBtn?.addEventListener("click", (event) => {
    event.stopPropagation();
    userMenu.hidden = !userMenu.hidden;
    userBtn.setAttribute("aria-expanded", String(!userMenu.hidden));
  });
  document.addEventListener("click", (event) => {
    if (userMenu && !userMenu.hidden && !event.target.closest(".user-wrap")) {
      userMenu.hidden = true;
      userBtn?.setAttribute("aria-expanded", "false");
    }
  });
  document.getElementById("user-settings")?.addEventListener("click", () => {
    userMenu.hidden = true;
    go("settings");
  });
  document.getElementById("user-logout")?.addEventListener("click", async () => {
    userMenu.hidden = true;
    try {
      await api("/api/auth/logout", { method: "POST" });
    } catch {
      /* ignore */
    }
    state.auth.authenticated = false;
    stopSSE();
    showAuth("login", "已退出登录");
  });
  document.getElementById("bell-btn")?.addEventListener("click", openIssues);
  const searchForm = document.getElementById("global-search-form");
  searchForm?.addEventListener("submit", (event) => {
    event.preventDefault();
    const q = document.getElementById("global-search-input").value.trim();
    if (q) go("search", { q });
    else go("search");
  });
  document.querySelector("[data-global-search]")?.addEventListener("click", () => go("search"));
  document.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      if (!state.auth.authenticated) return;
      go("search");
      setTimeout(() => document.querySelector("#page-root #search-q")?.focus(), 120);
    }
  });
  events.addEventListener("tasks", updateShellData);
  events.addEventListener("dashboard", updateShellData);
  events.addEventListener("unauthorized", handleUnauthorized);
  events.addEventListener("sse", (event) => {
    const status = document.querySelector("#sse-status");
    if (status) status.textContent = event.detail.connected ? "SSE 已连接" : "SSE 重连中";
  });
}

setUnauthorizedHandler(handleUnauthorized);
bindShell();
boot();
