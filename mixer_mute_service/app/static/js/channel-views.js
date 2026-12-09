// Mixer Mute Service UI (channel-views.js): Views of the Channels section.
// A view is a name and an ordered list of channels, stored by the service
// (/channel-views) so every device shows the same views; "Alle" is built in.
// The selected view is remembered per device. A view ONLY decides which
// channel strips are drawn and in which order: it sends nothing to the
// mixer, hidden channels keep their fader, mute and solo, groups and the
// exclusive unmute are not affected (renderChannels in desktop.js).
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.

const CHANNEL_VIEW_KEY = "mixer_channel_view";
const CHANNEL_VIEW_ALL = "all";
let CHANNEL_VIEW_LIST = [{ id: CHANNEL_VIEW_ALL, name: "Alle", builtin: true, channels: null }];
let CHANNEL_VIEW_ID = storeGet(CHANNEL_VIEW_KEY) || CHANNEL_VIEW_ALL;
let CHANNEL_VIEW_SIGNATURE = "";
let CHANNEL_VIEW_REVISION = null;  // the store's revision these views are from (edits send it back)

// The channels to draw, in order: all of the state's channels for "Alle",
// else the view's channels that the state has. Pure (tests/test_channel_views_ui.py).
function channelViewKeys(stateKeys, view) {
  const all = [...stateKeys].map(Number).sort((a, b) => a - b);
  if (!view || view.id === CHANNEL_VIEW_ALL || !Array.isArray(view.channels)) return all;
  const have = new Set(all);
  return view.channels.map(Number).filter((ch, i, list) => have.has(ch) && list.indexOf(ch) === i);
}

// The view to show: the chosen one, or "Alle" when it is gone. Pure.
function channelViewPick(views, id) {
  return views.find(view => view.id === id) || views.find(view => view.id === CHANNEL_VIEW_ALL) || null;
}

function currentChannelView() {
  return channelViewPick(CHANNEL_VIEW_LIST, CHANNEL_VIEW_ID);
}

async function loadChannelViews() {
  const r = await api("GET", "/channel-views");
  if (!r.ok || !r.data || !Array.isArray(r.data.views)) return;
  CHANNEL_VIEW_REVISION = Number.isInteger(r.data.revision) ? r.data.revision : null;
  const signature = JSON.stringify(r.data.views);
  if (signature === CHANNEL_VIEW_SIGNATURE) return;
  CHANNEL_VIEW_SIGNATURE = signature;
  CHANNEL_VIEW_LIST = r.data.views;
  if (!CHANNEL_VIEW_LIST.some(view => view.id === CHANNEL_VIEW_ID)) selectChannelView(CHANNEL_VIEW_ALL);
  else { renderChannelViewTabs(); renderChannels(LAST_STATE); }
}

function selectChannelView(id) {
  CHANNEL_VIEW_ID = channelViewPick(CHANNEL_VIEW_LIST, id)?.id || CHANNEL_VIEW_ALL;
  storeSet(CHANNEL_VIEW_KEY, CHANNEL_VIEW_ID);
  renderChannelViewTabs();
  renderChannels(LAST_STATE);
}

// The new scrollLeft of a sideways row (scrollLeft, its visible width) that
// shows a tab (its left edge and width in the row) whole; the row alone
// scrolls, never the page. Pure (tests/test_channel_views_ui.py).
function channelTabScroll(scrollLeft, width, tabLeft, tabWidth) {
  if (tabLeft < scrollLeft) return Math.max(0, tabLeft);
  if (tabLeft + tabWidth > scrollLeft + width) return Math.max(0, tabLeft + tabWidth - width);
  return scrollLeft;
}

// Fades at the ends of the tab row show that there is more to scroll to.
function syncChannelTabFades(row) {
  row.classList.toggle("more-left", row.scrollLeft > 1);
  row.classList.toggle("more-right", row.scrollLeft + row.clientWidth < row.scrollWidth - 1);
}

