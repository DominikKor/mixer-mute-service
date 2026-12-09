// Mixer Mute Service UI (preflight.js): the Startklar-Check before a service.
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.
//
// The key "Startklar?" in the head of the Programm opens a window that asks
// GET /preflight?area=<id> for every area at once (app/preflight.py) and
// shows each area as its answer comes (that is the progress). The service
// only READS: nothing is sent to the mixer, OBS, the lights, the beamer or a
// display PC, by the check or by this page. A tap on an item closes the
// window and jumps to its section (or scrolls the program to its row).
// Pure functions (tests/test_ui_preflight.py).

// The areas in the order the service has them (app/preflight.py AREAS).
const PREFLIGHT_AREAS = [
  { id: "mixer", title: "Mischpult" },
  { id: "program", title: "Programm" },
  { id: "obs", title: "OBS" },
  { id: "cameras", title: "Kameras" },
  { id: "pcs", title: "Display-PCs" },
  { id: "lights", title: "Licht und Beamer" },
  { id: "service", title: "Dienst" },
];
const PREFLIGHT_TIMEOUT_MS = 8000;  // the service gives up after ~5 s per area itself
const PREFLIGHT_STATUS = {
  ok: { label: "OK", mark: "✓" },
  warn: { label: "Warnung", mark: "!" },
  bad: { label: "Problem", mark: "✕" },
  unchecked: { label: "nicht geprüft", mark: "–" },
};
let PREFLIGHT_RUN = 0;          // the newest run: answers of older runs are dropped
let PREFLIGHT_RESULTS = {};     // area id -> {status, items} of the shown run

// Counts of every status over the areas' items. Pure.
function preflightCounts(areas) {
  const counts = { ok: 0, warn: 0, bad: 0, unchecked: 0 };
  for (const area of areas) for (const item of area.items || []) {
    if (item.status in counts) counts[item.status] += 1;
  }
  return counts;
}

function preflightPlural(n, one, many) { return `${n} ${n === 1 ? one : many}`; }

// The summary line: "Alles startklar" or "3 Warnungen, 1 Problem" (the
// service says it the same way); while areas are still out, how far it is.
// "Alles startklar" only when every area answered (complete). Pure.
function preflightSummaryText(counts, pending = 0, total = PREFLIGHT_AREAS.length, complete = true) {
  if (pending > 0) return `Prüfe… ${total - pending} von ${total} Bereichen fertig`;
  if (!counts.warn && !counts.bad) return complete ? "Alles startklar" : "Nicht alles geprüft";
  const parts = [];
  if (counts.warn) parts.push(preflightPlural(counts.warn, "Warnung", "Warnungen"));
  if (counts.bad) parts.push(preflightPlural(counts.bad, "Problem", "Probleme"));
  return parts.join(", ");
}

// The colour of the whole result: the worst item. Grey by design ("nicht
// geprüft": only by acting) does not count against it; an area that did not
// answer does (amber), so a dead check never shows green. Pure.
function preflightOverall(counts, complete = true) {
  if (counts.bad) return "bad";
  if (counts.warn || !complete) return "warn";
  return "ok";
}

// Did every area that came back really answer? (A failed request or a check
// the service gave up on is answered: false.) Pure.
function preflightComplete(results) {
  return results.every(result => result && result.answered !== false);
}

// Items of an area: problems first, then warnings, the rest (OK and not
// checked) in the service's order, which keeps a PC's lines together. Pure.
function preflightSorted(items) {
  const rank = status => (status === "bad" ? 2 : status === "warn" ? 1 : 0);
  return items.map((item, index) => ({ item, index }))
    .sort((a, b) => (rank(b.item.status) - rank(a.item.status)) || a.index - b.index)
    .map(entry => entry.item);
}

// "geprüft 09:41:07" from the service's ISO time (or now). Pure but for "now".
function preflightTimeText(iso) {
  const date = iso ? new Date(iso) : new Date();
  if (Number.isNaN(date.getTime())) return "";
  const two = n => String(n).padStart(2, "0");
  return `geprüft ${two(date.getHours())}:${two(date.getMinutes())}:${two(date.getSeconds())}`;
}

// What an area shows when its answer did not come (service gone, too slow):
// amber, never grey or green. Pure.
function preflightFailedArea(reason) {
  return { status: "warn", answered: false, items: [{ id: "request", status: "warn", failed: true,
    title: "Konnte nicht geprüft werden", detail: reason || "Dienst nicht erreichbar",
    hint: "Nochmal prüfen.", section: null, row: null }] };
}

// An area's result from the answer of GET /preflight?area=<id> (js/api.js
// shape {ok, status, data}): the area, or an amber "konnte nicht geprüft
// werden" when the request failed or the answer lacks the area. Pure.
function preflightAreaResult(areaId, r) {
  const found = r && r.ok && r.data && Array.isArray(r.data.areas) ? r.data.areas.find(a => a.id === areaId) : null;
  if (found) return found;
  const reason = r && r.data && r.data.reason ? mixerReasonText(r.data.reason)
    : (r && r.status ? `HTTP ${r.status}` : "Dienst nicht erreichbar");
  return preflightFailedArea(reason);
}

function preflightBadge(status) {
  const known = PREFLIGHT_STATUS[status] || PREFLIGHT_STATUS.unchecked;
  const badge = document.createElement("span");
  badge.className = `preflight-badge s-${status in PREFLIGHT_STATUS ? status : "unchecked"}`;
  badge.setAttribute("aria-label", known.label);
  badge.textContent = known.mark;
  return badge;
}

