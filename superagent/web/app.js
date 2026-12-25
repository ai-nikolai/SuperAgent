/* SuperAgent frontend — vanilla ES module, zero dependencies. */

const TOKEN = new URLSearchParams(location.search).get("token") || "";

// ---------------------------------------------------------------------------
// tiny helpers
// ---------------------------------------------------------------------------

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function escapeHtml(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function uid(prefix = "l") {
  return `${prefix}${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;
}

function collapse(value, limit = 90) {
  const one = String(value == null ? "" : value).replace(/\s+/g, " ").trim();
  return one.length > limit ? one.slice(0, limit - 1) + "…" : one;
}

function formatRelative(ts) {
  if (!ts) return "";
  const diff = Math.max(0, Date.now() / 1000 - Number(ts));
  if (diff < 60) return "just now";
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  if (diff < 7 * 86400) return `${Math.floor(diff / 86400)}d ago`;
  return new Date(Number(ts) * 1000).toLocaleDateString();
}

function formatTimestamp(ts) {
  const value = Number(ts || 0);
  if (!value) return "";
  const date = new Date(value * 1000);
  if (Number.isNaN(date.getTime())) return "";
  const now = new Date();
  const time = date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (date.toDateString() === now.toDateString()) return time;
  return `${date.toLocaleDateString([], { month: "short", day: "numeric" })}, ${time}`;
}

function formatNumber(n) {
  const value = Number(n || 0);
  return value.toLocaleString("en-US");
}

function percentLabel(fraction) {
  const pct = Math.min(1, Math.max(0, Number(fraction || 0))) * 100;
  if (pct === 0) return "0%";
  if (pct < 1) return "<1%";
  return `${Math.round(pct)}%`;
}

function formatDuration(seconds) {
  const value = Number(seconds || 0);
  return value < 10 ? `${value.toFixed(1)}s` : `${Math.round(value)}s`;
}

// ---------------------------------------------------------------------------
// markdown renderer (escaped, minimal, dependency-free)
// ---------------------------------------------------------------------------

function renderCodeBlock(lang, code) {
  const label = lang ? `<span class="code-lang">${escapeHtml(lang)}</span>` : "";
  return `<div class="md-code"><pre>${label}<button class="copy-code" type="button" title="Copy code">copy</button><code>${escapeHtml(code)}</code></pre></div>`;
}

function renderInline(source) {
  const codes = [];
  let text = escapeHtml(source);
  text = text.replace(/`([^`\n]+)`/g, (_, code) => {
    codes.push(code);
    return `\u0001IC${codes.length - 1}\u0001`;
  });
  text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  text = text.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  text = text.replace(/~~([^~]+)~~/g, "<del>$1</del>");
  text = text.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
    '<a href="$2" rel="noreferrer">$1</a>');
  text = text.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g,
    '$1<a href="$2" rel="noreferrer">$2</a>');
  text = text.replace(/\u0001IC(\d+)\u0001/g, (_, i) => `<code>${codes[Number(i)]}</code>`);
  return text;
}

function renderMarkdown(source) {
  if (!source) return "";
  let text = String(source).replace(/\r\n?/g, "\n");
  const blocks = [];
  text = text.replace(/```([\w+.-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
    blocks.push({ lang, code });
    return `\u0000CODE${blocks.length - 1}\u0000`;
  });
  // Unterminated fence: treat the remainder as code so it still reads well.
  text = text.replace(/```([\w+.-]*)\n([\s\S]*)$/, (_, lang, code) => {
    blocks.push({ lang, code });
    return `\u0000CODE${blocks.length - 1}\u0000`;
  });
  const lines = text.split("\n");
  const html = [];
  let list = null;
  let para = [];
  const flushPara = () => {
    if (para.length) {
      html.push(`<p>${para.map(renderInline).join("<br>")}</p>`);
      para = [];
    }
  };
  const closeList = () => {
    if (list) { html.push(`</${list}>`); list = null; }
  };
  const tableSeparator = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/;
  const splitTableRow = (line) => {
    let trimmed = line.trim();
    if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
    if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
    return trimmed.split("|").map((cell) => cell.trim());
  };
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    const codeMatch = line.match(/^\u0000CODE(\d+)\u0000$/);
    if (codeMatch) {
      flushPara(); closeList();
      const block = blocks[Number(codeMatch[1])];
      html.push(renderCodeBlock(block.lang, block.code.replace(/\n$/, "")));
      continue;
    }
    if (/^\s*$/.test(line)) { flushPara(); closeList(); continue; }
    if (line.includes("|") && i + 1 < lines.length && tableSeparator.test(lines[i + 1])) {
      flushPara(); closeList();
      const headers = splitTableRow(line);
      i += 1;
      const rows = [];
      while (i + 1 < lines.length && lines[i + 1].includes("|")
             && !/^\s*$/.test(lines[i + 1])) {
        i += 1;
        rows.push(splitTableRow(lines[i]));
      }
      html.push(`<table><thead><tr>${headers.map((cell) => `<th>${renderInline(cell)}</th>`).join("")}</tr></thead><tbody>${rows.map((row) => `<tr>${headers.map((_, index) => `<td>${renderInline(row[index] || "")}</td>`).join("")}</tr>`).join("")}</tbody></table>`);
      continue;
    }
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      flushPara(); closeList();
      const level = heading[1].length;
      html.push(`<h${level}>${renderInline(heading[2])}</h${level}>`);
      continue;
    }
    if (/^\s*(---+|\*\*\*+|___+)\s*$/.test(line)) {
      flushPara(); closeList(); html.push("<hr>"); continue;
    }
    if (/^\s*>\s?/.test(line)) {
      flushPara(); closeList();
      html.push(`<blockquote>${renderInline(line.replace(/^\s*>\s?/, ""))}</blockquote>`);
      continue;
    }
    const bullet = line.match(/^\s*[-*+]\s+(.*)$/);
    if (bullet) {
      flushPara();
      if (list !== "ul") { closeList(); html.push("<ul>"); list = "ul"; }
      const task = bullet[1].match(/^\[([ xX])\]\s+(.*)$/);
      if (task) {
        html.push(`<li class="md-task"><input type="checkbox" disabled ${task[1].toLowerCase() === "x" ? "checked" : ""}> ${renderInline(task[2])}</li>`);
      } else {
        html.push(`<li>${renderInline(bullet[1])}</li>`);
      }
      continue;
    }
    const numbered = line.match(/^\s*\d+[.)]\s+(.*)$/);
    if (numbered) {
      flushPara();
      if (list !== "ol") { closeList(); html.push("<ol>"); list = "ol"; }
      html.push(`<li>${renderInline(numbered[1])}</li>`);
      continue;
    }
    if (list) closeList();
    para.push(line);
  }
  flushPara(); closeList();
  return html.join("");
}

// ---------------------------------------------------------------------------
// API
// ---------------------------------------------------------------------------

class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

