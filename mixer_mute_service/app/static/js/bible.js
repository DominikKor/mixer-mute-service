// Mixer Mute Service UI (bible.js): the Bibel section.
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.

// ---- Bibel ----------------------------------------------------------------------
// Our own Bible overlay (app/bible/): a reference typed here (or a row's key
// under its Bibelverse field) goes live as pages; OBS shows the live page
// with the "Bibel Cam 1/2" keys (here too, with their live colours), the
// screens of the Bibeltext Desktop keys show it as well. The screen on the left
// is the overlay page itself (overlay/bible.html?preview), so it looks
// exactly like OBS: "Vorschau" while a reference is typed and not live yet,
// otherwise "Live" (what the overlay shows). The live state comes by
// long-poll (GET /bible/live?after=), so every iPad / PC follows at once.

const BIBLE_DEFAULT_TRANSLATION = "sch2000";   // app/bible/store.py DEFAULT_TRANSLATION

const BIBLE = {
  status: null,          // GET /bible/status
  live: null,            // GET /bible/live
  preview: null,         // lookup of the typed reference (not live)
  previewError: "",
  lookupSeq: 0,
  lookupTimer: null,
  frameReady: false,
  busy: false,
  plan: null,            // OBS setup plan waiting for its confirmation
};
const BIBLE_RECENT_KEY = "mixer.bible.recent";
const BIBLE_RECENT_MAX = 8;
const BIBLE_LOOKUP_DELAY_MS = 250;

function bibleRecent() {
  try {
    const list = JSON.parse(localStorage.getItem(BIBLE_RECENT_KEY) || "[]");
    return Array.isArray(list) ? list.filter(entry => typeof entry === "string").slice(0, BIBLE_RECENT_MAX) : [];
  } catch (_) { return []; }
}

function rememberBibleReference(value) {
  const list = [value, ...bibleRecent().filter(entry => entry !== value)].slice(0, BIBLE_RECENT_MAX);
  try { localStorage.setItem(BIBLE_RECENT_KEY, JSON.stringify(list)); } catch (_) {}
}

// The references of the running program row (its Bibelverse field).
function bibleRowReferences() {
  if (typeof PROGRAM_STATUS === "undefined" || !PROGRAM_STATUS || !PROGRAM_STATUS.current_id) return [];
  const item = (typeof PROGRAM_ITEMS !== "undefined" ? PROGRAM_ITEMS : []).find(entry => entry.id === PROGRAM_STATUS.current_id);
  if (!item || !item.bible) return [];
  return item.bible.replace(/\r/g, "").split("\n").flatMap(line => line.split(";"))
    .map(reference => reference.trim()).filter(Boolean).map(reference => ({ reference, row: item }));
}

// ---- drawing --------------------------------------------------------------------

function bibleFrameState() {
  const live = BIBLE.live || {};
  const settings = (BIBLE.status && BIBLE.status.settings) || {};
  if (BIBLE.preview && BIBLE.preview.pages.length) {
    const pages = BIBLE.preview.pages;
    return { current: pages[0], next: pages[1] || null, layout: settings.layout || live.layout,
             numbers: settings.numbers !== false, translation: BIBLE.preview.translation };
  }
  return { current: live.current || null, next: live.next || null, layout: live.layout || settings.layout,
           numbers: live.numbers !== false, translation: live.translation };
}

function postBibleFrame() {
  const frame = $("bible-frame");
  if (!BIBLE.frameReady || !frame.contentWindow) return;
  frame.contentWindow.postMessage(bibleFrameState(), location.origin);
}