function preflightItemElement(item) {
  const jump = Boolean(item.section || item.row);
  const el = document.createElement(jump ? "button" : "div");
  if (jump) {
    el.type = "button";
    el.addEventListener("click", () => preflightJump(item));
  }
  el.className = `preflight-item s-${item.status}${jump ? " jump" : ""}`;
  el.appendChild(preflightBadge(item.status));
  const text = document.createElement("span");
  text.className = "preflight-text";
  const title = document.createElement("span");
  title.className = "preflight-title";
  title.textContent = item.title;
  text.appendChild(title);
  for (const [key, cls] of [["detail", "preflight-detail"], ["hint", "preflight-hint"]]) {
    if (!item[key]) continue;
    const line = document.createElement("span");
    line.className = cls;
    line.textContent = item[key];
    text.appendChild(line);
  }
  el.appendChild(text);
  if (jump) {
    const go = document.createElement("span");
    go.className = "preflight-go";
    go.setAttribute("aria-hidden", "true");
    go.textContent = "›";
    el.appendChild(go);
    el.title = item.row ? "Zum Programmpunkt" : "Zum Bereich";
  }
  return el;
}

function renderPreflight() {
  const box = $("preflight-areas");
  if (!box) return;
  box.textContent = "";
  const done = PREFLIGHT_AREAS.filter(area => PREFLIGHT_RESULTS[area.id]);
  for (const area of PREFLIGHT_AREAS) {
    const result = PREFLIGHT_RESULTS[area.id];
    const section = document.createElement("section");
    section.className = `preflight-area s-${result ? result.status : "pending"}`;
    const head = document.createElement("h4");
    head.className = "preflight-area-head";
    if (result) head.appendChild(preflightBadge(result.status));
    else {
      const spin = document.createElement("span");
      spin.className = "preflight-badge s-pending";
      spin.setAttribute("aria-label", "wird geprüft");
      head.appendChild(spin);
    }
    const name = document.createElement("span");
    name.textContent = area.title;
    head.appendChild(name);
    section.appendChild(head);
    if (!result) {
      const wait = document.createElement("div");
      wait.className = "preflight-wait";
      wait.textContent = "wird geprüft…";
      section.appendChild(wait);
    } else {
      const list = document.createElement("div");
      list.className = "preflight-items";
      for (const item of preflightSorted(result.items || [])) list.appendChild(preflightItemElement(item));
      section.appendChild(list);
    }
    box.appendChild(section);
  }
  const pending = PREFLIGHT_AREAS.length - done.length;
  const results = done.map(area => PREFLIGHT_RESULTS[area.id]);
  const counts = preflightCounts(results);
  const complete = preflightComplete(results);
  const summary = $("preflight-summary");
  const level = pending ? "pending" : preflightOverall(counts, complete);
  summary.className = `preflight-summary s-${level}`;
  summary.textContent = "";
  summary.appendChild(document.createTextNode(preflightSummaryText(counts, pending, PREFLIGHT_AREAS.length, complete)));
  if (!pending && counts.unchecked) {
    const grey = document.createElement("span");
    grey.className = "preflight-unchecked";
    grey.textContent = ` · ${counts.unchecked} nicht geprüft`;
    summary.appendChild(grey);
  }
  const bar = $("preflight-progress");
  bar.hidden = !pending;
  bar.firstElementChild.style.width = `${Math.round(100 * done.length / PREFLIGHT_AREAS.length)}%`;
  $("preflight-again").disabled = pending > 0;
  const key = $("preflight-btn");
  if (key && !pending) key.dataset.status = level;
}

async function runPreflight() {
  const run = ++PREFLIGHT_RUN;
  PREFLIGHT_RESULTS = {};
  $("preflight-time").textContent = "";
  renderPreflight();
  let latest = null;
  await Promise.all(PREFLIGHT_AREAS.map(async area => {
    const r = await api("GET", `/preflight?area=${encodeURIComponent(area.id)}`, undefined, { timeout: PREFLIGHT_TIMEOUT_MS });
    if (run !== PREFLIGHT_RUN) return;
    PREFLIGHT_RESULTS[area.id] = preflightAreaResult(area.id, r);
    if (r.ok && r.data && r.data.checked_at) latest = r.data.checked_at;
    renderPreflight();
  }));
  if (run === PREFLIGHT_RUN) $("preflight-time").textContent = preflightTimeText(latest);
}

function openPreflight() {
  const dialog = $("preflight-dialog");
  if (!dialog.open) dialog.showModal();
  $("preflight-close").focus({ preventScroll: true });
  runPreflight();
}

function closePreflight() {
  const dialog = $("preflight-dialog");
  if (dialog.open) dialog.close();
}

// A tap on an item: the window closes and its section opens (the right
// column scrolls to it), or the program list scrolls to its row.
function preflightJump(item) {
  closePreflight();
  if (item.row) {
    const row = $("program-items").querySelector(`tr[data-program-id="${CSS.escape(item.row)}"]`);
    if (row) {
      PROGRAM_FOLLOW.manualAt = performance.now();   // the list stays there a while (program-follow.js)
      programListReveal(row);
      row.classList.remove("preflight-flash");
      void row.offsetWidth;   // start the flash again
      row.classList.add("preflight-flash");
      return;
    }
  }
  if (item.section && item.section !== "program") jumpToSection(item.section);
}

$("preflight-btn").addEventListener("click", openPreflight);
$("preflight-again").addEventListener("click", runPreflight);
$("preflight-close").addEventListener("click", closePreflight);
// A tap on the dimmed area around the window closes it.
$("preflight-dialog").addEventListener("click", event => { if (event.target === $("preflight-dialog")) closePreflight(); });
