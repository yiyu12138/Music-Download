/* Settings page: config sections, accounts, password, notifications, sources, about. */

import {
  api,
  apiUpload,
  applyTheme,
  esc,
  events,
  fmtRelative,
  go,
  icon,
  openModal,
  closeModal,
  platformName,
  state,
  toast,
} from "../core.js";
import { confirmDialog } from "../core.js";
import { refreshAccounts, refreshDashboard, refreshSettings, refreshSources } from "../data.js";
import { openPlatformLogin } from "../platform-login.js";
import {
  accountCard,
  emptyBlock,
  errorBlock,
  loadingBlock,
  pageHead,
} from "../ui.js";

let rootRef = null;
let dirty = false;
let clickHandler = null;
let inputHandler = null;
let changeHandler = null;
let submitHandler = null;
let activeSection = "accounts";

const SECTIONS = [
  ["accounts", "账号与安全"],
  ["download", "下载"],
  ["location", "保存位置"],
  ["meta", "标签与歌词"],
  ["monitor", "歌单监控"],
  ["notify", "通知"],
  ["sources", "下载源"],
  ["about", "关于"],
];

export async function render(root, query = {}) {
  rootRef = root;
  activeSection = SECTIONS.some(([key]) => key === query.section) ? query.section : "accounts";
  dirty = false;
  root.innerHTML = `<div class="loading-block"><span class="spinner-lg"></span><span>正在读取配置…</span></div>`;
  const results = await Promise.allSettled([refreshSettings(), refreshAccounts(), refreshSources()]);
  const settingsError = results[0].status === "rejected" ? results[0].reason : null;
  paint(settingsError);
  clickHandler = (event) => onClick(event);
  inputHandler = () => markDirty();
  changeHandler = (event) => onConfigChange(event);
  submitHandler = (event) => onSubmit(event);
  root.addEventListener("click", clickHandler);
  root.addEventListener("input", inputHandler);
  root.addEventListener("change", changeHandler);
  root.addEventListener("submit", submitHandler);
  applyTheme(state.themeMode);
  return () => {
    root.removeEventListener("click", clickHandler);
    root.removeEventListener("input", inputHandler);
    root.removeEventListener("change", changeHandler);
    root.removeEventListener("submit", submitHandler);
  };
}

const cfg = (path, fallback = "") => {
  const parts = path.split(".");
  let value = state.settings || {};
  for (const part of parts) {
    if (value && typeof value === "object" && part in value) value = value[part];
    else return fallback;
  }
  return value ?? fallback;
};

const bool = (path, fallback = false) => Boolean(cfg(path, fallback));

const SECTION_META = {
  accounts: { title: "账号<em>与安全</em>", sub: "平台登录状态、应用密码与会话" },
  download: { title: "下载<em>设置</em>", sub: "渠道、并发与额度冷却 · 两个平台共用" },
  location: { title: "保存<em>位置</em>", sub: "下载文件落到 NAS 的哪里" },
  meta: { title: "标签<em>与歌词</em>", sub: "下载完成后自动写入" },
  monitor: { title: "歌单<em>监控</em>", sub: "后台轮询与批次汇总" },
  notify: { title: "通知<em>设置</em>", sub: "歌单批次结束后只发一条汇总，不逐首推送" },
  sources: { title: "下载<em>源</em>", sub: "洛雪 LX 源 · 越靠上越优先" },
  about: { title: "关于<em>本机</em>", sub: "版本、路径与主题" },
};

const SAVE_SECTIONS = new Set(["download", "location", "meta", "monitor", "notify"]);