function renderBible() {
  const live = BIBLE.live || { pages: 0, page: 0, labels: [] };
  const previewing = !!(BIBLE.preview && BIBLE.preview.pages.length);
  const tag = $("bible-tag");
  tag.textContent = previewing ? "Vorschau" : live.current ? "Live" : "Leer";
  tag.className = "bible-tag" + (previewing ? " preview" : live.current ? " live" : "");
  $("bible-panel").classList.toggle("bible-idle", !live.current && !previewing);
  postBibleFrame();

  // The line under the field: the error, the preview's references, or the live passage.
  const status = $("bible-status");
  if (BIBLE.previewError) {
    status.textContent = BIBLE.previewError;
    status.className = "bible-status err";
  } else if (previewing) {
    const count = BIBLE.preview.pages.length;
    status.textContent = `${BIBLE.preview.references.join(" · ")} · ${count} ${count === 1 ? "Seite" : "Seiten"} · Enter = live`;
    status.className = "bible-status preview";
  } else if (live.current) {
    status.textContent = `Live: ${live.value}`;
    status.className = "bible-status live";
  } else {
    status.textContent = "Stelle eingeben, Live drücken, dann mit Cam 1 / Cam 2 einblenden.";
    status.className = "bible-status";
  }
  $("bible-ref").setAttribute("aria-invalid", String(!!BIBLE.previewError));

  $("bible-pos").textContent = live.pages ? `${live.page + 1} / ${live.pages}` : "";
  $("bible-prev").disabled = !live.pages || live.page <= 0;
  $("bible-next").disabled = !live.pages || live.page + 1 >= live.pages;
  $("bible-clear").disabled = !live.pages;

  const pages = $("bible-pages");
  const signature = JSON.stringify([live.version, live.labels, live.page]);
  if (pages.dataset.signature !== signature) {
    pages.dataset.signature = signature;
    pages.replaceChildren(...(live.labels || []).map((label, index) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "bible-page" + (index === live.page ? " current" : "");
      chip.dataset.biblePage = String(index);
      chip.textContent = label;
      chip.title = `Seite ${index + 1}: ${label}`;
      if (index === live.page) chip.setAttribute("aria-current", "true");
      return chip;
    }));
    pages.hidden = (live.labels || []).length < 2;
  }
  renderBibleRefs();
  renderBibleHint();
  renderBibleTranslations();
}

// The translation select next to the field (only with two or more installed).
function renderBibleTranslations(force) {
  const select = $("bible-translation");
  if (force) delete select.dataset.signature;
  const status = BIBLE.status || { translations: [] };
  const chosen = status.translation && status.translation.id;
  const signature = JSON.stringify([status.translations.map(info => [info.id, info.abbreviation, info.name]), chosen]);
  if (select.dataset.signature === signature) return;
  select.dataset.signature = signature;
  select.replaceChildren(...status.translations.map(info => {
    const option = document.createElement("option");
    option.value = info.id;
    option.textContent = info.abbreviation || info.name;
    option.title = info.name;
    return option;
  }));
  select.value = chosen || "";
  select.title = status.translation ? `Übersetzung: ${status.translation.name}` : "Übersetzung";
  select.hidden = status.translations.length < 2;
}

// Quick keys: the running row's references first, then the recent ones.
function renderBibleRefs() {
  const row = bibleRowReferences();
  const rowRefs = new Set(row.map(entry => entry.reference));
  const recent = bibleRecent().filter(reference => !rowRefs.has(reference));
  const signature = JSON.stringify([row.map(entry => [entry.row.id, entry.reference]), recent, BIBLE.live && BIBLE.live.value]);
  const box = $("bible-refs");
  if (box.dataset.signature === signature) return;   // never replace a key under a finger
  box.dataset.signature = signature;
  const liveValue = BIBLE.live && BIBLE.live.value;
  const chip = (reference, kind, rowId) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `bible-ref ${kind}` + (reference === liveValue ? " current" : "");
    button.dataset.bibleRef = reference;
    if (rowId) button.dataset.bibleRow = rowId;
    button.textContent = reference;
    button.title = kind === "row" ? `${reference} aus dem laufenden Programmpunkt live schalten` : `${reference} live schalten`;
    return button;
  };
  const children = [];
  if (row.length) {
    const label = document.createElement("span");
    label.className = "bible-refs-label";
    label.textContent = "Programm";
    children.push(label, ...row.map(entry => chip(entry.reference, "row", entry.row.id)));
  }
  if (recent.length) {
    const label = document.createElement("span");
    label.className = "bible-refs-label";
    label.textContent = "Zuletzt";
    children.push(label, ...recent.map(reference => chip(reference, "recent")));
  }
  box.replaceChildren(...children);
  box.hidden = !children.length;
}

function renderBibleHint() {
  const hint = BIBLE.status && BIBLE.status.hint;
  $("bible-hint").hidden = !hint;
  $("bible-hint-text").textContent = hint || "";
}

