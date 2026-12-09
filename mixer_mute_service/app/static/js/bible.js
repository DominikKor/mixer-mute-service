// Mixer Mute Service UI (bible.js): the Bibel section.
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.

// ---- Bibel ----------------------------------------------------------------------
// Our own Bible overlay (app/bible/): a reference typed here, picked in the
// book picker below (book, chapter, verses), or a row's key under its
// Bibelverse field goes live as pages; OBS shows the live page with the
// "Bibeltext live" key (in the scene on air, here too, with its live
// colour), the screens of the Bibeltext Desktop keys show it as well. The screen on the left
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
  books: null,           // GET /bible/books: the picker's books of the translation in use
  booksFor: null,        // ... for this translation id
  // The picker: the book and chapter on screen, the verses chosen (to null:
  // one verse so far, the next tap makes it a range), the reference built.
  pick: { book: null, chapter: null, from: null, to: null, ref: "" },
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
    status.textContent = "Stelle eingeben oder unten wählen, Live drücken, dann mit „Bibeltext live“ einblenden.";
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
  renderBiblePicker();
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
    button.title = kind === "row" ? `${reference} aus dem laufenden Programmpunkt sofort live auf allen Ausgaben` : `${reference} live schalten`;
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

// The "Bibeltext live" key: "ausblenden" while the text shows in the scene
// on air (the colour comes from applyObsStatus in controls.js, as on the
// Steuerung key); its title names that scene.
function syncBibleCamKeys() {
  const status = typeof OBS_STATUS !== "undefined" && OBS_STATUS && OBS_STATUS.ok ? OBS_STATUS : null;
  const overlays = status && Array.isArray(status.overlays) ? status.overlays : [];
  document.querySelectorAll("[data-bible-cam]").forEach(key => {
    const entry = overlays.find(o => o.scene === key.dataset.obsOverlayScene && o.source === key.dataset.obsOverlaySource);
    // Red (applyObsStatus) is the truth: OBS, or the service for its other outputs.
    const shown = key.classList.contains("obs-program") || (!!entry && entry.shown === true);
    const scene = entry && entry.live_scene ? `„${entry.live_scene}“` : "der Live-Szene";
    const bible = typeof OBS_STATUS !== "undefined" && OBS_STATUS && OBS_STATUS.bible;
    key.querySelector(".bible-cam-state").textContent = shown ? "ausblenden" : "einblenden";
    key.title = bible && !bible.obs
      ? `Bibeltext auf allen Ausgaben ${shown ? "ausblenden" : "einblenden"}`
      : entry && entry.shown === null
        ? `${scene} hat keine Bibel-Quelle (Bibel → Einstellungen… → OBS einrichten)`
        : `Bibeltext auf allen Ausgaben ${shown ? "ausblenden" : "einblenden"} (OBS: in ${scene}, bleibt bei jedem Schnitt)`;
  });
}

// ---- book picker (BibleShow-like) ----------------------------------------------------
// Book, then chapter, then verse: the reference goes into the field above,
// so preview, Live and paging work as with a typed one. One tap on a verse
// chooses it; a second tap on another verse makes the range between them
// (either order); the next tap starts anew. "Ganzes Kapitel" takes the
// chapter. Books, chapters and verse counts come from the translation in use.

const BIBLE_TESTAMENTS = [["at", "Altes Testament"], ["nt", "Neues Testament"]];

function biblePickBook() {
  const books = (BIBLE.books && BIBLE.books.books) || [];
  return books.find(book => book.code === BIBLE.pick.book) || null;
}

// The reference of a choice: "Johannes 3", "Johannes 3,16", "Johannes 3,16-18".
function bibleReferenceOf(book, chapter, from, to) {
  if (!book || !chapter) return "";
  if (!from) return `${book.name} ${chapter}`;
  const last = to && to !== from ? Math.max(from, to) : null;
  const first = to ? Math.min(from, to) : from;
  return `${book.name} ${chapter},${first}${last ? `-${last}` : ""}`;
}

// A tap on verse n: {from, to} after it (see above).
function bibleVerseTap(pick, n) {
  if (pick.from === null || pick.to !== null) return { from: n, to: null };
  return { from: Math.min(pick.from, n), to: Math.max(pick.from, n) };
}

