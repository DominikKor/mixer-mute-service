// Mixer Mute Service UI (program.js): Programm: the cue list.
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.

let PROGRAM_ITEMS = [];
// The empty list's help text (index.html), shown again after a failed load.
const PROGRAM_EMPTY_TEXT = $("program-empty").textContent;
let PROGRAM_GROUPS = {};
let PROGRAM_BUTTONS = [];
let PROGRAM_BUTTON_ALIASES = {};
let PROGRAM_BUTTON_CATEGORIES = {};
let PROGRAM_DESKTOP_PROFILES = [];
let PROGRAM_SHORTCUTS = [];        // [{id, title, ...actions}] from /shortcuts
// Preset choices per camera for the rows' camera line: {cam1: [{value, label}], ...}
let PROGRAM_CAMERA_PRESETS = { cam1: [], cam2: [] };
let PROGRAM_CAMERA_SEQ = null;  // last camera outcome already reported
let PROGRAM_LIGHT_SCENES = [];     // [{id, name}] from /lights/scenes
let PROGRAM_OBS_SCENES = null;     // scene names from OBS; null while OBS was not asked or not reachable
let PROGRAM_DRAFT = false;
let PROGRAM_STATUS = { current_id: null, next_id: null };
// When PROGRAM_STATUS came: the running row's live time counts on from its live_seconds.
let PROGRAM_STATUS_AT = 0;

function setProgramStatus(status) {
  PROGRAM_STATUS = status;
  PROGRAM_STATUS_AT = performance.now();
}
const PROGRAM_BUSY = new Set();     // play / clone in progress, per item
let PROGRAM_STOPPING = false;       // "Stopp" sent, not answered yet
const PROGRAM_SAVING = new Set();   // a save is in flight, per item
const PROGRAM_RESAVE = new Set();   // another edit arrived meanwhile
// Hide key: shows what a click does, like the title: struck through while the
// row is shown (click hides it), an open eye once hidden (click shows it again).
const ICON_EYE = `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>`;
const ICON_EYE_OFF = `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.6-7 10-7c2 0 3.8.7 5.2 1.6M22 12s-3.6 7-10 7c-2 0-3.8-.7-5.2-1.6"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2M3 3l18 18"/></svg>`;
const PROGRAM_FIELDS = [
  "time", "title", "person", "group", "playback", "translation", "lyrics", "song", "light",
  "cam1_preset", "cam2_preset", "camera_wait_seconds", "cam1_scene", "cam2_scene", "desktop", "beamer", "bible",
];
const NO_PROGRAM_BEAMER = "Beamer bleibt";
// Hide runs before the row shows anything new, unhide after it (app/api/program.py).
const PROGRAM_BEAMER_OPTIONS = [{ value: "hide", label: "Beamer hide" }, { value: "unhide", label: "Beamer unhide" }];
const PROGRAM_CAMERAS = [["cam1", "Cam 1"], ["cam2", "Cam 2"]];
// Field editors: the program rows and the shortcut dialog share their keys.
const PROGRAM_EDITORS = "#program-items, #shortcut-editor";
function onProgramEditors(type, handler) {
  document.addEventListener(type, event => {
    if (event.target.closest && event.target.closest(PROGRAM_EDITORS)) handler(event);
  });
}

// A row's recorded start offset (seconds after its time; null = not started) as the cue shows time:
// "-12:30" when it started late, "12:30" when early (same format and minus as programCountdownText).
function formatProgramDelay(seconds) {
  if (seconds === null || seconds === undefined) return "—";
  return programCountdownText(-Number(seconds));
}

function nextProgramTime() {
  const previousTime = PROGRAM_ITEMS.length ? PROGRAM_ITEMS[PROGRAM_ITEMS.length - 1].time : "";
  const nextTime = new Date();
  const parsedTime = /^(\d{2}):(\d{2})$/.exec(previousTime);
  if (parsedTime) nextTime.setHours(Number(parsedTime[1]), Number(parsedTime[2]), 0, 0);
  nextTime.setMinutes(nextTime.getMinutes() + 5);
  return `${String(nextTime.getHours()).padStart(2, "0")}:${String(nextTime.getMinutes()).padStart(2, "0")}`;
}

function programCell(row, label, content, className = "") {
  const cell = document.createElement("td");
  cell.dataset.label = label;
  if (className) cell.className = className;
  cell.appendChild(content);
  row.appendChild(cell);
}

function programTextarea(field, label, value, maxLength) {
  const input = document.createElement("textarea");
  input.dataset.programField = field;
  input.setAttribute("aria-label", label);
  input.maxLength = maxLength;
  input.value = value || "";
  input.placeholder = "Johannes 1,1\nJohannes 3,16";
  input.rows = 3;
  return input;
}

function programInput(field, label, value, type, maxLength) {
  const input = document.createElement("input");
  input.type = type;
  input.dataset.programField = field;
  input.setAttribute("aria-label", label);
  if (maxLength) input.maxLength = maxLength;
  if (field === "person") input.setAttribute("list", "program-persons");  // the names already in the program
  if (field === "time") {
    input.inputMode = "text";
    input.placeholder = "HH:MM";
    input.autocomplete = "off";
    input.setAttribute("pattern", "(?:[01]\\d|2[0-3]):[0-5]\\d");
  }
  input.value = value || "";
  return input;
}

// The options of a select are kept with their signature, so a re-render only
// rebuilds them when the list itself changed.
function setSelectOptions(select, options, placeholder, value) {
  const all = [{ value: "", label: placeholder }, ...options];
  if (value && !options.some(option => option.value === value)) {
    all.push({ value, label: `Nicht verfügbar: ${value}` });
  }
  const sig = JSON.stringify(all);
  if (select.dataset.optionsSig !== sig) {
    select.dataset.optionsSig = sig;
    select.replaceChildren(...all.map(option => {
      const node = document.createElement("option");
      node.value = option.value;
      node.textContent = option.label;
      return node;
    }));
  }
  put(select, "value", value || "");
}

function programSelect(field, label, value, options, placeholder) {
  const select = document.createElement("select");
  select.dataset.programField = field;
  select.setAttribute("aria-label", label);
  setSelectOptions(select, options, placeholder, value);
  return select;
}

// A row without a group leaves the mutes alone and only runs its actions.
// Such a row is marked red (field and summary chip): usually a group is
// wanted, so a forgotten one should stand out. Shortcuts are not marked.
const NO_PROGRAM_GROUP = "Keine Mute Gruppe";
// A row without a light scene leaves the light as it is.
const NO_PROGRAM_LIGHT = "Licht bleibt";

function programLightOptions(value) {
  const options = PROGRAM_LIGHT_SCENES.map(scene => ({ value: scene.id, label: scene.name }));
  if (value && !options.some(option => option.value === value)) options.push({ value, label: "Gelöschtes Preset" });
  return options;
}

function programGroupOptions() {
  return Object.keys(PROGRAM_GROUPS).map(group => ({ value: group, label: group }));
}

// The ✕ of a step; the song of a Liedtext step (chosen on the step).
const ICON_CLEAR = `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>`;
const ICON_SONG = `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 18V5l11-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/></svg>`;

// ---- A select with a single choice becomes a switch ------------------------
// A dropdown with one entry (e.g. one light scene) is a key that
// turns it on and off; the select stays (hidden) and holds the value.

const SINGLE_CHOICE_ICONS = {
  light: `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 18h6M10 21h4"/><path d="M12 3a6 6 0 0 0-4 10.5c.7.7 1 1.5 1 2.5h6c0-1 .3-1.8 1-2.5A6 6 0 0 0 12 3z"/></svg>`,
  group: `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 9v6h4l5 4V5L8 9z"/><path d="M16 9a4 4 0 0 1 0 6"/></svg>`,
};

function syncSingleChoice(select) {
  if (select.dataset.programCamera || select.dataset.obsScene) return;
  const real = [...select.options].filter(option => option.value);
  let toggle = select.nextElementSibling && select.nextElementSibling.classList.contains("program-single") ? select.nextElementSibling : null;
  if (real.length > 1) {
    put(select, "hidden", false);
    if (toggle) put(toggle, "hidden", true);
    return;
  }
  if (!toggle) {
    toggle = document.createElement("button");
    toggle.type = "button";
    put(toggle, "className", "program-single");
    select.after(toggle);
  }
  put(select, "hidden", true);
  put(toggle, "hidden", false);
  const option = real[0];
  const icon = SINGLE_CHOICE_ICONS[select.dataset.programField] || "";
  const text = option ? option.textContent : select.options[0].textContent;
  if (toggle.dataset.icon !== select.dataset.programField) {
    toggle.dataset.icon = select.dataset.programField;
    toggle.innerHTML = `${icon}<span></span>`;
  }
  put(toggle.querySelector("span"), "textContent", text);
  put(toggle, "disabled", !option);
  const on = !!option && select.value === option.value;
  putAttr(toggle, "aria-pressed", String(on));
  put(toggle, "title", !option ? "Nichts zur Auswahl" : on ? `${text}: aktiv (antippen: entfernen)` : `${text} verwenden`);
}

function toggleSingleChoice(toggle) {
  const select = toggle.previousElementSibling;
  const option = [...select.options].find(entry => entry.value);
  if (!option) return;
  select.value = select.value === option.value ? "" : option.value;
  syncSingleChoice(select);
  select.dispatchEvent(new Event("change", { bubbles: true }));
}

function programLegacyLabel(value) {
  if (value.startsWith("desktop:")) {
    const profile = PROGRAM_DESKTOP_PROFILES.find(p => `desktop:${p.id}` === value);
    return `Action Buttons · ${profile ? profile.title : value.slice(8)}`;
  }
  // An old duplicate key ID (catalog v10) shows as the key it now runs.
  const id = PROGRAM_BUTTON_ALIASES[value] || value;
  const button = PROGRAM_BUTTONS.find(b => b.id === id);
  if (!button) return value;
  const category = PROGRAM_BUTTON_CATEGORIES[button.category_id];
  const action = button.native_action || {};
  // A camera preset: its number before the name ("CAM1 · 3 · Kanzel").
  const label = action.type === "visca-preset"
    ? `${action.camera.toUpperCase()} · ${action.preset} · ${cameraPresetLabel(button.label)}` : button.label;
  return category ? `${category} · ${label}` : label;
}

// ---- OBS scene of a row ---------------------------------------------------
// Replaces the automatic switch to the moved camera (app/camera_program.py);
// without camera presets OBS switches to it at once.

const NO_OBS_SCENE = "OBS · automatisch";

function programObsOptions(value) {
  const options = (PROGRAM_OBS_SCENES || []).map(scene => ({ value: scene, label: `OBS · ${scene}` }));
  if (value && !options.some(option => option.value === value)) {
    options.push({ value, label: PROGRAM_OBS_SCENES ? `OBS · ${value} (fehlt in OBS)` : `OBS · ${value}` });
  }
  return options;
}

async function loadProgramObsScenes() {
  const result = await api("GET", "/program/obs-scenes", undefined, { timeout: 10000 });
  const scenes = result.ok && result.data && Array.isArray(result.data.scenes) ? result.data.scenes : null;
  if (JSON.stringify(scenes) === JSON.stringify(PROGRAM_OBS_SCENES)) return;
  PROGRAM_OBS_SCENES = scenes;
  renderProgramItems();
}

// ---- Desktop profiles of a row -----------------------------------------------
// Only the chosen profiles show, in the order they run (1., 2., …), each with
// ✕ to remove it; "+" opens the list of the others to add one at the end.

const ICON_SHORTCUT_SAVE = `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M9 20h6M12 16v4M10 7.5l4 2.5-4 2.5z"/></svg>`;
const ICON_SHORTCUT_LOAD = `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v11M7.5 9.5L12 14l4.5-4.5"/><path d="M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4"/></svg>`;
const ICON_EARLIER = `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 6l-6 6 6 6"/></svg>`;

// ---- Desktop steps (app/row_files.py) ---------------------------------------
// A row's "desktop" list runs in its order: Desktop keys (optionally with
// another file: "via:<key>|<path>"), "@freeze" / "@unfreeze" (Beamer
// einfrieren / auftauen), "@song" (the row's Liedtext), and from older rows a
// file on a PC ("file:<ip>|<path>", until a Desktop key is chosen) or a
// Steuerung key ("key:<id>"). The hidden field holds the list as JSON (paths
// may contain commas).

const STEP_FREEZE = "@freeze", STEP_UNFREEZE = "@unfreeze", STEP_SONG = "@song", STEP_BIBLE = "@bible";
// "Pfad zurücksetzen" (an arrow back), unlike the ✕ that removes the step.
const ICON_PATH_RESET = `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 12a8 8 0 1 0 2.4-5.7"/><path d="M4 4v4h4"/></svg>`;
const STEP_PSEUDO = {
  [STEP_FREEZE]: "Beamer einfrieren",
  [STEP_UNFREEZE]: "Beamer auftauen",
  [STEP_SONG]: "Liedtext",
  [STEP_BIBLE]: "Bibeltext",
};

function readSteps(control) {
  const text = control.value || "";
  if (!text) return [];
  try {
    const list = JSON.parse(text);
    return Array.isArray(list) ? list.filter(step => typeof step === "string" && step) : [];
  } catch (_) {
    return text.split(",").filter(Boolean);  // an older page's form
  }
}

function writeSteps(control, steps) { put(control, "value", JSON.stringify(steps)); }

// The Desktop key a step runs through, else "".
function stepProfileId(step) {
  if (isViaAction(step)) return parseViaAction(step).profile;
  if (STEP_PSEUDO[step] || isFileAction(step) || step.startsWith("key:")) return "";
  return step;
}

function stepProfile(step) {
  const id = stepProfileId(step);
  return id ? PROGRAM_DESKTOP_PROFILES.find(p => p.id === id) || null : null;
}

// {text, kind}: what the step is called; kind "missing" / "warn" / "pseudo" / "".
function programStepLabel(step, song) {
  if (step === STEP_SONG) {
    const known = song && SONG_INDEX.get(song);
    // Empty: the step waits for its song (a new row has one; it runs nothing until then).
    return song ? { text: `Liedtext · ${known ? songLabel(known) : song.replace(/\.(foil|pptx)$/i, "")}`, kind: "pseudo" }
      : { text: "Liedtext · Lied wählen…", kind: "pseudo song-empty" };
  }
  if (STEP_PSEUDO[step]) return { text: STEP_PSEUDO[step], kind: "pseudo" };
  if (isFileAction(step)) return { text: `${fileBaseName(parseFileAction(step).path)} · Action Button wählen`, kind: "warn" };
  if (step.startsWith("key:")) return { text: `Taste · ${programLegacyLabel(step.slice(4))}`, kind: "" };
  const profile = stepProfile(step);
  return profile ? { text: profile.title, kind: "" } : { text: `Gelöscht (${stepProfileId(step)})`, kind: "missing" };
}

