// Mixer Mute Service UI (layout.js): the two columns, the jump bar and "Anordnen".
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.

// ---- Two columns ---------------------------------------------------------------
// Left (#col-program): only the Programm, always open; its rows scroll in
// their own box (program-follow.js). Right (#col-sections): every other
// section, one under the other, scrolling on its own (#sections-scroll),
// with the jump bar (#section-jump) above it. The page itself never scrolls
// (app.css). Narrow windows (iPad upright) put the two areas one above the
// other; each still scrolls on its own.
//
// Jump bar: one key per section of the right column, in its order; a tap
// opens the section if it is folded and scrolls the column to it. The key of
// the section in view is lit (scroll-spy).
//
// "Anordnen" (per device): ▲ ▼ in every section head of the right column
// move it up or down; "Standard" puts back the built-in order. The order is
// also the stage rail's (Programm first).

const SECTION_ICONS = {
  desktop: '<rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M9 20h6M12 16v4"/>',
  cameras: '<rect x="2.5" y="7" width="13" height="10" rx="2"/><path d="M15.5 11l6-3v8l-6-3z"/>',
  channels: '<path d="M6 4v16M12 4v16M18 4v16"/><rect x="4" y="13" width="4" height="3.5" rx="1"/><rect x="10" y="6.5" width="4" height="3.5" rx="1"/><rect x="16" y="10.5" width="4" height="3.5" rx="1"/>',
  songs: '<path d="M9 18V5l11-2v13"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/>',
  bible: '<path d="M5 5.5A2.5 2.5 0 0 1 7.5 3H19v15H7.5A2.5 2.5 0 0 0 5 20.5z"/><path d="M5 20.5A2.5 2.5 0 0 0 7.5 21H19v-3M12 6.5v6M9.5 9h5"/>',
  lights: '<path d="M9 18h6M10 21h4"/><path d="M12 3a6 6 0 0 0-3.6 10.8c.7.6 1.1 1.3 1.1 2.2h5c0-.9.4-1.6 1.1-2.2A6 6 0 0 0 12 3z"/>',
  groups: '<path d="M3.5 9h4l5-4v14l-5-4h-4z"/><path d="M16 9.5l5 5M21 9.5l-5 5"/>',
  companion: '<rect x="3" y="3" width="7.5" height="7.5" rx="1.5"/><rect x="13.5" y="3" width="7.5" height="7.5" rx="1.5"/><rect x="3" y="13.5" width="7.5" height="7.5" rx="1.5"/><rect x="13.5" y="13.5" width="7.5" height="7.5" rx="1.5"/>',
};
const SECTION_ICON_DEFAULT = '<circle cx="12" cy="12" r="7.5"/>';
const SECTION_FIXED = "program";        // the left column's section: never moved, never folded
const SECTION_SPY_LINE_PX = 96;         // a section is "in view" once its top is above this line
const SECTION_JUMP_GLIDE_MS = 280;      // a jump glides there this fast (the browser's own smooth scroll took 2 s and more over a long column)
const SECTION_JUMP_QUIET_MS = 400;      // a jump's scroll has ended after this long without a scroll step (or at scrollend)
const SECTION_JUMP_MAX_MS = 3000;       // ... or after this long at most
const SECTION_JUMP_LEAVE_PX = 24;       // this far from where the jump ended, its key lets go

let SECTION_DEFAULT_ORDER = [];         // the right column's sections as in index.html
let SECTION_ORDER = [];                 // ... in the user's order
const SECTION_PANELS = {};              // section -> its panel (they move: stage, order)
const SECTION_JUMP = { pinned: null, until: 0, raf: 0, quiet: 0, at: null, glide: 0 };

