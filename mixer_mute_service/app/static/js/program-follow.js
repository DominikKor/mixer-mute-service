// Mixer Mute Service UI (program-follow.js): the Programm list scrolls in its own box.
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.

// ---- The program list's box ---------------------------------------------------
// The section's head and the cue bar (clock, "Als Nächstes", Stopp, Weiter)
// stay put; the rows scroll in their own box (.program-table-wrap), never
// taller than the screen (the window below the header, or the stage), so
// "Weiter" is always in sight and the section never makes the page longer
// than the screen. Finger (with iOS momentum) and mouse wheel scroll it.
//
// Following the run: when another row starts (Weiter, PLAY, the song dock,
// Companion, another device) the list scrolls smoothly so the row before it
// sits at the top (dimmed), the running row below it with its docks (song,
// media, document), then what follows. Not while a row is being edited (its
// fields or a new row are open), a "⋮" menu or a delete question is open,
// or for a few seconds after a scroll by hand; the next start follows again.
// While the list moves under a finger, taps on it are dropped: a second tap
// of a quick double tap must never land on the next row's PLAY.
//
// Hook: renderProgramItems() (program.js) calls followProgramRun().

const PROGRAM_FOLLOW_IDLE_MS = 6000;    // after a scroll by hand, no following for this long
const PROGRAM_FOLLOW_SETTLE_MS = 450;   // then once more, when the docks have slid open (song-dock.css: 260 ms)
const PROGRAM_FOLLOW_GUARD_MS = 400;    // taps on the list are dropped while it moves and this long after
const PROGRAM_LIST_MIN_PX = 220;        // the box is never lower than this (a very low window: the page scrolls)
const PROGRAM_LIST_SPACE_PX = 12;       // room left under the section in the page
const PROGRAM_FOLLOW = { id: undefined, manualAt: -Infinity, guardUntil: 0, settleTimer: 0, pending: false, room: 0 };

function programListBox() {
  return $("program-items").closest(".program-table-wrap");
}

// May the list follow now? {ok, reason}; reason says why not (for the tests
// and for reading the code): "editing", "menu" or "manual".
function programFollowAllowed(state, now, idleMs = PROGRAM_FOLLOW_IDLE_MS) {
  if (state.editing) return { ok: false, reason: "editing" };
  if (state.menu) return { ok: false, reason: "menu" };
  if (now - state.manualAt < idleMs) return { ok: false, reason: "manual" };
  return { ok: true, reason: "" };
}

// Where the box scrolls to (its scrollTop): the previous row's top at the
// top of the box, the running row below it. Rows are {top, bottom} in the
// box's content. Where both do not fit, the running row's end (its docks)
// stays in sight, but its top never goes above the box. Without a previous
// row the running row is at the top. Clamped to what the box can scroll.
function programFollowTop(prev, cur, viewHeight, maxTop) {
  let top = cur.top;
  if (prev) top = Math.min(cur.top, Math.max(prev.top, cur.bottom - viewHeight));
  return Math.max(0, Math.min(Math.round(top), Math.max(0, maxTop)));
}

// The row before the running one that "Weiter" did not skip (hidden rows are).
function programPrevRow(rows, current) {
  for (let i = rows.indexOf(current) - 1; i >= 0; i--) {
    if (!rows[i].classList.contains("program-hidden")) return rows[i];
  }
  return null;
}

// A row's place in the box's content, in layout pixels (the stage may scale
// the section: drawn sizes are divided by that scale).
function programRowSpan(row, box) {
  const b = box.getBoundingClientRect(), r = row.getBoundingClientRect();
  const scale = box.offsetHeight ? b.height / box.offsetHeight : 1;
  const top = (r.top - b.top) / (scale || 1) - box.clientTop + box.scrollTop;
  return { top, bottom: top + row.offsetHeight };
}

function programFollowState() {
  const box = programListBox();
  const active = document.activeElement;
  return {
    editing: !!box.querySelector("tr.program-open, .program-draft-row")
      || !!(active && box.contains(active) && active.matches("input, select, textarea")),
    menu: (typeof OPEN_MENU !== "undefined" && !!OPEN_MENU) || (typeof DELETE_CONFIRM !== "undefined" && !!DELETE_CONFIRM),
    manualAt: PROGRAM_FOLLOW.manualAt,
  };
}

