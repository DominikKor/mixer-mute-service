// Mixer Mute Service UI (songs.js): Songs: live control, presenter keys, new song, song picker.
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.

// ---- Songs (FoilPresenter library on the display PC) ----------------------
// The service reads the library through the display agent; one slide at a
// time is shown on the display PC. Here: the song choice in program rows, the
// shared settings, and the live strip with a 16:9 preview of every slide.

let SONG_LIST = [];                // [{id, title, books, slide_count}]
const SONG_INDEX = new Map();
let SONG_SETTINGS = null;
let SONG_LIBRARY = { loaded_at: null, errors: [] };
let SONG_LIVE = { song_id: null, slide: 0, blank: false, song: null };
let SONG_LIVE_FULL = true;   // next poll fetches the song itself (library reloaded)
let SONG_BUSY = false;   // a press whose result only the answer tells is on its way
// Counts the live states a press brought (songAction, Weiter): a poll sent
// before one is dropped, or it would put the old slide back for a moment
// (and Weiter's "expected_step" with it).
let SONG_LIVE_STEPS = 0;

async function loadSongs() {
  const [list, settings] = await Promise.all([api("GET", "/songs"), api("GET", "/songs/settings")]);
  if (settings.ok) SONG_SETTINGS = settings.data;
  if (list.ok && Array.isArray(list.data.songs)) {
    SONG_LIST = list.data.songs;
    SONG_LIBRARY = { loaded_at: list.data.loaded_at, errors: list.data.errors || [] };
    SONG_INDEX.clear();
    for (const song of SONG_LIST) SONG_INDEX.set(song.id, song);
    SONG_LIVE_FULL = true;
  }
  document.querySelectorAll(".program-desktop").forEach(syncProgramDesktop);  // Liedtext steps: the song's label
  renderSongLive();
}

// Slide drawing (SLIDE, renderSlide, songSlide, ...): js/slide-render.js, loaded before this file.

// A slide number of the live song counts in its layout: the jump says which
// one ({rev}), so after a new layout (settings, screens) it still lands on the
// verse part that was tapped. {} for another song.
function songLiveRev(songId) {
  const song = SONG_LIVE.song;
  return song && song.layout_rev && (songId === undefined || songId === SONG_LIVE.song_id) ? { rev: song.layout_rev } : {};
}

// This page, for /songs/layout: a newer preview from it makes an older one
// that still waits there pointless.
const SONG_PAGE_ID = Math.random().toString(36).slice(2, 12);

// The song laid out by the service with these (maybe unsaved) settings:
// {song_id} or {song}; null when the service cannot answer.
async function fetchSongLayout(request, settings) {
  const result = await api("POST", "/songs/layout", { ...request, settings, client: SONG_PAGE_ID });
  return result.ok && result.data && result.data.ok ? result.data.song : null;
}

// "Glauben Hoffen Singen" -> "GHS"; a one-word name ("GHS") stays as it is.
function bookAbbr(name) {
  const words = String(name || "").trim().split(/\s+/).filter(Boolean);
  return words.length > 1 ? words.map(w => w[0]).join("").toLocaleUpperCase("de") : words[0] || "";
}

function bookNumber(book) { return String(book.number ?? "").trim(); }

// The preferred songbook (GHS) as the service prefers it when a number is in several (app/program_templates.py).
function isPreferredBook(name) {
  const words = String(name || "").toLocaleLowerCase("de").split(/\s+/).filter(Boolean).join(" ");
  return ["ghs", "glauben hoffen singen"].some(alias => words === alias || words.startsWith(alias + " "));
}

function songBookList(song) {
  return (song && (song.books || (SONG_INDEX.get(song.id) || {}).books)) || [];
}

// The book whose number goes in front of the title: GHS if the song has a number there, else the first numbered one.
function songMainBook(song) {
  const numbered = songBookList(song).filter(book => bookNumber(book));
  return numbered.find(book => isPreferredBook(book.name)) || numbered[0] || null;
}

function bookText(book) {
  return [bookAbbr(book.name), bookNumber(book)].filter(Boolean).join(" ");
}

// "GHS 123": the number in front of the title; "" for a song without one.
function songNumberText(song) {
  const book = songMainBook(song);
  return book ? bookText(book) : "";
}

// "GHS 123 · Aus meines Herzens Grunde"; the title alone when there is no number (no dangling separator).
function songLabel(song) {
  const number = songNumberText(song);
  return number ? `${number} · ${song.title}` : song.title;
}

// The other songbooks of a song (the main one is in front of the title already).
function songBooks(song) {
  const main = songMainBook(song);
  return songBookList(song).filter(book => book !== main).map(bookText).filter(Boolean).join(" · ");
}