const api = {
  async request(path, { method = "GET", body, signal } = {}) {
    const headers = { "X-SuperAgent-Token": TOKEN };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    let res;
    try {
      res = await fetch(path, {
        method, headers, signal,
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
    } catch (err) {
      if (err && err.name === "AbortError") throw err;
      throw new ApiError(err.message || "network error", 0);
    }
    const text = await res.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; }
    catch { data = { error: text || res.statusText }; }
    if (!res.ok) throw new ApiError(data.error || `${res.status} ${res.statusText}`, res.status);
    return data;
  },
  state: () => api.request("/api/state"),
  preferences: (payload) => api.request("/api/preferences", { method: "POST", body: payload }),
  hosts: () => api.request("/api/hosts"),
  upsertHost: (payload) => api.request("/api/hosts", { method: "POST", body: payload }),
  deleteHost: (id) => api.request(`/api/hosts/${encodeURIComponent(id)}`, { method: "DELETE" }),
  testHost: (id) => api.request(`/api/hosts/${encodeURIComponent(id)}/test`, { method: "POST", body: {} }),
  installHost: (id) => api.request(`/api/hosts/${encodeURIComponent(id)}/install`, { method: "POST", body: {} }),
  sessions: (hostId) => api.request(`/api/hosts/${encodeURIComponent(hostId)}/sessions`),
  deleteSession: (hostId, sessionId) => api.request(`/api/hosts/${encodeURIComponent(hostId)}/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" }),
  exportSession: (hostId, sessionId, workdir) => api.request(`/api/hosts/${encodeURIComponent(hostId)}/sessions/${encodeURIComponent(sessionId)}/export`, {
    method: "POST", body: { workdir },
  }),
  archiveSession: (hostId, sessionId, title, workdir) => api.request(`/api/hosts/${encodeURIComponent(hostId)}/sessions/${encodeURIComponent(sessionId)}/archive`, {
    method: "POST", body: { title, workdir },
  }),
  unarchiveSession: (hostId, sessionId) => api.request(`/api/hosts/${encodeURIComponent(hostId)}/sessions/${encodeURIComponent(sessionId)}/unarchive`, {
    method: "POST", body: {},
  }),
  providers: () => api.request("/api/providers"),
  upsertProvider: (payload) => api.request("/api/providers", { method: "POST", body: payload }),
  deleteProvider: (id) => api.request(`/api/providers/${encodeURIComponent(id)}`, { method: "DELETE" }),
  setDefaultProvider: (id) => api.request("/api/providers/default", { method: "POST", body: { id } }),
  chat: (id) => api.request(`/api/chats/${encodeURIComponent(id)}`),
  openChat: (payload) => api.request("/api/chats", { method: "POST", body: payload }),
  closeChat: (id) => api.request(`/api/chats/${encodeURIComponent(id)}`, { method: "DELETE" }),
  prompt: (id, text) => api.request(`/api/chats/${encodeURIComponent(id)}/prompt`, { method: "POST", body: { text } }),
  cancel: (id) => api.request(`/api/chats/${encodeURIComponent(id)}/cancel`, { method: "POST", body: {} }),
  respond: (id, requestId, value) => api.request(`/api/chats/${encodeURIComponent(id)}/respond`, {
    method: "POST", body: { request_id: requestId, value },
  }),
  command: (id, command, fields = {}) => api.request(`/api/chats/${encodeURIComponent(id)}/command`, {
    method: "POST", body: { command, ...fields },
  }),
  history: (id) => api.request(`/api/chats/${encodeURIComponent(id)}/history`, {
    method: "POST", body: {},
  }),
  settings: (id) => api.request(`/api/chats/${encodeURIComponent(id)}/settings`),
  setSettings: (id, changes) => api.request(`/api/chats/${encodeURIComponent(id)}/settings`, {
    method: "POST", body: { changes },
  }),
  applyProvider: (id, providerId) => api.request(`/api/chats/${encodeURIComponent(id)}/apply-provider`, {
    method: "POST", body: { provider_id: providerId },
  }),
  refresh: (id) => api.request(`/api/chats/${encodeURIComponent(id)}/refresh`, {
    method: "POST", body: {},
  }),
  reconnect: (id) => api.request(`/api/chats/${encodeURIComponent(id)}/reconnect`, {
    method: "POST", body: {},
  }),
  updateInfo: (refresh = false) => api.request(`/api/update${refresh ? "?refresh=1" : ""}`),
  runUpdate: () => api.request("/api/update", { method: "POST", body: {} }),
  sshPending: () => api.request("/api/ssh/pending"),
  sshRespond: (id, value, remember) => api.request("/api/ssh/respond", {
    method: "POST", body: { id, value, remember: !!remember },
  }),
};

// ---------------------------------------------------------------------------
// app state
// ---------------------------------------------------------------------------

const SLASH_COMMANDS = [
  ["/help", "open the mini-code commands window"],
  ["/settings", "open session settings"],
  ["/plan", "open the plan panel"],
  ["/todo", "open the todo list panel"],
  ["/context", "open the context breakdown panel"],
  ["/skills", "show skills available to this session"],
  ["/background", "open background tasks"],
  ["/history", "open recorded conversation turns"],
  ["/expand", "show tool call detail"],
  ["/skip-plan", "send a prompt without plan mode"],
  ["/reset", "rewind the conversation"],
  ["/image", "stage an image for the next message"],
  ["/clear", "dismiss command output and notices"],
  ["/quit", "save and end the session"],
];

function savedCollapsedHosts() {
  try {
    const parsed = JSON.parse(localStorage.getItem("sa.collapsedHosts") || "[]");
    return new Set(Array.isArray(parsed) ? parsed.map(String) : []);
  } catch { return new Set(); }
}

const store = {
  state: { hosts: [], last_host: "local", recent_workdirs: [], providers: [], default_provider: null, archived_sessions: [], chats: [] },
  activeHostId: null,
  sessionsByHost: {},
  hostSessionsMeta: {},
  sessionsRequestId: 0,
  chatId: null,
  chat: null,
  eventSource: null,
  sseConnected: false,
  sseDown: false,
  drawerOpen: false,
  drawerTab: "overview",
  theme: localStorage.getItem("sa.theme") || "auto",
  stickBottom: true,
  hasNewBelow: false,
  transcriptScrollTop: 0,
  openTools: new Set(),
  collapsedHosts: savedCollapsedHosts(),
  pendingDraft: null,
  pendingCommand: null,
  showHome: true,
  refreshTimer: null,
  modal: null,
  modalState: null,
};

const els = {};

function cacheEls() {
  for (const id of [
    "app", "sidebar", "sidebar-close", "sidebar-open", "sidebar-scrim",
    "new-chat-btn", "hosts-btn", "refresh-sessions", "archived-btn",
    "archived-count", "sessions-list", "settings-btn", "providers-btn", "about-btn", "app-version",
    "brand-home", "home-view", "chat-pane",
    "chat-title", "chat-meta", "context-meter", "context-fill",
    "context-percent", "drawer-toggle",
    "update-btn", "update-btn-text", "theme-toggle", "transport-banner",
    "transcript", "jump-latest", "workings-line", "composer", "composer-input", "composer-status",
    "composer-provider-select", "composer-provider-refresh",
    "queue-btn", "stop-btn", "send-btn",
    "pending-host", "queue-host", "drawer", "drawer-tabs", "drawer-refresh", "drawer-close",
    "drawer-body", "modal-backdrop", "modal", "askpass-host", "toast-stack",
  ]) {
    els[id] = document.getElementById(id);
  }
}

// ---------------------------------------------------------------------------
// toasts
// ---------------------------------------------------------------------------

function toast(message, type = "") {
  if (!els["toast-stack"]) return;
  const node = document.createElement("div");
  node.className = `toast ${type}`;
  node.textContent = message;
  els["toast-stack"].appendChild(node);
  setTimeout(() => {
    node.style.opacity = "0";
    node.style.transition = "opacity 200ms ease";
    setTimeout(() => node.remove(), 220);
  }, 3600);
}

// ---------------------------------------------------------------------------
// theme
// ---------------------------------------------------------------------------

const THEMES = [
  { id: "auto", name: "System", icon: "◐", desc: "Follow the operating system appearance." },
  { id: "light", name: "Light", icon: "☀", desc: "Warm paper surfaces with deep teal accents." },
  { id: "dark", name: "Solar Night", icon: "☾", desc: "Dark red solar theme with ember accents." },
];

function themeOption(id) {
  return THEMES.find((theme) => theme.id === id) || THEMES[0];
}

// The macOS window shell paints its title bar with the page background so the
// chrome carries the Solar palette instead of the system grey. It listens for
// {theme, background} on the "theme" message handler; browsers have none.
function nativeThemeHandler() {
  return (window.webkit && window.webkit.messageHandlers
    && window.webkit.messageHandlers.theme) || null;
}

function resolvedTheme() {
  if (store.theme === "dark" || store.theme === "light") return store.theme;
  return window.matchMedia
    && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function syncNativeChrome() {
  const handler = nativeThemeHandler();
  if (!handler) return;
  const background = getComputedStyle(document.documentElement)
    .getPropertyValue("--bg").trim();
  handler.postMessage({ theme: resolvedTheme(), background });
}

function applyTheme() {
  if (store.theme === "auto") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", store.theme);
  const btn = els["theme-toggle"];
  const option = themeOption(store.theme);
  if (btn) {
    btn.textContent = option.icon;
    btn.title = `Appearance: ${option.name}`;
  }
  syncNativeChrome();
}

// "System" follows the OS, so a live appearance change must repaint the chrome.
if (window.matchMedia) {
  const appearance = window.matchMedia("(prefers-color-scheme: dark)");
  const onAppearanceChange = () => { if (store.theme === "auto") applyTheme(); };
  if (appearance.addEventListener) appearance.addEventListener("change", onAppearanceChange);
  else if (appearance.addListener) appearance.addListener(onAppearanceChange);
}

// UI preferences also live server-side (config.json "ui") so a new install -
// a fresh webview with empty localStorage - comes back with the same theme,
// host groups and new-session defaults.
function saveUiPreferences(patch) {
  try {
    api.preferences({ ui: patch }).catch(() => {});
  } catch { /* offline: localStorage still has it */ }
}

function setTheme(id) {
  if (!THEMES.some((theme) => theme.id === id)) return;
  store.theme = id;
  localStorage.setItem("sa.theme", id);
  applyTheme();
  saveUiPreferences({ theme: id });
}

function openAppearanceModal() {
  const render = () => {
    openModal(`${modalHead("Appearance", "Choose a theme. Changes apply immediately.")}
      <div class="appearance-list">
        ${THEMES.map((theme) => `<button type="button" class="appearance-option ${store.theme === theme.id ? "active" : ""}" data-theme-choice="${theme.id}">
          <span class="appearance-icon" aria-hidden="true">${theme.icon}</span>
          <span class="appearance-text"><span class="appearance-name">${escapeHtml(theme.name)}</span><span class="appearance-desc">${escapeHtml(theme.desc)}</span></span>
          <span class="appearance-check" aria-hidden="true">${store.theme === theme.id ? "✓" : ""}</span>
        </button>`).join("")}
      </div>
      <div class="modal-actions"><span class="spacer"></span><button class="ghost-btn" data-modal-close>Done</button></div>`);
    for (const button of $$("[data-theme-choice]", els["modal"])) {
      button.addEventListener("click", () => {
        setTheme(button.dataset.themeChoice);
        if (store.showHome) renderHome();
        render();
      });
    }
  };
  render();
}

// The in-app twin of the macOS "About SuperAgent" panel: logo, version, licence.
function openAboutModal() {
  const version = store.state.version || "";
  openModal(`${modalHead("About", "A local-first desktop shell for mini-code.")}
    <div class="about-card">
      <div class="about-mark" aria-hidden="true">
        <svg viewBox="0 0 24 24"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z" fill="currentColor"/></svg>
      </div>
      <div class="about-name">SuperAgent</div>
      <div class="about-version" id="about-version">${version ? "v" + escapeHtml(version) : "version unknown"}</div>
      <p class="about-desc">Streams mini-code sessions over its NDJSON protocol, on this machine or over SSH.</p>
      <div class="about-links">
        <a href="https://github.com/ai-nikolai/SuperAgent" target="_blank" rel="noopener">GitHub</a>
        <span class="sep">·</span>
        <a href="https://nikolairozanov.com/projects.html" target="_blank" rel="noopener">Website</a>
        <span class="sep">·</span>
        <a href="https://github.com/ai-nikolai/mini-code-cli" target="_blank" rel="noopener">mini-code</a>
      </div>
      <div class="about-license">AGPL-3.0-only · Solar theme</div>
    </div>
    <div class="modal-actions"><span class="spacer"></span><button class="ghost-btn" data-modal-close>Close</button></div>`);
}

// ---------------------------------------------------------------------------
// host / session sidebar
// ---------------------------------------------------------------------------

function hosts() { return store.state.hosts || []; }
function hostById(id) { return hosts().find((h) => h.id === id) || null; }
function activeHost() { return hostById(store.activeHostId) || hosts()[0] || null; }
function providers() { return store.state.providers || []; }
function providerById(id) { return providers().find((p) => p.id === id) || null; }

function hostSessions(hostId) {
  return store.sessionsByHost[hostId] || [];
}

function allSessions() {
  return hosts().flatMap((host) => hostSessions(host.id));
}

function archivedSessions() {
  return Array.isArray(store.state.archived_sessions) ? store.state.archived_sessions : [];
}

function archivedSessionKey(hostId, sessionId) {
  return `${hostId}:${sessionId}`;
}

function archivedSessionMap() {
  const map = new Map();
  for (const item of archivedSessions()) {
    if (item && item.host_id && item.id) map.set(archivedSessionKey(item.host_id, item.id), item);
  }
  return map;
}

function renderArchivedButton() {
  const count = archivedSessions().length;
  const badge = els["archived-count"];
  if (!badge) return;
  badge.textContent = count ? String(count) : "";
  badge.classList.toggle("hidden", !count);
}

function toggleHostGroup(hostId) {
  if (store.collapsedHosts.has(hostId)) store.collapsedHosts.delete(hostId);
  else store.collapsedHosts.add(hostId);
  localStorage.setItem("sa.collapsedHosts", JSON.stringify([...store.collapsedHosts]));
  saveUiPreferences({ collapsedHosts: [...store.collapsedHosts] });
  renderSessions();
}

function renderSessions() {
  renderArchivedButton();
  const list = els["sessions-list"];
  const hostList = hosts();
  if (!hostList.length) {
    list.innerHTML = `<div class="sessions-empty">No hosts configured.</div>`;
    return;
  }
  const archivedMap = archivedSessionMap();
  list.innerHTML = hostList.map((host) => {
    const allHostSessions = hostSessions(host.id);
    const sessions = allHostSessions.filter((session) => !archivedMap.has(archivedSessionKey(host.id, session.id)));
    const hiddenCount = allHostSessions.length - sessions.length;
    const meta = store.hostSessionsMeta[host.id] || {};
    const collapsed = store.collapsedHosts.has(host.id);
    const activeId = store.chat && store.chat.host_id === host.id
      ? store.chat.mini_session_id : null;
    let body = "";
    if (!collapsed) {
      if (meta.error) {
        body = `<div class="sessions-host-message error">${escapeHtml(meta.error)}</div>`;
      } else if (meta.loading && !sessions.length) {
        body = `<div class="sessions-host-message">Loading sessions…</div>`;
      } else if (!sessions.length) {
        body = hiddenCount
          ? `<div class="sessions-host-message">All ${hiddenCount} session${hiddenCount === 1 ? "" : "s"} archived. <button type="button" class="sessions-link" data-open-archived>View archived</button></div>`
          : `<div class="sessions-host-message">No sessions yet on this host.</div>`;
      } else {
        body = sessions.map((session) => {
          const active = activeId && session.id === activeId;
          const title = session.title || "(new session)";
          const turns = Number(session.turns || 0);
          const metaText = [formatRelative(session.updated_at), turns ? `${turns} turn${turns === 1 ? "" : "s"}` : ""].filter(Boolean).join(" · ");
          const canExport = host.kind === "ssh";
          return `<div class="session-row ${active ? "active" : ""} ${canExport ? "has-export" : ""}">
            <button class="session-item ${active ? "active" : ""}" data-session-id="${escapeHtml(session.id)}" data-host-id="${escapeHtml(host.id)}" title="${escapeHtml(title)}">
              <div class="session-title">${escapeHtml(title)}</div>
              <div class="session-sub"><span class="session-dot ${active ? "live" : ""}"></span><span>${escapeHtml(metaText)}</span></div>
            </button>
            <button class="session-archive" type="button" data-archive-session="${escapeHtml(session.id)}" data-archive-host="${escapeHtml(host.id)}" title="Archive session" aria-label="Archive session">⊟</button>
            ${canExport ? `<button class="session-export" type="button" data-export-session="${escapeHtml(session.id)}" data-export-host="${escapeHtml(host.id)}" title="Export session to Local" aria-label="Export session to Local">⇩</button>` : ""}
            <button class="session-delete" type="button" data-delete-session="${escapeHtml(session.id)}" data-delete-host="${escapeHtml(host.id)}" title="Delete session" aria-label="Delete session">✕</button>
          </div>`;
        }).join("");
      }
    }
    const hostDetail = host.kind === "ssh" ? (host.ssh_target || "SSH") : "Local";
    return `<div class="session-group ${collapsed ? "collapsed" : ""}" data-host-group="${escapeHtml(host.id)}">
      <button type="button" class="session-group-head" data-toggle-host="${escapeHtml(host.id)}" aria-expanded="${!collapsed}" title="${escapeHtml(host.name)} · ${escapeHtml(hostDetail)}">
        <span class="session-group-chevron" aria-hidden="true">${collapsed ? "▸" : "▾"}</span>
        <span class="session-group-name">${escapeHtml(host.name)}</span>
        <span class="session-group-count">${sessions.length}</span>
      </button>
      ${collapsed ? "" : `<div class="session-group-items">${body}</div>`}
    </div>`;
  }).join("");
}

async function loadSessions() {
  const hostList = hosts();
  const requestId = ++store.sessionsRequestId;
  if (!hostList.length) {
    store.sessionsByHost = {};
    store.hostSessionsMeta = {};
    renderSessions();
    return;
  }
  for (const host of hostList) {
    if (!Array.isArray(store.sessionsByHost[host.id])) {
      store.sessionsByHost[host.id] = [];
    }
    store.hostSessionsMeta[host.id] = { loading: true, error: "" };
  }
  renderSessions();
  await Promise.all(hostList.map(async (host) => {
    const hostId = host.id;
    const previous = hostSessions(hostId);
    try {
      const data = await api.sessions(hostId);
      if (requestId !== store.sessionsRequestId) return;
      store.sessionsByHost[hostId] = (data.sessions || []).map((session) => ({ ...session, host_id: hostId }));
      store.hostSessionsMeta[hostId] = { loading: false, error: "" };
    } catch (err) {
      if (requestId !== store.sessionsRequestId) return;
      store.sessionsByHost[hostId] = previous;
      store.hostSessionsMeta[hostId] = {
        loading: false,
        error: err.status === 0 ? "Host unreachable" : err.message,
      };
    }
  }));
  if (requestId !== store.sessionsRequestId) return;
  const hostIds = new Set(hostList.map((host) => host.id));
  for (const key of Object.keys(store.sessionsByHost)) {
    if (!hostIds.has(key)) delete store.sessionsByHost[key];
  }
  for (const key of Object.keys(store.hostSessionsMeta)) {
    if (!hostIds.has(key)) delete store.hostSessionsMeta[key];
  }
  renderSessions();
  if (store.showHome) renderHome();
}

// ---------------------------------------------------------------------------
// header / context meter / banner / composer
// ---------------------------------------------------------------------------

function hostLabel(hostId) {
  const host = hostById(hostId);
  if (!host) return hostId || "";
  return host.kind === "ssh" ? `${host.name} (${host.ssh_target})` : host.name;
}

function renderHeader() {
  const chat = store.chat;
  if (store.showHome || !chat) {
    els["chat-title"].textContent = "Home";
    els["chat-meta"].innerHTML = "<span>Settings · Hosts · Providers · Updates</span>";
    els["context-meter"].classList.add("hidden");
    els["drawer-toggle"].disabled = true;
    els["settings-btn"].disabled = !chat;
    return;
  }
  els["chat-title"].textContent = chat.title || "New session";
  const state = chat.state || {};
  const bits = [];
  bits.push(`<span>${escapeHtml(hostLabel(chat.host_id))}</span>`);
  const provider = chat.provider_id ? providerById(chat.provider_id) : null;
  if (provider) bits.push(`<span>${escapeHtml(provider.name)}</span>`);
  if (state.model) bits.push(`<span>${escapeHtml(state.model)}</span>`);
  if (chat.workdir) bits.push(`<span title="${escapeHtml(chat.workdir)}">${escapeHtml(collapse(chat.workdir, 42))}</span>`);
  if (state.permissions && state.permissions !== "auto") bits.push(`<span>${escapeHtml(state.permissions)}</span>`);
  if (state.full_file_access) bits.push("<span>full file access</span>");
  els["chat-meta"].innerHTML = bits.join('<span class="sep">·</span>');
  els["drawer-toggle"].disabled = false;
  els["settings-btn"].disabled = false;

  const ctx = state.context || {};
  if (typeof ctx.fraction === "number" && ctx.window) {
    els["context-meter"].classList.remove("hidden");
    const pct = Math.min(1, Math.max(0, ctx.fraction)) * 100;
    const fill = els["context-fill"];
    fill.style.width = `${pct > 0 ? Math.max(pct, 1.5) : 0}%`;
    fill.className = "meter-fill";
    const limitFrac = ctx.limit && ctx.window ? ctx.limit / ctx.window : 0.85;
    if (ctx.fraction >= limitFrac) fill.classList.add("danger");
    else if (ctx.fraction >= limitFrac * 0.8) fill.classList.add("warn");
    els["context-percent"].textContent = percentLabel(ctx.fraction);
    els["context-meter"].title = `Context: ${formatNumber(ctx.projected_tokens)} / ${formatNumber(ctx.window)} tokens` +
      (ctx.limit ? ` (compaction at ${formatNumber(ctx.limit)})` : "");
  } else {
    els["context-meter"].classList.add("hidden");
  }
}

function renderTransportBanner() {
  const banner = els["transport-banner"];
  const chat = store.chat;
  if (!chat || store.showHome) { banner.classList.add("hidden"); return; }
  const transport = chat.transport || {};
  const status = transport.status || (chat.connected ? "connected" : "connecting");
  let message = "";
  let error = false;
  let action = "";
  if (store.sseDown && chat.connected) {
    message = "Live connection interrupted — retrying…";
  } else if (status === "connected" || (!status && chat.connected)) {
    banner.classList.add("hidden");
    return;
  } else if (status === "connecting") {
    message = transport.message || "Connecting to mini-code…";
  } else if (status === "reconnecting") {
    message = transport.message || "Connection lost — reconnecting…";
  } else if (status === "disconnected") {
    message = transport.message || "Disconnected from mini-code.";
    error = true;
    action = `<button data-banner-action="reconnect">Reconnect</button>`;
  } else if (status === "error") {
    message = transport.message || "Could not start mini-code.";
    error = true;
  } else if (status === "closed") {
    message = transport.message || "Session ended.";
  } else {
    message = transport.message || status;
  }
  const detail = transport.detail ? ` — ${collapse(transport.detail, 180)}` : "";
  banner.innerHTML = `<span>${escapeHtml(message + detail)}</span><span class="spacer"></span>${action}`;
  banner.classList.remove("hidden", "error");
  if (error) banner.classList.add("error");
}

function renderQueue() {
  const host = els["queue-host"];
  if (!host) return;
  const chat = store.chat;
  const queued = chat && Array.isArray(chat.queued) ? chat.queued : [];
  if (!queued.length) {
    host.classList.add("hidden");
    host.innerHTML = "";
    return;
  }
  host.classList.remove("hidden");
  host.innerHTML = `<div class="queue-strip">
    <div class="queue-strip-head">
      <span class="queue-title">Queued</span>
      <span class="queue-count">${queued.length}</span>
      <span class="queue-hint">sent after the current turn</span>
    </div>
    <div class="queue-items">
      ${queued.map((item, index) => `<div class="queue-item" title="${escapeHtml(item.text || "")}">
        <span class="queue-index">${index + 1}</span>
        <span class="queue-text">${escapeHtml(collapse(item.text || "", 160))}</span>
      </div>`).join("")}
    </div>
  </div>`;
}

function renderComposer() {
  renderQueue();
  const chat = store.chat;
  const input = els["composer-input"];
  const sendBtn = els["send-btn"];
  const stopBtn = els["stop-btn"];
  const status = els["composer-status"];
  if (!chat) {
    els["composer"].classList.add("disabled");
    input.disabled = true;
    sendBtn.disabled = true;
    stopBtn.classList.add("hidden");
    status.textContent = "Start a new session to chat with mini-code";
    return;
  }
  els["composer"].classList.remove("disabled");
  input.disabled = false;
  const pending = chat.pending || [];
  const connected = chat.connected && !["reconnecting", "disconnected", "closed", "error"].includes((chat.transport || {}).status);
  const busy = !!chat.busy;
  sendBtn.disabled = !connected;
  stopBtn.classList.toggle("hidden", !busy);
  stopBtn.disabled = !connected;
  sendBtn.textContent = busy ? "Queue" : "Send";
  sendBtn.title = busy ? "Queue for the next turn" : "Send (Enter)";
  // status line
  let text = "";
  if (pending.length) {
    const req = pending[0];
    text = req.kind === "permission" ? `Waiting for permission: ${req.name}` : "Waiting for your response above";
  } else if (!connected) {
    text = (chat.transport && chat.transport.message) || "Reconnecting…";
  } else if (chat.paused || (chat.state && chat.state.paused)) {
    text = "Paused";
  } else if (busy) {
    const st = chat.status;
    if (chat.streaming && chat.streaming.content) text = "Responding…";
    else if (st && st.active) text = `${st.message || "Working"}${st.tool ? `: ${st.tool}` : ""}…`;
    else text = "Working…";
  } else {
    const raw = input.value;
    const slashMatch = raw.startsWith("/") && !raw.includes(" ") ? SLASH_COMMANDS.filter(([c]) => c.startsWith(raw)) : [];
    if (slashMatch.length) text = slashMatch.slice(0, 3).map(([c, d]) => `${c} — ${d}`).join("   ");
    else {
      const model = chat.state && chat.state.model ? chat.state.model : "";
      text = model ? `Ready · ${model}` : "Ready";
    }
  }
  status.textContent = text;
  autoGrowInput();
}

function autoGrowInput() {
  const input = els["composer-input"];
  if (!input) return;
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 220) + "px";
}

function renderComposerProvider() {
  const select = els["composer-provider-select"];
  if (!select) return;
  const chat = store.chat;
  if (!chat) {
    select.innerHTML = `<option value="">No session</option>`;
    select.disabled = true;
    select.dataset.sig = "";
    return;
  }
  const list = providers();
  const current = chat.provider_id || "";
  const sig = JSON.stringify([current, list.map((p) => p.id),
    store.state.default_provider, chat.connected]);
  if (select.dataset.sig === sig) {
    select.disabled = !list.length || !chat.connected;
    return;
  }
  select.dataset.sig = sig;
  if (!list.length) {
    select.innerHTML = `<option value="">No providers — refresh</option>`;
    select.value = "";
    select.disabled = true;
    return;
  }
  let options = "";
  if (!current || !list.some((p) => p.id === current)) {
    options += `<option value="">Session settings (manual)</option>`;
  }
  options += list.map((p) => `<option value="${escapeHtml(p.id)}" ${p.id === current ? "selected" : ""}>${escapeHtml(p.name)}${p.id === store.state.default_provider ? " (default)" : ""}</option>`).join("");
  select.innerHTML = options;
  select.value = current && list.some((p) => p.id === current) ? current : "";
  select.disabled = !chat.connected;
}

async function refreshProviderState() {
  const res = await api.providers();
  store.state.providers = res.providers || [];
  store.state.default_provider = res.default_provider || null;
  const composerSelect = els["composer-provider-select"];
  if (composerSelect) composerSelect.dataset.sig = "";
  renderComposerProvider();
  if (store.showHome) renderHome();
  if (store.activeHostId) refreshSessionsSafe();
  return res;
}

async function applyProviderToChat(providerId) {
  const chat = store.chat;
  if (!chat || !providerId) {
    renderComposerProvider();
    return;
  }
  const provider = providerById(providerId);
  const select = els["composer-provider-select"];
  if (select) select.disabled = true;
  try {
    const result = await api.applyProvider(chat.id, providerId);
    chat.provider_id = (result && result.provider_id) || providerId;
    if (result && result.state) chat.state = result.state;
    if (result && Array.isArray(result.providers)) store.state.providers = result.providers;
    store.state.default_provider = (result && result.default_provider) || providerId;
    const composerSelect = els["composer-provider-select"];
    if (composerSelect) composerSelect.dataset.sig = "";
    renderComposerProvider();
    toast(`Using provider ${provider ? provider.name : providerId} — now the default for new sessions`, "ok");
    renderHeader();
    renderDrawer();
    refreshSessionsSafe();
  } catch (err) {
    toast(err.message, "error");
  }
  if (select) select.dataset.sig = "";
  renderComposerProvider();
  renderComposer();
}

async function refreshProvidersWithButton(button) {
  button.disabled = true;
  button.classList.add("spinning");
  try {
    await refreshProviderState();
    toast("Providers refreshed", "ok");
  } catch (err) {
    toast(err.message, "error");
  } finally {
    button.disabled = false;
    button.classList.remove("spinning");
  }
}

// ---------------------------------------------------------------------------
// transcript
// ---------------------------------------------------------------------------

const CRESCENT_SVG = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z" fill="currentColor"/></svg>`;

const NOISY_INFO_PREFIXES = [
  "Saved usage to:",
  "LLM seems to have to an end of the task.",
  "Continuing with LLM calls until no more tool calls.",
  "Saved session to ",
  "LLM is trying to call ",
];

function isNoisyInfo(message) {
  return NOISY_INFO_PREFIXES.some((prefix) => String(message || "").startsWith(prefix));
}

function emptyLandingHtml() {
  return `<div class="empty-state">
    <div class="empty-mark">${CRESCENT_SVG}</div>
    <h1>SuperAgent</h1>
    <p>A quiet, fast desktop shell for mini-code. Start a session in a project folder and talk to your local or remote agent.</p>
    <div class="empty-actions"><button class="primary-btn" data-action="new-chat">New session</button></div>
  </div>`;
}

function chatEmptyHtml(chat) {
  const state = chat.state || {};
  const host = hostById(chat.host_id);
  const chips = [
    ["Explore this project", "Explore this project and explain how it is structured."],
    ["Find and fix a bug", "Look for a bug in this project and fix it with a test."],
    ["Write tests", "Find gaps in the test suite and add focused tests."],
  ];
  const hostLine = host ? hostLabel(chat.host_id) : chat.host_id;
  return `<div class="empty-state">
    <div class="empty-mark">${CRESCENT_SVG}</div>
    <h1>Ready when you are</h1>
    <p>Session started on <strong>${escapeHtml(hostLine)}</strong> in <code>${escapeHtml(chat.workdir || state.allowed_dir || "")}</code>.</p>
    <div class="empty-actions" style="flex-wrap:wrap;justify-content:center">
      ${chips.map(([label, prompt]) => `<button class="ghost-btn" data-suggest="${escapeHtml(prompt)}">${escapeHtml(label)}</button>`).join("")}
    </div>
    <p class="empty-hint">Type a message below. Use <code>/help</code> for mini-code slash commands.</p>
  </div>`;
}

function toolSummary(entry) {
  const params = entry.params || {};
  for (const key of ["command", "file_path", "path", "pattern", "query", "url", "task", "action", "name"]) {
    if (params[key] !== undefined && params[key] !== null && String(params[key]).trim()) {
      return collapse(params[key], 110);
    }
  }
  const keys = Object.keys(params);
  if (!keys.length) return "";
  return collapse(`${keys[0]}: ${params[keys[0]]}`, 110);
}

function renderToolCard(entry) {
  const callId = entry.call_id || entry.id;
  const status = entry.status || "done";
  const statusClass = status === "ok" ? "ok" : status;
  const statusLabel = {
    running: "running", ok: "done", done: "done", error: "failed", cancelled: "stopped",
  }[status] || status;
  const isOpen = store.openTools.has(callId) || status === "running";
  const badgeChar = {
    read_file: "R", write_file: "W", edit: "E", run_shell_command: "$",
    grep: "G", glob: "F", web_search: "S", read_website: "W",
    todo_write: "T", todo_update: "T", background: "B",
  }[entry.name] || "⚒";
  const params = entry.params || {};
  const paramLines = Object.keys(params).length
    ? renderToolParams(entry.name, params)
    : "";
  const resultText = entry.result == null ? "" : String(entry.result);
  const resultHtml = resultText
    ? `<div class="tool-section-label">Result</div><pre class="tool-pre">${escapeHtml(resultText)}</pre>`
    : "";
  const duration = entry.duration != null ? `<span class="tool-duration">${formatDuration(entry.duration)}</span>` : "";
  const body = (paramLines || resultHtml)
    ? `<div class="tool-body">${paramLines ? `<div class="tool-section-label">Parameters</div>${paramLines}` : ""}${resultHtml}</div>`
    : "";
  const spinner = status === "running" ? `<span class="spinner"></span>` : "";
  return `<div class="entry tool-card status-${escapeHtml(statusClass)} ${isOpen ? "open" : ""}" data-tool-call="${escapeHtml(callId)}">
    <button class="tool-head" type="button" data-tool-toggle="${escapeHtml(callId)}">
      <span class="tool-badge">${escapeHtml(badgeChar)}</span>
      <span class="tool-name">${escapeHtml(entry.name || "tool")}</span>
      <span class="tool-summary">${escapeHtml(toolSummary(entry))}</span>
      ${duration}
      <span class="tool-status ${escapeHtml(statusClass)}">${spinner}${escapeHtml(statusLabel)}</span>
      <span class="tool-chevron">›</span>
    </button>
    ${body}
  </div>`;
}

function renderToolParams(name, params) {
  const keys = Object.keys(params);
  if (name === "run_shell_command" && params.command) {
    const rest = { ...params };
    delete rest.command;
    let html = `<pre class="tool-pre">$ ${escapeHtml(params.command)}</pre>`;
    if (Object.keys(rest).length) html += `<pre class="tool-pre">${escapeHtml(JSON.stringify(rest, null, 2))}</pre>`;
    return html;
  }
  if ((name === "edit" || name === "write_file") && (params.old_string !== undefined || params.content !== undefined)) {
    const rest = { ...params };
    delete rest.old_string; delete rest.new_string; delete rest.content;
    let html = "";
    if (Object.keys(rest).length) html += `<pre class="tool-pre">${escapeHtml(JSON.stringify(rest, null, 2))}</pre>`;
    if (params.old_string !== undefined) {
      html += `<pre class="tool-pre diff-old">- ${escapeHtml(String(params.old_string).replace(/\n/g, "\n- "))}</pre>`;
      html += `<pre class="tool-pre diff-new">+ ${escapeHtml(String(params.new_string || "").replace(/\n/g, "\n+ "))}</pre>`;
    }
    if (params.content !== undefined) {
      const content = String(params.content);
      const clipped = content.length > 4000 ? content.slice(0, 4000) + "\n… (truncated in card)" : content;
      html += `<pre class="tool-pre">${escapeHtml(clipped)}</pre>`;
    }
    return html;
  }
  const text = JSON.stringify(params, null, 2);
  return `<pre class="tool-pre">${escapeHtml(text.length > 6000 ? text.slice(0, 6000) + "\n…" : text)}</pre>`;
}

function entryTimeHtml(entry) {
  const label = formatTimestamp(entry && entry.created_at);
  if (!label) return "";
  const raw = new Date(Number(entry.created_at) * 1000);
  const title = Number.isNaN(raw.getTime()) ? "" : raw.toLocaleString();
  return `<time class="entry-time" datetime="${Number.isNaN(raw.getTime()) ? "" : raw.toISOString()}" title="${escapeHtml(title)}">${escapeHtml(label)}</time>`;
}

function chatDisplayMode(chat) {
  const state = (chat && chat.state) || {};
  if (["normal", "verbose", "collapsed"].includes(state.display_mode)) return state.display_mode;
  return state.verbose ? "verbose" : "normal";
}

function renderEntry(entry, displayMode = "normal") {
  if (!entry) return "";
  const collapsed = displayMode === "collapsed";
  if (entry.type === "message") {
    const reasoning = entry.reasoning && !collapsed
      ? `<details class="reasoning-details"><summary>Reasoning</summary><div class="reasoning-body">${escapeHtml(entry.reasoning)}</div></details>`
      : "";
    const when = entryTimeHtml(entry);
    if (entry.role === "user") {
      return `<div class="entry entry-message user">
        <div class="role-label"><span class="role-name">You</span>${when}</div>
        <div class="message-body md">${renderMarkdown(entry.content || "")}</div>
      </div>`;
    }
    const badge = entry.interrupted ? `<span class="entry-interrupted-badge">stopped</span>` : "";
    return `<div class="entry entry-message assistant">
      <div class="role-label"><span class="role-name"><span class="dot">●</span> Assistant ${badge}</span>${when}</div>
      ${reasoning}
      <div class="message-body md">${renderMarkdown(entry.content || "")}</div>
    </div>`;
  }
  if (entry.type === "tool") return collapsed ? "" : renderToolCard(entry);
  if (entry.type === "notice") {
    if (collapsed && !["warn", "error"].includes(entry.level || "info")) return "";
    const icon = { warn: "!", error: "✕", ok: "✓", info: "•" }[entry.level] || "•";
    return `<div class="entry entry-notice ${escapeHtml(entry.level || "info")}">
      <span class="notice-icon">${icon}</span><span class="notice-text">${escapeHtml(entry.message || "")}</span>
    </div>`;
  }
  if (entry.type === "panel") {
    if (collapsed) return "";
    const lines = (entry.lines || []).join("\n");
    return `<div class="entry entry-panel">
      ${entry.title ? `<div class="panel-title">${escapeHtml(entry.title)}</div>` : ""}
      <pre class="panel-lines">${escapeHtml(lines)}</pre>
    </div>`;
  }
  return "";
}

function updateJumpLatest() {
  const btn = els["jump-latest"];
  if (!btn) return;
  const show = !!store.chat && !store.showHome && !store.stickBottom && store.hasNewBelow;
  btn.classList.toggle("hidden", !show);
  btn.inert = !show;
  btn.classList.toggle("streaming", show && !!(store.chat && store.chat.busy));
}

// --- transcript scroll policy ----------------------------------------------
// "Pinned" means the viewport sits at the live edge, so new output should
// follow automatically. The moment the reader scrolls away we stop moving the
// viewport for them and surface the jump button instead. Everything below
// decides pinning from the *distance to the bottom*, never from comparing
// scrollTop against a remembered value: the content height changes under the
// reader on every streamed token, which makes those comparisons drift.

const STICK_SLACK_PX = 24;

function transcriptDistanceFromBottom(t) {
  if (!t) return 0;
  return Math.max(0, t.scrollHeight - t.scrollTop - t.clientHeight);
}

function transcriptCanScroll(t) {
  return !!t && (t.scrollHeight - t.clientHeight) > STICK_SLACK_PX;
}

function transcriptIsPinned(t) {
  if (!t) return true;
  return transcriptDistanceFromBottom(t) <= STICK_SLACK_PX;
}

function pinTranscriptToBottom(t = els["transcript"]) {
  store.stickBottom = true;
  store.hasNewBelow = false;
  if (t) {
    t.scrollTop = t.scrollHeight;
    store.transcriptScrollTop = t.scrollTop;
  }
  updateJumpLatest();
}

function unpinTranscript() {
  if (!store.stickBottom) return;
  store.stickBottom = false;
  updateJumpLatest();
}

function renderTranscript({ forceScroll = false, newContent = false } = {}) {
  const t = els["transcript"];
  const wasStick = forceScroll || store.stickBottom;
  if (forceScroll) store.stickBottom = true;
  const oldTop = t.scrollTop;
  const chat = store.chat;
  if (!chat) {
    t.innerHTML = emptyLandingHtml();
    store.stickBottom = true;
    store.hasNewBelow = false;
    store.transcriptScrollTop = 0;
    updateJumpLatest();
    return;
  }
  const entries = chat.transcript || [];
  const displayMode = chatDisplayMode(chat);
  if (!entries.length) {
    t.innerHTML = chatEmptyHtml(chat);
  } else {
    t.innerHTML = entries.map((entry) => renderEntry(entry, displayMode)).join("");
  }
  updateStreamingDom();
  if (wasStick) {
    pinTranscriptToBottom(t);
  } else {
    // The reader is somewhere above the live edge: leave the viewport exactly
    // where they left it (clamped in case entries shrank or were removed) and
    // just advertise that more arrived below.
    const maxTop = Math.max(0, t.scrollHeight - t.clientHeight);
    t.scrollTop = Math.min(oldTop, maxTop);
    store.transcriptScrollTop = t.scrollTop;
    if (newContent) store.hasNewBelow = true;
  }
  updateJumpLatest();
}

function collapsedWorkingText(chat) {
  if (!chat || !chat.busy) return "";
  const status = chat.status || {};
  const tools = (chat.transcript || []).filter((entry) => entry.type === "tool");
  const lastTool = tools.length ? tools[tools.length - 1] : null;
  if (status.active && status.kind === "tool_call") {
    const name = (lastTool && lastTool.name) || status.tool || "tool";
    const summary = lastTool ? toolSummary(lastTool) : "";
    return `⚒ ${name}${summary ? ` · ${summary}` : ""}`;
  }
  if (status.active) {
    const label = status.message || "Working";
    return `${label}${status.tool ? `: ${status.tool}` : ""}…`;
  }
  if (lastTool && lastTool.status === "running") {
    const summary = toolSummary(lastTool);
    return `⚒ ${lastTool.name || "tool"}${summary ? ` · ${summary}` : ""}`;
  }
  return "Working…";
}

function renderWorkingsLine() {
  const line = els["workings-line"];
  if (!line) return;
  const chat = store.chat;
  if (!chat || store.showHome || chatDisplayMode(chat) !== "collapsed") {
    line.classList.add("hidden");
    line.textContent = "";
    return;
  }
  const streamingText = (chat.streaming && (chat.streaming.content || chat.streaming.reasoning)) || "";
  const text = streamingText ? "" : collapsedWorkingText(chat);
  if (!text) {
    line.classList.add("hidden");
    line.textContent = "";
    return;
  }
  line.textContent = text;
  line.classList.remove("hidden");
}

function updateStreamingDom() {
  const t = els["transcript"];
  const chat = store.chat;
  if (!t || !chat) { renderWorkingsLine(); updateJumpLatest(); return; }
  const content = (chat.streaming && chat.streaming.content) || "";
  const reasoning = (chat.streaming && chat.streaming.reasoning) || "";
  const status = chat.status || {};
  const toolRunning = status.active && status.kind === "tool_call";
  const thinking = status.active && !toolRunning && !content && !reasoning;
  let node = document.getElementById("streaming-entry");
  const hasContent = !!(content || reasoning);
  if (!hasContent && !thinking) {
    if (node) node.remove();
    renderWorkingsLine();
    updateJumpLatest();
    return;
  }
  if (!node) {
    node = document.createElement("div");
    node.id = "streaming-entry";
    node.className = "entry entry-message assistant streaming-block";
    node.innerHTML = `<div class="role-label"><span class="dot">●</span> Assistant</div>
      <details class="reasoning-details hidden" open><summary>Thinking…</summary><div class="reasoning-body"></div></details>
      <div class="streaming-text md"></div>
      <div class="streaming-activity"><span class="spinner"></span><span class="activity-text"></span></div>`;
    t.appendChild(node);
  } else if (t.lastElementChild !== node) {
    t.appendChild(node);
  }
  const details = node.querySelector(".reasoning-details");
  const reasoningBody = node.querySelector(".reasoning-body");
  const textNode = node.querySelector(".streaming-text");
  const activity = node.querySelector(".streaming-activity");
  const activityText = node.querySelector(".activity-text");
  if (reasoning) {
    details.classList.remove("hidden");
    reasoningBody.textContent = reasoning;
  } else {
    details.classList.add("hidden");
  }
  textNode.innerHTML = content ? renderMarkdown(content) : "";
  if (thinking) {
    activity.classList.remove("hidden");
    const st = chat.status || {};
    activityText.textContent = `${st.message || "Thinking"}${st.tool ? `: ${st.tool}` : ""}…`;
  } else if (!content && chat.busy && !toolRunning) {
    activity.classList.remove("hidden");
    activityText.textContent = "Working…";
  } else {
    activity.classList.add("hidden");
  }
  // Only follow the stream while the reader is pinned to the live edge. Once
  // they scroll away the viewport is theirs until they come back.
  if (store.stickBottom) {
    t.scrollTop = t.scrollHeight;
    store.transcriptScrollTop = t.scrollTop;
  } else {
    store.hasNewBelow = true;
  }
  renderWorkingsLine();
  updateJumpLatest();
}

// ---------------------------------------------------------------------------
// pending requests (permission / choice / input)
// ---------------------------------------------------------------------------

function renderPending() {
  const host = els["pending-host"];
  const chat = store.chat;
  const pending = (chat && chat.pending) || [];
  if (!pending.length) {
    host.classList.add("hidden");
    host.innerHTML = "";
    return;
  }
  const req = pending[0];
  host.classList.remove("hidden");
  if (req.kind === "permission") {
    const params = req.params && Object.keys(req.params).length ? req.params : null;
    const detail = req.shell_cmd
      ? `$ ${req.shell_cmd}`
      : (params ? JSON.stringify(params, null, 2) : (req.params_text || "{}"));
    const risk = req.tier === "ask" && req.reason
      ? `<div class="risk">Risky command — ${escapeHtml(req.reason)}</div>` : "";
    host.innerHTML = `<div class="pending-card" data-request="${escapeHtml(req.id)}">
      <div class="pending-title"><span class="pending-tag">Permission</span> Run <code>${escapeHtml(req.name || "tool")}</code>?</div>
      ${risk}
      <pre>${escapeHtml(detail)}</pre>
      <div class="pending-actions">
        <span class="spacer"></span>
        <button class="ghost-btn" data-respond="deny">Deny</button>
        <button class="ghost-btn" data-respond="always" title="Allow this tool for the rest of this session without prompting again">Always allow ${escapeHtml(req.name || "tool")} this session</button>
        <button class="primary-btn" data-respond="allow">Allow</button>
      </div>
    </div>`;
  } else if (req.kind === "choice") {
    const options = req.options || [];
    host.innerHTML = `<div class="pending-card" data-request="${escapeHtml(req.id)}">
      <div class="pending-title"><span class="pending-tag">Choice</span> ${escapeHtml(req.title || "Choose an option")}</div>
      <select class="input" data-choice-select>
        ${options.map((opt, i) => `<option value="${i + 1}" ${Number(req.default) === i + 1 ? "selected" : ""}>${escapeHtml(opt)}</option>`).join("")}
      </select>
      <div class="pending-actions">
        <span class="spacer"></span>
        ${req.allow_exit ? `<button class="ghost-btn" data-respond="exit">Back</button>` : ""}
        <button class="primary-btn" data-respond="choice">Choose</button>
      </div>
    </div>`;
  } else {
    host.innerHTML = `<div class="pending-card" data-request="${escapeHtml(req.id)}">
      <div class="pending-title"><span class="pending-tag">Input</span> ${escapeHtml(collapse(req.prompt || "Input needed", 120))}</div>
      <input type="${req.secret ? "password" : "text"}" data-input-field placeholder="${escapeHtml(req.prompt || "")}" autocomplete="off">
      <div class="pending-actions">
        <span class="spacer"></span>
        <button class="ghost-btn" data-respond="cancel">Cancel</button>
        <button class="primary-btn" data-respond="input">Submit</button>
      </div>
    </div>`;
  }
}

async function respondPending(action, card) {
  const chat = store.chat;
  if (!chat) return;
  const requestId = card.dataset.request;
  const req = (chat.pending || []).find((p) => p.id === requestId);
  if (!req) return;
  let value = null;
  let alwaysTool = "";
  if (req.kind === "permission") {
    value = action === "allow" ? true : (action === "always" ? "always" : false);
    if (action === "always") alwaysTool = req.name || "tool";
  } else if (req.kind === "choice") {
    if (action === "exit") value = null;
    else {
      const select = $("[data-choice-select]", card);
      value = Number(select.value);
    }
  } else if (req.kind === "input") {
    if (action === "cancel") value = null;
    else value = $("[data-input-field]", card).value;
  }
  $$("button", card).forEach((b) => { b.disabled = true; });
  try {
    await api.respond(chat.id, requestId, value);
    chat.pending = chat.pending.filter((p) => p.id !== requestId);
    if (alwaysTool) {
      // mini-code records "always" as a session-scoped, per-tool approval:
      // only this tool is auto-allowed for the rest of the session.
      toast(`Always allowing ${alwaysTool} for this session`, "ok");
    }
    renderPending();
    renderComposer();
  } catch (err) {
    toast(err.message, "error");
    renderPending();
  }
}

// ---------------------------------------------------------------------------
// drawer
// ---------------------------------------------------------------------------

function renderDrawer() {
  const drawer = els["drawer"];
  drawer.classList.toggle("hidden", !store.drawerOpen);
  if (!store.drawerOpen) return;
  const chat = store.chat;
  const body = els["drawer-body"];
  if (!chat) {
    body.innerHTML = `<div class="empty-drawer">No active session.</div>`;
    return;
  }
  const state = chat.state || {};
  for (const tab of $$("#drawer-tabs .tab")) {
    tab.classList.toggle("active", tab.dataset.tab === store.drawerTab);
  }
  if (store.drawerTab === "overview") body.innerHTML = renderDrawerOverview(chat, state);
  else if (store.drawerTab === "plan") body.innerHTML = renderDrawerPlan(state);
  else if (store.drawerTab === "todos") body.innerHTML = renderDrawerTodos(state);
  else if (store.drawerTab === "skills") body.innerHTML = renderDrawerSkills(chat, state);
  else body.innerHTML = renderDrawerTasks(chat, state);
}

const CONTEXT_BREAKDOWN_LABELS = {
  "system prompt": "System prompt",
  "skill.md files": "skill.md files",
  "user messages": "User prompts",
  "assistant messages": "Assistant messages",
  "tool calls": "Tool call arguments",
  "reasoning": "Reasoning",
  "request overhead": "Request overhead",
  "other messages": "Other messages",
};

function contextBreakdownLabel(key) {
  if (key.startsWith("tool output: ")) return `Tool output · ${key.slice("tool output: ".length)}`;
  return CONTEXT_BREAKDOWN_LABELS[key] || key;
}

function estimateTranscriptBreakdown(chat, ctx) {
  const tokens = (text) => text ? Math.ceil(String(text).length / 4) : 0;
  const totals = {};
  const add = (key, value) => {
    if (!key || value <= 0) return;
    totals[key] = (totals[key] || 0) + value;
  };
  for (const entry of (chat && chat.transcript) || []) {
    if (!entry) continue;
    if (entry.type === "message") {
      if (entry.role === "user") add("user messages", tokens(entry.content) + 4);
      else if (entry.role === "assistant") {
        add("assistant messages", tokens(entry.content) + 4);
        add("reasoning", tokens(entry.reasoning));
      }
    } else if (entry.type === "tool") {
      let params = "";
      try { params = JSON.stringify(entry.params || {}); }
      catch { params = String(entry.params || ""); }
      add("tool calls", tokens(params));
      add(`tool output: ${entry.name || "tool"}`, tokens(entry.result));
    }
  }
  const known = Object.values(totals).reduce((sum, value) => sum + value, 0);
  const projected = Number((ctx && ctx.projected_tokens) || 0);
  if (projected > known) {
    add("request overhead", projected - known);
  }
  return totals;
}

function renderContextBreakdown(ctx, chat) {
  const nativeBreakdown = ctx && ctx.breakdown && typeof ctx.breakdown === "object" ? ctx.breakdown : null;
  const estimated = !nativeBreakdown;
  const breakdown = nativeBreakdown || estimateTranscriptBreakdown(chat, ctx);
  const entries = Object.entries(breakdown).filter(([, value]) => Number(value) > 0);
  if (!entries.length) return `<div class="ctx-breakdown-empty">No transcript content in the context yet.</div>`;
  const sum = entries.reduce((total, [, value]) => total + (Number(value) || 0), 0);
  const total = Number(ctx.estimated_tokens || ctx.projected_tokens || sum) || sum;
  const windowSize = Number(ctx.window || 0);
  const renderRow = ([key, value]) => {
    const tokens = Number(value) || 0;
    const usedPct = total ? (tokens / total) * 100 : 0;
    const windowPct = windowSize ? (tokens / windowSize) * 100 : 0;
    const width = Math.min(100, Math.max(usedPct > 0 ? 1.5 : 0, windowPct));
    const label = contextBreakdownLabel(key);
    const tip = `${label}: ${formatNumber(tokens)} tokens (${usedPct.toFixed(1)}% of used, ${windowPct.toFixed(1)}% of window)`;
    return `<div class="ctx-breakdown-row" title="${escapeHtml(tip)}">
      <div class="ctx-breakdown-label">${escapeHtml(label)}</div>
      <div class="ctx-breakdown-bar"><div style="width:${width}%"></div></div>
      <div class="ctx-breakdown-value">${formatNumber(tokens)}<span>${usedPct.toFixed(1)}%</span></div>
    </div>`;
  };
  const fixed = entries.filter(([key]) => !key.startsWith("tool output: "));
  const tools = entries
    .filter(([key]) => key.startsWith("tool output: "))
    .sort((a, b) => Number(b[1]) - Number(a[1]));
  return `<div class="ctx-breakdown">
    <div class="ctx-breakdown-head"><span>Category</span><span>Tokens · % used</span></div>
    ${fixed.map(renderRow).join("")}
    ${tools.length ? `<div class="ctx-breakdown-subtitle">Tool output by tool</div>${tools.map(renderRow).join("")}` : ""}
    ${estimated ? `<div class="ctx-breakdown-empty">Estimated locally from this session's transcript.</div>` : ""}
  </div>`;
}

function renderDrawerOverview(chat, state) {
  const usage = state.usage || {};
  const ctx = state.context || {};
  const frac = typeof ctx.fraction === "number" ? Math.min(1, Math.max(0, ctx.fraction)) : null;
  const host = hostById(chat.host_id);
  const flags = [];
  if (state.shell_enabled) flags.push("shell");
  if (state.full_file_access) flags.push("full file access");
  if (state.auto_mode) flags.push("auto");
  if (state.plan_mode) flags.push(`plan:${state.plan_strategy || ""}`);
  if (state.subagents_enabled) flags.push("subagents");
  if (state.background_enabled) flags.push("background");
  if (state.dynamic_todo_tracking) flags.push("todos");
  if (state.skills_enabled) {
    const count = Array.isArray(state.skills) ? state.skills.length : 0;
    flags.push(count ? `skills:${count}` : "skills");
  }
  if (state.scratchpad) flags.push("scratchpad");
  let ctxHtml = `<div class="empty-drawer">Context usage unavailable</div>`;
  if (frac !== null) {
    const pct = frac * 100;
    const limitFrac = ctx.limit && ctx.window ? ctx.limit / ctx.window : 0.85;
    const cls = frac >= limitFrac ? "danger" : (frac >= limitFrac * 0.8 ? "warn" : "");
    ctxHtml = `<div class="ctx-bar-wrap"><div class="ctx-bar ${cls}"><div style="width:${pct > 0 ? Math.max(pct, 1.5) : 0}%"></div></div>
      <div class="ctx-caption">${formatNumber(ctx.projected_tokens)} / ${formatNumber(ctx.window)} tokens (${percentLabel(frac)})</div></div>
      <div class="usage-row"><span class="label">Compaction limit</span><span>${formatNumber(ctx.limit)} tokens</span></div>
      <div class="usage-row"><span class="label">Compaction strategy</span><span>${escapeHtml(state.compaction_strategy || "—")}</span></div>`;
  }
  const logs = (chat.logs || [])
    .filter((log) => !(log.level === "info" && isNoisyInfo(log.message)))
    .slice(-8).reverse();
  const logsHtml = logs.length
    ? `<div class="dcard"><div class="dcard-title">Recent activity</div>${logs.map((log) =>
        `<div class="task-meta" style="color:${log.level === "error" ? "var(--danger)" : (log.level === "warn" ? "var(--warn)" : "var(--muted)")}">${escapeHtml(collapse(log.message, 160))}</div>`).join("")}</div>`
    : "";
  return `
    <div class="dcard">
      <div class="dcard-title">Session</div>
      <div class="kv">
        <span class="k">Host</span><span class="v">${escapeHtml(host ? host.name : chat.host_id)}</span>
        ${(() => { const p = chat.provider_id ? providerById(chat.provider_id) : null;
          return p ? `<span class="k">Provider</span><span class="v">${escapeHtml(p.name)}</span>` : ""; })()}
        <span class="k">Session ID</span><span class="v mono">${escapeHtml(chat.mini_session_id || "pending…")}</span>
        <span class="k">Workdir</span><span class="v mono">${escapeHtml(chat.workdir || "—")}</span>
        <span class="k">Model</span><span class="v mono">${escapeHtml(state.model || "—")}</span>
        <span class="k">Server</span><span class="v mono">${escapeHtml(state.server_url || "—")}</span>
        <span class="k">Permissions</span><span class="v">${escapeHtml(state.permissions || "—")}</span>
        <span class="k">Features</span><span class="v">${escapeHtml(flags.length ? flags.join(", ") : "defaults")}</span>
      </div>
    </div>
    <div class="dcard">
      <div class="dcard-title">Tokens</div>
      <div class="usage-row"><span class="label">Input</span><span>${formatNumber(usage.prompt_tokens)}</span></div>
      <div class="usage-row"><span class="label">Output</span><span>${formatNumber(usage.completion_tokens)}</span></div>
      <div class="usage-row"><span class="label">Total</span><span>${formatNumber(usage.total_tokens)}</span></div>
      <div class="usage-row"><span class="label">LLM calls</span><span>${formatNumber(usage.llm_calls)}</span></div>
      <div class="usage-row"><span class="label">Tool calls</span><span>${formatNumber(usage.tool_calls)}</span></div>
    </div>
    <div class="dcard">
      <div class="dcard-title">Context window</div>
      ${ctxHtml}
    </div>
    <div class="dcard">
      <div class="dcard-title">Context breakdown</div>
      ${renderContextBreakdown(ctx, chat)}
    </div>
    ${logsHtml}`;
}

function renderDrawerPlan(state) {
  const goal = state.goal || "";
  const plan = state.plan || "";
  if (!state.plan_mode && !goal && !plan) {
    return `<div class="empty-drawer">Plan mode is off for this session.<br>Enable <code>--plan</code> when starting a session, or turn it on in Session settings.</div>`;
  }
  let html = "";
  if (goal) {
    html += `<div class="dcard"><div class="dcard-title">Current goal</div><div class="goal-box">${escapeHtml(goal.replace(/^# Current Goal\s*/i, "").trim())}</div></div>`;
  }
  if (plan) {
    html += `<div class="dcard"><div class="dcard-title">Plan</div><div class="plan-content md">${renderMarkdown(plan)}</div></div>`;
  }
  if (!html) html = `<div class="empty-drawer">No plan recorded yet. Send a prompt and mini-code will draft one.</div>`;
  return html;
}

function renderDrawerTodos(state) {
  const items = state.todos || [];
  if (!items.length) {
    const hint = state.dynamic_todo_tracking
      ? "The agent hasn’t created a todo list yet."
      : "Dynamic todo tracking is off for this session. Enable it when starting a session or in Session settings.";
    return `<div class="empty-drawer">${escapeHtml(hint)}</div>`;
  }
  const completed = items.filter((i) => i.status === "completed").length;
  return `<div class="dcard"><div class="dcard-title">${completed} of ${items.length} done</div>
    ${items.map((item) => {
      const check = item.status === "completed" ? "✓" : (item.status === "in_progress" ? "~" : "");
      const label = item.status === "in_progress" ? "in progress" : item.status;
      return `<div class="todo-item ${escapeHtml(item.status)}">
        <span class="todo-check">${check}</span>
        <span class="todo-text">${escapeHtml(item.content)}</span>
        <span class="todo-status-label">${escapeHtml(label)}</span>
      </div>`;
    }).join("")}
  </div>`;
}

function renderDrawerSkills(chat, state) {
  if (!state.skills_enabled) {
    return `<div class="empty-drawer">Skills are off for this session. Enable <strong>Skills</strong> in <strong>New session</strong> or <strong>Session settings</strong> so the agent can build and use <code>.mini</code> skills.</div>`;
  }
  const skills = Array.isArray(state.skills) ? state.skills : [];
  if (!skills.length) {
    return `<div class="empty-drawer">No skills available yet. Ask the agent to create one; skills live in <code>.mini</code> inside the working directory.</div>`;
  }
  return `<div class="dcard">
    <div class="dcard-title">${skills.length} available skill${skills.length === 1 ? "" : "s"}</div>
    ${skills.map((item) => `<div class="skill-item">
      <div class="skill-head">
        <span class="skill-name">${escapeHtml(item.name || "skill")}</span>
        ${item.title && item.title !== item.name ? `<span class="skill-title">${escapeHtml(item.title)}</span>` : ""}
      </div>
      ${item.description ? `<div class="skill-desc">${escapeHtml(item.description)}</div>` : ""}
      ${(item.scripts || []).length ? `<div class="skill-scripts">Scripts: ${escapeHtml(item.scripts.join(", "))}</div>` : ""}
    </div>`).join("")}
  </div>`;
}

function renderDrawerTasks(chat, state) {
  const tasks = state.background_tasks || [];
  if (!tasks.length) {
    const hint = state.background_enabled
      ? "No background tasks are running or recorded."
      : "Background tasks are off for this session. Enable them in Session settings.";
    return `<div class="empty-drawer">${escapeHtml(hint)}</div>`;
  }
  return tasks.map((task) => {
    const status = task.status || "unknown";
    const pillClass = status === "completed" || status === "done" ? "ok" : (status === "failed" || status === "error" ? "error" : "");
    const details = [];
    if (task.age_seconds != null) details.push(`${formatDuration(task.age_seconds)} elapsed`);
    if (task.exit_code != null) details.push(`exit ${task.exit_code}`);
    if (task.result) details.push(task.result);
    if (task.error) details.push(task.error);
    if (task.log_path) details.push(task.log_path);
    return `<div class="task-item">
      <div class="task-head">
        <span class="task-id">${escapeHtml(task.id || "")}</span>
        <span class="task-label" title="${escapeHtml(task.label || "")}">${escapeHtml(task.label || task.kind || "task")}</span>
        <span class="task-pill ${pillClass}">${escapeHtml(status)}</span>
      </div>
      ${details.length ? `<div class="task-meta">${escapeHtml(details.join("\n"))}</div>` : ""}
    </div>`;
  }).join("");
}

async function refreshStateSilent() {
  const chat = store.chat;
  if (!chat || !chat.connected) return;
  try {
    const data = await api.refresh(chat.id);
    if (store.chat && store.chat.id === chat.id && data.state) {
      store.chat.state = data.state;
      renderHeader();
      renderDrawer();
    }
  } catch { /* ignore polling errors */ }
}

function updateRefreshTimer() {
  if (store.refreshTimer) { clearInterval(store.refreshTimer); store.refreshTimer = null; }
  if (store.drawerOpen && store.chat) {
    store.refreshTimer = setInterval(refreshStateSilent, 2500);
  }
}

// ---------------------------------------------------------------------------
// modal plumbing
// ---------------------------------------------------------------------------

function openModal(html, { wide = false } = {}) {
  els["modal"].className = `modal ${wide ? "wide" : ""}`;
  els["modal"].innerHTML = html;
  els["modal-backdrop"].classList.remove("hidden");
}

function closeModal() {
  els["modal-backdrop"].classList.add("hidden");
  els["modal"].innerHTML = "";
  store.modal = null;
  store.modalState = null;
}

function modalHead(title, subtitle) {
  return `<div class="modal-head">
    <div><h2>${escapeHtml(title)}</h2>${subtitle ? `<p>${escapeHtml(subtitle)}</p>` : ""}</div>
    <button class="icon-btn" data-modal-close title="Close" aria-label="Close">✕</button>
  </div>`;
}

// ---------------------------------------------------------------------------
// new chat modal
// ---------------------------------------------------------------------------

function providerSummary(provider) {
  if (!provider) return "";
  const parts = [provider.model || "server default model", provider.base_url || ""].filter(Boolean);
  return collapse(parts.join(" · "), 64);
}

function openNewChatModal(prefill = {}) {
  const host = activeHost();
  if (!host) { toast("No hosts configured", "error"); return; }
  const lastOptions = (() => {
    try { return JSON.parse(localStorage.getItem("sa.options") || "{}"); }
    catch { return {}; }
  })();
  const options = {
    auto_mode: true,
    enable_shell: true,
    skills: true,
    ...lastOptions,
    ...(prefill.options || {}),
  };
  delete options.extra_args;
  const providerList = providers();
  const defaultProviderId = providerById(store.state.default_provider)
    ? store.state.default_provider : "";
  const initialProviderId = prefill.provider_id !== undefined
    ? (prefill.provider_id || "") : defaultProviderId;
  const initialProvider = providerById(initialProviderId);
  const customModel = options.model || "";
  const customUrl = options.url || "";
  const initialModel = initialProvider ? (initialProvider.model || "") : customModel;
  const initialUrl = initialProvider ? (initialProvider.base_url || "") : customUrl;
  const initialApiKey = "";
  const initialProviderHelp = initialProvider
    ? `Model and server URL come from ${initialProvider.name}${initialProvider.has_api_key ? "; its saved API key will be used unless overridden" : ""}.`
    : (providerList.length
      ? "Uses this session's mini-code settings unless overridden below."
      : "No global providers configured yet — add one from Providers in the sidebar.");
  const recent = store.state.recent_workdirs || [];
  const workdir = prefill.workdir || (host.kind === "local"
    ? (recent[0] || host.workdir || "")
    : (host.workdir || "~"));
  const toggleDefs = [
    ["enable_shell", "Shell execution", "run shell commands"],
    ["full_file_access", "Full File Access Mode", "allow paths outside the workdir"],
    ["auto_mode", "Auto mode", "continue through tool steps"],
    ["plan", "Plan mode", "goal + plan tracking"],
    ["ask_permission", "Ask permission", "confirm every tool call"],
    ["dynamic_todo_tracking", "Todo tracking", "structured todo list"],
    ["skills", "Skills", "build and run .mini skills"],
    ["enable_subagents", "Sub-agents", "delegate to nested agents"],
    ["background", "Background tasks", "long-running shells / subagents"],
    ["scratchpad", "Scratchpad", "notes file under .mini"],
  ];
  openModal(`${modalHead("New session", "Start a mini-code conversation on a host.")}
    <div class="modal-section">
      <div class="row2">
        <div>
          <label class="field-label" for="nc-host">Host</label>
          <select id="nc-host" class="input">${hosts().map((h) =>
            `<option value="${escapeHtml(h.id)}" ${h.id === host.id ? "selected" : ""}>${escapeHtml(h.name)} — ${h.kind === "ssh" ? escapeHtml(h.ssh_target) : "Local"}</option>`).join("")}</select>
        </div>
        <div>
          <label class="field-label" for="nc-provider">Model provider</label>
          <div class="select-refresh-row">
            <select id="nc-provider" class="input">
              <option value="">mini-code settings / custom</option>
              ${providerList.map((p) => `<option value="${escapeHtml(p.id)}" ${p.id === initialProviderId ? "selected" : ""}>${escapeHtml(p.name)}${p.id === store.state.default_provider ? " (default)" : ""} — ${escapeHtml(providerSummary(p))}</option>`).join("")}
            </select>
            <button type="button" class="icon-btn refresh-btn" id="nc-refresh-providers" title="Refresh providers" aria-label="Refresh providers">↻</button>
          </div>
        </div>
      </div>
      <div class="help" id="nc-provider-help" style="margin-top:6px">${escapeHtml(initialProviderHelp)}</div>
    </div>
    <div class="modal-section">
      <label for="nc-workdir">Working directory</label>
      <input id="nc-workdir" class="input mono" list="nc-workdirs" value="${escapeHtml(workdir)}" placeholder="${host.kind === "ssh" ? "/home/you/project" : "/path/to/project"}">
      <datalist id="nc-workdirs">${recent.map((dir) => `<option value="${escapeHtml(dir)}"></option>`).join("")}</datalist>
      <div class="help">mini-code’s working directory and default sandbox root.${host.kind === "ssh" ? " Use a path on the remote machine." : ""} Enable Full File Access Mode to work outside it.</div>
    </div>
    <div class="modal-section">
      <span class="field-label">Session options</span>
      <div class="toggle-grid">
        ${toggleDefs.map(([key, label, hint]) => `<label class="toggle"><input type="checkbox" data-opt="${key}" ${options[key] ? "checked" : ""}><span>${escapeHtml(label)}<small>${escapeHtml(hint)}</small></span></label>`).join("")}
      </div>
    </div>
    <details class="modal-section">
      <summary style="cursor:pointer;color:var(--muted);font-size:12.5px">Model & connection overrides (optional)</summary>
      <div class="row2" style="margin-top:10px">
        <div><label class="field-label" for="nc-model">Model</label><input id="nc-model" class="input" value="${escapeHtml(initialModel)}" placeholder="use session settings"></div>
        <div><label class="field-label" for="nc-url">Server URL</label><input id="nc-url" class="input" value="${escapeHtml(initialUrl)}" placeholder="use session settings"></div>
      </div>
      <div style="margin-top:9px"><label class="field-label" for="nc-apikey">API key</label><input id="nc-apikey" class="input" type="password" value="${escapeHtml(initialApiKey)}" placeholder="${initialProvider && initialProvider.has_api_key ? "saved in provider — leave blank to use" : "leave blank to use stored key"}" autocomplete="off"></div>
    </details>
    <div id="nc-error" class="form-error hidden"></div>
    <div class="modal-actions">
      <button class="ghost-btn" data-modal-close>Cancel</button>
      <button class="primary-btn" id="nc-create">Start session</button>
    </div>`);
  const syncProviderFields = () => {
    const provider = providerById($("#nc-provider").value);
    const modelInput = $("#nc-model");
    const urlInput = $("#nc-url");
    const keyInput = $("#nc-apikey");
    const help = $("#nc-provider-help");
    if (provider) {
      modelInput.value = provider.model || "";
      urlInput.value = provider.base_url || "";
      keyInput.value = "";
      keyInput.placeholder = provider.has_api_key
        ? "saved in provider — leave blank to use"
        : "no key saved in provider";
      help.textContent = `Model and server URL come from ${provider.name}${provider.has_api_key ? "; its saved API key will be used unless overridden" : ""}.`;
    } else {
      modelInput.value = customModel;
      urlInput.value = customUrl;
      keyInput.value = "";
      keyInput.placeholder = "leave blank to use stored key";
      help.textContent = providers().length
        ? "Uses this session's mini-code settings unless overridden below."
        : "No global providers configured yet — add one from Providers in the sidebar.";
    }
  };
  $("#nc-provider").addEventListener("change", syncProviderFields);
  $("#nc-host").addEventListener("change", () => {
    const chosen = hostById($("#nc-host").value);
    const ssh = !!(chosen && chosen.kind === "ssh");
    const workdirInput = $("#nc-workdir");
    workdirInput.placeholder = ssh ? "/home/you/project" : "/path/to/project";
    const help = workdirInput.parentElement.querySelector(".help");
    if (help) help.textContent = "mini-code’s working directory and default sandbox root." + (ssh ? " Use a path on the remote machine." : "") + " Enable Full File Access Mode to work outside it.";
    if (ssh && chosen.workdir && !workdirInput.value.trim()) workdirInput.value = chosen.workdir;
  });
  $("#nc-refresh-providers").addEventListener("click", async () => {
    const btn = $("#nc-refresh-providers");
    const select = $("#nc-provider");
    const previous = select.value;
    btn.disabled = true;
    btn.classList.add("spinning");
    try {
      const res = await api.providers();
      store.state.providers = res.providers || [];
      store.state.default_provider = res.default_provider || null;
      const available = providers();
      const preferred = providerById(store.state.default_provider)
        ? store.state.default_provider : "";
      const selected = available.some((p) => p.id === previous)
        ? previous
        : (available.some((p) => p.id === preferred) ? preferred : "");
      select.innerHTML = `<option value="">mini-code settings / custom</option>` +
        available.map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}${p.id === store.state.default_provider ? " (default)" : ""} — ${escapeHtml(providerSummary(p))}</option>`).join("");
      select.value = selected;
      syncProviderFields();
      toast("Providers refreshed", "ok");
    } catch (err) {
      toast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.classList.remove("spinning");
    }
  });
  const submit = async () => {
    const btn = $("#nc-create");
    const errBox = $("#nc-error");
    errBox.classList.add("hidden");
    btn.disabled = true; btn.textContent = "Starting…";
    const chosenHost = $("#nc-host").value;
    const providerId = $("#nc-provider").value || null;
    const opts = {};
    for (const [key] of toggleDefs) {
      const box = $(`[data-opt="${key}"]`);
      if (box && box.checked) opts[key] = true;
    }
    const extraFields = [
      ["model", $("#nc-model").value.trim()],
      ["url", $("#nc-url").value.trim()],
      ["api_key", $("#nc-apikey").value.trim()],
    ];
    for (const [key, value] of extraFields) if (value) opts[key] = value;
    const savedOpts = { ...opts };
    delete savedOpts.api_key;
    localStorage.setItem("sa.options", JSON.stringify(savedOpts));
    saveUiPreferences({ newSessionOptions: savedOpts });
    const workdirValue = $("#nc-workdir").value.trim();
    const payload = {
      host_id: chosenHost,
      workdir: workdirValue,
      options: opts,
    };
    if (providerId) payload.provider_id = providerId;
    try {
      const snapshot = await api.openChat(payload);
      closeModal();
      store.activeHostId = chosenHost;
      await attachSnapshot(snapshot);
      const draft = store.pendingDraft;
      store.pendingDraft = null;
      if (draft) await sendPromptText(draft);
      refreshSessionsSafe();
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
      btn.disabled = false; btn.textContent = "Start session";
    }
  };
  $("#nc-create").addEventListener("click", submit);
  $("#nc-workdir").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); submit(); }
  });
  setTimeout(() => { const el = $("#nc-workdir"); if (el) el.focus(); }, 20);
}

// ---------------------------------------------------------------------------
// session settings modal
// ---------------------------------------------------------------------------

const SETTING_META = {
  "model": { label: "Model", help: "Model id served by the endpoint. Leave blank to let mini-code detect one." },
  "url": { label: "Server URL", help: "OpenAI-compatible chat-completions endpoint, e.g. http://localhost:30000." },
  "api-key": { label: "API key", help: "Stored with this session by mini-code in settings.json (mode 0600)." },
  "temperature": { label: "Temperature", help: "Sampling temperature for model replies.", numeric: true, step: "0.1", min: 0 },
  "max-tokens": { label: "Max reply tokens", help: "Maximum output tokens per reply. Blank derives the default from the model.", numeric: true, min: 0 },
  "max-context-tokens": { label: "Compaction budget", help: "Input-token budget before history is compacted. Blank derives it from the model context window minus reply reserve.", numeric: true, min: 0 },
  "plan": { label: "Plan mode", help: "Keep CURRENT_GOAL.md and CURRENT_PLAN.md and run planning/verification steps." },
  "plan-strategy": {
    label: "Plan strategy",
    help: "How plan mode authors, reviews and verifies plans.",
    choices: {
      "plan-verify2": "Author a plan, verify work with a machine-readable DONE/INCOMPLETE verdict, and skip the final step on DONE.",
      "plan-verify": "Author a plan, review it when work settles, and keep the final step only when it calls a tool.",
      "plan-verify-step": "Author a plan, review it, and always run one final step.",
      "open-plan": "The agent maintains its own plan document under the working directory; the loop does not author or review it.",
    },
  },
  "strict-verify": { label: "Strict verification", help: "Use evidence-based verification prompts for planning/review stages; unproven requirements count as unfinished." },
  "allow-nudge": { label: "Allow continuation nudge", help: "In plan mode, ask text-only replies to continue (or answer DONE) before reviewing the plan." },
  "nudge-limit": { label: "Nudge limit", help: "Maximum continuation nudges per text-only stop.", numeric: true, min: 0 },
  "compaction-strategy": {
    label: "Compaction strategy",
    help: "What survives when history is compacted at the context limit.",
    choices: {
      "summarise": "Summary only (default): replace older turns with an LLM-written summary.",
      "predict-files": "Summary plus re-reading the files the model predicts it still needs.",
      "predict-messages": "Summary plus the original messages the model predicts are worth keeping.",
    },
  },
  "enable-shell": { label: "Shell execution", help: "Allow run_shell_command. Destructive commands are still refused and risky ones ask for confirmation." },
  "full-file-access": { label: "Full File Access Mode", help: "Allow file tools and shell working directories to access paths outside --allowed-dir (useful on SSH hosts). Shell safety and permission prompts still apply." },
  "enable-subagents": { label: "Sub-agents", help: "Expose built-in sub-agent tools that delegate work to nested sessions." },
  "enable-skills": { label: "Skills", help: "Expose .mini skills tools, including run_skill (Python execution in the skill directory)." },
  "sudo": { label: "Sudo mode", help: "Skip permission prompts for non-destructive tool calls. DENY-tier commands are still blocked, and git commands still ask for confirmation." },
  "ask-permission": { label: "Ask permission", help: "Ask for approval before every tool call." },
  "background": { label: "Background tasks", help: "Allow long-running shell commands and sub-agents via the background tool." },
  "tool-timeout": { label: "Tool timeout (seconds)", help: "Wall-clock limit for a single tool call. When a shell command times out, mini-code offers to raise this through 300s and 600s (capped at 600s).", numeric: true, min: 0 },
  "llm-timeout": { label: "LLM timeout (seconds)", help: "HTTP timeout for model server requests.", numeric: true, min: 0 },
  "display-mode": {
    label: "Display mode",
    help: "How much of the agent's working is shown.",
    choices: {
      normal: "Show user/assistant turns plus compact tool summaries, warnings and errors.",
      verbose: "Show full tool parameters/results, informational notes and token usage.",
      collapsed: "Show one live workings line that overwrites itself as work proceeds, then only the text output.",
    },
  },
  "runtime-strategy": {
    label: "Recovery strategy",
    help: "How the loop reacts when a tool call fails repeatedly.",
    choices: {
      "normal": "No automatic recovery prompts.",
      "prompt-change": "After 3 consecutive failures, prompt the model to rethink its approach.",
      "prompt-change-plan": "Same as prompt-change, and also start a fresh plan for the current goal.",
    },
  },
  "dynamic-todo-tracking": { label: "Todo tracking", help: "Expose todo_write / todo_update / todo_list backed by a session-local todo list." },
  "auto-mode": { label: "Auto mode", help: "Keep calling the model through tool steps until no tool calls remain." },
  "scratchpad": { label: "Scratchpad", help: "Give the agent .mini/SCRATCHPAD.md and permission to create scratch files." },
};

function settingMeta(name) {
  return SETTING_META[name] || { label: name, help: "" };
}

async function openSettingsModal() {
  const chat = store.chat;
  if (!chat) return;
  openModal(`${modalHead("Session settings", "All mini-code session settings, strategies and limits are stored with this session.")}
    <div id="settings-body"><div class="modal-busy">Loading settings…</div></div>
    <div id="settings-error" class="form-error hidden"></div>
    <div class="modal-actions">
      <span class="modal-busy" id="settings-note"></span>
      <span class="spacer"></span>
      <button class="ghost-btn" data-modal-close>Cancel</button>
      <button class="primary-btn" id="settings-save" disabled>Save changes</button>
    </div>`, { wide: true });
  let settings = [];
  try {
    const data = await api.settings(chat.id);
    settings = data.settings || [];
  } catch (err) {
    $("#settings-body").innerHTML = `<div class="form-error">${escapeHtml(err.message)}</div>`;
    return;
  }
  const changes = {};
  const groups = {};
  for (const row of settings) {
    const group = row.group || "Other";
    if (!groups[group]) groups[group] = [];
    groups[group].push(row);
  }
  const updateSave = () => {
    const count = Object.keys(changes).length;
    $("#settings-save").disabled = count === 0;
    $("#settings-note").textContent = count ? `${count} unsaved change${count === 1 ? "" : "s"}` : "";
  };
  const renderRow = (row) => {
    const name = row.name;
    const meta = settingMeta(name);
    const label = row.label || meta.label;
    const rowHelp = row.help || meta.help || "";
    const descriptions = { ...(meta.choices || {}), ...(row.choice_help || {}) };
    const value = String(row.value == null ? "" : row.value);
    const fullRow = (control, help) => `<div class="setting-row">
      <div class="setting-label">
        <label for="set-${escapeHtml(name)}">${escapeHtml(label)}</label>
        <span class="setting-name">${escapeHtml(name)}${row.is_default ? " · default" : ""}</span>
      </div>
      <div class="setting-control">${control}<div class="setting-help" data-help="${escapeHtml(name)}">${escapeHtml(help)}</div></div>
    </div>`;
    if (!row.mutable) {
      return `<div class="setting-row"><div class="setting-label"><label>${escapeHtml(label)}</label><span class="setting-name">${escapeHtml(name)}</span></div><span class="immutable">${escapeHtml(value)}</span></div>`;
    }
    if (name === "api-key") {
      const isSet = row.value && row.value !== "(not set)";
      const control = `<div class="key-row">
        <input id="set-${escapeHtml(name)}" class="input" type="password" data-setting="${escapeHtml(name)}" placeholder="${isSet ? "saved — leave blank to keep" : "not set"}" autocomplete="off">
        ${isSet ? `<button type="button" class="ghost-btn key-clear" id="settings-clear-key">Clear key</button>` : ""}
      </div>`;
      return fullRow(control, rowHelp);
    }
    if (row.kind === "bool") {
      const control = `<input id="set-${escapeHtml(name)}" type="checkbox" data-setting="${escapeHtml(name)}" ${value === "on" ? "checked" : ""}>`;
      return fullRow(control, rowHelp);
    }
    if (row.kind === "choice" && (row.choices || []).length) {
      const currentHelp = descriptions[value] || rowHelp;
      const control = `<select id="set-${escapeHtml(name)}" class="input" data-setting="${escapeHtml(name)}">
        ${row.choices.map((choice) => `<option value="${escapeHtml(choice)}" ${value === String(choice) ? "selected" : ""}>${escapeHtml(choice)}</option>`).join("")}
      </select>`;
      return fullRow(control, currentHelp);
    }
    const displayValue = value === "(derived)" || value === "(not set)" ? "" : value;
    const numeric = row.kind === "int" || row.kind === "float" || meta.numeric;
    const attrs = [
      `id="set-${escapeHtml(name)}"`,
      `class="input${["model", "url"].includes(name) ? " mono" : ""}"`,
      `data-setting="${escapeHtml(name)}"`,
      `value="${escapeHtml(displayValue)}"`,
      `placeholder="${escapeHtml(row.display || "")}"`,
    ];
    if (numeric) {
      attrs.push('type="number"');
      if (meta.min !== undefined) attrs.push(`min="${meta.min}"`);
      if (row.kind === "float" || meta.step) attrs.push(`step="${meta.step || "any"}"`);
    }
    return fullRow(`<input ${attrs.join(" ")}>`, rowHelp);
  };
  $("#settings-body").innerHTML = `<div class="settings-list">${Object.keys(groups).map((group) => {
    const isModelGroup = group === "Model & connection";
    const count = groups[group].length;
    return `<details class="settings-group" ${isModelGroup ? "" : "open"}>
      <summary class="settings-group-summary">
        <span class="settings-group-title">${escapeHtml(group)}</span>
        <span class="settings-group-meta">${count}</span>
        <span class="settings-group-chevron" aria-hidden="true">›</span>
      </summary>
      ${isModelGroup ? `<div class="settings-group-note">Model, URL and API key are normally managed by Model providers. Expand to override for this session.</div>` : ""}
      <div class="settings-group-body">${groups[group].map(renderRow).join("")}</div>
    </details>`;
  }).join("")}</div>`;
  const clearKeyBtn = $("#settings-clear-key");
  if (clearKeyBtn) {
    clearKeyBtn.addEventListener("click", () => {
      changes["api-key"] = "";
      const input = $("#set-api-key");
      if (input) input.value = "";
      clearKeyBtn.textContent = "Will clear";
      clearKeyBtn.disabled = true;
      updateSave();
    });
  }
  for (const input of $$("[data-setting]", $("#settings-body"))) {
    const name = input.dataset.setting;
    const row = settings.find((s) => s.name === name);
    if (!row) continue;
    if (input.type === "checkbox") {
      input.addEventListener("change", () => { changes[name] = input.checked ? "on" : "off"; updateSave(); });
    } else if (input.tagName === "SELECT") {
      input.addEventListener("change", () => {
        changes[name] = input.value;
        const helpNode = $(`[data-help="${name}"]`, $("#settings-body"));
        if (helpNode) {
          const meta = settingMeta(name);
          const row = settings.find((item) => item.name === name) || {};
          const descriptions = { ...(meta.choices || {}), ...(row.choice_help || {}) };
          helpNode.textContent = descriptions[input.value] || row.help || meta.help || "";
        }
        updateSave();
      });
    } else {
      input.addEventListener("input", () => {
        if (input.value === "") {
          if (name === "api-key" && changes[name] === "") return;
          delete changes[name];
        } else {
          changes[name] = input.value;
          if (name === "api-key") {
            const clearBtn = $("#settings-clear-key");
            if (clearBtn) { clearBtn.textContent = "Clear key"; clearBtn.disabled = false; }
          }
        }
        updateSave();
      });
    }
  }
  $("#settings-save").addEventListener("click", async () => {
    const errBox = $("#settings-error");
    errBox.classList.add("hidden");
    const btn = $("#settings-save");
    btn.disabled = true; btn.textContent = "Saving…";
    try {
      const result = await api.setSettings(chat.id, changes);
      if (result && result.state) chat.state = result.state;
      if (result && Array.isArray(result.providers)) store.state.providers = result.providers;
      if (result && result.default_provider !== undefined) store.state.default_provider = result.default_provider;
      if (result && result.provider_id) chat.provider_id = result.provider_id;
      const composerSelect = els["composer-provider-select"];
      if (composerSelect) composerSelect.dataset.sig = "";
      renderComposerProvider();
      renderHeader();
      renderTranscript();
      renderDrawer();
      if (store.showHome) renderHome();
      closeModal();
      toast("Settings saved", "ok");
      refreshStateSilent();
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
      btn.disabled = false; btn.textContent = "Save changes";
    }
  });
}

// ---------------------------------------------------------------------------
// global model providers modal
// ---------------------------------------------------------------------------

function providerDraftFrom(provider) {
  return {
    id: provider ? provider.id : "",
    name: provider ? (provider.name || "") : "",
    base_url: provider ? (provider.base_url || "") : "",
    model: provider ? (provider.model || "") : "",
    api_key: "",
    has_api_key: !!(provider && provider.has_api_key),
    api_key_hint: provider ? (provider.api_key_hint || "") : "",
    clearKey: false,
    set_default: provider ? store.state.default_provider === provider.id : !store.state.default_provider,
  };
}

function openProvidersModal() {
  const list = providers();
  const selectedId = store.state.default_provider && providerById(store.state.default_provider)
    ? store.state.default_provider : (list[0] ? list[0].id : null);
  const existing = list.find((p) => p.id === selectedId) || null;
  store.modalState = {
    selectedId,
    editingNew: !existing,
    draft: providerDraftFrom(existing),
    deleteArmed: false,
  };
  renderProvidersModal();
}

function renderProvidersModal() {
  const ms = store.modalState;
  if (!ms) return;
  const list = providers();
  const draft = ms.draft;
  const isNew = ms.editingNew;
  openModal(`${modalHead("Model providers", "Save reusable OpenAI-compatible endpoints and API keys globally for new sessions.")}
    <div class="host-list">
      ${list.map((provider) => `<div class="provider-item ${!isNew && ms.selectedId === provider.id ? "active" : ""}" data-provider-select="${escapeHtml(provider.id)}">
        <span class="provider-name">${escapeHtml(provider.name)}</span>
        <span class="provider-detail">${escapeHtml(provider.model || "server default model")} · ${escapeHtml(provider.base_url || "")}${provider.has_api_key ? " · key saved" : ""}</span>
        ${store.state.default_provider === provider.id ? `<span class="default-star" title="Default provider">★</span>` : ""}
      </div>`).join("") || `<div class="help">No providers yet. Add your first OpenAI-compatible endpoint below.</div>`}
      <div class="provider-list-actions">
        <button class="ghost-btn" id="provider-add" type="button">+ Add provider</button>
        <button class="ghost-btn" id="provider-refresh" type="button" title="Reload providers from the server">↻ Refresh</button>
      </div>
    </div>
    <div class="modal-section">
      <div class="row2">
        <div><label class="field-label" for="pf-name">Name</label><input id="pf-name" class="input" value="${escapeHtml(draft.name)}" placeholder="Local vLLM"></div>
        <div><label class="field-label" for="pf-model">Model</label><input id="pf-model" class="input mono" value="${escapeHtml(draft.model)}" placeholder="deepseek-chat (optional)"></div>
      </div>
    </div>
    <div class="modal-section">
      <label class="field-label" for="pf-url">Base URL</label>
      <input id="pf-url" class="input mono" value="${escapeHtml(draft.base_url)}" placeholder="http://localhost:30000 or https://api.deepseek.com">
      <div class="help">SuperAgent passes this as mini-code's <code>--url</code>; the model becomes <code>--model</code>.</div>
    </div>
    <div class="modal-section">
      <label class="field-label" for="pf-apikey">API key</label>
      <div class="key-row">
        <input id="pf-apikey" class="input" type="password" value="${escapeHtml(draft.api_key)}" placeholder="${draft.has_api_key && !draft.clearKey ? `saved (${draft.api_key_hint || "set"}) — leave blank to keep` : "optional"}" autocomplete="off" ${draft.clearKey ? "disabled" : ""}>
        ${draft.has_api_key ? `<button type="button" class="ghost-btn key-clear" id="pf-clear-key">${draft.clearKey ? "Undo clear" : "Clear key"}</button>` : ""}
      </div>
      <div class="help">API keys are stored locally in <code>~/.config/superagent/config.json</code> (mode 0600) and are never returned to the browser.</div>
    </div>
    <div class="modal-section">
      <label class="toggle" style="display:inline-flex"><input type="checkbox" id="pf-default" ${draft.set_default ? "checked" : ""}><span>Use as default provider for new sessions</span></label>
    </div>
    <div id="provider-error" class="form-error hidden"></div>
    <div class="modal-actions">
      ${!isNew && draft.id ? `<button class="ghost-btn" id="provider-delete" type="button">${ms.deleteArmed ? "Click again to delete" : "Delete"}</button>` : ""}
      <span class="spacer"></span>
      <button class="ghost-btn" data-modal-close>Close</button>
      <button class="primary-btn" id="provider-save" type="button">${isNew ? "Add provider" : "Save provider"}</button>
    </div>`, { wide: true });

  const readDraft = () => {
    const val = (id) => { const el = $(`#${id}`); return el ? el.value.trim() : ""; };
    const def = $("#pf-default");
    return {
      ...ms.draft,
      name: val("pf-name"),
      base_url: val("pf-url"),
      model: val("pf-model"),
      api_key: val("pf-apikey"),
      set_default: !!(def && def.checked),
    };
  };
  const showError = (message) => {
    const box = $("#provider-error");
    if (!box) return;
    box.textContent = message;
    box.classList.remove("hidden");
  };
  const saveProvider = async () => {
    const d = readDraft();
    const box = $("#provider-error");
    if (box) box.classList.add("hidden");
    if (!d.name && !d.base_url) { showError("Give the provider a name and base URL."); return null; }
    if (!d.base_url) { showError("Base URL is required (e.g. http://localhost:30000)."); return null; }
    const payload = {
      name: d.name || d.model || d.base_url,
      base_url: d.base_url,
      model: d.model,
      set_default: d.set_default,
    };
    if (d.id) payload.id = d.id;
    if (d.clearKey) payload.clear_api_key = true;
    else if (d.api_key) payload.api_key = d.api_key;
    try {
      const res = await api.upsertProvider(payload);
      store.state.providers = res.providers || [];
      store.state.default_provider = res.default_provider || null;
      ms.selectedId = res.provider.id;
      ms.editingNew = false;
      ms.deleteArmed = false;
      ms.draft = providerDraftFrom(res.provider);
      renderComposerProvider();
      if (store.showHome) renderHome();
      if (store.activeHostId) refreshSessionsSafe();
      return res.provider.id;
    } catch (err) {
      showError(err.message);
      return null;
    }
  };

  for (const item of $$("[data-provider-select]")) {
    item.addEventListener("click", () => {
      const provider = providers().find((p) => p.id === item.dataset.providerSelect);
      if (!provider) return;
      ms.selectedId = provider.id;
      ms.editingNew = false;
      ms.deleteArmed = false;
      ms.draft = providerDraftFrom(provider);
      renderProvidersModal();
    });
  }
  $("#provider-add").addEventListener("click", () => {
    ms.selectedId = null;
    ms.editingNew = true;
    ms.deleteArmed = false;
    ms.draft = providerDraftFrom(null);
    renderProvidersModal();
  });
  $("#provider-refresh").addEventListener("click", async () => {
    const btn = $("#provider-refresh");
    const keepId = !ms.editingNew ? ms.selectedId : null;
    btn.disabled = true;
    btn.classList.add("spinning");
    try {
      const res = await refreshProviderState();
      if (store.showHome) renderHome();
      const available = providers();
      const preferred = (keepId && available.some((p) => p.id === keepId))
        ? keepId
        : (available.some((p) => p.id === store.state.default_provider)
          ? store.state.default_provider
          : (available[0] ? available[0].id : null));
      const next = available.find((p) => p.id === preferred) || null;
      ms.selectedId = next ? next.id : null;
      ms.editingNew = !next;
      ms.deleteArmed = false;
      ms.draft = providerDraftFrom(next);
      renderProvidersModal();
      toast("Provider settings refreshed", "ok");
    } catch (err) {
      btn.disabled = false;
      btn.classList.remove("spinning");
      toast(err.message, "error");
    }
  });
  $("#pf-default")?.addEventListener("change", () => {
    const attrs = readDraft();
    // Preserve any typed values on re-render? default checkbox is read on save;
    // no re-render needed here.
    ms.draft = { ...ms.draft, name: attrs.name, base_url: attrs.base_url, model: attrs.model, api_key: attrs.api_key, set_default: attrs.set_default };
  });
  const clearBtn = $("#pf-clear-key");
  if (clearBtn) {
    clearBtn.addEventListener("click", () => {
      const d = readDraft();
      ms.draft = { ...d, clearKey: !ms.draft.clearKey, api_key: "" };
      renderProvidersModal();
    });
  }
  $("#provider-save").addEventListener("click", async () => {
    const btn = $("#provider-save");
    btn.disabled = true; btn.textContent = "Saving…";
    const id = await saveProvider();
    if (id) {
      toast("Provider saved", "ok");
      renderProvidersModal();
    } else {
      btn.disabled = false; btn.textContent = isNew ? "Add provider" : "Save provider";
    }
  });
  const deleteBtn = $("#provider-delete");
  if (deleteBtn) {
    deleteBtn.addEventListener("click", async () => {
      if (!ms.deleteArmed) {
        ms.deleteArmed = true;
        renderProvidersModal();
        return;
      }
      try {
        const res = await api.deleteProvider(ms.draft.id);
        store.state.providers = res.providers || [];
        store.state.default_provider = res.default_provider || null;
        renderComposerProvider();
        if (store.activeHostId) refreshSessionsSafe();
        ms.selectedId = store.state.default_provider || (store.state.providers[0] ? store.state.providers[0].id : null);
        const next = providers().find((p) => p.id === ms.selectedId) || null;
        ms.editingNew = !next;
        ms.draft = providerDraftFrom(next);
        ms.deleteArmed = false;
        toast("Provider deleted", "ok");
        if (store.showHome) renderHome();
        renderProvidersModal();
      } catch (err) {
        showError(err.message);
      }
    });
  }
}

// ---------------------------------------------------------------------------
// update modal
// ---------------------------------------------------------------------------

function setUpdateButtonState(info) {
  const btn = els["update-btn"];
  const label = els["update-btn-text"];
  if (!btn) return;
  if (info && info.update_available) {
    btn.classList.add("has-update");
    if (label) label.textContent = `Update v${info.latest_version}`;
    btn.title = `Update available: v${info.latest_version} — click to install`;
  } else {
    btn.classList.remove("has-update");
    if (label) label.textContent = "Update";
    btn.title = "Check for updates";
  }
}

function renderUpdateModal(info, state = {}) {
  const current = info.current_version || store.state.version || "";
  const latest = info.latest_version || "";
  const error = state.error || info.error;
  let hero = "";
  if (state.phase === "installing") {
    const installingText = info.frozen
      ? "Downloading and verifying the latest desktop release. This can take a moment."
      : `pip is downloading and installing <code>${escapeHtml(info.package_name || "superagent-desktop")}</code>. This can take a moment.`;
    hero = `<div class="update-hero"><h3>Installing latest version…</h3><p>${installingText}</p></div>
      <div class="update-progress"><span class="spinner"></span><span>${escapeHtml(state.message || "Installing update…")}</span></div>`;
  } else if (state.phase === "relaunching") {
    hero = `<div class="update-hero available"><h3>Updated to v${escapeHtml(latest)}</h3><p>Relaunching SuperAgent — the window will reload automatically when the new server is ready.</p></div>
      <div class="update-progress"><span class="spinner"></span><span>Waiting for the new version to come online…</span></div>`;
  } else if (error) {
    hero = `<div class="update-hero error"><h3>Could not check for updates</h3><p>${escapeHtml(error)}</p></div>`;
  } else if (info.update_available) {
    const availableText = info.frozen
      ? "A newer SuperAgent release is available on GitHub Releases. The app downloads the matching build, verifies its checksum, replaces this installation and restarts in place."
      : "A newer version of SuperAgent is available on PyPI. Installs with pip and relaunches in place.";
    hero = `<div class="update-hero available"><h3>Update available: v${escapeHtml(latest)}</h3><p>${availableText}</p></div>`;
  } else {
    hero = `<div class="update-hero"><h3>You're on the latest version</h3><p>SuperAgent v${escapeHtml(current)} is up to date.</p></div>`;
  }
  let note = "";
  if (info.frozen) {
    note = `<div class="help" style="margin-bottom:12px">This is a standalone or desktop build. Updates come from <a href="https://github.com/ai-nikolai/SuperAgent/releases" rel="noreferrer">GitHub Releases</a>, are verified with the release SHA-256 checksums, and replace this installation in place.</div>`;
  }
  const busy = state.phase === "installing" || state.phase === "relaunching";
  const installLabel = info.frozen ? "Install v" + escapeHtml(latest) + " &amp; restart" : "Install v" + escapeHtml(latest) + " &amp; relaunch";
  const action = info.update_available && info.can_update && !busy
    ? `<button class="primary-btn" id="update-install" type="button">${installLabel}</button>`
    : (!busy ? `<button class="ghost-btn" id="update-recheck" type="button">Check again</button>` : "");
  const latestLabel = info.frozen ? "Latest release" : "Latest on PyPI";
  const projectLabel = info.frozen ? "GitHub releases" : "superagent-desktop";
  openModal(`${modalHead("Update SuperAgent", info.frozen ? "Check GitHub Releases for the latest build and install it in place." : "Check PyPI for the latest release and install it in place.")}
    ${hero}
    <div class="update-versions">
      <div class="update-version"><div class="label">Current version</div><div class="value">v${escapeHtml(current)}</div></div>
      <div class="update-version"><div class="label">${latestLabel}</div><div class="value">${latest ? "v" + escapeHtml(latest) : "—"}</div></div>
    </div>
    <div class="kv" style="margin-bottom:12px">
      <span class="k">Install source</span><span class="v">${escapeHtml(info.install_method || "PyPI")}</span>
      <span class="k">Project</span><span class="v"><a href="${escapeHtml(info.project_url || "https://pypi.org/project/superagent-desktop/")}" rel="noreferrer">${projectLabel}</a></span>
    </div>
    ${note}
    ${state.message && busy ? `<div class="help">${escapeHtml(state.message)}</div>` : ""}
    ${state.logTail ? `<pre class="update-log">${escapeHtml(state.logTail)}</pre>` : ""}
    <div id="update-error" class="form-error hidden"></div>
    <div class="modal-actions">
      <span class="spacer"></span>
      <button class="ghost-btn" data-modal-close>Close</button>
      ${action}
    </div>`);
  const recheck = $("#update-recheck");
  if (recheck) recheck.addEventListener("click", () => openUpdateModal(true));
  const install = $("#update-install");
  if (install) {
    install.addEventListener("click", async () => {
      renderUpdateModal(info, { phase: "installing", message: info.frozen ? "Downloading update…" : "Running pip install…" });
      try {
        const result = await api.runUpdate();
        if (result && result.updated) {
          renderUpdateModal(info, {
            phase: "relaunching",
            message: result.message || "",
            logTail: result.log_tail || "",
          });
          waitForRelaunch(latest);
          return;
        }
        toast(result.message || "SuperAgent is already up to date.", "ok");
        openUpdateModal(true);
      } catch (err) {
        renderUpdateModal(info, { error: err.message });
      }
    });
  }
}

function waitForRelaunch(expectedVersion) {
  const started = Date.now();
  const check = async () => {
    if (Date.now() - started > 60000) {
      const box = $("#update-error");
      if (box) {
        box.textContent = "The new version did not come online. Close and relaunch SuperAgent manually.";
        box.classList.remove("hidden");
      }
      return;
    }
    try {
      const res = await fetch("/api/state", { headers: { "X-SuperAgent-Token": TOKEN } });
      if (res.ok) {
        const data = await res.json();
        if (!expectedVersion || data.version === expectedVersion) {
          location.reload();
          return;
        }
      }
    } catch { /* server is restarting */ }
    setTimeout(check, 600);
  };
  setTimeout(check, 1500);
}

async function openUpdateModal(refresh = false) {
  openModal(`${modalHead("Update SuperAgent", "Check for the latest release and install it in place.")}
    <div class="modal-busy">Checking for updates…</div>
    <div class="modal-actions"><span class="spacer"></span><button class="ghost-btn" data-modal-close>Close</button></div>`);
  let info;
  try {
    info = await api.updateInfo(refresh);
  } catch (err) {
    renderUpdateModal({ current_version: store.state.version, error: err.message }, { error: err.message });
    return;
  }
  renderUpdateModal(info);
  if (!info.error) setUpdateButtonState(info);
}

// ---------------------------------------------------------------------------
// hosts modal
// ---------------------------------------------------------------------------

function openHostsModal() {
  store.modalState = {
    selectedId: store.activeHostId,
    draft: null,
    editingNew: false,
    probe: null,
    deleteArmed: false,
    busy: false,
  };
  renderHostsModal();
}

function hostDraftFrom(host) {
  return {
    id: host ? host.id : "",
    kind: host ? host.kind : "ssh",
    name: host ? host.name : "",
    ssh_target: host ? (host.ssh_target || "") : "",
    port: host && host.port ? String(host.port) : "",
    identity_file: host ? (host.identity_file || "") : "",
    ssh_options: host ? (host.ssh_options || "") : "",
    workdir: host ? (host.workdir || "") : "",
    remote_zipapp: host ? (host.remote_zipapp || ".local/share/superagent/mini_code.pyz") : ".local/share/superagent/mini_code.pyz",
    python: host ? (host.python || "") : "",
    mini_code_command: host ? (host.mini_code_command || "") : "",
    mini_code_source: host ? (host.mini_code_source || "") : "",
    extra_args: host ? (host.extra_args || "") : "",
    ssh_password: "",
    has_ssh_password: !!(host && host.has_ssh_password),
    clearPassword: false,
  };
}

function renderHostsModal() {
  const ms = store.modalState;
  if (!ms) return;
  const list = hosts();
  if (ms.draft === null) {
    const existing = list.find((h) => h.id === ms.selectedId) || list[0] || null;
    if (existing) ms.draft = hostDraftFrom(existing);
  }
  let probeHtml = "";
  if (ms.probe) {
    const cls = ms.probe.ok ? "ok" : "error";
    const detail = ms.probe.ok
      ? `${ms.probe.detail}${ms.probe.command ? `\ncommand: ${ms.probe.command}` : ""}`
      : ms.probe.detail;
    probeHtml = `<div class="probe-result ${cls}">${escapeHtml(detail)}</div>`;
  }
  const draft = ms.draft;
  const isNew = ms.editingNew;
  openModal(`${modalHead("Hosts", "Run mini-code locally or on a remote machine over SSH.")}
    <div class="host-list">
      ${list.map((host) => `<div class="host-item ${!isNew && ms.selectedId === host.id ? "active" : ""}" data-host-select="${escapeHtml(host.id)}">
        <span class="host-name">${escapeHtml(host.name)}</span>
        <span class="host-kind">${host.kind === "ssh" ? escapeHtml(host.ssh_target || "ssh") + (host.has_ssh_password ? " · password" : "") : "local"}</span>
      </div>`).join("")}
      <button class="ghost-btn" id="host-add" style="align-self:flex-start">+ Add host</button>
    </div>
    <div class="modal-section">
      <div class="row2">
        <div><label class="field-label" for="hf-name">Name</label><input id="hf-name" class="input" value="${escapeHtml(draft.name)}" placeholder="My server"></div>
        <div><label class="field-label" for="hf-kind">Kind</label><select id="hf-kind" class="input" ${isNew ? "" : "disabled"}>
          <option value="local" ${draft.kind === "local" ? "selected" : ""}>Local machine</option>
          <option value="ssh" ${draft.kind === "ssh" ? "selected" : ""}>SSH remote</option>
        </select>${isNew ? "" : '<div class="help">Kind is fixed for an existing host; add a new host to change it.</div>'}</div>
      </div>
    </div>
    ${draft.kind === "ssh" ? `
    <div class="modal-section">
      <div class="row2">
        <div><label class="field-label" for="hf-target">SSH target</label><input id="hf-target" class="input mono" value="${escapeHtml(draft.ssh_target)}" placeholder="user@host or ~/.ssh/config alias"></div>
        <div><label class="field-label" for="hf-port">Port</label><input id="hf-port" class="input" value="${escapeHtml(draft.port)}" placeholder="22"></div>
      </div>
      <div class="help">Uses the system <code>ssh</code> client with keepalives, a shared ControlMaster socket${draft.has_ssh_password || draft.ssh_password ? " and the SSH_ASKPASS password helper" : " and BatchMode (key/agent auth)"}.</div>
    </div>
    <div class="modal-section">
      <div class="row2">
        <div><label class="field-label" for="hf-identity">Identity file</label><input id="hf-identity" class="input mono" value="${escapeHtml(draft.identity_file)}" placeholder="~/.ssh/id_ed25519"></div>
        <div><label class="field-label" for="hf-ssh-options">Extra ssh options</label><input id="hf-ssh-options" class="input mono" value="${escapeHtml(draft.ssh_options)}" placeholder="-o ProxyJump=bastion"></div>
      </div>
    </div>
    <div class="modal-section">
      <label class="field-label" for="hf-password">SSH password / key passphrase</label>
      <div class="key-row">
        <input id="hf-password" class="input" type="password" value="${escapeHtml(draft.ssh_password || "")}" placeholder="${draft.has_ssh_password && !draft.clearPassword ? "saved — leave blank to keep" : "optional; blank uses ssh keys/agent"}" autocomplete="off" ${draft.clearPassword ? "disabled" : ""}>
        ${draft.has_ssh_password ? `<button type="button" class="ghost-btn key-clear" id="hf-clear-password">${draft.clearPassword ? "Undo clear" : "Clear password"}</button>` : ""}
      </div>
      <div class="help">For password authentication or an encrypted key. Stored locally in <code>config.json</code> (mode 0600), never returned to the browser; BatchMode is disabled automatically when set.</div>
    </div>` : ""}
    <div class="modal-section">
      <label class="field-label" for="hf-workdir">${draft.kind === "ssh" ? "Remote working directory" : "Default working directory"}</label>
      <input id="hf-workdir" class="input mono" value="${escapeHtml(draft.workdir)}" placeholder="${draft.kind === "ssh" ? "/home/you/project" : "~/projects/app"}">
      <div class="help">Used as mini-code’s <code>--allowed-dir</code> when starting new sessions; each session can override it.</div>
    </div>
    <div class="modal-section">
      <div class="row2">
        <div><label class="field-label" for="hf-python">Python</label><input id="hf-python" class="input mono" value="${escapeHtml(draft.python)}" placeholder="auto"></div>
        <div><label class="field-label" for="hf-source">${draft.kind === "ssh" ? "Local mini-code checkout (for zipapp upload)" : "mini-code checkout (local)"}</label><input id="hf-source" class="input mono" value="${escapeHtml(draft.mini_code_source)}" placeholder="auto-detect sibling"></div>
      </div>
    </div>
    <div class="modal-section">
      <label class="field-label" for="hf-command">mini-code command override</label>
      <input id="hf-command" class="input mono" value="${escapeHtml(draft.mini_code_command)}" placeholder="${draft.kind === "ssh" ? "auto-detect (mini-code, module, or uploaded zipapp)" : "auto-detect"}">
      <div class="help">Leave blank for auto-detection. For SSH, SuperAgent probes for <code>mini-code</code>, an importable module, or the uploaded zipapp.</div>
    </div>
    <div class="modal-section">
      <div class="row2">
        <div><label class="field-label" for="hf-extra">Extra mini-code CLI args (advanced)</label><input id="hf-extra" class="input mono" value="${escapeHtml(draft.extra_args)}" placeholder="e.g. --cache-dir /scratch/mini"></div>
        <div class="help" style="grid-column:1/-1">Applied to every launch on this host. Most mini-code options live in Session settings instead.</div>
        ${draft.kind === "ssh" ? `<div><label class="field-label" for="hf-zipapp">Remote zipapp path</label><input id="hf-zipapp" class="input mono" value="${escapeHtml(draft.remote_zipapp)}" placeholder=".local/share/superagent/mini_code.pyz"></div>` : ""}
      </div>
    </div>
    ${probeHtml}
    <div id="host-error" class="form-error hidden"></div>
    <div class="modal-actions">
      ${!isNew && draft.id !== "local" ? `<button class="ghost-btn" id="host-delete">${ms.deleteArmed ? "Click again to delete" : "Delete"}</button>` : ""}
      <span class="spacer"></span>
      <button class="ghost-btn" data-modal-close>Close</button>
      <button class="ghost-btn" id="host-test">Test connection</button>
      ${draft.kind === "ssh" ? `<button class="ghost-btn" id="host-install">Install mini-code</button>` : ""}
      <button class="primary-btn" id="host-save">${isNew ? "Add host" : "Save host"}</button>
    </div>`, { wide: true });

  const readDraft = () => {
    const val = (id) => { const el = $(`#${id}`); return el ? el.value.trim() : ""; };
    const rawVal = (id) => { const el = $(`#${id}`); return el ? el.value : ""; };
    const d = {
      ...ms.draft,
      kind: val("hf-kind") || ms.draft.kind,
      name: val("hf-name"),
      workdir: val("hf-workdir"),
      python: val("hf-python"),
      mini_code_source: val("hf-source"),
      mini_code_command: val("hf-command"),
      extra_args: val("hf-extra"),
    };
    if (d.kind === "ssh") {
      d.ssh_target = val("hf-target");
      d.port = val("hf-port");
      d.identity_file = val("hf-identity");
      d.ssh_options = val("hf-ssh-options");
      d.remote_zipapp = val("hf-zipapp") || ".local/share/superagent/mini_code.pyz";
      d.ssh_password = rawVal("hf-password");
      d.clearPassword = !!ms.draft.clearPassword;
    }
    return d;
  };
  const saveHost = async () => {
    const d = readDraft();
    const errBox = $("#host-error");
    errBox.classList.add("hidden");
    if (!d.name && d.ssh_target) d.name = d.ssh_target;
    if (!d.name) { errBox.textContent = "Give this host a name."; errBox.classList.remove("hidden"); return null; }
    if (d.kind === "ssh" && !d.ssh_target) { errBox.textContent = "SSH target is required."; errBox.classList.remove("hidden"); return null; }
    const payload = { ...d };
    if (!payload.id) delete payload.id;
    if (payload.port === "") payload.port = null;
    const clearPassword = !!payload.clearPassword;
    delete payload.clearPassword;
    delete payload.has_ssh_password;
    if (clearPassword) {
      payload.clear_ssh_password = true;
      delete payload.ssh_password;
    } else if (payload.ssh_password) {
      payload.ssh_password = d.ssh_password;
    } else {
      delete payload.ssh_password;
    }
    try {
      const res = await api.upsertHost(payload);
      ms.draft = hostDraftFrom(res.host);
      ms.selectedId = res.host.id;
      ms.editingNew = false;
      store.state.hosts = res.hosts;
      if (!hosts().some((h) => h.id === store.activeHostId)) store.activeHostId = res.host.id;
      loadSessions();
      if (store.showHome) renderHome();
      return res.host.id;
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
      return null;
    }
  };
  const setBusy = (busy, label) => {
    for (const id of ["host-save", "host-test", "host-install", "host-add", "host-delete"]) {
      const b = $(`#${id}`); if (b) b.disabled = busy;
    }
  };
  $("#hf-kind").addEventListener("change", () => {
    ms.draft = readDraft();
    ms.draft.kind = $("#hf-kind").value;
    if (draft.kind !== ms.draft.kind) ms.probe = null;
    renderHostsModal();
  });
  const hostClearBtn = $("#hf-clear-password");
  if (hostClearBtn) {
    hostClearBtn.addEventListener("click", () => {
      const d = readDraft();
      ms.draft = { ...d, clearPassword: !ms.draft.clearPassword, ssh_password: "" };
      renderHostsModal();
    });
  }
  $("#host-add").addEventListener("click", () => {
    ms.editingNew = true;
    ms.selectedId = null;
    ms.draft = hostDraftFrom(null);
    ms.draft.kind = "ssh";
    ms.probe = null;
    ms.deleteArmed = false;
    renderHostsModal();
  });
  for (const item of $$("[data-host-select]")) {
    item.addEventListener("click", () => {
      const host = hosts().find((h) => h.id === item.dataset.hostSelect);
      if (!host) return;
      ms.editingNew = false;
      ms.selectedId = host.id;
      ms.draft = hostDraftFrom(host);
      ms.probe = null;
      ms.deleteArmed = false;
      renderHostsModal();
    });
  }
  $("#host-save").addEventListener("click", async () => {
    setBusy(true, "Saving…");
    const id = await saveHost();
    if (id) {
      toast("Host saved", "ok");
      const host = hosts().find((h) => h.id === id);
      ms.draft = hostDraftFrom(host);
    }
    renderHostsModal();
  });
  $("#host-test").addEventListener("click", async () => {
    setBusy(true);
    const id = await saveHost();
    if (!id) { setBusy(false); return; }
    ms.probe = { ok: true, detail: "Testing…" };
    renderHostsModal();
    try {
      const result = await api.testHost(id);
      ms.probe = result;
    } catch (err) {
      ms.probe = { ok: false, detail: err.message };
    }
    renderHostsModal();
  });
  const installBtn = $("#host-install");
  if (installBtn) {
    installBtn.addEventListener("click", async () => {
      setBusy(true);
      const id = await saveHost();
      if (!id) { setBusy(false); return; }
      ms.probe = { ok: true, detail: "Uploading mini-code zipapp…" };
      renderHostsModal();
      try {
        const result = await api.installHost(id);
        ms.probe = result;
      } catch (err) {
        ms.probe = { ok: false, detail: err.message };
      }
      renderHostsModal();
    });
  }
  const deleteBtn = $("#host-delete");
  if (deleteBtn) {
    deleteBtn.addEventListener("click", async () => {
      if (!ms.deleteArmed) {
        ms.deleteArmed = true;
        renderHostsModal();
        return;
      }
      try {
        await api.deleteHost(ms.draft.id);
        store.state = await api.state();
        ms.selectedId = store.state.last_host || hosts()[0]?.id;
        if (store.chat && store.chat.host_id === ms.draft.id) detachChat();
        if (!hosts().some((h) => h.id === store.activeHostId)) store.activeHostId = store.state.last_host || hosts()[0]?.id;
        ms.editingNew = false;
        ms.deleteArmed = false;
        ms.draft = null;
        ms.probe = null;
        loadSessions();
        if (store.showHome) renderHome();
        renderHostsModal();
        toast("Host deleted", "ok");
      } catch (err) {
        ms.probe = { ok: false, detail: err.message };
        renderHostsModal();
      }
    });
  }
}

// ---------------------------------------------------------------------------
// home / combined settings page
// ---------------------------------------------------------------------------

function renderHome() {
  const home = els["home-view"];
  if (!home) return;
  const chat = store.chat;
  const state = chat ? (chat.state || {}) : {};
  const host = chat ? hostById(chat.host_id) : null;
  const provider = chat && chat.provider_id ? providerById(chat.provider_id) : null;
  const themeLabel = themeOption(store.theme).name;
  const defaultProvider = store.state.default_provider ? providerById(store.state.default_provider) : null;
  const providerDesc = providers().length
    ? `${providers().length} configured${defaultProvider ? " · default: " + defaultProvider.name : ""}`
    : "Configure OpenAI-compatible endpoints";
  const hostDesc = hosts().length
    ? `${hosts().length} configured · local and SSH`
    : "Add local or remote SSH hosts";
  const archivedKeys = archivedSessionMap();
  const sessionsTotal = allSessions().filter((session) => !archivedKeys.has(archivedSessionKey(session.host_id, session.id))).length;
  const archivedTotal = archivedSessions().length;
  const sessionCard = chat ? `
    <div class="home-session-name">${escapeHtml(chat.title || "New session")}</div>
    <div class="home-session-meta">${escapeHtml(host ? host.name : chat.host_id)} · ${escapeHtml(provider ? provider.name : "session settings")}${state.model ? " · " + escapeHtml(state.model) : ""}</div>
    <div class="home-kv">
      <span class="k">Workdir</span><span class="v">${escapeHtml(chat.workdir || state.allowed_dir || "—")}</span>
      <span class="k">Session ID</span><span class="v">${escapeHtml(chat.mini_session_id || "starting…")}</span>
      <span class="k">Permissions</span><span class="v">${escapeHtml(state.permissions || "—")}${state.plan_mode ? " · plan " + escapeHtml(state.plan_strategy || "") : ""}${state.compaction_strategy ? " · compaction " + escapeHtml(state.compaction_strategy) : ""}</span>
    </div>
    <div class="home-session-actions">
      <button class="primary-btn" data-home-action="open-session">Open session</button>
    </div>` : `
    <div class="home-empty-note">No active session. Start a new one or choose a saved session from the sidebar.</div>
    <button class="ghost-btn" data-home-action="new-chat">Start a new session</button>`;
  home.innerHTML = `<div class="home-inner">
    <div class="home-hero">
      <span class="home-crescent" aria-hidden="true">${CRESCENT_SVG}</span>
      <h1>SuperAgent</h1>
      <p>A quiet, local-first desktop shell for mini-code. Manage hosts, model providers and session settings from one place, then get back to work.</p>
      <div class="home-hero-actions">
        <button class="primary-btn" data-home-action="new-chat">+ New session</button>
        ${chat ? `<button class="ghost-btn" data-home-action="open-session">Return to session</button>` : ""}
      </div>
    </div>
    <div class="home-grid">
      <div class="home-card">
        <h2>Settings</h2>
        <button class="home-menu-btn" data-home-action="session-settings" ${chat ? "" : "disabled"}>
          <span class="menu-icon">⚙</span>
          <span class="menu-text"><span class="menu-title">Session settings</span><span class="menu-desc">${chat ? escapeHtml(collapse(chat.title || "Current session", 48)) + " · strategies, limits, tools" : "Start or open a session first"}</span></span>
          <span class="menu-chevron">›</span>
        </button>
        <button class="home-menu-btn" data-home-action="providers">
          <span class="menu-icon">◈</span>
          <span class="menu-text"><span class="menu-title">Model providers</span><span class="menu-desc">${escapeHtml(providerDesc)}</span></span>
          <span class="menu-chevron">›</span>
        </button>
        <button class="home-menu-btn" data-home-action="hosts">
          <span class="menu-icon">⌂</span>
          <span class="menu-text"><span class="menu-title">Hosts &amp; SSH</span><span class="menu-desc">${escapeHtml(hostDesc)}</span></span>
          <span class="menu-chevron">›</span>
        </button>
        <button class="home-menu-btn" data-home-action="update">
          <span class="menu-icon">⟳</span>
          <span class="menu-text"><span class="menu-title">Updates</span><span class="menu-desc">v${escapeHtml(store.state.version || "")} · check PyPI &amp; install latest</span></span>
          <span class="menu-chevron">›</span>
        </button>
        <button class="home-menu-btn" data-home-action="theme">
          <span class="menu-icon">${themeOption(store.theme).icon}</span>
          <span class="menu-text"><span class="menu-title">Appearance</span><span class="menu-desc">Theme: ${escapeHtml(themeLabel)}</span></span>
          <span class="menu-chevron">›</span>
        </button>
      </div>
      <div class="home-card">
        <h2>Active session</h2>
        ${sessionCard}
        <div class="home-stats">
          <span><strong>${hosts().length}</strong> host${hosts().length === 1 ? "" : "s"}</span>
          <span><strong>${providers().length}</strong> provider${providers().length === 1 ? "" : "s"}</span>
          <span><strong>${sessionsTotal}</strong> session${sessionsTotal === 1 ? "" : "s"} across ${hosts().length} host${hosts().length === 1 ? "" : "s"}${archivedTotal ? ` · <strong>${archivedTotal}</strong> archived` : ""}</span>
        </div>
      </div>
    </div>
  </div>`;
}

function renderWorkspaceView() {
  const showHome = store.showHome || !store.chat;
  els["home-view"].classList.toggle("hidden", !showHome);
  els["chat-pane"].classList.toggle("hidden", showHome);
  if (showHome) {
    renderHome();
    if (store.drawerOpen) {
      store.drawerOpen = false;
      updateRefreshTimer();
    }
  }
}

function goHome() {
  store.showHome = true;
  renderAll();
}

// ---------------------------------------------------------------------------
// chat attachment / SSE event handling
// ---------------------------------------------------------------------------

function detachChat() {
  if (store.eventSource) {
    try { store.eventSource.close(); } catch { /* ignore */ }
    store.eventSource = null;
  }
  store.chatId = null;
  store.chat = null;
  store.showHome = true;
  store.sseConnected = false;
  store.sseDown = false;
  store.openTools = new Set();
  store.pendingCommand = null;
  store.hasNewBelow = false;
  store.transcriptScrollTop = 0;
  localStorage.removeItem("sa.chat");
  updateRefreshTimer();
  renderAll();
}

function applySnapshot(snapshot) {
  store.chatId = snapshot.id;
  store.chat = snapshot;
  store.showHome = false;
  store.openTools = new Set();
  store.pendingCommand = null;
  localStorage.setItem("sa.chat", snapshot.id);
  store.stickBottom = true;
  store.hasNewBelow = false;
  store.transcriptScrollTop = 0;
  if (snapshot.host_id && snapshot.host_id !== store.activeHostId) {
    store.activeHostId = snapshot.host_id;
    localStorage.setItem("sa.host", snapshot.host_id);
    loadSessions();
  }
  renderAll({ scroll: true });
}

async function attachSnapshot(snapshot) {
  applySnapshot(snapshot);
  connectEvents(snapshot.id);
}

function connectEvents(chatId) {
  if (store.eventSource) {
    try { store.eventSource.close(); } catch { /* ignore */ }
    store.eventSource = null;
  }
  store.sseConnected = false;
  const es = new EventSource(`/api/chats/${encodeURIComponent(chatId)}/events?token=${encodeURIComponent(TOKEN)}`);
  store.eventSource = es;
  es.onopen = () => {
    if (store.eventSource !== es) return;
    store.sseConnected = true;
    store.sseDown = false;
    renderTransportBanner();
  };
  es.onerror = () => {
    if (store.eventSource !== es) return;
    store.sseConnected = false;
    store.sseDown = true;
    renderTransportBanner();
  };
  es.onmessage = (msg) => {
    if (store.eventSource !== es) return;
    let event;
    try { event = JSON.parse(msg.data); } catch { return; }
    if (event.type === "snapshot") {
      const wasStick = store.stickBottom;
      const chat = event.chat;
      store.chatId = chat.id;
      store.chat = chat;
      store.sseConnected = true;
      store.sseDown = false;
      localStorage.setItem("sa.chat", chat.id);
      renderHeader(); renderTransportBanner(); renderPending(); renderComposer();
      renderComposerProvider(); renderDrawer();
      renderTranscript({ forceScroll: wasStick, newContent: !wasStick });
      return;
    }
    handleProtocolEvent(event);
  };
}

function localEntryId() { return uid("le"); }

function appendAssistantMessage(chat, content, reasoning) {
  if (!content && !reasoning) return;
  chat.transcript.push({
    id: localEntryId(), type: "message", role: "assistant",
    content: content || "", ...(reasoning ? { reasoning } : {}), created_at: Date.now() / 1000,
  });
}

function maybeNotice(chat, level, message) {
  if (!["warn", "error", "ok"].includes(level)) return false;
  const noisy = ["Saved usage to:", "LLM seems to have to an end of the task.",
    "Continuing with LLM calls until no more tool calls.", "Saved session to "];
  if (noisy.some((p) => message.startsWith(p))) return false;
  chat.transcript.push({ id: localEntryId(), type: "notice", level, message, created_at: Date.now() / 1000 });
  return true;
}

function handleProtocolEvent(event) {
  const chat = store.chat;
  if (!chat) return;
  const type = event.type;
  if (type === "ready") {
    chat.mini_session_id = event.session_id || chat.mini_session_id;
    chat.state = event.state || chat.state;
    chat.transcript = (event.transcript || []).map((e) => ({ ...e }));
    chat.queued = Array.isArray(event.queued) ? event.queued.map((e) => ({ ...e })) : [];
    chat.busy = !!event.busy;
    chat.streaming = { active: false, content: "", reasoning: "" };
    chat.status = null;
    chat.pending = [];
    chat.connected = true;
    chat.title = event.title || chat.title;
    chat.transport = event.transport || { status: "connected", message: "", detail: "" };
    store.sseDown = false;
    renderHeader(); renderTransportBanner(); renderPending(); renderComposer();
    renderComposerProvider();
    renderTranscript({ forceScroll: store.stickBottom });
    renderDrawer();
    refreshSessionsSafe();
    return;
  }
  if (type === "provider") {
    chat.provider_id = event.provider_id || null;
    renderHeader();
    renderComposerProvider();
    renderDrawer();
    refreshSessionsSafe();
    return;
  }
  if (type === "transport") {
    chat.transport = { status: event.status, message: event.message, detail: event.detail };
    if (["reconnecting", "disconnected", "error", "closed"].includes(event.status)) chat.connected = false;
    if (event.status === "connected") chat.connected = true;
    renderTransportBanner();
    renderComposer();
    renderHeader();
    return;
  }
  if (type === "user.message") {
    const content = event.content || "";
    if (content) {
      chat.transcript.push({
        id: localEntryId(), type: "message", role: "user", content,
        created_at: Date.now() / 1000,
      });
      if (!chat.title || chat.title === "New session") chat.title = collapse(content, 70);
      renderHeader();
    }
    renderTranscript({ newContent: true });
    return;
  }
  if (type === "paused") {
    chat.paused = true;
    chat.state = event.state || chat.state;
    renderHeader(); renderComposer(); renderDrawer();
    return;
  }
  if (type === "resumed") {
    chat.paused = false;
    chat.state = event.state || chat.state;
    renderHeader(); renderComposer(); renderDrawer();
    return;
  }
  if (type === "turn.start") {
    store.pendingCommand = null;
    chat.paused = false;
    chat.busy = true; chat.status = null;
    chat.streaming = { active: false, content: "", reasoning: "" };
    renderComposer();
    renderTranscript();
    return;
  }
  if (type === "assistant.delta") {
    chat.streaming.active = true;
    chat.streaming.content = (chat.streaming.content || "") + (event.text || "");
    if (!store.stickBottom) store.hasNewBelow = true;
    updateStreamingDom();
    renderComposer();
    return;
  }
  if (type === "reasoning.delta") {
    chat.streaming.active = true;
    chat.streaming.reasoning = (chat.streaming.reasoning || "") + (event.text || "");
    if (!store.stickBottom) store.hasNewBelow = true;
    updateStreamingDom();
    return;
  }
  if (type === "assistant.message") {
    const content = event.content || "";
    const reasoning = event.reasoning_content || (chat.streaming && chat.streaming.reasoning) || null;
    appendAssistantMessage(chat, content, reasoning);
    chat.streaming = { active: false, content: "", reasoning: "" };
    chat.status = null;
    renderTranscript({ newContent: true });
    return;
  }
  if (type === "tool.start") {
    if (chat.streaming && (chat.streaming.content || chat.streaming.reasoning)) {
      appendAssistantMessage(chat, chat.streaming.content || "", chat.streaming.reasoning || null);
      chat.streaming = { active: false, content: "", reasoning: "" };
      chat.status = null;
    }
    chat.transcript.push({
      id: localEntryId(), type: "tool",
      call_id: event.call_id || localEntryId(),
      name: event.name || "tool",
      params: event.params || {},
      status: "running", result: "",
      created_at: Date.now() / 1000,
    });
    renderTranscript({ newContent: true });
    return;
  }
  if (type === "tool.end") {
    const callId = event.call_id || "";
    let entry = chat.transcript.find((e) => e.type === "tool" && e.call_id === callId);
    if (!entry) {
      entry = {
        id: localEntryId(), type: "tool", call_id: callId,
        name: event.name || "tool", params: event.params || {},
        status: "running", result: "",
      };
      chat.transcript.push(entry);
    }
    entry.status = event.cancelled ? "cancelled" : (event.ok ? "ok" : "error");
    entry.result = event.result == null ? "" : String(event.result);
    entry.duration = event.duration;
    renderTranscript({ newContent: true });
    return;
  }
  if (type === "queue.updated") {
    chat.queued = Array.isArray(event.queued) ? event.queued.map((e) => ({ ...e })) : [];
    renderQueue();
    return;
  }
  if (["permission.request", "choice.request", "input.request"].includes(type)) {
    const req = { ...event, kind: type.split(".")[0] };
    chat.pending = (chat.pending || []).filter((p) => p.id !== req.id).concat([req]);
    renderPending(); renderComposer();
    return;
  }
  if (type === "request.resolved") {
    chat.pending = (chat.pending || []).filter((p) => p.id !== event.id);
    renderPending(); renderComposer();
    return;
  }
  if (type === "status") {
    chat.status = { kind: event.kind, active: !!event.active, message: event.message || "", tool: event.tool };
    updateStreamingDom();
    renderComposer();
    return;
  }
  if (type === "note") {
    const level = event.level || "info";
    const message = String(event.message || "");
    // Slash-command output arrives as info notes; collect it into a visible card.
    if (store.pendingCommand && level === "info") {
      let entry = chat.transcript.find((e) => e.id === store.pendingCommand.entryId);
      if (!entry) {
        entry = {
          id: localEntryId(), type: "panel", panel: "command",
          title: store.pendingCommand.command, lines: [],
          created_at: Date.now() / 1000,
        };
        chat.transcript.push(entry);
        store.pendingCommand.entryId = entry.id;
      }
      for (const line of message.split("\n")) entry.lines.push(line);
      renderTranscript({ newContent: true });
      return;
    }
    if (!(level === "info" && isNoisyInfo(message))) {
      chat.logs = (chat.logs || []).concat([{ level, message }]).slice(-300);
      if (store.drawerOpen) renderDrawer();
    }
    if (maybeNotice(chat, level, message)) renderTranscript({ newContent: true });
    return;
  }
  if (type === "panel") {
    chat.transcript.push({
      id: localEntryId(), type: "panel",
      panel: event.panel || "box", title: event.title || "",
      lines: event.lines || [], created_at: Date.now() / 1000,
    });
    renderTranscript({ newContent: true });
    return;
  }
  if (type === "usage") {
    chat.last_usage = { usage: event.usage || {}, llm_calls: event.llm_calls };
    return;
  }
  if (type === "state") {
    chat.state = event.state || chat.state;
    if (event.state && event.state.busy !== undefined && !chat.busy) chat.busy = !!event.state.busy;
    store.pendingCommand = null;
    renderHeader(); renderDrawer(); renderComposer();
    return;
  }
  if (type === "turn.end") {
    const cancelled = !!event.cancelled;
    let addedMessage = false;
    if (chat.streaming && (chat.streaming.content || chat.streaming.reasoning)) {
      appendAssistantMessage(chat, chat.streaming.content || "", chat.streaming.reasoning || null);
      const last = chat.transcript[chat.transcript.length - 1];
      if (last && last.type === "message") last.interrupted = true;
      addedMessage = true;
    }
    chat.streaming = { active: false, content: "", reasoning: "" };
    chat.busy = false;
    chat.paused = false;
    chat.status = null;
    chat.pending = [];
    renderTranscript({ newContent: addedMessage });
    renderPending();
    renderComposer();
    refreshSessionsSafe();
    if (cancelled) toast("Turn stopped");
    return;
  }
  if (type === "error") {
    chat.transcript.push({
      id: localEntryId(), type: "notice", level: "error",
      message: String(event.message || "protocol error"), created_at: Date.now() / 1000,
    });
    renderTranscript({ newContent: true });
    return;
  }
  if (type === "history.list") {
    const lines = (event.rows || []).map((row) => {
      if (Array.isArray(row)) return row.join("  ");
      if (row && typeof row === "object") return `${row.turn ?? ""}  ${row.what ?? ""}  history_${row.history_file ?? 0}.json#${row.index ?? 0}`;
      return String(row);
    });
    chat.transcript.push({
      id: localEntryId(), type: "panel", panel: "box",
      title: event.title || "Conversation history", lines,
      created_at: Date.now() / 1000,
    });
    renderTranscript({ newContent: true });
    return;
  }
  if (type === "history.detail") {
    const record = event.record || {};
    const lines = [`Turn ${record.turn ?? "?"} (${record.what ?? "?"})`];
    for (const msg of event.messages || []) {
      lines.push(`\n[${msg.role || "?"}]`);
      if (msg.content) lines.push(msg.content);
    }
    chat.transcript.push({
      id: localEntryId(), type: "panel", panel: "box",
      title: "History detail", lines, created_at: Date.now() / 1000,
    });
    renderTranscript({ newContent: true });
    return;
  }
  if (type === "tool.detail") {
    const result = event.result == null ? "" : String(event.result);
    const ok = !result.startsWith(("Error", "User denied", "Command refused", "Refused"));
    chat.transcript.push({
      id: localEntryId(), type: "tool", call_id: localEntryId(),
      name: event.name || "tool", params: event.params || {},
      status: result ? (ok ? "ok" : "error") : "done",
      result, created_at: Date.now() / 1000,
    });
    store.pendingCommand = null;
    renderTranscript({ newContent: true });
    return;
  }
  if (type === "shutdown") {
    return;
  }
}

// ---------------------------------------------------------------------------
// interactive mini-code command windows
// ---------------------------------------------------------------------------

function openCommandDrawer(tab) {
  if (!store.chat) return;
  store.drawerTab = tab;
  store.drawerOpen = true;
  updateRefreshTimer();
  if (tab !== "overview") refreshStateSilent();
  renderDrawer();
}

function openCommandHelpModal() {
  const groups = [
    ["Session", [
      ["/settings", "Open the session settings window"],
      ["/context", "Open the context breakdown panel"],
      ["/skills", "Show the .mini skills available to this session"],
      ["/plan", "Open the plan panel"],
      ["/todo", "Open the todo list panel"],
      ["/background", "Open the background tasks panel"],
      ["/history", "Browse recorded conversation turns"],
    ]],
    ["Chat", [
      ["/help", "Open this commands window"],
      ["/expand [n]", "Show detail of the nth most recent tool call"],
      ["/skip-plan <prompt>", "Send a prompt without generating or reviewing a plan"],
      ["/image <path>", "Stage an image for the next message"],
      ["/reset [<n>|last]", "Rewind the conversation to the end of turn n"],
      ["/clear", "Dismiss command output and notices"],
      ["/quit, /exit", "Save the session and exit"],
    ]],
  ];
  openModal(`${modalHead("mini-code commands", "Slash commands run inside mini-code. Common ones open an interactive SuperAgent window.")}
    <div class="command-window">
      ${groups.map(([title, rows]) => `<div class="command-group">
        <div class="command-group-title">${escapeHtml(title)}</div>
        ${rows.map(([command, description]) => `<div class="command-row">
          <code>${escapeHtml(command)}</code>
          <span>${escapeHtml(description)}</span>
        </div>`).join("")}
      </div>`).join("")}
    </div>
    <div class="modal-actions">
      <span class="spacer"></span>
      <button class="primary-btn" data-modal-close>Close</button>
    </div>`);
}

async function openHistoryWindow() {
  const chat = store.chat;
  if (!chat) return;
  openModal(`${modalHead("Conversation history", "Recorded turns for this mini-code session.")}
    <div id="history-window-body"><div class="modal-busy">Loading history…</div></div>
    <div class="modal-actions">
      <span class="spacer"></span>
      <button class="ghost-btn" data-modal-close>Close</button>
    </div>`, { wide: true });
  try {
    const result = await api.history(chat.id);
    const body = $("#history-window-body");
    if (!body) return;
    const rows = Array.isArray(result.rows) ? result.rows : [];
    if (!rows.length) {
      body.innerHTML = `<div class="modal-busy">No recorded turns yet.</div>`;
      return;
    }
    body.innerHTML = `<div class="history-window-list">${rows.map((row) => `<div class="history-window-row">
      <span class="history-turn">Turn ${escapeHtml(row.turn ?? "?")}</span>
      <span class="history-what">${escapeHtml(row.what || "?")}</span>
      <code>history_${escapeHtml(row.history_file ?? 0)}.json#${escapeHtml(row.index ?? 0)}</code>
    </div>`).join("")}</div>`;
  } catch (err) {
    const body = $("#history-window-body");
    if (body) body.innerHTML = `<div class="form-error">${escapeHtml(err.message)}</div>`;
  }
}

function clearCommandOutput() {
  const chat = store.chat;
  if (!chat) return false;
  const before = (chat.transcript || []).length;
  chat.transcript = (chat.transcript || []).filter((entry) =>
    !(entry.type === "panel" && entry.panel === "command")
    && !(entry.type === "notice" && (entry.level === "info" || entry.level === "ok")));
  renderTranscript();
  if ((chat.transcript || []).length !== before) toast("Command output cleared", "ok");
  return true;
}

async function handleInteractiveCommand(text) {
  const match = String(text || "").trim().match(/^\/([^\s]+)(?:\s+([\s\S]*))?$/);
  if (!match) return false;
  const name = match[1].toLowerCase();
  const arg = (match[2] || "").trim();
  if (name === "help") { openCommandHelpModal(); return true; }
  if (name === "settings") { await openSettingsModal(); return true; }
  if (name === "context") { openCommandDrawer("overview"); return true; }
  if (name === "skills") { openCommandDrawer("skills"); return true; }
  if (name === "plan") { openCommandDrawer("plan"); return true; }
  if (name === "todo") { openCommandDrawer("todos"); return true; }
  if (name === "background" || name === "bg" || name === "tasks") {
    openCommandDrawer("tasks");
    return true;
  }
  if (name === "history" && !arg) { await openHistoryWindow(); return true; }
  if (name === "clear") return clearCommandOutput();
  return false;
}

// ---------------------------------------------------------------------------
// actions
// ---------------------------------------------------------------------------

let sessionsRefreshTimeout = null;
function refreshSessionsSafe() {
  if (sessionsRefreshTimeout) clearTimeout(sessionsRefreshTimeout);
  sessionsRefreshTimeout = setTimeout(() => { loadSessions(); }, 350);
}

async function sendPromptText(text) {
  const chat = store.chat;
  if (!chat) return false;
  if (!chat.connected) { toast("Not connected to mini-code", "error"); return false; }
  // Sending is an explicit act, so return the reader to the live edge: the
  // answer they just asked for should be in view.
  pinTranscriptToBottom();
  const trimmedSlash = String(text || "").trim();
  const isSlash = trimmedSlash.startsWith("/");
  if (isSlash && await handleInteractiveCommand(trimmedSlash)) {
    return true;
  }
  if (isSlash) {
    chat.transcript.push({
      id: localEntryId(), type: "message", role: "user",
      content: trimmedSlash, created_at: Date.now() / 1000,
    });
    store.pendingCommand = { command: trimmedSlash, entryId: null };
    if (!chat.title || chat.title === "New session") {
      chat.title = collapse(trimmedSlash, 70);
      renderHeader();
    }
    renderTranscript({ newContent: true });
  }
  try {
    await api.prompt(chat.id, text);
    return true;
  } catch (err) {
    if (isSlash) store.pendingCommand = null;
    toast(err.message, "error");
    return false;
  }
}

async function submitComposer() {
  const input = els["composer-input"];
  const text = input.value;
  if (!text.trim()) return;
  if (!store.chat) {
    store.pendingDraft = text;
    openNewChatModal();
    return;
  }
  if (!store.chat.connected) { toast("Not connected to mini-code", "error"); return; }
  input.value = "";
  autoGrowInput();
  renderComposer();
  const ok = await sendPromptText(text);
  if (!ok) {
    input.value = text;
    autoGrowInput();
  }
}

async function resumeSession(session, hostId) {
  if (!session) return;
  const resolvedHostId = hostId || session.host_id;
  const host = hostById(resolvedHostId) || activeHost();
  if (!host) return;
  if (store.chat && store.chat.host_id === host.id && store.chat.mini_session_id === session.id) {
    store.showHome = false;
    renderAll();
    return;
  }
  if (store.activeHostId !== host.id) {
    store.activeHostId = host.id;
    localStorage.setItem("sa.host", host.id);
  }
  const workdir = session.allowed_dir || host.workdir || (host.kind === "ssh" ? "~" : "");
  toast("Opening session…");
  try {
    const snapshot = await api.openChat({
      host_id: host.id,
      workdir,
      resume_session_id: session.id,
      options: {},
      ready_timeout: 15,
    });
    await attachSnapshot(snapshot);
  } catch (err) {
    toast(err.message, "error");
  }
}

async function archiveSession(session, hostId) {
  if (!session) return;
  try {
    const res = await api.archiveSession(hostId, session.id, session.title || "", session.allowed_dir || "");
    store.state.archived_sessions = res.archived_sessions || [];
    renderSessions();
    if (store.showHome) renderHome();
    toast("Session archived", "ok");
  } catch (err) {
    toast(err.message, "error");
  }
}

function openArchivedModal() {
  let query = "";
  const renderList = () => {
    const container = $("#archived-list");
    if (!container) return;
    const archived = archivedSessions().slice().sort((a, b) => Number(b.archived_at || 0) - Number(a.archived_at || 0));
    if (!archived.length) {
      container.innerHTML = `<div class="modal-busy">No archived sessions.</div>`;
      return;
    }
    const needle = query.trim().toLowerCase();
    const items = archived.map((record) => {
      const host = hostById(record.host_id);
      const live = hostSessions(record.host_id).find((session) => session.id === record.id) || null;
      const title = (live && live.title) || record.title || "(untitled session)";
      const turns = Number((live && live.turns) || 0);
      const metaBits = [
        host ? host.name : record.host_id,
        live ? formatRelative(live.updated_at) : "",
        turns ? `${turns} turn${turns === 1 ? "" : "s"}` : "",
        record.archived_at ? `archived ${formatRelative(record.archived_at)}` : "",
      ].filter(Boolean);
      const haystack = `${title} ${record.id} ${record.host_id} ${host ? host.name : ""}`.toLowerCase();
      return { record, live, title, metaBits, haystack };
    }).filter((item) => !needle || item.haystack.includes(needle));
    if (!items.length) {
      container.innerHTML = `<div class="modal-busy">No archived sessions match “${escapeHtml(query.trim())}”.</div>`;
      return;
    }
    container.innerHTML = items.map(({ record, live, title, metaBits }) => `<div class="archived-row">
      <div class="archived-main">
        <div class="archived-title">${escapeHtml(title)}</div>
        <div class="archived-meta">${escapeHtml(metaBits.join(" · "))}${metaBits.length ? " · " : ""}<code>${escapeHtml(record.id)}</code></div>
      </div>
      <div class="archived-actions">
        ${live ? `<button class="ghost-btn" type="button" data-open-archived-session="${escapeHtml(record.id)}" data-open-archived-host="${escapeHtml(record.host_id)}">Open</button>` : ""}
        <button class="ghost-btn" type="button" data-unarchive-session="${escapeHtml(record.id)}" data-unarchive-host="${escapeHtml(record.host_id)}">Unarchive</button>
      </div>
    </div>`).join("");
  };
  openModal(`${modalHead("Archived sessions", "Archived sessions are hidden from the sidebar. Unarchive one to bring it back.")}
    <div class="modal-section">
      <input id="archived-search" class="input" placeholder="Search archived sessions by title, host or session ID…" autocomplete="off" spellcheck="false">
    </div>
    <div id="archived-list" class="archived-list"></div>
    <div class="modal-actions">
      <span class="spacer"></span>
      <button class="ghost-btn" data-modal-close>Done</button>
    </div>`, { wide: true });
  renderList();
  const search = $("#archived-search");
  if (search) {
    search.addEventListener("input", () => { query = search.value; renderList(); });
    if (archivedSessions().length) setTimeout(() => search.focus(), 20);
  }
  $("#archived-list").addEventListener("click", async (e) => {
    const unarchiveBtn = e.target.closest("[data-unarchive-session]");
    if (unarchiveBtn) {
      const hostId = unarchiveBtn.dataset.unarchiveHost;
      const sessionId = unarchiveBtn.dataset.unarchiveSession;
      unarchiveBtn.disabled = true;
      try {
        const res = await api.unarchiveSession(hostId, sessionId);
        store.state.archived_sessions = res.archived_sessions || [];
        renderSessions();
        renderList();
        toast("Session unarchived", "ok");
        loadSessions();
      } catch (err) {
        unarchiveBtn.disabled = false;
        toast(err.message, "error");
      }
      return;
    }
    const openBtn = e.target.closest("[data-open-archived-session]");
    if (openBtn) {
      const hostId = openBtn.dataset.openArchivedHost;
      const sessionId = openBtn.dataset.openArchivedSession;
      const live = hostSessions(hostId).find((session) => session.id === sessionId);
      if (!live) { toast("Session is not available on its host right now", "error"); return; }
      closeModal();
      resumeSession(live, hostId);
    }
  });
}

function confirmDeleteSession(session, hostId) {
  if (!session) return;
  const host = hostById(hostId);
  const title = session.title || "(new session)";
  openModal(`${modalHead("Delete session", "Permanently remove this saved session from its host.")}
    <div class="modal-section">
      <div class="delete-session-title">${escapeHtml(title)}</div>
      <div class="help">Host: ${escapeHtml(host ? host.name : hostId)} · Session: <code>${escapeHtml(session.id)}</code></div>
    </div>
    <div id="delete-session-error" class="form-error hidden"></div>
    <div class="modal-actions">
      <button class="ghost-btn" data-modal-close>Cancel</button>
      <button class="danger-btn" id="delete-session-confirm">Delete session</button>
    </div>`);
  $("#delete-session-confirm").addEventListener("click", async () => {
    const btn = $("#delete-session-confirm");
    const errBox = $("#delete-session-error");
    btn.disabled = true;
    btn.textContent = "Deleting…";
    try {
      const deleted = await api.deleteSession(hostId, session.id);
      if (deleted && Array.isArray(deleted.archived_sessions)) {
        store.state.archived_sessions = deleted.archived_sessions;
      }
      if (store.chat && store.chat.host_id === hostId && store.chat.mini_session_id === session.id) {
        closeModal();
        detachChat();
      } else {
        closeModal();
      }
      toast("Session deleted", "ok");
      loadSessions();
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
      btn.disabled = false;
      btn.textContent = "Delete session";
    }
  });
}

async function startEmptyNewChat() {
  if (!store.chat) openNewChatModal();
  else openNewChatModal();
}

function openExportSessionModal(session, hostId) {
  if (!session) return;
  const host = hostById(hostId);
  const safeHost = String(hostId || "host").replace(/[^A-Za-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "") || "host";
  const defaultHint = `~/.cache/mini/sessions/hosts/${safeHost}/workspaces/${session.id}`;
  const title = session.title || "(new session)";
  openModal(`${modalHead("Export session to Local", "Save a copy of this remote session into the Local host's sessions.")}
    <div class="modal-section">
      <div class="delete-session-title">${escapeHtml(title)}</div>
      <div class="help">Source: ${escapeHtml(host ? host.name : hostId)}${host && host.ssh_target ? " (" + escapeHtml(host.ssh_target) + ")" : ""} · Session: <code>${escapeHtml(session.id)}</code></div>
    </div>
    <div class="modal-section">
      <label class="field-label" for="export-workdir">Local working directory (optional)</label>
      <input id="export-workdir" class="input mono" value="" placeholder="${escapeHtml(defaultHint)}">
      <div class="help">Session files are saved under <code>~/.cache/mini/sessions/hosts/${escapeHtml(safeHost)}/${escapeHtml(session.id)}</code>. Leave blank to use the default per-host workspace above, or enter an existing local directory.</div>
    </div>
    <div id="export-error" class="form-error hidden"></div>
    <div class="modal-actions">
      <span class="spacer"></span>
      <button class="ghost-btn" data-modal-close>Cancel</button>
      <button class="primary-btn" id="export-confirm">Export to Local</button>
    </div>`);
  const input = $("#export-workdir");
  if (input) setTimeout(() => input.focus(), 20);
  $("#export-confirm").addEventListener("click", async () => {
    const btn = $("#export-confirm");
    const errBox = $("#export-error");
    errBox.classList.add("hidden");
    btn.disabled = true;
    btn.textContent = "Exporting…";
    try {
      const workdir = $("#export-workdir").value.trim();
      await api.exportSession(hostId, session.id, workdir);
      store.collapsedHosts.delete("local");
      localStorage.setItem("sa.collapsedHosts", JSON.stringify([...store.collapsedHosts]));
      closeModal();
      toast("Session exported to Local", "ok");
      loadSessions();
    } catch (err) {
      errBox.textContent = err.message;
      errBox.classList.remove("hidden");
      btn.disabled = false;
      btn.textContent = "Export to Local";
    }
  });
}

// ---------------------------------------------------------------------------
// dynamic SSH askpass prompts
// ---------------------------------------------------------------------------

let askpassPrompts = [];
let askpassRenderedId = null;
let askpassPollBusy = false;

async function pollAskpass() {
  if (askpassPollBusy) return;
  askpassPollBusy = true;
  try {
    const data = await api.sshPending();
    askpassPrompts = data.prompts || [];
    renderAskpass();
  } catch { /* server may be restarting */ }
  finally {
    askpassPollBusy = false;
  }
}

function renderAskpass() {
  const container = els["askpass-host"];
  if (!container) return;
  if (!askpassPrompts.length) {
    container.classList.add("hidden");
    container.innerHTML = "";
    askpassRenderedId = null;
    return;
  }
  const req = askpassPrompts[0];
  if (askpassRenderedId === req.id && container.querySelector("[data-askpass-id]")) {
    container.classList.remove("hidden");
    return;
  }
  askpassRenderedId = req.id;
  const requestingHost = req.host_id ? hostById(req.host_id) : null;
  container.classList.remove("hidden");
  container.innerHTML = `<div class="askpass-card" data-askpass-id="${escapeHtml(req.id)}">
    <div class="askpass-title"><span class="askpass-tag">SSH</span> Authentication required${requestingHost ? " · " + escapeHtml(requestingHost.name) : ""}</div>
    <div class="askpass-prompt">${escapeHtml(req.prompt || "Password:")}</div>
    <input id="askpass-input" class="input" type="${req.rememberable ? "password" : "text"}" autocomplete="off" placeholder="Enter response">
    ${req.rememberable ? `<label class="askpass-remember"><input id="askpass-remember" type="checkbox" checked> Remember password for this host</label>` : ""}
    <div class="askpass-actions">
      <button class="ghost-btn" id="askpass-cancel" type="button">Cancel</button>
      <button class="primary-btn" id="askpass-submit" type="button">Continue</button>
    </div>
  </div>`;
  const input = $("#askpass-input");
  if (input) {
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        submitAskpass(req.id, false);
      }
    });
    setTimeout(() => input.focus(), 20);
  }
  const cancel = $("#askpass-cancel");
  if (cancel) cancel.addEventListener("click", () => submitAskpass(req.id, true));
  const submit = $("#askpass-submit");
  if (submit) submit.addEventListener("click", () => submitAskpass(req.id, false));
}

async function submitAskpass(promptId, cancelled) {
  const input = $("#askpass-input");
  const remember = $("#askpass-remember");
  const value = cancelled ? null : (input ? input.value : "");
  if (!cancelled && !value) { if (input) input.focus(); return; }
  for (const id of ["askpass-submit", "askpass-cancel"]) {
    const button = $(`#${id}`);
    if (button) button.disabled = true;
  }
  try {
    await api.sshRespond(promptId, value, !!(remember && remember.checked));
    askpassRenderedId = null;
    askpassPrompts = askpassPrompts.filter((prompt) => prompt.id !== promptId);
    renderAskpass();
    pollAskpass();
  } catch (err) {
    toast(err.message, "error");
    askpassRenderedId = null;
    renderAskpass();
  }
}

// ---------------------------------------------------------------------------
// global event wiring
// ---------------------------------------------------------------------------

function renderAll({ scroll = false } = {}) {
  applyTheme();
  renderSessions();
  renderHeader();
  renderTransportBanner();
  renderTranscript({ forceScroll: scroll });
  renderPending();
  renderComposer();
  renderComposerProvider();
  renderWorkspaceView();
  renderDrawer();
}

function sidebarIsNarrow() {
  return window.matchMedia("(max-width: 1040px)").matches;
}

function syncSidebarUi() {
  const sidebar = els["sidebar"];
  if (!sidebar) return;
  const narrow = sidebarIsNarrow();
  const visible = narrow
    ? sidebar.classList.contains("open")
    : !sidebar.classList.contains("collapsed");
  const openBtn = els["sidebar-open"];
  if (openBtn) openBtn.classList.toggle("hidden", visible);
  const scrim = els["sidebar-scrim"];
  if (scrim) scrim.classList.toggle("hidden", !(narrow && sidebar.classList.contains("open")));
}

function openSidebar() {
  const sidebar = els["sidebar"];
  sidebar.classList.remove("collapsed");
  if (sidebarIsNarrow()) {
    sidebar.classList.add("open");
  } else {
    sidebar.classList.remove("open");
  }
  syncSidebarUi();
}

function closeSidebar() {
  const sidebar = els["sidebar"];
  sidebar.classList.remove("open");
  if (!sidebarIsNarrow()) sidebar.classList.add("collapsed");
  syncSidebarUi();
}

function toggleSidebar() {
  const sidebar = els["sidebar"];
  if (sidebarIsNarrow()) {
    if (sidebar.classList.contains("open")) closeSidebar();
    else openSidebar();
    return;
  }
  if (sidebar.classList.contains("collapsed")) openSidebar();
  else closeSidebar();
}

function bindEvents() {
  els["brand-home"].addEventListener("click", goHome);
  els["home-view"].addEventListener("click", (e) => {
    const btn = e.target.closest("[data-home-action]");
    if (!btn || btn.disabled) return;
    const action = btn.dataset.homeAction;
    if (action === "new-chat") openNewChatModal();
    else if (action === "open-session") { store.showHome = false; renderAll(); }
    else if (action === "session-settings") {
      if (store.chat) openSettingsModal();
      else toast("Start or open a session first");
    }
    else if (action === "providers") openProvidersModal();
    else if (action === "hosts") openHostsModal();
    else if (action === "update") openUpdateModal();
    else if (action === "theme") openAppearanceModal();
  });
  els["new-chat-btn"].addEventListener("click", () => openNewChatModal());
  els["hosts-btn"].addEventListener("click", () => openHostsModal());
  els["archived-btn"].addEventListener("click", () => openArchivedModal());
  els["refresh-sessions"].addEventListener("click", () => loadSessions());
  els["settings-btn"].addEventListener("click", () => openSettingsModal());
  els["providers-btn"].addEventListener("click", () => openProvidersModal());
  els["update-btn"].addEventListener("click", () => openUpdateModal());
  els["theme-toggle"].addEventListener("click", () => openAppearanceModal());
  els["about-btn"].addEventListener("click", () => openAboutModal());
  els["drawer-toggle"].addEventListener("click", () => {
    if (!store.chat) return;
    if (!store.drawerOpen) store.drawerTab = "overview";
    store.drawerOpen = !store.drawerOpen;
    updateRefreshTimer();
    renderDrawer();
  });
  els["drawer-close"].addEventListener("click", () => {
    store.drawerOpen = false;
    updateRefreshTimer();
    renderDrawer();
  });
  els["drawer-refresh"].addEventListener("click", () => refreshStateSilent());
  els["drawer-tabs"].addEventListener("click", (e) => {
    const tab = e.target.closest("[data-tab]");
    if (!tab) return;
    store.drawerTab = tab.dataset.tab;
    if (tab.dataset.tab !== "overview") refreshStateSilent();
    renderDrawer();
  });
  els["sidebar-close"].addEventListener("click", closeSidebar);
  els["sidebar-open"].addEventListener("click", openSidebar);
  els["sidebar-scrim"].addEventListener("click", closeSidebar);
  els["sessions-list"].addEventListener("click", (e) => {
    if (e.target.closest("[data-open-archived]")) {
      openArchivedModal();
      return;
    }
    const archiveBtn = e.target.closest("[data-archive-session]");
    if (archiveBtn) {
      const hostId = archiveBtn.dataset.archiveHost;
      const session = hostSessions(hostId).find((s) => s.id === archiveBtn.dataset.archiveSession);
      if (session) archiveSession(session, hostId);
      return;
    }
    const exportBtn = e.target.closest("[data-export-session]");
    if (exportBtn) {
      const hostId = exportBtn.dataset.exportHost;
      const session = hostSessions(hostId).find((s) => s.id === exportBtn.dataset.exportSession);
      if (session) openExportSessionModal(session, hostId);
      return;
    }
    const deleteBtn = e.target.closest("[data-delete-session]");
    if (deleteBtn) {
      const hostId = deleteBtn.dataset.deleteHost;
      const session = hostSessions(hostId).find((s) => s.id === deleteBtn.dataset.deleteSession);
      if (session) confirmDeleteSession(session, hostId);
      return;
    }
    const toggle = e.target.closest("[data-toggle-host]");
    if (toggle) {
      toggleHostGroup(toggle.dataset.toggleHost);
      return;
    }
    const item = e.target.closest("[data-session-id]");
    if (!item) return;
    const hostId = item.dataset.hostId;
    const session = hostSessions(hostId).find((s) => s.id === item.dataset.sessionId);
    resumeSession(session, hostId);
  });
  els["transcript"].addEventListener("click", (e) => {
    const suggest = e.target.closest("[data-suggest]");
    if (suggest) {
      els["composer-input"].value = suggest.dataset.suggest;
      autoGrowInput(); renderComposer(); els["composer-input"].focus();
      return;
    }
    if (e.target.closest('[data-action="new-chat"]')) { openNewChatModal(); return; }
    const copy = e.target.closest(".copy-code");
    if (copy) {
      const code = copy.parentElement.querySelector("code");
      copyText(code ? code.textContent : "");
      return;
    }
    const toggle = e.target.closest("[data-tool-toggle]");
    if (toggle) {
      const callId = toggle.dataset.toolToggle;
      if (store.openTools.has(callId)) store.openTools.delete(callId);
      else store.openTools.add(callId);
      const card = toggle.closest(".tool-card");
      if (card) card.classList.toggle("open");
    }
  });
  els["transcript"].addEventListener("scroll", () => {
    const t = els["transcript"];
    store.transcriptScrollTop = t.scrollTop;
    // Re-derive the pin from the real distance to the bottom. This survives
    // content growing or shrinking under the reader, which made the old
    // "did scrollTop move up since last time" test drift.
    if (transcriptIsPinned(t)) {
      store.stickBottom = true;
      store.hasNewBelow = false;
    } else {
      store.stickBottom = false;
    }
    updateJumpLatest();
  }, { passive: true });
  // Detach the moment the wheel goes up, so a token arriving in the same frame
  // cannot drag the viewport back down before the scroll handler runs.
  els["transcript"].addEventListener("wheel", (event) => {
    if (event.deltaY < 0 && transcriptCanScroll(els["transcript"])) unpinTranscript();
  }, { passive: true });
  // Keep a pinned viewport pinned when the pane itself resizes (drawer, window,
  // composer growth) rather than only when new output arrives.
  if (typeof ResizeObserver === "function") {
    new ResizeObserver(() => {
      const t = els["transcript"];
      if (store.stickBottom && transcriptDistanceFromBottom(t) > 0) {
        t.scrollTop = t.scrollHeight;
        store.transcriptScrollTop = t.scrollTop;
      }
    }).observe(els["transcript"]);
  }
  els["jump-latest"].addEventListener("click", () => {
    pinTranscriptToBottom();
  });
  els["pending-host"].addEventListener("click", (e) => {
    const btn = e.target.closest("[data-respond]");
    if (!btn) return;
    const card = btn.closest("[data-request]");
    respondPending(btn.dataset.respond, card);
  });
  els["pending-host"].addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.matches("[data-input-field]")) {
      e.preventDefault();
      const card = e.target.closest("[data-request]");
      respondPending("input", card);
    }
  });
  els["composer-input"].addEventListener("input", () => { renderComposer(); });
  els["composer-input"].addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      submitComposer();
    }
  });
  els["composer-provider-select"].addEventListener("change", (e) => {
    if (e.target.value) applyProviderToChat(e.target.value);
    else renderComposerProvider();
  });
  els["composer-provider-refresh"].addEventListener("click", () => {
    refreshProvidersWithButton(els["composer-provider-refresh"]);
  });
  els["send-btn"].addEventListener("click", submitComposer);
  els["stop-btn"].addEventListener("click", async () => {
    if (!store.chat) return;
    try { await api.cancel(store.chat.id); toast("Stopping…"); }
    catch (err) { toast(err.message, "error"); }
  });
  els["transport-banner"].addEventListener("click", async (e) => {
    const action = e.target.closest("[data-banner-action]");
    if (!action || !store.chat) return;
    if (action.dataset.bannerAction === "reconnect") {
      action.disabled = true;
      try { await api.reconnect(store.chat.id); }
      catch (err) { toast(err.message, "error"); action.disabled = false; }
    }
  });
  els["modal-backdrop"].addEventListener("click", (e) => {
    if (e.target === els["modal-backdrop"] || e.target.closest("[data-modal-close]")) {
      closeModal();
    }
  });
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (!els["modal-backdrop"].classList.contains("hidden")) { closeModal(); return; }
      if (store.drawerOpen) { store.drawerOpen = false; updateRefreshTimer(); renderDrawer(); return; }
      if (els["sidebar"].classList.contains("open")) {
        closeSidebar();
        return;
      }
      return;
    }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      openNewChatModal();
      return;
    }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "b") {
      e.preventDefault();
      toggleSidebar();
    }
  });
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("Copied", "ok");
    return;
  } catch { /* fall through */ }
  const area = document.createElement("textarea");
  area.value = text;
  area.style.position = "fixed"; area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  try { document.execCommand("copy"); toast("Copied", "ok"); }
  catch { toast("Copy failed", "error"); }
  area.remove();
}