function bibleCrumbs() {
  const book = biblePickBook();
  const crumbs = [{ step: "books", text: "Bücher" }];
  if (book) crumbs.push({ step: "chapters", text: book.name });
  if (book && BIBLE.pick.chapter) {
    crumbs.push({ step: "verses", text: String(BIBLE.pick.chapter) });
    if (BIBLE.pick.from) {
      const first = BIBLE.pick.to ? Math.min(BIBLE.pick.from, BIBLE.pick.to) : BIBLE.pick.from;
      const last = BIBLE.pick.to && BIBLE.pick.to !== BIBLE.pick.from ? Math.max(BIBLE.pick.from, BIBLE.pick.to) : null;
      crumbs.push({ step: null, text: last ? `${first}–${last}` : String(first) });
    }
  }
  return crumbs;
}

function biblePickKey(text, attrs, extra) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = text;
  for (const [name, value] of Object.entries(attrs)) button.setAttribute(name, value);
  if (extra) extra(button);
  return button;
}

function renderBiblePicker() {
  const picker = $("bible-picker");
  const data = BIBLE.books;
  picker.hidden = !(data && data.books && data.books.length);
  if (picker.hidden) return;
  const pick = BIBLE.pick;
  const book = biblePickBook();
  if (!book) Object.assign(pick, { book: null, chapter: null, from: null, to: null });
  else if (pick.chapter && pick.chapter > book.verses.length) Object.assign(pick, { chapter: null, from: null, to: null });
  const step = !book ? "books" : !pick.chapter ? "chapters" : "verses";
  const signature = JSON.stringify([data.translation, step, pick.book, pick.chapter, pick.from, pick.to]);
  if (picker.dataset.signature === signature) return;   // never replace a key under a finger
  picker.dataset.signature = signature;
  picker.dataset.step = step;

  const crumbs = bibleCrumbs();
  $("bp-crumbs").replaceChildren(...crumbs.flatMap((crumb, index) => {
    const last = index === crumbs.length - 1;
    const part = crumb.step && !last
      ? biblePickKey(crumb.text, { class: "bp-crumb", "data-bp-go": crumb.step })
      : Object.assign(document.createElement("span"), { className: "bp-crumb current", textContent: crumb.text });
    if (last) part.setAttribute("aria-current", "step");
    return index ? [Object.assign(document.createElement("span"), { className: "bp-sep", textContent: "›" }), part] : [part];
  }));
  $("bp-back").disabled = step === "books";
  $("bp-whole").hidden = step !== "verses";
  $("bp-whole").setAttribute("aria-pressed", String(step === "verses" && !pick.from && pick.ref !== ""));
  $("bp-live").hidden = !pick.ref || step === "books";
  $("bp-hint").textContent = step === "books" ? "Buch wählen"
    : step === "chapters" ? `${book.name}: Kapitel wählen`
    : pick.from && pick.to === null ? "Noch einen Vers antippen für einen Bereich – oder Live"
    : pick.from ? "Live drücken, oder neu wählen" : "Vers antippen (oder ganzes Kapitel)";

  const grid = $("bp-grid");
  if (step === "books") {
    grid.className = "bp-grid bp-books";
    grid.replaceChildren(...BIBLE_TESTAMENTS.map(([testament, title]) => {
      const books = data.books.filter(entry => entry.testament === testament);
      const group = document.createElement("div");
      group.className = `bp-testament bp-${testament}`;
      group.setAttribute("role", "group");
      group.setAttribute("aria-label", title);
      group.hidden = !books.length;
      const head = Object.assign(document.createElement("div"), { className: "bp-testament-title", textContent: title });
      const keys = document.createElement("div");
      keys.className = "bp-keys";
      keys.append(...books.map(entry => biblePickKey(entry.short, {
        class: "bp-book", "data-bp-book": entry.code, "data-genre": entry.genre,
        "aria-label": entry.name, title: `${entry.name} (${(data.genres.find(g => g.key === entry.genre) || {}).name || ""})`,
      })));
      group.append(head, keys);
      return group;
    }), bibleGenreLegend(data));
  } else if (step === "chapters") {
    grid.className = "bp-grid bp-numbers";
    grid.replaceChildren(...book.verses.map((_count, index) => biblePickKey(String(index + 1), {
      class: "bp-num", "data-bp-chapter": String(index + 1), "aria-label": `${book.name} ${index + 1}`,
    })));
  } else {
    const count = book.verses[pick.chapter - 1] || 0;
    const first = pick.from ? (pick.to ? Math.min(pick.from, pick.to) : pick.from) : 0;
    const last = pick.from ? (pick.to ? Math.max(pick.from, pick.to) : pick.from) : -1;
    grid.className = "bp-grid bp-numbers";
    grid.replaceChildren(...Array.from({ length: count }, (_, index) => {
      const n = index + 1;
      const chosen = n >= first && n <= last;
      return biblePickKey(String(n), {
        class: "bp-num" + (chosen ? " chosen" : "") + (n === first || n === last ? " edge" : ""),
        "data-bp-verse": String(n), "aria-pressed": String(chosen), "aria-label": `Vers ${n}`,
      });
    }));
  }
}