// The preview of what the screens show; only drawn when it is another slide.
function renderSongPreview() {
  const song = SONG_LIVE.song, preview = $("song-preview");
  if (!song || !SONG_SETTINGS) return;
  preview.classList.toggle("blank", !!SONG_LIVE.blank);
  renderLiveSlide(preview, SONG_LIVE.blank ? { blank: true } : songSlide(song, SONG_LIVE.slide, SONG_SETTINGS), SONG_SETTINGS);
}

// Runs at every press and again at its answer: writes only what is different.
function renderSongLive() {
  renderSongPreview();
  renderSongDock();   // js/song-dock.js: the same keys at the running program row
  updateProgramCue();   // program.js: in the running row's song, Weiter says "Nächste Folie" / "Schwarz"
  renderSongScreens();   // js/song-screens.js: where the lyrics go, which screen failed
  if (typeof renderSongRemoteDot === "function") renderSongRemoteDot();   // js/song-remote.js: a phone is connected
  if (typeof renderProgramLive === "function") renderProgramLive();   // js/program-live.js: "Noch sichtbar"
  const wrap = $("song-live");
  const song = SONG_LIVE.song;
  wrap.classList.toggle("idle", !song);
  putNew($("song-live-title"), "textContent", song ? songLabel(song)
    : SONG_LIVE.blank ? "Bildschirm schwarz" : "Kein Lied auf dem Bildschirm");
  putNew($("song-live-pos"), "textContent", song
    ? (SONG_LIVE.blank ? "Schwarz" : `${SONG_LIVE.slide + 1} / ${songDisplaySlides(song, SONG_SETTINGS || {}).length}`)
      + (SONG_QUEUE.late ? " …" : "") : "");
  for (const id of ["song-prev-btn", "song-next-btn", "song-blank-btn", "song-hide-btn"]) $(id).disabled = !song || SONG_BUSY;
  $("song-blank-btn").classList.toggle("on", !!SONG_LIVE.blank);
  if (!song || !SONG_SETTINGS) return;
  const strip = $("song-slides");
  const slides = songDisplaySlides(song, SONG_SETTINGS);
  const sig = JSON.stringify([song.id, song.layout_rev || 0, slides.length, SONG_SETTINGS]);
  if (strip.dataset.sig !== sig) {
    strip.dataset.sig = sig;
    strip.replaceChildren(...slides.map((slide, i) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "song-thumb";
      button.dataset.songSlide = String(i);
      button.title = `Folie ${i + 1}${slide.key ? " · " + slide.key : ""} anzeigen`;
      const box = document.createElement("div");
      box.className = "slide-box";
      button.appendChild(box);
      return button;
    }));
    // Thumbnails need their size before they can be drawn.
    requestAnimationFrame(() => strip.querySelectorAll(".song-thumb").forEach((button, i) => {
      const box = button.querySelector(".slide-box");
      renderSlide(box, songSlide(song, i, SONG_SETTINGS), SONG_SETTINGS);
      const tag = document.createElement("span");
      tag.className = "slide-tag";
      tag.textContent = slides[i].key || String(i + 1);
      box.appendChild(tag);
    }));
  }
  strip.querySelectorAll(".song-thumb").forEach((button, i) => {
    button.classList.toggle("current", !SONG_LIVE.blank && i === SONG_LIVE.slide);
    button.disabled = SONG_BUSY;
  });
}

async function refreshSongLive() {
  if (!STAGE.on && !$("program-items").closest(".panel").classList.contains("open")
      && !$("songs-panel").classList.contains("open")) return;
  // The song itself (all slides) only comes along when it changed.
  const have = SONG_LIVE.song && !SONG_LIVE_FULL
    ? `?have=${encodeURIComponent(SONG_LIVE.song_id)}&rev=${SONG_LIVE.song.layout_rev || 0}` : "";
  const steps = SONG_LIVE_STEPS;
  const result = await api("GET", "/songs/live" + have);
  if (result.ok && result.data && !songStepsPending() && steps === SONG_LIVE_STEPS) {
    const data = result.data;
    if (data.song_unchanged && data.song_id === SONG_LIVE.song_id) data.song = SONG_LIVE.song;
    if (data.song_unchanged && !data.song) return;   // changed meanwhile: next poll fetches it
    SONG_LIVE = data;
    SONG_LIVE_FULL = false;
    renderSongLive();
  }
}