function paint(settingsError = null) {
  if (!rootRef) return;
  const meta = SECTION_META[activeSection] || SECTION_META.accounts;
  const dataDir = state.settingsPaths?.data_dir ? `数据目录 <span class="mono">${esc(state.settingsPaths.data_dir)}</span> · ` : "";
  const sectionAction = activeSection === "notify"
    ? `<button class="btn btn-ghost" type="button" data-settings-action="test-notify">${icon("send")}发送测试</button>`
    : activeSection === "monitor"
      ? `<button class="btn btn-ghost" type="button" data-settings-action="check-now">${icon("refresh")}立即检查</button>`
      : "";
  const actions = `${sectionAction}${SAVE_SECTIONS.has(activeSection) ? `<button class="btn btn-ghost" type="button" data-settings-action="reset">恢复默认</button><button class="btn btn-primary" type="button" data-settings-action="save">${icon("check")}保存配置</button>` : ""}`;
  rootRef.innerHTML = `
    ${pageHead({
      eyebrow: `Settings <span class="cn">配置</span>`,
      title: meta.title,
      sub: `${dataDir}${meta.sub}`,
      actions,
    })}
    ${settingsError ? `<div style="margin-top:12px">${errorBlock(settingsError, { actions: `<button class="btn btn-ghost btn-sm" type="button" data-settings-action="reload">${icon("refresh")}重新读取</button>` })}</div>` : ""}
    <div class="settings-mobile-nav" role="tablist" aria-label="配置分区">
      ${SECTIONS.map(([key, label]) => `<button class="chip" type="button" data-settings-section="${key}" aria-pressed="${key === activeSection}">${label}</button>`).join("")}
    </div>
    <div class="settings-shell settings-page" style="margin-top:14px">
      <nav class="anchor-nav" aria-label="配置分区">
        <span class="label">设置目录</span>
        ${SECTIONS.map(([key, label]) => `<button class="anchor-link" type="button" data-settings-section="${key}" ${key === activeSection ? 'aria-current="true"' : ""}>${icon(iconFor(key))}${label}</button>`).join("")}
        <div class="anchor-note">
          <b>每个目录独立设置</b>
          <span>${esc(state.settingsPaths?.data_dir || "数据目录未读取")}</span>
        </div>
      </nav>
      <div class="settings-detail">
        ${sectionHTML(activeSection)}
      </div>
    </div>
  `;
  dirty = false;
}

