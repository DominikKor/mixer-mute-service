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

// Write to the page only what is different. The polls draw the same state over
// and over; writing an equal text, title or class again still makes the
// browser style, lay out and paint (and wakes every observer).
function put(el, prop, value) {
  const now = el[prop];
  const next = typeof now === "boolean" ? !!value : typeof now === "string" ? String(value) : value;
  if (now !== next) el[prop] = next;
}
function putAttr(el, name, value) {
  if (el.getAttribute(name) !== String(value)) el.setAttribute(name, String(value));
}
function putStyle(el, name, value) {
  if (el.style.getPropertyValue(name) !== value) el.style.setProperty(name, value);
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
// Two GETs of the same path at the same time share one request; one that
// started before an action finished is not shared with a caller after it (it
// may still carry the state from before).
//
// The browser opens at most six connections to the service. So that a press
// never waits behind the polls, requests a poll starts (apiBackground, see
// poll() in js/app.js) go through a small queue, while everything else (keys,
// dialogs) starts at once:
// - a poll starts only while fewer than API_POLL_MAX requests are on the way
//   (with the Bible's long poll that leaves a connection free for a press);
// - the live state (API_LIVE) goes first and always finds a place: the other
//   polls take API_POLL_OTHERS places, one more after API_POLL_WAIT_MS;
// - while an action is on the way the other polls wait, but never longer than
//   API_POLL_WAIT_MS;
// - a press that would find every connection taken (a slow service, the reads
//   after the press before) ends reads on the way; they are asked again when
//   there is room. The mixer's state is never ended, any other read once;
// - a GET fails when its timeout is over since it was asked for, whatever it
//   spent that time with.
const API_TIMEOUT_MS = 10000;
const API_POLL_MAX = 4;
const API_POLL_OTHERS = 2;
const API_POLL_WAIT_MS = 800;
const API_CONNECTIONS = 5;   // the browser's six without the Bible's long poll
const API_LIVE = new Set(["/state", "/health", "/program/status", "/songs/live"]);
const API_VITAL = new Set(["/state", "/health"]);   // the locks depend on them

const API_GETS = new Map();   // path -> {promise, start (null: already sent)}
const API_LOAD = { background: false, queue: [], live: 0, others: 0, key: 0, actions: 0, timer: null,
  open: 0, leaving: 0, running: new Set() };   // requests on the way; those being ended; the reads

// Run a poll: the GETs it starts (before its first await) are polls.
function apiBackground(fn) {
  const before = API_LOAD.background;
  API_LOAD.background = true;
  try { return fn(); } finally { API_LOAD.background = before; }
}

// May this waiting poll start now? Pure.
function apiPollMayStart(live, waitedMs, load, vital = false) {
  if (load.open - load.leaving >= (vital ? API_CONNECTIONS : API_POLL_MAX)) return false;
  if (live) return true;
  const waited = waitedMs >= API_POLL_WAIT_MS;
  if (load.actions > 0 && !waited) return false;
  return load.others < API_POLL_OTHERS + (waited ? 1 : 0);
}

function apiPump() {
  const now = Date.now();
  // The live state first, then in the order they came.
  for (const live of [true, false]) {
    for (const job of API_LOAD.queue.filter(entry => entry.live === live)) {
      if (apiPollMayStart(live, now - job.at, API_LOAD, job.vital)) job.start(true);
    }
  }
  clearTimeout(API_LOAD.timer);
  API_LOAD.timer = API_LOAD.queue.some(job => now - job.at < API_POLL_WAIT_MS)
    ? setTimeout(apiPump, API_POLL_WAIT_MS / 4) : null;
}

// Every request goes through here, so that it is known how many are open.
function apiSend(method, path, body, timeout, ctrl) {
  API_LOAD.open++;
  return apiRequest(method, path, body, timeout, ctrl).finally(() => { API_LOAD.open--; });
}

// Before a key's request is sent: a connection for it. Reads on the way give
// way (first the other polls, then the live state, for an action also a key's
// own reads) and are asked again. Never ended: what was sent to change
// something, the mixer's state (API_VITAL), and a read that gave way before,
// so that quick presses cannot keep any of them from getting its answer.
// Returns whether there is room.
function apiMakeRoom(lanes) {
  for (const lane of lanes) {
    for (const job of [...API_LOAD.running].filter(entry => entry.lane === lane && !entry.vital && !entry.gaveWay)) {
      if (API_LOAD.open - API_LOAD.leaving < API_CONNECTIONS) return true;
      API_LOAD.running.delete(job);
      API_LOAD.leaving++;
      job.again = job.gaveWay = true;
      job.ctrl.abort();
    }
  }
  return API_LOAD.open - API_LOAD.leaving < API_CONNECTIONS;
}

function apiGet(path, timeout) {
  const entry = { promise: null, start: null };
  const plain = path.split("?")[0];
  const job = { live: API_LIVE.has(plain), vital: API_VITAL.has(plain), at: Date.now(),
    start: null, ctrl: null, again: false, gaveWay: false, lane: null };
  const leaveQueue = () => {
    entry.start = null;
    const at = API_LOAD.queue.indexOf(job);
    if (at >= 0) API_LOAD.queue.splice(at, 1);
  };
  const wait = () => {
    entry.start = job.start;
    API_LOAD.queue.push(job);
  };
  let settled = false;
  entry.promise = new Promise(resolve => {
    const settle = result => {
      if (settled) return;
      settled = true;
      clearTimeout(deadline);
      if (API_GETS.get(path) === entry) API_GETS.delete(path);
      resolve(result);
    };
    // One deadline from the moment it is asked for, in the queue or sent or
    // sent again: the locks and the notice of a service that hangs depend on
    // a read failing in time (refreshState in js/app.js).
    const deadline = setTimeout(() => {
      leaveQueue();
      settle({ ok: false, status: 0, data: { reason: "service did not answer in time" } });
      if (job.ctrl) job.ctrl.abort();
      apiPump();
    }, timeout);
    // counted: as a poll; otherwise a key wants the data now.
    job.start = async counted => {
      leaveQueue();
      const lane = job.lane = !counted ? "key" : job.live ? "live" : "others";
      job.ctrl = new AbortController();
      API_LOAD[lane]++;
      API_LOAD.running.add(job);
      const result = await apiSend("GET", path, undefined, timeout, job.ctrl);
      API_LOAD[lane]--;
      API_LOAD.running.delete(job);
      const again = job.again;   // gave way to an action
      if (again) {
        job.again = false;
        API_LOAD.leaving--;
      }
      if (!again) settle(result);
      else if (!settled) {   // once more, a key's read before the polls
        if (lane === "key") job.live = true;
        wait();
      }
      apiPump();
    };
  });
  API_GETS.set(path, entry);
  if (API_LOAD.background) {
    wait();
    apiPump();
  } else if (apiMakeRoom(["others", "live"])) {
    job.start(false);
  } else {   // only presses and their reads on the way: next in line
    job.live = true;
    wait();
  }
  return entry;
}

async function apiAction(method, path, body, timeout) {
  API_LOAD.actions++;
  apiMakeRoom(["others", "live", "key"]);
  try {
    return await apiSend(method, path, body, timeout);
  } finally {
    API_LOAD.actions--;
    for (const [key, entry] of API_GETS) if (!entry.start) API_GETS.delete(key);
    apiPump();
  }
}

function api(method, path, body, { timeout = API_TIMEOUT_MS } = {}) {
  if (method !== "GET" || body !== undefined) return apiAction(method, path, body, timeout);
  const entry = API_GETS.get(path) || apiGet(path, timeout);
  if (entry.start && !API_LOAD.background && apiMakeRoom(["others", "live"])) entry.start(false);
  // Each caller gets its own copy: some edit the data they receive.
  return entry.promise.then(r => ({ ...r, data: structuredCloneSafe(r.data) }));
}

function structuredCloneSafe(data) {
  try { return structuredClone(data); } catch (_) { return JSON.parse(JSON.stringify(data)); }
}

async function apiRequest(method, path, body, timeout, ctrl = new AbortController()) {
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
  // A mixer key is done once the mixer's state is in; the rest (profiles,
  // cameras, beamer) does not hold it up.
  await refresh({ light: /^\/(channels|groups)\//.test(path) });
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
