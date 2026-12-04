/* Discover / MusicRadar page: daily recommendation playlists. */

import {
  api,
  coverHTML,
  esc,
  fmtRelative,
  icon,
  platformBadge,
  platformName,
  state,
  toast,
} from "../core.js";
import { refreshAccounts, refreshRecommendations } from "../data.js";
import { openPlatformLogin } from "../platform-login.js";
import { playTrack } from "../player.js";
import {
  emptyBlock,
  errorBlock,
  pageHead,
  skeletonRows,
} from "../ui.js";

let rootRef = null;
let platform = "";
let playlists = [];
let meta = null;
let error = null;
let view = "list";
let selectedId = "";
let clickHandler = null;

const BUSY = new Set(["queued", "downloading", "completed", "local_exists"]);

export async function render(root, query = {}) {
  rootRef = root;
  platform = query.platform || "";
  playlists = [];
  meta = null;
  error = null;
  view = "list";
  selectedId = "";
  root.innerHTML = `
    ${pageHead({
      eyebrow: `Discover <span class="cn">MusicRadar</span>`,
      title: "每日<em>推荐</em>",
      sub: "按平台生成每日推荐歌单；可以播放整张歌单，也可以一次下载全部歌曲。",
      actions: `<button class="btn btn-primary" type="button" data-rec-refresh>${icon("refresh")}换一批</button>`,
    })}
    <div class="discover-toolbar" data-rec-toolbar>
      <button class="chip" type="button" data-platform="" aria-pressed="${!platform}">全部</button>
      <button class="chip" type="button" data-platform="qq" aria-pressed="${platform === "qq"}">QQ 音乐</button>
      <button class="chip" type="button" data-platform="netease" aria-pressed="${platform === "netease"}">网易云</button>
      <span class="discover-meta" id="rec-meta"></span>
    </div>
    <div id="rec-body">${skeletonRows(4)}</div>`;
  if (!state.accounts || !Object.keys(state.accounts).length) refreshAccounts().catch(() => {});
  clickHandler = (event) => onClick(event);
  root.addEventListener("click", clickHandler);
  await load(false);
  return () => {
    root.removeEventListener("click", clickHandler);
  };
}

async function load(refresh = false) {
  if (!rootRef) return;
  error = null;
  view = "list";
  selectedId = "";
  const body = rootRef.querySelector("#rec-body");
  if (body) body.innerHTML = skeletonRows(4);
  const refreshButton = rootRef.querySelector("[data-rec-refresh]");
  if (refreshButton) {
    refreshButton.disabled = true;
    refreshButton.innerHTML = `${icon("refresh")}读取中…`;
  }
  try {
    const data = await refreshRecommendations({ platform, limit: 30, refresh });
    meta = data;
    playlists = normalizePlaylists(data);
    paint();
  } catch (err) {
    error = err;
    paintError();
  } finally {
    if (refreshButton) {
      refreshButton.disabled = false;
      refreshButton.innerHTML = `${icon("refresh")}换一批`;
    }
  }
}

function normalizePlaylists(data) {
  if (Array.isArray(data.playlists) && data.playlists.length) {
    return data.playlists.map((playlist) => ({
      ...playlist,
      id: playlist.id || `${playlist.platform}-daily`,
      tracks: Array.isArray(playlist.tracks) ? playlist.tracks.map((track) => ({ ...track })) : [],
    }));
  }
  // 兼容旧接口：把逐首推荐按平台合并成一张每日歌单
  const groups = {};
  for (const item of data.items || []) {
    const key = item.platform;
    groups[key] = groups[key] || [];
    groups[key].push({ ...(item.track || {}), status: item.__status || "" });
  }
  return Object.entries(groups).map(([key, tracks]) => ({
    id: `${key}-daily`,
    platform: key,
    platform_name: platformName(key),
    title: "每日推荐",
    subtitle: platformName(key),
    track_count: tracks.length,
    new_count: tracks.filter((track) => !BUSY.has(track.status || "")).length,
    tracks,
  }));
}

function filteredPlaylists() {
  return platform ? playlists.filter((playlist) => playlist.platform === platform) : playlists;
}

function playlistById(id) {
  return playlists.find((playlist) => playlist.id === id) || null;
}

function pendingCount(playlist) {
  return (playlist.tracks || []).filter((track) => !track.local && !BUSY.has(track.status || "")).length;
}

function paint() {
  if (!rootRef) return;
  const body = rootRef.querySelector("#rec-body");
  const metaNode = rootRef.querySelector("#rec-meta");
  const toolbar = rootRef.querySelector("[data-rec-toolbar]");
  if (!body) return;
  if (metaNode) {
    metaNode.textContent = meta
      ? `生成于 ${fmtRelative(meta.generated_at)} · 种子 ${Number(meta.seed_count || 0)} 首 · ${playlists.length} 张歌单`
      : "";
  }
  if (toolbar) toolbar.hidden = view === "detail";

  if (view === "detail") {
    const playlist = playlistById(selectedId);
    if (playlist) {
      body.innerHTML = detailHTML(playlist);
      return;
    }
    view = "list";
  }

  const list = filteredPlaylists();
  if (!list.length) {
    paintEmpty();
    return;
  }
  body.innerHTML = `<div class="daily-grid">${list.map(cardHTML).join("")}</div>`;
}

