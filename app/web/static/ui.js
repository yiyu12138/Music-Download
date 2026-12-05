/* Reusable HTML fragments for pages. */

import {
  coverHTML,
  esc,
  fmtCountdown,
  fmtDuration,
  fmtRelative,
  fmtSize,
  icon,
  platformBadge,
  platformName,
  state,
  statusMeta,
  statusTag,
  now,
  withBase,
} from "./core.js";

export function pageHead({ eyebrow = "", title = "", sub = "", actions = "", cls = "" }) {
  return `
    <div class="page-head ${cls}">
      <div>
        ${eyebrow ? `<div class="eyebrow">${eyebrow}</div>` : ""}
        <h1 class="page-title">${title}</h1>
        ${sub ? `<p class="page-sub">${sub}</p>` : ""}
      </div>
      ${actions ? `<div class="head-actions">${actions}</div>` : ""}
    </div>`;
}

export function sectionHead(title, extra = "", action = "") {
  return `<div class="section-head"><h2>${title} ${extra}</h2>${action}</div>`;
}

export function emptyBlock({ iconName = "disc", title = "还没有内容", text = "", actions = "" } = {}) {
  return `
    <div class="empty-state">
      <span class="empty-ico">${icon(iconName)}</span>
      <h3>${esc(title)}</h3>
      ${text ? `<p>${text}</p>` : ""}
      ${actions ? `<div class="actions">${actions}</div>` : ""}
    </div>`;
}

export function errorBlock(err, { retry = true, actions = "" } = {}) {
  const message = err?.message || String(err || "未知错误");
  return `
    <div class="error-state">
      <span class="empty-ico">${icon("alert")}</span>
      <h3>加载失败</h3>
      <p>${esc(message)}</p>
      ${err?.status ? `<pre>HTTP ${esc(err.status)}${err?.data?.error?.code ? ` · ${esc(err.data.error.code)}` : ""}</pre>` : ""}
      <div class="actions">
        ${retry ? `<button class="btn btn-ghost btn-sm" type="button" data-retry>${icon("refresh")}重试</button>` : ""}
        ${actions}
      </div>
    </div>`;
}

export function skeletonRows(count = 4) {
  return `<div class="skeleton-stack">${Array.from({ length: count })
    .map(
      () => `<div class="skeleton-row"><span class="skeleton sk-cover"></span><div class="sk-lines"><div class="skeleton skeleton-line w40"></div><div class="skeleton skeleton-line w80"></div></div></div>`
    )
    .join("")}</div>`;
}

export function loadingBlock(text = "正在读取…") {
  return `<div class="loading-block"><span class="spinner-lg" aria-hidden="true"></span><span>${esc(text)}</span></div>`;
}

export function splitSong(task) {
  const name = String(task?.song_name || task?.name || "未命名歌曲");
  const artist = String(task?.artist || task?.artist_text || "");
  if (artist && name.endsWith(` - ${artist}`)) return { name: name.slice(0, -(artist.length + 3)), artist };
  return { name, artist };
}

export function trackTitle(track) {
  const name = track?.name || track?.display_name || "未命名歌曲";
  const artist = track?.artist_text || (Array.isArray(track?.artists) ? track.artists.join(" / ") : track?.artists) || "";
  return { name, artist };
}

