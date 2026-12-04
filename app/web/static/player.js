/* Global audio player: desktop bar + mobile mini + full-screen overlay. */

import {
  api,
  coverHTML,
  esc,
  fmtDuration,
  icon,
  platformName,
  state,
  toast,
  withBase,
} from "./core.js";
import { splitSong } from "./ui.js";

let audio;
let lastErrorToast = 0;
let initialized = false;

function playerState() {
  return state.player;
}

function currentLabel() {
  const p = playerState();
  if (!p.track) return { name: "未在播放", artist: "" };
  return splitSong({
    song_name: p.track.name || p.track.song_name,
    artist: p.track.artist_text || (Array.isArray(p.track.artists) ? p.track.artists.join(" / ") : p.track.artists),
  });
}

function qualityLabel() {
  const p = playerState();
  return p.quality || p.track?.quality || "";
}

function ensureAudio() {
  if (!audio) audio = document.getElementById("audio-player");
  return audio;
}

export function initPlayer() {
  if (initialized) return;
  initialized = true;
  audio = ensureAudio();
  if (!audio) return;
  try {
    const saved = Number(localStorage.getItem("mm-volume"));
    if (Number.isFinite(saved) && saved >= 0 && saved <= 1) playerState().volume = saved;
  } catch {
    /* ignore */
  }
  audio.volume = playerState().volume;
  audio.muted = playerState().muted;
  audio.addEventListener("play", () => {
    playerState().playing = true;
    updateAll();
  });
  audio.addEventListener("pause", () => {
    playerState().playing = false;
    updateAll();
  });
  audio.addEventListener("ended", () => next(true));
  audio.addEventListener("timeupdate", updateProgress);
  audio.addEventListener("durationchange", updateProgress);
  audio.addEventListener("error", () => {
    if (!playerState().track || playerState().error) return;
    const now = Date.now();
    if (now - lastErrorToast > 4000) {
      lastErrorToast = now;
      toast("音频播放失败：资源不可用或链接已过期", "error");
    }
    playerState().playing = false;
    updateAll();
  });
  document.addEventListener("click", onPlayerClick);
  document.addEventListener("input", onPlayerInput);
  updateAll();
}

function entries(items, platform) {
  return (items || []).map((item) => {
    if (item && item.track) return { platform: item.platform, track: item.track };
    return { platform: item?.platform || platform, track: item };
  });
}

export function playTrack(track, platform, queueItems = [], startIndex = 0) {
  if (!track) return;
  const list = entries(queueItems.length ? queueItems : [track], platform);
  const index = Math.max(0, Math.min(startIndex, list.length - 1));
  playerState().queue = list;
  playerState().index = index;
  loadCurrent();
  openFull(false);
}

export function playQueue(items, platform, startIndex = 0) {
  const list = entries(items, platform);
  if (!list.length) return;
  playerState().queue = list;
  playerState().index = Math.max(0, Math.min(startIndex, list.length - 1));
  loadCurrent();
}

export function playTaskFile(task) {
  const { name, artist } = splitSong(task);
  playerState().queue = [
    {
      platform: task.platform,
      track: {
        id: task.track_id,
        name,
        artist_text: artist,
        album: task.album || "",
      },
    },
  ];
  playerState().index = 0;
  playerState().track = playerState().queue[0].track;
  playerState().platform = task.platform;
  playerState().quality = task.quality || "";
  playerState().liked = false;
  playerState().loading = false;
  playerState().error = "";
  const src = task.file_url ? withBase(task.file_url) : task.file_path || "";
  if (!src) {
    toast("这个任务没有可播放的本地文件", "warn");
    return;
  }
  const el = ensureAudio();
  el.src = src;
  el.play().catch((err) => toast(`播放失败：${err.message}`, "error"));
  updateAll();
}