function paintEmpty() {
  const body = rootRef?.querySelector("#rec-body");
  if (!body) return;
  const accounts = state.accounts || {};
  const unlogged = Object.entries(accounts).filter(([, account]) => !account.logged_in).map(([key]) => key);
  const loginButtons = (unlogged.length ? unlogged : ["qq", "netease"])
    .map((key) => `<button class="btn btn-ghost btn-sm" type="button" data-account-login="${key}">${icon("key")}登录${platformName(key)}</button>`)
    .join("");
  body.innerHTML = emptyBlock({
    iconName: "discover",
    title: "今天还没有每日推荐",
    text: unlogged.length
      ? "每日推荐需要平台账号提供数据。先登录账号，再回来刷新。"
      : "两个账号都已登录，但平台今天没有返回每日推荐。可以稍后刷新，或去搜索里直接找歌。",
    actions: `${loginButtons}<a class="btn btn-ghost btn-sm" href="#/search">${icon("search")}去搜索</a>`,
  });
}

function cardHTML(playlist) {
  const tracks = playlist.tracks || [];
  const coverSeed = `${playlist.platform}:daily:${tracks[0]?.id || playlist.id}`;
  return `
    <article class="daily-card">
      <div class="daily-cover">
        ${coverHTML(coverSeed, "daily-art", "DAILY", playlist.cover || tracks[0]?.cover || "")}
        <span class="daily-count">${tracks.length} 首</span>
        <button class="daily-open" type="button" data-playlist-open="${esc(playlist.id)}" aria-label="打开${esc(playlist.platform_name)}每日推荐"></button>
      </div>
      <div class="daily-body">
        <div class="daily-kicker">${platformBadge(playlist.platform)}<span>每日推荐</span></div>
        <h2>${esc(playlist.platform_name)} <em>Daily</em></h2>
        <p>${pendingCount(playlist)} 首待下载 · 共 ${tracks.length} 首</p>
        <div class="daily-actions">
          <button class="btn btn-primary" type="button" data-playlist-play="${esc(playlist.id)}" ${tracks.length ? "" : "disabled"}>${icon("play")}播放全部</button>
          <button class="btn btn-ghost" type="button" data-playlist-open="${esc(playlist.id)}">查看歌单</button>
        </div>
      </div>
    </article>`;
}

function detailHTML(playlist) {
  const tracks = playlist.tracks || [];
  return `
    <div class="daily-detail">
      <button class="btn btn-quiet daily-back" type="button" data-playlist-back>← 返回每日推荐</button>
      <section class="daily-hero">
        <div class="daily-hero-art">${coverHTML(`${playlist.platform}:daily:${tracks[0]?.id || playlist.id}`, "daily-art", "DAILY", playlist.cover || tracks[0]?.cover || "")}</div>
        <div class="daily-hero-info">
          <div class="eyebrow">${platformBadge(playlist.platform)}<span class="cn">Daily Mix</span></div>
          <h1>每日推荐</h1>
          <p>${esc(playlist.platform_name)} · ${tracks.length} 首 · 生成于 ${esc(fmtRelative(meta?.generated_at))}</p>
          <div class="daily-actions">
            <button class="btn btn-primary" type="button" data-playlist-play="${esc(playlist.id)}" ${tracks.length ? "" : "disabled"}>${icon("play")}播放全部</button>
            <button class="btn btn-ghost" type="button" data-playlist-download="${esc(playlist.id)}" ${pendingCount(playlist) ? "" : "disabled"}>${icon("download")}${pendingCount(playlist) ? "下载全部" : "全部已入库"}</button>
          </div>
        </div>
      </section>
      <section class="daily-list">
        <div class="daily-list-head"><span>歌曲</span><span>${tracks.length} 首</span></div>
        ${tracks.length ? tracks.map((track, index) => trackRowHTML(track, index)).join("") : `<div class="daily-list-empty">这张歌单暂时没有歌曲</div>`}
      </section>
    </div>`;
}

function trackRowHTML(track, index) {
  const artist = track.artist_text || (Array.isArray(track.artists) ? track.artists.join(" / ") : track.artists) || "未知艺人";
  const busy = track.local || BUSY.has(track.status || "");
  const status = track.local
    ? "已入库"
    : track.status === "queued"
      ? "排队中"
      : track.status === "downloading"
        ? "下载中"
        : track.status === "failed"
          ? "失败"
          : "";
  return `
    <div class="daily-track">
      <span class="daily-index">${String(index + 1).padStart(2, "0")}</span>
      ${coverHTML(`${track.id || track.name}:${index}`, "cover--sm", "", track.cover || "")}
      <div class="daily-track-main">
        <b>${esc(track.name || "未命名歌曲")}</b>
        <span>${esc(artist)}${track.album ? ` · ${esc(track.album)}` : ""}</span>
      </div>
      ${status ? `<span class="daily-status">${esc(status)}</span>` : ""}
      <div class="daily-track-actions">
        <button class="icon-btn" type="button" data-track-play="${index}" aria-label="播放 ${esc(track.name || "")}" ${track.playable === false ? "disabled" : ""}>${icon("play")}</button>
        <button class="icon-btn" type="button" data-track-download="${index}" aria-label="下载 ${esc(track.name || "")}" ${busy ? "disabled" : ""}>${icon("download")}</button>
      </div>
    </div>`;
}

