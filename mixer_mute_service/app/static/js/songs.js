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
let SONG_BUSY = false;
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

// Slide drawing. The service lays songs out (app/slide_layout.py: one slide
// per verse, one size per song and screen, line breaks) and sends
// the first screen's layout with the song ("shown", "layout"); here the lines
// are only drawn, scaled from that screen into the box, like _draw_slide() in
// desktop_agent/show_image_agent.py draws them on the display PC.
// Keep SLIDE/PREVIEW in sync with both (tests/test_slide_parity.py).
// padX/padY: the small margins of current display agents; a layout made for an
// agent from before them carries its own ("pad", the old wider ones).
const SLIDE = { padX: 0.02, padY: 0.025, titleH: 0.12, copyH: 0.08, line: 1.25 };
// The copyright as the service lays it out (draw.copy: {px, lines}): gap
// free above it in its size; its last line ends at the bottom margin.
const COPY = { gap: 0.6 };
// Next-slide preview: grey, the text colour mixed into the background.
const PREVIEW = { mix: 0.45 };
// The song's number under the title on the title slide ("GHS 440"): 3/4 of
// the title's size, only a little muted, a gap of 0.35 of the title's size
// above it. The title's own size comes from the service (TITLE_SCALE).
const SUBTITLE = { scale: 0.75, gap: 0.35, mix: 0.85 };

// Height of the number under the title for a title of size px (0 without one).
function subtitleHeight(px, subtitle) {
  return subtitle ? (SUBTITLE.gap + SUBTITLE.scale * SLIDE.line) * px : 0;
}

function mixColor(fg, bg, amount) {
  const a = parseInt(fg.slice(1), 16), b = parseInt(bg.slice(1), 16);
  return "#" + [16, 8, 0].map(s => {
    const x = (b >> s) & 255, y = (a >> s) & 255;
    return Math.round(x + (y - x) * amount).toString(16).padStart(2, "0");
  }).join("");
}

// [boxW, boxH] of the lyrics on a W x H screen: less the margins and this
// slide's title and copyright rows. Same as slide_box() in app/slide_layout.py.
// pad: [padX, padY] of the screen's agent (default: SLIDE's); copyH: the
// laid-out copyright's height (default: the fixed row).
function slideBox(W, H, title, copyright, pad = [SLIDE.padX, SLIDE.padY], copyH = null) {
  const [padX, padY] = pad;
  const copyRow = copyH === null ? SLIDE.copyH * H : copyH;
  return [W - 2 * padX * W, H - 2 * padY * H - (title ? SLIDE.titleH * H : 0) - (copyright ? copyRow : 0)];
}

// How many lines fit above bottom (the text never runs into the copyright).
// Same as _visible_lines() in the display agent.
function visibleSlideLines(count, top, px, bottom) {
  return bottom - top >= px ? Math.max(0, Math.min(count, Math.floor((bottom - top - px) / (px * SLIDE.line)) + 1)) : 0;
}

function songSlideFont(px, settings, bold = false) {
  return `${bold ? "700 " : ""}${px}px "${settings.font}", Verdana, sans-serif`;
}