// ---- Presses on their way -----------------------------------------------------
// A press shows at once what it brings (SONG_LIVE, so the preview, the keys
// and the next press's "expected_step" go on from there) and is sent
// meanwhile; the service's answer then confirms or corrects it. Quick presses
// are sent one after the other, each with the state it was pressed from, so
// none is lost and none skips a slide. If one is refused or no screen took it,
// the page shows what the service says is on screen, and the steps after it
// are dropped (with a message): they went on from a slide that never came.
// "Schwarz", "Aus" and another song are sent all the same (songPressHolds). A press whose result the page cannot know (another song, "Aus")
// waits for the answer: SONG_BUSY.
const SONG_QUEUE = { waiting: [], sent: null, base: null, at: -Infinity, late: false, lateTimer: 0 };
const SONG_QUEUE_MAX = 4;          // more are not taken: a service that hangs must not page on by itself later
const SONG_STEP_TIMEOUT_MS = 8000;
const SONG_LATE_MS = 400;          // no answer yet: the position gets a "…"

function songStepsPending() { return !!SONG_QUEUE.sent || SONG_QUEUE.waiting.length > 0; }

// What a press makes of the live song ({slide, blank}), as the service steps
// (_plan_next, _plan_prev in app/songs.py); null: only the answer can tell.
function songAhead(path, body, live, count) {
  if (!live.song || count < 1) return null;
  const last = count - 1, slide = live.slide, blank = !!live.blank;
  if (path.endsWith("/next")) {
    return slide >= last ? { slide, blank: true } : { slide: slide + (blank ? 0 : 1), blank: false };
  }
  if (path.endsWith("/prev") || path.endsWith("/back")) {
    return { slide: blank ? Math.min(slide, last) : Math.max(0, slide - 1), blank: false };
  }
  if (path === "/songs/blank") return { slide, blank: true };
  if (path === "/songs/show" && body.song_id === live.song_id && body.slide >= 0 && body.slide <= last) {
    return { slide: body.slide, blank: false };
  }
  return null;
}

function songSlideCount(live) { return live.song ? songDisplaySlides(live.song, SONG_SETTINGS || {}).length : 0; }

// resume: back from black, to whatever slide is live when it is sent.
function songAction(path, body, resume = false) {
  if (SONG_BUSY) return;
  if (SONG_QUEUE.waiting.length + (SONG_QUEUE.sent ? 1 : 0) >= SONG_QUEUE_MAX) {
    toast("Die Liedanzeige antwortet noch nicht – einen Moment", "info");
    return;
  }
  const ahead = songAhead(path, body, SONG_LIVE, songSlideCount(SONG_LIVE));
  if (!songStepsPending()) {
    SONG_QUEUE.base = SONG_LIVE;
    SONG_QUEUE.lateTimer = setTimeout(() => { SONG_QUEUE.late = true; renderSongLive(); }, SONG_LATE_MS);
  }
  if (ahead) SONG_LIVE = { ...SONG_LIVE, ...ahead };
  else SONG_BUSY = true;
  SONG_QUEUE.waiting.push({ path, body, resume, key: ahead ? songStepKey() : null });
  SONG_QUEUE.at = performance.now();
  SONG_LIVE_STEPS++;
  sendSongPresses();   // on its way before anything is drawn
  renderSongLive();
}

async function sendSongPresses() {
  if (SONG_QUEUE.sent) return;
  let unknown = false;
  while (SONG_QUEUE.waiting.length) {
    const press = SONG_QUEUE.sent = SONG_QUEUE.waiting.shift();
    const result = await api("POST", press.path, press.body, { timeout: SONG_STEP_TIMEOUT_MS });
    SONG_QUEUE.sent = null;
    unknown = !takeSongAnswer(press, result);
    if (!songStepsPending()) {
      clearTimeout(SONG_QUEUE.lateTimer);
      SONG_QUEUE.late = SONG_BUSY = false;
    }
    songAnswerToast(result);
    renderSongLive();
  }
  // Refused without saying where the song is now, or no answer at all: ask.
  if (unknown) await Promise.all([refreshSongLive(), refreshProgramState()]);
}

// Is a waiting press still right after one before it failed? A step is not
// (it names the slide it was pressed on). A jump to a slide is, while the
// answer (known) says that its song is still on screen. Back from black is
// while no other song is known to be. The rest does not depend on the live
// song: black, off, another song.
function songPressHolds(press, known) {
  if (press.body && press.body.expected_step) return false;
  if (press.path !== "/songs/show" || !(press.key || press.resume)) return true;
  return (known || press.resume) && press.body.song_id === SONG_QUEUE.base.song_id;
}

// The live song once the waiting presses are done, from what is on screen now.
function songAfterWaiting() {
  let live = { ...SONG_QUEUE.base };
  for (const press of SONG_QUEUE.waiting) {
    if (press.resume && live.song && press.body.song_id === live.song_id) {
      press.body = { ...press.body, slide: live.slide, ...(live.song.layout_rev ? { rev: live.song.layout_rev } : {}) };
    }
    const ahead = songAhead(press.path, press.body, live, songSlideCount(live));
    if (ahead) live = { ...live, ...ahead };
    press.key = ahead ? songStepKey(live) : null;
  }
  return live;
}

