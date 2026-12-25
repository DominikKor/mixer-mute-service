// Mixer Mute Service UI (program-live.js): what the live flow shows around the Programm.
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.
//
// - "Noch sichtbar" (#program-leftover, under the cue bar): a song or Bible
//   text still on the screens that does not belong to the running row (a
//   jump with PLAY away from a song row, a passage shown by hand), with the
//   one key that takes it off (Schwarz / Ausblenden). Nothing else changes:
//   the strip only says it and offers the key.
// - Bible dock (td.bible-dock, the running row's last line): a row with
//   Bibelverse gets its passages at hand in the program column. Not shown:
//   "Einblenden" (all of the row's passages, as the row start chose them:
//   Weiter then pages through all of them) and, with two or more, a key per
//   passage. Shown from this row: its pages (tap = that page) and
//   "Ausblenden". The same calls as the Bibel section (js/bible.js).
// - Skipped rows: rows above the running one that did not run today say
//   "Übersprungen" (a jump with PLAY), so a row left out by mistake is seen.
// - Second devices: GET /program/status every PROGRAM_QUICK_MS; when the run
//   moved (another device pressed Weiter), the whole list is read at once
//   instead of at the next 5 s poll.
// - "?" (and Programm → ⋮ → Tasten): the presenter keys in a small dialog.
//
// Hooks: renderProgramItems() (program.js), renderSongLive() (songs.js) and
// renderBible() (bible.js) call renderProgramLive(); main.js calls
// startProgramQuickStatus().

const PROGRAM_QUICK_MS = 1500;
const PROGRAM_LIVE_GUARD_MS = 600;   // a key that just appeared takes no taps (the song dock's rule)

// ---- pure: what to show (tests run these in quickjs) --------------------------------

// "Johannes 3,16–17" and "Johannes 3,16-17" are the same passage.
function bibleRefKey(reference) {
  return String(reference || "").replace(/[‐-―]/g, "-").replace(/\s+/g, " ").trim().toLocaleLowerCase("de");
}

function programRowReferences(item) {
  if (!item || !item.bible) return [];
  return item.bible.replace(/\r/g, "").split("\n").flatMap(line => line.split(";"))
    .map(reference => reference.trim()).filter(Boolean);
}

// What is on the screens but not part of the running row.
// state: {currentId, rowSong, song: {song_id, blank, title, slide, slide_count} | null,
//         bible: {on_air, row, label, any_on} | null}
// -> [{kind: "song" | "bible", text, sub}]
function programLeftover(state) {
  const out = [];
  const song = state.song;
  if (song && song.song_id && !song.blank && song.song_id !== state.rowSong) {
    out.push({ kind: "song", text: song.title || song.song_id.replace(/\.(foil|pptx)$/i, ""),
      sub: song.slide_count ? `Folie ${song.slide + 1}/${song.slide_count}` : "" });
  }
  const bible = state.bible;
  if (bible && bible.on_air && bible.any_on !== false && bible.label && bible.row !== (state.currentId || null)) {
    out.push({ kind: "bible", text: bible.label, sub: bible.pages > 1 ? `Seite ${bible.page + 1}/${bible.pages}` : "" });
  }
  return out;
}

// The running row's Bible dock: null (no passages) or
// {mode: "ready" | "live", references: [{reference, current}], pages: [{label, current}], page, page_count}.
// "live": a passage of this row is on air (its pages and Ausblenden), else
// "ready" (Einblenden and the passage keys).
function programBibleDock(item, bible) {
  const references = programRowReferences(item);
  if (!references.length) return null;
  const live = !!(bible && bible.on_air && bible.any_on !== false && bible.row === item.id && bible.pages > 0);
  const shown = live ? bibleRefKey(bible.value) : "";
  const result = {
    mode: live ? "live" : "ready",
    references: references.map(reference => ({ reference, current: live && bibleRefKey(reference) === shown })),
    pages: [], page: 0, page_count: 0,
  };
  if (live) {
    result.page = bible.page;
    result.page_count = bible.pages;
    result.pages = (bible.labels || []).map((label, index) => ({ label, current: index === bible.page }));
  }
  return result;
}

// Rows above the running one that did not run today (and are not hidden).
function programSkippedIds(items, currentId, playedTodayFn) {
  const index = items.findIndex(item => item.id === currentId);
  if (index < 0) return new Set();
  return new Set(items.slice(0, index).filter(item => !item.hidden && !playedTodayFn(item)).map(item => item.id));
}

// Did the run move (another device, Companion)? Then the list is read anew.
function programStatusSig(status) {
  if (!status) return "";
  return JSON.stringify([status.current_id || null, status.next_id || null, status.back_id || null,
    !!status.next_chosen, status.started || 0, (status.running || []).map(run => run.start)]);
}

// ---- drawing --------------------------------------------------------------------

