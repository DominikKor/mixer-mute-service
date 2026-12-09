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

// The views as a row of tabs in the section head (it scrolls sideways when
// the section is narrow); the selected one stays in sight.
function renderChannelViewTabs() {
  const row = $("channel-view-tabs");
  if (!row) return;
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
  if (active) active.scrollIntoView({ block: "nearest", inline: "nearest" });
}

// ---- the "⋮" menu --------------------------------------------------------------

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
    "-",
    { label: "Löschen…", icon: ICON_TRASH, danger: true, disabled: !own, title: ownTitle, run: trigger => deleteChannelView(view, trigger) },
  ];
}

async function channelViewRequest(method, path, body, what) {
  const r = await api(method, path, body);
  if (!r.ok || r.data.ok === false) {
    toast(`${what}: ${r.data.reason || "HTTP " + r.status}`, false);
    return null;
  }
  return r.data;
}

function renameChannelView(view) {
  const slot = document.querySelector(`#channel-view-tabs .channel-view-slot[data-view-id="${CSS.escape(view.id)}"]`);
  if (!slot) return;
  startInlineRename(slot, view.name, {
    save: async name => {
      if (await channelViewRequest("PUT", `/channel-views/${encodeURIComponent(view.id)}`, { name }, "Umbenennen")) {
        await loadChannelViews();
      }
    },
  });
}

async function moveChannelView(view, step) {
  const ids = CHANNEL_VIEW_LIST.filter(v => v.id !== CHANNEL_VIEW_ALL).map(v => v.id);
  const at = ids.indexOf(view.id), to = at + step;
  if (at < 0 || to < 0 || to >= ids.length) return;
  [ids[at], ids[to]] = [ids[to], ids[at]];
  if (await channelViewRequest("POST", "/channel-views/order", { ids }, "Reihenfolge")) await loadChannelViews();
}

async function deleteChannelView(view, trigger) {
  const ok = await confirmDelete(trigger, `Ansicht „${view.name}“ löschen? Am Pult ändert sich nichts.`);
  if (!ok) return;
  if (await channelViewRequest("DELETE", `/channel-views/${encodeURIComponent(view.id)}`, undefined, "Löschen")) {
    if (CHANNEL_VIEW_ID === view.id) selectChannelView(CHANNEL_VIEW_ALL);
    await loadChannelViews();
  }
}

// ---- editing a view: name, which channels, their order --------------------------
// Every channel the page knows (inputs and buses, with the mixer's names); the
// view's channels first in their order, then the others by number.

let CHANNEL_VIEW_EDIT = null;  // the view being edited, null for a new one

function channelViewChoices(stateChannels, view) {
  const all = Object.keys(stateChannels || {}).map(Number).sort((a, b) => a - b);
  const chosen = view ? view.channels.filter((ch, i, list) => all.includes(ch) && list.indexOf(ch) === i) : [];
  return [...chosen.map(ch => ({ ch, on: true })), ...all.filter(ch => !chosen.includes(ch)).map(ch => ({ ch, on: false }))];
}

function openChannelViewDialog(view) {
  CHANNEL_VIEW_EDIT = view;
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
  const view = CHANNEL_VIEW_EDIT;
  const body = { name, channels };
  const r = view
    ? await api("PUT", `/channel-views/${encodeURIComponent(view.id)}`, body)
    : await api("POST", "/channel-views", body);
  if (!r.ok || r.data.ok === false) return fail("Nicht gespeichert: " + (r.data.reason || `HTTP ${r.status}`));
  $("channel-view-dialog").close();
  await loadChannelViews();
  selectChannelView(r.data.view.id);
}

function initChannelViews() {
  renderChannelViewTabs();
  $("channel-view-menu-btn").addEventListener("click", event => toggleActionMenu(event.currentTarget, channelViewMenuItems));
  $("cv-form").addEventListener("submit", saveChannelViewDialog);
  $("cv-cancel").addEventListener("click", () => $("channel-view-dialog").close());
  $("cv-list").addEventListener("click", event => {
    const button = event.target.closest(".cv-move");
    if (!button) return;
    const row = button.closest(".cv-row");
    const other = Number(button.dataset.step) < 0 ? row.previousElementSibling : row.nextElementSibling;
    if (!other) return;
    if (Number(button.dataset.step) < 0) other.before(row); else other.after(row);
    syncChannelViewMoves();
    button.focus();
  });
}