function sectionHTML(key) {
  if (key === "accounts") {
    return `
      <section class="card cfg-card settings-section" id="settings-accounts">
        <div class="cfg-head"><span class="cfg-ico">${icon("lock")}</span><div class="cfg-title"><h2>账号与安全</h2><p>平台登录状态、应用密码与会话</p></div></div>
        <div class="cfg-body" id="accounts-body">${accountBodyHTML()}</div>
        <div class="cfg-body" style="border-top:1px solid var(--line);padding-top:10px">
          <form class="pw-form" id="password-form" autocomplete="off">
            <div class="form-field"><label class="form-label" for="pw-old">当前密码</label><input class="input" id="pw-old" type="password" autocomplete="current-password" required></div>
            <div class="form-field"><label class="form-label" for="pw-new">新密码</label><input class="input" id="pw-new" type="password" autocomplete="new-password" required></div>
            <div class="form-field"><label class="form-label" for="pw-confirm">确认新密码</label><input class="input" id="pw-confirm" type="password" autocomplete="new-password" required></div>
            <button class="btn btn-ghost btn-sm" type="submit">修改密码</button>
          </form>
          <p class="form-hint" style="margin-top:6px">修改应用密码会刷新当前会话，平台账号不受影响。</p>
        </div>
      </section>`;
  }
  if (key === "download") {
    return `
      <section class="card cfg-card settings-section" id="settings-download">
        <div class="cfg-head"><span class="cfg-ico">${icon("download")}</span><div class="cfg-title"><h2>下载</h2><p>渠道、并发与额度冷却 · 两个平台共用</p></div><span class="badge">双平台</span></div>
        <div class="cfg-body">
          <div class="channel-grid" role="radiogroup" aria-label="下载渠道">
            ${channelTile("both", "两者都用", "官方优先，失败回退下载源", !cfg("download.channel") || cfg("download.channel") === "both", "推荐")}
            ${channelTile("official", "只用官方", "只走账号，消耗每日额度", cfg("download.channel") === "official")}
            ${channelTile("source", "只用下载源", "不占额度，无需登录", cfg("download.channel") === "source")}
          </div>
          ${numberRow("download.max_concurrent", "最大并发下载数", "两个平台各自按这个数量并行下载", 1, 20)}
          ${numberRow("download.retry_interval_seconds", "限额冷却后重试（秒）", "官方额度用尽后等待这么久再试", 60, 864000)}
          ${switchRow("download.prefer_mp3", "优先 MP3，避免 OGG", "个别播放器不支持 .ogg 时开启")}
          <div class="cfg-row"><div class="cfg-label"><b>自动音质顺序</b><small>账号当前可用的最高音质</small></div><div class="quality-line"><span class="badge badge--master">MASTER</span><span class="arrow">›</span><span class="badge badge--hi">FLAC</span><span class="arrow">›</span><span class="badge">OGG 640</span><span class="arrow">›</span><span class="badge">MP3 320</span></div></div>
        </div>
      </section>`;
  }
  if (key === "notify") {
    return `
      <section class="card cfg-card settings-section" id="settings-notify">
        <div class="cfg-head"><span class="cfg-ico">${icon("bell")}</span><div class="cfg-title"><h2>通知</h2><p>歌单批次结束后只发一条汇总，不逐首推送</p></div><button class="btn btn-ghost btn-sm" type="button" data-settings-action="test-notify">${icon("send")}发送测试</button></div>
        <div class="cfg-body">
          ${notifyChannel("webhook", "Webhook", "通用 JSON 回调", [["notification.webhook.url", "URL", "https://example.com/webhook"]])}
          ${notifyChannel("bark", "Bark", "iOS 推送", [["notification.bark.server_url", "Server", "https://api.day.app"], ["notification.bark.device_key", "Device Key", "device_key"]])}
          ${notifyChannel("wecom", "企业微信机器人", "群机器人 Webhook", [["notification.wecom.webhook_url", "Webhook", "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…"]])}
          ${notifyChannel("telegram", "Telegram", "Bot Token + Chat ID", [["notification.telegram.bot_token", "Bot Token", "123456:ABC…"], ["notification.telegram.chat_id", "Chat ID", "@channel 或数字 ID"], ["notification.telegram.proxy", "代理", "http://192.168.1.2:7890"], ["notification.telegram.api_base", "API 地址", "可留空，使用官方"]])}
          <div class="settings-note">${icon("info")}<span>密钥回显为 ******；保存时原样传回会保留旧值，改动后输入新值即可。</span></div>
        </div>
      </section>`;
  }
  if (key === "location") {
    return `
      <section class="card cfg-card settings-section" id="settings-location">
        <div class="cfg-head"><span class="cfg-ico">${icon("folder")}</span><div class="cfg-title"><h2>保存位置</h2><p>下载文件落到 NAS 的哪里</p></div><span class="badge badge--gold">${state.settingsPaths?.downloads_root ? "已读取" : "未读取"}</span></div>
        <div class="cfg-body">
          ${pathRow("download.default_dir", "单曲 / 搜索目录", "不属于任何歌单的下载放这里")}
          ${pathRow("download.downloads_root", "歌单根目录", "监控歌单的新歌放这里")}
          ${pathRow("download.lyrics_dir", "歌词目录", "留空 = 与歌曲同目录；填了就把 .lrc 统一放过去")}
          ${switchRow("download.cover_sidecar", "歌曲旁生成同名封面", "Primuse 等播放器可直接读取")}
          ${switchRow("download.playlist_subfolder", "歌单按名称建子文件夹", "关闭后平铺到根目录")}
          ${switchRow("download.playlist_date_folder", "默认按日期建子目录", "新歌放进 YYYY-MM-DD 子目录")}
          <div class="mini-switch-row" aria-label="写入元数据">
            <span class="mini-switch"><label class="switch switch--sm"><input type="checkbox" data-config-path="download.write_tags" ${bool("download.write_tags", true) ? "checked" : ""}><span class="track"></span></label>写入标签</span>
            <span class="mini-switch"><label class="switch switch--sm"><input type="checkbox" data-config-path="download.write_cover" ${bool("download.write_cover", true) ? "checked" : ""}><span class="track"></span></label>写入封面</span>
            <span class="mini-switch"><label class="switch switch--sm"><input type="checkbox" data-config-path="download.write_lyrics" ${bool("download.write_lyrics", true) ? "checked" : ""}><span class="track"></span></label>下载歌词</span>
          </div>
        </div>
      </section>`;
  }
  if (key === "meta") {
    return `
      <section class="card cfg-card settings-section" id="settings-meta">
        <div class="cfg-head"><span class="cfg-ico">${icon("tag")}</span><div class="cfg-title"><h2>标签与歌词</h2><p>下载完成后自动写入</p></div></div>
        <div class="cfg-body">
          ${switchRow("download.lyric_include_normal", "普通歌词", "平台提供的主歌词")}
          ${switchRow("download.lyric_include_trans", "翻译歌词", "存在翻译时一并写入")}
          ${switchRow("download.lyric_include_qrc", "逐字歌词", "仅 QQ 音乐提供")}
          ${switchRow("download.lyric_write_tag", "歌词写入音频标签", "随文件携带")}
          ${switchRow("download.lyric_write_lrc", "生成 .lrc 文件", "放在音频同目录")}
        </div>
      </section>`;
  }
  if (key === "monitor") {
    return `
      <section class="card cfg-card settings-section" id="settings-monitor">
        <div class="cfg-head"><span class="cfg-ico">${icon("radar")}</span><div class="cfg-title"><h2>歌单监控</h2><p>后台轮询与批次汇总</p></div><button class="btn btn-ghost btn-sm" type="button" data-settings-action="check-now">${icon("refresh")}立即检查</button></div>
        <div class="cfg-body">
          ${numberRow("monitor.check_interval_seconds", "检查间隔（秒）", "最低 60 秒；QQ 与网易云共用", 60, 86400)}
          ${numberRow("monitor.settle_timeout_seconds", "批次结算超时（秒）", "超时后即使仍有任务也会汇总", 60, 86400)}
          ${numberRow("monitor.report_max_songs", "汇总最多列出的歌名", "失败歌名最多 8 条，此值限制统计上限", 1, 500)}
        </div>
      </section>
      <section class="card cfg-card settings-section" id="settings-metadata">
        <div class="cfg-head"><span class="cfg-ico">${icon("tag")}</span><div class="cfg-title"><h2>元数据维护</h2><p>专辑、封面、日期、曲目号缺失检查</p></div><span class="badge badge--warn">维护</span></div>
        <div class="cfg-body">
          <div class="settings-note">${icon("info")}<span>检查全库标签与封面；异常可以单首刷新，或手动修改专辑、专辑艺人、日期、曲目号和封面 URL。</span></div>
          <button class="btn btn-ghost" type="button" data-settings-action="metadata-audit">${icon("tag")}打开元数据检查</button>
        </div>
      </section>`;
  }
  if (key === "sources") {
    return `
      <section class="card cfg-card settings-section" id="settings-sources">
        <div class="cfg-head"><span class="cfg-ico">${icon("link")}</span><div class="cfg-title"><h2>下载源</h2><p>洛雪 LX 源 · 越靠上越优先</p></div><span class="badge ${state.sourcesAvailable ? "" : "badge--warn"}">${state.sourcesAvailable ? `${state.sources.length} 个` : "JS 引擎不可用"}</span></div>
        <div class="cfg-body" id="sources-body">${sourcesBodyHTML()}</div>
      </section>`;
  }
  return `
    <section class="card cfg-card settings-section" id="settings-about">
      <div class="cfg-head"><span class="cfg-ico">${icon("info")}</span><div class="cfg-title"><h2>关于</h2><p>版本、路径与主题</p></div><span class="badge">${esc(state.settingsMeta?.version || "v2.5.4")}</span></div>
      <div class="cfg-body">
        <div class="about-list">
          <div class="about-row"><span>版本</span><b>${esc(state.settingsMeta?.version || "2.1.5")}</b></div>
          <div class="about-row"><span>数据目录</span><b>${esc(state.settingsPaths?.data_dir || "—")}</b></div>
          <div class="about-row"><span>歌单根目录</span><b>${esc(state.settingsPaths?.downloads_root || "—")}</b></div>
          <div class="about-row"><span>单曲目录</span><b>${esc(state.settingsPaths?.default_song_dir || "—")}</b></div>
          <div class="about-row"><span>自定义源引擎</span><b>${state.settingsMeta?.features?.lxsource ? "QuickJS 可用" : "不可用"}</b></div>
        </div>
        <div class="theme-seg" role="group" aria-label="主题" style="margin-top:12px">
          <button type="button" data-theme-mode="light" aria-pressed="false">${icon("sun")}日间</button>
          <button type="button" data-theme-mode="dark" aria-pressed="false">${icon("moon")}夜间</button>
          <button type="button" data-theme-mode="auto" aria-pressed="false">${icon("auto")}自动</button>
        </div>
        <div class="settings-note" style="margin-top:10px">${icon("shield")}<span>单用户模式。所有平台凭证保存在 NAS 的 data/credentials 下，前端不会读取完整 Cookie。</span></div>
      </div>
    </section>`;
}