function bibleGenreLegend(data) {
  const legend = document.createElement("div");
  legend.className = "bp-legend";
  legend.setAttribute("aria-hidden", "true");
  const used = new Set(data.books.map(book => book.genre));
  legend.append(...data.genres.filter(genre => used.has(genre.key)).map(genre => {
    const chip = Object.assign(document.createElement("span"), { className: "bp-genre", textContent: genre.name });
    chip.dataset.genre = genre.key;
    return chip;
  }));
  return legend;
}

// The choice goes into the field; the preview follows at once.
function applyBiblePick() {
  const ref = bibleReferenceOf(biblePickBook(), BIBLE.pick.chapter, BIBLE.pick.from, BIBLE.pick.to);
  BIBLE.pick.ref = ref;
  if (ref) {
    $("bible-ref").value = ref;
    clearTimeout(BIBLE.lookupTimer);
    lookupBible(ref);
  }
  renderBiblePicker();
}

function biblePickGo(step) {
  const pick = BIBLE.pick;
  if (step === "books") Object.assign(pick, { book: null, chapter: null, from: null, to: null, ref: "" });
  else if (step === "chapters") Object.assign(pick, { chapter: null, from: null, to: null, ref: "" });
  else if (step === "verses") Object.assign(pick, { from: null, to: null, ref: "" });
  renderBiblePicker();
}

function biblePickBack() {
  const step = $("bible-picker").dataset.step;
  biblePickGo(step === "verses" ? "chapters" : "books");
}

function onBiblePickerClick(event) {
  const target = event.target.closest("button");
  if (!target || target.disabled) return;
  const pick = BIBLE.pick;
  if (target.dataset.bpGo) return biblePickGo(target.dataset.bpGo);
  if (target.dataset.bpBook) {
    const book = BIBLE.books.books.find(entry => entry.code === target.dataset.bpBook);
    Object.assign(pick, { book: book.code, chapter: null, from: null, to: null, ref: "" });
    if (book.verses.length === 1) pick.chapter = 1;   // Judas, Obadja ...: straight to the verses
    return renderBiblePicker();
  }
  if (target.dataset.bpChapter) {
    Object.assign(pick, { chapter: Number(target.dataset.bpChapter), from: null, to: null, ref: "" });
    return renderBiblePicker();
  }
  if (target.dataset.bpVerse) {
    Object.assign(pick, bibleVerseTap(pick, Number(target.dataset.bpVerse)));
    return applyBiblePick();
  }
}

async function loadBibleBooks() {
  const status = BIBLE.status;
  const id = status && status.translation ? status.translation.id : null;
  if (!id) {
    BIBLE.books = null;
    BIBLE.booksFor = null;
    return renderBiblePicker();
  }
  if (BIBLE.booksFor === id) return;
  BIBLE.booksFor = id;
  const result = await api("GET", "/bible/books");
  if (BIBLE.booksFor !== id) return;   // another translation meanwhile
  BIBLE.books = result.ok && result.data.ok !== false ? result.data : null;
  if (!BIBLE.books) BIBLE.booksFor = null;
  renderBiblePicker();
}

// ---- server ---------------------------------------------------------------------

async function loadBibleStatus() {
  const result = await api("GET", "/bible/status");
  if (!result.ok) return;
  BIBLE.status = result.data;
  if (!BIBLE.live) BIBLE.live = result.data.live;
  renderBible();
  loadBibleBooks();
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
  const problems = [result.data.warning, ...(result.data.screen_failures || [])].filter(Boolean);
  if (problems.length) toast(problems.join("; "), false);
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
  if (!result.ok || result.data.ok === false) toast(result.data.reason || "Bibeltext nicht umgeschaltet", false);
  else if (result.data.warning) toast(result.data.warning, false);   // an output did not follow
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
  renderBibleOutputs();
  document.querySelectorAll("[data-bd-numbers]").forEach(b => b.setAttribute("aria-checked", String(String(settings.numbers !== false) === b.dataset.bdNumbers)));
  document.querySelectorAll("[data-bd-overlay]").forEach(b => b.setAttribute("aria-checked", String(settings.overlay === b.dataset.bdOverlay)));
  $("bd-url").textContent = `http://127.0.0.1:${location.port || "80"}/overlay/bible.html`;
}