function showTokenError() {
  document.body.innerHTML = `<div style="max-width:520px;margin:14vh auto;padding:24px;font-family:var(--font-sans);color:var(--text)">
    <h1 style="font-size:20px;margin:0 0 10px">SuperAgent needs a launch token</h1>
    <p style="color:var(--muted);line-height:1.6">Open the URL printed by <code>superagent --server-only</code> (it includes <code>?token=…</code>), or launch SuperAgent from its desktop entry point.</p>
  </div>`;
}

// A new install starts with an empty localStorage; adopt the theme, host
// groups and new-session defaults the server kept in config.json "ui".
function adoptStoredPreferences() {
  const ui = (store.state && store.state.ui) || {};
  let touchedTheme = false;
  if (!localStorage.getItem("sa.theme") && ui.theme) {
    if (THEMES.some((theme) => theme.id === ui.theme)) { store.theme = ui.theme; touchedTheme = true; }
  }
  if (!localStorage.getItem("sa.collapsedHosts") && Array.isArray(ui.collapsedHosts)) {
    store.collapsedHosts = new Set(ui.collapsedHosts);
    localStorage.setItem("sa.collapsedHosts", JSON.stringify(ui.collapsedHosts));
  }
  if (!localStorage.getItem("sa.options") && ui.newSessionOptions
      && typeof ui.newSessionOptions === "object") {
    localStorage.setItem("sa.options", JSON.stringify(ui.newSessionOptions));
  }
  if (touchedTheme) applyTheme();
}