// The answer to one press; false if it does not say what is on screen (a
// refused "show" names its song, but no slide: that is not the live one).
function takeSongAnswer(press, result) {
  const data = result.data || {}, known = "song_id" in data && "slide" in data;
  const taken = result.ok && data.ok !== false;
  if (known) SONG_QUEUE.base = { ...data, remote_connected: SONG_LIVE.remote_connected };
  // Not where the later presses went on from.
  if (!taken || !known || (press.key && press.key !== songStepKey(SONG_QUEUE.base))) {
    const before = SONG_QUEUE.waiting.length;
    SONG_QUEUE.waiting = SONG_QUEUE.waiting.filter(later => songPressHolds(later, known));
    const dropped = before - SONG_QUEUE.waiting.length;
    if (dropped) toast(dropped === 1 ? "Eine weitere Eingabe wurde nicht ausgeführt" : `${dropped} weitere Eingaben wurden nicht ausgeführt`, "info");
  }
  SONG_LIVE = songAfterWaiting();
  SONG_LIVE_STEPS++;
  SONG_QUEUE.at = performance.now();
  return known;
}

function songAnswerToast(result) {
  const data = result.data || {};
  if (result.ok && data.ok !== false) {
    noteSongScreensFailed(data);   // shown on the others, not on these
    if (data.hint) toast(data.hint, "info");   // Zurück on the first slide: it stays
  } else if (data.code === "stale") {
    // Another device (the phone remote) stepped first: the page shows where the song is now.
  } else if (data.reason === "program moved on") {
    toast("Schon weiter: gerade geändert (anderes Gerät oder doppelt getippt)", "info");
  } else {
    const screens = songScreensFailedText(data.screens);
    const reason = data.reason || "HTTP " + result.status;
    // When none answers, the reason says that the next Weiter starts the next row.
    toast(`Lied: ${data.weiter_step || data.zurueck_step ? reason + (screens && screens !== reason ? ` (${screens})` : "") : screens || reason}`, false);
  }
}

// The state the press saw (the service's live_step_key): a step from any other
// state (the phone remote was quicker) is refused instead of skipping a slide.
function songStepKey(live = SONG_LIVE) { return `song:${live.song_id}:${live.slide}:${live.blank ? 1 : 0}`; }
function songNext() { if (SONG_LIVE.song) songAction("/songs/next", { expected_step: songStepKey() }); }
function songPrev() { if (SONG_LIVE.song) songAction("/songs/prev", { expected_step: songStepKey() }); }
function songBlankToggle() {
  if (!SONG_LIVE.song) {
    // No song: black screen on the display PC, and off again.
    songAction(SONG_LIVE.blank ? "/songs/hide" : "/songs/blank");
    return;
  }
  if (SONG_LIVE.blank) songAction("/songs/show", { song_id: SONG_LIVE.song_id, slide: SONG_LIVE.slide, ...songLiveRev() }, true);
  else songAction("/songs/blank");
}

$("song-next-btn").addEventListener("click", songNext);
$("song-prev-btn").addEventListener("click", songPrev);
$("song-blank-btn").addEventListener("click", songBlankToggle);
$("song-hide-btn").addEventListener("click", () => songAction("/songs/hide"));
$("song-slides").addEventListener("click", event => {
  const button = event.target.closest("[data-song-slide]");
  if (button && SONG_LIVE.song) songAction("/songs/show", { song_id: SONG_LIVE.song_id, slide: Number(button.dataset.songSlide), ...songLiveRev() });
});
$("song-choose-btn").addEventListener("click", event => openSongSearch(event.currentTarget, song => {
  if (song) songAction("/songs/show", { song_id: song.id, slide: 0 });
}, false, { allowCreate: false }));  // a new song is not put on the screen straight away
new ResizeObserver(renderSongPreview).observe($("song-preview"));

// ---- Presenter keys (whenever the page is open) ----------------------------
// Clickers send Page Down / Page Up, many also "b" or "." for a black screen.
//   forward (Page Down, →): the big Weiter key (in the running row's song:
//        next slide, black, then the next row)
//   back (Page Up, ←): the Zurück key (in the song the previous slide; else
//        the row before becomes "Als Nächstes", nothing starts)
//   space: next slide of the song on screen only, never a program row
//   b or .: black screen and back on;  h: Beamer hide / unhide;  ?: the keys (js/program-live.js)
// Not while typing in a field or with a dialog open.

function presenterNext() {
  const go = $("program-go-btn");
  if (go.disabled) return toast(PROGRAM_BUSY.size ? "Programmpunkt startet noch" : "Kein weiterer Programmpunkt", "info");
  programWeiterGo();
}