function iconFor(key) {
  return { accounts: "lock", download: "download", location: "folder", meta: "tag", monitor: "radar", notify: "bell", sources: "link", about: "info" }[key] || "sliders";
}

function channelTile(value, title, help, checked, tag = "") {
  return `<label class="channel channel--tile"><input type="radio" name="download-channel" data-config-path="download.channel" value="${value}" ${checked ? "checked" : ""}><span class="channel-top"><span class="radio"></span>${tag ? `<span class="channel-tag">${tag}</span>` : ""}</span><span class="channel-txt"><b>${title}</b><small>${help}</small></span></label>`;
}

function numberRow(path, label, help, min, max) {
  return `<div class="cfg-row"><div class="cfg-label"><b>${label}</b><small>${help}</small></div><div class="cfg-value"><input class="field num-field" type="number" data-config-path="${path}" value="${esc(cfg(path, ""))}" min="${min}" max="${max}" aria-label="${esc(label)}"></div></div>`;
}

function switchRow(path, label, help) {
  return `<div class="cfg-row"><div class="cfg-label"><b>${label}</b><small>${help || ""}</small></div><div class="cfg-value"><label class="switch"><input type="checkbox" data-config-path="${path}" ${bool(path) ? "checked" : ""} aria-label="${esc(label)}"><span class="track" aria-hidden="true"></span></label></div></div>`;
}