async function loadCurrent() {
  const p = playerState();
  const entry = p.queue[p.index];
  if (!entry) return;
  p.track = entry.track;
  p.platform = entry.platform;
  p.liked = false;
  p.loading = true;
  p.error = "";
  p.quality = entry.track?.quality || "";
  updateAll();
  const el = ensureAudio();
  try {
    if (entry.fileUrl) {
      el.src = withBase(entry.fileUrl);
    } else {
      if (!entry.track?.id) throw new Error("缺少歌曲 ID");
      if (entry.track.playable === false) throw new Error("当前账号不可试听这首歌");
      const info = await api(`/api/player/${encodeURIComponent(entry.platform)}/${encodeURIComponent(entry.track.id)}`);
      if (!info?.url) throw new Error("后端未返回播放地址");
      p.quality = info.quality || p.quality;
      el.src = withBase(info.url);
    }
    await el.play();
    p.playing = true;
  } catch (err) {
    if (err?.name === "AbortError") return;
    p.playing = false;
    p.error = err?.message || "无法播放";
    toast(`播放失败：${p.error}`, "error", 6000);
  } finally {
    p.loading = false;
    updateAll();
  }
}

function togglePlay() {
  const el = ensureAudio();
  if (!playerState().track) return;
  if (el.paused) {
    el.play().catch((err) => toast(`播放失败：${err.message}`, "error"));
  } else {
    el.pause();
  }
}

function next(auto = false) {
  const p = playerState();
  if (!p.queue.length) return;
  if (p.index >= p.queue.length - 1) {
    if (!auto) toast("已经是队列最后一首", "info");
    p.playing = false;
    updateAll();
    return;
  }
  p.index += 1;
  loadCurrent();
}

function prev() {
  const p = playerState();
  if (!p.queue.length) return;
  if (p.index <= 0) {
    ensureAudio().currentTime = 0;
    return;
  }
  p.index -= 1;
  loadCurrent();
}

function seek(percent) {
  const el = ensureAudio();
  if (!Number.isFinite(el.duration) || el.duration <= 0) return;
  el.currentTime = Math.max(0, Math.min(1, Number(percent) / 100)) * el.duration;
}

function setVolume(value) {
  const p = playerState();
  p.volume = Math.max(0, Math.min(1, Number(value)));
  p.muted = p.volume === 0;
  const el = ensureAudio();
  el.volume = p.volume;
  el.muted = p.muted;
  try {
    localStorage.setItem("mm-volume", String(p.volume));
  } catch {
    /* ignore */
  }
  updateAll();
}

function toggleMute() {
  const p = playerState();
  p.muted = !p.muted;
  ensureAudio().muted = p.muted;
  updateAll();
}

function closePlayer() {
  const el = ensureAudio();
  el.pause();
  el.removeAttribute("src");
  el.load();
  playerState().track = null;
  playerState().queue = [];
  playerState().index = -1;
  playerState().playing = false;
  playerState().loading = false;
  playerState().error = "";
  openFull(false);
  updateAll();
}

export function openFull(open = true) {
  if (open && !playerState().track) return;
  const node = document.getElementById("full-player");
  if (!node) return;
  if (!playerState().track) {
    toast("先从推荐或搜索里挑一首歌", "info");
    return;
  }
  if (!open) {
    node.hidden = true;
    node.classList.remove("is-open");
    node.innerHTML = "";
    document.body.classList.remove("player-open");
    return;
  }
  node.hidden = false;
  node.classList.add("is-open");
  document.body.classList.add("player-open");
  node.innerHTML = fullHTML();
}

