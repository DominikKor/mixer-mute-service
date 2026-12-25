// Mixer Mute Service UI (app.js): Status refresh, polling, update notice, sections, GitHub update, events.
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.

// A copy of the last confirmed state with everything locked: shown while the
// service does not answer, so the strips stay in place instead of vanishing.
function staleCopy(state) {
  const channels = {};
  for (const [k, c] of Object.entries(state.channels || {})) channels[k] = { ...c, safe: false };
  return { ...state, mixer_connected: false, channels };
}

function renderPanic() {
  // Label and action both come from SERVICE_ENABLED. While it is unknown the
  // key still disables: when in doubt, stop sending.
  const pb = $("panic-btn");
  const disabled = SERVICE_ENABLED === false;
  put(pb, "textContent", disabled ? "Senden ein" : "Panic");
  put(pb, "title", disabled ? "Senden an das Pult wieder erlauben" : "Panic: sofort jedes Senden an das Pult sperren");
  put(pb, "className", disabled ? "primary" : "danger");
}

let refreshSeq = 0;
let refreshShown = 0;   // the newest refresh whose outcome is on the page
let refreshShownAt = 0;
const REFRESH_DROP_MS = 2000;
// The 1 s poll only asks for the mixer state; profiles, cameras, beamer and
// power settings change rarely and are read every 5 s (and after every click).
// They never hold up the mixer state: with light the caller does not wait for
// them at all.
const REFRESH_SLOW_MS = 5000;
let REFRESH_SLOW_AT = 0;
let refreshSlowSeq = 0;

async function refresh({ light = false } = {}) {
  const slow = !light || Date.now() - REFRESH_SLOW_AT >= REFRESH_SLOW_MS;
  // The state is asked for first; both start before the first await (a poll's
  // requests are only recognised until then, see apiBackground in core.js).
  const state = refreshState();
  const rest = slow ? refreshSlow() : null;
  if (rest && light) rest.catch(err => console.error(err));
  await state;
  if (rest && !light) await rest;
}

async function refreshSlow() {
  const seq = ++refreshSlowSeq;
  REFRESH_SLOW_AT = Date.now();
  // Each is drawn as soon as it is there, unless a newer refresh has started.
  const draw = async (path, fn) => {
    const r = await api("GET", path);
    if (seq === refreshSlowSeq) fn(r);
  };
  await Promise.all([
    draw("/desktop/profiles", r => { if (r.ok) renderDesktopProfiles(r.data); }),
    draw("/camera-streams", r => { if (r.ok) renderCameraStreams(r.data); }),
    draw("/beamer/state", r => renderBeamerState(r.ok ? r.data : null)),
    draw("/power/off-config", r => renderPowerOffConfig(r.ok ? r.data : null)),
  ]);
}

async function refreshState() {
  const seq = ++refreshSeq;
  const [health, state] = await Promise.all([api("GET", "/health"), api("GET", "/state")]);
  const stateOk = state.ok && state.data && typeof state.data.channels === "object";
  // Drop a stale response if a newer refresh has since started (e.g. the
  // per-second poll resolving after a click's own refresh) -- otherwise it
  // would overwrite the fresh state with pre-click data. But press after press
  // must not put off the locks: a state that did not come counts, and so does
  // one that did when the page has shown none for REFRESH_DROP_MS (unless a
  // newer one is already shown).
  if (seq < refreshShown) return;
  if (stateOk && seq !== refreshSeq && Date.now() - refreshShownAt < REFRESH_DROP_MS) return;
  refreshShown = seq;
  refreshShownAt = Date.now();
  if (stateOk) {
    STATE_STALE = false;
    CONFIRMED_STATE = LAST_STATE = state.data;
  } else {
    STATE_STALE = true;
    LAST_STATE = staleCopy(CONFIRMED_STATE);
  }
  if (health.ok) SERVICE_ENABLED = !!health.data.enabled;
  else if (stateOk) SERVICE_ENABLED = !!state.data.enabled;
  else SERVICE_ENABLED = null;

  const h = health.ok ? health.data : {};
  if (!health.ok && !stateOk) {
    put($("txt-conn"), "textContent", "Dienst nicht erreichbar");
    put($("dot-conn"), "className", "dot bad");
    put($("txt-en"), "textContent", "Status unbekannt");
    put($("dot-en"), "className", "dot bad");
  } else {
    const connected = health.ok ? h.mixer_connected : LAST_STATE.mixer_connected;
    put($("dot-conn"), "className", "dot " + (connected ? "ok" : "bad"));
    put($("txt-conn"), "textContent", connected ? "Mixer verbunden" : "Mixer getrennt");
    put($("dot-en"), "className", "dot " + (SERVICE_ENABLED ? "ok" : "bad"));
    put($("txt-en"), "textContent", SERVICE_ENABLED ? "Senden aktiv" : "PANIC: Senden gesperrt");
  }
  put($("txt-age"), "textContent", "Pult-Daten: " + fmtAge(h.last_update_age_seconds));
  renderPanic();
  renderConnectionNotice({
    reachable: health.ok || stateOk,
    mixerConnected: health.ok ? !!h.mixer_connected : !!LAST_STATE.mixer_connected,
    enabled: SERVICE_ENABLED,
    ageSeconds: health.ok ? (h.last_update_age_seconds ?? null) : null,
  });
  if (health.ok) noticeNewBuild(h.build_id);
  if (stateOk) await bootstrapPersonsFromBackend();
  renderChannels(LAST_STATE);
  renderPersons();
  if (stateOk) renderHeldOpen(state.data.held_open || []);
}