function presenterBack() {
  const back = $("program-back-btn");
  if (back.disabled) return toast(PROGRAM_BUSY.size ? "Programmpunkt startet noch" : "Kein Punkt davor", "info");
  programZurueckGo();
}

// Which presenter action a key is (null: none). Only outside fields and
// dialogs (the keydown handler below checks that first): there arrows and
// Page Up/Down keep their own meaning.
function presenterKeyAction(key) {
  if (key === "PageDown" || key === "ArrowRight") return "next";
  if (key === "PageUp" || key === "ArrowLeft") return "back";
  if (key === " ") return "song-next";
  if (key === "b" || key === ".") return "blank";
  if (key === "h") return "beamer";
  if (key === "?") return "keys";
  return null;
}

let BEAMER_KEY_BUSY = false;
async function presenterBeamerToggle() {
  if (BEAMER_KEY_BUSY) return;
  BEAMER_KEY_BUSY = true;
  const id = BEAMER_HIDDEN === true ? "beamer-unhide" : "beamer-hide";
  try {
    const result = await api("POST", `/companion/buttons/${id}/press`);
    if (!result.ok || result.data.ok === false) {
      toast(`Beamer: ${result.data.reason || "HTTP " + result.status}`, false);
      return;
    }
    const state = await api("GET", "/beamer/state");
    renderBeamerState(state.ok ? state.data : null);
    toast(id === "beamer-hide" ? "Beamer hide" : "Beamer unhide", true);
  } finally {
    BEAMER_KEY_BUSY = false;
  }
}

document.addEventListener("keydown", event => {
  if (event.altKey || event.ctrlKey || event.metaKey || event.repeat) return;
  // A control that used the key itself (a channel fader takes Page Up/Down and
  // the arrows) must not also start the next program row.
  if (event.defaultPrevented) return;
  const t = event.target;
  if (t.closest && t.closest("input, textarea, select, dialog, [contenteditable]")) return;
  if (t.closest && t.closest("[role=slider], [role=radio], [role=radiogroup], [role=menu], .fader")) return;
  if (document.querySelector("dialog[open]")) return;
  // Space on a focused key would also press that key.
  if (event.key === " " && t.closest && t.closest("button")) return;
  const key = event.key.length === 1 ? event.key.toLowerCase() : event.key;
  const action = presenterKeyAction(key);
  if (action === "next") { event.preventDefault(); presenterNext(); }
  else if (action === "back") { event.preventDefault(); presenterBack(); }
  else if (action === "song-next") { if (SONG_LIVE.song) { event.preventDefault(); songNext(); } }
  else if (action === "blank") { event.preventDefault(); songBlankToggle(); }
  else if (action === "beamer") { event.preventDefault(); presenterBeamerToggle(); }
  else if (action === "keys") { event.preventDefault(); openProgramKeys(); }   // js/program-live.js
});

// ---- new song -----------------------------------------------------------------
// Pasted text is split into slides at blank lines; one slide may be the
// refrain. The order is made by the switches (refrain first / after every
// verse / last) and can then be edited freely as "1 R 2 R". The service writes
// the song as .foil into the library on the display PC.

const NEW_SONG = { refrain: null, manualOrder: false };

function newSongSlides() {
  return $("ns-text").value.replace(/\r\n?/g, "\n").split(/\n[ \t]*\n/).map(t => t.trim()).filter(Boolean);
}

// Verse numbers (1, 2, …) skip the refrain, as in the .foil file.
function newSongKeys(slides) {
  let n = 0;
  return slides.map((_, i) => (i === NEW_SONG.refrain ? "R" : String(++n)));
}

function newSongDefaultOrder(slides) {
  const keys = newSongKeys(slides);
  const verses = keys.filter(k => k !== "R");
  if (NEW_SONG.refrain === null) return verses;
  const start = $("ns-ref-start").checked, each = $("ns-ref-each").checked, end = $("ns-ref-end").checked;
  const order = start ? ["R"] : [];
  verses.forEach((verse, i) => {
    order.push(verse);
    const last = i === verses.length - 1;
    if ((each && !last) || (last && end)) order.push("R");
  });
  if (!verses.length) order.push("R");
  return order;
}

// "1 R 2 R" -> slide indices, or an error text.
function newSongParseOrder(slides) {
  const keys = newSongKeys(slides);
  const tokens = $("ns-order").value.toUpperCase().split(/[\s,;]+/).filter(Boolean)
    .map(t => (t === "REF" || t === "REFRAIN" ? "R" : t));
  if (!tokens.length) return { error: "Die Reihenfolge ist leer." };
  const bad = tokens.filter(t => !keys.includes(t));
  if (bad.length) return { error: `Unbekannt: ${bad.join(", ")} – verfügbar: ${keys.join(" ")}` };
  return { order: tokens.map(t => keys.indexOf(t)) };
}