// slide: {text, title, copyright, subtitle, align, blank, draw, screen, pad} from songSlide();
// draw: {px, lines, overflow, preview, top} as laid out for a screen [W, H]. Without
// it (not laid out yet) the text is shown plainly at the set size.
function renderSlide(box, slide, settings) {
  const W = box.clientWidth, H = box.clientHeight;
  box.replaceChildren();
  box.style.background = settings.background_color;
  box.style.color = settings.text_color;
  // A verse too long for its slide even at the smallest size: cut ("zu lang").
  box.classList.toggle("slide-overflow", !!(slide.draw && slide.draw.overflow && !slide.blank));
  if (!W || !H || slide.blank) return;
  const align = slide.align || settings.text_align || "center";
  // The screen the layout was made for, scaled into the box and centred in it.
  const [SW, SH] = slide.screen || [1920, 1080];
  const k = Math.min(W / SW, H / SH);
  const ox = (W - SW * k) / 2, oy = (H - SH * k) / 2;
  const pad = slide.pad || [SLIDE.padX, SLIDE.padY];
  const padX = pad[0] * SW, padY = pad[1] * SH;
  const titleH = slide.title ? SLIDE.titleH * SH : 0;
  // The copyright as laid out (always on the screen), else the old fixed row.
  const copy = slide.copyright && slide.draw && slide.draw.copy ? slide.draw.copy : null;
  const copyH = !slide.copyright ? 0 : copy ? (COPY.gap + copy.lines.length * SLIDE.line) * copy.px : SLIDE.copyH * SH;
  const [, boxH] = slideBox(SW, SH, !!slide.title, !!slide.copyright, pad, copyH);
  const place = (el, top, px, color, bold = false) => {
    el.style.top = `${oy + top * k}px`;
    el.style.font = songSlideFont(px * k, settings, bold);
    el.style.textAlign = align;
    el.style.left = `${ox + padX * k}px`;
    el.style.right = `${ox + padX * k}px`;
    el.style.padding = "0";   // the margins are in left/right (title and copyright too)
    if (color) el.style.color = color;
    box.appendChild(el);
  };
  const line = (text, cls) => {
    const el = document.createElement("div");
    el.className = cls;
    el.textContent = text;
    return el;
  };
  if (slide.draw) {
    const { px, lines, preview } = slide.draw;
    const under = subtitleHeight(px, !!slide.subtitle);
    // Where the service starts the slide ("top": lyrics at the top of the box, the
    // title slide centred); without it (an agent from before) centred in the box.
    // Text taller than the box starts at its top and is cut.
    const top = typeof slide.draw.top === "number" ? slide.draw.top
      : padY + titleH + Math.max(0, (boxH - lines.length * px * SLIDE.line - under) / 2);
    const shown = visibleSlideLines(lines.length, top, px, padY + titleH + boxH - under);
    lines.slice(0, shown).forEach((text, i) => place(line(text, "slide-line"), top + i * px * SLIDE.line, px));
    if (slide.subtitle) {
      place(line(slide.subtitle, "slide-line slide-sub"), top + shown * px * SLIDE.line + SUBTITLE.gap * px,
        SUBTITLE.scale * px, mixColor(settings.text_color, settings.background_color, SUBTITLE.mix));
    }
    if (preview && preview.lines.length) {
      const grey = mixColor(settings.text_color, settings.background_color, PREVIEW.mix);
      const previewTop = padY + titleH + boxH - preview.lines.length * preview.px * SLIDE.line;
      preview.lines.forEach((text, i) =>
        place(line(text, "slide-line slide-next"), previewTop + i * preview.px * SLIDE.line, preview.px, grey));
    }
  } else if (slide.text) {
    const el = line(slide.text, "slide-line slide-plain");
    place(el, padY + titleH, settings.font_size * SH / 1080);
  }
  if (slide.title) place(line(slide.title, "slide-title"), padY + titleH / 2, 0.05 * SH, null, true);
  if (copy) {
    const copyTop = SH - padY - copy.lines.length * copy.px * SLIDE.line;
    copy.lines.forEach((text, i) => place(line(text, "slide-line slide-copyline"), copyTop + i * copy.px * SLIDE.line, copy.px));
  } else if (slide.copyright) place(line(slide.copyright, "slide-copy"), SH - padY - copyH / 2, 0.026 * SH);
}

// The slides as shown: from the service ("shown": with "Titelfolie" a title
// slide first, then one per verse or refrain), else (a song not laid
// out yet) the song's own. Slide numbers (live, show, thumbnails, the dock)
// count these. Same as SongService.slides().
function songDisplaySlides(song, settings) {
  if (Array.isArray(song.shown)) return song.shown;
  return settings.title_slide !== false
    ? [{ key: "Titel", text: song.title, title_slide: true }, ...song.slides] : song.slides;
}