// ---- A held mute that did not go out ---------------------------------------
// Music fading out keeps its mixer channel open until the fade is over
// (app/fade_mutes.py). If that mute was cancelled (panic) or could not be
// sent (reconnect, channel state unknown), the channel may still be open:
// warned here until it is seen muted or a newer command for it was sent.
// The service mutes it by itself only if nothing changed at the console
// (HELD_OPEN_RETRY says which way it went).
// "Jetzt stummschalten" goes the normal guarded way (POST /channels/N/mute).
function heldOpenReason(entry) {
  const r = String(entry.reason || "");
  if (entry.kind === "cancelled" || /panic/i.test(r)) return "Ausblenden abgebrochen: Panic";
  if (/renewed/.test(r)) return "Ausblenden abgebrochen: Pult neu verbunden";
  if (/connection|link stale|no data/.test(r)) return "Ausblenden abgebrochen: keine Verbindung zum Pult";
  if (/send failed|internal error/.test(r)) return "Ausblenden abgebrochen: Senden fehlgeschlagen";
  return "Ausblenden abgebrochen: Kanalzustand unbekannt";
}

const HELD_OPEN_RETRY = {
  waiting: "Wird einmal automatisch stummgeschaltet, solange am Pult nichts geändert wird.",
  changed: "Am Pult geändert, nicht stummgeschaltet.",
  panic: "Panic: nicht automatisch stummgeschaltet.",
  reconnect: "Pult neu verbunden: nicht automatisch stummgeschaltet.",
  "newer command": "Am Kanal wurde inzwischen geschaltet: nicht automatisch stummgeschaltet.",
  failed: "Automatisches Stummschalten hat nicht geklappt.",
  expired: "Nicht automatisch stummgeschaltet (zu lange her).",
  off: "Nicht automatisch stummgeschaltet.",
};

function renderHeldOpen(list) {
  const box = $("held-open-banner");
  const key = JSON.stringify(list.map(e => [e.channel, e.kind, e.reason, e.retry]).concat([SERVICE_ENABLED]));
  if (box.dataset.key === key) return;  // unchanged: a tap in progress is never replaced
  box.dataset.key = key;
  box.replaceChildren();
  box.hidden = !list.length;
  for (const entry of list) {
    const ch = Number(entry.channel);
    const info = (LAST_STATE && LAST_STATE.channels && LAST_STATE.channels[String(ch)]) || {};
    const name = info.name && info.name !== `Channel ${ch}` ? ` (${info.name})` : "";
    const line = document.createElement("div");
    line.className = "held-open-line";
    line.innerHTML = `<div class="held-open-text"><strong></strong><span></span></div>`;
    line.querySelector("strong").textContent = `Kanal ${ch}${name} noch offen (${heldOpenReason(entry)})`;
    line.querySelector("span").textContent = HELD_OPEN_RETRY[entry.retry] || "";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "danger";
    button.textContent = "Jetzt stummschalten";
    button.disabled = SERVICE_ENABLED === false;
    if (button.disabled) button.title = "Panic: Senden ist gesperrt";
    button.addEventListener("click", async () => {
      button.disabled = true;
      const r = await api("POST", `/channels/${ch}/mute`);
      if (!r.ok || (r.data && r.data.ok === false)) {
        toast(`Kanal ${ch} nicht stummgeschaltet: ${(r.data && r.data.reason) || "Fehler"}`, false);
        button.disabled = false;
      }
      refresh({ light: true });
    });
    line.appendChild(button);
    box.appendChild(line);
  }
}