function renderNewSong() {
  const slides = newSongSlides();
  if (NEW_SONG.refrain !== null && NEW_SONG.refrain >= slides.length) NEW_SONG.refrain = null;
  const keys = newSongKeys(slides);
  const list = $("ns-slides");
  list.replaceChildren();
  if (!slides.length) {
    const empty = document.createElement("div");
    empty.className = "ns-empty";
    empty.textContent = "Noch kein Text – oben einfügen, Strophen durch eine Leerzeile trennen.";
    list.appendChild(empty);
  } else {
    const row = (index, key, first) => {
      const label = document.createElement("label");
      label.className = "ns-slide" + (index !== null && index === NEW_SONG.refrain ? " refrain" : "");
      const radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "ns-refrain";
      radio.value = index === null ? "" : String(index);
      radio.checked = index === NEW_SONG.refrain;
      const k = document.createElement("span");
      k.className = "ns-key";
      k.textContent = key;
      const f = document.createElement("span");
      f.className = "ns-first";
      f.textContent = first;
      label.append(radio, k, f);
      list.appendChild(label);
    };
    row(null, "–", "Kein Refrain");
    slides.forEach((text, i) => row(i, keys[i] === "R" ? "Ref" : keys[i], text.split("\n")[0]));
  }
  const hasRefrain = NEW_SONG.refrain !== null;
  for (const id of ["ns-ref-start", "ns-ref-each", "ns-ref-end"]) $(id).disabled = !hasRefrain;
  if (!NEW_SONG.manualOrder) $("ns-order").value = newSongDefaultOrder(slides).join(" ");
  const parsed = slides.length ? newSongParseOrder(slides) : { error: "" };
  const hint = $("ns-order-hint");
  hint.textContent = parsed.error || "Strophen-Nummern und R für den Refrain, frei änderbar.";
  hint.classList.toggle("bad", !!parsed.error);
  if (!parsed.order) { NEW_SONG_PREVIEW.seq++; $("ns-preview").replaceChildren(); return; }
  // The new song as it will be shown (title slide included, one slide per
  // verse), laid out by the service with the saved settings.
  const song = {
    title: $("ns-title").value.trim(), copyright: $("ns-copyright").value.trim(),
    slides: parsed.order.map(index => ({ text: slides[index], key: keys[index] === "R" ? "Ref" : keys[index] })),
  };
  clearTimeout(NEW_SONG_PREVIEW.timer);
  const seq = ++NEW_SONG_PREVIEW.seq;
  NEW_SONG_PREVIEW.timer = setTimeout(async () => {
    const laid = await fetchSongLayout({ song }, {});
    if (seq !== NEW_SONG_PREVIEW.seq) return;   // typed on meanwhile
    drawSongSlides($("ns-preview"), laid || song, SONG_SETTINGS || {});
  }, 250);
}

// Typing in the new-song dialog lays the preview out again (debounced, the latest wins).
const NEW_SONG_PREVIEW = { seq: 0, timer: null };

// Every slide of a song as shown into container, each with its key.
function drawSongSlides(container, song, settings) {
  const shown = songDisplaySlides(song, settings);
  const boxes = shown.map(() => {
    const box = document.createElement("div");
    box.className = "slide-box";
    return box;
  });
  container.replaceChildren(...boxes);
  requestAnimationFrame(() => shown.forEach((slide, i) => {
    renderSlide(boxes[i], songSlide(song, i, settings), settings);
    const tag = document.createElement("span");
    tag.className = "slide-tag";
    tag.textContent = slide.title_slide ? "Titel" : slide.key;
    boxes[i].appendChild(tag);
  }));
}

// A song of the library with this title (case and spaces aside), or undefined.
function songWithTitle(title) {
  const key = String(title || "").trim().replace(/\s+/g, " ").toLowerCase();
  return key ? SONG_LIST.find(song => String(song.title || "").trim().replace(/\s+/g, " ").toLowerCase() === key) : undefined;
}

// The library folder is needed to save: said when the window opens, not after
// the whole text was typed. Also the hint under the title when the library has it.
function syncNewSongSetup() {
  const missing = !(SONG_SETTINGS && SONG_SETTINGS.library_path);
  $("ns-setup").hidden = !missing;
  $("ns-save").disabled = missing;
  const same = songWithTitle($("ns-title").value);
  $("ns-title-hint").hidden = !same;
  $("ns-title-hint").textContent = same ? `Ein Lied „${same.title}“ gibt es schon in der Bibliothek.` : "";
}