function pathRow(path, label, help) {
  return `<div class="fieldrow"><div class="cfg-label"><b>${label}</b><small>${help}</small></div><input class="field" type="text" data-config-path="${path}" value="${esc(cfg(path, ""))}" aria-label="${esc(label)}"></div>`;
}

function notifyChannel(key, name, desc, fields) {
  const enabled = bool(`notification.${key}.enabled`);
  return `<div class="notify-row" style="align-items:flex-start;flex-wrap:wrap">
    <span class="notify-ico">${icon(key === "telegram" ? "send" : key === "bark" ? "bell" : "send")}</span>
    <div class="notify-txt" style="flex:1"><b>${name}</b><span>${desc}</span></div>
    <span class="badge ${enabled ? "badge--gold" : ""}">${enabled ? "已启用" : "未启用"}</span>
    <label class="switch"><input type="checkbox" data-config-path="notification.${key}.enabled" ${enabled ? "checked" : ""} aria-label="启用 ${name}"><span class="track"></span></label>
    <div style="flex-basis:100%;padding-left:36px;margin-top:5px;display:${enabled ? "grid" : "none"};grid-template-columns:1fr 1fr;gap:7px">
      ${fields.map(([path, label, placeholder]) => `<input class="input" type="text" data-config-path="${path}" value="${esc(cfg(path, ""))}" placeholder="${esc(placeholder)}" aria-label="${esc(label)}" style="min-height:32px;font-family:var(--font-mono);font-size:9px">`).join("")}
    </div>
  </div>`;
}

function accountBodyHTML() {
  const accounts = state.accounts || {};
  if (!Object.keys(accounts).length) {
    return emptyBlock({ iconName: "user", title: "还没有平台账号状态", text: "点击刷新或打开登录弹层。", actions: `<button class="btn btn-ghost btn-sm" type="button" data-settings-action="refresh-accounts">${icon("refresh")}刷新</button>` });
  }
  return `<div class="account-grid" style="margin-bottom:6px">${Object.entries(accounts).map(([p, account]) => accountCard(account, p)).join("")}</div>`;
}

function sourcesBodyHTML() {
  const sources = state.sources || [];
  return `
    ${!state.sourcesAvailable ? `<div class="settings-note">${icon("alert")}<span>当前运行环境缺少 QuickJS，自定义源不可用；下载会走官方账号。</span></div>` : ""}
    <div class="source-list">
      ${sources.length ? sources.map((source, index) => sourceRow(source, index, sources.length)).join("") : `<div class="source-empty">还没有添加下载源。未添加时，下载全部走账号官方渠道。</div>`}
    </div>
    <div class="source-add">
      <input class="input" id="source-url" type="url" placeholder="洛雪自定义源脚本链接，例如 https://…/xxx.js" ${!state.sourcesAvailable ? "disabled" : ""}>
      <button class="btn btn-ghost btn-sm" type="button" data-settings-action="add-source-url" ${!state.sourcesAvailable ? "disabled" : ""}>${icon("link")}链接导入</button>
      <textarea class="textarea source-script" id="source-script" rows="3" placeholder="或直接粘贴源脚本（/** @name … */）" ${!state.sourcesAvailable ? "disabled" : ""}></textarea>
      <button class="btn btn-ghost btn-sm" type="button" data-settings-action="add-source-script" ${!state.sourcesAvailable ? "disabled" : ""}>${icon("plus")}粘贴导入</button>
      <label class="btn btn-ghost btn-sm" for="source-file" style="justify-self:end">${icon("upload")}上传 .js<input id="source-file" type="file" accept=".js,text/javascript" hidden ${!state.sourcesAvailable ? "disabled" : ""}></label>
    </div>
    <p class="form-hint" style="margin-top:7px">越靠上越优先。源脚本来自第三方，请只添加你信任的源。</p>`;
}

