// Mixer Mute Service UI (media-dock.js): what plays or is shown, with its keys.
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.

// ---- Media dock --------------------------------------------------------------
// Everything a display agent plays or shows (app/media.py, GET /media): music,
// videos, images, documents, files in other apps. One line each:
//   VIDEO  Spotlight  01_Video.mp4                 -2:34  [⏮] [⏯] [−10] [+10] [■]
//   ▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔ (a thin progress bar)
// A document has its page keys instead ([‹ Seite] Seite 3/12 [Seite ›]).
// Only music, videos and documents get a line (mediaDockShows): an image,
// the clock, a web page, a file in another app or a step on a PC whose agent
// is too old for /media would only have a stop, and that is on the step's
// chip in the row (or the Desktop key) already. Where:
// - at the running program row (its last line, under the song dock): the
//   lines of the steps the program started there (GET /program/status
//   "running", by the id the agent knows the start by);
// - under the Desktop keys (#desktop-media): the lines of the keys that play
//   or show something now, started by hand or by the program; their tiles get
//   a thin progress bar (every key that plays or shows something, a line or
//   not).
// GET /media every second while something runs (MEDIA_POLL_MS), else every
// few seconds; the time counts on locally between two answers, so the
// remaining time runs smoothly. A line that just appeared takes no taps for
// MEDIA_GUARD_MS. Lines keep their place: a new or gone line above the view
// scrolls the page by its height (song-dock.js songDockKeepView).
//
// Hooks: renderProgramItems() (program.js) and renderDesktopProfiles()
// (cameras.js) call renderMediaDock(); main.js calls startMediaDock().

const MEDIA = { items: [], pcs: {}, timer: null, ticker: null, asking: false,
  busy: new Set(), soon: null, sought: new Map() };
const MEDIA_POLL_MS = 1000;
const MEDIA_IDLE_MS = 4000;
// Taps on a line that just appeared belong to what was there (keep in sync with css/media-dock.css).
const MEDIA_GUARD_MS = 600;
const MEDIA_SEEK_SECONDS = 10;
const MEDIA_SOON_TRIES = 5;   // a start just made is looked for this often in quick succession
const MEDIA_KIND_LABELS = { audio: "Musik", video: "Video", image: "Bild", document: "Dokument", window: "Datei" };

const ICON_MEDIA_RESTART = `<svg viewBox="0 0 24 24" width="24" height="24" fill="currentColor" aria-hidden="true"><rect x="4" y="5" width="2.6" height="14" rx="1"/><path d="M19.5 5.6v12.8a1 1 0 0 1-1.5.86L8.6 13.1a1.3 1.3 0 0 1 0-2.2L18 4.74a1 1 0 0 1 1.5.86z"/></svg>`;
const ICON_MEDIA_PLAY = `<svg viewBox="0 0 24 24" width="26" height="26" fill="currentColor" aria-hidden="true"><path d="M7 4.9v14.2a1 1 0 0 0 1.53.85l11.2-7.1a1 1 0 0 0 0-1.7L8.53 4.05A1 1 0 0 0 7 4.9z"/></svg>`;
const ICON_MEDIA_PAUSE = `<svg viewBox="0 0 24 24" width="26" height="26" fill="currentColor" aria-hidden="true"><rect x="6" y="4.5" width="4.2" height="15" rx="1.2"/><rect x="13.8" y="4.5" width="4.2" height="15" rx="1.2"/></svg>`;
const ICON_MEDIA_BACK = `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M11 6l-6 6 6 6M19 6l-6 6 6 6"/></svg>`;
const ICON_MEDIA_FWD = `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13 6l6 6-6 6M5 6l6 6-6 6"/></svg>`;
const ICON_MEDIA_PAGE_PREV = `<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg>`;
const ICON_MEDIA_PAGE_NEXT = `<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 5l7 7-7 7"/></svg>`;

// The Desktop key of a start id ("<key>--<10 hex>", app/row_files.py start_id).
function mediaKeyOf(id) {
  return String(id).replace(/--[0-9a-f]{10}$/, "");
}

function mediaProfile(id) {
  const key = mediaKeyOf(id);
  return (typeof DESKTOP_PROFILES !== "undefined" ? DESKTOP_PROFILES : []).find(p => p.id === key) || null;
}

