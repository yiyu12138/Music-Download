/* Data loaders + SSE stream. */

import {
  api,
  emit,
  state,
  syncClock,
  toast,
  withBase,
} from "./core.js";

let sseGen = 0;
let tasksRefreshTimer = 0;
let dashboardRefreshTimer = 0;

function later(fn, delay) {
  return setTimeout(fn, delay);
}

export async function refreshAccounts() {
  const data = await api("/api/accounts");
  state.accounts = data.accounts || {};
  emit("accounts", state.accounts);
  return state.accounts;
}

export async function refreshMetadataAudit() {
  const data = await api("/api/metadata/audit");
  state.metadataAudit = data;
  state.metadataIssues = {};
  for (const item of data.issues || []) {
    state.metadataIssues[item.path] = item;
  }
  emit("metadata", data);
  return data;
}

export async function refreshDashboard() {
  const data = await api("/api/dashboard");
  state.dashboard = data;
  if (data.accounts) state.accounts = data.accounts;
  syncClock(data);
  emit("dashboard", data);
  return data;
}

export async function refreshTasks({ quiet = false } = {}) {
  const data = await api("/api/tasks?limit=500");
  state.tasks = Array.isArray(data.tasks) ? data.tasks : [];
  state.taskCounts = data.counts || {};
  state.taskActive = data.active || {};
  const latest = state.tasks.reduce((max, task) => Math.max(max, Number(task.updated_at || 0)), 0);
  if (latest) state.lastTaskUpdate = Math.max(state.lastTaskUpdate, latest);
  syncClock(data);
  emit("tasks", state.tasks);
  return data;
}

export async function refreshTasksSince() {
  if (!state.lastTaskUpdate) return refreshTasks();
  const data = await api(`/api/tasks?since=${state.lastTaskUpdate}&limit=500`);
  const incoming = Array.isArray(data.tasks) ? data.tasks : [];
  if (!incoming.length) return data;
  const map = new Map(state.tasks.map((t) => [t.id, t]));
  incoming.forEach((task) => {
    map.set(task.id, { ...(map.get(task.id) || {}), ...task });
    state.lastTaskUpdate = Math.max(state.lastTaskUpdate, Number(task.updated_at || 0));
  });
  state.tasks = [...map.values()].sort((a, b) => Number(b.updated_at || 0) - Number(a.updated_at || 0));
  if (data.counts) state.taskCounts = data.counts;
  if (data.active) state.taskActive = data.active;
  syncClock(data);
  emit("tasks", state.tasks);
  return data;
}

export async function refreshMonitor() {
  const data = await api("/api/monitor");
  state.monitor = data;
  emit("monitor", data);
  return data;
}

export async function refreshRecommendations({ platform = "", limit = 30, refresh = false } = {}) {
  const params = new URLSearchParams({ limit: String(limit) });
  if (platform) params.set("platform", platform);
  if (refresh) params.set("refresh", "true");
  const data = await api(`/api/recommendations?${params}`);
  state.recommendations = data;
  emit("recommendations", data);
  return data;
}

export async function refreshSettings() {
  const data = await api("/api/settings");
  state.settings = data.config || {};
  state.settingsPaths = data.paths || {};
  state.settingsFeatures = data.features || {};
  state.settingsMeta = { version: data.version, features: data.features || {} };
  emit("settings", data);
  return data;
}

export async function refreshSources() {
  const data = await api("/api/sources");
  state.sources = Array.isArray(data.sources) ? data.sources : [];
  state.sourcesAvailable = Boolean(data.available);
  emit("sources", data);
  return data;
}

export function scheduleTasksRefresh(delay = 500) {
  clearTimeout(tasksRefreshTimer);
  tasksRefreshTimer = later(() => {
    refreshTasks().catch((err) => {
      if (err?.status !== 401) console.warn("刷新任务失败", err);
    });
  }, delay);
}

export function scheduleDashboardRefresh(delay = 700) {
  clearTimeout(dashboardRefreshTimer);
  dashboardRefreshTimer = later(() => {
    refreshDashboard().catch((err) => {
      if (err?.status !== 401) console.warn("刷新总览失败", err);
    });
  }, delay);
}