function sourceRow(source, index, total) {
  return `<div class="source-row">
    <span class="source-grip" aria-hidden="true"><i></i><i></i><i></i></span>
    <div class="source-main"><b>${esc(source.name || "未命名源")}</b><span>${esc(source.version || "")}${source.author ? ` · ${esc(source.author)}` : ""}${source.error ? ` · ${esc(source.error)}` : ""}</span></div>
    <span class="source-tag" style="color:${source.loaded ? "var(--ok)" : "var(--warn)"}">${source.loaded ? "已加载" : "未加载"}</span>
    <label class="switch"><input type="checkbox" data-source-toggle="${esc(source.id)}" ${source.enabled ? "checked" : ""} aria-label="启用 ${esc(source.name)}"><span class="track"></span></label>
    <div class="source-actions">
      <button class="icon-btn" type="button" data-source-action="move-up" data-source-id="${esc(source.id)}" ${index === 0 ? "disabled" : ""} aria-label="上移">${icon("arrow-up")}</button>
      <button class="icon-btn" type="button" data-source-action="move-down" data-source-id="${esc(source.id)}" ${index === total - 1 ? "disabled" : ""} aria-label="下移">${icon("arrow-down")}</button>
      <button class="icon-btn" type="button" data-source-action="reload" data-source-id="${esc(source.id)}" aria-label="重新加载">${icon("refresh")}</button>
      <button class="icon-btn" type="button" data-source-action="test" data-source-id="${esc(source.id)}" aria-label="测试">${icon("play-circle")}</button>
      <button class="icon-btn danger" type="button" data-source-action="delete" data-source-id="${esc(source.id)}" aria-label="删除">${icon("trash")}</button>
    </div>
  </div>`;
}

function markDirty() {
  if (dirty) return;
  dirty = true;
  const button = rootRef?.querySelector('[data-settings-action="save"]');
  if (button) button.innerHTML = `${icon("check")}保存修改`;
  const stateNode = rootRef?.querySelector("#settings-state");
  if (stateNode) {
    stateNode.textContent = "有未保存的修改";
    stateNode.classList.add("is-dirty");
  }
}

function onConfigChange(event) {
  const target = event.target;
  if (target.id === "source-file" && target.files?.[0]) {
    uploadSource(target.files[0]);
    return;
  }
  if (target.matches("[data-source-toggle]")) {
    toggleSource(target.dataset.sourceToggle, target.checked);
    return;
  }
  if (target.matches("[data-config-path]")) markDirty();
}

async function onSubmit(event) {
  if (event.target.id !== "password-form") return;
  event.preventDefault();
  const oldPassword = rootRef.querySelector("#pw-old").value;
  const newPassword = rootRef.querySelector("#pw-new").value;
  const confirm = rootRef.querySelector("#pw-confirm").value;
  if (!oldPassword || !newPassword) {
    toast("请填写当前密码与新密码", "warn");
    return;
  }
  if (newPassword !== confirm) {
    toast("两次输入的新密码不一致", "warn");
    return;
  }
  const button = event.target.querySelector("button[type='submit']");
  button.disabled = true;
  try {
    const data = await api("/api/auth/password", { method: "POST", body: { old_password: oldPassword, new_password: newPassword } });
    state.csrf = data.csrf_token || state.csrf;
    toast("应用密码已修改", "success");
    event.target.reset();
  } catch (err) {
    toast(err.message, "error");
  } finally {
    button.disabled = false;
  }
}

function collectPatch() {
  const patch = {};
  rootRef.querySelectorAll("[data-config-path]").forEach((el) => {
    if (el.type === "radio" && !el.checked) return;
    const path = el.dataset.configPath;
    let value;
    if (el.type === "checkbox") value = el.checked;
    else if (el.type === "number") value = Number(el.value);
    else value = el.value;
    if (el.type === "number" && !Number.isFinite(value)) return;
    const parts = path.split(".");
    let cursor = patch;
    parts.forEach((part, index) => {
      if (index === parts.length - 1) cursor[part] = value;
      else {
        cursor[part] = cursor[part] || {};
        cursor = cursor[part];
      }
    });
  });
  return patch;
}

