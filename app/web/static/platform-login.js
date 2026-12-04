/* Platform login modal: QR / phone / cookie. */

import {
  api,
  esc,
  icon,
  openModal,
  platformName,
  toast,
} from "./core.js";
import { refreshAccounts, refreshDashboard } from "./data.js";

let pollTimer = 0;
let activePlatform = "qq";
let activeTab = "qr";
let qrType = "QQ";
let closeModalFn = null;
let successCallback = null;

function clearPoll() {
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = 0;
}

export function openPlatformLogin(platform = "qq", { onSuccess } = {}) {
  activePlatform = platform === "netease" ? "netease" : "qq";
  activeTab = "qr";
  qrType = "QQ";
  successCallback = onSuccess || null;
  clearPoll();
  const modal = openModal({
    title: `登录${platformName(activePlatform)}`,
    subtitle: "扫码或手机号登录。凭证只保存在你自己的 NAS 数据目录。",
    width: "500px",
    body: `
      <div class="login-tabs" role="tablist" aria-label="登录方式">
        <button class="login-tab" type="button" role="tab" data-login-tab="qr" aria-selected="true">${icon("qr")}扫码</button>
        <button class="login-tab" type="button" role="tab" data-login-tab="phone" aria-selected="false">${icon("phone")}手机号</button>
        ${activePlatform === "netease" ? `<button class="login-tab" type="button" role="tab" data-login-tab="cookie" aria-selected="false">${icon("cookie")}Cookie</button>` : ""}
      </div>
      <div id="login-pane" class="login-pane"></div>
      <div class="form-error" id="login-error">${icon("alert")}<span></span></div>`,
    footer: `<button class="btn btn-ghost" type="button" data-modal-close>取消</button>`,
    onMount: (root) => {
      closeModalFn = () => {
        clearPoll();
        modal?.close?.();
      };
      root.addEventListener("click", (event) => {
        const tab = event.target.closest("[data-login-tab]");
        if (tab) {
          activeTab = tab.dataset.loginTab;
          root.querySelectorAll("[data-login-tab]").forEach((b) => b.setAttribute("aria-selected", String(b === tab)));
          renderPane(root);
        }
      });
      renderPane(root);
    },
    onClose: () => {
      clearPoll();
      closeModalFn = null;
    },
  });
  return modal;
}

function error(root, message) {
  const node = root.querySelector("#login-error");
  if (!node) return;
  node.classList.toggle("is-visible", Boolean(message));
  node.querySelector("span").textContent = message || "";
}

function renderPane(root) {
  clearPoll();
  error(root, "");
  const pane = root.querySelector("#login-pane");
  if (!pane) return;
  if (activeTab === "qr") renderQR(pane, root);
  else if (activeTab === "phone") renderPhone(pane, root);
  else renderCookie(pane, root);
}

function renderQR(pane, root) {
  pane.innerHTML = `
    <div class="qr-wrap">
      <div class="qr-box" id="qr-box"><span class="spinner-lg" aria-hidden="true"></span></div>
      <div class="qr-message" id="qr-message">正在获取二维码…</div>
      ${activePlatform === "qq" ? `<div class="qr-type" role="group" aria-label="扫码类型"><button class="chip" type="button" data-qr-type="QQ" aria-pressed="true">QQ 扫码</button><button class="chip" type="button" data-qr-type="WX" aria-pressed="false">微信扫码</button></div>` : `<a class="link" id="qr-url" target="_blank" rel="noopener" hidden>在浏览器打开登录页 ${icon("external")}</a>`}
      <button class="btn btn-ghost btn-sm" type="button" id="qr-refresh">${icon("refresh")}刷新二维码</button>
      <p class="form-hint">二维码有效期较短；扫码后请在手机上确认。网易云遇到风控时可改用手机号或 Cookie。</p>
    </div>`;
  pane.querySelectorAll("[data-qr-type]").forEach((button) => {
    button.addEventListener("click", () => {
      qrType = button.dataset.qrType;
      pane.querySelectorAll("[data-qr-type]").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
      loadQR(root);
    });
  });
  pane.querySelector("#qr-refresh")?.addEventListener("click", () => loadQR(root));
  loadQR(root);
}

