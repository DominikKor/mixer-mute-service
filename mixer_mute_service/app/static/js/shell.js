// Mixer Mute Service UI (shell.js): what belongs to the whole page, not to one
// section: the connection notice under the header, the Hilfe window (the "M"
// in the header or the ? key: shortcuts, what the colours mean, brightness).
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.

// ---- Connection notice -----------------------------------------------------
// A strip under the header, only while something is wrong, so that it can be
// read from across the booth (the status display up in the header is small).
// Red: nothing can be sent. Amber: be careful. refresh() (app.js) feeds it
// once per poll.
const CONN_STALE_SECONDS = 30;   // the console's data is this old: say so
const CONN_FAILS_BEFORE_NOTICE = 2;  // one lost poll is no news (Wi-Fi hiccup)
let CONN_FAILS = 0;

// The notice for what the last poll found; null: all well. `info`:
// {reachable, mixerConnected, enabled (null = unknown), ageSeconds (null = unknown)}. Pure.
function connectionNotice(info) {
  if (!info.reachable) {
    return { level: "bad", text: "Dienst nicht erreichbar – nichts geht ans Pult. Die Seite verbindet sich von selbst neu.", reload: true };
  }
  if (info.enabled === false) {
    return { level: "bad", text: "Senden gesperrt (Panic) – am Pult ändert sich nichts. „Senden ein“ oben rechts erlaubt es wieder." };
  }
  if (!info.mixerConnected) {
    return { level: "bad", text: "Mixer getrennt – Mute- und Fader-Befehle sind gesperrt, bis die Verbindung wieder steht." };
  }
  if (typeof info.ageSeconds === "number" && info.ageSeconds > CONN_STALE_SECONDS) {
    return { level: "warn", text: `Pult-Daten sind ${Math.round(info.ageSeconds)} s alt – Befehle können blockiert werden, bis das Pult wieder meldet.` };
  }
  return null;
}

function renderConnectionNotice(info) {
  CONN_FAILS = info.reachable ? 0 : CONN_FAILS + 1;
  const bar = $("conn-banner");
  if (!bar) return;
  // A lost poll shows only from the second one on; the other notices at once.
  const notice = !info.reachable && CONN_FAILS < CONN_FAILS_BEFORE_NOTICE ? null : connectionNotice(info);
  if (!notice) {
    if (!bar.hidden) { bar.hidden = true; bar.textContent = ""; }
    return;
  }
  const key = notice.level + "|" + notice.text;
  if (bar.dataset.notice === key && !bar.hidden) return;   // unchanged: do not redraw every second
  bar.dataset.notice = key;
  bar.className = "conn-banner " + notice.level;
  bar.textContent = "";
  const text = document.createElement("span");
  text.className = "conn-text";
  text.textContent = notice.text;
  bar.appendChild(text);
  if (notice.reload) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Seite neu laden";
    button.addEventListener("click", () => location.reload());
    bar.appendChild(button);
  }
  bar.hidden = false;
}

// ---- Hilfe: shortcuts ------------------------------------------------------
// `match` are the KeyboardEvent.key values (js/songs.js presenterKeyAction
// decides what they do; a test keeps the two lists together).
const HELP_KEYS = [
  { keys: ["Bild ↓", "→"], match: ["PageDown", "ArrowRight"], text: "Weiter: der nächste Programmpunkt (im Lied erst die nächste Folie)" },
  { keys: ["Bild ↑", "←"], match: ["PageUp", "ArrowLeft"], text: "Zurück: im Lied die vorige Folie, sonst der Punkt davor" },
  { keys: ["Leertaste"], match: [" "], text: "Nächste Folie im laufenden Lied" },
  { keys: ["B", "."], match: ["b", "."], text: "Bild schwarz – und wieder zeigen" },
  { keys: ["H"], match: ["h"], text: "Beamer Hide / Unhide" },
  { keys: ["?"], match: ["?"], text: "Diese Hilfe" },
  { keys: ["Esc"], match: ["Escape"], text: "Schließt ein Menü oder Fenster" },
];