export function taskRow(task, { actions = true } = {}) {
  const { name, artist } = splitSong(task);
  const meta = statusMeta(task.status);
  const active = ["downloading", "queued", "waiting_for_retry"].includes(task.status);
  const progress = Math.max(0, Math.min(100, Number(task.progress || 0)));
  const cover = coverHTML(`${task.platform}:${task.track_id || task.id}`, "", `MM-${String(task.id || 0).padStart(3, "0")}`, task.cover_url || task.cover || "");
  const isWaiting = task.status === "waiting_for_retry";
  const retryAt = Number(task.retry_at || 0);
  const fileSize = task.file_size ? fmtSize(task.file_size) : "";
  const dir = task.download_dir || "";
  const error = task.error || "";
  const progressLabel = isWaiting ? `等待重试 ${fmtCountdown(retryAt)}` : `${progress}%`;
  const metaLine = [
    task.quality ? `<span class="badge">${esc(task.quality)}</span>` : "",
    fileSize ? `<span>${fileSize}</span>` : "",
    dir ? `<span class="sep"></span><span class="dl-dir">${esc(dir)}</span>` : "",
  ].filter(Boolean).join("");
  const actionButtons = actions
    ? `
      ${["queued", "downloading"].includes(task.status) ? `<button class="icon-btn danger" type="button" data-task-action="cancel" data-task-id="${task.id}" aria-label="取消 ${esc(name)}">${icon("x")}</button>` : ""}
      ${["failed", "cancelled", "waiting_for_retry"].includes(task.status) ? `<button class="icon-btn" type="button" data-task-action="retry" data-task-id="${task.id}" aria-label="重试 ${esc(name)}">${icon("refresh")}</button>` : ""}
      ${task.file_url ? `<a class="icon-btn" href="${esc(withBase(task.file_url))}" download aria-label="下载文件 ${esc(name)}">${icon("download-file")}</a>` : ""}
      ${task.file_path && ["completed", "local_exists"].includes(task.status) ? `<button class="icon-btn" type="button" data-task-action="refresh-metadata" data-task-id="${task.id}" data-task-path="${esc(task.file_path)}" aria-label="刷新元数据 ${esc(name)}">${icon("tag")}</button>` : ""}
      ${["completed", "local_exists", "failed", "cancelled"].includes(task.status) ? `<button class="icon-btn" type="button" data-task-action="remove" data-task-id="${task.id}" aria-label="移除任务 ${esc(name)}">${icon("trash")}</button>` : ""}
    `
    : "";
  return `
    <div class="dl-row" data-task-id="${task.id}" data-status="${esc(task.status || "")}">
      <span class="dl-state">${active ? `<span class="mini-spinner" aria-hidden="true"></span>` : `<span class="beacon beacon--${meta.tone === "ok" ? "ok" : meta.tone === "bad" ? "bad" : meta.tone === "wait" ? "warn" : "muted"}" aria-hidden="true"></span>`}</span>
      ${cover}
      <div class="dl-main">
        <div class="dl-title"><b>${esc(name)}</b><span>${esc(artist)}</span>${state.metadataIssues?.[task.file_path] ? `<span class="badge badge--warn">元数据</span>` : ""}</div>
        <div class="dl-meta">${metaLine}</div>
        ${error ? `<div class="dl-error">${icon("alert")}<span>${esc(error)}</span></div>` : ""}
      </div>
      <div class="dl-progress">
        <div class="top">
          <b class="${task.status === "failed" ? "bad" : isWaiting ? "warn" : ""}">${esc(statusMeta(task.status).label)}</b>
          <span ${isWaiting ? `data-countdown-to="${retryAt}"` : ""}>${esc(progressLabel)}</span>
        </div>
        <div class="progress ${task.status === "failed" ? "progress--bad" : isWaiting ? "progress--warn" : task.status === "completed" || task.status === "local_exists" ? "progress--ok" : ""}"><i style="width:${active || task.status === "failed" || task.status === "completed" || task.status === "local_exists" ? progress : 0}%"></i></div>
      </div>
      <div class="dl-actions">${actionButtons}</div>
    </div>`;
}

export function taskMiniRow(task) {
  const { name, artist } = splitSong(task);
  const meta = statusMeta(task.status);
  const progress = Math.max(0, Math.min(100, Number(task.progress || 0)));
  return `
    <div class="task">
      <span class="task-state">${["queued", "downloading"].includes(task.status) ? `<span class="mini-spinner" aria-hidden="true"></span>` : `<span class="beacon beacon--${meta.tone === "ok" ? "ok" : meta.tone === "bad" ? "bad" : meta.tone === "wait" ? "warn" : "muted"}" aria-hidden="true"></span>`}</span>
      ${coverHTML(`${task.platform}:${task.track_id || task.id}`, "cover--sm", `MM-${String(task.id || 0).padStart(3, "0")}`, task.cover_url || task.cover || "")}
      <div class="task-main">
        <div class="task-title"><b>${esc(name)}</b><span>${esc(artist)}</span></div>
        <div class="task-meta"><span>${esc(task.quality || "—")}</span><span class="sep"></span><span>${esc(statusMeta(task.status).label)}</span></div>
      </div>
      <div class="task-progress">
        <div class="task-progress-top"><span>${task.status === "waiting_for_retry" ? "冷却中" : statusMeta(task.status).label}</span><b>${task.status === "waiting_for_retry" ? `<span data-countdown-to="${task.retry_at}">${fmtCountdown(task.retry_at)}</span>` : `${progress}%`}</b></div>
        <div class="progress ${task.status === "failed" ? "progress--bad" : task.status === "waiting_for_retry" ? "progress--warn" : ""}"><i style="width:${progress}%"></i></div>
      </div>
    </div>`;
}