// The order of the right column from the saved prefs. Earlier versions kept
// a gallery ({order, widths, ...} in sectionArrangement), rows of sections
// (sectionRows) or an order (sectionOrder, also the current format); each
// gives its order, read left to right and top to bottom. The Programm,
// unknown and repeated sections are dropped; sections missing from it come
// last, in the built-in order. Pure.
function sectionOrderFromPrefs(prefs, known) {
  let saved = [];
  if (prefs && prefs.sectionArrangement && Array.isArray(prefs.sectionArrangement.order)) saved = prefs.sectionArrangement.order;
  else if (prefs && Array.isArray(prefs.sectionRows)) saved = prefs.sectionRows.filter(Array.isArray).flat();
  else if (prefs && Array.isArray(prefs.sectionOrder)) saved = prefs.sectionOrder;
  const order = [];
  for (const section of [...saved, ...known]) {
    if (known.includes(section) && section !== SECTION_FIXED && !order.includes(section)) order.push(section);
  }
  return order;
}

// The order after moving `section` one place "up" or "down"; null when it
// is already first / last (or unknown). Pure.
function sectionOrderAfterMove(order, section, dir) {
  const at = order.indexOf(section), to = at + (dir === "up" ? -1 : 1);
  if (at < 0 || to < 0 || to >= order.length) return null;
  const next = [...order];
  next.splice(at, 1);
  next.splice(to, 0, section);
  return next;
}

// The longest common subsequence of two orders, as a set: those sections
// stay where they are in the page when the order changes (moving a section
// reloads the camera videos in it). Pure.
function keptInOrder(a, b) {
  const len = a.map(() => new Array(b.length + 1).fill(0));
  len.push(new Array(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      len[i][j] = a[i] === b[j] ? len[i + 1][j + 1] + 1 : Math.max(len[i + 1][j], len[i][j + 1]);
    }
  }
  const keep = new Set();
  for (let i = 0, j = 0; i < a.length && j < b.length;) {
    if (a[i] === b[j]) { keep.add(a[i]); i++; j++; } else if (len[i + 1][j] >= len[i][j + 1]) i++; else j++;
  }
  return keep;
}

// Scroll-spy: the section in view. `spans`: [{section, top, bottom}] in the
// column's content, in order; the last one whose top has passed the line
// near the column's top. At the very end of the column (sections too short
// to reach the line) the last one in sight. `pinned` (the section just
// jumped to) wins while any of it is in sight. Pure.
function sectionInView(spans, scrollTop, viewHeight, scrollHeight, pinned = null, line = SECTION_SPY_LINE_PX) {
  if (!spans.length) return null;
  const visible = s => s.bottom > scrollTop + 1 && s.top < scrollTop + viewHeight - 1;
  const pin = pinned && spans.find(s => s.section === pinned);
  if (pin && visible(pin)) return pinned;
  let active = spans[0].section;
  for (const s of spans) if (s.top <= scrollTop + Math.min(line, viewHeight / 3)) active = s.section;
  if (scrollTop + viewHeight >= scrollHeight - 2) {
    const shown = spans.filter(visible);
    const after = shown.filter(s => spans.indexOf(s) > spans.findIndex(t => t.section === active));
    if (after.length && after.every(s => s.top >= scrollTop)) active = after[after.length - 1].section;
  }
  return active;
}

function sectionName(panel) {
  const title = panel.querySelector(".section-toggle, .section-title");
  return title ? title.textContent.trim() : panel.dataset.section;
}

// All sections, Programm first, then the right column in its order.
function sectionPanelsInOrder() {
  return [SECTION_FIXED, ...SECTION_ORDER].map(section => SECTION_PANELS[section]).filter(Boolean);
}

function sectionPanel(section) {
  return SECTION_PANELS[section] || null;
}

// Where a section lives outside the stage.
function sectionHome(panel) {
  return panel.dataset.section === SECTION_FIXED ? $("col-program") : $("sections-scroll");
}

function sectionScroller() {
  return $("sections-scroll");
}