// "2:34", "1:02:09"
function mediaClock(seconds) {
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}` : `${m}:${String(r).padStart(2, "0")}`;
}

// Where an item is now: its position counted on from the answer while it plays.
function mediaNow(item) {
  let position = item.position;
  if (position != null && item.state === "playing") position += (performance.now() - item.at) / 1000;
  if (position != null && item.duration != null) position = Math.min(position, item.duration);
  const remaining = position != null && item.duration != null ? Math.max(0, item.duration - position) : null;
  const fraction = position != null && item.duration ? Math.min(1, position / item.duration) : null;
  return { position, remaining, fraction };
}

// What the time slot says.
function mediaTimeText(item) {
  if (item.kind === "document") return item.pages ? `Seite ${item.page}/${item.pages}` : "angezeigt";
  if (item.kind === "image") return "angezeigt";
  if (item.state === "unknown") return item.kind === "window" ? "geöffnet" : "Status unbekannt";
  if (item.state === "ended") return "Ende";
  const now = mediaNow(item);
  if (now.remaining != null) return `-${mediaClock(Math.ceil(now.remaining - 0.05))}`;
  return now.position != null ? mediaClock(now.position) : "…";
}

// Worth a line: it has more keys than its stop (time and pause, or pages).
function mediaDockShows(item) {
  return item.kind === "audio" || item.kind === "video" || item.kind === "document";
}

// The lines of one dock: [{item, label, sub}].
function mediaLinesFor(entries) {
  return entries.filter(mediaDockShows).map(item => {
    const profile = mediaProfile(item.id);
    const label = (profile && profile.title) || item.title || MEDIA_KIND_LABELS[item.kind] || "Medium";
    let sub = item.media_title || (item.title && item.title !== label ? item.title : "");
    if (sub === label) sub = "";
    return { item, label, sub };
  });
}

// The running row's lines: the steps the program started there.
function mediaRowLines() {
  const id = PROGRAM_STATUS.current_id;
  const running = PROGRAM_STATUS.running || [];
  if (!id || !running.length) return [];
  const entries = [];
  for (const run of running) {
    const item = MEDIA.items.find(entry => entry.id === run.start && (!run.pc || entry.pc === run.pc));
    if (item && !entries.includes(item)) entries.push(item);
  }
  return mediaLinesFor(entries);
}

// What the Desktop keys play or show on their PCs (their tiles' bars).
function mediaDesktopItems() {
  return MEDIA.items.filter(item => {
    const profile = mediaProfile(item.id);
    return profile && profile.target_ip === item.pc && profile.kind !== "program";
  });
}

// The Desktop keys' lines.
function mediaDesktopLines() {
  return mediaLinesFor(mediaDesktopItems());
}

function mediaLineKey(item) {
  return `${item.pc}|${item.id}`;
}

function buildMediaLine(line) {
  const { item } = line;
  const el = document.createElement("div");
  el.className = "md-line arming";
  el.dataset.mediaKey = mediaLineKey(item);
  el.dataset.armedAt = String(performance.now());
  setTimeout(() => el.classList.remove("arming"), MEDIA_GUARD_MS);
  const player = item.kind === "audio" || item.kind === "video";
  const doc = item.kind === "document";
  let keys = "";
  if (player) {
    keys += `<button type="button" class="md-key md-restart" data-media-action="restart" title="Von vorn" aria-label="Von vorn">${ICON_MEDIA_RESTART}</button>`
      + `<button type="button" class="md-key md-toggle" data-media-action="toggle"></button>`
      + `<button type="button" class="md-key md-seek md-back" data-media-action="back" title="${MEDIA_SEEK_SECONDS} Sekunden zurück" aria-label="${MEDIA_SEEK_SECONDS} Sekunden zurück">${ICON_MEDIA_BACK}<span>${MEDIA_SEEK_SECONDS}</span></button>`
      + `<button type="button" class="md-key md-seek md-fwd" data-media-action="forward" title="${MEDIA_SEEK_SECONDS} Sekunden vor" aria-label="${MEDIA_SEEK_SECONDS} Sekunden vor"><span>${MEDIA_SEEK_SECONDS}</span>${ICON_MEDIA_FWD}</button>`;
  } else if (doc) {
    keys += `<button type="button" class="md-key md-page" data-media-action="prev" title="Vorherige Seite" aria-label="Vorherige Seite">${ICON_MEDIA_PAGE_PREV}<span class="md-key-text">Seite</span></button>`
      + `<button type="button" class="md-key md-page" data-media-action="next" title="Nächste Seite" aria-label="Nächste Seite"><span class="md-key-text">Seite</span>${ICON_MEDIA_PAGE_NEXT}</button>`;
  }
  el.classList.add(`md-${item.kind}`);
  el.classList.toggle("md-player", player);
  el.classList.toggle("md-doc", doc);
  el.innerHTML = `<div class="md-info">`
    + `<div class="md-head"><span class="md-kind"></span><span class="md-title"></span><span class="md-sub"></span></div>`
    + `<div class="md-progress" aria-hidden="true"><span class="md-fill"></span></div></div>`
    + `<span class="md-time" aria-live="off"></span>`
    + `<div class="md-keys">${keys}<button type="button" class="md-key md-stop" data-media-action="stop"></button></div>`;
  return el;
}

// A progress bar, in steps of a 400th: finer than the eye follows, and a long
// piece does not make the browser paint at every tick.
function mediaBarFill(fill, fraction) {
  const step = Math.round(fraction * 400) / 400;
  if (fill._step === step) return;
  fill._step = step;
  fill.style.transform = `scaleX(${step})`;
}

// Text, keys and progress of a line (called again by the ticker).
function updateMediaLine(el, line) {
  const { item, label, sub } = line;
  const busy = MEDIA.busy.has(mediaLineKey(item));
  put(el.querySelector(".md-kind"), "textContent", MEDIA_KIND_LABELS[item.kind] || "Medium");
  put(el.querySelector(".md-title"), "textContent", label);
  put(el.querySelector(".md-title"), "title", label);
  put(el.querySelector(".md-sub"), "textContent", sub);
  put(el.querySelector(".md-sub"), "title", sub);
  put(el.querySelector(".md-time"), "textContent", mediaTimeText(item));
  el.classList.toggle("paused", item.state === "paused");
  el.classList.toggle("ended", item.state === "ended");
  el.classList.toggle("unknown", item.state === "unknown");
  el.classList.toggle("busy", busy);
  const now = mediaNow(item);
  mediaBarFill(el.querySelector(".md-fill"), now.fraction != null ? now.fraction : (item.state === "ended" ? 1 : 0));
  el.querySelector(".md-progress").classList.toggle("none", now.fraction == null && item.state !== "ended");
  const toggle = el.querySelector(".md-toggle");
  if (toggle) {
    const playing = item.state === "playing";
    const html = playing ? ICON_MEDIA_PAUSE : ICON_MEDIA_PLAY;
    if (toggle.dataset.icon !== (playing ? "pause" : "play")) {
      put(toggle.dataset, "icon", playing ? "pause" : "play");
      toggle.innerHTML = html;
    }
    put(toggle, "title", playing ? "Pause" : (item.state === "ended" ? "Noch einmal abspielen" : "Weiter abspielen"));
    putAttr(toggle, "aria-label", toggle.title);
  }
  const controls = item.controls && item.state !== "unknown";
  el.querySelectorAll(".md-restart, .md-toggle, .md-seek").forEach(key => {
    put(key, "disabled", busy || !controls
      || (key.classList.contains("md-back") && !(now.position > 0.5))
      || (key.classList.contains("md-fwd") && item.state === "ended"));
  });
  const pages = el.querySelectorAll(".md-page");
  if (pages.length) {
    put(pages[0], "disabled", busy || !(item.page > 1));
    put(pages[1], "disabled", busy || !(item.page < item.pages));
  }
  const stop = el.querySelector(".md-stop");
  put(stop, "disabled", busy);
  put(stop, "title", `${label} stoppen`);
  putAttr(stop, "aria-label", stop.title);
}

// Put the lines into a dock body: lines keep their element (and their
// guard) while their item stays; returns whether lines came or went.
function fillMediaDock(body, lines) {
  const wanted = new Map(lines.map(line => [mediaLineKey(line.item), line]));
  let changed = false;
  for (const el of [...body.querySelectorAll(".md-line")]) {
    const line = wanted.get(el.dataset.mediaKey);
    // A line whose kind changed is built again.
    if (!line || !el.classList.contains(`md-${line.item.kind}`)) {
      el.remove();
      changed = true;
    }
  }
  lines.forEach((line, index) => {
    let el = body.querySelector(`.md-line[data-media-key="${CSS.escape(mediaLineKey(line.item))}"]`);
    if (!el) {
      el = buildMediaLine(line);
      changed = true;
    }
    if (body.children[index] !== el) body.insertBefore(el, body.children[index] || null);
    el._mediaLine = line;
    updateMediaLine(el, line);
  });
  return changed;
}

// A dock changing above the view keeps what is on screen: its scroller
// scrolls by exactly as much as the content at the top of the view moved, in
// the same frame, with the browser's own scroll anchoring off (song-dock.js;
// Safari has none). Measured on that content, not on the dock. The
// scroller: the program list's own scroll box for the row dock
// (song-dock.js songDockScroller), the right column for #desktop-media;
// "above the view" is above that scroller's visible top (the page's: under
// the fixed header).
function mediaScroller(anchor) {
  return songDockScroller(anchor);
}

function mediaViewTop(scroller) {
  if (scroller !== document.scrollingElement && scroller !== document.documentElement) {
    return scroller.getBoundingClientRect().top;
  }
  const header = document.querySelector("header");
  return header ? Math.max(0, header.getBoundingClientRect().bottom) : 0;
}

function mediaDockKeep(anchor, change) {
  if (!anchor.isConnected) {
    change();
    return;
  }
  const scroller = mediaScroller(anchor);
  const page = scroller === document.scrollingElement || scroller === document.documentElement;
  const top = mediaViewTop(scroller);
  if (anchor.getBoundingClientRect().bottom > top) {
    change();  // in or below the view: nothing above it moves
    return;
  }
  const box = page ? { left: 0, right: innerWidth } : scroller.getBoundingClientRect();
  const y = Math.min(innerHeight - 1, top + 24);
  const ref = document.elementsFromPoint(Math.round((box.left + box.right) / 2), y)
    .find(el => (page ? el.closest(".page") : scroller.contains(el)) && el !== scroller && !anchor.contains(el));
  if (!ref) {
    change();
    return;
  }
  songDockNoAnchoring(scroller, () => {
    const before = ref.getBoundingClientRect().top;
    change();
    const moved = ref.getBoundingClientRect().top - before;
    if (Math.abs(moved) >= 1) songDockScrollBy(scroller, moved);
  });
}

function renderMediaRowDock() {
  const id = PROGRAM_STATUS.current_id;
  const row = id ? $("program-items").querySelector(`tr[data-program-id="${CSS.escape(id)}"]`) : null;
  const lines = row ? mediaRowLines() : [];
  const cell = $("program-items").querySelector("td.media-dock");
  if (!lines.length) {
    if (cell) mediaDockKeep(cell.parentElement, () => cell.remove());
    return;
  }
  if (cell && cell.parentElement !== row) mediaDockKeep(cell.parentElement, () => cell.remove());
  let dock = row.querySelector("td.media-dock");
  const apply = () => {
    if (!dock) {
      dock = document.createElement("td");
      dock.className = "media-dock";
      dock.innerHTML = `<div class="media-dock-body" role="group" aria-label="Was der laufende Programmpunkt abspielt oder zeigt"></div>`;
      row.appendChild(dock);
    }
    fillMediaDock(dock.firstElementChild, lines);
  };
  const body = dock && dock.firstElementChild;
  const same = body && lines.length === body.children.length
    && lines.every((line, index) => body.children[index].dataset.mediaKey === mediaLineKey(line.item));
  if (same) apply();
  else {
    mediaDockKeep(row, apply);
    mediaDockReveal(row, dock);
  }
}

// A dock that appeared or grew at the running row stays in sight inside the
// program's scroll box (program-follow.js programListReveal: the box scrolls
// just enough, never the page). Only while the list may follow (no row being
// edited, no menu, no scroll by hand just now) and while the running row is
// at least partly in sight: a list scrolled elsewhere is not pulled back.
function mediaDockReveal(row, dock) {
  if (typeof programListReveal !== "function" || !dock || !dock.isConnected) return;
  if (!programFollowAllowed(programFollowState(), performance.now()).ok) return;
  const box = programListBox();
  if (!box || !box.contains(dock) || !box.clientHeight) return;
  const view = box.getBoundingClientRect();
  const span = row.getBoundingClientRect();
  if (span.bottom <= view.top || span.top >= view.bottom) return;
  programListReveal(dock, true);
}

function renderMediaDesktopDock() {
  const box = $("desktop-media");
  const lines = mediaDesktopLines();
  const visible = !box.hidden;
  if (!lines.length) {
    if (visible) mediaDockKeep(box.parentElement, () => { box.hidden = true; box.replaceChildren(); });
  } else {
    const same = visible && lines.length === box.children.length
      && lines.every((line, index) => box.children[index].dataset.mediaKey === mediaLineKey(line.item));
    const apply = () => { box.hidden = false; fillMediaDock(box, lines); };
    if (same) apply();
    else mediaDockKeep(box.parentElement, apply);
  }
  // The tiles: a thin bar while their key plays or shows something.
  const byKey = new Map(mediaDesktopItems().map(item => [mediaKeyOf(item.id), item]));
  for (const tile of $("desktop-profiles").querySelectorAll(".display-tile")) {
    const key = tile.querySelector("[data-display-profile], [data-audio-profile]");
    const item = key ? byKey.get(key.dataset.displayProfile || key.dataset.audioProfile) : null;
    let bar = tile.querySelector(".tile-media-bar");
    tile.classList.toggle("media-on", !!item);
    if (!item) { if (bar) bar.remove(); continue; }
    if (!bar) {
      bar = document.createElement("span");
      bar.className = "tile-media-bar";
      bar.setAttribute("aria-hidden", "true");
      bar.innerHTML = `<span class="md-fill"></span>`;
      tile.append(bar);
    }
    const now = mediaNow(item);
    bar.classList.toggle("paused", item.state === "paused");
    mediaBarFill(bar.firstElementChild, now.fraction != null ? now.fraction : 1);
  }
}

// The starts of the running row that no agent has named yet. Pure.
function mediaUnknownStarts(running, items, pcs) {
  return running.filter(run => !items.some(item => item.id === run.start) && pcs[run.pc] !== "old")
    .map(run => run.start);
}

function renderMediaDock() {
  if (!$("program-items")) return;
  renderMediaRowDock();
  renderMediaDesktopDock();
  // A start the dock does not know yet (just started): ask soon.
  // Only a few times: one that never shows up (its PC is off, it has ended)
  // comes with the ordinary poll, if at all.
  const starts = mediaUnknownStarts(PROGRAM_STATUS.running || [], MEDIA.items, MEDIA.pcs);
  for (const start of MEDIA.sought.keys()) if (!starts.includes(start)) MEDIA.sought.delete(start);
  const wanted = starts.filter(start => (MEDIA.sought.get(start) || 0) < MEDIA_SOON_TRIES);
  if (wanted.length && !MEDIA.soon && MEDIA.timer) {
    for (const start of wanted) MEDIA.sought.set(start, (MEDIA.sought.get(start) || 0) + 1);
    MEDIA.soon = setTimeout(() => { MEDIA.soon = null; askMedia(); }, 400);
  }
  mediaTicker();
}

// Between two answers the shown time counts on (only while something plays).
function mediaTicker() {
  const playing = MEDIA.items.some(item => item.state === "playing");
  if (playing && !MEDIA.ticker) {
    MEDIA.ticker = setInterval(() => {
      if (document.hidden) return;
      document.querySelectorAll(".md-line").forEach(el => { if (el._mediaLine) updateMediaLine(el, el._mediaLine); });
      renderMediaDesktopTilesOnly();
    }, 250);
  } else if (!playing && MEDIA.ticker) {
    clearInterval(MEDIA.ticker);
    MEDIA.ticker = null;
  }
}

function renderMediaDesktopTilesOnly() {
  for (const bar of $("desktop-profiles").querySelectorAll(".tile-media-bar")) {
    const key = bar.parentElement.querySelector("[data-display-profile], [data-audio-profile]");
    const id = key && (key.dataset.displayProfile || key.dataset.audioProfile);
    const item = id && MEDIA.items.find(entry => mediaKeyOf(entry.id) === id);
    if (!item) continue;
    const now = mediaNow(item);
    mediaBarFill(bar.firstElementChild, now.fraction != null ? now.fraction : 1);
  }
}

function mediaTake(data) {
  const at = performance.now();
  MEDIA.items = (data.media || []).map(item => ({ ...item, at }));
  MEDIA.pcs = data.pcs || {};
}

async function askMedia() {
  if (MEDIA.asking || document.hidden) return;
  MEDIA.asking = true;
  try {
    const r = await apiBackground(() => api("GET", "/media"));
    if (r.ok && r.data && r.data.ok !== false && !MEDIA.busy.size) mediaTake(r.data);
  } finally {
    MEDIA.asking = false;
  }
  renderMediaDock();
}

function scheduleMedia() {
  clearTimeout(MEDIA.timer);
  const active = MEDIA.items.length || (PROGRAM_STATUS.running || []).length;
  MEDIA.timer = setTimeout(async () => {
    await askMedia();
    scheduleMedia();
  }, active ? MEDIA_POLL_MS : MEDIA_IDLE_MS);
}

function startMediaDock() {
  scheduleMedia();
  setTimeout(askMedia, 300);
}

// One item's new state (a key's answer) at once.
function mediaReplace(key, entry) {
  const at = performance.now();
  MEDIA.items = MEDIA.items.map(item => (mediaLineKey(item) === key ? { ...item, ...entry, at } : item));
}

async function mediaKey(button) {
  const el = button.closest(".md-line");
  const line = el && el._mediaLine;
  if (!line || button.disabled) return;
  if (performance.now() - Number(el.dataset.armedAt || 0) < MEDIA_GUARD_MS) return;   // just appeared
  const { item, label } = line;
  const key = mediaLineKey(item);
  if (MEDIA.busy.has(key)) return;
  const action = button.dataset.mediaAction;
  MEDIA.busy.add(key);
  renderMediaDock();
  const id = encodeURIComponent(item.id);
  try {
    if (action === "prev" || action === "next") {
      const r = await api("POST", `/documents/${action}`, { pc: item.pc });
      if (r.ok && r.data.ok !== false) mediaReplace(key, { page: r.data.page, pages: r.data.pages });
      else toast(`Seite: ${r.data.reason || `HTTP ${r.status}`}`, false);
      return;
    }
    if (action === "stop") {
      const r = await api("POST", `/media/${id}/stop`, { pc: item.pc });
      if (r.ok && r.data.ok !== false) {
        MEDIA.items = MEDIA.items.filter(entry => mediaLineKey(entry) !== key);
        toast(`${label} gestoppt`, true);
        const status = await api("GET", "/program/status");
        if (status.ok && status.data) {
          setProgramStatus(status.data);
          renderProgramItems();
        }
      } else {
        toast(`${label}: ${(r.data && r.data.reason) || "HTTP " + r.status}`, false);
      }
      return;
    }
    const verb = action === "toggle" && item.state === "ended" ? "restart"
      : action === "back" || action === "forward" ? "seek" : action;
    const body = { pc: item.pc };
    if (verb === "seek") body.seconds = action === "back" ? -MEDIA_SEEK_SECONDS : MEDIA_SEEK_SECONDS;
    const r = await api("POST", `/media/${id}/${verb}`, body);
    if (r.ok && r.data.ok !== false && r.data.media) {
      mediaReplace(key, r.data.media);
    } else if (r.data && r.data.gone) {
      MEDIA.items = MEDIA.items.filter(entry => mediaLineKey(entry) !== key);
      toast(`${label}: läuft nicht mehr`, false);
    } else {
      toast(`${label}: ${(r.data && r.data.reason) || "HTTP " + r.status}`, false);
    }
  } finally {
    MEDIA.busy.delete(key);
    renderMediaDock();
  }
}

document.addEventListener("click", event => {
  const button = event.target.closest("[data-media-action]");
  if (!button || !button.closest(".md-line")) return;
  event.stopPropagation();
  mediaKey(button);
});

// Back on the page (iPad woke up, tab shown again): ask at once.
document.addEventListener("visibilitychange", () => { if (!document.hidden) askMedia(); });