// ---- Polling ------------------------------------------------------------------
// Each poll starts its interval after the previous run finished, so slow
// answers (Wi-Fi, a busy service) never pile up, and an error in one run
// does not end the polling. While the page is hidden (other tab, iPad locked)
// nothing is polled; when it shows again every poll runs at once.
const POLLS = [];

function poll(fn, ms) {
  const job = { fn, ms, timer: 0, running: false };
  const run = async () => {
    clearTimeout(job.timer);
    if (job.running) return;
    job.running = true;
    try {
      if (!document.hidden) await apiBackground(job.fn);
    } catch (err) {
      console.error(err);
    } finally {
      job.running = false;
      job.timer = setTimeout(run, job.ms);
    }
  };
  job.run = run;
  POLLS.push(job);
  run();
}

// Everything again now, not at its next turn.
function pollNow() {
  for (const job of POLLS) job.run();
}

document.addEventListener("visibilitychange", () => {
  if (!document.hidden) pollNow();
});

// ---- A new version on the service ---------------------------------------------
// After an update the service runs a new build while this page is still the
// old one. Reloading by itself could interrupt someone mid-edit, so the page
// offers it instead.
function noticeNewBuild(serviceBuild) {
  const mine = resolvedBuildId();
  if (mine === "dev" || !serviceBuild || serviceBuild === "dev" || serviceBuild === mine) return;
  $("reload-banner").hidden = false;
}

// ---- Collapsible sections and channel view --------------------------------
// Open/closed state and the channel view (Voll / Kompakt / Ultra) are
// remembered per device.

function loadUiPrefs() {
  try { return JSON.parse(localStorage.getItem("mixer_ui_prefs") || "{}"); } catch { return {}; }
}
function saveUiPrefs(prefs) {
  try { localStorage.setItem("mixer_ui_prefs", JSON.stringify(prefs)); } catch (_) {}
}

function setSectionOpen(panel, open) {
  const toggle = panel.querySelector(".section-toggle");
  if (!toggle) return;  // Programm: always open, it has no toggle
  const opened = open && !panel.classList.contains("open");
  panel.classList.toggle("open", open);
  toggle.setAttribute("aria-expanded", String(open));
  if (opened) pollNow();   // folded sections are not polled: up to date at once
}

// Can this section's content be seen? Open, or on the stage (all are shown).
function sectionShown(section) {
  const panel = document.querySelector(`.panel[data-section="${section}"]`);
  return STAGE.on || (!!panel && panel.classList.contains("open"));
}

function initCompanionEditing() {
  const toggle = $("companion-edit-toggle");
  // Editing also shows the pencils of the categories and of "Alles ausschalten".
  const apply = () => {
    $("companion-categories").classList.toggle("editing", toggle.checked);
    $("power-off-panel").classList.toggle("editing", toggle.checked);
  };
  toggle.checked = !!loadUiPrefs().companionEditing;
  apply();
  toggle.addEventListener("change", () => {
    apply();
    const p = loadUiPrefs();
    p.companionEditing = toggle.checked;
    saveUiPrefs(p);
  });
}

function initSections() {
  const prefs = loadUiPrefs();
  const closed = prefs.closed || {};
  document.querySelectorAll(".panel[data-section]").forEach(panel => {
    const toggle = panel.querySelector(".section-toggle");
    if (!toggle) return;  // Programm: always open
    setSectionOpen(panel, !closed[panel.dataset.section]);
    toggle.addEventListener("click", () => {
      if (STAGE.on) return;  // the stage shows every section whole
      const open = !panel.classList.contains("open");
      setSectionOpen(panel, open);
      const p = loadUiPrefs();
      p.closed = { ...(p.closed || {}), [panel.dataset.section]: !open };
      saveUiPrefs(p);
    });
  });
  initChannelView(prefs);
}