function initSectionOrder() {
  for (const panel of document.querySelectorAll(".panel[data-section]")) SECTION_PANELS[panel.dataset.section] = panel;
  SECTION_DEFAULT_ORDER = [...$("sections-scroll").querySelectorAll(":scope > .panel[data-section]")]
    .map(panel => panel.dataset.section);
  const prefs = loadUiPrefs();
  SECTION_ORDER = sectionOrderFromPrefs(prefs, SECTION_DEFAULT_ORDER);
  // An arrangement of an earlier version is taken over once, in the new format.
  if (prefs.sectionArrangement || prefs.sectionRows || prefs.sectionPlaces) saveSectionOrder();
  for (const section of SECTION_DEFAULT_ORDER) {
    const panel = SECTION_PANELS[section], label = sectionName(panel);
    const box = document.createElement("span");
    box.className = "section-move";
    for (const [dir, text, title] of [["up", "▲", "nach oben"], ["down", "▼", "nach unten"]]) {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.sectionMove = dir;
      button.textContent = text;
      button.title = `${label} ${title}`;
      button.setAttribute("aria-label", button.title);
      button.addEventListener("click", () => moveSection(section, dir, button));
      box.appendChild(button);
    }
    panel.querySelector(".panel-head").appendChild(box);
    // Folding a section changes its jump key's look.
    const toggle = panel.querySelector(".section-toggle");
    if (toggle) toggle.addEventListener("click", () => requestAnimationFrame(syncSectionJump));
  }
  renderSectionJump();
  applySectionOrder();
  const toggle = $("arrange-toggle");
  toggle.addEventListener("change", () => {
    document.body.classList.toggle("arranging", toggle.checked);
    $("arrange-reset-btn").hidden = !toggle.checked;
    $("arrange-hint").hidden = !toggle.checked;
  });
  $("arrange-reset-btn").addEventListener("click", resetSectionOrder);
  initSectionSpy();
}

// "Standard": the built-in order again (index.html).
function resetSectionOrder() {
  const before = SECTION_ORDER;
  SECTION_ORDER = [...SECTION_DEFAULT_ORDER];
  saveSectionOrder();
  applySectionOrder(before);
}

function saveSectionOrder() {
  const p = loadUiPrefs();
  p.sectionOrder = SECTION_ORDER;
  delete p.sectionArrangement;   // earlier formats (see sectionOrderFromPrefs)
  delete p.sectionPlaces;
  delete p.sectionRows;
  saveUiPrefs(p);
}

// Put the sections in their order: in the right column, or (stage) their
// miniatures in the rail. With `before` (the order until now) only the
// sections that are out of order move.
function applySectionOrder(before = null) {
  const order = SECTION_ORDER;
  if (STAGE.order.length) STAGE.order = sectionPanelsInOrder();
  const keep = before ? keptInOrder(before, order) : new Set();
  const column = $("sections-scroll");
  for (let i = order.length - 1; i >= 0; i--) {
    const section = order[i], next = order[i + 1];
    if (keep.has(section)) continue;
    if (STAGE.on) stagePlace($("stage-rail-list"), STAGE.thumbs[section], next ? STAGE.thumbs[next] : null);
    else stagePlace(column, SECTION_PANELS[section], next ? SECTION_PANELS[next] : null);
  }
  renderSectionJump();
  syncSectionKeys();
  if (STAGE.on) scheduleStageLayout();
}

function moveSection(section, dir, button) {
  const order = sectionOrderAfterMove(SECTION_ORDER, section, dir);
  if (!order) return;
  const before = SECTION_ORDER;
  SECTION_ORDER = order;
  saveSectionOrder();
  applySectionOrder(before);
  if (!STAGE.on) revealSection(section, false, "nearest");
  if (button && !button.disabled) button.focus({ preventScroll: true });
}

// The ▲ ▼ keys and the jump bar follow the order and the view.
function syncSectionKeys() {
  syncSectionMoveButtons();
  syncSectionJump();
}

function syncSectionMoveButtons() {
  SECTION_ORDER.forEach((section, i) => {
    const panel = SECTION_PANELS[section];
    if (!panel) return;
    for (const button of panel.querySelectorAll("[data-section-move]")) {
      button.disabled = button.dataset.sectionMove === "up" ? i === 0 : i === SECTION_ORDER.length - 1;
    }
  });
}