// The Cam keys: "ausblenden" while the overlay shows in that scene (the
// colours come from applyObsStatus in controls.js, as on the Steuerung keys).
function syncBibleCamKeys() {
  const status = typeof OBS_STATUS !== "undefined" && OBS_STATUS && OBS_STATUS.ok ? OBS_STATUS : null;
  const overlays = status && Array.isArray(status.overlays) ? status.overlays : [];
  document.querySelectorAll("[data-bible-cam]").forEach(key => {
    const entry = overlays.find(o => o.scene === key.dataset.obsOverlayScene && o.source === key.dataset.obsOverlaySource);
    const shown = !!entry && entry.shown === true;
    key.querySelector(".bible-cam-state").textContent = shown ? "ausblenden" : "einblenden";
    key.title = `${key.dataset.obsOverlayScene}: Bibeltext ${shown ? "ausblenden" : "einblenden und Szene live schalten"}`;
  });
}

// ---- server ---------------------------------------------------------------------

async function loadBibleStatus() {
  const result = await api("GET", "/bible/status");
  if (!result.ok) return;
  BIBLE.status = result.data;
  if (!BIBLE.live) BIBLE.live = result.data.live;
  renderBible();
}

async function followBibleLive() {
  let version = null;
  for (;;) {
    try {
      const url = version === null ? "/bible/live" : `/bible/live?after=${version}`;
      const answer = await fetch(url, { cache: "no-store" });
      if (!answer.ok) throw new Error(`HTTP ${answer.status}`);
      const state = await answer.json();
      const settingsChanged = BIBLE.live && BIBLE.live.setup !== state.setup;
      version = state.version;
      applyBibleLive(state);
      if (settingsChanged) loadBibleStatus();
    } catch (_) {
      version = null;
      await new Promise(resolve => setTimeout(resolve, 2000));
    }
  }
}

function applyBibleLive(state) {
  if (!state || typeof state !== "object") return;
  if (BIBLE.live && typeof BIBLE.live.version === "number" && state.version < BIBLE.live.version
      && state.version !== 0) return;   // an older answer than one already drawn
  BIBLE.live = state;
  renderBible();
}

function scheduleBibleLookup() {
  clearTimeout(BIBLE.lookupTimer);
  const value = $("bible-ref").value.trim();
  if (!value) {
    BIBLE.preview = null;
    BIBLE.previewError = "";
    renderBible();
    return;
  }
  BIBLE.lookupTimer = setTimeout(() => lookupBible(value), BIBLE_LOOKUP_DELAY_MS);
}

async function lookupBible(value) {
  const seq = ++BIBLE.lookupSeq;
  const result = await api("GET", `/bible/lookup?ref=${encodeURIComponent(value)}`);
  if (seq !== BIBLE.lookupSeq || $("bible-ref").value.trim() !== value) return;  // typed on meanwhile
  if (result.ok && result.data.ok !== false) {
    BIBLE.preview = result.data;
    BIBLE.previewError = "";
  } else {
    BIBLE.preview = null;
    BIBLE.previewError = result.data.reason || "Stelle nicht gefunden";
  }
  renderBible();
}

async function showBible(value, rowId) {
  if (!value || BIBLE.busy) return;
  BIBLE.busy = true;
  $("bible-go").disabled = true;
  const result = rowId
    ? await api("POST", `/program/items/${encodeURIComponent(rowId)}/bible/show`, { reference: value })
    : await api("POST", "/bible/show", { ref: value });
  BIBLE.busy = false;
  $("bible-go").disabled = false;
  if (result.data && typeof result.data.version === "number") applyBibleLive(result.data);
  if (!result.ok || result.data.ok === false) {
    if (!rowId) {
      BIBLE.previewError = result.data.reason || "Stelle nicht gefunden";
      renderBible();
    }
    toast(result.data.reason || "Bibelstelle konnte nicht live geschaltet werden", false);
    return;
  }
  rememberBibleReference(value);
  if ($("bible-ref").value.trim() === value) {
    $("bible-ref").value = "";
    BIBLE.preview = null;
    BIBLE.previewError = "";
  }
  renderBible();
}

async function turnBiblePage(body) {
  const result = await api("POST", "/bible/page", body);
  if (result.data && typeof result.data.version === "number") applyBibleLive(result.data);
  if (!result.ok || result.data.ok === false) toast(result.data.reason || "Seite nicht gewechselt", false);
  else if (result.data.screen_failures) toast(result.data.screen_failures.join("; "), false);
}

async function clearBible() {
  const result = await api("POST", "/bible/clear");
  if (result.data && typeof result.data.version === "number") applyBibleLive(result.data);
  if (!result.ok || result.data.ok === false) toast(result.data.reason || "Nicht geleert", false);
}