// prefillTitle / onCreated: opened from the song search with what was typed;
// the new song is then chosen for the row that searched. (A click on the
// "Neues Lied" key passes its event: not a title.)
function openNewSongDialog(prefillTitle, onCreated) {
  NEW_SONG.onCreated = typeof onCreated === "function" ? onCreated : null;
  NEW_SONG.refrain = null;
  NEW_SONG.manualOrder = false;
  for (const id of ["ns-title", "ns-copyright", "ns-text", "ns-order"]) $(id).value = "";
  if (typeof prefillTitle === "string") $("ns-title").value = prefillTitle.trim().slice(0, 120);
  $("ns-ref-start").checked = false;
  $("ns-ref-each").checked = true;
  $("ns-ref-end").checked = true;
  $("ns-error").hidden = true;
  syncNewSongSetup();
  $("new-song-dialog").showModal();
  renderNewSong();
  $("ns-title").focus();
}

$("song-new-btn").addEventListener("click", openNewSongDialog);
$("ns-cancel").addEventListener("click", () => $("new-song-dialog").close());
$("ns-open-settings").addEventListener("click", () => { $("new-song-dialog").close(); openSongDialog(); });
$("ns-title").addEventListener("input", syncNewSongSetup);
$("new-song-form").addEventListener("input", event => {
  if (event.target.id === "ns-order") NEW_SONG.manualOrder = true;
  if (event.target.name === "ns-refrain") {
    NEW_SONG.refrain = event.target.value === "" ? null : Number(event.target.value);
    NEW_SONG.manualOrder = false;
  }
  if (["ns-ref-start", "ns-ref-each", "ns-ref-end"].includes(event.target.id)) NEW_SONG.manualOrder = false;
  renderNewSong();
});
$("new-song-form").addEventListener("submit", async event => {
  event.preventDefault();
  const slides = newSongSlides();
  const parsed = newSongParseOrder(slides);
  const error = !$("ns-title").value.trim() ? "Bitte einen Titel eingeben."
    : !slides.length ? "Bitte den Liedtext eingeben." : parsed.error;
  $("ns-error").hidden = !error;
  $("ns-error").textContent = error || "";
  if (error) return;
  const save = $("ns-save");
  save.disabled = true;
  try {
    const result = await api("POST", "/songs/create", {
      title: $("ns-title").value.trim(), copyright: $("ns-copyright").value.trim(),
      slides, refrain: NEW_SONG.refrain, order: parsed.order,
    }, { timeout: 15000 });
    if (!result.ok || result.data.ok === false) {
      $("ns-error").hidden = false;
      $("ns-error").textContent = failText(result);
      return;
    }
    $("new-song-dialog").close();
    toast(`„${result.data.song.title}“ in der Bibliothek gespeichert`, true);
    await loadSongs();
    const created = SONG_INDEX.get(result.data.song_id) || result.data.song;
    if (NEW_SONG.onCreated) NEW_SONG.onCreated(created);
    NEW_SONG.onCreated = null;
  } finally {
    save.disabled = false;
  }
});

// ---- song choice: a search popover on <body> (a row's Liedtext step) --------

let SONG_SEARCH = null;

function closeSongSearch() {
  if (!SONG_SEARCH) return;
  document.removeEventListener("pointerdown", SONG_SEARCH.onOutside, true);
  SONG_SEARCH.pop.remove();
  SONG_SEARCH = null;
}

// The words of a book that a search can use: its name, its abbreviation ("FJ"); GHS is "GHS" and
// "Glauben Hoffen Singen" whichever way the library spells it.
function bookSearchText(book) {
  return `${book.name} ${bookAbbr(book.name)}${isPreferredBook(book.name) ? " ghs glauben hoffen singen" : ""}`.toLocaleLowerCase("de");
}

function songMatches(query) {
  // "GHS123" is "GHS 123"
  const q = query.trim().toLocaleLowerCase("de").replace(/\b([a-zäöüß]+)(\d+)\b/g, "$1 $2");
  if (!q) return SONG_LIST.slice(0, 40);
  const words = q.split(/\s+/);
  const matches = SONG_LIST.filter(song => {
    const hay = `${song.title} ${(song.books || []).map(b => `${bookSearchText(b)} ${b.number}`).join(" ")}`.toLocaleLowerCase("de");
    return words.every(w => hay.includes(w));
  });
  // A typed number lists the songs with exactly that hymnal number first ("12" before 112, 120 or 12a).
  // A book in front of it ("GHS 12", "Feiert Jesus 12") ranks the songs where THAT book has that number first.
  const number = word => word.replace(/^0+(?=\d)/, "");
  const wanted = [];  // {number, book: the words in front of it}
  let run = [];
  for (const word of words) {
    if (/^\d+$/.test(word)) { wanted.push({ number: number(word), book: run }); run = []; } else run.push(word);
  }
  if (wanted.length) {
    const hasNumber = (book, n) => String(book.number ?? "").trim().replace(/^0+(?=\d)/, "") === n;
    const inBook = (book, texts) => texts.every(w => bookSearchText(book).includes(w));
    const rank = song => {
      const books = song.books || [];
      if (wanted.some(w => w.book.length && books.some(b => hasNumber(b, w.number) && inBook(b, w.book)))) return 0;
      return wanted.some(w => books.some(b => hasNumber(b, w.number))) ? 1 : 2;
    };
    matches.sort((a, b) => rank(a) - rank(b));
  }
  return matches.slice(0, 40);
}