// ---- outputs: OBS and the monitors of one PC, each off / lower third / full -------------

const BIBLE_MONITORS = 5;   // app/config.py MAX_DESKTOP_MONITORS
const BIBLE_MODES = [["off", "Aus"], ["lower", "Bauchbinde"], ["full", "Vollbild"]];

function bibleOutputs() {
  const settings = BIBLE.status && BIBLE.status.settings;
  return settings && Array.isArray(settings.outputs) ? settings.outputs : [];
}

// The PC whose monitors are listed: picked in the dialog, else the one of the
// first monitor output, else the Anzeige PC.
function bibleOutputPc(outputs, pcs, picked) {
  if (picked) return picked;
  const screen = outputs.find(o => o.kind === "screen");
  if (screen) return screen.ip;
  const display = (pcs || []).find(pc => pc.id === "display") || (pcs || [])[0];
  return display ? display.ip : "";
}

// target: "obs" or a monitor number of pc; mode "off" takes the output away.
function bibleOutputsWith(outputs, pc, target, mode) {
  const isTarget = o => target === "obs" ? o.kind === "obs" : o.kind === "screen" && o.ip === pc && o.monitor === Number(target);
  const entry = mode === "off" ? null
    : target === "obs" ? { kind: "obs", mode } : { kind: "screen", ip: pc, monitor: Number(target), mode };
  const at = outputs.findIndex(isTarget);
  const out = outputs.filter(o => !isTarget(o));
  if (entry) out.splice(at >= 0 ? at : out.length, 0, entry);
  return out;
}