// The views as a row of tabs in the section head (it scrolls sideways when
// the section is narrow); the selected one stays in sight. Not while a tab is
// being renamed: a poll must not take the field away.
function renderChannelViewTabs() {
  const row = $("channel-view-tabs");
  if (!row || row.querySelector("input.inline-rename")) return;
  row.replaceChildren();
  for (const view of CHANNEL_VIEW_LIST) {
    const slot = document.createElement("span");
    slot.className = "channel-view-slot";
    slot.dataset.viewId = view.id;
    const tab = document.createElement("button");
    tab.type = "button";
    tab.className = "channel-view-tab";
    tab.setAttribute("role", "tab");
    const selected = view.id === currentChannelView()?.id;
    tab.setAttribute("aria-selected", String(selected));
    tab.classList.toggle("primary", selected);
    tab.textContent = view.name;
    tab.title = view.id === CHANNEL_VIEW_ALL ? "Alle Kanäle zeigen"
      : `Ansicht „${view.name}“: ${view.channels.length} Kanäle (ändert nichts am Pult)`;
    tab.addEventListener("click", () => selectChannelView(view.id));
    slot.appendChild(tab);
    row.appendChild(slot);
  }
  const active = row.querySelector('[aria-selected="true"]');
  if (active) {
    const slot = active.parentElement;  // the row is the slots' offsetParent (position: relative)
    row.scrollLeft = channelTabScroll(row.scrollLeft, row.clientWidth, slot.offsetLeft, slot.offsetWidth);
  }
  syncChannelTabFades(row);
}

// ---- the "⋮" menu --------------------------------------------------------------

// The actions first (always in reach, also when the menu has to scroll),
// then every view (the tab row may not show them all).
function channelViewMenuItems() {
  const view = currentChannelView();
  const own = view && view.id !== CHANNEL_VIEW_ALL;
  const saved = CHANNEL_VIEW_LIST.filter(v => v.id !== CHANNEL_VIEW_ALL);
  const at = own ? saved.findIndex(v => v.id === view.id) : -1;
  const ownTitle = own ? "" : "„Alle“ ist fest";
  return [
    { label: "Neue Ansicht…", icon: ICON_EDIT_LIST, run: () => openChannelViewDialog(null) },
    { label: "Bearbeiten…", icon: ICON_SLIDERS, disabled: !own, title: ownTitle, run: () => openChannelViewDialog(view) },
    { label: "Umbenennen", icon: ICON_PENCIL, disabled: !own, title: ownTitle, run: () => renameChannelView(view) },
    { label: "Nach vorne", icon: ICON_LEFT, disabled: !own || at <= 0, run: () => moveChannelView(view, -1) },
    { label: "Nach hinten", icon: ICON_RIGHT, disabled: !own || at >= saved.length - 1, run: () => moveChannelView(view, 1) },
    { label: "Löschen…", icon: ICON_TRASH, danger: true, disabled: !own, title: ownTitle, run: trigger => deleteChannelView(view, trigger) },
    "-",
    ...CHANNEL_VIEW_LIST.map(v => ({
      label: v.name, icon: v.id === view?.id ? ICON_CHECK : ICON_NONE, checked: v.id === view?.id,
      run: () => selectChannelView(v.id),
    })),
  ];
}

// A change of the views; on 409 another device changed them meanwhile: the
// views are loaded again and the change is not made.
async function channelViewRequest(method, path, body, what) {
  const r = await api(method, path, body);
  if (r.status === 409 && /another device/.test(r.data.reason || "")) {
    toast(`${what}: auf einem anderen Gerät geändert – Ansichten neu geladen, bitte noch einmal.`, false);
    await reloadChannelViews();
    return null;
  }
  if (!r.ok || r.data.ok === false) {
    toast(`${what}: ${r.data.reason || "HTTP " + r.status}`, false);
    return null;
  }
  return r.data;
}

async function reloadChannelViews() {
  CHANNEL_VIEW_SIGNATURE = "";
  await loadChannelViews();
}

// The revision is the one the name was seen with when renaming began: a poll
// meanwhile (the tabs are not redrawn then) must not let it overwrite
// another device's change. Afterwards (saved or not) the tabs are drawn
// again, with whatever a poll brought meanwhile.
function renameChannelView(view) {
  const slot = document.querySelector(`#channel-view-tabs .channel-view-slot[data-view-id="${CSS.escape(view.id)}"]`);
  if (!slot) return;
  const revision = CHANNEL_VIEW_REVISION;
  startInlineRename(slot, view.name, {
    save: async name => {
      const body = { name, revision };
      if (await channelViewRequest("PUT", `/channel-views/${encodeURIComponent(view.id)}`, body, "Umbenennen")) {
        await loadChannelViews();
      }
    },
    done: () => renderChannelViewTabs(),
  });
}