// shortcut: a shortcut's steps (its Liedtext step is the song of the row it is loaded into).
function buildProgramDesktop(item, shortcut = false) {
  const box = document.createElement("div");
  box.className = "program-desktop";
  const hidden = document.createElement("input");
  hidden.type = "hidden";
  hidden.dataset.programField = "desktop";
  writeSteps(hidden, item.desktop || []);
  if (shortcut) box.dataset.shortcut = "1";
  else {
    // The row's song: chosen on its Liedtext step.
    const song = document.createElement("input");
    song.type = "hidden";
    song.dataset.programField = "song";
    song.value = item.song || "";
    box.appendChild(song);
  }
  const chosen = document.createElement("div");
  chosen.className = "program-desktop-chosen";
  const add = document.createElement("button");
  add.type = "button";
  add.className = "program-desktop-add ghost-add";
  add.setAttribute("aria-expanded", "false");
  const pick = document.createElement("div");
  pick.className = "program-desktop-pick";
  pick.hidden = true;
  const note = document.createElement("span");
  note.className = "program-desktop-note";
  chosen.append(add, note);
  // Another file for a key: path, "Durchsuchen…" (on the streaming PC), done.
  const pathEditor = document.createElement("div");
  pathEditor.className = "file-action step-path-editor";
  pathEditor.hidden = true;
  pathEditor.innerHTML = `<input type="text" class="file-path" autocomplete="off" spellcheck="false" maxlength="400"
      placeholder="Pfad oder Link, z. B. I:\\Uebersetzung\\Predigt.pdf oder https://…" aria-label="Datei oder Link für diesen Action Button">
    <div class="file-action-row"><button type="button" class="file-browse">Durchsuchen…</button>
      <button type="button" class="step-path-done" data-step-path-done="1">Fertig</button></div>
    <div class="file-kind"></div>`;
  box.append(hidden, chosen, pick, pathEditor);
  syncProgramDesktop(box);
  return box;
}

function programRowSong(box) {
  const song = box.querySelector(':scope > [data-program-field="song"]');
  return song ? song.value : "";
}

function syncProgramDesktop(box) {
  if (!box) return;
  const control = box.querySelector(':scope > [data-program-field="desktop"]');
  let steps = readSteps(control);
  const song = programRowSong(box);
  const shortcut = !!box.dataset.shortcut;
  if (song && !steps.includes(STEP_SONG)) {
    // An older row: its song ran last without a step; now it has one there (saved with the next change).
    steps = [...steps, STEP_SONG];
    writeSteps(control, steps);
  }
  // A Bibeltext key is no row step: the one step "Bibeltext" shows the passage on every Bible output.
  const profiles = PROGRAM_DESKTOP_PROFILES.filter(p => p.type !== "bible" && p.path !== "bible:")
    .map(p => ({ id: p.id, title: p.title }));
  const known = song && SONG_INDEX.get(song);
  const sig = JSON.stringify([steps, song, known ? songLabel(known) : "", profiles, PROGRAM_BUTTONS.length]);
  const add = box.querySelector(".program-desktop-add");
  const pick = box.querySelector(".program-desktop-pick");
  if (box.dataset.sig !== sig) {
    box.dataset.sig = sig;
    const chips = steps.map((step, index) => {
      const label = shortcut && step === STEP_SONG ? { text: "Liedtext · Lied des Programmpunkts", kind: "pseudo" }
        : programStepLabel(step, song);
      const chip = document.createElement("span");
      chip.className = "program-desktop-chip" + (label.kind ? ` ${label.kind}` : "");
      if (index > 0) {
        const earlier = document.createElement("button");
        earlier.type = "button";
        earlier.className = "program-desktop-earlier";
        earlier.dataset.choiceEarlier = String(index);
        earlier.innerHTML = ICON_EARLIER;
        earlier.title = `${label.text} früher ausführen (vor ${programStepLabel(steps[index - 1], song).text})`;
        earlier.setAttribute("aria-label", earlier.title);
        chip.appendChild(earlier);
      }
      const text = document.createElement("span");
      text.className = "program-desktop-chip-label";
      text.textContent = `${index + 1}. ${label.text}`;
      if (step === STEP_SONG && !shortcut) {
        // The song is chosen here: the whole label is the key (empty: "Lied wählen…").
        chip.classList.add("song-step");
        const pick = document.createElement("button");
        pick.type = "button";
        pick.className = "song-step-pick";
        pick.dataset.songStep = String(index);
        pick.innerHTML = ICON_SONG;
        pick.appendChild(text);
        pick.title = song ? `${label.text} – anderes Lied wählen` : "Lied für diesen Programmpunkt wählen";
        pick.setAttribute("aria-label", `${index + 1}. ${pick.title}`);
        chip.appendChild(pick);
      } else chip.appendChild(text);
      if (stepProfileId(step)) {
        // The key's own file, or another one chosen here.
        const path = document.createElement("button");
        path.type = "button";
        path.className = "step-path";
        path.dataset.stepPath = String(index);
        const own = isViaAction(step) ? parseViaAction(step).path : "";
        path.textContent = own ? fileBaseName(own) : "(Pfad der Taste)";
        path.title = own ? `${rowLinkName(own) ? "Link" : "Datei"}: ${own} – ändern` : "Andere Datei oder einen Link über diese Taste zeigen (Pfad…)";
        chip.appendChild(path);
        if (own) {
          const clear = document.createElement("button");
          clear.type = "button";
          clear.className = "step-path-clear";
          clear.dataset.stepPathClear = String(index);
          clear.innerHTML = ICON_PATH_RESET;
          clear.title = "Pfad zurücksetzen: wieder die Datei der Taste";
          clear.setAttribute("aria-label", clear.title);
          chip.appendChild(clear);
        }
      } else if (isFileAction(step)) {
        // An older file on a PC: choose the Desktop key that shows it.
        const select = document.createElement("select");
        select.className = "step-profile";
        select.dataset.stepProfile = String(index);
        select.setAttribute("aria-label", "Action Button für diese Datei");
        setSelectOptions(select, fileProfileOptions(), "Action Button wählen", "");
        chip.appendChild(select);
      }
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "program-desktop-remove";
      remove.dataset.choiceRemove = String(index);
      remove.innerHTML = ICON_CLEAR;
      // The Liedtext step's ✕ takes its song with it (the song runs only through its step).
      remove.title = step === STEP_SONG && song ? "Liedtext und Lied entfernen" : `${label.text} entfernen`;
      remove.setAttribute("aria-label", remove.title);
      chip.appendChild(remove);
      return chip;
    });
    box.querySelector(".program-desktop-chosen").replaceChildren(...chips, add, box.querySelector(".program-desktop-note"));
    const choices = [
      ...profiles.map(profile => ({ step: profile.id, text: profile.title, kind: "" })),
      { step: STEP_FREEZE, text: STEP_PSEUDO[STEP_FREEZE], kind: "pseudo" },
      { step: STEP_UNFREEZE, text: STEP_PSEUDO[STEP_UNFREEZE], kind: "pseudo" },
      ...(steps.includes(STEP_BIBLE) ? [] : [{ step: STEP_BIBLE, text: STEP_PSEUDO[STEP_BIBLE], kind: "pseudo" }]),
      ...(steps.includes(STEP_SONG) ? [] : [{ step: STEP_SONG, text: "Liedtext", kind: "pseudo" }]),
    ];
    pick.replaceChildren(...choices.map(choice => {
      const key = document.createElement("button");
      key.type = "button";
      key.className = "program-desktop-key" + (choice.kind ? ` ${choice.kind}` : "");
      key.dataset.choiceAdd = choice.step;
      key.textContent = choice.text;
      key.title = `${choice.text} hinzufügen (läuft als ${steps.length + 1}.)`;
      return key;
    }));
  }
  const addText = steps.length ? "Schritt hinzufügen" : "Action Button, Freeze oder Liedtext hinzufügen";
  if (add.textContent !== addText) add.innerHTML = `${ICON_PLUS}<span>${addText}</span>`;
  put(add, "title", "Action Button, Beamer einfrieren / auftauen oder Liedtext hinzufügen");
  putAttr(add, "aria-label", add.title);
  put(box.querySelector(".program-desktop-note"), "textContent", !profiles.length ? "Noch keine Action Buttons – unter Action Buttons anlegen" : "");
  putAttr(add, "aria-expanded", !pick.hidden);
}

function toggleProgramDesktopPick(add) {
  const pick = add.closest(".program-desktop").querySelector(".program-desktop-pick");
  pick.hidden = !pick.hidden;
  add.setAttribute("aria-expanded", String(!pick.hidden));
  if (!pick.hidden) pick.querySelector("button")?.focus({ preventScroll: true });
}

// Write the steps, redraw, save (the field's change).
function commitProgramSteps(box, steps, focusSelector) {
  writeSteps(box.querySelector(':scope > [data-program-field="desktop"]'), steps);
  syncProgramDesktop(box);
  const focus = focusSelector && box.querySelector(focusSelector);
  (focus || box.querySelector(".program-desktop-add"))?.focus({ preventScroll: true });
  box.querySelector(':scope > [data-program-field="desktop"]').dispatchEvent(new Event("change", { bubbles: true }));
}

function changeProgramDesktop(button) {
  const box = button.closest(".program-desktop");
  const steps = readSteps(box.querySelector(':scope > [data-program-field="desktop"]'));
  let focus = null;
  if (button.dataset.choiceAdd) {
    steps.push(button.dataset.choiceAdd);
    box.querySelector(".program-desktop-pick").hidden = true;
    focus = `[data-choice-remove="${steps.length - 1}"]`;
  } else if (button.dataset.choiceRemove) {
    const [removed] = steps.splice(Number(button.dataset.choiceRemove), 1);
    const song = box.querySelector(':scope > [data-program-field="song"]');
    if (removed === STEP_SONG && song) song.value = "";  // the song goes with its step
  } else if (button.dataset.choiceEarlier) {
    const at = Number(button.dataset.choiceEarlier);
    if (at > 0) [steps[at - 1], steps[at]] = [steps[at], steps[at - 1]];
    focus = at > 1 ? `[data-choice-earlier="${at - 1}"]` : `[data-choice-remove="${at - 1}"]`;
  }
  box.querySelector(".step-path-editor").hidden = true;
  commitProgramSteps(box, steps, focus);
  // A Liedtext step just added: straight on to its song.
  const pick = button.dataset.choiceAdd === STEP_SONG && !programRowSong(box) && box.querySelector("[data-song-step]");
  if (pick) pickStepSong(pick);
}

// "Pfad…" of a key step: the editor under the list, for that step.
function openStepPath(button) {
  const box = button.closest(".program-desktop");
  const index = Number(button.dataset.stepPath);
  const step = readSteps(box.querySelector(':scope > [data-program-field="desktop"]'))[index] || "";
  const editor = box.querySelector(".step-path-editor");
  editor.dataset.stepIndex = String(index);
  editor.hidden = false;
  const path = editor.querySelector(".file-path");
  path.value = isViaAction(step) ? parseViaAction(step).path : "";
  editor.querySelector(".file-browse").hidden = !FILE_BROWSE_AVAILABLE;
  const kind = editor.querySelector(".file-kind");
  kind.textContent = `Für ${programStepLabel(step, "").text}: leer = die Datei der Taste`;
  kind.classList.remove("bad");
  path.focus();
}

// The path editor's file (typed, or picked in "Durchsuchen…"): into its step.
function commitStepPath(editor) {
  const box = editor.closest(".program-desktop");
  const steps = readSteps(box.querySelector(':scope > [data-program-field="desktop"]'));
  const index = Number(editor.dataset.stepIndex);
  const profile = stepProfileId(steps[index] || "");
  if (!profile) return;
  // A YouTube link as the service stores it (app/youtube.py).
  const path = normalizeYoutubeUrl(editor.querySelector(".file-path").value.trim());
  const hint = fileKindText(path);
  const kind = editor.querySelector(".file-kind");
  kind.textContent = hint || "Leer: die Datei der Taste";
  kind.classList.toggle("bad", hint.startsWith("Bitte"));
  if (hint.startsWith("Bitte")) return;
  const next = path ? `via:${profile}|${path}` : profile;
  if (next === steps[index]) return;
  steps[index] = next;
  commitProgramSteps(box, steps, `[data-step-path="${index}"]`);
}

function clearStepPath(button) {
  const box = button.closest(".program-desktop");
  const steps = readSteps(box.querySelector(':scope > [data-program-field="desktop"]'));
  const index = Number(button.dataset.stepPathClear);
  steps[index] = stepProfileId(steps[index] || "") || steps[index];
  box.querySelector(".step-path-editor").hidden = true;
  commitProgramSteps(box, steps, `[data-step-path="${index}"]`);
}

// An older file step gets its Desktop key: from then on "via:<key>|<path>".
function chooseStepProfile(select) {
  const box = select.closest(".program-desktop");
  const steps = readSteps(box.querySelector(':scope > [data-program-field="desktop"]'));
  const index = Number(select.dataset.stepProfile);
  if (!select.value || !isFileAction(steps[index] || "")) return;
  steps[index] = `via:${select.value}|${parseFileAction(steps[index]).path}`;
  commitProgramSteps(box, steps, `[data-step-path="${index}"]`);
}