const CHANNEL_VIEWS = ["full", "compact", "ultra"];

function applyChannelView(view) {
  const strips = $("channels");
  // Ultra builds on compact (no faders, no "Immer an"), so it keeps that class.
  strips.classList.toggle("compact", view !== "full");
  strips.classList.toggle("ultra", view === "ultra");
  const toggle = document.querySelector(".view-switch");
  toggle.dataset.view = view;
  toggle.querySelector(".view-switch-label").textContent = { full: "Voll", compact: "Kompakt", ultra: "Ultra" }[view];
  document.querySelectorAll("[data-channel-view]").forEach(button => {
    button.setAttribute("aria-checked", String(button.dataset.channelView === view));
  });
}

function initChannelView(prefs) {
  // Earlier versions stored only the on/off Kompakt switch.
  const view = CHANNEL_VIEWS.includes(prefs.channelView) ? prefs.channelView : (prefs.compact ? "compact" : "full");
  applyChannelView(view);
  document.querySelectorAll("[data-channel-view]").forEach(button => button.addEventListener("click", () => {
    applyChannelView(button.dataset.channelView);
    const p = loadUiPrefs();
    p.channelView = button.dataset.channelView;
    delete p.compact;
    saveUiPrefs(p);
  }));
}

// ---- update from GitHub ---------------------------------------------------
// The service cannot update itself; POST /update/start launches a Windows task
// that stops, replaces and restarts it. The dialog keeps polling /update/status
// through the restart and closes itself once the run has finished.

const UPDATE_POLL_MS = 1500;
const UPDATE_TIMEOUT_MS = 10 * 60 * 1000;
const UPDATE_CLOSE_MS = 5000;
const UPDATE = { runId: null, timer: null, startedAt: 0, running: false, sawRestart: false, program: false };

async function fetchUpdateStatus() {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), 3000);
  try {
    const res = await fetch("/update/status", { signal: ctrl.signal, cache: "no-store" });
    return res.ok ? await res.json() : null;
  } catch (_) {
    return null;  // service down, e.g. restarting during the update
  } finally {
    clearTimeout(t);
  }
}

function setUpdateLcd(html, cls) {
  const el = $("update-lcd");
  el.className = "update-lcd" + (cls ? " " + cls : "");
  el.innerHTML = html;
}

function showUpdateLog(lines) {
  const el = $("update-log");
  if (!lines || !lines.length) { el.hidden = true; return; }
  el.hidden = false;
  el.textContent = lines.join("\n");
  el.scrollTop = el.scrollHeight;
}

// Second step of the Update key: the display agents (Display Services) of all
// PCs the service sends to (Streaming PC, Anzeige PC, ...), not only of the PC
// this page runs on. After a program update the page reloads first; this flag
// makes the new page carry on with the agents.
const AGENT_STEP_KEY = "mixer_update_agent_step";

// [{pc, name, present, version, latest, current, self_update}] or null.
async function fetchAgentStatus() {
  const r = await api("GET", "/update/agents");
  return r.ok && r.data && r.data.ok !== false && Array.isArray(r.data.agents) ? r.data.agents : null;
}

function agentNeedsUpdate(agents) {
  return !!(agents && agents.some(a => a.present && (!a.self_update || !a.current)));
}

function agentsTooOld(agents) {
  return !!(agents && agents.some(a => a.present && !a.self_update));
}

// The Update key always starts the Display Services again: one that is behind
// through its self-update, a current one by a plain restart.
function agentsToRestart(agents) {
  return (agents || []).filter(a => a.present && a.self_update);
}

function agentState(a) {
  if (!a.present) return "nicht erreichbar";
  if (a.error) return `nicht neu gestartet: ${escapeHtml(a.error)}`;
  if (!a.self_update) return "zu alt für das automatische Update";
  // Newer agents say whether they find mpv (music); without it nothing plays there.
  const player = "mpv" in a && !a.mpv ? " · mpv nicht gefunden, Musik spielt dort nicht" : "";
  if (a.updated) return `${escapeHtml(a.version)} (aktualisiert und neu gestartet)${player}`;
  if (a.restarted) return `${escapeHtml(a.version)} (neu gestartet)${player}`;
  return (a.current ? `${escapeHtml(a.version)} (aktuell)` : `${escapeHtml(a.version)} → ${escapeHtml(a.latest)}`) + player;
}