async function moveChannelView(view, step) {
  const ids = CHANNEL_VIEW_LIST.filter(v => v.id !== CHANNEL_VIEW_ALL).map(v => v.id);
  const at = ids.indexOf(view.id), to = at + step;
  if (at < 0 || to < 0 || to >= ids.length) return;
  [ids[at], ids[to]] = [ids[to], ids[at]];
  const body = { ids, revision: CHANNEL_VIEW_REVISION };
  if (await channelViewRequest("POST", "/channel-views/order", body, "Reihenfolge")) await loadChannelViews();
}

async function deleteChannelView(view, trigger) {
  const ok = await confirmDelete(trigger, `Ansicht „${view.name}“ löschen? Am Pult ändert sich nichts.`);
  if (!ok) return;
  const path = `/channel-views/${encodeURIComponent(view.id)}`
    + (CHANNEL_VIEW_REVISION === null ? "" : `?revision=${CHANNEL_VIEW_REVISION}`);
  if (await channelViewRequest("DELETE", path, undefined, "Löschen")) {
    if (CHANNEL_VIEW_ID === view.id) selectChannelView(CHANNEL_VIEW_ALL);
    await loadChannelViews();
  }
}

// ---- editing a view: name, which channels, their order --------------------------
// Every channel the page knows (inputs and buses, with the mixer's names); the
// view's channels first in their order, then the others by number.

// The dialog's edit: {view (null for a new one), revision}: the revision the
// view was seen with when the dialog opened. Saving sends that one, also
// after a conflict, so a second save conflicts again until "Neu laden".
let CHANNEL_VIEW_EDIT = { view: null, revision: null };

function beginChannelViewEdit(view) {
  CHANNEL_VIEW_EDIT = { view, revision: CHANNEL_VIEW_REVISION };
  return CHANNEL_VIEW_EDIT;
}

// What the dialog's Save sends: a new view its name and channels; an edit
// its channels, the name only when it changed, and the revision it began
// with. Pure.
function channelViewSaveBody(edit, name, channels) {
  if (!edit.view) return { name, channels };
  const body = { channels, revision: edit.revision };
  if (name !== edit.view.name) body.name = name;
  return body;
}

function channelViewChoices(stateChannels, view) {
  const all = Object.keys(stateChannels || {}).map(Number).sort((a, b) => a - b);
  const chosen = view ? view.channels.filter((ch, i, list) => all.includes(ch) && list.indexOf(ch) === i) : [];
  return [...chosen.map(ch => ({ ch, on: true })), ...all.filter(ch => !chosen.includes(ch)).map(ch => ({ ch, on: false }))];
}

function openChannelViewDialog(view) {
  beginChannelViewEdit(view);
  $("cv-reload").hidden = true;
  $("cv-title").textContent = view ? `Ansicht „${view.name}“` : "Neue Ansicht";
  $("cv-name").value = view ? view.name : "";
  $("cv-error").hidden = true;
  const list = $("cv-list");
  list.replaceChildren();
  const channels = LAST_STATE.channels || {};
  const choices = channelViewChoices(channels, view);
  $("cv-empty").hidden = choices.length > 0;
  for (const { ch, on } of choices) {
    const c = channels[ch] || {};
    const name = getChannelDisplayName(ch, c.name || "Channel " + ch);
    const row = document.createElement("li");
    row.className = "cv-row";
    row.dataset.channel = String(ch);
    row.innerHTML = `
      <label class="cv-check"><input type="checkbox"${on ? " checked" : ""}>
        <span class="cv-num">CH ${ch}</span><span class="cv-name">${escapeHtml(name)}</span></label>
      <button type="button" class="cv-move" data-step="-1" title="${escapeAttr(name)} nach oben" aria-label="${escapeAttr(name)} nach oben">▲</button>
      <button type="button" class="cv-move" data-step="1" title="${escapeAttr(name)} nach unten" aria-label="${escapeAttr(name)} nach unten">▼</button>`;
    list.appendChild(row);
  }
  syncChannelViewMoves();
  $("channel-view-dialog").showModal();
  if (!view) $("cv-name").focus();
}