function programFollowScroll(box, smooth) {
  const rows = [...box.querySelectorAll("#program-items > tr[data-program-id]")];
  const current = rows.find(row => row.classList.contains("program-current"));
  if (!current) return;
  const prev = programPrevRow(rows, current);
  const pad = parseFloat(getComputedStyle(box).paddingTop) || 0;
  const span = s => s && { top: s.top - pad, bottom: s.bottom };
  const want = programFollowTop(span(prev && programRowSpan(prev, box)), span(programRowSpan(current, box)),
                                box.clientHeight - pad, Infinity);
  // Near the end the list gets room below its last row, so the running row
  // keeps its place. Only in a list that scrolls anyway (the box is at its
  // height limit: the section does not grow). The room only grows during a
  // run (shrinking would make the list jump) and goes once nothing runs.
  const maxTop = box.scrollHeight - PROGRAM_FOLLOW.room - box.clientHeight;
  if (maxTop > 0 && want > maxTop + PROGRAM_FOLLOW.room) setProgramFollowRoom(box, Math.ceil(want - maxTop));
  const top = Math.min(want, maxTop + PROGRAM_FOLLOW.room);
  if (Math.abs(box.scrollTop - top) < 2) return;
  programListScrollTo(box, top, smooth);
}

// Taps on the list are dropped from now on; each scroll step of the move
// extends that (the scroll listener in initProgramFollow).
function programListScrollTo(box, top, smooth) {
  PROGRAM_FOLLOW.guardUntil = performance.now() + PROGRAM_FOLLOW_GUARD_MS;
  const reduce = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  box.scrollTo({ top, behavior: smooth && !reduce ? "smooth" : "auto" });
}

function setProgramFollowRoom(box, px) {
  PROGRAM_FOLLOW.room = Math.max(0, px);
  box.style.setProperty("--program-follow-room", `${PROGRAM_FOLLOW.room}px`);
}

// The row before the running one is dimmed a little (css: .program-prev).
function markProgramPrev(box) {
  const rows = [...box.querySelectorAll("#program-items > tr[data-program-id]")];
  const current = rows.find(row => row.classList.contains("program-current"));
  const prev = current ? programPrevRow(rows, current) : null;
  rows.forEach(row => row.classList.toggle("program-prev", row === prev));
}

// After every render: dim the previous row; when another row runs, follow.
function followProgramRun() {
  const box = programListBox();
  if (!box) return;
  markProgramPrev(box);
  const id = PROGRAM_STATUS.current_id || null;
  const first = PROGRAM_FOLLOW.id === undefined;
  if (id === PROGRAM_FOLLOW.id && !PROGRAM_FOLLOW.pending) return;
  PROGRAM_FOLLOW.id = id;
  PROGRAM_FOLLOW.pending = false;
  if (!box.clientHeight) { PROGRAM_FOLLOW.pending = true; return; }   // folded: when it opens
  if (!programFollowAllowed(programFollowState(), performance.now()).ok) return;
  if (!id) {
    // Nothing runs (the run was reset): the first row is next, back to the top.
    if (PROGRAM_FOLLOW.room) setProgramFollowRoom(box, 0);
    if (!first && box.scrollTop) programListScrollTo(box, 0, true);
    return;
  }
  programFollowScroll(box, !first);
  clearTimeout(PROGRAM_FOLLOW.settleTimer);
  PROGRAM_FOLLOW.settleTimer = setTimeout(() => {
    if (PROGRAM_FOLLOW.id !== id || !programFollowAllowed(programFollowState(), performance.now()).ok) return;
    programFollowScroll(box, true);
  }, PROGRAM_FOLLOW_SETTLE_MS);
}

// For docks and editors in a row: scroll the box (not the page) just enough
// that el is wholly in sight (its top wins if it is taller than the box).
function programListReveal(el, smooth = true) {
  const box = programListBox();
  if (!box || !box.contains(el) || !box.clientHeight) return;
  const span = programRowSpan(el, box);
  const pad = parseFloat(getComputedStyle(box).paddingTop) || 0;
  let top = box.scrollTop;
  if (span.bottom > top + box.clientHeight - pad) top = span.bottom - box.clientHeight + pad;
  if (span.top - pad < top) top = span.top - pad;
  top = Math.max(0, Math.min(Math.round(top), box.scrollHeight - box.clientHeight));
  if (Math.abs(top - box.scrollTop) >= 2) programListScrollTo(box, top, smooth);
}