function paintError() {
  const body = rootRef?.querySelector("#rec-body");
  if (!body) return;
  body.innerHTML = errorBlock(error, {
    actions: `<a class="btn btn-ghost btn-sm" href="#/settings?section=accounts">${icon("key")}账号设置</a>`,
  });
}

function scrollPageTop() {
  requestAnimationFrame(() => {
    const main = document.querySelector(".main");
    if (main) main.scrollTop = 0;
  });
}

async function onClick(event) {
  const platformButton = event.target.closest("[data-platform]");
  if (platformButton) {
    platform = platformButton.dataset.platform || "";
    rootRef.querySelectorAll("[data-platform]").forEach((button) => {
      button.setAttribute("aria-pressed", String((button.dataset.platform || "") === platform));
    });
    view = "list";
    selectedId = "";
    paint();
    return;
  }
  if (event.target.closest("[data-rec-refresh]")) {
    await load(true);
    return;
  }
  if (event.target.closest("[data-retry]")) {
    await load(false);
    return;
  }
  if (event.target.closest("[data-playlist-back]")) {
    view = "list";
    selectedId = "";
    paint();
    scrollPageTop();
    return;
  }
  const open = event.target.closest("[data-playlist-open]");
  if (open) {
    selectedId = open.dataset.playlistOpen;
    view = "detail";
    paint();
    scrollPageTop();
    return;
  }
  const playAll = event.target.closest("[data-playlist-play]");
  if (playAll) {
    const playlist = playlistById(playAll.dataset.playlistPlay);
    const tracks = playlist?.tracks || [];
    if (playlist && tracks.length) {
      playTrack(tracks[0], playlist.platform, tracks, 0);
      toast(`正在播放${playlist.platform_name}每日推荐`, "info");
    }
    return;
  }
  const downloadAll = event.target.closest("[data-playlist-download]");
  if (downloadAll) {
    const playlist = playlistById(downloadAll.dataset.playlistDownload);
    if (playlist) await downloadPlaylist(playlist, downloadAll);
    return;
  }
  const login = event.target.closest("[data-account-login]");
  if (login) {
    openPlatformLogin(login.dataset.accountLogin, {
      onSuccess: async () => {
        await load(false);
      },
    });
    return;
  }
  const trackPlay = event.target.closest("[data-track-play]");
  if (trackPlay) {
    const playlist = playlistById(selectedId);
    const index = Number(trackPlay.dataset.trackPlay || 0);
    const track = playlist?.tracks?.[index];
    if (playlist && track) playTrack(track, playlist.platform, playlist.tracks, index);
    return;
  }
  const trackDownload = event.target.closest("[data-track-download]");
  if (trackDownload) {
    const playlist = playlistById(selectedId);
    const index = Number(trackDownload.dataset.trackDownload || 0);
    if (playlist?.tracks?.[index]) await downloadTrack(playlist, index, trackDownload);
  }
}

async function downloadTrack(playlist, index, button) {
  const track = playlist.tracks[index];
  if (!track || !track.id) return;
  button.disabled = true;
  try {
    const data = await api(`/api/tracks/${playlist.platform}/${encodeURIComponent(track.id)}/download`, {
      method: "POST",
      body: { force: false, track },
    });
    track.status = data.status || "";
    if (data.status === "local_exists" || data.local_info) track.local = true;
    toast(data.message || "已处理下载请求", data.status === "failed" ? "error" : "success");
    paint();
  } catch (err) {
    toast(err.message, "error");
    button.disabled = false;
  }
}

async function downloadPlaylist(playlist, button) {
  const targets = playlist.tracks.filter((track) => track.id && !track.local && !BUSY.has(track.status || ""));
  if (!targets.length) {
    toast("这张歌单的歌曲都已入库或在队列中", "info");
    return;
  }
  const old = button.innerHTML;
  button.disabled = true;
  let ok = 0;
  for (let index = 0; index < targets.length; index += 1) {
    const track = targets[index];
    button.innerHTML = `${icon("refresh", "spin")}提交 ${index + 1}/${targets.length}`;
    try {
      const data = await api(`/api/tracks/${playlist.platform}/${encodeURIComponent(track.id)}/download`, {
        method: "POST",
        body: { force: false, track },
      });
      track.status = data.status || "";
      if (data.status === "local_exists" || data.local_info) track.local = true;
      ok += 1;
    } catch (err) {
      toast(`${track.name || "歌曲"}：${err.message}`, "error", 5000);
    }
  }
  button.disabled = false;
  button.innerHTML = old;
  toast(`已提交 ${ok}/${targets.length} 首下载`, ok ? "success" : "warn");
  paint();
}