function agentLine(agents) {
  if (!agents) return "Display Services: Status unbekannt";
  if (!agents.some(a => a.present)) return "Display Services: keiner erreichbar";
  return agents.map(a => `Display Service ${escapeHtml(a.name)} (${escapeHtml(a.pc)}): ${agentState(a)}`).join("<br>");
}

async function refreshUpdateButton() {
  const [data, agent] = await Promise.all([fetchUpdateStatus(), fetchAgentStatus()]);
  const btn = $("update-btn");
  if (!data) return;
  const agentDue = agentNeedsUpdate(agent);
  // Also with nothing new: the key then restarts the Display Services.
  put(btn, "hidden", !data.available && !agentDue && !agentsToRestart(agent).length);
  btn.classList.toggle("running", !!data.active);
  put(btn, "textContent", data.active ? "Update läuft" : "Update");
  put(btn, "title", [data.installed ? `Installiert: ${data.installed}` : "", agentDue ? "Ein Display Service ist veraltet" : ""]
    .filter(Boolean).join(" — ") || "Mixer Service und die Display Services aktualisieren");
}

async function openUpdateDialog() {
  const dlg = $("update-dialog");
  $("update-start").hidden = false;
  $("update-start").disabled = true;
  $("update-cancel").textContent = "Abbrechen";
  $("update-warn").hidden = false;
  $("update-agent-manual").hidden = true;
  showUpdateLog([]);
  setUpdateLcd('<span class="dim">Status wird geladen…</span>');
  if (!dlg.open) dlg.showModal();
  const [data, agent] = await Promise.all([fetchUpdateStatus(), fetchAgentStatus()]);
  if (!data) { setUpdateLcd("Service nicht erreichbar.", "err"); return; }
  if (data.active && data.status) {
    UPDATE.runId = data.status.run_id;  // join a run that is already going
    beginUpdatePolling();
    return;
  }
  UPDATE.program = !!data.available;
  const program = data.available
    ? `Programm: ${escapeHtml(data.installed || "unbekannt")}<br><span class="dim">Die neueste Version wird von GitHub geladen, geprüft und installiert.</span>`
    : `Programm: ${escapeHtml(data.reason || "Update nicht verfügbar.")}`;
  setUpdateLcd(`${program}<br>${agentLine(agent)}`);
  $("update-agent-manual").hidden = !agentsTooOld(agent);
  const restart = agentsToRestart(agent).length > 0;
  if (!data.available && restart && !agentNeedsUpdate(agent)) {
    setUpdateLcd(`${program}<br>${agentLine(agent)}<br><span class="dim">Die Display Services werden neu gestartet.</span>`);
  }
  $("update-start").disabled = !data.available && !agentNeedsUpdate(agent) && !restart;
}

async function startUpdate() {
  $("update-start").disabled = true;
  if (!UPDATE.program) return runAgentStep("");
  // Ending a hung earlier run first can take up to ~40 s (app/updater.py).
  const r = await api("POST", "/update/start", undefined, { timeout: 60000 });
  if (!(r.ok && r.data.ok)) {
    setUpdateLcd(`Update nicht gestartet: ${escapeHtml(r.data.reason || "HTTP " + r.status)}`, "err");
    $("update-start").disabled = false;
    return;
  }
  UPDATE.runId = r.data.run_id;
  beginUpdatePolling();
}

function beginUpdatePolling() {
  UPDATE.running = true;
  UPDATE.sawRestart = false;
  UPDATE.startedAt = Date.now();
  $("update-start").hidden = true;
  $("update-warn").hidden = true;
  $("update-cancel").textContent = "Im Hintergrund weiter";
  setUpdateLcd('<span class="dim">Update gestartet…</span>');
  clearTimeout(UPDATE.timer);
  UPDATE.timer = setTimeout(pollUpdate, UPDATE_POLL_MS);
}

