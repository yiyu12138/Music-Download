/* Discover / MusicRadar page. */

import {
  api,
  coverHTML,
  esc,
  events,
  fmtRelative,
  go,
  icon,
  platformBadge,
  platformName,
  state,
  toast,
} from "../core.js";
import { refreshAccounts, refreshRecommendations, refreshTasks } from "../data.js";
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
let loading = false;
let error = null;
let items = [];
let meta = null;
let clickHandler = null;

export async function render(root, query = {}) {
  rootRef = root;
  platform = query.platform || "";
  items = [];
  meta = null;
  error = null;
  root.innerHTML = `
    ${pageHead({
      eyebrow: `Discover <span class="cn">MusicRadar</span>`,
      title: "为你找的<em>下一张唱片</em>",
      sub: "以最近入库的歌曲为种子，叠加平台每日推荐与相似歌曲；已入库、已在队列的会自动过滤。",
      actions: `<button class="btn btn-primary" type="button" data-rec-refresh>${icon("refresh")}换一批</button>`,
    })}
    <div class="discover-toolbar">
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
  loading = true;
  error = null;
  const body = rootRef.querySelector("#rec-body");
  if (body && !items.length) body.innerHTML = skeletonRows(4);
  const refreshButton = rootRef.querySelector("[data-rec-refresh]");
  if (refreshButton) {
    refreshButton.disabled = true;
    refreshButton.innerHTML = `${icon("refresh")}读取中…`;
  }
  try {
    const data = await refreshRecommendations({ platform, limit: 30, refresh });
    items = Array.isArray(data.items) ? data.items.map((item) => ({ ...item })) : [];
    meta = data;
    paint();
  } catch (err) {
    error = err;
    paintError();
  } finally {
    loading = false;
    if (refreshButton) {
      refreshButton.disabled = false;
      refreshButton.innerHTML = `${icon("refresh")}换一批`;
    }
  }
}

function paint() {
  if (!rootRef) return;
  const body = rootRef.querySelector("#rec-body");
  const metaNode = rootRef.querySelector("#rec-meta");
  if (!body) return;
  if (metaNode) {
    metaNode.innerHTML = meta
      ? `生成于 ${esc(fmtRelative(meta.generated_at))} · 种子 ${Number(meta.seed_count || 0)} 首 · ${Number(items.length)} 条`
      : "";
  }
  if (!items.length) {
    const accounts = state.accounts || {};
    const unlogged = Object.entries(accounts).filter(([, a]) => !a.logged_in).map(([p]) => p);
    const logged = Object.entries(accounts).filter(([, a]) => a.logged_in).map(([p]) => p);
    const loginButtons = (unlogged.length ? unlogged : ["qq", "netease"])
      .map((p) => `<button class="btn btn-ghost btn-sm" type="button" data-account-login="${p}">${icon("key")}登录${platformName(p)}</button>`)
      .join("");
    body.innerHTML = emptyBlock({
      iconName: "discover",
      title: "今晚暂时没有新的推荐",
      text: unlogged.length
        ? "推荐需要平台账号提供每日推荐与相似歌曲。先登录账号，再回来刷新。"
        : "两个账号都已登录，但平台暂时没有返回可用的推荐。可以稍后刷新，或去搜索里直接找歌。",
      actions: `${loginButtons}<a class="btn btn-ghost btn-sm" href="#/search">${icon("search")}去搜索</a>`,
    });
    if (logged.length && !unlogged.length) {
      body.innerHTML += `<p class="form-hint" style="text-align:center;margin-top:10px">MusicRadar 不会伪造推荐；当前接口返回 0 条时会保持空态。</p>`;
    }
    return;
  }
  body.innerHTML = `<div class="rec-grid">${items.map(cardHTML).join("")}</div>`;
}

function cardHTML(item, index) {
  const track = item.track || {};
  const artist = track.artist_text || (Array.isArray(track.artists) ? track.artists.join(" / ") : track.artists) || "未知艺人";
  const stateLabel = item.__status || track.status;
  const local = item.__status === "local_exists" || track.status === "local_exists" || Boolean(track.local_info);
  const queued = item.__status === "queued" || track.status === "queued" || track.status === "downloading";
  return `
    <article class="rec-card" data-index="${index}">
      <div class="rec-art">
        ${coverHTML(`${item.platform}:${track.id || track.name}`, "", `MM-${String(index + 1).padStart(3, "0")}`)}
        <button class="rec-play" type="button" data-rec-action="play" data-index="${index}" aria-label="试听 ${esc(track.name || "")}" ${track.playable === false ? "disabled" : ""}>${icon("play")}</button>
      </div>
      <div class="rec-body">
        <div class="rec-reason">${icon("spark")}<span>${esc(item.reason || "MusicRadar 推荐")}</span></div>
        <div class="rec-title" title="${esc(track.name || "")}">${esc(track.name || "未命名歌曲")}</div>
        <div class="rec-artist">${esc(artist)}${track.album ? ` · ${esc(track.album)}` : ""}</div>
        <div class="rec-foot">${platformBadge(item.platform)}<span class="score">匹配 ${Number(item.score || 0).toFixed(1)}</span></div>
      </div>
      <div class="rec-actions">
        <button class="btn btn-ghost" type="button" data-rec-action="play" data-index="${index}" ${track.playable === false ? "disabled" : ""}>${icon("play")}试听</button>
        <button class="btn btn-heart ${item.__liked ? "is-liked" : ""}" type="button" data-rec-action="like" data-index="${index}" ${item.__liked ? "disabled" : ""}>${icon("heart")}${item.__liked ? "已喜欢" : "喜欢"}</button>
        <button class="btn ${local ? "btn-ghost" : "btn-primary"}" type="button" data-rec-action="download" data-index="${index}" ${local || queued ? "disabled" : ""}>${local ? "已存在" : queued ? "已入队" : `${icon("download")}下载`}</button>
      </div>
      ${stateLabel ? `<div class="rec-status">${icon("check")}<span>${esc(local ? "本地已存在，已跳过" : queued ? "已加入下载队列" : stateLabel)}</span></div>` : ""}
    </article>`;
}

function paintError() {
  const body = rootRef?.querySelector("#rec-body");
  if (!body) return;
  body.innerHTML = errorBlock(error, {
    actions: `<a class="btn btn-ghost btn-sm" href="#/settings?section=accounts">${icon("key")}账号设置</a>`,
  });
}

async function onClick(event) {
  const platformButton = event.target.closest("[data-platform]");
  if (platformButton) {
    platform = platformButton.dataset.platform || "";
    rootRef.querySelectorAll("[data-platform]").forEach((b) => b.setAttribute("aria-pressed", String((b.dataset.platform || "") === platform)));
    items = [];
    paintLoading();
    await load(false);
    return;
  }
  if (event.target.closest("[data-rec-refresh]")) {
    await load(true);
    return;
  }
  if (event.target.closest("[data-retry]")) {
    items = [];
    paintLoading();
    await load(false);
    return;
  }
  const login = event.target.closest("[data-account-login]");
  if (login) {
    openPlatformLogin(login.dataset.accountLogin, {
      onSuccess: async () => {
        items = [];
        await load(false);
      },
    });
    return;
  }
  const action = event.target.closest("[data-rec-action]");
  if (action) {
    const index = Number(action.dataset.index || 0);
    const item = items[index];
    if (!item) return;
    if (action.dataset.recAction === "play") {
      playTrack(item.track, item.platform, items, index);
      return;
    }
    if (action.dataset.recAction === "like") {
      action.disabled = true;
      const old = action.innerHTML;
      action.innerHTML = `${icon("refresh")}收藏中…`;
      try {
        const data = await api(`/api/tracks/${item.platform}/${encodeURIComponent(item.track.id)}/like`, {
          method: "POST",
          body: { track: item.track },
        });
        item.__liked = true;
        item.__status = data.download_status === "local_exists" ? "local_exists" : "queued";
        toast(data.message || "已收藏到平台「我喜欢」", "success");
        paint();
        await refreshTasks().catch(() => {});
      } catch (err) {
        toast(err.message, "error");
        action.disabled = false;
        action.innerHTML = old;
      }
      return;
    }
    if (action.dataset.recAction === "download") {
      action.disabled = true;
      const old = action.innerHTML;
      action.innerHTML = `${icon("refresh")}加入中…`;
      try {
        const data = await api(`/api/tracks/${item.platform}/${encodeURIComponent(item.track.id)}/download`, {
          method: "POST",
          body: { force: false, track: item.track },
        });
        item.__status = data.status;
        toast(data.message || "已处理下载请求", data.status === "failed" ? "error" : "success");
        paint();
      } catch (err) {
        toast(err.message, "error");
        action.disabled = false;
        action.innerHTML = old;
      }
    }
  }
}

function paintLoading() {
  const body = rootRef?.querySelector("#rec-body");
  if (body) body.innerHTML = skeletonRows(4);
}