// ---- Jump bar and scroll-spy ----
function renderSectionJump() {
  const bar = $("section-jump");
  if (!bar) return;
  const wanted = SECTION_ORDER.join();
  if (bar.dataset.order !== wanted) {
    bar.dataset.order = wanted;
    bar.innerHTML = SECTION_ORDER.map(section => {
      const name = sectionName(SECTION_PANELS[section]);
      return `<button type="button" class="jump-key" data-jump="${escapeAttr(section)}" title="Zu „${escapeAttr(name)}“">`
        + `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">`
        + `${SECTION_ICONS[section] || SECTION_ICON_DEFAULT}</svg><span class="jump-label">${escapeHtml(name)}</span></button>`;
    }).join("");
  }
  syncSectionJump();
}

function jumpToSection(section) {
  const panel = SECTION_PANELS[section];
  if (!panel || STAGE.on) return;
  if (!panel.classList.contains("open")) {
    setSectionOpen(panel, true);
    const p = loadUiPrefs();
    p.closed = { ...(p.closed || {}), [section]: false };
    saveUiPrefs(p);
  }
  SECTION_JUMP.pinned = section;
  SECTION_JUMP.at = null;
  // While the column glides there, its key stays lit (not the sections it
  // passes); the spy takes over once the scroll has ended.
  SECTION_JUMP.until = performance.now() + SECTION_JUMP_MAX_MS;
  markSectionJump(section);
  revealSection(section, true);
  sectionJumpQuiet();
}

// The jump's scroll has ended: the spy takes over again.
function sectionJumpEnd() {
  if (!SECTION_JUMP.until) return;
  clearTimeout(SECTION_JUMP.quiet);
  SECTION_JUMP.until = 0;
  syncSectionJump();
}

// The jump's scroll ends when no scroll step came for SECTION_JUMP_QUIET_MS.
function sectionJumpQuiet() {
  clearTimeout(SECTION_JUMP.quiet);
  SECTION_JUMP.quiet = setTimeout(() => { SECTION_JUMP.until = 0; syncSectionJump(); }, SECTION_JUMP_QUIET_MS);
}

// Scroll the right column so the section's head is at its top ("start"),
// or only as far as needed to see it ("nearest").
function revealSection(section, smooth = true, block = "start") {
  const box = sectionScroller(), panel = SECTION_PANELS[section];
  if (!box || !panel || !box.contains(panel)) return;
  const b = box.getBoundingClientRect(), r = panel.getBoundingClientRect();
  const top = r.top - b.top + box.scrollTop;
  let want = top - 4;
  if (block === "nearest") {
    if (r.top >= b.top && r.bottom <= b.bottom) return;
    if (r.top > b.top && r.height < b.height) want = top + r.height - box.clientHeight + 4;
  }
  want = Math.max(0, Math.min(Math.round(want), box.scrollHeight - box.clientHeight));
  const reduce = typeof stageReducedMotion === "function" && stageReducedMotion();
  stopSectionGlide();
  if (smooth && !reduce) glideSections(box, want);
  else box.scrollTo({ top: want, behavior: "auto" });
}

// A short glide of our own (ease-out, SECTION_JUMP_GLIDE_MS) instead of the
// browser's smooth scroll, whose speed is the browser's: over a long column
// it took more than 2 s. At its end the jump ends (the key stays lit for
// the section it went to); a scroll by hand stops it (initSectionSpy).
function glideSections(box, top) {
  const from = box.scrollTop, distance = top - from;
  if (Math.abs(distance) < 1) { sectionJumpEnd(); return; }
  let start = null;
  const step = now => {
    if (start === null) start = now;
    const t = Math.min(1, (now - start) / SECTION_JUMP_GLIDE_MS);
    box.scrollTop = from + distance * (1 - (1 - t) ** 3);
    if (t < 1) { SECTION_JUMP.glide = requestAnimationFrame(step); return; }
    SECTION_JUMP.glide = 0;
    sectionJumpEnd();
  };
  SECTION_JUMP.glide = requestAnimationFrame(step);
}

function stopSectionGlide() {
  if (SECTION_JUMP.glide) cancelAnimationFrame(SECTION_JUMP.glide);
  SECTION_JUMP.glide = 0;
}