async function pollUpdate() {
  if (!UPDATE.running) return;
  if (Date.now() - UPDATE.startedAt > UPDATE_TIMEOUT_MS) {
    finishUpdate(false, "Keine Rückmeldung vom Update. Details im Log unter C:\\ProgramData\\MixerMuteService\\logs\\update.log.");
    return;
  }
  const data = await fetchUpdateStatus();
  if (!UPDATE.running) return;  // closed or finished while waiting
  if (!data) {
    UPDATE.sawRestart = true;
    setUpdateLcd('Service startet neu…<br><span class="dim">Die Seite verbindet sich danach automatisch wieder.</span>');
  } else {
    const st = data.status;
    showUpdateLog(data.log);
    if (st && st.run_id === UPDATE.runId) {
      if (st.state === "up_to_date") {
        UPDATE.running = false;
        return runAgentStep(`Programm: ${escapeHtml(st.message || "bereits aktuell.")}`);
      }
      if (st.state === "updated") {
        // The new page goes on with the Display Service of this PC.
        try { sessionStorage.setItem(AGENT_STEP_KEY, st.message || "Programm aktualisiert."); } catch (_) {}
        return finishUpdate(true, escapeHtml(st.message || "Aktualisiert."), true);
      }
      if (st.state === "failed") return finishUpdate(false, "Update fehlgeschlagen: " + escapeHtml(st.message || ""));
      setUpdateLcd(escapeHtml(st.message || "Update läuft…") + (st.to ? `<br><span class="dim">${escapeHtml(st.from || "?")} → ${escapeHtml(st.to)}</span>` : ""));
    }
  }
  UPDATE.timer = setTimeout(pollUpdate, UPDATE_POLL_MS);
}

function finishUpdate(ok, message, reload) {
  UPDATE.running = false;
  clearTimeout(UPDATE.timer);
  refreshUpdateButton();
  $("update-cancel").textContent = "Schließen";
  if (!ok) { setUpdateLcd(message, "err"); return; }  // stays open so the error can be read
  let left = Math.round(UPDATE_CLOSE_MS / 1000);
  const tick = () => {
    setUpdateLcd(`${message}<br><span class="dim">Schließt in ${left} s${reload ? " und lädt die neue Version" : ""}…</span>`, "ok");
    if (left-- <= 0) {
      $("update-dialog").close();
      if (reload) location.reload();
      return;
    }
    UPDATE.timer = setTimeout(tick, 1000);
  };
  tick();
}

// Start every Display Service again (all PCs at once): one that is behind gets
// the new version, a current one a plain restart. programLine says how the
// program step ended ("" when there was none).
async function runAgentStep(programLine) {
  const head = programLine ? `${programLine}<br>` : "";
  $("update-start").hidden = true;
  $("update-warn").hidden = true;
  setUpdateLcd(`${head}<span class="dim">Display Services werden geprüft…</span>`);
  const agents = await fetchAgentStatus();
  const manual = agentsTooOld(agents);
  $("update-agent-manual").hidden = !manual;
  const due = agentsToRestart(agents);
  if (!due.length) return finishUpdate(!manual, `${head}${agentLine(agents)}`, false);
  const verb = due.some(a => !a.current) ? "aktualisiert bzw. neu gestartet" : "neu gestartet";
  setUpdateLcd(`${head}Display Services werden ${verb}…<br><span class="dim">${due.map(a => escapeHtml(a.name)).join(", ")}</span>`);
  // Each agent restarts and is waited for (up to 45 s each, all at once).
  const r = await api("POST", "/update/agents", undefined, { timeout: 120000 });
  if (!Array.isArray(r.data.agents)) {
    return finishUpdate(false, `${head}Display Services nicht neu gestartet: ${escapeHtml(r.data.reason || "HTTP " + r.status)}`);
  }
  finishUpdate(r.ok && r.data.ok !== false && !manual, `${head}${agentLine(r.data.agents)}`, false);
}

// After the reload that follows a program update: carry on with the agent.
function resumeAgentStep() {
  let programLine = null;
  try {
    programLine = sessionStorage.getItem(AGENT_STEP_KEY);
    sessionStorage.removeItem(AGENT_STEP_KEY);
  } catch (_) {}
  if (programLine === null) return;
  $("update-cancel").textContent = "Schließen";
  showUpdateLog([]);
  $("update-agent-manual").hidden = true;
  $("update-dialog").showModal();
  runAgentStep(`Programm: ${escapeHtml(programLine)}`);
}