function mergeTaskEvent(payload) {
  if (!payload || payload.id == null) return;
  const id = Number(payload.id);
  const task = state.tasks.find((t) => Number(t.id) === id);
  if (task) {
    Object.assign(task, payload);
    if (payload.updated_at) state.lastTaskUpdate = Math.max(state.lastTaskUpdate, Number(payload.updated_at));
    emit("tasks", state.tasks);
  }
}

function handleEvent(name, data) {
  if (name === "task.updated") {
    mergeTaskEvent(data);
    scheduleTasksRefresh(550);
    scheduleDashboardRefresh(850);
  } else if (name === "batch.updated") {
    scheduleDashboardRefresh(400);
  } else if (name === "monitor.health") {
    if (state.dashboard?.monitor?.health && data?.platform) {
      state.dashboard.monitor.health[data.platform] = data;
      emit("dashboard", state.dashboard);
    }
    if (state.monitor?.health && data?.platform) {
      state.monitor.health[data.platform] = data;
      emit("monitor", state.monitor);
    }
    scheduleDashboardRefresh(700);
  } else if (name === "account.updated") {
    refreshAccounts().catch(() => {});
    scheduleDashboardRefresh(500);
  } else if (name === "log") {
    emit("log", data);
  }
}

export function stopSSE() {
  sseGen += 1;
  if (state.sse.controller) state.sse.controller.abort();
  state.sse.controller = null;
  if (state.sse.timer) clearTimeout(state.sse.timer);
  state.sse.timer = null;
  state.sse.connected = false;
  state.sse.attempt = 0;
}

export function startSSE() {
  stopSSE();
  const gen = sseGen;
  const controller = new AbortController();
  state.sse.controller = controller;

  const reconnect = () => {
    if (gen !== sseGen || controller.signal.aborted || !state.auth.authenticated) return;
    state.sse.connected = false;
    emit("sse", { connected: false });
    const delay = Math.min(30000, 1200 * 2 ** Math.min(state.sse.attempt, 4));
    state.sse.attempt += 1;
    clearTimeout(state.sse.timer);
    state.sse.timer = setTimeout(connect, delay);
  };

  const connect = async () => {
    if (gen !== sseGen || controller.signal.aborted) return;
    try {
      const res = await fetch(withBase("/api/events"), {
        credentials: "same-origin",
        headers: { Accept: "text/event-stream", "Cache-Control": "no-cache" },
        signal: controller.signal,
      });
      if (res.status === 401) {
        throw Object.assign(new Error("会话已过期"), { status: 401 });
      }
      if (!res.ok || !res.body) {
        throw new Error(`SSE 连接失败（HTTP ${res.status}）`);
      }
      state.sse.connected = true;
      state.sse.attempt = 0;
      emit("sse", { connected: true });
      refreshTasksSince().catch(() => {});
      refreshDashboard().catch(() => {});
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let index;
        while ((index = buffer.indexOf("\n\n")) >= 0) {
          const block = buffer.slice(0, index);
          buffer = buffer.slice(index + 2);
          let eventName = "message";
          let dataText = "";
          block.split("\n").forEach((line) => {
            if (line.startsWith("event:")) eventName = line.slice(6).trim();
            else if (line.startsWith("data:")) dataText += line.slice(5).trim();
          });
          if (!dataText) continue;
          try {
            handleEvent(eventName, JSON.parse(dataText));
          } catch {
            /* ignore malformed event */
          }
        }
      }
      if (!controller.signal.aborted) reconnect();
    } catch (err) {
      if (controller.signal.aborted || gen !== sseGen) return;
      if (err?.status === 401) {
        emit("unauthorized", err);
        return;
      }
      console.warn("SSE 已断开，将自动重连", err?.message || err);
      reconnect();
    }
  };

  connect();
}

export function taskCountsDerived() {
  const counts = state.taskCounts || {};
  const active = (counts.queued || 0) + (counts.downloading || 0);
  const waiting = counts.waiting_for_retry || 0;
  const completed = (counts.completed || 0) + (counts.local_exists || 0);
  const failed = counts.failed || 0;
  const cancelled = counts.cancelled || 0;
  const total = Object.values(counts).reduce((sum, n) => sum + Number(n || 0), 0);
  return { counts, active, waiting, completed, failed, cancelled, total };
}

export function showFatal(err) {
  toast(err?.message || String(err), "error", 6500);
}
