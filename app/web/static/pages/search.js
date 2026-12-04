/* Search page. */

import {
  api,
  esc,
  fmtDuration,
  icon,
  platformName,
  state,
  toast,
} from "../core.js";
import { playTrack } from "../player.js";
import { openPlatformLogin } from "../platform-login.js";
import {
  emptyBlock,
  errorBlock,
  pageHead,
  skeletonRows,
  trackRow,
} from "../ui.js";

let rootRef = null;
let platform = "qq";
let query = "";
let page = 1;
let results = [];
let dir = "";
let loading = false;
let error = null;
let clickHandler = null;

export async function render(root, params = {}) {
  rootRef = root;
  platform = ["qq", "netease"].includes(params.platform) ? params.platform : "qq";
  query = params.q || "";
  page = 1;
  results = [];
  dir = "";
  error = null;
  paint();
  clickHandler = (event) => onClick(event);
  root.addEventListener("click", clickHandler);
  root.addEventListener("submit", onSubmit);
  if (query) await loadResults();
  return () => {
    root.removeEventListener("click", clickHandler);
    root.removeEventListener("submit", onSubmit);
  };
}

function paint() {
  if (!rootRef) return;
  rootRef.innerHTML = `
    ${pageHead({
      eyebrow: `Search <span class="cn">搜索</span>`,
      title: "找一张<em>想听的唱片</em>",
      sub: "平台切换、试听、单曲下载；本地已存在会被直接标注，不会重复下载。",
      actions: `<a class="btn btn-ghost" href="#/discover">${icon("spark")}去发现</a>`,
    })}
    <div class="card search-hero">
      <form class="search-form" id="search-form">
        <select class="select" id="search-platform" aria-label="选择平台">
          <option value="qq" ${platform === "qq" ? "selected" : ""}>QQ 音乐</option>
          <option value="netease" ${platform === "netease" ? "selected" : ""}>网易云音乐</option>
        </select>
        <input class="input" id="search-q" type="search" placeholder="搜索歌曲、歌手，例如「晴天」" aria-label="搜索歌曲或歌手" value="${esc(query)}" autocomplete="off">
        <button class="btn btn-primary" type="submit">${icon("search")}搜索</button>
      </form>
      <div class="search-dir" id="search-dir">${dir ? `${icon("folder")}保存至 <span class="mono-inline">${esc(dir)}</span>` : ""}</div>
      ${!query ? `<div class="search-hint">${["晴天", "City Pop", "雨夜", "陈奕迅"].map((hint) => `<button type="button" data-hint="${esc(hint)}">${esc(hint)}</button>`).join("")}</div>` : ""}
    </div>
    <div id="search-body">${query ? skeletonRows(4) : initialEmpty()}</div>`;
  if (query) paintResults();
}

function initialEmpty() {
  const accounts = state.accounts || {};
  const unlogged = Object.entries(accounts).filter(([, account]) => !account?.logged_in).map(([platform]) => platform);
  const loginButtons = unlogged
    .map((platform) => `<button class="btn btn-ghost btn-sm" type="button" data-account-login="${platform}">${icon("key")}登录${platformName(platform)}</button>`)
    .join("");
  const hasAnyAccount = Object.keys(accounts).length > 0;
  const allLogged = hasAnyAccount && unlogged.length === 0;
  return emptyBlock({
    iconName: "search",
    title: "输入关键词开始搜索",
    text: "搜索会实时调用平台接口；未登录或接口异常时会给出明确提示，不会伪造结果。",
    actions: `${loginButtons}<button class="btn btn-ghost btn-sm" type="button" data-hint="晴天">${icon("search")}试试「晴天」</button>${allLogged ? `<span class="form-hint">两个平台均已登录</span>` : ""}`,
  });
}

async function loadResults(append = false) {
  if (!query) return;
  loading = true;
  error = null;
  paintResults();
  try {
    const data = await api(`/api/search?platform=${encodeURIComponent(platform)}&q=${encodeURIComponent(query)}&page=${page}&num=20`);
    const incoming = Array.isArray(data.tracks) ? data.tracks : [];
    results = append ? [...results, ...incoming] : incoming;
    dir = data.dir || "";
    loading = false;
    paintResults();
  } catch (err) {
    loading = false;
    error = err;
    paintResults();
  }
}