function closeUpdateDialog() {
  // While an update runs, closing only hides the dialog; the run continues.
  clearTimeout(UPDATE.timer);
  UPDATE.running = false;
  $("update-dialog").close();
  refreshUpdateButton();
}

$("update-btn").addEventListener("click", openUpdateDialog);
resumeAgentStep();
$("update-start").addEventListener("click", startUpdate);
$("update-cancel").addEventListener("click", closeUpdateDialog);
$("update-dialog").addEventListener("cancel", (e) => { e.preventDefault(); closeUpdateDialog(); });

// ---- events -------------------------------------------------------------

// Optimistically reflect an action in the UI right away. Only the shown copy
// (LAST_STATE) is changed, never CONFIRMED_STATE: the follow-up refresh shows
// the server's answer, and if that refresh fails the page falls back to the
// confirmed state, so a failed action never stays on screen as if it worked.
function optimistic(channels, muted) {
  refreshSeq++;  // a poll already in flight carries pre-click state; drop it
  LAST_STATE = { ...LAST_STATE, channels: { ...LAST_STATE.channels } };
  for (const ch of channels) {
    const c = LAST_STATE.channels[ch];
    if (c && c.safe) LAST_STATE.channels[ch] = { ...c, muted: muted === "toggle" ? !c.muted : muted };
  }
  renderChannels(LAST_STATE);
}

// One toggle per channel at a time: a double tap while the first request is
// still pending would otherwise mute and immediately unmute again.
const TOGGLE_BUSY = new Set();
async function toggleChannel(ch) {
  if (TOGGLE_BUSY.has(ch)) return;
  // The service would refuse it: say why instead of sending (js/mixer-lock.js).
  const locked = channelLockReason(LAST_STATE, ch, STATE_STALE);
  if (locked) {
    const c = LAST_STATE.channels && LAST_STATE.channels[ch];
    toast(`${getChannelDisplayName(ch, c && c.name)} (CH ${ch}) gesperrt: ${locked}`, false);
    return;
  }
  TOGGLE_BUSY.add(ch);
  try {
    optimistic([ch], "toggle");
    await act("POST", `/channels/${ch}/toggle`, undefined, `Kanal ${ch} Mute`);
  } finally {
    TOGGLE_BUSY.delete(ch);
    renderChannels(LAST_STATE);
  }
}

const ALWAYS_ON_BUSY = new Set();
async function setChannelAlwaysOn(ch, enabled) {
  const key = String(ch);
  const channel = LAST_STATE.channels && LAST_STATE.channels[key];
  if (!channel || ALWAYS_ON_BUSY.has(key)) return;
  refreshSeq++;
  LAST_STATE = { ...LAST_STATE, channels: { ...LAST_STATE.channels, [key]: { ...channel, always_on: enabled } } };
  ALWAYS_ON_BUSY.add(key);
  renderChannels(LAST_STATE);
  try {
    const result = await api("POST", `/channels/${ch}/always-on`, { enabled });
    if (!result.ok || result.data.ok === false) {
      LAST_STATE = { ...LAST_STATE, channels: { ...LAST_STATE.channels, [key]: channel } };
      toast(`ch${ch}: ${result.data.reason || "HTTP " + result.status}`, false);
    } else {
      toast(`ch${ch}: ${enabled ? "Immer an" : "Gruppen-Schutz aus"}`, true);
    }
  } finally {
    ALWAYS_ON_BUSY.delete(key);
    await refresh();
  }
}

function savePersonChannelDescription(input) {
  const list = loadPersons();
  const person = list.find(item => item.id === input.dataset.pid);
  const channel = person && person.channels && person.channels[String(input.dataset.ch)];
  if (!channel) return;
  channel.description = input.value.trim();
  savePersons(list);
  putPreset(person.name, input.dataset.ch, { description: channel.description });
  // The field already shows the new text. Only remember the new markup instead
  // of redrawing: a redraw now would swap the key the user is tapping (the tap
  // that took the focus away is what fired this change).
  PERSONS_HTML = buildPersonsHtml();
}
