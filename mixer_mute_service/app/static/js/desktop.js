// Mixer Mute Service UI (desktop.js): Desktop profile editor.
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.

// ---- desktop profile editor ---------------------------------------------
// Saves go to config.yaml: the server only adds the new profile or changes the
// edited values in place, everything else in the file stays as written.

let DESKTOP_PROFILES = [];
// Today's quarter and week from the service: {year, quarter, week, subfolder, file_prefix}.
let MISSION_SPOTLIGHT = null;
// The one folder of every Mission Spotlight key (a service setting), "" when unset.
let MISSION_SPOTLIGHT_FOLDER = "";
// type: what the key is (PROFILE_TYPES); kind: for a file or link taken from
// the path (profileKindFor), fixed for the other types; stored: the edited
// profile as it was ({path, kind, mission_spotlight}), null for a new one.
const PROFILE_FORM = { mode: "create", id: null, idTouched: false, type: "path", kind: "file", stored: null, monitors: [1], position: "top-left" };
// The key types of the dialog (app/profile_kind.py PROFILE_TYPES). Only
// "path" asks for a path; the others are kept in the service's fields
// ("clock:" / "bible:" / mission_spotlight), never typed or shown.
// "bible" is gone: the Bible text's monitors are set in Bibel → Einstellungen → Ausgaben.
const PROFILE_TYPES = ["path", "spotlight", "clock"];
const PROFILE_TYPE_INFO = {
  path: { title: "", hint: "Eine Datei auf dem Ziel-PC oder ein Link (Webseite, YouTube-Ton); die Art ergibt sich aus dem Pfad." },
  spotlight: { title: "Mission Spotlight", hint: "Zeigt das Video der aktuellen Woche aus dem Mission-Spotlight-Ordner (für alle Spotlight-Tasten gleich)." },
  clock: { title: "Uhrzeit", hint: null },   // CLOCK_HINT
  bible: { title: "Bibeltext", hint: "Zeigt die Bibelstelle, die gerade live ist (Bibel oder Programmzeile), im Liedfenster und im Aussehen der Liedanzeige. Blättern und Leeren folgen; Stop blendet sie aus." },
};
const MAX_MONITORS = 5;
const KIND_INFO = {
  image: { placeholder: "I:\\Bilder\\GemeindegabenQR.png",
           hint: "Bilddatei (PNG, JPG…) auf dem Ziel-PC. Der Desktop-Agent zeigt sie an; Esc blendet sie aus." },
  program: { placeholder: "C:\\Program Files\\App\\app.exe",
             hint: "Pfad zur .exe auf dem Ziel-PC (ein unbekannter Teil mit *, aber mit Endung: obs64*.exe). Argumente werden einzeln und ohne Shell übergeben." },
  file: { placeholder: "D:\\Folien\\Predigt.pptx",
          hint: "Beliebige Datei auf dem Ziel-PC – Windows öffnet sie mit der Standard-App (PowerPoint, PDF…)." },
  audio: { placeholder: "I:\\Musik\\Lied.mp3 oder https://youtu.be/…",
           hint: "Audiodatei auf dem Ziel-PC oder ein YouTube-Link (wird erkannt). mpv muss dort installiert und über PATH oder MPV_PATH erreichbar sein, für YouTube zusätzlich yt-dlp." },
};
// "*" in a path stands for an unknown part of a name (the display agent fills
// it in on the target PC; with several matches the newest file is used).
const WILDCARD_HINT = " Unbekannter Teil eines Namens: * (z. B. Ansage_*.mp3; passen mehrere, gilt die neueste Datei).";
const POSITION_LABELS = {
  "top-left": "Oben links", "top-right": "Oben rechts", "center": "Mitte",
  "bottom-left": "Unten links", "bottom-right": "Unten rechts",
};
const PROFILE_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const IPV4_RE = /^(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(\.(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}$/;
const WIN_ABS_PATH_RE = /^([A-Za-z]:[\\/]|[\\/]{2}[^\\/]+[\\/][^\\/]+)/;
// A YouTube link instead of a path (audio only; the display agent plays its
// sound with mpv and yt-dlp). Same check as app/youtube.py and the agent.
const YOUTUBE_URL_RE = /^https?:\/\/(?:(?:www|m|music)\.)?(?:youtube\.com\/(?:watch\?(?:[^\s#]*&)?v=[\w-]{6,}|shorts\/[\w-]{6,}|live\/[\w-]{6,}|embed\/[\w-]{6,})|youtu\.be\/[\w-]{6,})\S*$/;
const YOUTUBE_HINT = "YouTube-Link erkannt: der Ziel-PC spielt den Ton ohne Fenster ab (mpv + yt-dlp), mit Ein- und Ausblenden wie bei einer Datei.";

// The display agent's own clock (black, big white HH:MM:SS) and web links it
// opens in its own browser window, full screen on the monitor. Same rules as
// app/profile_kind.py.
const PROFILE_CLOCK_PATH = "clock:";
const PROFILE_BIBLE_PATH = "bible:";
const WEB_URL_RE = /^https?:\/\/[^\s"<>]+$/i;
const CLOCK_HINT = "Die eigene Uhr des Display-Agenten, wie lifeofriley.de (Darstellung „Dunkel“): dunkler Hintergrund, helle Uhrzeit mit Sekunden, ohne Bedienelemente. Schließt wie ein Bild.";
const WEB_HINT = "Webseite: der Ziel-PC öffnet sie in einem eigenen Edge- oder Chrome-Fenster auf dem gewählten Monitor (Vollbild als Kiosk), nie als Tab im Browser des Benutzers. Eine .url-Verknüpfung wird genauso geöffnet.";

function isClockPath(value) {
  return value.trim().toLowerCase() === PROFILE_CLOCK_PATH;
}

function isBiblePath(value) {
  return value.trim().toLowerCase() === PROFILE_BIBLE_PATH;
}

// The type of a saved profile (as app/profile_kind.type_of).
function profileTypeOf(profile) {
  if (profile.type && PROFILE_TYPES.includes(profile.type)) return profile.type;
  if (profile.mission_spotlight) return "spotlight";
  if (isClockPath(profile.path || "")) return "clock";
  if (isBiblePath(profile.path || "")) return "bible";
  return "path";
}

function isWebUrl(value) {
  // The whole text, no control characters, with a host (as the service checks).
  if (value.length > 2000 || /[\u0000-\u001f\u007f]/.test(value) || !WEB_URL_RE.test(value) || isYoutubeUrl(value)) return false;
  return /^https?:\/\/[^\/?#:@\s]*[^\/?#:@\s.]/i.test(value.replace(/^(https?:\/\/)[^@\/?#]*@/i, "$1"));
}

function isYoutubeUrl(value) {
  return value.length <= 500 && YOUTUBE_URL_RE.test(value);
}

// Capitals in scheme or host ("HTTPS://YouTube.com/…") lower-cased when that
// makes a YouTube link, as the service does when saving (app/youtube.py).
function normalizeYoutubeUrl(value) {
  const lowered = value.replace(/^([A-Za-z]+:\/\/[^\/?#\s]*)/, m => m.toLowerCase());
  return lowered !== value && isYoutubeUrl(lowered) ? lowered : value;
}

// A web address typed without "https://" ("www.gemeinde.de", "youtu.be/abc"):
// the scheme is added. Only text that cannot be a Windows path or a file
// name: it starts with "www." or has a path after the host ("host.de/seite").
function normalizeWebAddress(value) {
  const text = (value || "").trim();
  if (!text || /\s/.test(text) || /^[A-Za-z][A-Za-z0-9+.-]*:/.test(text) || text.startsWith("\\")) return text;
  const host = /^((?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+)(?::\d{1,5})?(\/\S*|\?\S*|#\S*)?$/i.exec(text);
  if (!host) return text;
  const wwwOnly = /^www\./i.test(host[1]);
  const tld = host[1].split(".").pop().toLowerCase();
  if (!wwwOnly && !host[2]) return text;  // "intro.mp4": a file name
  if (!wwwOnly && !/^[a-z]{2,24}$/.test(tld)) return text;
  return "https://" + text;
}

// ---- the kind comes from the path ---------------------------------------------
// Same rules as the service (app/profile_kind.py, which decides on saving;
// tests/test_profile_kind.py checks both agree): a YouTube link is audio,
// image and audio extensions image and audio, .exe a program, everything
// else a file (Windows opens it with its default app). A path without an
// extension and a Mission Spotlight folder say nothing: an edited profile
// keeps its kind, a new one is a file.
// Only what the display agent can show (Pillow): .svg and .heic are files.
const PROFILE_IMAGE_EXT = new Set([".png", ".jpg", ".jpeg", ".jfif", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".ico"]);
const PROFILE_AUDIO_EXT = new Set([".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wma", ".aif", ".aiff", ".mka"]);
const PROFILE_PROGRAM_EXT = new Set([".exe"]);
// What a file profile opens, for the label only.
const PROFILE_FILE_LABELS = {
  ".mp4": "Video", ".mov": "Video", ".mkv": "Video", ".avi": "Video", ".wmv": "Video", ".webm": "Video",
  ".m4v": "Video", ".mpg": "Video", ".mpeg": "Video", ".pdf": "PDF", ".ppt": "Präsentation",
  ".pptx": "Präsentation", ".pps": "Präsentation", ".ppsx": "Präsentation", ".odp": "Präsentation",
  ".doc": "Dokument", ".docx": "Dokument", ".odt": "Dokument", ".txt": "Text", ".xls": "Tabelle", ".xlsx": "Tabelle",
  ".lnk": "Verknüpfung (wird von Windows ausgeführt)", ".url": "Internet-Verknüpfung",
  ".bat": "Skript (wird von Windows ausgeführt)", ".cmd": "Skript (wird von Windows ausgeführt)", ".html": "Webseite", ".htm": "Webseite",
};
const PROFILE_KIND_LABELS = { image: "Bild", audio: "Audio", program: "Programm", file: "Datei" };

// {kind, label} the path asks for, or null when it says nothing (no extension).
function profileKindOf(path, spotlight) {
  const value = normalizeYoutubeUrl((path || "").trim());
  if (isYoutubeUrl(value)) return { kind: "audio", label: "YouTube-Audio" };
  if (spotlight) return null;  // a folder: the kind is not in the path
  if (isClockPath(value)) return { kind: "image", label: "Uhr", clock: true };
  if (isBiblePath(value)) return { kind: "image", label: "Bibeltext", bible: true };
  if (isWebUrl(value)) return { kind: "file", label: "Webseite", web: true };
  const name = value.split(/[\\/]/).pop();
  if (!name || name.endsWith("*") || !name.replace(/^\.+|\.+$/g, "").includes(".")) return null;
  const ext = "." + name.split(".").pop().toLowerCase();
  if (PROFILE_IMAGE_EXT.has(ext)) return { kind: "image", label: "Bild" };
  if (PROFILE_AUDIO_EXT.has(ext)) return { kind: "audio", label: "Audio" };
  if (PROFILE_PROGRAM_EXT.has(ext)) return { kind: "program", label: "Programm" };
  return { kind: "file", label: PROFILE_FILE_LABELS[ext] || "Datei" };
}

// The kind the service will store (app/profile_kind.profile_kind): an edited
// profile keeps its kind while path and Mission Spotlight stay; a path that
// says nothing keeps the old kind, a new profile then becomes a file.
function profileKindFor(path, spotlight, stored) {
  if (stored && (stored.path || "") === (path || "") && !!stored.mission_spotlight === !!spotlight) {
    return { ...(profileKindOf(path, spotlight) || {}), kind: stored.kind, label: PROFILE_KIND_LABELS[stored.kind], kept: true };
  }
  const found = profileKindOf(path, spotlight);
  if (found) return found;
  // Mission Spotlight keeps an image or audio profile as it is (a program
  // cannot be one); a new one opens the week's file.
  const keep = stored && !(spotlight && stored.kind === "program");
  const kind = keep ? stored.kind : "file";
  if (spotlight) return { kind, label: `${PROFILE_KIND_LABELS[kind]} der Woche (Mission Spotlight)`, kept: !!keep };
  return { kind, label: PROFILE_KIND_LABELS[kind], kept: !!keep, unknown: true };
}

function slugifyProfileId(title) {
  const base = title.toLowerCase()
    .replace(/ä/g, "ae").replace(/ö/g, "oe").replace(/ü/g, "ue").replace(/ß/g, "ss")
    .normalize("NFKD").replace(/[\u0300-\u036f]/g, "")
    .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 56) || "profil";
  const taken = new Set(DESKTOP_PROFILES.map(p => p.id));
  let id = base, n = 2;
  while (taken.has(id)) id = `${base}-${n++}`;
  return id;
}

function setRadio(groupEl, attr, value) {
  groupEl.querySelectorAll(`[${attr}]`).forEach(el => {
    const on = el.getAttribute(attr) === String(value);
    el.setAttribute("aria-checked", String(on));
    el.tabIndex = on ? 0 : -1;
  });
}

// Everything visible may show on several monitors at once, the same on
// each (app/monitors.py): images, documents (PDF, PowerPoint, Word: the
// display agent shows their pages itself), videos, web pages, the clock and
// Mission Spotlight. Programs, audio, the Bible page and other files (they
// open in their Windows app, one window) show on one. Keep in step with
// app/monitors.py and app/documents.py.
const PROFILE_DOCUMENT_RE = /\.(pdf|pptx?|pptm|ppsx?|ppsm|odp|docx?|docm|odt|rtf)$/i;
const PROFILE_VIDEO_RE = /\.(mp4|m4v|mov|mkv|avi|wmv|webm|mpg|mpeg|ts)$/i;

// What a key shows on each of several monitors ("Bild", "Video", …), or ""
// when it shows on one only.
function profileMultiMonitorWhat() {
  const type = PROFILE_FORM.type;
  const kind = PROFILE_FORM.kind;
  if (type === "bible" || kind === "audio" || kind === "program") return "";
  if (type === "clock") return "Uhr";
  if (type === "spotlight") return "Spotlight";
  const path = $("pf-path").value.trim();
  if (isBiblePath(path)) return "";
  if (isClockPath(path)) return "Uhr";
  if (kind === "image") return "Bild";
  if (kind !== "file") return "";
  if (isWebUrl(path) || /\.url$/i.test(path)) return "Webseite";
  if (PROFILE_DOCUMENT_RE.test(path)) return "Seite";
  if (PROFILE_VIDEO_RE.test(path)) return "Video";
  if (/\*$/.test(path)) return "Datei";   // the display agent fills in the name
  return "";
}

function profileMultiMonitor() {
  return profileMultiMonitorWhat() !== "";
}

const MULTI_MONITOR_HINTS = {
  Bild: "gleiches Bild auf jedem", Seite: "gleiche Seite auf jedem",
  Video: "gleiches Video auf jedem, Ton nur vom ersten", Webseite: "gleiche Webseite auf jedem, Ton nur vom ersten",
  Uhr: "gleiche Uhr auf jedem", Spotlight: "gleiches Spotlight auf jedem", Datei: "gleiche Datei auf jedem",
};

function renderMonitorKeys() {
  const wrap = $("pf-monitor");
  const multi = profileMultiMonitor();
  if (!multi) PROFILE_FORM.monitors = PROFILE_FORM.monitors.slice(0, 1);
  const count = Math.max(MAX_MONITORS, ...PROFILE_FORM.monitors);
  if (wrap.children.length !== count) {
    wrap.innerHTML = "";
    for (let i = 1; i <= count; i++) {
      const b = document.createElement("button");
      b.type = "button"; b.className = "monitor-key";
      b.dataset.monitor = String(i); b.textContent = String(i);
      b.setAttribute("aria-label", `Monitor ${i}`);
      wrap.appendChild(b);
    }
  }
  wrap.setAttribute("role", multi ? "group" : "radiogroup");
  wrap.querySelectorAll("[data-monitor]").forEach(b => {
    const on = PROFILE_FORM.monitors.includes(Number(b.dataset.monitor));
    b.setAttribute("role", multi ? "checkbox" : "radio");
    b.setAttribute("aria-checked", String(on));
    b.tabIndex = multi || on ? 0 : -1;
  });
  $("pf-monitor-hint").textContent = multi
    ? `von links gezählt · mehrere wählbar: ${MULTI_MONITOR_HINTS[profileMultiMonitorWhat()]}`
    : "von links gezählt";
}

function pickMonitor(n) {
  if (!profileMultiMonitor()) { PROFILE_FORM.monitors = [n]; return; }
  const set = new Set(PROFILE_FORM.monitors);
  if (set.has(n)) { if (set.size > 1) set.delete(n); } else set.add(n);
  PROFILE_FORM.monitors = [...set].sort((a, b) => a - b);
}

// The kind of a special type: the clock and the Bible page are images; a
// Mission Spotlight key opens the week's file (a video) and one from before
// keeps its kind (app/profile_kind.type_fields).
function profileTypeKind(type, stored) {
  if (type === "clock" || type === "bible") return "image";
  if (stored && stored.mission_spotlight && ["image", "audio", "file"].includes(stored.kind)) return stored.kind;
  return "file";
}

function syncProfileType() {
  const type = PROFILE_FORM.type;
  setRadio($("pf-type"), "data-type", type);
  $("pf-type-hint").textContent = type === "clock" ? CLOCK_HINT : PROFILE_TYPE_INFO[type].hint;
  $("pf-path-block").hidden = type !== "path";
  $("pf-spotlight-row").hidden = type !== "spotlight";
  const folder = $("pf-spotlight-folder");
  folder.textContent = MISSION_SPOTLIGHT_FOLDER || "noch nicht festgelegt";
  folder.classList.toggle("unset", !MISSION_SPOTLIGHT_FOLDER);
  const now = MISSION_SPOTLIGHT;
  $("pf-spotlight-hint").textContent = now
    ? `Heute: ${now.year} · ${now.quarter}. Quartal · Woche ${now.week} des Quartals (Wechsel Sonntag 24:00)`
      + (MISSION_SPOTLIGHT_FOLDER ? ` · gesucht: ${MISSION_SPOTLIGHT_FOLDER.replace(/[\\/]+$/, "")}\\${now.subfolder}\\${now.file_prefix}…` : "")
    : "Quartal und Woche werden geladen…";
}

function syncProfileForm() {
  syncProfileType();
  const type = PROFILE_FORM.type;
  const pathValue = $("pf-path").value.trim();
  const label = $("pf-kind-detected");
  let kind;
  if (type !== "path") {
    kind = PROFILE_FORM.kind = profileTypeKind(type, PROFILE_FORM.stored);
    label.hidden = true;
  } else {
    // A file or link: the kind comes from the path, shown read-only.
    const stored = PROFILE_FORM.stored && !PROFILE_FORM.stored.mission_spotlight ? PROFILE_FORM.stored : null;
    const detected = profileKindFor(pathValue, false, stored);
    kind = PROFILE_FORM.kind = detected.kind;
    label.hidden = !pathValue;
    label.textContent = detected.unknown
      ? `${detected.kept ? "Bleibt" : "Erkannt"}: ${detected.label} – keine Dateiendung erkannt`
      : `Erkannt: ${detected.label}`;
    label.dataset.kind = kind;
    $("pf-path").placeholder = "z. B. I:\\Bilder\\QR.png, D:\\Videos\\Intro.mp4 oder https://youtu.be/…";
    const youtube = kind === "audio" && isYoutubeUrl(pathValue);
    $("pf-path-hint").textContent = youtube ? YOUTUBE_HINT : detected.web ? WEB_HINT
      : /\.url$/i.test(pathValue) ? WEB_HINT : pathValue ? KIND_INFO[kind].hint + WILDCARD_HINT
        : "Die Art ergibt sich aus der Dateiendung: Bild, Audio (auch YouTube-Link), Programm (.exe), sonst öffnet Windows die Datei mit der Standard-App." + WILDCARD_HINT;
    $("pf-path-hint").classList.toggle("youtube", youtube);
  }
  $("pf-args-wrap").hidden = kind !== "program";
  $("pf-display-row").hidden = kind === "audio";
  // The Bible page fills the song window on its monitor: no window position.
  $("pf-position-field").hidden = type === "bible";
  $("pf-fade-row").hidden = kind !== "audio";
  const fade = $("pf-fade").checked;
  $("pf-fade-text").textContent = fade ? "Ein" : "Aus";
  $("pf-fade-seconds").disabled = !fade;
  syncMixerChannelsHint();
  renderMonitorKeys();
  const full = $("pf-fullscreen").checked;
  $("pf-fullscreen-text").textContent = full ? "Ein" : "Aus";
  const picker = $("pf-position");
  picker.classList.toggle("fullscreen", full);
  setRadio(picker, "data-pos", PROFILE_FORM.position);
  picker.querySelectorAll(".pos-zone").forEach(z => { z.disabled = full; });
  $("pf-position-caption").textContent = full
    ? "Vollbild füllt den ganzen Monitor"
    : `${POSITION_LABELS[PROFILE_FORM.position]} · Fenster behält seine Größe`;
}

function profileFormError(msg, field) {
  document.querySelectorAll("#profile-form .invalid").forEach(el => el.classList.remove("invalid"));
  const box = $("pf-error");
  box.hidden = !msg;
  box.textContent = msg || "";
  if (field) { field.classList.add("invalid"); field.focus(); }
  if (msg) box.scrollIntoView({ block: "nearest" });
}

// ---- Target PCs (Streaming PC, Anzeige PC) --------------------------------
// Fields that send to another PC offer these two instead of an IP field; their
// names and addresses live in the "Ziel-PCs" window. Settings still store the
// IP, so an address that matches neither PC stays selectable ("Andere IP").

let TARGET_PCS = [
  { id: "streaming", name: "Streaming PC", ip: "192.168.188.20" },
  { id: "display", name: "Anzeige PC", ip: "192.168.188.11" },
];

async function loadTargetPcs() {
  const result = await api("GET", "/target-pcs");
  if (result.ok && Array.isArray(result.data.pcs)) TARGET_PCS = result.data.pcs;
}

function targetPcName(ip) {
  const pc = TARGET_PCS.find(item => item.ip === ip);
  return pc ? pc.name : null;
}

function targetPcLabel(ip) {
  const name = targetPcName(ip);
  return name ? `${name} (${ip})` : ip;
}

// Fill a PC <select>; keeps an address that is neither of the two PCs.
function fillTargetPcSelect(select, ip) {
  const options = TARGET_PCS.map(pc => ({ value: pc.ip, label: `${pc.name} (${pc.ip})` }));
  if (ip && !TARGET_PCS.some(pc => pc.ip === ip)) options.push({ value: ip, label: `Andere IP (${ip})` });
  select.replaceChildren(...options.map(option => {
    const element = document.createElement("option");
    element.value = option.value;
    element.textContent = option.label;
    return element;
  }));
  select.value = ip && options.some(option => option.value === ip) ? ip : options[options.length > 1 ? 1 : 0].value;
}

function targetPcsError(message, field) {
  document.querySelectorAll("#target-pcs-form .invalid").forEach(el => el.classList.remove("invalid"));
  $("tp-error").hidden = !message;
  $("tp-error").textContent = message || "";
  if (field) { field.classList.add("invalid"); field.focus(); }
}

async function openTargetPcsDialog() {
  await loadTargetPcs();
  for (const pc of TARGET_PCS) {
    $(`tp-${pc.id}-name`).value = pc.name;
    $(`tp-${pc.id}-ip`).value = pc.ip;
  }
  targetPcsError(null);
  $("tp-save").disabled = false;
  $("target-pcs-dialog").showModal();
}

async function saveTargetPcs(event) {
  event.preventDefault();
  const pcs = TARGET_PCS.map(pc => ({ id: pc.id, name: $(`tp-${pc.id}-name`).value.trim(), ip: $(`tp-${pc.id}-ip`).value.trim() }));
  for (const pc of pcs) {
    if (!pc.name) return targetPcsError("Bitte einen Namen eingeben.", $(`tp-${pc.id}-name`));
    if (!IPV4_RE.test(pc.ip)) return targetPcsError(`IP-Adresse ungültig, z. B. ${pc.id === "display" ? "192.168.188.11" : "192.168.188.20"}`, $(`tp-${pc.id}-ip`));
  }
  if (pcs[0].ip === pcs[1].ip) return targetPcsError("Die beiden PCs brauchen verschiedene IP-Adressen.", $("tp-display-ip"));
  // Selections still open in other dialogs follow a changed address.
  const moves = Object.fromEntries(TARGET_PCS.map(old => [old.ip, pcs.find(pc => pc.id === old.id).ip]).filter(([a, b]) => a !== b));
  $("tp-save").disabled = true;
  const result = await api("PUT", "/target-pcs", { pcs });
  $("tp-save").disabled = false;
  if (!result.ok || result.data.ok === false) return targetPcsError(failText(result));
  TARGET_PCS = result.data.pcs;
  for (const select of [$("pf-ip"), $("sg-ip")]) {
    if (select.options.length) fillTargetPcSelect(select, moves[select.value] || select.value);
  }
  moveSongTargets(moves);
  $("target-pcs-dialog").close();
  const moved = result.data.moved || {};
  const problems = moved.problems || [];
  if (problems.length) toast(`Ziel-PCs gespeichert, aber nicht umgestellt: ${problems.join("; ")}`, false);
  else toast("Ziel-PCs gespeichert", true);
  DESKTOP_PROFILES_SIGNATURE = "";
  await Promise.all([refresh(), loadSongs()]);
}

function openProfileDialog(profileId) {
  const existing = profileId ? DESKTOP_PROFILES.find(p => p.id === profileId) : null;
  if (profileId && !existing) return toast("Action Button nicht gefunden", false);
  const p = existing || {
    title: "", kind: "file", path: "", args: [], fullscreen: true, monitor: 1, position: "top-left",
    fade: false, fade_seconds: 5, mixer_channels: [],
    target_ip: (TARGET_PCS.find(pc => pc.id === "display") || TARGET_PCS[0]).ip,
  };
  Object.assign(PROFILE_FORM, {
    mode: existing ? "edit" : "create", id: existing ? existing.id : null, idTouched: false,
    type: profileTypeOf(p), kind: p.kind, monitors: p.monitors && p.monitors.length ? [...p.monitors] : [p.monitor], position: p.position,
    stored: existing ? { path: existing.path || "", kind: existing.kind, mission_spotlight: !!existing.mission_spotlight } : null,
  });
  $("profile-title").textContent = existing ? `Action Button bearbeiten` : "Neuer Action Button";
  $("pf-title").value = p.title;
  $("pf-id").value = existing ? existing.id : "";
  $("pf-id").disabled = !!existing;
  $("pf-id-field").hidden = !existing;
  $("pf-id-field").parentElement.classList.toggle("single", !existing);  // a new key's ID is made from its name; no need to ask for it
  $("pf-id").title = existing ? "Die ID eines bestehenden Action Buttons bleibt gleich" : "Wird aus dem Namen erzeugt";
  $("pf-path").value = profileTypeOf(p) === "path" ? p.path || "" : "";
  $("pf-args").value = (p.args || []).join("\n");
  fillTargetPcSelect($("pf-ip"), p.target_ip);
  $("pf-fullscreen").checked = !!p.fullscreen;
  $("pf-fade").checked = !!p.fade;
  $("pf-fade-seconds").value = p.fade_seconds ?? 5;
  $("pf-mixer-channels").value = (p.mixer_channels || []).join(", ");
  syncMixerChannelsHint();
  profileFormError(null);
  $("pf-save").disabled = false;
  syncProfileForm();
  $("profile-dialog").showModal();
  $("pf-title").focus();
}

// "Mischpult-Kanal(e) dieser Audioquelle": the channel(s) the music comes in
// on. With them, the program mutes them only after the music faded out
// (app/fade_mutes.py); empty: muted at once with the next row's group.
function parseMixerChannels(text) {
  const parts = text.split(/[\s,;]+/).filter(Boolean);
  if (parts.some(part => !/^\d{1,3}$/.test(part) || Number(part) < 1)) return null;
  return [...new Set(parts.map(Number))].sort((a, b) => a - b);
}

function syncMixerChannelsHint() {
  const channels = parseMixerChannels($("pf-mixer-channels").value);
  const fade = $("pf-fade").checked;
  $("pf-mixer-channels-hint").textContent = channels && channels.length
    ? (fade ? `Beim Weiter: Kanal ${channels.join(", ")} erst nach dem Ausfaden muten`
      : "Wirkt nur mit Ein-/Ausfaden")
    : "Leer: beim Weiter mutet die nächste Mute Gruppe den Kanal sofort, die Musik bricht ab";
}

// Another Action Button with this name (case and spaces aside), or undefined.
function profileWithName(title, exceptId) {
  const key = title.trim().replace(/\s+/g, " ").toLowerCase();
  return DESKTOP_PROFILES.find(p => p.id !== exceptId && (p.title || "").trim().replace(/\s+/g, " ").toLowerCase() === key);
}

function readProfileForm() {
  const title = $("pf-title").value.trim();
  const id = $("pf-id").value.trim();
  const type = PROFILE_FORM.type;
  const path = normalizeYoutubeUrl(normalizeWebAddress($("pf-path").value.trim()));
  const ip = $("pf-ip").value.trim();
  syncProfileForm();
  const kind = PROFILE_FORM.kind;
  const args = type === "path" && kind === "program"
    ? $("pf-args").value.split(/\r?\n/).map(a => a.trim()).filter(Boolean) : [];
  if (!title) return profileFormError("Bitte einen Namen eingeben.", $("pf-title"));
  const sameName = profileWithName(title, PROFILE_FORM.mode === "edit" ? PROFILE_FORM.id : null);
  if (sameName) return profileFormError(`Es gibt schon einen Action Button „${sameName.title}“. Bitte einen anderen Namen wählen, damit die beiden im Programm nicht verwechselt werden.`, $("pf-title"));
  if (!PROFILE_ID_RE.test(id)) return profileFormError("ID: nur Buchstaben, Ziffern, - und _ (max. 64).", $("pf-id"));
  if (type === "path") {
    const youtube = isYoutubeUrl(path);
    if (youtube && kind !== "audio") return profileFormError("Ein YouTube-Link spielt nur als Audio.", $("pf-path"));
    if (!youtube && !isWebUrl(path) && !WIN_ABS_PATH_RE.test(path)) return profileFormError("Pfad: vollständiger Windows-Pfad, z. B. " + KIND_INFO[kind].placeholder.split(" oder ")[0] + (kind === "audio" ? ", oder ein YouTube-Link" : "") + " – oder eine Webadresse (https://…)", $("pf-path"));
    if (kind === "program" && !/(\.exe|\*)$/i.test(path)) return profileFormError("Ein Programm muss auf eine .exe zeigen, mit * z. B. obs64*.exe.", $("pf-path"));
  }
  if (!IPV4_RE.test(ip)) return profileFormError("Bitte einen Ziel-PC wählen.", $("pf-ip"));
  // Only audio fades; other kinds keep the defaults (and config.yaml stays short).
  const fade = kind === "audio" && $("pf-fade").checked;
  let fadeSeconds = 5;
  if (kind === "audio") {
    fadeSeconds = Number($("pf-fade-seconds").value.replace(",", "."));
    if (!$("pf-fade-seconds").value.trim() || !(fadeSeconds >= 0.5 && fadeSeconds <= 30)) return profileFormError("Dauer: 0,5 bis 30 Sekunden", $("pf-fade-seconds"));
  }
  const mixerChannels = kind === "audio" ? parseMixerChannels($("pf-mixer-channels").value) : [];
  if (mixerChannels === null) return profileFormError("Mischpult-Kanäle: Nummern, mit Komma getrennt, z. B. 9, 10", $("pf-mixer-channels"));
  if (PROFILE_FORM.monitors.some(m => m > MAX_MONITORS)) return profileFormError(`Monitor: 1 bis ${MAX_MONITORS}`, $("pf-monitor"));
  const monitors = profileMultiMonitor() ? PROFILE_FORM.monitors : PROFILE_FORM.monitors.slice(0, 1);
  return {
    // No kind: the service takes it from the path (a file or link) or the type.
    id, title, type, ...(type === "path" ? { path } : {}), args, target_ip: ip, fullscreen: $("pf-fullscreen").checked,
    monitor: monitors[0], monitors: monitors.length > 1 ? monitors : [], position: PROFILE_FORM.position,
    fade, fade_seconds: fadeSeconds, mixer_channels: mixerChannels,
  };
}

async function saveProfile(event) {
  event.preventDefault();
  const body = readProfileForm();
  if (!body) return;
  profileFormError(null);
  $("pf-save").disabled = true;
  const edit = PROFILE_FORM.mode === "edit";
  const r = edit
    ? await api("PUT", `/desktop/profiles/${encodeURIComponent(PROFILE_FORM.id)}`, body)
    : await api("POST", "/desktop/profiles", body);
  $("pf-save").disabled = false;
  if (!r.ok || r.data.ok === false) {
    return profileFormError("Nicht gespeichert: " + (failText(r)));
  }
  $("profile-dialog").close();
  toast(`${body.title}: ${edit ? "geändert" : "angelegt"}`, true);
  DESKTOP_PROFILES_SIGNATURE = "";
  await refresh();
}

async function uploadActionFile(file) {
  const status = $("pf-upload-status");
  const button = $("pf-upload-trigger");
  const target = $("pf-ip");
  status.hidden = false;
  if (!file) { status.hidden = true; return; }
  if (!target.value || !IPV4_RE.test(target.value)) {
    status.textContent = "Bitte zuerst einen Ziel-PC wählen.";
    return;
  }
  if (file.size < 1 || file.size > 100 * 1024 * 1024) {
    status.textContent = "Die Datei muss zwischen 1 Byte und 100 MB groß sein.";
    return;
  }
  button.disabled = true;
  target.disabled = true;
  $("pf-save").disabled = true;
  $("pf-cancel").disabled = true;
  status.textContent = `Wird auf ${target.value} hochgeladen…`;
  const query = new URLSearchParams({ target_ip: target.value, filename: file.name });
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 120000);
  try {
    const response = await fetch(`/desktop/upload?${query}`, {
      method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file,
      signal: controller.signal,
    });
    let data = {};
    try { data = await response.json(); } catch (_) {}
    if (!response.ok || data.ok === false || typeof data.path !== "string") {
      status.textContent = `Upload fehlgeschlagen: ${data.reason || `HTTP ${response.status}`}`;
      return;
    }
    $("pf-path").value = data.path;
    syncProfileForm();
    status.textContent = `${file.name} auf ${target.value} hochgeladen.`;
  } catch (_) {
    status.textContent = controller.signal.aborted ? "Upload-Zeitüberschreitung." : "Upload fehlgeschlagen: Dienst nicht erreichbar.";
  } finally {
    clearTimeout(timeout);
    button.disabled = false;
    target.disabled = false;
    $("pf-save").disabled = false;
    $("pf-cancel").disabled = false;
  }
}

// Cards are built once per channel and then updated in place, so a fader that
// is being dragged is never replaced by the once-per-second refresh.
const CARDS = {};
let CARD_KEYS = "";
let CARD_REBUILD_PENDING = false;

function channelCardsAfterDrag() {
  if (CARD_REBUILD_PENDING) renderChannels(LAST_STATE);
}

function buildChannelCard(ch) {
  const card = document.createElement("div");
  card.className = "card";
  card.innerHTML = `
    <div class="scribble">
      <div class="scribble-top"><span>CH ${ch}</span><span class="solo-tag" hidden title="Am Pult auf Solo (Kopfhörer); bleibt bei Mute und Fader erhalten">SOLO</span><span class="led"></span></div>
      <div class="card-title-wrap"></div>
    </div>
    <div class="fader-strip">${faderStripHtml(ch)}</div>
    <button class="mute-key unk locked" data-action="channel-toggle" data-channel="${ch}" aria-disabled="true">MUTE</button>
    <label class="always-on-control" title="Bei Gruppen-Mute und Solo nicht stummschalten">
      <input type="checkbox" data-always-on-channel="${ch}">
      <span class="track"></span><span class="label">Immer an</span>
    </label>`;
  // The level readout sits in the scribble strip under the name.
  const db = card.querySelector(".fader-db");
  card.querySelector(".scribble").appendChild(db);
  // The age of the reading changes with every poll: written only while the
  // mouse is on the strip, where the tooltip can be read.
  card.addEventListener("pointerenter", () => { card._pointed = true; ledTitle(ch); });
  card.addEventListener("pointerleave", () => { card._pointed = false; });
  CARDS[ch] = card;
  attachFader(ch, card.querySelector(".fader"), db);
  return card;
}

function ledTitle(ch) {
  const c = LAST_STATE.channels && LAST_STATE.channels[ch];
  if (!c || !CARDS[ch]) return;
  const locked = faderBlockReason(ch);
  put(CARDS[ch].querySelector(".led"), "title",
    (locked ? `gesperrt: ${locked}` : "sicher") + ` · Fader gelesen ${fmtAge(c.fader_age_seconds)}`);
}

function updateChannelCard(ch, c) {
  const card = CARDS[ch];
  const known = c.muted !== null && c.muted !== undefined;
  const displayName = getChannelDisplayName(ch, c.name || ("Channel " + ch));
  const titleWrap = card.querySelector(".card-title-wrap");
  if (!titleWrap.querySelector("input") && titleWrap.dataset.name !== displayName) {
    put(titleWrap.dataset, "name", displayName);
    titleWrap.innerHTML = `
      <button class="card-title-btn" data-action="channel-rename" data-channel="${ch}" data-name="${escapeAttr(displayName)}"
        title="${escapeAttr(displayName)} – umbenennen, Farbe" aria-label="${escapeAttr(displayName)} umbenennen">
        <span class="card-title" data-rename-ch="${ch}">${escapeHtml(displayName).replace(/([+\/_-])/g, '$1<span class="name-break">&#8203;</span>')}</span><span class="rename-icon" aria-hidden="true">&#9998;</span>
      </button>`;
  }

  put(card.querySelector(".solo-tag"), "hidden", c.solo !== true);
  // Locked: a toggle or fader move would not be sent (js/mixer-lock.js).
  const locked = faderBlockReason(ch);
  put(card, "className", "card" + (known ? (c.muted ? " muted" : " unmuted") : "") + (locked ? " locked" : ""));
  const led = card.querySelector(".led");
  put(led, "className", "led " + (locked ? "unsafe" : "safe"));
  if (!card._pointed) put(led, "title", locked ? `gesperrt: ${locked}` : "sicher");   // with its age: ledTitle

  // A locked key sends nothing: a tap says why instead (toggleChannel).
  // Without an observed mute state it also shows no colour.
  const key = card.querySelector(".mute-key");
  const busy = TOGGLE_BUSY.has(String(ch));
  put(key, "className", "mute-key " + (!known ? "unk" : c.muted ? "on" : "off") + (busy ? " busy" : "") + (locked ? " locked" : ""));
  put(key, "disabled", false);
  putAttr(key, "aria-disabled", String(!!locked));
  put(key, "textContent", known ? "MUTE" : "MUTE ?");
  putAttr(key, "aria-pressed", known ? String(c.muted) : "mixed");
  put(key, "title", locked ? `Gesperrt: ${locked}`
    : c.muted ? "Gemutet – klicken zum Unmuten" : "Live – klicken zum Muten");
  const alwaysOn = card.querySelector("[data-always-on-channel]");
  if (c.main_output) {
    // The main L/R output is always left alone by groups and solo.
    put(alwaysOn, "checked", true);
    put(alwaysOn, "disabled", true);
    const control = alwaysOn.closest(".always-on-control");
    control.classList.toggle("fixed", true);
    put(control, "title", "Hauptausgang: Gruppen und Solo schalten ihn nie");
  } else {
    if (document.activeElement !== alwaysOn) put(alwaysOn, "checked", Boolean(c.always_on));
    put(alwaysOn, "disabled", ALWAYS_ON_BUSY.has(String(ch)) || STATE_STALE);
  }
  if (card._pointed) ledTitle(ch);
  applyStripColor(ch);
  syncFader(ch, c);
}

// The selected view (channel-views.js) only picks which strips are drawn and
// their order; channels it hides keep everything on the mixer, nothing is sent.
function renderChannels(state) {
  const wrap = $("channels");
  const chans = state.channels || {};
  const view = currentChannelView();
  const keys = channelViewKeys(Object.keys(chans), view);
  wrap.classList.toggle("stale", STATE_STALE);
  const empty = !keys.length && view && view.id !== CHANNEL_VIEW_ALL && Object.keys(chans).length > 0;
  const signature = empty ? `empty:${view.id}:${view.name}` : keys.join(",");
  // A fader being dragged keeps its strip: the cards are rebuilt (another
  // view, other channels) only when it is let go (channelCardsAfterDrag).
  CARD_REBUILD_PENDING = signature !== CARD_KEYS && Object.values(FADERS).some(f => f.dragging);
  if (CARD_REBUILD_PENDING) {
    for (const ch of Object.keys(CARDS)) if (chans[ch]) updateChannelCard(Number(ch), chans[ch]);
    return;
  }
  if (signature !== CARD_KEYS) {
    CARD_KEYS = signature;
    wrap.innerHTML = "";
    for (const k of Object.keys(CARDS)) delete CARDS[k];
    for (const k of Object.keys(FADERS)) { clearTimeout(FADERS[k].timer); delete FADERS[k]; }
    for (const ch of keys) wrap.appendChild(buildChannelCard(ch));
    if (empty) {
      const note = document.createElement("p");
      note.className = "channels-empty";
      note.textContent = `In der Ansicht „${view.name}“ sind keine Kanäle. Über ⋮ › Bearbeiten Kanäle auswählen.`;
      wrap.appendChild(note);
    }
  }
  for (const ch of keys) updateChannelCard(ch, chans[ch]);
  renderMixerLock();
}

// The key type: a file or link, or a special key without a path. A new
// key without a name takes the type's name.
function pickProfileType(type) {
  if (!PROFILE_TYPES.includes(type)) return;
  PROFILE_FORM.type = type;
  const name = PROFILE_TYPE_INFO[type].title;
  const known = Object.values(PROFILE_TYPE_INFO).map(info => info.title).filter(Boolean);
  const current = $("pf-title").value.trim();
  if (name && PROFILE_FORM.mode === "create" && (!current || known.includes(current))) {
    $("pf-title").value = name;
    if (!PROFILE_FORM.idTouched) $("pf-id").value = slugifyProfileId(name);
  }
  syncProfileForm();
}

// "clock:" or "bible:" typed into the path (as before the types): that type.
function syncProfilePath() {
  const value = $("pf-path").value;
  if (isClockPath(value) || isBiblePath(value)) {
    $("pf-path").value = "";
    pickProfileType(isClockPath(value) ? "clock" : "bible");
    return;
  }
  syncProfileForm();
}

// ---- Mission Spotlight folder (one for every Spotlight key) ---------------

function spotlightFolderError(message) {
  $("ms-error").hidden = !message;
  $("ms-error").textContent = message || "";
  $("ms-folder").classList.toggle("invalid", !!message);
  if (message) $("ms-folder").focus();
}

function syncSpotlightDialog() {
  const now = MISSION_SPOTLIGHT;
  const folder = $("ms-folder").value.trim().replace(/[\\/]+$/, "") || "Ordner";
  $("ms-hint").textContent = `Gilt für alle Mission-Spotlight-Tasten. Darin die Unterordner „${now ? now.year : "JJJJ"}_1.Quartal“ … „${now ? now.year : "JJJJ"}_4.Quartal“; gewählt wird die Datei, deren Name mit der zweistelligen Woche beginnt`
    + (now ? `, jetzt: ${folder}\\${now.subfolder}\\${now.file_prefix}… (z. B. ${now.file_prefix}_Video.mp4)` : "")
    + ". Passen mehrere, gilt die neueste.";
}

function openSpotlightDialog() {
  $("ms-folder").value = MISSION_SPOTLIGHT_FOLDER;
  spotlightFolderError(null);
  $("ms-save").disabled = false;
  syncSpotlightDialog();
  $("spotlight-dialog").showModal();
  $("ms-folder").focus();
}

async function saveSpotlightFolder(event) {
  event.preventDefault();
  const folder = $("ms-folder").value.trim();
  if (!WIN_ABS_PATH_RE.test(folder) || /[*?]/.test(folder)) {
    return spotlightFolderError("Vollständigen Ordner angeben (ohne *), z. B. I:\\Mission Spotlight");
  }
  $("ms-save").disabled = true;
  const result = await api("PUT", "/desktop/spotlight", { folder });
  $("ms-save").disabled = false;
  if (!result.ok || result.data.ok === false) return spotlightFolderError("Nicht gespeichert: " + (failText(result)));
  MISSION_SPOTLIGHT_FOLDER = result.data.folder;
  $("spotlight-dialog").close();
  toast("Mission-Spotlight-Ordner gespeichert", true);
  if ($("profile-dialog").open) syncProfileForm();
}

$("pf-type").addEventListener("click", event => {
  const key = event.target.closest("[data-type]");
  if (key) pickProfileType(key.dataset.type);
});
$("pf-spotlight-edit").addEventListener("click", openSpotlightDialog);
$("pf-upload-trigger").addEventListener("click", () => $("pf-upload-file").click());
$("pf-upload-file").addEventListener("change", event => {
  const file = event.target.files && event.target.files[0];
  uploadActionFile(file);
  event.target.value = "";
});
// "www.gemeinde.de" typed: https:// is added when the field is left, so the
// person sees what is saved.
$("pf-path").addEventListener("change", () => {
  const fixed = normalizeWebAddress($("pf-path").value);
  if (fixed !== $("pf-path").value.trim()) { $("pf-path").value = fixed; syncProfileForm(); }
});
$("spotlight-form").addEventListener("submit", saveSpotlightFolder);
$("ms-cancel").addEventListener("click", () => $("spotlight-dialog").close());
$("ms-folder").addEventListener("input", syncSpotlightDialog);