// onPick(song or null); allowNone adds "Kein Lied". Inside a modal dialog
// (everything outside it is inert) the popover opens in the dialog; options
// .candidates are listed first while the search is empty.
function openSongSearch(anchor, onPick, allowNone = true, options = {}) {
  closeSongSearch();
  const pop = document.createElement("div");
  pop.className = "song-search";
  pop.innerHTML = '<input type="search" class="pf-input" placeholder="Titel oder Liederbuch-Nummer" aria-label="Lied suchen" autocomplete="off" /><div class="song-search-list" role="listbox"></div>';
  const dialog = anchor.closest("dialog[open]");
  (dialog || document.body).appendChild(pop);
  const r = anchor.getBoundingClientRect();
  const width = pop.offsetWidth;
  const left = Math.min(Math.max(8, r.left), innerWidth - width - 8);
  if (dialog) {
    pop.style.position = "fixed";  // placed after the first render (placeInDialog)
    pop.style.left = `${left}px`;
  } else {
    pop.style.left = `${left + scrollX}px`;
    pop.style.top = `${r.bottom + 4 + scrollY}px`;
  }
  const input = pop.querySelector("input");
  const list = pop.querySelector(".song-search-list");
  const pick = song => { closeSongSearch(); onPick(song); };
  const render = () => {
    const candidates = !input.value.trim() && options.candidates?.length ? options.candidates : null;
    const matches = candidates || songMatches(input.value);
    list.replaceChildren();
    if (allowNone) {
      const none = document.createElement("button");
      none.type = "button";
      none.textContent = "Kein Lied";
      none.addEventListener("click", () => pick(null));
      list.appendChild(none);
    }
    const query = input.value.trim();
    if (!SONG_LIST.length) {
      const empty = document.createElement("div");
      empty.className = "song-search-empty";
      empty.textContent = SONG_LIBRARY.loaded_at
        ? "Die Bibliothek ist leer – ein Lied mit „Neues Lied“ anlegen."
        : "Bibliothek noch nicht geladen – unter „Liedanzeige“ laden.";
      list.appendChild(empty);
    } else if (query && !matches.length) {
      const empty = document.createElement("div");
      empty.className = "song-search-empty";
      empty.textContent = `Nichts gefunden für „${query}“.`;
      list.appendChild(empty);
    }
    if (query && options.allowCreate !== false) {
      // Not in the library: write it down right here, it is chosen afterwards.
      const create = document.createElement("button");
      create.type = "button";
      create.className = "song-search-create";
      create.textContent = `+ Neues Lied „${query}“ anlegen…`;
      create.addEventListener("click", () => { closeSongSearch(); openNewSongDialog(query, onPick); });
      list.appendChild(create);
    }
    matches.forEach((song, i) => {
      const button = document.createElement("button");
      button.type = "button";
      button.setAttribute("role", "option");
      if (i === 0 && input.value.trim()) button.classList.add("active");
      const title = document.createElement("span");
      title.textContent = songLabel(song);
      const books = document.createElement("span");
      books.className = "books";
      books.textContent = songBooks(song);
      button.append(title, books);
      button.addEventListener("click", () => pick(song));
      list.appendChild(button);
    });
  };
  input.addEventListener("input", render);
  input.addEventListener("keydown", event => {
    if (event.key === "Escape") { event.preventDefault(); closeSongSearch(); anchor.focus(); }
    if (event.key === "Enter") { event.preventDefault(); const first = songMatches(input.value)[0]; if (first) pick(first); }
  });
  const onOutside = event => { if (!pop.contains(event.target) && event.target !== anchor) closeSongSearch(); };
  document.addEventListener("pointerdown", onOutside, true);
  SONG_SEARCH = { pop, onOutside, anchor };   // anchor: js/program-follow.js moves the popover along
  render();
  if (dialog) {
    // Below the key, or above it when there is more room there; the list
    // shrinks so the whole popover stays on screen.
    const below = innerHeight - r.bottom - 12, above = r.top - 12;
    const room = below >= 300 || below >= above ? below : above;
    list.style.maxHeight = `${Math.max(120, Math.min(320, room - (pop.offsetHeight - list.offsetHeight)))}px`;
    if (room === below) pop.style.top = `${r.bottom + 4}px`;
    else pop.style.bottom = `${innerHeight - r.top + 4}px`;
  }
  input.focus();
}