function markSectionJump(active) {
  for (const key of $("section-jump").querySelectorAll("[data-jump]")) {
    const on = key.dataset.jump === active;
    key.classList.toggle("active", on);
    if (on) key.setAttribute("aria-current", "true"); else key.removeAttribute("aria-current");
    const panel = SECTION_PANELS[key.dataset.jump];
    key.classList.toggle("folded", !!panel && !panel.classList.contains("open"));
  }
  // The lit key stays in sight in a bar that scrolls sideways.
  const bar = $("section-jump"), lit = bar.querySelector(".jump-key.active");
  if (lit && bar.scrollWidth > bar.clientWidth + 1) {
    const l = lit.offsetLeft - bar.offsetLeft, r = l + lit.offsetWidth;
    if (l < bar.scrollLeft) bar.scrollLeft = l - 8;
    else if (r > bar.scrollLeft + bar.clientWidth) bar.scrollLeft = r - bar.clientWidth + 8;
  }
}

function syncSectionJump() {
  const box = sectionScroller(), bar = $("section-jump");
  if (!box || !bar || STAGE.on || !box.clientHeight) return;
  if (SECTION_JUMP.pinned && performance.now() < SECTION_JUMP.until) { markSectionJump(SECTION_JUMP.pinned); return; }
  // After the jump its key stays lit only while the column stays there: any
  // scroll away (wheel, finger, keys, dragging the scroll bar) lets it go.
  if (SECTION_JUMP.pinned) {
    if (SECTION_JUMP.at === null) SECTION_JUMP.at = box.scrollTop;
    else if (Math.abs(box.scrollTop - SECTION_JUMP.at) > SECTION_JUMP_LEAVE_PX) SECTION_JUMP.pinned = null;
  }
  const b = box.getBoundingClientRect();
  const spans = SECTION_ORDER.map(section => SECTION_PANELS[section]).filter(p => p && box.contains(p)).map(panel => {
    const r = panel.getBoundingClientRect(), top = r.top - b.top + box.scrollTop;
    return { section: panel.dataset.section, top, bottom: top + r.height };
  });
  markSectionJump(sectionInView(spans, box.scrollTop, box.clientHeight, box.scrollHeight, SECTION_JUMP.pinned));
}

function initSectionSpy() {
  const box = sectionScroller();
  $("section-jump").addEventListener("click", event => {
    const key = event.target.closest("[data-jump]");
    if (key) jumpToSection(key.dataset.jump);
  });
  box.addEventListener("scroll", () => {
    // A delete question anchored in the column does not follow its key.
    if (typeof DELETE_CONFIRM !== "undefined" && DELETE_CONFIRM && box.contains(DELETE_CONFIRM.anchor)) closeDeleteConfirm(false);
    if (SECTION_JUMP.until) sectionJumpQuiet();
    if (SECTION_JUMP.raf) return;
    SECTION_JUMP.raf = requestAnimationFrame(() => { SECTION_JUMP.raf = 0; syncSectionJump(); });
  }, { passive: true });
  // Scrolling by hand ends the pin of the last jump.
  const manual = () => {
    stopSectionGlide();
    SECTION_JUMP.pinned = null; SECTION_JUMP.until = 0; SECTION_JUMP.at = null; clearTimeout(SECTION_JUMP.quiet);
  };
  box.addEventListener("wheel", manual, { passive: true });
  // A press on the column itself, not on a section: its scroll bar.
  box.addEventListener("pointerdown", event => { if (event.target === box) manual(); });
  box.addEventListener("touchmove", manual, { passive: true });
  box.addEventListener("keydown", event => {
    if (["PageUp", "PageDown", "Home", "End", "ArrowUp", "ArrowDown", " "].includes(event.key)) manual();
  });
  // Where the browser says so, the jump's scroll ends at once (not between
  // the steps of our own glide: it ends the jump itself).
  box.addEventListener("scrollend", () => { if (!SECTION_JUMP.glide) sectionJumpEnd(); });
  new ResizeObserver(() => syncSectionJump()).observe(box);
  setTimeout(syncSectionJump, 1000);   // once the first contents are in
}