// The Liedtext step's key: the song search (number, book or title); "Kein
// Lied" empties the step (it stays and runs nothing until a song is chosen).
function pickStepSong(button) {
  const box = button.closest(".program-desktop");
  const row = button.closest("tr");
  openSongSearch(button, song => {
    const input = box.querySelector(':scope > [data-program-field="song"]');
    if (!input || !box.isConnected) return;
    input.value = song ? song.id : "";
    const title = row && row.querySelector('[data-program-field="title"]');
    if (song && title && !title.value.trim()) title.value = song.title;
    syncProgramDesktop(box);
    box.querySelector(`[data-song-step]`)?.focus({ preventScroll: true });
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

// ---- "Shortcut laden" ----------------------------------------------------------
// Copies a shortcut's fields into a row's own (app/program_items.py
// apply_shortcut): a copy, the fields stay visible and can be changed. Time,
// title, person and song stay the row's; with a song the shortcut's Liedtext
// file is left out (a song or a file, not both).

const SHORTCUT_FIELDS = [
  "group", "playback", "translation", "lyrics", "light", "cam1_preset", "cam2_preset",
  "camera_wait_seconds", "desktop", "cam1_scene", "cam2_scene", "beamer",
];
// The row the picker fills: its id, or "" for the new-row draft. Found again
// when a shortcut is chosen (the list may have been redrawn meanwhile).
let SHORTCUT_LOAD_TARGET = null;

function shortcutLoadRow(target) {
  if (target === null) return null;
  return target ? $("program-items").querySelector(`tr[data-program-id="${CSS.escape(target)}"]`)
    : $("program-items").querySelector(".program-draft-row");
}

function openShortcutLoad(row) {
  if (!row || !row.isConnected) return;
  SHORTCUT_LOAD_TARGET = row.dataset.programId || "";
  const title = row.querySelector('[data-program-field="title"]').value.trim();
  $("shortcut-load-title").textContent = title ? `Programmpunkt-Vorlage laden: ${title}` : "Programmpunkt-Vorlage laden";
  const list = $("shortcut-load-list");
  list.replaceChildren(...PROGRAM_SHORTCUTS.map(shortcut => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "shortcut-load-item";
    button.dataset.shortcutLoad = shortcut.id;
    const name = document.createElement("span");
    name.className = "shortcut-load-name";
    name.textContent = shortcut.title;
    const chips = document.createElement("span");
    chips.className = "program-sum-chips";
    renderProgramChips(chips, programChips({ ...shortcut, song: null }));
    button.append(name, chips);
    return button;
  }));
  $("shortcut-load-empty").hidden = PROGRAM_SHORTCUTS.length > 0;
  $("shortcut-load-dialog").showModal();
  (list.querySelector("button") || $("shortcut-load-cancel")).focus();
}

function loadShortcutIntoRow(row, shortcut) {
  if (!row || !row.isConnected) return;
  const current = readProgramRow(row);
  const loaded = { ...current };
  for (const field of SHORTCUT_FIELDS) {
    const value = shortcut[field];
    loaded[field] = Array.isArray(value) ? [...value] : (value ?? null);
  }
  if (current.song) {
    loaded.lyrics = null;
    // The row's song keeps its step (last, if the shortcut has none for it).
    if (!(loaded.desktop || []).includes(STEP_SONG)) loaded.desktop = [...(loaded.desktop || []), STEP_SONG];
  }
  fillProgramFields(row, loaded, true);
  if (row.dataset.programId) {
    // Saved like any edit of the row; the toast once it is saved (a failed
    // save has its own toast and shows what the service has).
    updateProgramItem(row).then(saved => { if (saved) toast(`Programmpunkt-Vorlage „${shortcut.title}“ geladen`, true); });
  } else {
    renderProgramSummary(row, { ...loaded, title: loaded.title || "Neuer Programmpunkt" });
    toast(`Programmpunkt-Vorlage „${shortcut.title}“ geladen – mit ✓ speichern`, true);
  }
}

// ---- Camera presets of a row (app/camera_program.py) ----------------------
// Each row may name a preset per camera. When the row starts, only the camera
// that is not live in OBS moves; OBS switches to it after the wait, then the
// other camera gets its preset (without switching).

function programCameraPresets(cameraButtons) {
  const presets = {};
  for (const [cam, camLabel] of PROGRAM_CAMERAS) {
    const named = {};
    for (const button of cameraButtons) {
      const action = button.native_action || {};
      if (action.type === "visca-preset" && action.camera === cam) {
        named[action.preset] = (button.label || "").replace(/^\s*cam\s*\d\s*(pset\s*)?/i, "").trim();
      }
    }
    presets[cam] = Array.from({ length: 16 }, (_, i) => i + 1).map(n => ({
      value: String(n), label: `${camLabel} · ${n} · ${named[n] || "ohne Namen"}`,
    }));
  }
  return presets;
}

function buildProgramCamera(item) {
  const box = document.createElement("div");
  box.className = "program-camera";
  for (const [cam, camLabel] of PROGRAM_CAMERAS) {
    const field = `${cam}_preset`;
    const placeholder = `${camLabel} · kein Preset`;
    const select = programSelect(field, `${camLabel} Preset`, item[field] ? String(item[field]) : "", PROGRAM_CAMERA_PRESETS[cam], placeholder);
    select.dataset.programCamera = cam;
    select.dataset.placeholder = placeholder;
    box.appendChild(select);
    // Always a dropdown: the scene list comes from OBS and changes.
    const sceneField = `${cam}_scene`;
    const scene = programSelect(sceneField, `${camLabel} OBS-Szene`, item[sceneField] || "", programObsOptions(item[sceneField]), NO_OBS_SCENE);
    scene.dataset.obsScene = cam;
    scene.title = `Auf diese Szene schaltet OBS, wenn ${camLabel} ihr Preset angefahren hat; automatisch: „${camLabel} Live“`;
    box.appendChild(scene);
  }
  const wait = document.createElement("label");
  wait.className = "program-camera-wait";
  wait.title = "So lange fährt die Kamera, bevor OBS auf sie umschaltet";
  const input = programInput("camera_wait_seconds", "Umschalten nach Sekunden", item.camera_wait_seconds ?? 5, "text", 4);
  input.inputMode = "decimal";
  input.placeholder = "5";
  wait.append("Umschalten nach", input, "s");
  box.appendChild(wait);
  return box;
}

// Report a camera outcome once (the switch runs in the background).
function noteCameraProgram(camera) {
  if (!camera || typeof camera.seq !== "number") return;
  const first = PROGRAM_CAMERA_SEQ === null;
  if (!first && camera.seq > PROGRAM_CAMERA_SEQ && ["done", "aborted", "failed", "skipped"].includes(camera.state)) {
    toast(`Kamera: ${camera.message}`, camera.state === "done" || camera.state === "skipped");
  }
  if (first || camera.seq > PROGRAM_CAMERA_SEQ) PROGRAM_CAMERA_SEQ = camera.seq;
}

async function checkCameraProgram() {
  const status = await api("GET", "/program/status");
  if (status.ok && status.data) noteCameraProgram(status.data.camera);
}

// kind: "program" (a row of the list), "draft" (a new row) or "shortcut"
// (the fields of a shortcut, edited in its dialog).
function buildProgramRow(item, draft = false, kind = draft ? "draft" : "program") {
  const row = document.createElement("tr");
  const shortcut = kind === "shortcut";
  if (draft) row.className = "program-draft-row program-open";
  else if (shortcut) row.className = "program-open program-shortcut-row";
  else row.dataset.programId = item.id;

  if (!shortcut) programCell(row, "", buildProgramSummary(draft), "program-summary-cell");
  const edit = (label, content, name) => programCell(row, label, content, `program-edit-cell pc-${name}`);
  if (!shortcut) edit("Uhrzeit", programInput("time", "Uhrzeit", item.time, "text", 5), "time");
  edit(shortcut ? "Name" : "Titel", programInput("title", "Titel", item.title, "text", 120), "title");
  if (!shortcut) edit("Person", programInput("person", "Person", item.person, "text", 80), "person");
  edit("Mute Gruppe", programSelect("group", "Mute Gruppe", item.group, programGroupOptions(), NO_PROGRAM_GROUP), "group");
  edit("Licht", programSelect("light", "Licht-Preset", item.light, programLightOptions(item.light), NO_PROGRAM_LIGHT), "light");

  if (!shortcut) {
    const bibleBox = document.createElement("div");
    bibleBox.className = "program-bible-box";
    bibleBox.appendChild(programTextarea("bible", "Bibelverse, eine Referenz pro Zeile", item.bible, 1000));
    const bibleChips = document.createElement("div");
    bibleChips.className = "program-bible-chips";
    bibleBox.appendChild(bibleChips);
    edit("Bibelverse", bibleBox, "bible");
  }
  edit("Beamer · vor den Action-Button-Schritten", programSelect("beamer", "Beamer", item.beamer, PROGRAM_BEAMER_OPTIONS, NO_PROGRAM_BEAMER), "beamer");
  edit("Action Buttons · Schritte in dieser Reihenfolge", buildProgramDesktop(item, shortcut), "desktop");
  edit("Kamera-Presets · nur auf der Kamera, die nicht live ist", buildProgramCamera(item), "camera");
  if (shortcut) {
    row.querySelectorAll("select[data-program-field]").forEach(syncSingleChoice);
    return row;
  }

  const actions = document.createElement("div");
  actions.className = "program-actions";
  // Left to right: Play (the big key), hide, "⋮"; a draft row: "Shortcut
  // laden" (a row has it in its "⋮"), save, cancel.
  if (draft) {
    const load = document.createElement("button");
    load.type = "button";
    load.className = "program-load-shortcut";
    load.dataset.programAction = "load-shortcut";
    load.innerHTML = `${ICON_SHORTCUT_LOAD}<span>Programmpunkt-Vorlage laden</span>`;
    load.title = "Einstellungen einer Programmpunkt-Vorlage übernehmen (Uhrzeit, Titel, Person und Lied bleiben)";
    actions.appendChild(load);
  }
  const primary = document.createElement("button");
  primary.type = "button";
  primary.className = draft ? "primary" : "program-play";
  primary.dataset.programAction = draft ? "create" : "play";
  if (!draft) primary.dataset.programId = item.id;
  primary.innerHTML = draft ? ICON_CHECK : "Play";
  primary.title = draft ? "Programmpunkt speichern" : "Programmpunkt starten";
  primary.setAttribute("aria-label", draft ? "Programmpunkt speichern" : "Programmpunkt starten");
  actions.appendChild(primary);
  if (draft) {
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "danger";
    cancel.dataset.programAction = "cancel";
    cancel.innerHTML = ICON_X;
    cancel.title = "Bearbeitung abbrechen";
    cancel.setAttribute("aria-label", "Programmpunkt abbrechen");
    actions.appendChild(cancel);
  } else {
    // Grey the row out; "Weiter" then skips it.
    const hide = document.createElement("button");
    hide.type = "button";
    hide.className = "program-hide";
    hide.dataset.programAction = "hide";
    hide.dataset.programId = item.id;
    actions.appendChild(hide);
    // Duplicate, shortcuts and delete sit in the "⋮" menu (programMenuItems).
    const menu = document.createElement("button");
    menu.type = "button";
    menu.className = "program-menu-btn";
    menu.dataset.programAction = "menu";
    menu.dataset.programId = item.id;
    menu.dataset.menuKey = `program:${item.id}`;
    menu.title = "Duplizieren, Programmpunkt-Vorlage laden oder speichern, löschen";
    menu.setAttribute("aria-haspopup", "menu");
    menu.setAttribute("aria-expanded", "false");
    menu.innerHTML = ICON_DOTS;
    actions.appendChild(menu);
  }
  programCell(row, "Aktion", actions, "program-actions-cell");
  if (draft) {
    renderProgramSummary(row, { ...item, title: item.title || "Neuer Programmpunkt" });
    row.querySelectorAll("select[data-program-field]").forEach(syncSingleChoice);
  } else updateProgramRow(row, item);
  return row;
}

// ---- Compact rows -----------------------------------------------------------
// A row shows one summary line (time, title, what it does); a tap on it opens
// the fields below it for editing. One row is open at a time; the draft row
// is always open.

const ICON_CHEVRON = `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>`;

function buildProgramSummary(draft) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "program-summary";
  button.dataset.programAction = "toggle";
  button.disabled = draft;
  button.setAttribute("aria-expanded", String(draft));
  button.innerHTML = `<span class="program-sum-when"><span class="program-sum-state"></span><span class="program-sum-time"></span><span class="program-delay">—</span></span>`
    + `<span class="program-sum-main"><span class="program-sum-head"><span class="program-sum-title"></span><span class="program-sum-person"></span><span class="program-live"></span></span><span class="program-sum-chips"></span></span>`
    + `<span class="program-sum-chevron">${ICON_CHEVRON}</span>`;
  return button;
}

// What a row does, as short chips (from the saved row, not the fields being edited).
// running: step value -> {start, kind} of the running row's steps the
// program started (GET /program/status "running"): their chips get a stop key.
function programChips(item, running = null) {
  const chips = [];
  const add = (kind, label, text, step) => {
    const chip = { kind, label, text };
    const started = running && step && running.get(step);
    if (started) chip.stop = started.start;
    chips.push(chip);
  };
  if (item.group) add("group", "Gruppe", item.group);
  if (item.light) add("light", "Licht", (PROGRAM_LIGHT_SCENES.find(scene => scene.id === item.light) || {}).name || "Gelöschtes Preset");
  if (item.bible) {
    item.bible.replace(/\r/g, "").split("\n").flatMap(line => line.split(";")).map(reference => reference.trim()).filter(Boolean).forEach(reference => {
      chips.push({ kind: "bible", label: "Bibelvers", text: reference });
    });
  }
  for (const [field, label] of [["playback", "Playback"], ["translation", "Übersetzung"], ["lyrics", "Liedtext"]]) {
    const value = item[field];
    if (!value) continue;
    // A file without its Desktop key (older row, key deleted) is marked.
    const keyless = isFileAction(value) || (isViaAction(value) && !PROGRAM_DESKTOP_PROFILES.some(p => p.id === parseViaAction(value).profile));
    add(keyless ? "warn" : "file", label, isRowFile(value) ? rowFileChipText(value) : programLegacyLabel(value), value);
  }
  if (item.song && !(item.desktop || []).includes(STEP_SONG)) {  // older: no Liedtext step of its own
    const song = SONG_INDEX.get(item.song);
    add("song", "Lied", song ? songLabel(song) : item.song.replace(/\.(foil|pptx)$/i, ""));
  }
  for (const [cam, camLabel] of PROGRAM_CAMERAS) {
    const preset = item[`${cam}_preset`];
    if (!preset) continue;
    const option = PROGRAM_CAMERA_PRESETS[cam].find(entry => entry.value === String(preset));
    const scene = item[`${cam}_scene`] ? ` → OBS ${item[`${cam}_scene`]}` : "";
    add("camera", camLabel, (option ? option.label.replace(/^[^·]*·\s*/, "") : `Preset ${preset}`) + scene);
  }
  (item.desktop || []).forEach((step, index) => {
    if (step === STEP_SONG && !item.song) return;  // an empty Liedtext step runs nothing
    const label = programStepLabel(step, item.song);
    const own = isViaAction(step) ? ` · ${fileBaseName(parseViaAction(step).path)}` : "";
    add(label.kind === "warn" || label.kind === "missing" ? "warn" : "desktop", `${index + 1}.`, label.text + own, step);
  });
  if (item.beamer) add("beamer", "Beamer", item.beamer);
  return chips;
}

// The row's title as shown: a row named like its song gets the number in front ("GHS 123 · Titel").
function programRowTitle(item) {
  const song = item.song ? SONG_INDEX.get(item.song) : null;
  const same = (a, b) => String(a).trim().toLocaleLowerCase("de") === String(b).trim().toLocaleLowerCase("de");
  return song && item.title && same(item.title, song.title) ? songLabel(song) : item.title;
}

function renderProgramSummary(row, item) {
  const summary = row.querySelector(".program-summary");
  put(summary.querySelector(".program-sum-time"), "textContent", item.time || "--:--");
  put(summary.querySelector(".program-sum-title"), "textContent", programRowTitle(item) || "Ohne Titel");
  put(summary.querySelector(".program-sum-person"), "textContent", item.person || "");
  // The running row: its steps still playing or showing get a stop key.
  const running = item.id && item.id === PROGRAM_STATUS.current_id
    ? new Map((PROGRAM_STATUS.running || []).map(entry => [entry.step, entry])) : null;
  renderProgramChips(summary.querySelector(".program-sum-chips"), programChips(item, running), !item.group);
  if (!summary.disabled) put(summary, "title", row.classList.contains("program-open") ? "Zuklappen" : "Bearbeiten");
}

// noGroup: the row has no mute group; a red chip comes first.
function renderProgramChips(box, chips, noGroup = false) {
  const sig = JSON.stringify([chips, noGroup]);
  if (box.dataset.sig === sig) return;
  box.dataset.sig = sig;
  const warn = noGroup ? [Object.assign(document.createElement("span"), {
    className: "program-chip no-group", textContent: NO_PROGRAM_GROUP,
    title: "Dieser Punkt schaltet keine Mute Gruppe – nur seine Aktionen laufen",
  })] : [];
  box.replaceChildren(...warn, ...(chips.length ? chips.map(chip => {
    const element = document.createElement("span");
    element.className = `program-chip ${chip.kind}`;
    const label = document.createElement("b");
    label.textContent = chip.label;
    element.append(label, ` ${chip.text}`);
    element.title = `${chip.label}: ${chip.text}`;
    if (chip.stop) {
      // The chips sit in the row's summary key, so the stop key is a
      // role="button" (a button may not hold another one).
      element.classList.add("has-stop");
      const text = document.createElement("span");
      text.className = "program-chip-text";
      text.append(...element.childNodes);
      const stop = document.createElement("span");
      stop.className = "program-step-stop";
      stop.setAttribute("role", "button");
      stop.tabIndex = 0;
      stop.dataset.stepStop = chip.stop;
      stop.title = `${chip.text} stoppen`;
      stop.setAttribute("aria-label", stop.title);
      element.append(text, stop);
    }
    return element;
  }) : [Object.assign(document.createElement("span"), { className: "program-chip none", textContent: "Keine Aktionen" })]));
}

function setProgramOpen(row, open) {
  if (row.classList.contains("program-draft-row")) return;
  if (open) {
    for (const other of $("program-items").querySelectorAll("tr.program-open[data-program-id]")) {
      if (other !== row) setProgramOpen(other, false);
    }
  }
  row.classList.toggle("program-open", open);
  const summary = row.querySelector(".program-summary");
  summary.setAttribute("aria-expanded", String(open));
  summary.title = open ? "Zuklappen" : "Bearbeiten";
  if (!open && row.contains(document.activeElement) && document.activeElement !== summary) summary.focus();
}

// Bring an existing row up to date in place. The field that has the focus and
// rows with an edit still being saved keep what the user typed.
function updateProgramRow(row, item) {
  fillProgramFields(row, item);
  renderProgramSummary(row, item);
  updateProgramRowState(row, item);
}

// A row's values into its fields (also the new-row draft's). Unless force,
// the field with the focus and rows with an edit still being saved keep what
// the user typed.
function fillProgramFields(row, item, force = false) {
  const editing = !force && (PROGRAM_SAVING.has(item.id) || PROGRAM_RESAVE.has(item.id));
  const groupOptions = programGroupOptions();
  for (const control of row.querySelectorAll("[data-program-field]")) {
    const field = control.dataset.programField;
    // "Datei oder Pfad…" stays chosen while its path is still being entered.
    const keep = !force && (editing || control === document.activeElement || control.value === FILE_CHOOSE);
    if (control.tagName === "SELECT" && control.dataset.programCamera) {
      const value = keep ? control.value : (item[field] ? String(item[field]) : "");
      setSelectOptions(control, PROGRAM_CAMERA_PRESETS[control.dataset.programCamera], control.dataset.placeholder, value);
    } else if (control.tagName === "SELECT") {
      const value = keep ? control.value : item[field];
      if (field === "light") {
        setSelectOptions(control, programLightOptions(value), NO_PROGRAM_LIGHT, value);
        continue;
      }
      if (control.dataset.obsScene) {
        setSelectOptions(control, programObsOptions(value), NO_OBS_SCENE, value);
        continue;
      }
      if (field === "beamer") {
        setSelectOptions(control, PROGRAM_BEAMER_OPTIONS, NO_PROGRAM_BEAMER, value);
        continue;
      }
      setSelectOptions(control, groupOptions, NO_PROGRAM_GROUP, value);
    } else if (!keep) {
      if (field === "desktop") writeSteps(control, item.desktop || []);
      else put(control, "value", Array.isArray(item[field]) ? item[field].join(",") : (item[field] ?? ""));
    }
  }
  row.querySelectorAll(".program-bible-box").forEach(syncProgramBibleChips);
  row.querySelectorAll(".program-desktop").forEach(syncProgramDesktop);
  row.querySelectorAll("select[data-program-field]").forEach(syncSingleChoice);
}

// How long the running row has been live ("0:04:12"), counted on between
// two status polls; "" without a start today (or from an older service).
function programLiveText() {
  const base = PROGRAM_STATUS.live_seconds;
  if (typeof base !== "number" || !Number.isFinite(base) || base < 0) return "";
  const seconds = Math.floor(base + Math.max(0, performance.now() - PROGRAM_STATUS_AT) / 1000);
  const minutes = Math.floor(seconds / 60) % 60;
  return `${Math.floor(seconds / 3600)}:${String(minutes).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

function updateProgramLive(row, item) {
  const live = row.querySelector(".program-live");
  if (!live) return;
  const text = item && item.id === PROGRAM_STATUS.current_id ? programLiveText() : "";
  put(live, "textContent", text);
  put(live, "title", text ? "So lange läuft dieser Programmpunkt schon" : "");
}

// Delay, running/next/done and hidden of an existing row.
function updateProgramRowState(row, item) {
  updateProgramLive(row, item);
  const delay = row.querySelector(".program-delay");
  const seconds = item.last_delay_seconds;
  put(delay, "textContent", formatProgramDelay(seconds));
  put(delay, "className", "program-delay" + (seconds === null || seconds === undefined ? ""
    : seconds > 0 ? " late" : seconds < 0 ? " early" : " ontime"));
  put(delay, "title", item.last_played_at ? `Zuletzt geklickt: ${item.last_played_at}` : "Noch nicht gestartet");
  const current = item.id === PROGRAM_STATUS.current_id;
  row.classList.toggle("program-current", current);
  row.classList.toggle("program-next", item.id === PROGRAM_STATUS.next_id);
  row.classList.toggle("program-done", !current && playedToday(item));
  const hidden = !!item.hidden;
  row.classList.toggle("program-hidden", hidden);
  const label = item.title || "Programmpunkt";
  const hide = row.querySelector('[data-program-action="hide"]');
  if (hide && hide.getAttribute("aria-pressed") !== String(hidden)) {
    putAttr(hide, "aria-pressed", String(hidden));
    hide.innerHTML = hidden ? ICON_EYE : ICON_EYE_OFF;
  }
  if (hide) {
    put(hide, "title", hidden ? "Wieder einblenden: „Weiter“ startet ihn wieder" : "Ausblenden: grau, „Weiter“ überspringt ihn");
    putAttr(hide, "aria-label", `${label} ${hidden ? "wieder einblenden" : "ausblenden und überspringen"}`);
  }
  // PLAY names its row (screen readers, the tooltip on a desktop).
  const play = row.querySelector('[data-program-action="play"]');
  if (play) {
    put(play, "title", `„${label}“ jetzt starten`);
    putAttr(play, "aria-label", `„${label}“ starten`);
  }
  const menu = row.querySelector('[data-program-action="menu"]');
  if (menu) putAttr(menu, "aria-label", `${label}: duplizieren, als Programmpunkt-Vorlage speichern, Programmpunkt-Vorlage laden oder löschen`);
}

// Rows are kept and updated in place (focus, cursor and the draft row
// survive); only new rows are built and removed ones dropped.
// The names in the Person fields, offered while typing (one spelling per name).
function programPersonNames(items) {
  const seen = new Map();
  for (const item of items) {
    for (const part of String(item.person || "").split(/\s*[,&/]\s*|\s+und\s+/)) {
      const name = part.trim();
      if (name && !seen.has(name.toLocaleLowerCase("de"))) seen.set(name.toLocaleLowerCase("de"), name);
    }
  }
  return [...seen.values()].sort((a, b) => a.localeCompare(b, "de"));
}

function renderProgramPersonNames() {
  const names = programPersonNames(PROGRAM_ITEMS);
  const list = $("program-persons");
  const sig = names.join("\n");
  if (list.dataset.sig === sig) return;
  list.dataset.sig = sig;
  list.replaceChildren(...names.map(name => Object.assign(document.createElement("option"), { value: name })));
}

function renderProgramItems() {
  renderProgramPersonNames();
  const tbody = $("program-items");
  const existing = new Map([...tbody.querySelectorAll("tr[data-program-id]")].map(row => [row.dataset.programId, row]));
  const wanted = [];
  for (const item of PROGRAM_ITEMS) {
    let row = existing.get(item.id);
    if (row) { updateProgramRow(row, item); existing.delete(item.id); }
    else row = buildProgramRow(item);
    wanted.push(row);
  }
  for (const row of existing.values()) row.remove();
  let draft = tbody.querySelector(".program-draft-row");
  if (PROGRAM_DRAFT) {
    if (!draft) {
      const last = PROGRAM_ITEMS[PROGRAM_ITEMS.length - 1];
      const group = last && name_in(PROGRAM_GROUPS, last.group) ? last.group : (Object.keys(PROGRAM_GROUPS)[0] || "");
      // An empty Liedtext step to start with: tap it and choose the song (empty, it runs nothing).
      draft = buildProgramRow({ time: nextProgramTime(), group, desktop: [STEP_SONG] }, true);
    }
    else {
      const group = draft.querySelector('[data-program-field="group"]');
      setSelectOptions(group, programGroupOptions(), NO_PROGRAM_GROUP, group.value);
      const light = draft.querySelector('[data-program-field="light"]');
      setSelectOptions(light, programLightOptions(light.value), NO_PROGRAM_LIGHT, light.value);
      for (const scene of draft.querySelectorAll("select[data-obs-scene]")) {
        setSelectOptions(scene, programObsOptions(scene.value), NO_OBS_SCENE, scene.value);
      }
      draft.querySelectorAll(".program-desktop").forEach(syncProgramDesktop);
      draft.querySelectorAll("select[data-program-field]").forEach(syncSingleChoice);
    }
    wanted.push(draft);
  } else if (draft) {
    draft.remove();
  }
  // Only move rows that are out of place: moving a row would blur its field.
  wanted.forEach((row, i) => { if (tbody.children[i] !== row) tbody.insertBefore(row, tbody.children[i] || null); });
  renderProgramAddRow();
  updateProgramCue();
  renderShortcuts();
  renderSongDock();   // js/song-dock.js: verse keys at the running row
  renderMediaDock();  // js/media-dock.js: time, pause, pages and stop of what the running row plays or shows
  renderProgramLive(); // js/program-live.js: "Noch sichtbar", the Bible dock, skipped rows
  followProgramRun(); // js/program-follow.js: the list scrolls to the running row
}

// ---- Shortcuts (app/shortcuts.py) -------------------------------------------
// What a program row does, saved under a name: a key in the Desktop section
// (Play leaves the program's order and start times alone), edited there with
// the same fields as a row, duplicated, and loaded into program rows ("⋮" →
// "Shortcut laden": a copy, see app/program_items.py apply_shortcut).

let PROGRAM_SHORTCUTS_SIG = "";
let SHORTCUT_EDIT_ID = null;  // null: a new shortcut

// The Programmpunkt-Vorlagen block under Action Buttons folds; it starts
// folded on every device and is kept open per device once opened
// (ui prefs: shortcutsOpen).
function applyShortcutsOpen(open = loadUiPrefs().shortcutsOpen === true) {
  const toggle = $("shortcuts-toggle");
  $("desktop-shortcuts").classList.toggle("folded", !open);
  $("desktop-shortcut-keys").hidden = !open;
  toggle.setAttribute("aria-expanded", String(open));
  toggle.title = `Programmpunkt-Vorlagen ${open ? "zuklappen" : "aufklappen"}`;
}

function setShortcutsOpen(open) {
  const prefs = loadUiPrefs();
  prefs.shortcutsOpen = open;
  saveUiPrefs(prefs);
  applyShortcutsOpen(open);
}

function renderShortcuts() {
  const wrap = $("desktop-shortcuts"), keys = $("desktop-shortcut-keys");
  const sig = JSON.stringify(PROGRAM_SHORTCUTS.map(s => [s.id, s.title, programChips(s).map(c => c.text)]));
  if (sig !== PROGRAM_SHORTCUTS_SIG) {
    PROGRAM_SHORTCUTS_SIG = sig;
    const tiles = PROGRAM_SHORTCUTS.map(shortcut => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "display-key program-shortcut-key";
      button.dataset.shortcutPlay = shortcut.id;
      button.title = `Programmpunkt-Vorlage „${shortcut.title}“ ausführen`;
      const led = document.createElement("span");
      led.className = "led safe";
      const title = document.createElement("span");
      title.className = "display-key-title";
      title.textContent = shortcut.title;
      const meta = document.createElement("span");
      meta.className = "display-key-meta";
      meta.textContent = programChips(shortcut).map(chip => chip.text).join(" · ") || "Keine Aktionen";
      button.append(led, title, meta);
      const menu = document.createElement("button");
      menu.type = "button";
      menu.className = "display-menu-btn";
      menu.dataset.shortcutMenu = shortcut.id;
      menu.title = `${shortcut.title}: bearbeiten, duplizieren oder löschen`;
      menu.setAttribute("aria-label", menu.title);
      menu.setAttribute("aria-haspopup", "menu");
      menu.setAttribute("aria-expanded", "false");
      menu.innerHTML = ICON_DOTS;
      const tile = document.createElement("span");
      tile.className = "display-tile program-shortcut";
      tile.append(button, menu);
      return tile;
    });
    const add = ghostAddButton("shortcut", "Programmpunkt-Vorlage hinzufügen", { size: "tile" });
    const extra = [add];
    if (!PROGRAM_SHORTCUTS.length) {
      const label = document.createElement("span");
      label.className = "desktop-launch-status";
      label.textContent = "oder im Programm über „⋮“ speichern";
      extra.push(label);
    }
    keys.replaceChildren(...tiles, ...extra);
    $("shortcuts-summary").textContent = PROGRAM_SHORTCUTS.length ? String(PROGRAM_SHORTCUTS.length) : "keine";
  }
  if (wrap.hidden) applyShortcutsOpen();
  wrap.hidden = false;
  for (const button of keys.querySelectorAll("[data-shortcut-play]")) {
    button.disabled = PROGRAM_BUSY.has(`shortcut:${button.dataset.shortcutPlay}`);
  }
}

async function saveRowAsShortcut(itemId) {
  const item = PROGRAM_ITEMS.find(entry => entry.id === itemId);
  const result = await api("POST", `/program/items/${encodeURIComponent(itemId)}/shortcut`);
  if (!result.ok || result.data.ok === false) { toast(failText(result), false); return; }
  toast(`„${item ? item.title : "Programmpunkt"}“ als Programmpunkt-Vorlage unter Action Buttons gespeichert`, true);
  await loadProgramItems();
}

function openShortcutDialog(shortcutId) {
  const shortcut = shortcutId ? PROGRAM_SHORTCUTS.find(s => s.id === shortcutId) : null;
  if (shortcutId && !shortcut) return toast("Programmpunkt-Vorlage nicht gefunden", false);
  SHORTCUT_EDIT_ID = shortcut ? shortcut.id : null;
  $("shortcut-dialog-title").textContent = shortcut ? "Programmpunkt-Vorlage bearbeiten" : "Neue Programmpunkt-Vorlage";
  $("shortcut-error").hidden = true;
  $("shortcut-save").disabled = false;
  $("shortcut-editor").replaceChildren(buildProgramRow(shortcut || { title: "" }, false, "shortcut"));
  $("shortcut-dialog").showModal();
  $("shortcut-editor").querySelector('[data-program-field="title"]').focus();
}

async function saveShortcut(event) {
  event.preventDefault();
  const row = $("shortcut-editor").querySelector("tr");
  const { time, person, ...body } = readProgramRow(row);
  const error = message => { $("shortcut-error").hidden = false; $("shortcut-error").textContent = message; };
  $("shortcut-error").hidden = true;
  if (!body.title) return setFieldError(row.querySelector('[data-program-field="title"]'), "Bitte einen Namen eingeben.");
  $("shortcut-save").disabled = true;
  const result = SHORTCUT_EDIT_ID
    ? await api("PUT", `/shortcuts/${encodeURIComponent(SHORTCUT_EDIT_ID)}`, body)
    : await api("POST", "/shortcuts", body);
  $("shortcut-save").disabled = false;
  if (!result.ok || result.data.ok === false) return error("Nicht gespeichert: " + (failText(result)));
  $("shortcut-dialog").close();
  toast(`Programmpunkt-Vorlage „${body.title}“ gespeichert`, true);
  await loadProgramItems();
}

async function duplicateShortcut(shortcutId) {
  const result = await api("POST", `/shortcuts/${encodeURIComponent(shortcutId)}/duplicate`);
  if (!result.ok || result.data.ok === false) { toast(failText(result), false); return; }
  await loadProgramItems();
  openShortcutDialog(result.data.shortcut.id);
}

async function deleteShortcut(shortcutId, anchor) {
  const shortcut = PROGRAM_SHORTCUTS.find(s => s.id === shortcutId);
  if (!shortcut || !anchor || !anchor.isConnected) return;
  if (!(await confirmDelete(anchor, `Programmpunkt-Vorlage „${shortcut.title}“ löschen?`))) return;
  const result = await api("DELETE", `/shortcuts/${encodeURIComponent(shortcutId)}`);
  if (!result.ok || result.data.ok === false) { toast(failText(result), false); return; }
  toast(`Programmpunkt-Vorlage „${shortcut.title}“ gelöscht`, true);
  await loadProgramItems();
}

async function playShortcut(shortcutId, button) {
  const shortcut = PROGRAM_SHORTCUTS.find(s => s.id === shortcutId);
  const key = `shortcut:${shortcutId}`;
  if (PROGRAM_BUSY.has(key)) return;
  PROGRAM_BUSY.add(key);
  button.disabled = true;
  try {
    programPlayToast(await api("POST", `/shortcuts/${encodeURIComponent(shortcutId)}/play`, undefined, { timeout: 30000 }));
    await refreshSongLive();
  } finally {
    PROGRAM_BUSY.delete(key);
    button.disabled = false;
    await refresh();
  }
  if (!shortcut) await loadProgramItems();
}

async function loadProgramItems() {
  const [items, groups, buttons, desktop, status, scenes, shortcuts] = await Promise.all([
    api("GET", "/program/items"), api("GET", "/groups"), api("GET", "/companion/buttons"),
    api("GET", "/desktop/profiles"), api("GET", "/program/status"), api("GET", "/lights/scenes"),
    api("GET", "/shortcuts"),
  ]);
  if (scenes.ok && Array.isArray(scenes.data.scenes)) PROGRAM_LIGHT_SCENES = scenes.data.scenes;
  if (shortcuts.ok && Array.isArray(shortcuts.data.shortcuts)) PROGRAM_SHORTCUTS = shortcuts.data.shortcuts;
  if (status.ok && status.data) setProgramStatus(status.data);
  if (!items.ok || !Array.isArray(items.data) || !groups.ok || !buttons.ok || !desktop.ok) {
    $("program-empty").hidden = false;
    $("program-empty").textContent = "Programmdaten konnten nicht geladen werden";
    return;
  }
  $("program-empty").textContent = PROGRAM_EMPTY_TEXT;
  PROGRAM_ITEMS = items.data;
  PROGRAM_GROUPS = groups.data;
  // Camera presets and the light and mixer keys left Steuerung but program
  // rows can still run them.
  PROGRAM_BUTTONS = [...(buttons.data.buttons || []), ...(buttons.data.camera_buttons || []), ...(buttons.data.catalog_buttons || [])];
  PROGRAM_BUTTON_ALIASES = buttons.data.button_aliases || {};
  PROGRAM_BUTTON_CATEGORIES = { cameras: "Kameras", light: "Licht", mixer: "Mixer", ...Object.fromEntries((buttons.data.categories || []).map(category => [category.id, category.name])) };
  PROGRAM_DESKTOP_PROFILES = desktop.data.profiles || [];
  PROGRAM_CAMERA_PRESETS = programCameraPresets(buttons.data.camera_buttons || []);
  noteCameraProgram(PROGRAM_STATUS.camera);
  renderProgramItems();
}

// After a scene was saved or deleted in the Licht section.
async function loadProgramLightScenes() {
  const result = await api("GET", "/lights/scenes");
  if (!result.ok || !Array.isArray(result.data.scenes)) return;
  PROGRAM_LIGHT_SCENES = result.data.scenes;
  renderProgramItems();
}

// Starts and the current/next row as other devices see them (every 5 s).
// A step's stop key (POST /program/stop {"step": start id}): music fades
// out, a video or document closes; the row's other steps keep running.
async function stopProgramStep(key) {
  if (key.getAttribute("aria-disabled") === "true") return;
  key.setAttribute("aria-disabled", "true");
  const name = key.title.replace(/ stoppen$/, "");
  try {
    const result = await api("POST", "/program/stop", { step: key.dataset.stepStop });
    if (!result.ok || result.data.ok === false) {
      toast(`${name}: ${(result.data && result.data.reason) || "HTTP " + result.status}`, false);
    } else {
      toast(`${name} gestoppt`, true);
    }
  } finally {
    key.removeAttribute("aria-disabled");
    const status = await api("GET", "/program/status");
    if (status.ok && status.data) {
      setProgramStatus(status.data);
      renderProgramItems();
    }
  }
}

async function refreshProgramState() {
  if (!STAGE.on && !$("program-items").closest(".panel").classList.contains("open")) return;
  const [items, status] = await Promise.all([api("GET", "/program/items"), api("GET", "/program/status")]);
  if (!items.ok || !Array.isArray(items.data) || !status.ok) return;
  PROGRAM_ITEMS = items.data;
  setProgramStatus(status.data);
  noteCameraProgram(PROGRAM_STATUS.camera);
  renderProgramItems();
}

function playedToday(item) {
  if (!item || !item.last_played_at) return false;
  const d = new Date();
  const today = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  return item.last_played_at.startsWith(today);
}

// "930", "9:30", "9.30", "0930" -> "09:30"; anything else stays as typed
// (and the field shows it as invalid).
function normalizeProgramTime(value) {
  const m = /^\s*(\d{1,2})(?:[:.,h ]?(\d{2}))?\s*$/.exec(value || "");
  if (!m) return (value || "").trim();
  let hours = m[1], minutes = m[2];
  if (minutes === undefined) {
    if (hours.length > 2) return value.trim();
    minutes = "00";
  }
  if (Number(hours) > 23 || Number(minutes) > 59) return value.trim();
  return `${hours.padStart(2, "0")}:${minutes}`;
}

function clockText(date) {
  return [date.getHours(), date.getMinutes(), date.getSeconds()].map(n => String(n).padStart(2, "0")).join(":");
}

// The moment a row's "HH:MM" means (the same rule as scheduled_occurrence in app/program_items.py):
// with an anchor (when a row that ran in this run was scheduled) the anchor's day, so the rows of
// a run stay together; else the occurrence closest to now (yesterday, today or tomorrow), exactly
// 12 h away counts as today.
function programDue(time, now, anchor) {
  const [h, m] = time.split(":").map(Number);
  const on = (base, shift) => new Date(base.getFullYear(), base.getMonth(), base.getDate() + shift, h, m, 0, 0);
  if (anchor) return on(anchor, 0);
  return [0, -1, 1].map(shift => on(now, shift)).reduce((best, at) => Math.abs(at - now) < Math.abs(best - now) ? at : best);
}

// When the row that started last today was scheduled ("started at" minus its delay), or null.
function programRunAnchor() {
  const current = PROGRAM_ITEMS.find(item => item.id === PROGRAM_STATUS.current_id);
  if (!current || !playedToday(current) || typeof current.last_delay_seconds !== "number") return null;
  const at = new Date(current.last_played_at);
  return isNaN(at) ? null : new Date(at.getTime() - current.last_delay_seconds * 1000);
}

// Only the duration: "12:30" (m:ss) to go, "1:05:30" (h:mm:ss) from an hour on; late with a minus
// in front ("-12:30", "-1:05:30"; the cue turns red as well, class "late").
function programCountdownText(diff) {
  const abs = Math.abs(diff);
  const pad = n => String(n).padStart(2, "0");
  const text = abs >= 3600 ? `${Math.floor(abs / 3600)}:${pad(Math.floor(abs % 3600 / 60))}:${pad(abs % 60)}`
    : `${Math.floor(abs / 60)}:${pad(abs % 60)}`;
  return diff < 0 ? `-${text}` : text;
}

// Before today's run has started (no anchor), a row more than
// PROGRAM_COUNTDOWN_MAX_S away is another day's plan (the evening before, a
// rehearsal): no countdown, rather than "-11:56:19" in red.
const PROGRAM_COUNTDOWN_MAX_S = 3 * 3600;
function programCountdownShown(diff, anchored) {
  return anchored || Math.abs(diff) <= PROGRAM_COUNTDOWN_MAX_S;
}

// Clock, the next row and the time until it is due.
function updateProgramCue() {
  const liveRow = PROGRAM_STATUS.current_id
    && $("program-items").querySelector(`tr[data-program-id="${CSS.escape(PROGRAM_STATUS.current_id)}"]`);
  if (liveRow) updateProgramLive(liveRow, { id: PROGRAM_STATUS.current_id });
  const stop = $("program-stop-btn");
  put(stop, "disabled", !PROGRAM_STATUS.started || PROGRAM_STOPPING);
  put(stop, "title", PROGRAM_STATUS.started
    ? `Stopp: ${PROGRAM_STATUS.started === 1 ? "das" : `die ${PROGRAM_STATUS.started}`} vom Programmablauf Gestartete beenden (Musik blendet aus, Fenster und Bilder gehen zu)`
    : "Stopp: nichts vom Programmablauf läuft");
  const now = new Date();
  put($("program-clock"), "textContent", clockText(now));
  const next = PROGRAM_ITEMS.find(item => item.id === PROGRAM_STATUS.next_id);
  const go = $("program-go-btn");
  const count = $("program-cue-count");
  // In the running row's song Weiter steps the song first (programWeiter).
  const weiter = programWeiter();
  const said = programWeiterText(weiter, SONG_LIVE.song ? songDisplaySlides(SONG_LIVE.song, SONG_SETTINGS || {}) : [], next);
  put(go.dataset, "step", weiter.step);
  $("program-cue-label").classList.toggle("warn", !!weiter.song_down || (weiter.step === "row" && !!PROGRAM_STATUS.next_chosen));
  put($("program-go-sub"), "textContent", said.sub);
  put($("program-go-sub"), "hidden", !said.sub);
  putAttr(go, "aria-label", said.sub ? `Weiter: ${said.title}` : "Weiter");
  put(go, "disabled", weiter.step === "end" || (PROGRAM_BUSY.size > 0 && !programSongStep(weiter)));
  const back = programZurueck();
  const backSaid = programZurueckText(back, PROGRAM_ITEMS.find(item => item.id === back.back_id));
  const backKey = $("program-back-btn");
  put(backKey.dataset, "step", back.step);
  put($("program-back-sub"), "textContent", backSaid.sub);
  put($("program-back-sub"), "hidden", !backSaid.sub);
  put(backKey, "title", backSaid.title);
  putAttr(backKey, "aria-label", backSaid.sub ? `Zurück: ${backSaid.title}` : "Zurück");
  put(backKey, "disabled", back.step === "none" || (PROGRAM_BUSY.size > 0 && !programSongStep(back)));
  if (["slide", "blank", "page", "hide"].includes(weiter.step)) {
    put($("program-cue-label"), "textContent", said.label);
    put($("program-cue-title"), "textContent", said.text);
    put(count, "textContent", "");
    count.classList.toggle("late", false);
    put(go, "title", said.title);
    return;
  }
  if (!next) {
    put($("program-cue-label"), "textContent", PROGRAM_ITEMS.length ? "Programm" : "Als Nächstes");
    put($("program-cue-title"), "textContent", PROGRAM_ITEMS.length ? "Ende – alle Punkte gestartet" : "Noch keine Programmpunkte");
    put(count, "textContent", "");
    count.classList.toggle("late", false);
    put(go, "title", "Kein weiterer Programmpunkt");
    return;
  }
  put($("program-cue-label"), "textContent", weiter.song_down ? said.label
    : PROGRAM_STATUS.next_chosen ? "Als Nächstes – mit Zurück gewählt" : "Als Nächstes");
  put($("program-cue-title"), "textContent", `${next.time} · ${programRowTitle(next)}${next.person ? " · " + next.person : ""}`);
  put(go, "title", weiter.song_down ? said.title : `„${next.title}“ starten`);
  if (!/^\d{2}:\d{2}$/.test(next.time || "")) {  // a row without a time has nothing to count down to
    put(count, "textContent", "");
    count.classList.toggle("late", false);
    return;
  }
  const anchor = programRunAnchor();
  const due = programDue(next.time, now, anchor);
  const diff = Math.round((due - now) / 1000);
  const shown = programCountdownShown(diff, !!anchor);
  put(count, "textContent", shown ? programCountdownText(diff) : "");
  count.classList.toggle("late", shown && diff < 0);
}

// The verse keys under the row's Bibelverse field: one per reference, each
// shows that verse now. Rebuilt only when the references change, so a key
// under a finger is never replaced by a status poll.
function syncProgramBibleChips(box) {
  const textarea = box.querySelector('[data-program-field="bible"]');
  const target = box.querySelector(".program-bible-chips");
  if (!textarea || !target) return;
  const references = (textarea.value || "").replace(/\r/g, "").split("\n").flatMap(line => line.split(";"))
    .map(reference => reference.trim()).filter(Boolean);
  const saved = !!box.closest("tr[data-program-id]");
  const key = JSON.stringify([saved, references]);
  if (target.dataset.references === key) return;
  target.dataset.references = key;
  const chips = references.map(reference => {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "program-bible-input-chip";
    chip.dataset.bibleReference = reference;
    chip.textContent = reference;
    chip.disabled = !saved;
    chip.title = saved ? `${reference} sofort live auf allen Bibel-Ausgaben` : "Erst speichern, dann anzeigen";
    return chip;
  });
  // Next to the verses: their stop, the Bible text off on every output again
  // (the stop key of the running row's steps).
  if (saved && references.length) {
    const stop = document.createElement("button");
    stop.type = "button";
    stop.className = "program-step-stop program-bible-stop";
    stop.dataset.bibleStop = "";
    stop.title = "Bibeltext auf allen Ausgaben ausblenden";
    stop.setAttribute("aria-label", stop.title);
    chips.push(stop);
  }
  target.replaceChildren(...chips);
}

async function hideBibleText(element) {
  if (element.getAttribute("aria-busy") === "true") return;
  element.setAttribute("aria-busy", "true");
  const result = await api("POST", "/bible/hide");
  element.removeAttribute("aria-busy");
  if (!result.ok || result.data.ok === false) toast(result.data.reason || "Bibeltext nicht ausgeblendet", false);
  else if (result.data.warning) toast(`Bibeltext ausgeblendet · ${result.data.warning}`, false);
  else toast("Bibeltext ausgeblendet", true);
  if (typeof refreshObsStatus === "function") refreshObsStatus();
}

function readProgramRow(row) {
  const result = {};
  for (const field of PROGRAM_FIELDS) {
    const control = row.querySelector(`[data-program-field="${field}"]`);
    if (control && field === "time") control.value = normalizeProgramTime(control.value);
    result[field] = control ? control.value.trim() : "";
  }
  for (const field of ["playback", "translation", "lyrics", "song", "light", "cam1_scene", "cam2_scene", "beamer"]) {
    if (result[field] === FILE_CHOOSE) result[field] = null;  // file chosen, path not entered yet
    result[field] ||= null;
  }
  const steps = row.querySelector('[data-program-field="desktop"]');
  result.desktop = steps ? readSteps(steps) : [];
  for (const [cam] of PROGRAM_CAMERAS) {
    result[`${cam}_preset`] = result[`${cam}_preset`] ? Number(result[`${cam}_preset`]) : null;
  }
  result.camera_wait_seconds ||= null;  // empty: the service's default
  return result;
}

// What is wrong with a row's entries, found before anything is sent: {field, message}
// or null. The service checks the same (app/program_items.py); here the field
// says it right away.
function programDataProblem(data) {
  if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(data.time || "")) {
    return { field: "time", message: "Uhrzeit bitte als HH:MM eingeben, z. B. 10:30." };
  }
  if (!data.title) return { field: "title", message: "Bitte einen Titel eingeben." };
  if (data.title.length > 120) return { field: "title", message: "Der Titel ist zu lang (höchstens 120 Zeichen)." };
  return null;
}

// Marks the offending field of a row; true when the row can be sent.
function checkProgramRow(row, data) {
  for (const field of row.querySelectorAll(".invalid[data-program-field]")) clearFieldError(field);
  const problem = programDataProblem(data);
  if (!problem) return true;
  const control = row.querySelector(`[data-program-field="${problem.field}"]`);
  if (row.dataset.programId) setProgramOpen(row, true);
  setFieldError(control, problem.message);
  return false;
}

async function createProgramItem(row) {
  const button = row.querySelector('[data-program-action="create"]');
  if (button.disabled) return;
  const data = readProgramRow(row);
  if (!checkProgramRow(row, data)) return;
  button.disabled = true;
  try {
    const result = await api("POST", "/program/items", data);
    if (!result.ok || result.data.ok === false) { toast(failText(result), false); return; }
    PROGRAM_DRAFT = false;
    await loadProgramItems();
    toast("Programmpunkt angelegt", true);
  } finally {
    button.disabled = false;
  }
}

async function cloneProgramItem(itemId, button) {
  const item = PROGRAM_ITEMS.find(entry => entry.id === itemId);
  if (!item || PROGRAM_BUSY.has(itemId)) return;
  PROGRAM_BUSY.add(itemId);
  button.disabled = true;
  try {
    const result = await api("POST", `/program/items/${encodeURIComponent(itemId)}/duplicate`);
    if (!result.ok || result.data.ok === false) { toast(failText(result), false); return; }
    await loadProgramItems();
    toast(`„${item.title}“ dupliziert`, true);
  } finally {
    PROGRAM_BUSY.delete(itemId);
    button.disabled = false;
  }
}

// One save per item at a time; an edit made while a save is in flight is sent
// right after it (with the row's values at that moment), never dropped.
// Resolves true once the row (with this edit) is saved, false if not.
const PROGRAM_SAVE_RUNS = new Map();  // item id -> the running save's promise

function updateProgramItem(row) {
  const itemId = row.dataset.programId;
  if (!itemId) return Promise.resolve(false);
  if (PROGRAM_SAVING.has(itemId)) {
    PROGRAM_RESAVE.add(itemId);  // the running save sends it right after
    return PROGRAM_SAVE_RUNS.get(itemId) || Promise.resolve(false);
  }
  const run = saveProgramItem(row, itemId);
  PROGRAM_SAVE_RUNS.set(itemId, run);
  run.finally(() => { if (PROGRAM_SAVE_RUNS.get(itemId) === run) PROGRAM_SAVE_RUNS.delete(itemId); });
  return run;
}

async function saveProgramItem(row, itemId) {
  PROGRAM_SAVING.add(itemId);
  let result;
  try {
    do {
      PROGRAM_RESAVE.delete(itemId);
      const data = readProgramRow(row);
      // A wrong entry is marked in its field and stays there to be fixed;
      // the saved row is not touched (no reload that would swallow the text).
      if (!checkProgramRow(row, data)) return false;
      result = await api("PUT", `/program/items/${encodeURIComponent(itemId)}`, data);
      if (!result.ok || result.data.ok === false) {
        PROGRAM_RESAVE.delete(itemId);
        toast(failText(result), false);
        break;
      }
    } while (PROGRAM_RESAVE.has(itemId) && row.isConnected);
  } finally {
    PROGRAM_SAVING.delete(itemId);
  }
  if (result.ok && result.data.ok !== false && result.data.item) {
    PROGRAM_ITEMS = PROGRAM_ITEMS.map(item => item.id === itemId ? result.data.item : item);
    renderProgramItems();
    return true;
  }
  await loadProgramItems();  // show what the service really has
  return false;
}

async function toggleProgramHidden(itemId, button) {
  const item = PROGRAM_ITEMS.find(entry => entry.id === itemId);
  if (!item || button.disabled) return;
  const hidden = !item.hidden;
  button.disabled = true;
  try {
    const result = await api("POST", `/program/items/${encodeURIComponent(itemId)}/hidden`, { hidden });
    if (!result.ok || result.data.ok === false) { toast(failText(result), false); return; }
    toast(hidden ? `„${item.title}“ ausgeblendet – „Weiter“ überspringt ihn` : `„${item.title}“ wieder eingeblendet`, true);
    await loadProgramItems();  // "Als Nächstes" may have changed
  } finally {
    button.disabled = false;
  }
}

async function deleteProgramItem(itemId, button) {
  const item = PROGRAM_ITEMS.find(entry => entry.id === itemId);
  if (!item || !(await confirmDelete(button, `Programmpunkt „${item.title}“ löschen?`))) return;
  const result = await api("DELETE", `/program/items/${encodeURIComponent(itemId)}`);
  if (!result.ok || result.data.ok === false) { toast(failText(result), false); return; }
  PROGRAM_ITEMS = PROGRAM_ITEMS.filter(entry => entry.id !== itemId);
  renderProgramItems();
  // A deleted row can be taken back: the same fields, as a new row (it
  // sorts back in by its time; "played" marks are not restored).
  toastAction(`Programmpunkt „${item.title}“ gelöscht`, "Rückgängig", () => restoreProgramItem(item));
}

async function restoreProgramItem(item) {
  const result = await api("POST", "/program/items", programRestoreBody(item));
  if (!result.ok || result.data.ok === false) { toast(failText(result), false); return; }
  if (item.hidden && result.data.item) await api("POST", `/program/items/${encodeURIComponent(result.data.item.id)}/hidden`, { hidden: true });
  await loadProgramItems();
  toast(`„${item.title}“ wiederhergestellt`, true);
}

// The fields of a row the service takes for a new row (no id, no played marks).
function programRestoreBody(item) {
  const body = { ...item };
  for (const key of ["id", "last_delay_seconds", "last_played_at", "hidden"]) delete body[key];
  return body;
}

// A row runs best effort per area (app/api/program.py): what did not work,
// named briefly, in one line.
const PROGRAM_AREA_LABELS = {
  mixer: "Mischpult", light: "Licht", beamer: "Beamer", playback: "Playback", translation: "Übersetzung",
  lyrics: "Liedtext", desktop: "Action Buttons", song: "Lied", cameras: "Kameras", freeze: "Beamer freeze",
  faders: "Fader",
};
const PROGRAM_AREA_REASONS = [
  [/no mixer connection|not connected/i, "nicht verbunden"],
  [/link stale|no data from mixer/i, "keine Daten vom Pult"],
  [/panic/i, "Panic aktiv"],
  [/display agent unavailable|unavailable|timed? ?out|no answer/i, "keine Antwort"],
  [/^unknown group$/i, "Mute Gruppe gelöscht"],
  [/^unknown button$/i, "Taste gelöscht"],
  [/^unknown light scene$/i, "Lichtszene gelöscht"],
  [/^unknown song$/i, "Lied nicht gefunden"],
  [/^unknown desktop profile/i, "Action Button gelöscht"],
  [/song library not loaded/i, "Liedbibliothek nicht geladen"],
  [/freeze state is unknown/i, "Freeze-Zustand unbekannt (in Steuerung unter „Freeze-Zustand festlegen“ setzen)"],
  [/switches mutes/i, "Taste schaltet Mutes (die Mute Gruppe des Punkts tut das)"],
];

function programReasonText(reason) {
  const known = PROGRAM_AREA_REASONS.find(([pattern]) => pattern.test(reason));
  return known ? known[1] : reason;
}

// "Desktop: Logo: keine Antwort" – the desktop area names its profiles.
function programAreaText(area, entry) {
  // The group's stored fader values were not set before it unmuted (the
  // mutes have their own area, "Mischpult").
  if (area === "faders") {
    const channels = (entry.details || []).map(detail => detail.channel).filter(ch => ch !== undefined);
    const which = channels.length ? ` (Kanal ${channels.join(", ")} unsicher)` : "";
    return `Fader nicht gesetzt: ${programReasonText(String(entry.reason || "fehlgeschlagen"))
      .replace(/^unsafe group operation$/i, "Wert unbekannt")}${which}`;
  }
  const parts = String(entry.reason || "fehlgeschlagen").split("; ").map(part => {
    const named = area === "desktop" && /^(.+?): (.+)$/.exec(part);
    return named ? `${named[1]}: ${programReasonText(named[2])}` : programReasonText(part);
  });
  return `${PROGRAM_AREA_LABELS[area] || area}: ${parts.join(", ")}`;
}

function programPlayToast(result) {
  const title = result.data && result.data.title ? `„${result.data.title}“` : "Programmpunkt";
  // What the camera part said is in this toast; later outcomes come from the status.
  const cameraSeq = result.data && result.data.camera && result.data.camera.seq;
  if (typeof cameraSeq === "number") PROGRAM_CAMERA_SEQ = Math.max(PROGRAM_CAMERA_SEQ ?? 0, cameraSeq);
  const areas = result.ok && result.data && result.data.areas;
  if (areas && result.data.ok === false) {
    // Some areas did not work: one line with all of them, the rest ran.
    const failed = Object.entries(areas).filter(([, entry]) => !entry.ok).map(([area, entry]) => programAreaText(area, entry));
    const ran = Object.values(areas).some(entry => entry.ok || entry.partial);
    toast(`${title} ${ran ? "gestartet" : "– nichts ausgeführt"} – ${failed.join("; ")}`, false);
    noteSongScreensFailed(result.data.song);
    const wait = result.data.camera && result.data.camera.switch_in_seconds;
    if (wait) setTimeout(checkCameraProgram, (wait + 4) * 1000);
    return;
  }
  if (!result.ok || result.data.ok === false) {
    // Name the action that failed and why (e.g. a file missing on the target PC).
    const failed = ((result.data && result.data.linked_actions) || []).find(action => action.ok === false);
    const detail = failed && failed.reason ? ` – ${failed.file ? failed.file + ": " : ""}${failed.reason}` : "";
    if (result.data && result.data.reason === "program moved on") {
      toast("Schon weiter: der nächste Punkt wurde gerade gestartet (anderes Gerät oder doppelt getippt)", "info");
      return;
    }
    toast(`${title}: ${(result.data && result.data.reason) || "HTTP " + result.status}${detail}`, false);
  } else {
    const camera = result.data.camera && result.data.camera.message ? ` · ${result.data.camera.message}` : "";
    toast(`${title} gestartet · ${formatProgramDelay(result.data.delay_seconds)}${camera}`, true);
    noteSongScreensFailed(result.data.song);   // js/song-screens.js: a lyrics screen that missed it
    // A step meant for several monitors that showed on one (an older display agent, app/monitors.py).
    for (const action of result.data.linked_actions || []) {
      if (action.warning) toast(`${action.file ? action.file + ": " : ""}${action.warning}`, false);
    }
    // Switching follows in the background: ask for the outcome once it is due.
    const wait = result.data.camera && result.data.camera.switch_in_seconds;
    if (wait) setTimeout(checkCameraProgram, (wait + 4) * 1000);
  }
}

const PROGRAM_STARTING_POLL_MS = 700;
async function programStartingState() {
  const [status] = await Promise.all([api("GET", "/program/status"), refreshSongLive()]);
  if (!status.ok || !status.data || !PROGRAM_BUSY.size || status.data.current_id === PROGRAM_STATUS.current_id) return;
  setProgramStatus(status.data);   // the camera's outcome is in the start's own answer
  renderProgramItems();
  renderSongLive();
}

async function startProgram(key, path, button) {
  if (PROGRAM_BUSY.has(key)) return;
  PROGRAM_BUSY.add(key);
  button.disabled = true;
  updateProgramCue();
  const step = key === "next" || key === "back";   // Weiter / Zurück
  if (step) {
    renderSongDock();   // its Weiter and back key are these keys
    SONG_LIVE_STEPS++;   // a song poll sent before this press is old
  }
  // A row that takes long to start: what already runs (its song) is shown meanwhile.
  const watch = setInterval(programStartingState, PROGRAM_STARTING_POLL_MS);
  let quiet = false;   // a Bible step or Zurück's choice: no row started
  try {
    // Weiter / Zurück name what they mean (the row, or the song's slide): if
    // another device (or a double tap) already did it, the service refuses
    // instead of skipping a row or a slide.
    const body = key === "next"
      ? { expected_step: programWeiter().key, ...(PROGRAM_STATUS.next_id ? { expected_next_id: PROGRAM_STATUS.next_id } : {}) }
      : key === "back" ? { expected_step: programZurueck().key } : undefined;
    const result = await api("POST", path, body, { timeout: 30000 });
    quiet = step && programBibleAnswer(result);
    if (!quiet && key === "back") {
      programBackAnswer(result);
      quiet = true;
      await loadProgramItems();
    }
    if (!quiet) {
      programPlayToast(result);
      await loadProgramItems();
      await refreshSongLive();
    }
  } finally {
    clearInterval(watch);
    PROGRAM_BUSY.delete(key);
    button.disabled = false;
    updateProgramCue();
    if (step) renderSongDock();
    if (!quiet) await refresh();
  }
}

// ---- Weiter in the running row's song (and its Bible text) -------------------------
// While the running row's song is on screen, Weiter (this key, the song
// dock's, Bild ab, Companion) shows its next slide, after the last one black,
// and only the press after black starts the next row; PLAY on a row still
// jumps. The service decides (app/songs.py song_weiter, POST /program/next);
// the page shows what the next press does. Same rules as song_weiter_state
// and _weiter_view (app/api/program.py), also the "key" sent back as
// "expected_step".
function programWeiterState(rowSong, live, slideCount, nextId, rowId, bible) {
  // No song window answers (every screen failed its last request): Weiter
  // goes on to the next row, as the service does (song_screens_down).
  const screens = (live && live.screens) || [];
  const down = !!(rowSong && live && live.song_id === rowSong && screens.length > 0 && screens.every(screen => screen.ok === false));
  const said = down ? { song_down: PROGRAM_SONG_DOWN } : {};
  if (rowSong && live && live.song_id === rowSong && slideCount > 0 && !down) {
    const last = slideCount - 1, slide = live.slide, blank = !!live.blank;
    if (!(blank && slide >= last)) {
      const key = `song:${rowSong}:${slide}:${blank ? 1 : 0}`;
      if (slide >= last) return { step: "blank", key, slide_count: slideCount };
      return { step: "slide", key, slide: slide + (blank ? 0 : 1), slide_count: slideCount };
    }
  }
  // Then the row's Bible text while shown (bible_weiter_state, app/api/bible.py):
  // every page, after the last one Ausblenden.
  if (rowId && bible && bible.on_air && bible.row === rowId && bible.current && bible.pages > 0) {
    const key = `bible:${rowId}:${bible.version}:${bible.page}`;
    if (bible.page + 1 < bible.pages) {
      return { step: "page", key, page: bible.page + 1, page_count: bible.pages,
        label: (bible.labels || [])[bible.page + 1] || "" };
    }
    return { step: "hide", key, page_count: bible.pages };
  }
  return nextId ? { step: "row", key: `row:${nextId}`, next_id: nextId, ...said } : { step: "end", key: "end", ...said };
}
const PROGRAM_SONG_DOWN = "Liedfenster nicht erreichbar – Weiter startet den nächsten Programmpunkt";

function programWeiter() {
  const current = PROGRAM_STATUS.current_id && PROGRAM_ITEMS.find(item => item.id === PROGRAM_STATUS.current_id);
  const rowSong = current ? current.song : null;
  const live = SONG_LIVE.song && SONG_LIVE.song_id === rowSong ? SONG_LIVE : null;
  const count = live ? songDisplaySlides(live.song, SONG_SETTINGS || {}).length : 0;
  const bible = typeof BIBLE !== "undefined" ? BIBLE.live : null;   // js/bible.js
  return programWeiterState(rowSong, live, count, PROGRAM_STATUS.next_id, current ? current.id : null, bible);
}

// What the cue bar and the song dock say the next Weiter does:
// {label, text, sub} ("sub": the small line on the key, only in a song).
function programWeiterText(weiter, slides, nextItem) {
  const row = nextItem ? `${nextItem.time ? nextItem.time + " · " : ""}${programRowTitle(nextItem)}` : "";
  if (weiter.step === "slide") {
    const line = typeof songDockFirstLine === "function" ? songDockFirstLine(slides[weiter.slide]) : "";
    return { label: "Nächste Folie", text: `${weiter.slide + 1}/${weiter.slide_count}${line ? " · " + line : ""}`,
      sub: `Folie ${weiter.slide + 1}/${weiter.slide_count}`, title: "Nächste Folie zeigen" };
  }
  if (weiter.step === "blank") {
    return { label: "Schwarz", text: `Ende des Lieds${row ? " – danach: " + row : ""}`, sub: "Schwarz",
      title: "Bildschirm schwarz (Ende des Lieds); das Liedfenster bleibt" };
  }
  if (weiter.step === "page") {
    return { label: "Nächste Seite", text: `${weiter.page + 1}/${weiter.page_count}${weiter.label ? " · " + weiter.label : ""}`,
      sub: `Seite ${weiter.page + 1}/${weiter.page_count}`, title: "Nächste Seite des Bibeltexts zeigen" };
  }
  if (weiter.step === "hide") {
    return { label: "Ausblenden", text: `Bibeltext ausblenden${row ? " – danach: " + row : ""}`, sub: "Ausblenden",
      title: "Bibeltext auf allen Ausgaben ausblenden (Ende der Lesung)" };
  }
  if (weiter.step === "row" && weiter.song_down) {
    return { label: "Liedfenster nicht erreichbar – weiter zum nächsten Punkt", text: row, sub: "Nächster Punkt",
      title: `${weiter.song_down}: „${nextItem ? nextItem.title : ""}“` };
  }
  if (weiter.step === "row") return { label: "Als Nächstes", text: row, sub: "", title: `„${nextItem ? nextItem.title : ""}“ starten` };
  return { label: "Programm", text: "Ende – alle Punkte gestartet", sub: "", title: "Kein weiterer Programmpunkt" };
}

// A step in the running row's song: shown at once and sent by songAction,
// also while a row is still starting.
function programSongStep(state) { return state.key.startsWith("song:"); }

// Quick presses through a song end at its black screen: the next row (mutes,
// light, cameras) needs a press of its own, not one that was already on its way.
const PROGRAM_ROW_GUARD_MS = 400;
function programRowTooSoon() {
  if (!songStepsPending() && performance.now() - SONG_QUEUE.at >= PROGRAM_ROW_GUARD_MS) return false;
  toast("Das Lied ist zu Ende – nochmal Weiter startet den nächsten Punkt", "info");
  return true;
}

function programWeiterGo() {
  const weiter = programWeiter();
  if (programSongStep(weiter)) return songAction("/program/next", { expected_step: weiter.key });
  if (weiter.step === "row" && programRowTooSoon()) return undefined;
  return startProgram("next", "/program/next", $("program-go-btn"));
}

// ---- Zurück: the mirror of Weiter ---------------------------------------------
// While the running row's Bible text is shown: its previous page (on the
// first it stays, a hint). Else in the row's song: the previous slide (from
// black the slide it hid, after the end the last one); on the first slide it
// stays (a hint, no jump). Otherwise the row before becomes "Als Nächstes"
// (GET /program/status "back_id"): nothing starts, the next Weiter starts it.
// Same rules as bible_step_state, song_zurueck_state and _zurueck_view
// (app/api/bible.py, app/songs.py, app/api/program.py).
function programZurueckState(rowSong, live, slideCount, nextId, backId, rowId, bible) {
  if (rowId && bible && bible.on_air && bible.row === rowId && bible.current && bible.pages > 0) {
    const key = `bible:${rowId}:${bible.version}:${bible.page}`;
    if (bible.page > 0) {
      return { step: "page", key, page: bible.page - 1, page_count: bible.pages,
        label: (bible.labels || [])[bible.page - 1] || "" };
    }
    return { step: "start", key, page: 0, page_count: bible.pages };
  }
  const screens = (live && live.screens) || [];
  const down = !!(rowSong && live && live.song_id === rowSong && screens.length > 0 && screens.every(screen => screen.ok === false));
  if (rowSong && live && live.song_id === rowSong && slideCount > 0 && !down) {
    const last = slideCount - 1, slide = live.slide, blank = !!live.blank;
    const key = `song:${rowSong}:${slide}:${blank ? 1 : 0}`;
    if (blank) return { step: "slide", key, slide: Math.min(slide, last), slide_count: slideCount };
    if (slide <= 0) return { step: "start", key, slide: 0, slide_count: slideCount };
    return { step: "slide", key, slide: slide - 1, slide_count: slideCount };
  }
  const key = nextId ? `row:${nextId}` : "end";
  if (!backId) return { step: "none", key };
  return { step: "row", key, back_id: backId, ...(down ? { song_down: PROGRAM_SONG_DOWN } : {}) };
}

function programZurueck() {
  const current = PROGRAM_STATUS.current_id && PROGRAM_ITEMS.find(item => item.id === PROGRAM_STATUS.current_id);
  const rowSong = current ? current.song : null;
  const live = SONG_LIVE.song && SONG_LIVE.song_id === rowSong ? SONG_LIVE : null;
  const count = live ? songDisplaySlides(live.song, SONG_SETTINGS || {}).length : 0;
  const bible = typeof BIBLE !== "undefined" ? BIBLE.live : null;   // js/bible.js
  return programZurueckState(rowSong, live, count, PROGRAM_STATUS.next_id, PROGRAM_STATUS.back_id || null,
    current ? current.id : null, bible);
}

// What the Zurück key says: {sub, title} ("sub": its small second line).
function programZurueckText(back, backItem) {
  if (back.step === "page") {
    return { sub: `Seite ${back.page + 1}/${back.page_count}`, title: "Vorige Seite des Bibeltexts zeigen" };
  }
  if (back.step === "start" && back.page_count) {
    return { sub: "Erste Seite", title: "Erste Seite: Zurück bleibt im Bibeltext (den Punkt davor mit PLAY starten)" };
  }
  if (back.step === "slide") {
    return { sub: `Folie ${back.slide + 1}/${back.slide_count}`, title: `Folie ${back.slide + 1} zeigen` };
  }
  if (back.step === "start") return { sub: "Liedanfang", title: "Erste Folie: Zurück bleibt im Lied (den Punkt davor mit PLAY starten)" };
  if (back.step === "row") {
    const title = backItem ? backItem.title : "";
    return { sub: "Punkt davor", title: `„${title}“ als Nächstes wählen – startet nichts, Weiter startet ihn` };
  }
  return { sub: "", title: "Kein Punkt davor" };
}

function programZurueckGo() {
  const back = programZurueck();
  if (programSongStep(back)) return songAction("/program/back", { expected_step: back.key });
  return startProgram("back", "/program/back", $("program-back-btn"));
}

// Zurück's answer outside a song: the row it chose as "Als Nächstes".
function programBackAnswer(result) {
  const data = result.data || {};
  if (result.ok && data.zurueck_step === "row") {
    toast(`„${data.title || "Punkt"}“ ist jetzt Als Nächstes – Weiter startet ihn`, true);
  } else if (data.reason === "program moved on") {
    toast("Schon weiter: gerade geändert (anderes Gerät oder doppelt getippt)", "info");
  } else if (data.reason === "nothing before") {
    toast("Kein Punkt davor", "info");
  } else {
    toast(`Zurück: ${data.reason || "HTTP " + result.status}`, false);
  }
}

// A Bible step's answer (page, Ausblenden, Zurück on the first page): its live
// state, as the Bibel section takes it; true if it was one (no row started).
// Steps in the song go through songAction (js/songs.js).
function programBibleAnswer(result) {
  const data = result.data || {};
  if (!data.bible || !(data.weiter_step || data.zurueck_step)) return false;
  if (typeof applyBibleLive === "function") applyBibleLive(data.bible);
  const problems = [data.reason, data.warning, ...(data.screen_failures || [])].filter(Boolean);
  if (!result.ok || data.ok === false) toast(`Bibeltext: ${problems.join("; ") || "HTTP " + result.status}`, false);
  else if (problems.length) toast(`Bibeltext: ${problems.join("; ")}`, false);
  else if (data.hint) toast(data.hint, "info");   // Zurück on its first page: it stays
  return true;
}

function playProgramItem(itemId, button) {
  return startProgram(itemId, `/program/items/${encodeURIComponent(itemId)}/play`, button);
}


$("program-stop-btn").addEventListener("click", async () => {
  if (PROGRAM_STOPPING) return;
  PROGRAM_STOPPING = true;
  updateProgramCue();
  try {
    const result = await api("POST", "/program/stop");
    if (!result.ok || result.data.ok === false) toast(`Stopp: ${result.data.reason || "HTTP " + result.status}`, false);
    else toast(result.data.stopped ? `Gestoppt (${result.data.stopped})` : "Nichts zu stoppen", true);
    await refreshProgramState();
  } finally {
    PROGRAM_STOPPING = false;
    updateProgramCue();
  }
});
$("program-go-btn").addEventListener("click", programWeiterGo);
$("program-back-btn").addEventListener("click", programZurueckGo);
// Export and the microphone sheet of an empty program would be an empty file.
function programEmptyForExport() {
  if (PROGRAM_ITEMS.length) return false;
  toast("Das Programm ist leer – erst Programmpunkte anlegen (oder unter „Vorlagen…“ eine Vorlage anwenden).", false);
  return true;
}
$("program-export-btn").addEventListener("click", () => {
  if (programEmptyForExport()) return;
  const link = document.createElement("a");
  link.href = "/program/export";
  link.download = "programm.json";
  link.click();
});
$("program-import-btn").addEventListener("click", () => $("program-import-file").click());
$("program-keys-btn").addEventListener("click", () => openProgramKeys());   // js/program-live.js
// The Programm as one PDF page for the microphone helpers (app/mic_sheet.py),
// opened in a new tab: Safari on the iPad and desktop browsers show it there
// to print or share. The file name gives the date, so "?t=" only stops caching.
$("program-mic-sheet-btn").addEventListener("click", () => {
  if (programEmptyForExport()) return;
  const link = document.createElement("a");
  link.href = `/program/mic-sheet.pdf?t=${Date.now()}`;
  link.target = "_blank";
  link.rel = "noopener";
  link.click();
});
$("program-import-file").addEventListener("change", async event => {
  const input = event.currentTarget;
  const file = input.files && input.files[0];
  input.value = "";
  if (!file) return;
  if (PROGRAM_DRAFT || PROGRAM_SAVING.size || PROGRAM_RESAVE.size) {
    toast("Bitte zuerst die laufende Bearbeitung abschließen", false);
    return;
  }
  if (!(await confirmDelete($("program-import-btn"), "Die Datei ersetzt das gesamte aktuelle Programm. Weiter?", "Importieren"))) return;
  let payload;
  try {
    payload = JSON.parse(await file.text());
  } catch (_) {
    toast("Die Datei ist kein gültiges JSON", false);
    return;
  }
  const button = $("program-import-btn");
  button.disabled = true;
  try {
    const result = await api("POST", "/program/import", payload, { timeout: 30000 });
    if (!result.ok || result.data.ok === false) {
      toast(failText(result), false);
      return;
    }
    await loadProgramItems();
    toast(`${result.data.items.length} Programmpunkte importiert`, true);
    const warnings = result.data.warnings || [];
    if (warnings.length) {
      // One summary; every detail is in the browser console.
      const shown = warnings.slice(0, 3).map(w => `${w.kind} „${w.name}“`).join(", ");
      toast(`Import: ${warnings.length} ${warnings.length === 1 ? "Verweis" : "Verweise"} nicht gefunden oder mehrdeutig (${shown}${warnings.length > 3 ? ", …" : ""}) – entfernt`, false);
      for (const w of warnings) console.warn(`Import, Zeile ${w.item} (${w.title || "ohne Titel"}): ${w.reason}`);
    }
  } finally {
    button.disabled = false;
  }
});
$("program-reset-btn").addEventListener("click", async event => {
  const button = event.currentTarget;
  if (!(await confirmDelete(button, "Startzeiten und Verzögerungen aller Punkte vergessen? „Weiter“ beginnt dann wieder oben.", "Zurücksetzen"))) return;
  const result = await api("POST", "/program/reset");
  if (!result.ok || result.data.ok === false) { toast(failText(result), false); return; }
  toast("Ablauf zurückgesetzt", true);
  await loadProgramItems();
});

// The last "row" of the list: dashed and empty, "+ Programmpunkt hinzufügen",
// the same as the head key. Hidden while a new row is open (that is the last
// row then); with no rows at all it also says how else to start (it replaces
// the empty note, which is left for a load error).
function renderProgramAddRow() {
  put($("program-add-row"), "hidden", PROGRAM_DRAFT);
  put($("program-add-row-hint"), "hidden", PROGRAM_ITEMS.length > 0);
  put($("program-empty"), "hidden", true);
}

// A new row that has something typed in is not thrown away by one tap on the
// cross (right beside the save key): the same question as for a delete.
function programDraftTyped(data) {
  return !!(data.title || data.person || data.bible || data.song || (data.desktop || []).some(step => step !== STEP_SONG));
}

async function cancelProgramDraft(button) {
  const row = button.closest("tr");
  if (row && programDraftTyped(readProgramRow(row))
      && !(await confirmDelete(button, "Neuen Programmpunkt verwerfen? Das Eingegebene geht verloren.", "Verwerfen"))) return;
  PROGRAM_DRAFT = false;
  renderProgramItems();
}

function startProgramDraft() {
  PROGRAM_DRAFT = true;
  renderProgramItems();
  document.querySelector('#program-items .program-draft-row [data-program-field="title"]')?.focus();
}
$("program-add-btn").addEventListener("click", startProgramDraft);
$("program-items").addEventListener("change", event => {
  const field = event.target.closest("[data-program-field]");
  if (field && field.dataset.programField === "time") field.value = normalizeProgramTime(field.value);
  const row = field && field.closest("tr");
  if (row && row.dataset.programId) updateProgramItem(row);
  // A new row: its summary shows what it will do as it is filled in.
  if (row && row.classList.contains("program-draft-row")) {
    const draft = readProgramRow(row);
    renderProgramSummary(row, { ...draft, title: draft.title || "Neuer Programmpunkt" });
  }
});
async function showBibleReference(itemId, reference, element) {
  if (element.getAttribute("aria-busy") === "true") return;  // one call at a time per key
  element.setAttribute("aria-busy", "true");
  const result = await api("POST", `/program/items/${encodeURIComponent(itemId)}/bible/show`, { reference });
  element.removeAttribute("aria-busy");
  const label = (result.data.current && result.data.current.label) || reference;
  if (!result.ok || result.data.ok === false) toast(result.data.reason || "Bibelvers konnte nicht angezeigt werden", false);
  else if (result.data.warning) toast(`${label} live · ${result.data.warning}`, false);   // an output did not follow
  else toast(`${label} live`, true);
  if (typeof applyBibleLive === "function" && result.data && result.data.version !== undefined) applyBibleLive(result.data);
}

$("program-items").addEventListener("click", event => {
  // A step's stop key in the running row's summary: stops that step only,
  // and does not open or close the row.
  const stepStop = event.target.closest("[data-step-stop]");
  if (stepStop) {
    event.preventDefault();
    event.stopPropagation();
    stopProgramStep(stepStop);
    return;
  }
  const button = event.target.closest("[data-program-action]");
  if (!button) return;
  const action = button.dataset.programAction;
  if (action === "toggle") {
    const row = button.closest("tr");
    setProgramOpen(row, !row.classList.contains("program-open"));
    return;
  }
  if (action === "create") return createProgramItem(button.closest("tr"));
  if (action === "cancel") return cancelProgramDraft(button);
  if (action === "menu") return toggleActionMenu(button, () => programMenuItems(button.dataset.programId));
  if (action === "hide") return toggleProgramHidden(button.dataset.programId, button);
  if (action === "load-shortcut") return openShortcutLoad(button.closest("tr"));
  if (action === "play") return playProgramItem(button.dataset.programId, button);
});
// A row's "⋮" (js/menus.js). run gets the row's "⋮" key: it anchors the
// delete question once the menu is gone.
function programMenuItems(itemId) {
  const row = () => $("program-items").querySelector(`tr[data-program-id="${CSS.escape(itemId)}"]`);
  return [
    { label: "Duplizieren", icon: ICON_COPY, run: trigger => cloneProgramItem(itemId, trigger) },
    { label: "Als Programmpunkt-Vorlage speichern", icon: ICON_SHORTCUT_SAVE, title: "Was der Programmpunkt tut, als Programmpunkt-Vorlage unter Action Buttons speichern", run: () => saveRowAsShortcut(itemId) },
    { label: "Programmpunkt-Vorlage laden", icon: ICON_SHORTCUT_LOAD, title: "Die Einstellungen einer Programmpunkt-Vorlage übernehmen (Uhrzeit, Titel, Person und Lied bleiben)", run: () => openShortcutLoad(row()) },
    "-",
    { label: "Löschen", icon: ICON_TRASH, danger: true, run: trigger => deleteProgramItem(itemId, trigger) },
  ];
}
// Keys inside the fields, the same in program rows and in the shortcut editor.
onProgramEditors("click", event => {
  const bibleStop = event.target.closest("[data-bible-stop]");
  if (bibleStop) return hideBibleText(bibleStop);
  const verse = event.target.closest("[data-bible-reference]");
  if (verse) {
    const row = verse.closest("tr[data-program-id]");
    if (row && !verse.disabled) showBibleReference(row.dataset.programId, verse.dataset.bibleReference, verse);
    return;
  }
  const add = event.target.closest(".program-desktop-add");
  if (add) return toggleProgramDesktopPick(add);
  const choice = event.target.closest("[data-choice-add], [data-choice-remove], [data-choice-earlier]");
  if (choice) return changeProgramDesktop(choice);
  const songStep = event.target.closest("[data-song-step]");
  if (songStep) return pickStepSong(songStep);
  const stepPath = event.target.closest("[data-step-path]");
  if (stepPath) return openStepPath(stepPath);
  const stepClear = event.target.closest("[data-step-path-clear]");
  if (stepClear) return clearStepPath(stepClear);
  const stepDone = event.target.closest("[data-step-path-done]");
  if (stepDone) {
    const editor = stepDone.closest(".step-path-editor");
    commitStepPath(editor);
    editor.hidden = true;
    return;
  }
  const single = event.target.closest(".program-single");
  if (single) return toggleSingleChoice(single);
});
onProgramEditors("input", event => {
  const bible = event.target.closest('[data-program-field="bible"]');
  if (bible) syncProgramBibleChips(bible.closest(".program-bible-box"));
});

onProgramEditors("change", event => {
  const stepProfile = event.target.closest("[data-step-profile]");
  if (stepProfile) return chooseStepProfile(stepProfile);
});
// The scene list is asked again when a scene is about to be chosen (OBS may have started since).
onProgramEditors("focusin", event => {
  if (event.target.matches("select[data-obs-scene]")) loadProgramObsScenes();
});
// Esc closes the open row (not while a song search or menu is open on top of it).
$("program-items").addEventListener("keydown", event => {
  const stepStop = event.target.closest("[data-step-stop]");
  if (stepStop && (event.key === "Enter" || event.key === " ")) {
    event.preventDefault();
    event.stopPropagation();
    stopProgramStep(stepStop);
    return;
  }
  // Return in a field of the new row saves it (not in the Bibelverse box, where it starts the next line).
  if (event.key === "Enter" && !event.isComposing && event.target.matches('tr.program-draft-row input[data-program-field]')) {
    event.preventDefault();
    createProgramItem(event.target.closest("tr"));
    return;
  }
  if (event.key !== "Escape" || SONG_SEARCH || OPEN_MENU) return;
  const row = event.target.closest("tr.program-open[data-program-id]");
  if (row) { event.preventDefault(); setProgramOpen(row, false); }
});
$("desktop-shortcuts").addEventListener("click", event => {
  if (event.target.closest("#shortcuts-toggle")) {
    setShortcutsOpen($("shortcuts-toggle").getAttribute("aria-expanded") !== "true");
    return;
  }
  const menu = event.target.closest("[data-shortcut-menu]");
  if (menu) {
    if (menu.getAttribute("aria-expanded") === "true") closeTileMenu();
    else openTileMenu(menu, $("shortcut-menu"));
    return;
  }
  const button = event.target.closest("[data-shortcut-play]");
  if (button && !button.disabled) playShortcut(button.dataset.shortcutPlay, button);
});
$("shortcut-menu").addEventListener("click", event => {
  const entry = event.target.closest("button[data-menu-action]");
  if (!entry || !OPEN_MENU) return;
  const trigger = OPEN_MENU.trigger;
  closeTileMenu();
  const id = trigger.dataset.shortcutMenu;
  if (entry.dataset.menuAction === "edit") openShortcutDialog(id);
  else if (entry.dataset.menuAction === "duplicate") duplicateShortcut(id);
  else if (entry.dataset.menuAction === "delete") deleteShortcut(id, trigger);
});
$("shortcut-form").addEventListener("submit", saveShortcut);
$("shortcut-load-list").addEventListener("click", event => {
  const button = event.target.closest("[data-shortcut-load]");
  const shortcut = button && PROGRAM_SHORTCUTS.find(s => s.id === button.dataset.shortcutLoad);
  if (!shortcut) return;
  const row = shortcutLoadRow(SHORTCUT_LOAD_TARGET);
  SHORTCUT_LOAD_TARGET = null;
  $("shortcut-load-dialog").close();
  loadShortcutIntoRow(row, shortcut);
});
$("shortcut-load-cancel").addEventListener("click", () => {
  SHORTCUT_LOAD_TARGET = null;
  $("shortcut-load-dialog").close();
});
$("shortcut-cancel").addEventListener("click", () => $("shortcut-dialog").close());