// What the display PC shows for slide i: the title slide (title centred,
// copyright below), else the lyrics with title and copyright on the first
// slide (only without a title slide); with the service's layout of it (draw).
function songSlide(song, index, settings) {
  const slides = songDisplaySlides(song, settings);
  const slide = slides[index];
  if (!slide) return { blank: true };
  const layout = song.layout;
  const drawn = layout && Array.isArray(layout.slides) && layout.slides.length === slides.length
    ? { draw: layout.slides[index], screen: [layout.width, layout.height], ...(layout.pad ? { pad: layout.pad } : {}) } : {};
  if (slide.title_slide) {
    // The song's number under the title: as the service sends it, else (not laid out yet) as the program shows it.
    const subtitle = "subtitle" in slide || Array.isArray(song.shown) ? slide.subtitle || "" : songNumberText(song);
    return { text: slide.text, title: "", copyright: settings.show_copyright ? song.copyright : "", subtitle, align: "center", ...drawn };
  }
  const first = "title_row" in slide ? null : index === 0;
  return {
    text: slide.text,
    title: (first === null ? slide.title_row : settings.show_title && first) ? song.title : "",
    copyright: (first === null ? slide.copyright_row : settings.show_copyright && first) ? song.copyright : "",
    ...drawn,
  };
}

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

function renderSongLive() {
  renderSongDock();   // js/song-dock.js: the same keys at the running program row
  updateProgramCue();   // program.js: in the running row's song, Weiter says "Nächste Folie" / "Schwarz"
  renderSongScreens();   // js/song-screens.js: where the lyrics go, which screen failed
  if (typeof renderProgramLive === "function") renderProgramLive();   // js/program-live.js: "Noch sichtbar"
  const wrap = $("song-live");
  const song = SONG_LIVE.song;
  wrap.classList.toggle("idle", !song);
  $("song-live-title").textContent = song ? songLabel(song)
    : SONG_LIVE.blank ? "Bildschirm schwarz" : "Kein Lied auf dem Bildschirm";
  $("song-live-pos").textContent = song
    ? (SONG_LIVE.blank ? "Schwarz" : `${SONG_LIVE.slide + 1} / ${songDisplaySlides(song, SONG_SETTINGS || {}).length}`) : "";
  for (const id of ["song-prev-btn", "song-next-btn", "song-blank-btn", "song-hide-btn"]) $(id).disabled = !song || SONG_BUSY;
  $("song-blank-btn").classList.toggle("on", !!SONG_LIVE.blank);
  if (!song || !SONG_SETTINGS) return;
  const preview = $("song-preview");
  preview.classList.toggle("blank", !!SONG_LIVE.blank);
  renderSlide(preview, SONG_LIVE.blank ? { blank: true } : songSlide(song, SONG_LIVE.slide, SONG_SETTINGS), SONG_SETTINGS);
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
  if (result.ok && result.data && !SONG_BUSY && steps === SONG_LIVE_STEPS) {
    const data = result.data;
    if (data.song_unchanged && data.song_id === SONG_LIVE.song_id) data.song = SONG_LIVE.song;
    if (data.song_unchanged && !data.song) return;   // changed meanwhile: next poll fetches it
    SONG_LIVE = data;
    SONG_LIVE_FULL = false;
    renderSongLive();
  }
}

async function songAction(path, body) {
  if (SONG_BUSY) return;
  SONG_BUSY = true;
  renderSongLive();
  try {
    const result = await api("POST", path, body);
    if (!result.ok || result.data.ok === false) {
      const screens = songScreensFailedText(result.data.screens);
      toast(`Lied: ${screens || result.data.reason || "HTTP " + result.status}`, false);
    } else {
      SONG_LIVE = result.data;
      SONG_LIVE_STEPS++;
      noteSongScreensFailed(result.data);   // shown on the others, not on these
    }
  } finally {
    SONG_BUSY = false;
    renderSongLive();
  }
}

function songNext() { if (SONG_LIVE.song) songAction("/songs/next"); }
function songPrev() { if (SONG_LIVE.song) songAction("/songs/prev"); }
function songBlankToggle() {
  if (!SONG_LIVE.song) {
    // No song: black screen on the display PC, and off again.
    songAction(SONG_LIVE.blank ? "/songs/hide" : "/songs/blank");
    return;
  }
  if (SONG_LIVE.blank) songAction("/songs/show", { song_id: SONG_LIVE.song_id, slide: SONG_LIVE.slide, ...songLiveRev() });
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
new ResizeObserver(() => { if (SONG_LIVE.song && SONG_SETTINGS) renderSongLive(); }).observe($("song-preview"));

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