async function onPlayerClick(event) {
  const button = event.target.closest("[data-player-action]");
  if (!button) return;
  const action = button.dataset.playerAction;
  if (action === "toggle") togglePlay();
  else if (action === "next") next();
  else if (action === "prev") prev();
  else if (action === "mute") toggleMute();
  else if (action === "close") closePlayer();
  else if (action === "like") await likeCurrent(button);
  else if (action === "open-full") openFull(true);
  else if (action === "close-full") openFull(false);
  else if (action === "queue-play") {
    const index = Number(button.dataset.index || 0);
    const p = playerState();
    p.index = index;
    loadCurrent();
    openFull(true);
  } else if (action === "seek-back") {
    const el = ensureAudio();
    el.currentTime = Math.max(0, el.currentTime - 10);
  } else if (action === "seek-forward") {
    const el = ensureAudio();
    el.currentTime = Math.min(el.duration || 0, el.currentTime + 10);
  }
}

function onPlayerInput(event) {
  if (event.target.matches("[data-player-seek]")) seek(event.target.value);
  if (event.target.matches("[data-player-volume]")) setVolume(event.target.value);
}

function updateProgress() {
  const el = ensureAudio();
  const duration = Number(el.duration || 0);
  const current = Number(el.currentTime || 0);
  const pct = duration ? (current / duration) * 100 : 0;
  document.querySelectorAll("[data-player-progress]").forEach((node) => {
    node.style.width = `${pct}%`;
  });
  document.querySelectorAll("[data-player-current]").forEach((node) => {
    node.textContent = fmtDuration(current);
  });
  document.querySelectorAll("[data-player-duration]").forEach((node) => {
    node.textContent = fmtDuration(duration);
  });
  document.querySelectorAll("[data-player-time]").forEach((node) => {
    node.textContent = `${fmtDuration(current)} / ${fmtDuration(duration)}`;
  });
  document.querySelectorAll("[data-player-seek]").forEach((node) => {
    if (document.activeElement !== node) node.value = String(pct);
  });
}

function trackPayload() {
  const p = playerState();
  const t = p.track || {};
  if (!t.id && !t.name) return {};
  return {
    track: {
      id: t.id || "",
      name: t.name || t.song_name || "",
      artists: Array.isArray(t.artists) ? t.artists : t.artist_text ? [t.artist_text] : [],
      album: t.album || "",
      cover: t.cover || t.cover_url || "",
      duration: Number(t.duration || t.interval || 0),
    },
  };
}

async function likeCurrent(button) {
  const p = playerState();
  if (!p.track || !p.platform) {
    toast("当前没有可收藏的歌曲", "warn");
    return;
  }
  if (p.liked) return;
  if (button) button.disabled = true;
  try {
    const data = await api(`/api/tracks/${p.platform}/${encodeURIComponent(p.track.id)}/like`, {
      method: "POST",
      body: trackPayload(),
    });
    p.liked = true;
    toast(data.message || "已收藏到平台「我喜欢」", "success");
    updateAll();
  } catch (err) {
    toast(err.message, "error");
    if (button) button.disabled = false;
  }
}