// Popovers on <body> anchored at a key in a row (page coordinates): when the
// box scrolls, the song search goes along with its key (and closes once the
// key leaves the box); a delete question closes.
function programListPopovers(box) {
  if (typeof DELETE_CONFIRM !== "undefined" && DELETE_CONFIRM && box.contains(DELETE_CONFIRM.anchor)) closeDeleteConfirm(false);
  const search = typeof SONG_SEARCH !== "undefined" ? SONG_SEARCH : null;
  if (!search || !search.anchor || !box.contains(search.anchor) || search.pop.style.position === "fixed") return;
  const r = search.anchor.getBoundingClientRect(), b = box.getBoundingClientRect();
  if (r.bottom < b.top || r.top > b.bottom) { closeSongSearch(); return; }
  search.pop.style.top = `${r.bottom + 4 + scrollY}px`;
}

// ---- Height: the screen below the header (page) or the stage ------------------
// The box's height limit is the space left for it: the window below the
// sticky header (or the stage's height) minus the section's own head, cue
// bar and padding. Both limits are kept (css picks one by body.stage-on),
// so switching the stage on does not first lay out at the wrong height.
function sizeProgramList() {
  const box = programListBox();
  if (!box) return;
  const panel = box.closest(".panel");
  const header = document.querySelector("header");
  const headerH = header ? header.offsetHeight : 0;
  const outside = panel.offsetHeight - box.offsetHeight;
  if (!box.offsetHeight && !panel.offsetHeight) return;   // folded: keep the last values
  const main = $("stage-main");
  const pageH = window.innerHeight - headerH - PROGRAM_LIST_SPACE_PX;
  // The stage's height (its page padding: app.css body.stage-on .page) while it is not shown.
  const stageH = main && main.clientHeight ? main.clientHeight : window.innerHeight - headerH - 30;
  const set = (name, px) => {
    const value = `${Math.max(PROGRAM_LIST_MIN_PX, Math.floor(px))}px`;
    if (box.style.getPropertyValue(name) !== value) box.style.setProperty(name, value);
  };
  set("--program-list-max", pageH - outside);
  set("--program-list-max-stage", stageH - outside);
  if (PROGRAM_FOLLOW.pending && box.clientHeight) followProgramRun();
}

function initProgramFollow() {
  const box = programListBox();
  const panel = box.closest(".panel");
  const observer = new ResizeObserver(() => sizeProgramList());
  [document.querySelector("header"), panel, panel.querySelector(".program-cue"), $("stage-main")]
    .forEach(el => { if (el) observer.observe(el); });
  window.addEventListener("resize", sizeProgramList);
  // A scroll by hand: wheel, finger, the scroll bar or the keyboard.
  const manual = () => { PROGRAM_FOLLOW.manualAt = performance.now(); };
  box.addEventListener("wheel", manual, { passive: true });
  box.addEventListener("touchmove", manual, { passive: true });
  box.addEventListener("pointerdown", event => { if (event.target === box) manual(); });
  box.addEventListener("keydown", event => {
    if (["PageUp", "PageDown", "Home", "End", "ArrowUp", "ArrowDown"].includes(event.key)
        && !event.target.matches("input, select, textarea")) manual();
  });
  box.addEventListener("scroll", () => {
    // While the list moves (and a moment after), taps on it are dropped.
    if (performance.now() < PROGRAM_FOLLOW.guardUntil) {
      PROGRAM_FOLLOW.guardUntil = Math.max(PROGRAM_FOLLOW.guardUntil, performance.now() + PROGRAM_FOLLOW_GUARD_MS);
    }
    programListPopovers(box);
  }, { passive: true });
  box.addEventListener("click", event => {
    if (performance.now() < PROGRAM_FOLLOW.guardUntil) { event.preventDefault(); event.stopPropagation(); }
  }, true);
  sizeProgramList();
}

document.addEventListener("DOMContentLoaded", initProgramFollow);