function programLiveBibleState() {
  const live = typeof BIBLE !== "undefined" ? BIBLE.live : null;
  if (!live) return null;
  const off = new Set(live.off || []);
  const anyOn = (live.targets || []).length ? (live.targets || []).some(t => !off.has(t.key)) : true;
  return { on_air: !!(live.on_air && live.current), row: live.row || null, value: live.value || "",
    label: live.current ? live.current.label || live.value : "", page: live.page || 0, pages: live.pages || 0,
    labels: live.labels || [], any_on: anyOn };
}

function programLiveCurrent() {
  return PROGRAM_STATUS.current_id ? PROGRAM_ITEMS.find(item => item.id === PROGRAM_STATUS.current_id) || null : null;
}

// Keys that just appeared take no taps for a moment (a second tap of a
// quick double tap belongs to what was there before).
function programLiveArm(element) {
  element.dataset.armedAt = String(performance.now());
  element.classList.add("arming");
  clearTimeout(element._armTimer);
  element._armTimer = setTimeout(() => element.classList.remove("arming"), PROGRAM_LIVE_GUARD_MS);
}

function programLiveArmed(element) {
  const box = element.closest("[data-armed-at]");
  return !box || performance.now() - Number(box.dataset.armedAt) >= PROGRAM_LIVE_GUARD_MS;
}

function renderProgramLeftover() {
  const box = $("program-leftover");
  if (!box) return;
  const current = programLiveCurrent();
  const songCount = SONG_LIVE.song && typeof songDisplaySlides === "function" && SONG_SETTINGS
    ? songDisplaySlides(SONG_LIVE.song, SONG_SETTINGS).length : 0;
  const leftover = programLeftover({
    currentId: current ? current.id : null,
    rowSong: current ? current.song || null : null,
    song: SONG_LIVE.song_id ? { song_id: SONG_LIVE.song_id, blank: !!SONG_LIVE.blank,
      title: SONG_LIVE.song ? songLabel(SONG_LIVE.song) : "", slide: SONG_LIVE.slide || 0, slide_count: songCount } : null,
    bible: programLiveBibleState(),
  });
  const sig = JSON.stringify(leftover.map(entry => [entry.kind, entry.text]));
  const subs = leftover.map(entry => entry.sub);
  if (box.dataset.sig !== sig) {
    box.dataset.sig = sig;
    box.replaceChildren(...leftover.map(entry => {
      const line = document.createElement("div");
      line.className = `program-leftover-line ${entry.kind}`;
      const text = document.createElement("span");
      text.className = "program-leftover-text";
      text.append(
        Object.assign(document.createElement("b"), { textContent: "Noch sichtbar" }),
        Object.assign(document.createElement("span"), { className: "program-leftover-what",
          textContent: `${entry.kind === "song" ? "Lied" : "Bibeltext"} „${entry.text}“` }),
        Object.assign(document.createElement("span"), { className: "program-leftover-sub" }));
      const key = document.createElement("button");
      key.type = "button";
      key.className = "program-leftover-key";
      key.dataset.leftover = entry.kind;
      key.textContent = entry.kind === "song" ? "Schwarz" : "Ausblenden";
      key.title = entry.kind === "song"
        ? "Die Bildschirme schwarz (das Lied bleibt gewählt) – gehört nicht zum laufenden Programmpunkt"
        : "Den Bibeltext auf allen Ausgaben ausblenden – gehört nicht zum laufenden Programmpunkt";
      line.append(text, key);
      return line;
    }));
    box.hidden = !leftover.length;
    programLiveArm(box);
    if (typeof sizeProgramList === "function") sizeProgramList();
  }
  box.querySelectorAll(".program-leftover-sub").forEach((el, index) => { put(el, "textContent", subs[index] || ""); });
}