// Another PC chosen: the monitors set on the old one move to it.
function bibleOutputsMoved(outputs, from, to) {
  const seen = new Set();
  return outputs.map(o => o.kind === "screen" && o.ip === from ? { ...o, ip: to } : o).filter(o => {
    const key = o.kind === "obs" ? "obs" : `${o.ip}#${o.monitor}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function bibleOutputMode(outputs, pc, target) {
  const found = outputs.find(o => target === "obs" ? o.kind === "obs" : o.kind === "screen" && o.ip === pc && o.monitor === Number(target));
  return found ? found.mode : "off";
}

function renderBibleOutputs() {
  const box = $("bd-outputs");
  if (!box) return;
  const outputs = bibleOutputs();
  const pcs = BIBLE.pcs || [];
  const pc = bibleOutputPc(outputs, pcs, BIBLE.outputPc);
  const row = (label, target) => {
    const name = Object.assign(document.createElement("div"), { className: "bd-out-label", textContent: label });
    const seg = Object.assign(document.createElement("div"), { className: "bd-seg" });
    seg.setAttribute("role", "radiogroup");
    seg.setAttribute("aria-label", label);
    const mode = bibleOutputMode(outputs, pc, target);
    for (const [value, text] of BIBLE_MODES) {
      const button = Object.assign(document.createElement("button"), { type: "button", textContent: text });
      button.setAttribute("role", "radio");
      button.setAttribute("aria-checked", String(mode === value));
      button.dataset.bdOut = String(target);
      button.dataset.bdMode = value;
      seg.appendChild(button);
    }
    return [name, seg];
  };
  const pick = Object.assign(document.createElement("select"), { id: "bd-pc", className: "pf-input" });
  pick.setAttribute("aria-label", "PC mit den Monitoren");
  const options = pcs.map(item => [item.ip, `${item.name} (${item.ip})`]);
  if (pc && !options.some(([ip]) => ip === pc)) options.push([pc, pc]);
  for (const [ip, text] of options) pick.appendChild(Object.assign(document.createElement("option"), { value: ip, textContent: text, selected: ip === pc }));
  const pcLabel = Object.assign(document.createElement("label"), { className: "bd-out-label", textContent: "Anzeige-PC", htmlFor: "bd-pc" });
  const children = [...row("OBS (Stream)", "obs"), pcLabel, pick];
  for (let monitor = 1; monitor <= BIBLE_MONITORS; monitor++) children.push(...row(`Monitor ${monitor}`, monitor));
  box.replaceChildren(...children);
  // Monitors of other PCs (set over the API, or before the PC was changed): kept, named here.
  const other = outputs.filter(o => o.kind === "screen" && o.ip !== pc);
  $("bd-outputs-other").hidden = !other.length;
  $("bd-outputs-other").textContent = other.length
    ? "Außerdem: " + other.map(o => `Monitor ${o.monitor} auf ${o.ip} (${o.mode === "lower" ? "Bauchbinde" : "Vollbild"})`).join(", ")
    : "";
}

async function loadBiblePcs() {
  const result = await api("GET", "/target-pcs");
  if (result.ok && Array.isArray(result.data.pcs)) BIBLE.pcs = result.data.pcs;
}

function setBibleOutput(target, mode) {
  const outputs = bibleOutputs();
  const pc = bibleOutputPc(outputs, BIBLE.pcs, BIBLE.outputPc);
  if (target !== "obs" && !pc) return;
  saveBibleSettings({ outputs: bibleOutputsWith(outputs, pc, target, mode) });
}

function changeBibleOutputPc(ip) {
  const outputs = bibleOutputs();
  const from = bibleOutputPc(outputs, BIBLE.pcs, BIBLE.outputPc);
  BIBLE.outputPc = ip;
  const moved = bibleOutputsMoved(outputs, from, ip);
  if (JSON.stringify(moved) !== JSON.stringify(outputs)) saveBibleSettings({ outputs: moved });
  else renderBibleOutputs();
}

function bibleDialogError(message) {
  $("bd-error").hidden = !message;
  $("bd-error").textContent = message || "";
}

async function openBibleDialog(openImport) {
  await Promise.all([loadBibleStatus(), loadBiblePcs()]);
  BIBLE.outputPc = null;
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
  loadBibleBooks();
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
    const notes = result.data.steps.map(step => `• ${step.text}`);
    lcd.replaceChildren(...[`Alles eingerichtet: „Bibel (Mixer)“ ist in ${(result.data.scenes || []).length} Szenen.`, ...notes]
      .map(text => Object.assign(document.createElement("div"), { textContent: text })));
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
  $("bd-obs-apply").hidden = BIBLE.manage === false || !result.data.steps.some(step => !["missing-scene", "skip"].includes(step.do));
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
  $("bible-ref").addEventListener("input", () => {
    // Typed over the picker's choice: its verses are no longer what the field says.
    if (BIBLE.pick.ref && $("bible-ref").value.trim() !== BIBLE.pick.ref) {
      Object.assign(BIBLE.pick, { from: null, to: null, ref: "" });
      renderBiblePicker();
    }
    scheduleBibleLookup();
  });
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
  $("bp-grid").addEventListener("click", onBiblePickerClick);
  $("bp-crumbs").addEventListener("click", onBiblePickerClick);
  $("bp-back").addEventListener("click", biblePickBack);
  $("bp-whole").addEventListener("click", () => {
    Object.assign(BIBLE.pick, { from: null, to: null });
    applyBiblePick();
  });
  $("bp-live").addEventListener("click", () => {
    const value = $("bible-ref").value.trim() || BIBLE.pick.ref;
    clearTimeout(BIBLE.lookupTimer);
    showBible(value);
  });
  document.querySelectorAll("[data-bible-cam]").forEach(key => key.addEventListener("click", () => pressBibleCam(key)));
  $("bible-settings-btn").addEventListener("click", () => openBibleDialog(false));
  $("bible-translation").addEventListener("change", async event => {
    await saveBibleSettings({ translation: event.target.value });
    if ($("bible-ref").value.trim()) scheduleBibleLookup();   // the preview in the new translation
  });
  $("bible-hint-btn").addEventListener("click", () => openBibleDialog(true));
  $("bd-close").addEventListener("click", () => $("bible-dialog").close());
  $("bd-import-btn").addEventListener("click", importBibleTranslation);
  $("bd-outputs").addEventListener("change", event => {
    if (event.target.id === "bd-pc") changeBibleOutputPc(event.target.value);
  });
  $("bd-obs-check").addEventListener("click", checkBibleObs);
  $("bd-obs-apply").addEventListener("click", applyBibleObs);
  $("bible-dialog").addEventListener("click", event => {
    const choose = event.target.closest("[data-bd-choose]");
    const remove = event.target.closest("[data-bd-delete]");
    const output = event.target.closest("[data-bd-out]");
    const numbers = event.target.closest("[data-bd-numbers]");
    const overlay = event.target.closest("[data-bd-overlay]");
    if (choose) saveBibleSettings({ translation: choose.dataset.bdChoose });
    else if (remove) deleteBibleTranslation(remove.dataset.bdDelete);
    else if (output) setBibleOutput(output.dataset.bdOut === "obs" ? "obs" : Number(output.dataset.bdOut), output.dataset.bdMode);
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
