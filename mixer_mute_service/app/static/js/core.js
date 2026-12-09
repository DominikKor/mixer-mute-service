// Mixer Mute Service UI (core.js): Shared state, build id, per-device storage, fader values,
// requests to the service (api, act), toasts, HTML escaping.
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.

const $ = (id) => document.getElementById(id);
// LAST_STATE is what the page shows (may carry optimistic changes);
// CONFIRMED_STATE is the last /state the service actually returned.
let LAST_STATE = { channels: {}, enabled: true, mixer_connected: false };
let CONFIRMED_STATE = LAST_STATE;
let STATE_STALE = false;      // the last /state request failed
let SERVICE_ENABLED = null;   // sending enabled (from /health); null = unknown
// The release build writes its id into index.html (meta mixer-build).
const UI_BUILD_ID = (document.querySelector('meta[name="mixer-build"]') || {}).content || "dev";
let PERSONS_BOOTSTRAPPED = false;

function resolvedBuildId() {
  // The release build replaces the placeholder everywhere in index.html, so a
  // comparison with the placeholder text would always match: check the
  // release format (yyyyMMdd-HHmmss-<commit>) instead.
  return /^\d{8}-\d{6}-\w+$/.test(UI_BUILD_ID) ? UI_BUILD_ID : "dev";
}

// Which version runs: a release carries "yyyyMMdd-HHmmss-<commit>" (written
// by build-release.ps1); "dev" means the service runs straight from the
// source code (tests), not from an installed release.
function showBuildId() {
  const id = resolvedBuildId();
  const el = $("txt-build");
  const m = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})\d{2}-(\w+)$/.exec(id);
  if (m) {
    el.textContent = `Stand ${m[3]}.${m[2]}. ${m[4]}:${m[5]}`;
    el.title = `Installiertes Release vom ${m[3]}.${m[2]}.${m[1]} ${m[4]}:${m[5]}, Commit ${m[6]}`;
  } else if (id === "dev") {
    el.textContent = "Teststand";
    el.title = "Läuft direkt aus dem Quellcode, nicht aus einem installierten Release";
  } else {
    el.textContent = `Stand ${id}`;
    el.title = `Build ${id}`;
  }
}

// localStorage may be unavailable (private mode, storage full, blocked): the
// page then works without it. Everything per device goes through these.
function storeGet(key) {
  try { return localStorage.getItem(key); } catch (_) { return null; }
}
function storeSet(key, value) {
  try { localStorage.setItem(key, value); } catch (_) {}
}
function storeRemove(key) {
  try { localStorage.removeItem(key); } catch (_) {}
}

function applyBuildMigrations() {
  const key = "mixer_ui_build_id";
  const cur = resolvedBuildId();
  const prev = storeGet(key);
  if (prev === cur) return;
  // Channel names are local-only overrides; clear stale values after updates
  // so server-configured names are visible on every device by default.
  storeRemove("mixer_channel_names");
  storeSet(key, cur);
}

// ---- Channel custom names (localStorage) --------------------------------

function loadChannelNames() {
  try { return JSON.parse(storeGet("mixer_channel_names") || "{}"); } catch { return {}; }
}
function saveChannelNames(names) { storeSet("mixer_channel_names", JSON.stringify(names)); }

function getChannelDisplayName(ch, serverName) {
  const names = loadChannelNames();
  return names[String(ch)] || serverName || `Channel ${ch}`;
}

// ---- Fader values -------------------------------------------------------
// The mixer encodes a fader as a little-endian float32 position from 0 (-inf,
// bottom) to 1000 (top). The dB law below is inferred from captures (it matches
// a Behringer-X32-style curve: 750 ~ 0 dB, 1000 = +10 dB) and is only used for
// display -- what is sent is always the position.

const FADER_MAX = 1000;
// Labels below -30 dB crowd together on this law, so the scale jumps to -50.
const FADER_TICKS = [10, 5, 0, -5, -10, -20, -30, -50, -Infinity];

function isValidFaderHex(v) {
  return typeof v === "string" && /^[0-9a-f]{8}$/i.test(v);
}

function faderHexToValue(hex) {
  if (!isValidFaderHex(hex)) return null;
  const dv = new DataView(new ArrayBuffer(4));
  for (let i = 0; i < 4; i++) dv.setUint8(i, parseInt(hex.substr(i * 2, 2), 16));
  const v = dv.getFloat32(0, true);
  return Number.isFinite(v) && v >= 0 && v <= FADER_MAX ? v + 0 : null;
}

function faderValueToHex(value) {
  const dv = new DataView(new ArrayBuffer(4));
  dv.setFloat32(0, value, true);
  let out = "";
  for (let i = 0; i < 4; i++) out += dv.getUint8(i).toString(16).padStart(2, "0");
  return out;
}

function faderToDb(value) {
  const f = value / FADER_MAX;
  if (f <= 0) return -Infinity;
  if (f >= 0.5) return 40 * f - 30;
  if (f >= 0.25) return 80 * f - 50;
  if (f >= 0.0625) return 160 * f - 70;
  return 480 * f - 90;
}

function dbToFader(db) {
  let f;
  if (db <= -90) f = 0;
  else if (db >= -10) f = (db + 30) / 40;
  else if (db >= -30) f = (db + 50) / 80;
  else if (db >= -60) f = (db + 70) / 160;
  else f = (db + 90) / 480;
  return Math.max(0, Math.min(FADER_MAX, f * FADER_MAX));
}

function formatDb(value) {
  if (value === null || value === undefined) return "—";
  const db = faderToDb(value);
  if (db === -Infinity) return "−∞";
  const r = Math.round(db * 10) / 10;
  return (r > 0 ? "+" : r < 0 ? "−" : "") + Math.abs(r).toFixed(1) + " dB";
}