export function accountStatus(account) {
  if (!account?.logged_in) return { label: "未登录", tone: "muted", icon: "alert" };
  if (Number(account.cooldown_until || 0) > now()) return { label: "额度冷却", tone: "wait", icon: "clock" };
  return { label: "已登录", tone: "ok", icon: "check" };
}

export function accountCard(account = {}, platform = "") {
  const p = platform || account.platform || "qq";
  const status = accountStatus(account);
  const name = account.logged_in ? account.nickname || platformName(p) : `${platformName(p)} 账号`;
  const cooldown = Number(account.cooldown_until || 0) > now();
  return `
    <article class="card acct-card">
      <div class="acct-head">
        ${platformMarkSafe(p)}
        <div class="acct-name"><b>${esc(name)}</b><span>${esc(platformName(p))}${account.user_id ? ` · ID ${esc(account.user_id)}` : ""}</span></div>
        <span class="status status--${status.tone}"><span class="dot" aria-hidden="true"></span>${status.label}</span>
      </div>
      <div class="acct-note">${icon(status.icon)}<span>${account.logged_in ? (cooldown ? `官方额度冷却中 · <span class="acct-cooldown" data-countdown-to="${account.cooldown_until}">${fmtCountdown(account.cooldown_until)}</span>` : "会话有效，实时状态以平台接口为准") : "登录后可浏览歌单、搜索与接收推荐"}</span></div>
      <div class="acct-actions">
        ${account.logged_in
          ? `<button class="btn btn-ghost btn-sm" type="button" data-account-relogin="${p}">重新登录</button><button class="btn btn-quiet btn-sm" type="button" data-account-logout="${p}">退出</button>`
          : `<button class="btn btn-primary btn-sm" type="button" data-account-login="${p}">去登录</button>`}
      </div>
    </article>`;
}

function platformMarkSafe(platform) {
  return `<span class="plat plat--${platform === "qq" ? "qq" : "ne"}" aria-hidden="true">${platform === "qq" ? "QQ" : "NE"}</span>`;
}