function renderBibleDock() {
  const tbody = $("program-items");
  if (!tbody) return;
  const current = programLiveCurrent();
  const row = current ? tbody.querySelector(`tr[data-program-id="${CSS.escape(current.id)}"]`) : null;
  const dock = row && !row.classList.contains("program-open") ? programBibleDock(current, programLiveBibleState()) : null;
  const cell = tbody.querySelector("td.bible-dock");
  if (!dock) { if (cell) cell.remove(); return; }
  if (cell && cell.parentElement !== row) cell.remove();
  let td = row.querySelector("td.bible-dock");
  const fresh = !td;
  if (fresh) {
    td = document.createElement("td");
    td.className = "bible-dock";
    td.innerHTML = `<div class="bible-dock-line" role="group" aria-label="Bibeltext des laufenden Programmpunkts">`
      + `<span class="bible-dock-head"><span class="bible-dock-kind">Bibeltext</span><span class="bible-dock-state"></span></span>`
      + `<div class="bible-dock-keys"></div></div>`;
    row.appendChild(td);
  }
  const sig = JSON.stringify(dock);
  if (td.dataset.sig === sig) return;
  const modeChanged = td.dataset.mode !== dock.mode;
  td.dataset.sig = sig;
  td.dataset.mode = dock.mode;
  td.classList.toggle("live", dock.mode === "live");
  td.querySelector(".bible-dock-state").textContent = dock.mode === "live"
    ? `Auf Sendung${dock.page_count > 1 ? ` · Seite ${dock.page + 1}/${dock.page_count}` : ""}`
    : "Bereit – noch nicht eingeblendet";
  const key = (cls, text, data, title, current = false) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `bible-dock-key ${cls}` + (current ? " current" : "");
    Object.assign(button.dataset, data);
    button.textContent = text;
    button.title = title;
    if (current) button.setAttribute("aria-current", "true");
    return button;
  };
  const keys = [];
  if (dock.mode === "live") {
    if (dock.pages.length > 1) {
      dock.pages.forEach((page, index) => keys.push(key("bd-page", page.label, { bibleDock: "page", page: String(index) },
        `Seite ${index + 1}: ${page.label}`, page.current)));
    } else {
      keys.push(Object.assign(document.createElement("span"), { className: "bible-dock-ref on-air",
        textContent: (dock.pages[0] && dock.pages[0].label) || "" }));
    }
    // One passage of several on air: the others are a tap away (Weiter
    // pages only through the one shown, then hides).
    if (dock.references.some(ref => ref.current)) {
      dock.references.filter(ref => !ref.current).forEach(ref => keys.push(key("bd-ref", ref.reference,
        { bibleDock: "ref", ref: ref.reference }, `Stattdessen ${ref.reference} zeigen`)));
    }
    keys.push(key("bd-hide", "Ausblenden", { bibleDock: "hide" }, "Bibeltext auf allen Ausgaben ausblenden"));
  } else {
    keys.push(key("bd-show", "Einblenden", { bibleDock: "show" },
      dock.references.length > 1 ? `Alle Stellen des Punkts zeigen (${dock.references.map(r => r.reference).join(" · ")}); Weiter blättert durch alle`
        : `${dock.references[0].reference} jetzt zeigen`));
    if (dock.references.length > 1) {
      dock.references.forEach(ref => keys.push(key("bd-ref", ref.reference, { bibleDock: "ref", ref: ref.reference },
        `Nur ${ref.reference} jetzt zeigen`)));
    } else {
      keys.unshift(Object.assign(document.createElement("span"), { className: "bible-dock-ref", textContent: dock.references[0].reference }));
    }
  }
  td.querySelector(".bible-dock-keys").replaceChildren(...keys);
  if (fresh || modeChanged) programLiveArm(td);
  if (fresh && typeof mediaDockReveal === "function") mediaDockReveal(row, td);
}

// Skipped rows: the class and the label (css: program-live.css).
function renderProgramSkipped() {
  const skipped = programSkippedIds(PROGRAM_ITEMS, PROGRAM_STATUS.current_id, playedToday);
  for (const row of $("program-items").querySelectorAll("tr[data-program-id]")) {
    row.classList.toggle("program-skipped", skipped.has(row.dataset.programId));
  }
}

function renderProgramLive() {
  if (!$("program-items")) return;
  renderProgramLeftover();
  renderBibleDock();
  renderProgramSkipped();
}

// ---- keys ---------------------------------------------------------------------------

function initProgramLive() {
  $("program-leftover").addEventListener("click", event => {
    const key = event.target.closest("[data-leftover]");
    if (!key || key.disabled || !programLiveArmed(key)) return;
    if (key.dataset.leftover === "song") songAction("/songs/blank");
    else if (typeof hideBible === "function") hideBible();
  });
  $("program-items").addEventListener("click", event => {
    const key = event.target.closest("[data-bible-dock]");
    if (!key || !programLiveArmed(key)) return;
    event.stopPropagation();
    const current = programLiveCurrent();
    if (!current) return;
    const action = key.dataset.bibleDock;
    if (action === "show") showBible(current.bible, current.id);
    else if (action === "ref") showBible(key.dataset.ref, current.id);
    else if (action === "page") turnBiblePage({ index: Number(key.dataset.page) });
    else if (action === "hide") hideBible();
  });
  $("program-keys-dialog").addEventListener("click", event => {
    if (event.target === event.currentTarget || event.target.closest("[data-keys-close]")) $("program-keys-dialog").close();
  });
}

function openProgramKeys() {
  const dialog = $("program-keys-dialog");
  if (!dialog.open) dialog.showModal();
}

// ---- second devices: the run moved elsewhere -----------------------------------------

async function refreshProgramStatusQuick() {
  if (PROGRAM_BUSY.size || PROGRAM_STOPPING) return;   // this page is pressing: its answer brings the news
  if (!STAGE.on && !$("program-items").closest(".panel").classList.contains("open")) return;
  const result = await api("GET", "/program/status");
  if (!result.ok || !result.data || PROGRAM_BUSY.size) return;
  const sig = programStatusSig(result.data);
  const known = programStatusSig(PROGRAM_STATUS);
  if (sig !== known) await refreshProgramState();
}

function startProgramQuickStatus() {
  initProgramLive();
  poll(refreshProgramStatusQuick, PROGRAM_QUICK_MS);
}