function desktopHTML() {
  const p = playerState();
  const { name, artist } = currentLabel();
  const cover = p.track ? coverHTML(`${p.platform}:${p.track.id || p.track.name}`, "", "MM-PL4", p.track.cover || "") : coverHTML("idle-player", "", "MM-000");
  return `
    <div class="player-progress" aria-hidden="true"><span data-player-progress style="width:0%"></span></div>
    <input class="player-seek" type="range" min="0" max="100" step="0.1" value="0" data-player-seek aria-label="播放进度">
    <div class="player-left">
      ${cover}
      <div class="player-meta">
        <div class="p-title">${p.track ? esc(name) : "未在播放"}</div>
        <div class="p-sub">${p.track ? `${esc(artist || "—")}${p.quality ? ` · ${esc(p.quality)}` : ""}${p.error ? ` · ${esc(p.error)}` : ""}` : "从发现或搜索挑一首歌"}</div>
      </div>
      ${p.track ? `<span class="eq" aria-hidden="true"><i></i><i></i><i></i></span>` : ""}
    </div>
    <div class="player-center">
      <button class="icon-btn" type="button" data-player-action="prev" aria-label="上一首" ${p.track ? "" : "disabled"}>${icon("prev")}</button>
      <button class="player-play" type="button" data-player-action="toggle" aria-label="${p.playing ? "暂停" : "播放"}" ${p.track ? "" : "disabled"}>${icon(p.loading ? "refresh" : p.playing ? "pause" : "play", p.loading ? "spin" : "")}</button>
      <button class="icon-btn" type="button" data-player-action="next" aria-label="下一首" ${p.track ? "" : "disabled"}>${icon("next")}</button>
      <span class="player-time"><span data-player-current>0:00</span> <span>/ <span data-player-duration>0:00</span></span></span>
    </div>
    <div class="player-right">
      ${p.quality ? `<span class="badge badge--hi">${esc(p.quality)}</span>` : ""}
      <button class="icon-btn player-like ${p.liked ? "is-liked" : ""}" type="button" data-player-action="like" aria-label="${p.liked ? "已收藏到平台「我喜欢」" : "收藏到平台「我喜欢」"}" title="${p.liked ? "已喜欢" : "喜欢"}" ${p.track ? "" : "disabled"}>${icon("heart")}</button>
      <button class="icon-btn" type="button" data-player-action="mute" aria-label="${p.muted ? "取消静音" : "静音"}">${icon(p.muted ? "volume-x" : "volume")}</button>
      <input class="player-volume" type="range" min="0" max="1" step="0.01" value="${p.volume}" data-player-volume aria-label="音量">
      <button class="icon-btn" type="button" data-player-action="close" aria-label="关闭播放条" ${p.track ? "" : "disabled"}>${icon("x")}</button>
    </div>`;
}

function miniHTML() {
  const p = playerState();
  const { name, artist } = currentLabel();
  return `
    ${p.track ? coverHTML(`${p.platform}:${p.track.id || p.track.name}`, "", "MM-PL4", p.track.cover || "") : coverHTML("idle-mini", "", "MM-000")}
    <div class="m-mini-main"><b>${p.track ? esc(name) : "未在播放"}</b><span>${p.track ? `${esc(artist || "")}${p.quality ? ` · ${esc(p.quality)}` : ""}` : "从发现或搜索挑一首歌"}</span></div>
    <button class="play" type="button" data-player-action="toggle" aria-label="${p.playing ? "暂停" : "播放"}" ${p.track ? "" : "disabled"}>${icon(p.playing ? "pause" : "play", "ic--fill")}</button>
    <button class="expand" type="button" data-player-action="open-full" aria-label="展开播放器" ${p.track ? "" : "disabled"}>${icon("chevron-up")}</button>
    <div class="progress" aria-hidden="true"><i data-player-progress style="width:0%"></i></div>`;
}