async function pressBibleCam(key) {
  if (key.disabled) return;
  key.disabled = true;
  const result = await api("POST", `/companion/buttons/${encodeURIComponent(key.dataset.bibleCam)}/press`);
  key.disabled = false;
  if (!result.ok || result.data.ok === false) toast(result.data.reason || "OBS hat nicht reagiert", false);
  if (typeof refreshObsStatus === "function") await refreshObsStatus();
}

// ---- settings dialog --------------------------------------------------------------

function renderBibleDialog() {
  const status = BIBLE.status || { settings: {}, translations: [] };
  const settings = status.settings || {};
  const list = $("bd-translations");
  const chosen = status.translation && status.translation.id;
  if (!status.translations.length) {
    list.innerHTML = `<div class="pf-hint warn">Keine Übersetzung installiert – die Bibel-Tasten zeigen BibleShow.</div>`;
  } else {
    list.replaceChildren(...status.translations.map(info => {
      const row = document.createElement("div");
      row.className = "bd-translation" + (info.id === chosen ? " current" : "");
      const pick = document.createElement("button");
      pick.type = "button";
      pick.className = "bd-pick";
      pick.dataset.bdChoose = info.id;
      pick.setAttribute("role", "radio");
      pick.setAttribute("aria-checked", String(info.id === chosen));
      const name = document.createElement("span");
      name.className = "bd-name";
      name.textContent = info.name + (info.abbreviation ? ` (${info.abbreviation})` : "");
      const meta = document.createElement("span");
      meta.className = "bd-meta";
      meta.textContent = [`${info.books} Bücher`, info.verses ? `${info.verses.toLocaleString("de-DE")} Verse` : "",
                          info.id === BIBLE_DEFAULT_TRANSLATION ? "Standard" : "", info.license].filter(Boolean).join(" · ");
      pick.append(name, meta);
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "danger bd-remove";
      remove.dataset.bdDelete = info.id;
      remove.textContent = "Entfernen";
      remove.setAttribute("aria-label", `${info.name} entfernen`);
      row.append(pick, remove);
      return row;
    }));
  }
  const manage = status.manage !== false;
  BIBLE.manage = manage;
  $("bd-remote").hidden = manage;
  $("bd-import").hidden = !manage;
  list.querySelectorAll("[data-bd-delete]").forEach(button => { button.hidden = !manage; });
  $("bd-folder").textContent = status.folder ? `Oder die .json-Dateien in diesen Ordner kopieren: ${status.folder}` : "";
  document.querySelectorAll("[data-bd-layout]").forEach(b => b.setAttribute("aria-checked", String(settings.layout === b.dataset.bdLayout)));
  document.querySelectorAll("[data-bd-numbers]").forEach(b => b.setAttribute("aria-checked", String(String(settings.numbers !== false) === b.dataset.bdNumbers)));
  document.querySelectorAll("[data-bd-overlay]").forEach(b => b.setAttribute("aria-checked", String(settings.overlay === b.dataset.bdOverlay)));
  $("bd-url").textContent = `http://127.0.0.1:${location.port || "80"}/overlay/bible.html`;
}

function bibleDialogError(message) {
  $("bd-error").hidden = !message;
  $("bd-error").textContent = message || "";
}

async function openBibleDialog(openImport) {
  await loadBibleStatus();
  bibleDialogError("");
  BIBLE.plan = null;
  $("bd-plan").hidden = true;
  $("bd-obs-apply").hidden = true;
  $("bd-import").open = !!openImport || !(BIBLE.status && BIBLE.status.translations.length);
  renderBibleDialog();
  $("bible-dialog").showModal();
}

async function saveBibleSettings(changes) {
  const result = await api("PUT", "/bible/settings", changes);
  if (!result.ok || result.data.ok === false) {
    if ($("bible-dialog").open) bibleDialogError(result.data.reason || "Nicht gespeichert");
    else toast(result.data.reason || "Nicht gespeichert", false);
    renderBibleTranslations(true);
    return;
  }
  bibleDialogError("");
  BIBLE.status = result.data;
  renderBibleDialog();
  renderBible();
  if (typeof refreshObsStatus === "function") refreshObsStatus();
}