// ---- Shared helpers: talking to the service, messages, escaping ----------

// Never throws: a network error comes back like a failed request
// (status 0), so every caller handles both the same way. data is always an
// object or an array. A request that gets no answer within ``timeout`` ms is
// given up (a hanging request would otherwise freeze whatever waits for it).
// Two GETs of the same path at the same time share one request.
const API_TIMEOUT_MS = 10000;

const API_GETS = new Map();

function api(method, path, body, { timeout = API_TIMEOUT_MS } = {}) {
  if (method !== "GET" || body !== undefined) return apiRequest(method, path, body, timeout);
  if (!API_GETS.has(path)) {
    API_GETS.set(path, apiRequest(method, path, body, timeout).finally(() => API_GETS.delete(path)));
  }
  // Each caller gets its own copy: some edit the data they receive.
  return API_GETS.get(path).then(r => ({ ...r, data: structuredCloneSafe(r.data) }));
}

function structuredCloneSafe(data) {
  try { return structuredClone(data); } catch (_) { return JSON.parse(JSON.stringify(data)); }
}

async function apiRequest(method, path, body, timeout) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout);
  const opt = { method, headers: {}, signal: ctrl.signal };
  if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  try {
    let res;
    try {
      res = await fetch(path, opt);
    } catch (_) {
      const reason = ctrl.signal.aborted ? "service did not answer in time" : "service unreachable";
      return { ok: false, status: 0, data: { reason } };
    }
    let data = {};
    try { data = await res.json(); } catch (_) {}
    if (data === null || typeof data !== "object") data = {};
    return { ok: res.ok, status: res.status, data };
  } finally {
    clearTimeout(timer);
  }
}

// Report the outcome of a control/CRUD action, then refresh. Returns whether
// the service accepted it.
async function act(method, path, body, label, options) {
  const r = await api(method, path, body, options);
  const ok = r.ok && r.data.ok !== false;
  if (ok) {
    toast(`${label}: ausgeführt`, true);
    // Done, but not quite as set up (e.g. on one monitor of several: an older display agent).
    if (r.data.warning) toast(`${label}: ${r.data.warning}`, false);
  } else {
    // The service's reasons in German (js/mixer-lock.js); others as they are.
    const reason = r.data.reason ? mixerReasonText(r.data.reason) : `HTTP ${r.status}`;
    const details = mixerReasonDetails(r.data.details);
    toast(`${label}: ${reason}${details ? " — " + details : ""}`, false);
  }
  await refresh();
  return ok;
}

// Toasts: a message on the console display, bottom right. A tap takes it away
// (it may sit over a key); an error stays longer than a confirmation, a long
// text longer than a short one; the same message again counts up instead of
// piling up; at most TOAST_MAX at once.
//
// Three kinds: true = "ok" (done: green dot), false = "err" (did not work: red,
// stays longest), "info" (a hint, nothing went wrong: neutral, e.g. "Kein
// Punkt davor").
const TOAST_MAX = 4;
const TOAST_BASE_MS = { ok: 3500, info: 5000, err: 7000 };
function toastKind(ok) {
  return ok === "info" ? "info" : ok ? "ok" : "err";
}
function toastLifetime(msg, ok) {
  return TOAST_BASE_MS[toastKind(ok)] + (String(msg).length > 80 ? 3000 : 0);
}

// The toasts sit in the browser's top layer (popover), so that one made while a
// modal window is open (a settings dialog, the Hilfe) is not hidden under its
// backdrop. Shown again with every new toast to lie above a window opened
// since; without popover support they simply stay on the page.
function raiseToasts(wrap) {
  if (!wrap.showPopover) return;
  try {
    if (wrap.matches(":popover-open")) wrap.hidePopover();
    if (wrap.children.length) wrap.showPopover();
  } catch (_) { /* no popover: the toasts stay where they are */ }
}

function dismissToast(el) {
  clearTimeout(el._timer);
  const wrap = el.parentElement;
  el.remove();
  if (wrap && !wrap.children.length && wrap.showPopover) {
    try { wrap.hidePopover(); } catch (_) {}
  }
}

function toast(msg, ok = true) {  // ok: true, false or "info" (see above)
  if (typeof placeToasts === "function") placeToasts();  // js/dialogs.js: inside an open modal dialog too (browsers without popover)
  const wrap = $("toasts");
  const kind = toastKind(ok);
  const same = [...wrap.children].find(el => el.dataset.msg === msg && el.classList.contains(kind));
  const el = same || document.createElement("div");
  if (same) {
    const count = (Number(el.dataset.count) || 1) + 1;
    el.dataset.count = String(count);
    el.querySelector(".toast-count").textContent = `×${count}`;
    el.querySelector(".toast-count").hidden = false;
    clearTimeout(el._timer);
  } else {
    el.className = "toast " + kind;
    el.dataset.msg = msg;
    el.setAttribute("role", kind === "err" ? "alert" : "status");
    el.title = "Antippen zum Schließen";
    const text = document.createElement("span");
    text.className = "toast-text";
    text.textContent = msg;
    const count = document.createElement("span");
    count.className = "toast-count";
    count.hidden = true;
    el.append(text, count);
    el.addEventListener("click", () => dismissToast(el));
    wrap.appendChild(el);
    while (wrap.children.length > TOAST_MAX) dismissToast(wrap.firstElementChild);
  }
  el._timer = setTimeout(() => dismissToast(el), toastLifetime(msg, ok));
  raiseToasts(wrap);
}

function escapeHtml(s) { return s.replace(/[&<>"']/g, m => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m])); }

function escapeAttr(s) { return escapeHtml(s); }