async function boot() {
  cacheEls();
  applyTheme();
  bindEvents();
  syncSidebarUi();
  window.addEventListener("resize", syncSidebarUi);
  if (!TOKEN) { showTokenError(); return; }
  try {
    store.state = await api.state();
  } catch (err) {
    toast(`Could not reach SuperAgent server: ${err.message}`, "error");
    return;
  }
  els["app-version"].textContent = `v${store.state.version || ""}`;
  adoptStoredPreferences();
  const savedHost = localStorage.getItem("sa.host");
  store.activeHostId = hosts().some((h) => h.id === savedHost)
    ? savedHost
    : (store.state.last_host && hosts().some((h) => h.id === store.state.last_host)
      ? store.state.last_host : (hosts()[0] ? hosts()[0].id : null));
  renderAll();
  loadSessions();
  const savedChat = localStorage.getItem("sa.chat");
  if (savedChat) {
    try {
      const snapshot = await api.chat(savedChat);
      await attachSnapshot(snapshot);
    } catch {
      localStorage.removeItem("sa.chat");
    }
  }
  // A chat id only lives as long as the server process, and a new install has
  // no localStorage at all: fall back to the session record the server keeps
  // in the cache dir, so the user lands back in the session they were in.
  if (!store.chat) {
    const last = store.state.last_session;
    if (last && last.session_id) {
      await resumeSession({
        id: last.session_id,
        host_id: last.host_id,
        allowed_dir: last.workdir,
        title: last.title,
      }, last.host_id);
    }
  }
  // Dynamic SSH authentication/challenge prompts while the app is open.
  pollAskpass();
  setInterval(pollAskpass, 900);
  // Refresh sessions when the window regains focus.
  window.addEventListener("focus", () => { if (store.activeHostId) refreshSessionsSafe(); });
  // Quietly check PyPI once at startup for an update badge.
  api.updateInfo().then((info) => {
    if (!info.error) setUpdateButtonState(info);
  }).catch(() => {});
}

boot();