// Move the row of a ▲ / ▼ key one place; false when it is at the end.
function moveChannelViewRow(button) {
  const row = button.closest(".cv-row"), list = $("cv-list");
  const up = Number(button.dataset.step) < 0;
  const other = up ? row.previousElementSibling : row.nextElementSibling;
  if (!other) return false;
  if (up) other.before(row); else other.after(row);
  syncChannelViewMoves();
  list.scrollTop = channelTabScroll(list.scrollTop, list.clientHeight, row.offsetTop, row.offsetHeight);
  if (!button.disabled) button.focus({ preventScroll: true });
  return !button.disabled;
}

function syncChannelViewMoves() {
  const rows = [...$("cv-list").children];
  rows.forEach((row, i) => {
    row.querySelector('[data-step="-1"]').disabled = i === 0;
    row.querySelector('[data-step="1"]').disabled = i === rows.length - 1;
  });
}

async function saveChannelViewDialog(event) {
  event.preventDefault();
  const name = $("cv-name").value.trim();
  const channels = [...$("cv-list").children]
    .filter(row => row.querySelector("input").checked).map(row => Number(row.dataset.channel));
  const fail = text => { $("cv-error").textContent = text; $("cv-error").hidden = false; };
  if (!name) return fail("Bitte einen Namen eingeben.");
  const view = CHANNEL_VIEW_EDIT.view;
  const body = channelViewSaveBody(CHANNEL_VIEW_EDIT, name, channels);
  const r = view
    ? await api("PUT", `/channel-views/${encodeURIComponent(view.id)}`, body)
    : await api("POST", "/channel-views", body);
  if (r.status === 409 && /another device/.test(r.data.reason || "")) {
    $("cv-reload").hidden = false;
    return fail("Diese Ansicht wurde inzwischen auf einem anderen Gerät geändert. „Neu laden“ zeigt den neuen Stand (deine Auswahl hier geht dabei verloren).");
  }
  if (!r.ok || r.data.ok === false) return fail("Nicht gespeichert: " + (r.data.reason || `HTTP ${r.status}`));
  $("channel-view-dialog").close();
  await loadChannelViews();
  selectChannelView(r.data.view.id);
}

function initChannelViews() {
  const row = $("channel-view-tabs");
  row.addEventListener("scroll", () => syncChannelTabFades(row), { passive: true });
  new ResizeObserver(() => syncChannelTabFades(row)).observe(row);
  renderChannelViewTabs();
  $("channel-view-menu-btn").addEventListener("click", event => toggleActionMenu(event.currentTarget, channelViewMenuItems));
  $("cv-form").addEventListener("submit", saveChannelViewDialog);
  $("cv-cancel").addEventListener("click", () => $("channel-view-dialog").close());
  // After a conflict: the views as they are now, the dialog opened again on them.
  $("cv-reload").addEventListener("click", async () => {
    const id = CHANNEL_VIEW_EDIT.view && CHANNEL_VIEW_EDIT.view.id;
    await reloadChannelViews();
    const fresh = CHANNEL_VIEW_LIST.find(v => v.id === id);
    if (fresh) { openChannelViewDialog(fresh); return; }
    $("channel-view-dialog").close();
    toast("Die Ansicht wurde auf einem anderen Gerät gelöscht.", false);
  });
  // ▲ ▼ move a channel one place; held down they keep moving it (after
  // 0.4 s, every 90 ms) until let go. The list scrolls along, the page not.
  const list = $("cv-list");
  list.addEventListener("click", event => {
    const button = event.target.closest(".cv-move");
    if (!button) return;
    if (button.dataset.held) { delete button.dataset.held; return; }  // the hold moved it already
    moveChannelViewRow(button);
  });
  list.addEventListener("pointerdown", event => {
    const button = event.target.closest(".cv-move");
    if (!button || button.disabled) return;
    delete button.dataset.held;  // a hold that ended at the end of the list left no click
    try { button.setPointerCapture(event.pointerId); } catch (_) { /* the events still come */ }
    let repeat = 0;
    const wait = setTimeout(() => {
      button.dataset.held = "1";
      repeat = setInterval(() => { if (!moveChannelViewRow(button)) stop(); }, 90);
    }, 400);
    const stop = () => {
      clearTimeout(wait);
      clearInterval(repeat);
      for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) button.removeEventListener(type, stop);
    };
    for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) button.addEventListener(type, stop);
  });
}