async function loadQR(root) {
  clearPoll();
  error(root, "");
  const box = root.querySelector("#qr-box");
  const message = root.querySelector("#qr-message");
  const link = root.querySelector("#qr-url");
  if (!box) return;
  box.innerHTML = `<span class="spinner-lg" aria-hidden="true"></span>`;
  message.textContent = "正在获取二维码…";
  try {
    const query = activePlatform === "qq" ? `?type=${encodeURIComponent(qrType)}` : "";
    const data = await api(`/api/accounts/${activePlatform}/login/qr${query}`);
    if (data.image) {
      box.innerHTML = `<img src="${esc(data.image)}" alt="登录二维码" width="180" height="180">`;
    } else {
      box.innerHTML = `<span class="form-hint">平台未返回二维码图片</span>`;
    }
    if (link && data.url) {
      link.href = data.url;
      link.hidden = false;
    }
    message.textContent = activePlatform === "qq"
      ? qrType === "QQ"
        ? "请使用手机 QQ 扫码，并在手机上确认"
        : "请使用微信扫码，并在手机上确认"
      : "请使用网易云音乐 App 扫码";
    schedulePoll(root);
  } catch (err) {
    box.innerHTML = `<span class="empty-ico">${icon("alert")}</span>`;
    message.textContent = err.message || "获取二维码失败";
    error(root, err.message);
  }
}

function schedulePoll(root) {
  clearPoll();
  pollTimer = setTimeout(async () => {
    try {
      const data = await api(`/api/accounts/${activePlatform}/login/qr/status`);
      const success = data.status === "success" || data.code === 803 || data.is_success;
      const expired = data.status === "expired" || data.code === 800;
      const message = root.querySelector("#qr-message");
      if (success) {
        await finishLogin(root, data.account);
        return;
      }
      if (expired) {
        if (message) message.textContent = data.message || "二维码已过期，请刷新";
        toast("二维码已过期，请刷新后重试", "warn");
        return;
      }
      if (message && data.message) message.textContent = data.message;
      schedulePoll(root);
    } catch (err) {
      if (err.status === 401) return;
      const message = root.querySelector("#qr-message");
      if (message) message.textContent = err.message || "检查扫码状态失败";
      pollTimer = setTimeout(() => schedulePoll(root), 4000);
    }
  }, 2200);
}