function paintResults() {
  const body = rootRef?.querySelector("#search-body");
  const dirNode = rootRef?.querySelector("#search-dir");
  if (dirNode && dir) dirNode.innerHTML = `${icon("folder")}保存至 <span class="mono-inline">${esc(dir)}</span>`;
  if (!body) return;
  if (loading) {
    body.innerHTML = skeletonRows(4);
    return;
  }
  if (error) {
    const logged = Boolean(state.accounts?.[platform]?.logged_in);
    body.innerHTML = errorBlock(error, {
      actions: logged ? "" : `<button class="btn btn-ghost btn-sm" type="button" data-account-login="${platform}">${icon("key")}登录${platformName(platform)}</button>`,
    });
    return;
  }
  if (!results.length) {
    body.innerHTML = emptyBlock({
      iconName: "search",
      title: `没有找到「${query}」`,
      text: "换个关键词，或切换平台。若平台未登录，接口可能会返回空结果。",
      actions: `<button class="btn btn-ghost btn-sm" type="button" data-clear-search">${icon("x")}清空搜索</button>`,
    });
    return;
  }
  body.innerHTML = `
    <div class="card card--flush" style="margin-top:12px">
      <div class="track-list">${results.map((item) => trackRow(item, { platform })).join("")}</div>
      <div class="dl-foot"><span>${results.length} 条结果 · 第 ${page} 页</span><span class="right">${results.length >= 20 ? `<button class="link" type="button" data-load-more>加载更多 ${icon("chevron-down")}</button>` : ""}</span></div>
    </div>`;
}

async function onSubmit(event) {
  if (!event.target.matches("#search-form")) return;
  event.preventDefault();
  query = rootRef.querySelector("#search-q").value.trim();
  platform = rootRef.querySelector("#search-platform").value;
  page = 1;
  results = [];
  if (!query) {
    paint();
    return;
  }
  history.replaceState(null, "", `#/search?platform=${encodeURIComponent(platform)}&q=${encodeURIComponent(query)}`);
  paint();
  await loadResults();
}

async function onClick(event) {
  const hint = event.target.closest("[data-hint]");
  if (hint) {
    query = hint.dataset.hint;
    page = 1;
    history.replaceState(null, "", `#/search?platform=${platform}&q=${encodeURIComponent(query)}`);
    paint();
    await loadResults();
    return;
  }
  if (event.target.closest("[data-clear-search]")) {
    query = "";
    results = [];
    history.replaceState(null, "", "#/search");
    paint();
    return;
  }
  const login = event.target.closest("[data-account-login]");
  if (login) {
    openPlatformLogin(login.dataset.accountLogin);
    return;
  }
  if (event.target.closest("[data-retry]")) {
    await loadResults();
    return;
  }
  if (event.target.closest("[data-load-more]")) {
    page += 1;
    await loadResults(true);
    return;
  }
  const action = event.target.closest("[data-track-action]");
  if (action) {
    const id = action.dataset.trackId;
    const item = results.find((track) => String(track.id) === String(id));
    if (!item) return;
    if (action.dataset.trackAction === "play") {
      const index = results.findIndex((track) => String(track.id) === String(id));
      playTrack(item, platform, results, index);
      return;
    }
    if (action.dataset.trackAction === "download") {
      action.disabled = true;
      const old = action.innerHTML;
      action.innerHTML = `${icon("refresh")}加入中…`;
      try {
        const data = await api(`/api/tracks/${platform}/${encodeURIComponent(id)}/download`, {
          method: "POST",
          body: { force: false, track: item },
        });
        item.status = data.status === "local_exists" ? "local_exists" : data.status;
        if (data.local_info) item.local_info = data.local_info;
        toast(data.message || "已处理下载请求", data.status === "local_exists" ? "info" : "success");
        paintResults();
      } catch (err) {
        toast(err.message, "error");
        action.disabled = false;
        action.innerHTML = old;
      }
    }
  }
}