function fullHTML() {
  const p = playerState();
  const { name, artist } = currentLabel();
  const cover = p.track ? coverHTML(`${p.platform}:${p.track.id || p.track.name}`, "cover--hero", "MM-041", p.track.cover || "") : "";
  const queue = p.queue
    .map((entry, index) => {
      const label = entry.track?.name || entry.track?.song_name || "未命名";
      const sub = entry.track?.artist_text || (Array.isArray(entry.track?.artists) ? entry.track.artists.join(" / ") : entry.track?.artists) || platformName(entry.platform);
      return `<div class="mp-queue-row ${index === p.index ? "is-current" : ""}">${coverHTML(`${entry.platform}:${entry.track?.id || index}`, "", "", entry.track?.cover || entry.track?.cover_url || "")}<div class="info"><b>${esc(label)}</b><span>${esc(sub)}</span></div><button class="icon-btn" type="button" data-player-action="queue-play" data-index="${index}" aria-label="播放 ${esc(label)}">${icon("play")}</button></div>`;
    })
    .join("");
  return `
    <div class="mp-bar">
      <button class="icon-btn" type="button" data-player-action="close-full" aria-label="收起播放器">${icon("chevron-down")}</button>
      <div class="ctx"><span>Now Playing</span><b>${esc(platformName(p.platform))} · 队列 ${p.queue.length} 首</b></div>
      <button class="icon-btn" type="button" data-player-action="close" aria-label="关闭播放器">${icon("x")}</button>
    </div>
    <div class="mp-stage">
      <div class="mp-player-scroll">
        <div class="mp-art">
          <div class="mp-vinyl" aria-hidden="true"></div>
          ${cover}
          <span class="mp-side">Side A</span>
        </div>
        <div class="mp-info">
          <div class="badges">
            ${p.quality ? `<span class="badge badge--hi">${esc(p.quality)}</span>` : `<span class="badge">音频流</span>`}
            <span class="badge">${esc(platformName(p.platform))}</span>
            ${p.error ? `<span class="badge badge--bad">播放失败</span>` : ""}
          </div>
          <h1>${esc(name)}</h1>
          <p>${esc(artist || "—")}${p.track?.album ? ` · ${esc(p.track.album)}` : ""}</p>
        </div>
        <div class="mp-progress">
          <div class="mp-track"><i data-player-progress style="width:0%"></i></div>
          <div class="mp-time"><b data-player-current>0:00</b><span data-player-duration>0:00</span></div>
        </div>
        <div class="mp-controls">
          <div class="side"><button class="icon-btn" type="button" data-player-action="prev" aria-label="上一首">${icon("prev")}</button></div>
          <button class="mp-play" type="button" data-player-action="toggle" aria-label="${p.playing ? "暂停" : "播放"}">${icon(p.playing ? "pause" : "play")}</button>
          <div class="side"><button class="icon-btn" type="button" data-player-action="next" aria-label="下一首">${icon("next")}</button></div>
        </div>
        <div class="mp-queue">
          <div class="mp-queue-head"><span>播放队列 / QUEUE</span><span>${p.queue.length} 首</span></div>
          ${queue || `<div class="mp-queue-row"><span class="faint">队列为空</span></div>`}
        </div>
        ${p.error ? `<div class="settings-note" style="margin-top:10px">${icon("alert")}<span>${esc(p.error)}</span></div>` : ""}
      </div>
    </div>
    <div class="mp-actions">
      <button type="button" class="player-like ${p.liked ? "is-liked" : ""}" data-player-action="like" ${p.track ? "" : "disabled"}>${icon("heart")}${p.liked ? "已喜欢" : "喜欢"}</button>
      <button type="button" data-player-action="mute">${icon(p.muted ? "volume-x" : "volume")}${p.muted ? "取消静音" : "静音"}</button>
      <button type="button" data-player-action="close-full">${icon("chevron-down")}收起</button>
    </div>`;
}

function updateAll() {
  const p = playerState();
  const bar = document.getElementById("player-bar");
  const mini = document.getElementById("mobile-mini");
  const full = document.getElementById("full-player");
  if (bar) {
    bar.hidden = false;
    bar.innerHTML = desktopHTML();
    bar.classList.toggle("is-loading", p.loading);
    bar.classList.toggle("is-idle", !p.track);
  }
  if (mini) {
    mini.hidden = false;
    mini.innerHTML = miniHTML();
    mini.classList.toggle("is-idle", !p.track);
  }
  if (!full?.hidden && p.track) {
    full.innerHTML = fullHTML();
    full.classList.add("is-open");
  }
  updateProgress();
  if (p.track) {
    document.title = `${p.playing ? "▶ " : ""}${currentLabel().name} · Music Monitor`;
    if ("mediaSession" in navigator) {
      try {
        navigator.mediaSession.metadata = new MediaMetadata({
          title: currentLabel().name,
          artist: currentLabel().artist,
          album: p.track.album || "",
        });
        navigator.mediaSession.playbackState = p.playing ? "playing" : "paused";
      } catch {
        /* ignore */
      }
    }
  } else {
    document.title = "Music Monitor · 深夜唱片店";
  }
}