async function saveSettings() {
  const buttons = rootRef.querySelectorAll('[data-settings-action="save"]');
  buttons.forEach((b) => (b.disabled = true));
  try {
    const data = await api("/api/settings", { method: "PUT", body: collectPatch() });
    if (data.config) state.settings = data.config;
    dirty = false;
    const stateNode = rootRef.querySelector("#settings-state");
    if (stateNode) {
      stateNode.textContent = "已保存 · 配置修改后立即生效";
      stateNode.classList.remove("is-dirty");
    }
    toast(data.message || "配置已保存并生效", "success");
  } catch (err) {
    toast(err.message, "error", 6000);
  } finally {
    buttons.forEach((b) => (b.disabled = false));
  }
}

async function resetSettings() {
  const ok = await confirmDialog({
    title: "恢复默认配置",
    message: "恢复所有配置为默认值？平台登录凭证、任务和曲库不会被删除。",
    confirmText: "恢复默认",
    danger: true,
  });
  if (!ok) return;
  try {
    const data = await api("/api/settings/reset", { method: "POST" });
    if (data.config) state.settings = data.config;
    toast(data.message || "配置已恢复默认", "success");
    await refreshSettings();
    paint();
  } catch (err) {
    toast(err.message, "error");
  }
}

async function testNotification() {
  try {
    const data = await api("/api/settings/notification/test", { method: "POST" });
    toast(data.message || "测试完成", data.status === "none" ? "warn" : data.status === "partial" ? "warn" : "success", 6000);
  } catch (err) {
    toast(err.message, "error");
  }
}

async function refreshAccountsOnly() {
  try {
    await refreshAccounts();
    await refreshDashboard();
    const body = rootRef?.querySelector("#accounts-body");
    if (body) body.innerHTML = accountBodyHTML();
  } catch (err) {
    toast(err.message, "error");
  }
}

async function toggleSource(id, enabled) {
  try {
    const data = await api(`/api/sources/${encodeURIComponent(id)}/toggle`, { method: "POST", body: { enabled } });
    toast(data.message || "已更新", "success");
    await refreshSources();
    paintSources();
  } catch (err) {
    toast(err.message, "error");
    await refreshSources();
    paintSources();
  }
}

function paintSources() {
  const body = rootRef?.querySelector("#sources-body");
  if (body) body.innerHTML = sourcesBodyHTML();
}

async function addSourceUrl() {
  const input = rootRef?.querySelector("#source-url");
  const url = input?.value.trim();
  if (!url) {
    toast("请填写源脚本链接", "warn");
    return;
  }
  try {
    const data = await api("/api/sources", { method: "POST", body: { url } });
    toast(data.message || "已添加", "success");
    await refreshSources();
    paintSources();
  } catch (err) {
    toast(err.message, "error");
  }
}

async function addSourceScript() {
  const input = rootRef?.querySelector("#source-script");
  const script = input?.value.trim();
  if (!script) {
    toast("请粘贴源脚本内容", "warn");
    return;
  }
  try {
    const data = await api("/api/sources", { method: "POST", body: { script } });
    toast(data.message || "已添加", "success");
    await refreshSources();
    paintSources();
  } catch (err) {
    toast(err.message, "error");
  }
}

async function uploadSource(file) {
  try {
    const data = await apiUpload("/api/sources/upload", file);
    toast(data.message || "已导入", "success");
    await refreshSources();
    paintSources();
  } catch (err) {
    toast(err.message, "error");
  }
}

async function sourceAction(action, id) {
  if (action === "delete") {
    const ok = await confirmDialog({ title: "删除下载源", message: "删除这个自定义源？", confirmText: "删除", danger: true });
    if (!ok) return;
    try {
      await api(`/api/sources/${encodeURIComponent(id)}`, { method: "DELETE" });
      toast("已删除", "success");
      await refreshSources();
      paintSources();
    } catch (err) {
      toast(err.message, "error");
    }
    return;
  }
  if (action === "move-up" || action === "move-down") {
    try {
      await api(`/api/sources/${encodeURIComponent(id)}/move`, { method: "POST", body: { delta: action === "move-up" ? -1 : 1 } });
      await refreshSources();
      paintSources();
    } catch (err) {
      toast(err.message, "error");
    }
    return;
  }
  if (action === "reload") {
    try {
      const data = await api(`/api/sources/${encodeURIComponent(id)}/reload`, { method: "POST" });
      toast(data.message || "已重新加载", "success");
      await refreshSources();
      paintSources();
    } catch (err) {
      toast(err.message, "error");
    }
    return;
  }
  if (action === "test") openSourceTest(id);
}