export function healthStrip(dashboard) {
  const health = dashboard?.monitor?.health || {};
  const values = Object.values(health);
  const latest = values.reduce((max, h) => Math.max(max, Number(h?.last_check_at || 0)), 0);
  const latestSuccess = values.reduce((max, h) => Math.max(max, Number(h?.last_success_at || 0)), 0);
  const failures = values.reduce((sum, h) => sum + Number(h?.consecutive_failures || 0), 0);
  const error = values.find((h) => h?.last_error)?.last_error || "";
  const running = dashboard?.supervisor?.monitor?.running;
  const hasError = values.some((h) => Boolean(h?.last_error));
  const noSuccess = Boolean(latest) && !latestSuccess;
  const bad = failures > 0 || noSuccess || hasError || !latest;
  const tone = bad || running === false ? "warn" : "ok";
  const label = !latest ? "尚未检查" : failures > 0 ? "巡检需要关注" : noSuccess ? "尚未成功 · 检查账号" : running === false ? "巡检循环未运行" : "运行正常";
  const counts = dashboard?.tasks?.counts || {};
  const active = (counts.queued || 0) + (counts.downloading || 0);
  const completed = (counts.completed || 0) + (counts.local_exists || 0);
  return `
    <section class="health ${tone === "warn" ? "health--warn" : ""}" aria-label="服务健康状态">
      <div class="health-main">
        <span class="beacon ${tone === "warn" ? "beacon--warn" : ""}" aria-hidden="true"></span>
        <div>
          <span class="health-kicker">上次检查 / LAST CHECK</span>
          <strong class="health-value">${latest ? fmtRelative(latest) : "尚未检查"}${latest ? `<small>${esc(new Date(latest * 1000).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" }))}</small>` : ""}</strong>
          <span class="health-sub">上次成功 ${latestSuccess ? fmtRelative(latestSuccess) : "—"}</span>
        </div>
      </div>
      <div class="health-stats">
        <div class="health-stat"><strong>${Number(dashboard?.monitor?.count || 0)}</strong><span>监控歌单</span></div>
        <div class="health-stat"><strong>${active}</strong><span>队列任务</span></div>
        <div class="health-stat"><strong>${completed}<small>首</small></strong><span>已入库</span></div>
      </div>
      ${error || failures || noSuccess ? `<div class="health-flag">${icon("alert")}<span><b>${failures ? `连续失败 ${failures} 次` : "需要处理"}</b>${error ? ` · ${esc(error)}` : !latestSuccess ? " · 尚未成功登录平台" : ""}</span></div>` : ""}
      <div class="health-state">
        <span class="status status--${tone === "warn" ? "wait" : "ok"}"><span class="dot" aria-hidden="true"></span>${label}</span>
        <span class="time">${dashboard?.supervisor?.monitor?.interval ? `间隔 ${dashboard.supervisor.monitor.interval}s` : "后台巡检"}</span>
      </div>
    </section>`;
}

export function playlistMiniRow(pl) {
  return `
    <div class="pl-row">
      ${coverHTML(`${pl.platform}:${pl.platform_playlist_id || pl.id}`, "cover--md", `MM-${String(pl.id || 0).padStart(3, "0")}`, pl.cover_url || pl.cover || "")}
      <div class="pl-main">
        <div class="pl-title"><b>${esc(pl.title || "未命名歌单")}</b>${platformBadge(pl.platform)}</div>
        <div class="pl-meta"><span>${Number(pl.track_count || 0)} 首</span><span class="sep"></span><span class="path">${esc(pl.resolved_dir || pl.download_dir || "使用默认目录")}</span>${pl.last_error ? `<span class="sep"></span><span class="text-bad">${esc(truncateText(pl.last_error, 26))}</span>` : ""}</div>
      </div>
      <div class="pl-side"><div class="pl-check"><span>上次检查</span><b>${esc(fmtRelative(pl.last_check_at))}</b></div></div>
    </div>`;
}

function truncateText(text, n) {
  const s = String(text || "");
  return s.length > n ? `${s.slice(0, n - 1)}…` : s;
}

export function trackRow(item, { platform = "" } = {}) {
  const p = platform || item.platform || "";
  const { name, artist } = trackTitle(item);
  const duration = item.duration ? fmtDuration(item.duration) : "";
  const status = item.status;
  const local = item.local_info;
  const quality = item.quality || local?.quality || "";
  const statusMarkup = local
    ? `<span class="local-tag">${icon("check")}本地已存在${local.quality ? ` · ${esc(local.quality)}` : ""}</span>`
    : status
      ? statusTag(status)
      : `<span class="faint">未下载</span>`;
  return `
    <div class="track-row" data-track-id="${esc(item.id)}" data-platform="${esc(p)}">
      ${coverHTML(`${p}:${item.id}`, "", `MM-${String(absHash(item.id) % 999 + 1).padStart(3, "0")}`, item.cover || "")}
      <div class="track-main">
        <div class="track-title"><b>${esc(name)}</b><span>${esc(artist)}</span></div>
        <div class="track-meta"><span>${esc(item.album || "未知专辑")}</span>${quality ? `<span class="sep"></span><span>${esc(quality)}</span>` : ""}${statusMarkup ? `<span class="sep"></span>${statusMarkup}` : ""}</div>
      </div>
      <div class="track-duration mono-inline">${duration || "—"}</div>
      <div class="track-quality">${item.playable === false ? `<span class="badge badge--bad">不可试听</span>` : `<span class="badge">${esc(quality || "音质按账号")}</span>`}</div>
      <div class="track-actions">
        <button class="icon-btn" type="button" data-track-action="play" data-track-id="${esc(item.id)}" data-track-platform="${esc(p)}" aria-label="试听 ${esc(name)}" ${item.playable === false ? "disabled" : ""}>${icon("play")}</button>
        <button class="btn btn-ghost btn-sm" type="button" data-track-action="download" data-track-id="${esc(item.id)}" data-track-platform="${esc(p)}" ${local || status === "queued" || status === "downloading" ? "disabled" : ""}>
          ${local ? "已存在" : status === "queued" || status === "downloading" ? "已入队" : "下载"}
        </button>
      </div>
    </div>`;
}

function absHash(s) {
  let h = 0;
  for (let i = 0; i < String(s).length; i += 1) h = (h * 31 + String(s).charCodeAt(i)) >>> 0;
  return h;
}