function renderPhone(pane, root) {
  pane.innerHTML = `
    <form class="phone-form" id="phone-form" autocomplete="on">
      <div class="form-row">
        <div class="form-field"><label class="form-label" for="login-country">国家区号</label><input class="input" id="login-country" value="86" inputmode="numeric" aria-label="国家区号"></div>
        <div class="form-field"><label class="form-label" for="login-phone">手机号</label><input class="input" id="login-phone" type="tel" inputmode="numeric" autocomplete="tel" placeholder="请输入手机号" required></div>
      </div>
      <div class="form-field">
        <label class="form-label" for="login-code">短信验证码 <small>6 位</small></label>
        <div class="input-row"><input class="input" id="login-code" inputmode="numeric" autocomplete="one-time-code" placeholder="验证码" maxlength="6"><button class="btn btn-ghost btn-sm" type="button" id="send-code">发送验证码</button></div>
      </div>
      <div class="settings-note" id="phone-note" hidden>${icon("alert")}<span></span></div>
      <button class="btn btn-primary" type="submit" id="phone-submit">登录</button>
      <p class="form-hint">网易云若触发风控，会返回安全验证链接；验证需与 NAS 使用同一出口 IP。</p>
    </form>`;
  const note = pane.querySelector("#phone-note");
  const setNote = (message, url = "") => {
    note.hidden = !message;
    note.querySelector("span").innerHTML = `${esc(message)}${url ? ` <a href="${esc(url)}" target="_blank" rel="noopener" class="link">打开安全验证 ${icon("external")}</a>` : ""}`;
  };
  pane.querySelector("#send-code")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const phone = pane.querySelector("#login-phone").value.trim();
    const country = Number(pane.querySelector("#login-country").value || 86);
    if (!phone) {
      error(root, "请先填写手机号");
      return;
    }
    button.disabled = true;
    button.textContent = "发送中…";
    error(root, "");
    try {
      const data = await api(`/api/accounts/${activePlatform}/login/sms`, { method: "POST", body: { phone, country_code: country } });
      if (data.status === "captcha_required") {
        setNote(data.message || "需要先完成图形验证码", data.captcha_url || "");
        toast(data.message || "请先完成图形验证码", "warn");
      } else if (data.status === "risk") {
        setNote(data.message || "平台触发风控，请先完成安全验证", data.verify_url || "");
        toast(data.message || "平台要求安全验证", "warn");
      } else if (data.status === "failed") {
        error(root, data.message || "发送验证码失败");
      } else {
        setNote(data.message || "验证码已发送");
        toast("验证码已发送", "success");
      }
    } catch (err) {
      error(root, err.message);
    } finally {
      button.disabled = false;
      button.textContent = "发送验证码";
    }
  });
  pane.querySelector("#phone-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const phone = pane.querySelector("#login-phone").value.trim();
    const code = pane.querySelector("#login-code").value.trim();
    const country = Number(pane.querySelector("#login-country").value || 86);
    if (!phone || !code) {
      error(root, "请填写手机号和验证码");
      return;
    }
    const button = pane.querySelector("#phone-submit");
    button.disabled = true;
    button.textContent = "登录中…";
    error(root, "");
    try {
      const data = await api(`/api/accounts/${activePlatform}/login/phone`, { method: "POST", body: { phone, code, country_code: country } });
      if (data.status === "success") {
        await finishLogin(root, data.account);
      } else if (data.status === "risk") {
        setNote(data.message || "平台要求安全验证", data.verify_url || "");
        error(root, data.message || "需要先完成安全验证");
      } else {
        error(root, data.message || "登录失败");
      }
    } catch (err) {
      error(root, err.message);
    } finally {
      button.disabled = false;
      button.textContent = "登录";
    }
  });
}

function renderCookie(pane, root) {
  pane.innerHTML = `
    <form class="cookie-form" id="cookie-form">
      <div class="form-field">
        <label class="form-label" for="login-cookie">Cookie / MUSIC_U</label>
        <textarea class="textarea" id="login-cookie" rows="5" placeholder="MUSIC_U=xxxx; __csrf=xxxx（也可以只粘贴 MUSIC_U 的值）" required></textarea>
      </div>
      <ol class="cookie-steps">
        <li>电脑浏览器打开 music.163.com 并登录</li>
        <li>F12 → 应用 / Application → Cookie</li>
        <li>复制 MUSIC_U 的值粘贴到上面</li>
      </ol>
      <button class="btn btn-primary" type="submit">使用 Cookie 登录</button>
    </form>`;
  pane.querySelector("#cookie-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const cookie = pane.querySelector("#login-cookie").value.trim();
    if (!cookie) {
      error(root, "请粘贴 Cookie");
      return;
    }
    const button = pane.querySelector("button[type='submit']");
    button.disabled = true;
    button.textContent = "登录中…";
    error(root, "");
    try {
      const data = await api(`/api/accounts/${activePlatform}/login/cookie`, { method: "POST", body: { cookie } });
      if (data.status === "success") await finishLogin(root, data.account);
      else error(root, data.message || "登录失败");
    } catch (err) {
      error(root, err.message);
    } finally {
      button.disabled = false;
      button.textContent = "使用 Cookie 登录";
    }
  });
}

async function finishLogin(root, account) {
  clearPoll();
  toast(account?.nickname ? `登录成功：${account.nickname}` : "登录成功", "success");
  try {
    await refreshAccounts();
    await refreshDashboard();
  } catch {
    /* ignore */
  }
  const cb = successCallback;
  successCallback = null;
  closeModalFn?.();
  if (typeof cb === "function") setTimeout(() => cb(), 60);
}