// One request per file: .json translations carry their own ID and name; a
// text format (USFM, VPL, Zefania) takes them from the fields.
async function importBibleTranslation() {
  const files = [...($("bd-file").files || [])];
  if (!files.length) return bibleDialogError("Dateien wählen");
  const id = $("bd-id").value.trim().toLowerCase();
  const button = $("bd-import-btn");
  button.disabled = true;
  const installed = [];
  let error = "";
  for (const [index, file] of files.entries()) {
    button.textContent = files.length > 1 ? `Wird importiert… ${index + 1}/${files.length}` : "Wird importiert…";
    const query = new URLSearchParams({ filename: file.name });
    if (!/\.json$/i.test(file.name)) {
      query.set("id", files.length > 1 ? "" : id);
      query.set("name", $("bd-name").value.trim());
      query.set("abbreviation", $("bd-abbr").value.trim());
      query.set("license", $("bd-license").value.trim());
    }
    let answer, data = {};
    try {
      answer = await fetch(`/bible/translations/import?${query}`, {
        method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file,
      });
      try { data = await answer.json(); } catch (_) {}
    } catch (_) {
      data = { reason: "Dienst nicht erreichbar" };
    }
    if (!answer || !answer.ok || data.ok === false) {
      error = `${file.name}: ${data.reason || `HTTP ${answer ? answer.status : 0}`}`;
      break;
    }
    installed.push(...(data.translations || [data.translation]));
  }
  button.disabled = false;
  button.textContent = "Importieren";
  if (installed.length) {
    const names = installed.map(info => info.abbreviation || info.name);
    toast(installed.length === 1 ? `${installed[0].name} importiert` : `${installed.length} Übersetzungen importiert: ${names.join(", ")}`, true);
  }
  await loadBibleStatus();
  renderBibleDialog();
  if (error) return bibleDialogError(error);
  bibleDialogError("");
  $("bd-file").value = "";
  $("bd-text-fields").hidden = true;
  $("bd-import").open = false;
}

async function deleteBibleTranslation(id) {
  if (!window.confirm(`Übersetzung „${id}“ von diesem Dienst entfernen?`)) return;
  const result = await api("DELETE", `/bible/translations/${encodeURIComponent(id)}`);
  if (!result.ok || result.data.ok === false) return bibleDialogError(result.data.reason || "Nicht entfernt");
  await loadBibleStatus();
  renderBibleDialog();
}

// "OBS einrichten…": first what would be done (nothing changes), then "Jetzt einrichten".
async function checkBibleObs() {
  bibleDialogError("");
  const button = $("bd-obs-check");
  button.disabled = true;
  const result = await api("GET", "/bible/obs-setup");
  button.disabled = false;
  showBibleObsPlan(result);
}

function showBibleObsPlan(result) {
  const lcd = $("bd-plan");
  if (!result.ok || result.data.ok === false) {
    BIBLE.plan = null;
    $("bd-obs-apply").hidden = true;
    lcd.hidden = true;
    return bibleDialogError(result.data.reason || "OBS nicht erreichbar");
  }
  BIBLE.plan = result.data;
  lcd.hidden = false;
  if (result.data.ready) {
    lcd.className = "update-lcd ok";
    lcd.textContent = "Alles eingerichtet: „Bibel (Mixer)“ ist in Cam 1 und Cam 2.";
    $("bd-obs-apply").hidden = true;
    return;
  }
  lcd.className = "update-lcd";
  const lines = ["Wird gemacht:", ...result.data.steps.map(step => `• ${step.text}`)];
  if (BIBLE.manage === false) lines.push("Einrichten geht nur am Dienst-PC selbst (Browser dort öffnen).");
  lcd.replaceChildren(...lines.map(text => {
    const line = document.createElement("div");
    line.textContent = text;
    return line;
  }));
  $("bd-obs-apply").hidden = BIBLE.manage === false || !result.data.steps.some(step => step.do !== "missing-scene");
}

async function applyBibleObs() {
  const button = $("bd-obs-apply");
  button.disabled = true;
  const result = await api("POST", "/bible/obs-setup", { plan: BIBLE.plan && BIBLE.plan.id });
  button.disabled = false;
  if (result.data && result.data.plan) {   // OBS changed since the check: show what it needs now
    showBibleObsPlan({ ok: true, data: result.data.plan });
    return bibleDialogError(result.data.reason);
  }
  if (!result.ok || result.data.ok === false) return bibleDialogError(result.data.reason || "OBS nicht eingerichtet");
  toast("OBS eingerichtet: Bibel (Mixer)", true);
  await checkBibleObs();
  if (typeof refreshObsStatus === "function") refreshObsStatus();
}