// ---- Hilfe: colours --------------------------------------------------------
// The colour language of the whole page. `swatch` is the CSS colour shown.
const HELP_COLORS = [
  { swatch: "var(--c-live)", name: "Grün", text: "läuft, Vorschau, in Ordnung" },
  { swatch: "var(--c-next)", name: "Blau", text: "als Nächstes, gewählt" },
  { swatch: "var(--c-warn)", name: "Gelb und Orange", text: "Solo, Licht an, Achtung (z. B. Beamer eingefroren)" },
  { swatch: "var(--c-bad)", name: "Rot", text: "stumm, auf Sendung, Fehler, gesperrt" },
  { swatch: "var(--c-off)", name: "Grau", text: "aus, nicht erreichbar, schon erledigt" },
];

// ---- Hilfe: brightness -----------------------------------------------------
const DIM_KEY = "mixer_ui_dim";
const DIM_LEVELS = [
  { id: "0", label: "Normal" },
  { id: "1", label: "Gedimmt" },
  { id: "2", label: "Sehr dunkel" },
];

function dimLevelFrom(value) {
  return DIM_LEVELS.some(level => level.id === value) ? value : "0";
}

function applyDim(level) {
  level = dimLevelFrom(level);
  if (level === "0") delete document.documentElement.dataset.dim;
  else document.documentElement.dataset.dim = level;
  return level;
}

function setDim(level) {
  level = applyDim(level);
  storeSet(DIM_KEY, level);
  renderHelpDim();
}

function renderHelpDim() {
  const box = $("help-dim");
  const current = dimLevelFrom(document.documentElement.dataset.dim || "0");
  box.textContent = "";
  for (const level of DIM_LEVELS) {
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("role", "radio");
    button.setAttribute("aria-checked", String(level.id === current));
    button.className = level.id === current ? "chosen" : "";
    button.textContent = level.label;
    button.addEventListener("click", () => setDim(level.id));
    box.appendChild(button);
  }
}

function renderHelp() {
  const keys = $("help-keys");
  keys.textContent = "";
  for (const entry of HELP_KEYS) {
    const dt = document.createElement("dt");
    entry.keys.forEach((key, index) => {
      if (index) dt.append(" oder ");
      const kbd = document.createElement("kbd");
      kbd.textContent = key;
      dt.appendChild(kbd);
    });
    const dd = document.createElement("dd");
    dd.textContent = entry.text;
    keys.append(dt, dd);
  }
  const colors = $("help-colors");
  colors.textContent = "";
  for (const entry of HELP_COLORS) {
    const li = document.createElement("li");
    const swatch = document.createElement("span");
    swatch.className = "help-swatch";
    swatch.style.background = entry.swatch;
    swatch.setAttribute("aria-hidden", "true");
    const name = document.createElement("b");
    name.textContent = entry.name;
    li.append(swatch, name, ` – ${entry.text}`);
    colors.appendChild(li);
  }
  renderHelpDim();
}

function openHelp() {
  const dialog = $("help-dialog");
  if (dialog.open) return;
  renderHelp();
  dialog.showModal();
  $("help-close").focus({ preventScroll: true });
}

function closeHelp() {
  const dialog = $("help-dialog");
  if (dialog.open) dialog.close();
}

// "?" opens and closes the Hilfe; like the presenter keys it stays out of
// fields and other windows.
function helpKeyWanted(event, target) {
  if (event.key !== "?" || event.altKey || event.ctrlKey || event.metaKey || event.repeat) return false;
  if (target && target.closest && target.closest("input, textarea, select, [contenteditable]")) return false;
  return true;
}

document.addEventListener("keydown", event => {
  if (!helpKeyWanted(event, event.target)) return;
  const dialog = $("help-dialog");
  if (dialog.open) { event.preventDefault(); closeHelp(); return; }
  if (document.querySelector("dialog[open]")) return;
  event.preventDefault();
  openHelp();
});

$("help-btn").addEventListener("click", openHelp);
$("help-close").addEventListener("click", closeHelp);
// A tap on the dimmed area around the window closes it.
$("help-dialog").addEventListener("click", event => { if (event.target === $("help-dialog")) closeHelp(); });

applyDim(storeGet(DIM_KEY));