function openSourceTest(id) {
  openModal({
    title: "测试下载源",
    subtitle: "用一首歌试取链接；不会真正下载。",
    width: "480px",
    body: `<form id="source-test-form" class="auth-form" style="margin-top:0">
      <div class="form-field"><label class="form-label" for="test-platform">平台</label><select class="select" id="test-platform"><option value="qq">QQ 音乐</option><option value="netease">网易云</option></select></div>
      <div class="form-field"><label class="form-label" for="test-songmid">歌曲 ID / MID</label><input class="input" id="test-songmid" required placeholder="例如 003OUlho2HcRHC"></div>
      <div class="form-row"><div class="form-field"><label class="form-label" for="test-name">歌名</label><input class="input" id="test-name" placeholder="晴天"></div><div class="form-field"><label class="form-label" for="test-singer">歌手</label><input class="input" id="test-singer" placeholder="周杰伦"></div></div>
    </form>`,
    footer: `<button class="btn btn-ghost" type="button" data-modal-close>关闭</button><button class="btn btn-primary" type="button" id="source-test-go">开始测试</button>`,
    onMount: (root) => {
      root.querySelector("#source-test-go")?.addEventListener("click", async () => {
        const songmid = root.querySelector("#test-songmid").value.trim();
        if (!songmid) {
          toast("请填写歌曲 ID", "warn");
          return;
        }
        const button = root.querySelector("#source-test-go");
        button.disabled = true;
        button.textContent = "测试中…";
        try {
          const data = await api(`/api/sources/${encodeURIComponent(id)}/test`, {
            method: "POST",
            body: {
              platform: root.querySelector("#test-platform").value,
              songmid,
              name: root.querySelector("#test-name").value,
              singer: root.querySelector("#test-singer").value,
            },
          });
          toast(data.message || "测试成功", "success", 6000);
          closeModal();
        } catch (err) {
          toast(err.message, "error", 6000);
          button.disabled = false;
          button.textContent = "开始测试";
        }
      });
    },
  });
}

async function onClick(event) {
  const section = event.target.closest("[data-settings-section]");
  if (section) {
    const key = section.dataset.settingsSection;
    if (!key || key === activeSection) return;
    if (dirty) {
      const ok = await confirmDialog({
        title: "放弃未保存的修改？",
        message: "切换设置目录会丢失当前页面尚未保存的修改。",
        confirmText: "继续切换",
      });
      if (!ok) return;
      dirty = false;
    }
    go("settings", { section: key });
    return;
  }
  const action = event.target.closest("[data-settings-action]");
  if (action) {
    const kind = action.dataset.settingsAction;
    if (kind === "save") await saveSettings();
    else if (kind === "reset") await resetSettings();
    else if (kind === "test-notify") await testNotification();
    else if (kind === "check-now") {
      try {
        const data = await api("/api/monitor/check-now", { method: "POST" });
        toast(data.message || "已触发检查", "success");
      } catch (err) {
        toast(err.message, "error");
      }
    } else if (kind === "add-source-url") await addSourceUrl();
    else if (kind === "add-source-script") await addSourceScript();
    else if (kind === "refresh-accounts") await refreshAccountsOnly();
    else if (kind === "reload") location.reload();
    return;
  }
  const login = event.target.closest("[data-account-login], [data-account-relogin]");
  if (login) {
    openPlatformLogin(login.dataset.accountLogin || login.dataset.accountRelogin, {
      onSuccess: () => refreshAccountsOnly(),
    });
    return;
  }
  const logout = event.target.closest("[data-account-logout]");
  if (logout) {
    const platform = logout.dataset.accountLogout;
    const ok = await confirmDialog({ title: "退出平台账号", message: `确定退出${platformName(platform)}？`, confirmText: "退出", danger: true });
    if (!ok) return;
    try {
      await api(`/api/accounts/${platform}/logout`, { method: "POST" });
      toast("已退出", "success");
      await refreshAccountsOnly();
    } catch (err) {
      toast(err.message, "error");
    }
    return;
  }
  const source = event.target.closest("[data-source-action]");
  if (source) {
    await sourceAction(source.dataset.sourceAction, source.dataset.sourceId);
  }
}