// ---- events -------------------------------------------------------------------------

function initBible() {
  // The screen may have loaded before this runs, or after: either way it
  // gets the state as soon as it can take it.
  const frameLoaded = () => { BIBLE.frameReady = true; postBibleFrame(); };
  window.addEventListener("message", event => {
    if (event.origin === location.origin && event.data && event.data.bibleOverlayReady) frameLoaded();
  });
  $("bible-frame").addEventListener("load", frameLoaded);
  try {
    const doc = $("bible-frame").contentDocument;
    if (doc && doc.readyState === "complete" && doc.URL.includes("overlay/bible.html")) frameLoaded();
  } catch (_) {}
  $("bible-ref").addEventListener("input", scheduleBibleLookup);
  $("bible-ref").addEventListener("keydown", event => {
    if (event.key === "Escape") {
      $("bible-ref").value = "";
      scheduleBibleLookup();
    }
  });
  $("bible-form").addEventListener("submit", event => {
    event.preventDefault();
    clearTimeout(BIBLE.lookupTimer);
    showBible($("bible-ref").value.trim());
  });
  $("bible-refs").addEventListener("click", event => {
    const chip = event.target.closest("[data-bible-ref]");
    if (chip) showBible(chip.dataset.bibleRef, chip.dataset.bibleRow);
  });
  $("bible-prev").addEventListener("click", () => turnBiblePage({ delta: -1 }));
  $("bible-next").addEventListener("click", () => turnBiblePage({ delta: 1 }));
  $("bible-pages").addEventListener("click", event => {
    const chip = event.target.closest("[data-bible-page]");
    if (chip) turnBiblePage({ index: Number(chip.dataset.biblePage) });
  });
  $("bible-clear").addEventListener("click", clearBible);
  document.querySelectorAll("[data-bible-cam]").forEach(key => key.addEventListener("click", () => pressBibleCam(key)));
  $("bible-settings-btn").addEventListener("click", () => openBibleDialog(false));
  $("bible-translation").addEventListener("change", async event => {
    await saveBibleSettings({ translation: event.target.value });
    if ($("bible-ref").value.trim()) scheduleBibleLookup();   // the preview in the new translation
  });
  $("bible-hint-btn").addEventListener("click", () => openBibleDialog(true));
  $("bd-close").addEventListener("click", () => $("bible-dialog").close());
  $("bd-import-btn").addEventListener("click", importBibleTranslation);
  $("bd-obs-check").addEventListener("click", checkBibleObs);
  $("bd-obs-apply").addEventListener("click", applyBibleObs);
  $("bible-dialog").addEventListener("click", event => {
    const choose = event.target.closest("[data-bd-choose]");
    const remove = event.target.closest("[data-bd-delete]");
    const layout = event.target.closest("[data-bd-layout]");
    const numbers = event.target.closest("[data-bd-numbers]");
    const overlay = event.target.closest("[data-bd-overlay]");
    if (choose) saveBibleSettings({ translation: choose.dataset.bdChoose });
    else if (remove) deleteBibleTranslation(remove.dataset.bdDelete);
    else if (layout) saveBibleSettings({ layout: layout.dataset.bdLayout });
    else if (numbers) saveBibleSettings({ numbers: numbers.dataset.bdNumbers === "true" });
    else if (overlay) saveBibleSettings({ overlay: overlay.dataset.bdOverlay });
  });
  // Fields only for one text-format file; its name as the default ID (eBible.org: "deu1912_usfm.zip").
  $("bd-file").addEventListener("change", () => {
    const files = [...($("bd-file").files || [])];
    const file = files[0];
    $("bd-text-fields").hidden = files.length !== 1 || /\.json$/i.test(file.name);
    if (!file || $("bd-text-fields").hidden) return;
    const stem = file.name.replace(/\.[^.]+$/, "").replace(/_(usfm|vpl|html|readaloud)$/i, "").toLowerCase().replace(/[^a-z0-9_-]/g, "");
    if (!$("bd-id").value.trim() && stem) $("bd-id").value = stem.slice(0, 40);
  });
  renderBible();
  loadBibleStatus();
  followBibleLive();
  setInterval(renderBibleRefs, 2000);   // the running row changes with the program poll
}
