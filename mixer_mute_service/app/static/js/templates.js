// Mixer Mute Service UI (templates.js): Program templates.
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.

// ---- program templates: save the program, apply it with the day's songs ----
//
// The songs come as text, one per line (or one by one from the library). The
// service matches each line (POST /songs/match); a line it cannot place gets
// a "Wählen" key. The preview is the service's own result (dry run), so what
// is shown is exactly what applying writes.

const TEMPLATES = { list: [], selected: null, matches: [], picked: new Map(), seq: 0, timer: null, persons: [], mapping: null, mappingSeq: 0, mappingPending: 0, previewSeq: 0,
  slotEdits: new Map(), slotStored: null, slotSeq: 0, slotTimer: null };
const SLOT_TITLE_RE = /lied|lobpreis|song|worship|anbetung/i;

// "Liedplatz" in the "Speichern" tab, for one program row: what was switched
// by hand in this dialog; else the choice stored with the template of that
// name (GET /program/templates/{id}/slots: matched by the row it was saved
// from, its title or its place); only else a guess from the row (a song, or
// a title like "Lied", "Lobpreis").
function templateSlotChecked(item, edits, stored) {
  if (edits && edits.has(item.id)) return edits.get(item.id);
  if (stored && Object.prototype.hasOwnProperty.call(stored, item.id)) return stored[item.id] === true;
  return Boolean(item.song) || SLOT_TITLE_RE.test(item.title);
}

// The template the "Speichern" tab would replace: the one named like the name field.
function templateNamed(name) {
  const key = String(name || "").trim().toLocaleLowerCase("de");
  return key ? TEMPLATES.list.find(t => t.name.toLocaleLowerCase("de") === key) || null : null;
}

async function loadTemplateSlots() {
  const template = templateNamed($("tp-name").value);
  const seq = ++TEMPLATES.slotSeq;
  if (!template) {
    TEMPLATES.slotStored = null;
  } else if (TEMPLATES.slotStored?.id !== template.id) {
    const result = await api("GET", `/program/templates/${encodeURIComponent(template.id)}/slots`);
    if (seq !== TEMPLATES.slotSeq) return;
    TEMPLATES.slotStored = result.ok && result.data.slots ? { id: template.id, slots: result.data.slots } : null;
  }
  if (!$("tp-save").hidden) renderTemplateRows();
}

function songById(id) { return SONG_INDEX.get(id) || null; }

function templateTab(save) {
  $("tp-tab-apply").setAttribute("aria-selected", String(!save));
  $("tp-tab-save").setAttribute("aria-selected", String(save));
  $("tp-apply").hidden = save;
  $("tp-save").hidden = !save;
  closeSongSearch();
  if (save) {
    TEMPLATES.slotStored = null;  // asked again: the program may have changed
    renderTemplateRows();
    loadTemplateSlots();
  }
}

function renderTemplateList() {
  const list = $("tp-list");
  list.replaceChildren();
  if (!TEMPLATES.list.length) {
    const empty = document.createElement("div");
    empty.className = "tp-empty";
    empty.textContent = "Noch keine Vorlage. Unter „Speichern“ das aktuelle Programm als Vorlage ablegen.";
    list.appendChild(empty);
  }
  for (const template of TEMPLATES.list) {
    const item = document.createElement("div");
    item.className = "tp-item";
    const pick = document.createElement("button");
    pick.type = "button";
    pick.className = "tp-pick";
    pick.setAttribute("role", "radio");
    pick.setAttribute("aria-checked", String(template.id === TEMPLATES.selected));
    const name = document.createElement("span");
    name.className = "tp-name";
    name.textContent = template.name;
    const meta = document.createElement("span");
    meta.className = "tp-meta";
    meta.textContent = `${template.rows.length} Punkte · ${template.slot_count} ${template.slot_count === 1 ? "Liedplatz" : "Liedplätze"}`;
    pick.append(name, meta);
    pick.addEventListener("click", () => {
      TEMPLATES.selected = template.id;
      $("tp-name").value = template.name;
      renderTemplateList();
      loadPersonMapping();
      updateTemplatePreview();
    });
    // Rename and delete: the template's "⋮", as everywhere.
    const menu = menuButton(`Vorlage „${template.name}“: umbenennen oder löschen`, `template:${template.id}`);
    menu.addEventListener("click", () => toggleActionMenu(menu, [
      { label: "Umbenennen", icon: ICON_PENCIL, run: () => startInlineRename(item, template.name, { maxLength: 60, save: async name => {
        if (await saveName("PUT", `/program/templates/${encodeURIComponent(template.id)}`, name, "Vorlage")) {
          if ($("tp-name").value === template.name) $("tp-name").value = name;
          await loadTemplates();
        }
      } }) },
      "-",
      { label: "Löschen", icon: ICON_TRASH, danger: true, run: async anchor => {
        if (!(await confirmDelete(anchor, `Vorlage „${template.name}“ löschen?`))) return;
        const result = await api("DELETE", `/program/templates/${encodeURIComponent(template.id)}`);
        if (!result.ok) { toast(result.data.reason || `HTTP ${result.status}`, false); return; }
        toast(`Vorlage „${template.name}“ gelöscht`, true);
        if (TEMPLATES.selected === template.id) TEMPLATES.selected = null;
        await loadTemplates();
      } },
    ]));
    item.append(pick, menu);
    list.appendChild(item);
  }
}

async function loadTemplates() {
  const result = await api("GET", "/program/templates");
  TEMPLATES.list = result.ok && Array.isArray(result.data.templates) ? result.data.templates : [];
  if (!TEMPLATES.list.some(t => t.id === TEMPLATES.selected)) TEMPLATES.selected = TEMPLATES.list[0]?.id || null;
  renderTemplateList();
  loadPersonMapping();
  updateTemplatePreview();
}

function renderPersonMapping() {
  const list = $("tp-person-rows");
  list.replaceChildren();
  const mapping = TEMPLATES.mapping;
  $("tp-person-reset").hidden = !mapping || (!mapping.unavailable && !mapping.rows.some(row => row.point !== null));
  if (!mapping) return;
  $("tp-person-status").textContent = mapping.unavailable ? `${mapping.unavailable} gespeicherte Zuordnungen passen nicht zum aktuellen Programm.` : "";
  for (const [index, row] of mapping.rows.entries()) {
    const container = document.createElement("div");
    container.className = "tp-person-row";
    const label = document.createElement("label");
    label.textContent = `${row.time} · ${row.title}`;
    const select = document.createElement("select");
    select.className = "pf-input";
    select.id = `tp-person-row-${index}`;
    label.htmlFor = select.id;
    const addOption = (value, text) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = text;
      select.appendChild(option);
    };
    addOption("__auto", "Automatisch");
    addOption("__none", "Nicht ändern");
    for (const point of mapping.points) {
      const person = TEMPLATES.persons.find(entry => entry.id === point.id)?.person;
      addOption(point.id, person ? `${point.title} · ${person}` : point.title);
    }
    select.value = row.point === null ? "__auto" : row.point === "" ? "__none" : row.point;
    select.addEventListener("change", async () => {
      const templateId = TEMPLATES.selected;
      const value = select.value;
      const point = value === "__auto" ? null : value === "__none" ? "" : value;
      select.disabled = true;
      TEMPLATES.mappingPending++;
      $("tp-apply-btn").disabled = true;
      templateError("tp-apply-error", "");
      try {
        const result = await api("PUT", `/program/templates/${encodeURIComponent(templateId)}/person-mapping`, { row: row.key, point });
        if (!result.ok) {
          select.value = row.point === null ? "__auto" : row.point === "" ? "__none" : row.point;
          templateError("tp-apply-error", result.data.reason || `HTTP ${result.status}`);
        } else {
          row.point = point;
        }
      } finally {
        TEMPLATES.mappingPending--;
        select.disabled = false;
        if (templateId === TEMPLATES.selected && TEMPLATES.mapping === mapping) {
          $("tp-person-reset").hidden = !mapping.unavailable && !mapping.rows.some(entry => entry.point !== null);
        }
        updateTemplatePreview();
      }
    });
    container.append(label, select);
    list.appendChild(container);
  }
}

async function loadPersonMapping() {
  const templateId = TEMPLATES.selected;
  const seq = ++TEMPLATES.mappingSeq;
  TEMPLATES.mapping = null;
  $("tp-apply-btn").disabled = true;
  $("tp-person-status").textContent = "";
  renderPersonMapping();
  if (!templateId) return;
  const result = await api("GET", `/program/templates/${encodeURIComponent(templateId)}/person-mapping`);
  if (seq !== TEMPLATES.mappingSeq || templateId !== TEMPLATES.selected) return;
  if (!result.ok) {
    $("tp-person-status").textContent = result.data.reason || `HTTP ${result.status}`;
    return;
  }
  TEMPLATES.mapping = result.data;
  renderPersonMapping();
  updateTemplatePreview();
}

// The songs to apply: each line's match, or what was picked for that line.
function templateSongs() {
  return TEMPLATES.matches.map(match => {
    const picked = TEMPLATES.picked.has(match.line) ? TEMPLATES.picked.get(match.line) : match.song_id;
    return { song_id: picked && songById(picked) ? picked : null, text: match.line };
  });
}

function renderTemplateMatches() {
  const list = $("tp-matches");
  list.replaceChildren();
  if (!TEMPLATES.matches.length) {
    const empty = document.createElement("li");
    empty.className = "tp-empty";
    empty.textContent = SONG_LIST.length ? "Noch keine Lieder eingegeben." : "Bibliothek noch nicht geladen – unter „Liedanzeige“ laden.";
    list.appendChild(empty);
    return;
  }
  const songs = templateSongs();
  TEMPLATES.matches.forEach((match, i) => {
    const song = songs[i].song_id ? songById(songs[i].song_id) : null;
    const li = document.createElement("li");
    // The number was in several songbooks: the preferred one is taken (calm amber, badge);
    // a line that still needs a choice is the strong orange one.
    const defaulted = !!song && !!match.preferred_book && !TEMPLATES.picked.has(match.line);
    const undecided = !song && match.candidates.length > 0;
    li.className = "tp-match" + (song ? "" : " missing") + (defaulted ? " ambiguous" : "") + (undecided ? " choose" : "");
    const no = document.createElement("span");
    no.className = "tp-no";
    no.textContent = String(i + 1);
    const texts = document.createElement("span");
    texts.className = "tp-texts";
    const line = document.createElement("span");
    line.className = "tp-line";
    line.textContent = defaulted ? `${match.line} · Mehrdeutig – ${match.preferred_book} gewählt` : match.line;
    const found = document.createElement("span");
    found.className = "tp-song";
    found.textContent = song ? `♪ ${songLabel(song)}`
      : match.candidates.length ? "Nicht eindeutig – bitte wählen" : "Nicht gefunden – kommt als Text in den Titel";
    if (defaulted) {
      const badge = document.createElement("span");
      badge.className = "tp-badge";
      badge.textContent = match.preferred_book;
      found.prepend(badge);
    }
    texts.append(found, line);
    const choose = document.createElement("button");
    choose.type = "button";
    choose.textContent = song ? "Ändern" : "Wählen";
    choose.setAttribute("aria-label", `Lied für Zeile ${i + 1} wählen`);
    choose.addEventListener("click", () => {
      const candidates = match.candidates.map(c => songById(c.song_id)).filter(Boolean);
      openSongSearch(choose, picked => {
        TEMPLATES.picked.set(match.line, picked ? picked.id : null);
        renderTemplateMatches();
        updateTemplatePreview();
      }, true, { candidates });
    });
    li.append(no, texts, choose);
    list.appendChild(li);
  });
}

async function matchTemplateSongs() {
  const lines = $("tp-songs").value.split("\n").map(l => l.trim()).filter(Boolean).slice(0, 40);
  const seq = ++TEMPLATES.seq;
  const result = lines.length ? await api("POST", "/songs/match", { lines }) : { ok: true, data: { matches: [] } };
  if (seq !== TEMPLATES.seq) return;  // typed on meanwhile
  TEMPLATES.matches = result.ok && Array.isArray(result.data.matches) ? result.data.matches : [];
  renderTemplateMatches();
  updateTemplatePreview();
}

async function updateTemplatePreview() {
  const list = $("tp-preview");
  const template = TEMPLATES.list.find(t => t.id === TEMPLATES.selected);
  const apply = $("tp-apply-btn");
  const previewSeq = ++TEMPLATES.previewSeq;
  apply.disabled = !template || !TEMPLATES.mapping || TEMPLATES.mappingPending > 0;
  if (!template) {
    list.replaceChildren();
    $("tp-hint").textContent = "";
    return;
  }
  const songs = templateSongs();
  const seq = TEMPLATES.seq;
  const result = await api("POST", `/program/templates/${encodeURIComponent(template.id)}/apply`, { dry_run: true, songs, persons: TEMPLATES.persons });
  if (seq !== TEMPLATES.seq || previewSeq !== TEMPLATES.previewSeq || template.id !== TEMPLATES.selected) return;
  list.replaceChildren();
  if (!result.ok || !Array.isArray(result.data.rows)) {
    apply.disabled = true;
    $("tp-hint").textContent = result.data.reason || `Vorschau nicht möglich (HTTP ${result.status})`;
    return;
  }
  const unassigned = Array.isArray(result.data.unassigned) ? result.data.unassigned : [];
  const daySongs = new Set(songs.map(s => s.song_id).filter(Boolean));
  for (const row of result.data.rows) {
    const li = document.createElement("li");
    li.className = [row.song && daySongs.has(row.song) ? "song" : "", row.hidden ? "off" : ""].filter(Boolean).join(" ");
    const time = document.createElement("span");
    time.className = "tp-time";
    time.textContent = row.time;
    const title = document.createElement("span");
    title.className = "tp-title";
    title.textContent = row.title;
    if (row.person) {
      const person = document.createElement("span");
      person.className = "tp-person";
      person.textContent = ` · ${row.person}`;
      title.appendChild(person);
    }
    const song = document.createElement("span");
    song.className = "tp-psong";
    song.textContent = row.song ? `♪ ${songById(row.song)?.title || row.song}` : "";
    li.append(time, title, song);
    list.appendChild(li);
  }
  const slotCount = Number.isInteger(result.data.slots) ? result.data.slots : template.slot_count;  // the program's song rows
  const extra = Math.max(0, songs.length - slotCount);
  const empty = Math.max(0, slotCount - songs.length);
  const missing = songs.filter(s => !s.song_id).length;
  $("tp-hint").textContent = [
    extra ? `${extra} ${extra === 1 ? "Lied wird" : "Lieder werden"} nach dem letzten Liedplatz angehängt.` : "",
    empty ? `${empty} ${empty === 1 ? "Liedplatz bleibt" : "Liedplätze bleiben"} ohne Lied.` : "",
    missing ? `${missing} ohne Lied aus der Bibliothek (Text steht im Titel).` : "",
    unassigned.length ? `Ohne passenden Programmpunkt: ${unassigned.map(p => `${p.title} (${p.person})`).join(", ")}.` : "",
    result.data.mission === "spotlight" ? "Mission Spotlight: die Spotlight-Zeile wird gezeigt, der Missionsbericht ausgeblendet." : "",
    result.data.mission === "normal" ? "Missionsbericht: mit Namen gezeigt, Mission Spotlight ausgeblendet." : "",
    PROGRAM_ITEMS.length ? `Das Programm (${PROGRAM_ITEMS.length} Punkte) bleibt, wie es ist: nur Personen und Lieder werden eingetragen, keine Zeile wird gelöscht oder umbenannt.` : "",
  ].filter(Boolean).join(" ");
}

function renderTemplateRows() {
  const rows = $("tp-rows");
  rows.replaceChildren();
  $("tp-save-btn").disabled = !PROGRAM_ITEMS.length;
  if (!PROGRAM_ITEMS.length) {
    const empty = document.createElement("div");
    empty.className = "tp-empty";
    empty.textContent = "Das Programm ist leer – erst Programmpunkte anlegen.";
    rows.appendChild(empty);
    return;
  }
  for (const item of PROGRAM_ITEMS) {
    const row = document.createElement("div");
    row.className = "tp-row";
    const label = document.createElement("label");
    label.className = "compact-switch";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.dataset.slot = item.id;
    input.checked = templateSlotChecked(item, TEMPLATES.slotEdits, TEMPLATES.slotStored && TEMPLATES.slotStored.slots);
    input.addEventListener("change", () => TEMPLATES.slotEdits.set(item.id, input.checked));
    const track = document.createElement("span");
    track.className = "track";
    label.append(input, track, "Liedplatz");
    const time = document.createElement("span");
    time.className = "tp-time";
    time.textContent = item.time;
    const title = document.createElement("span");
    title.className = "tp-title";
    title.textContent = item.title;
    const song = document.createElement("span");
    song.className = "tp-psong";
    song.textContent = item.song ? `♪ ${songById(item.song)?.title || item.song}` : "";
    row.append(label, time, title, song);
    rows.appendChild(row);
  }
}

function templateError(id, message) {
  $(id).hidden = !message;
  $(id).textContent = message || "";
}

// ---- Gottesdienstablauf PDF: songs into the song lines, persons into the rows ----

function ablaufLabel(ablauf) {
  const date = ablauf.date ? new Date(`${ablauf.date}T12:00:00`).toLocaleDateString("de-DE") : "";
  return date || ablauf.filename || "PDF";
}

function useAblauf(ablauf) {
  TEMPLATES.persons = [...ablauf.points, ...(Array.isArray(ablauf.sources) ? ablauf.sources : [])]
    .map(p => ({ id: p.id, person: p.person }));
  loadPersonMapping();
  TEMPLATES.picked.clear();
  $("tp-songs").value = ablauf.songs.join("\n");
  const named = ablauf.points.filter(p => p.person).length;
  $("tp-pdf-status").textContent = `Ablauf ${ablaufLabel(ablauf)}: ${ablauf.songs.length} Lieder, ${named} Personen übernommen.`;
  matchTemplateSongs();
}

function showLastAblauf(ablauf) {
  const button = $("tp-pdf-last");
  button.hidden = !ablauf;
  if (!ablauf) return;
  button.textContent = `Zuletzt empfangen: ${ablaufLabel(ablauf)}`;
  button.onclick = () => useAblauf(ablauf);
}

async function importAblaufPdf(file) {
  $("tp-pdf-status").textContent = "PDF wird gelesen …";
  templateError("tp-apply-error", "");
  let res, data = {};
  try {
    res = await fetch(`/program/pdf?filename=${encodeURIComponent(file.name)}`, {
      method: "POST", headers: { "Content-Type": "application/pdf" }, body: await file.arrayBuffer(),
    });
    data = await res.json();
  } catch (_) {
    res = res || { ok: false, status: 0 };
  }
  if (!res.ok || !data || !data.ablauf) {
    $("tp-pdf-status").textContent = "";
    templateError("tp-apply-error", `PDF-Import: ${(data && data.reason) || (res.status ? `HTTP ${res.status}` : "Dienst nicht erreichbar")}`);
    return;
  }
  showLastAblauf(data.ablauf);
  useAblauf(data.ablauf);
}

async function loadPlannerDates() {
  const button = $("tp-planner-load");
  button.disabled = true;
  $("tp-planner-controls").hidden = true;
  templateError("tp-apply-error", "");
  $("tp-pdf-status").textContent = "PrivatePlanner wird geladen …";
  try {
    const result = await api("GET", "/program/planner");
    if (!result.ok) {
      templateError("tp-apply-error", `PrivatePlanner: ${result.data.reason || `HTTP ${result.status}`}`);
      return;
    }
    const select = $("tp-planner-date");
    select.replaceChildren();
    const dates = result.data.dates;
    if (!dates.includes(result.data.next_saturday)) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = "Kommender Samstag nicht im Dienstplan";
      option.disabled = true;
      option.selected = true;
      select.appendChild(option);
    }
    for (const day of dates) {
      const option = document.createElement("option");
      option.value = day;
      option.textContent = new Date(`${day}T12:00:00`).toLocaleDateString("de-DE");
      if (day === result.data.next_saturday) option.selected = true;
      select.appendChild(option);
    }
    $("tp-planner-controls").hidden = false;
    $("tp-planner-import").disabled = !select.value;
  } finally {
    button.disabled = false;
    $("tp-pdf-status").textContent = "";
  }
}

async function importPlanner() {
  const button = $("tp-planner-import");
  const day = $("tp-planner-date").value;
  if (!day) return;
  button.disabled = true;
  templateError("tp-apply-error", "");
  $("tp-pdf-status").textContent = "PrivatePlanner-Ablauf wird geladen …";
  try {
    const result = await api("POST", `/program/planner?day=${encodeURIComponent(day)}`, undefined, { timeout: 30000 });
    if (!result.ok || !result.data.ablauf) {
      templateError("tp-apply-error", `PrivatePlanner: ${result.data.reason || `HTTP ${result.status}`}`);
      $("tp-pdf-status").textContent = "";
      return;
    }
    showLastAblauf(result.data.ablauf);
    useAblauf(result.data.ablauf);
  } finally {
    button.disabled = false;
  }
}

async function openTemplateDialog() {
  closeSongSearch();
  TEMPLATES.mapping = null;
  TEMPLATES.mappingSeq++;
  $("tp-apply-btn").disabled = true;
  $("tp-person-status").textContent = "";
  renderPersonMapping();
  $("tp-planner-controls").hidden = true;
  templateError("tp-apply-error", "");
  templateError("tp-save-error", "");
  $("tp-songs").value = "";
  TEMPLATES.matches = [];
  TEMPLATES.picked.clear();
  TEMPLATES.persons = [];
  $("tp-pdf-status").textContent = "";
  $("template-dialog").showModal();
  const [pdf] = await Promise.all([api("GET", "/program/pdf"), loadSongs(), loadProgramItems()]);
  showLastAblauf(pdf.ok ? pdf.data.ablauf : null);
  await loadTemplates();
  $("tp-name").value = TEMPLATES.list.find(t => t.id === TEMPLATES.selected)?.name || "";
  templateTab(!TEMPLATES.list.length);
  renderTemplateMatches();
}

$("program-template-btn").addEventListener("click", openTemplateDialog);
$("tp-person-reset").addEventListener("click", async event => {
  const templateId = TEMPLATES.selected;
  if (!templateId || !(await confirmDelete(event.currentTarget, "Alle Personenzuordnungen dieser Vorlage zurücksetzen?", "Zurücksetzen"))) return;
  TEMPLATES.mappingPending++;
  $("tp-apply-btn").disabled = true;
  try {
    const result = await api("DELETE", `/program/templates/${encodeURIComponent(templateId)}/person-mapping`);
    if (!result.ok) templateError("tp-apply-error", result.data.reason || `HTTP ${result.status}`);
    else if (templateId === TEMPLATES.selected) await loadPersonMapping();
  } finally {
    TEMPLATES.mappingPending--;
    updateTemplatePreview();
  }
});
$("tp-planner-load").addEventListener("click", loadPlannerDates);
$("tp-planner-import").addEventListener("click", importPlanner);
$("tp-planner-date").addEventListener("change", event => {
  $("tp-planner-import").disabled = !event.currentTarget.value;
});
$("tp-pdf-btn").addEventListener("click", () => $("tp-pdf-file").click());
$("tp-pdf-file").addEventListener("change", event => {
  const file = event.currentTarget.files[0];
  event.currentTarget.value = "";
  if (file) importAblaufPdf(file);
});
$("tp-tab-apply").addEventListener("click", () => templateTab(false));
$("tp-tab-save").addEventListener("click", () => templateTab(true));
$("template-dialog").querySelectorAll(".tp-close").forEach(b => b.addEventListener("click", () => $("template-dialog").close()));
$("template-dialog").addEventListener("close", () => {
  closeSongSearch();
  TEMPLATES.slotEdits.clear();  // not saved: the stored choice counts next time
});
$("template-dialog").addEventListener("scroll", closeSongSearch);
$("tp-songs").addEventListener("input", () => {
  clearTimeout(TEMPLATES.timer);
  TEMPLATES.timer = setTimeout(matchTemplateSongs, 250);
});
$("tp-add-song").addEventListener("click", event => {
  openSongSearch(event.currentTarget, song => {
    const area = $("tp-songs");
    const text = area.value.replace(/\s+$/, "");
    area.value = (text ? text + "\n" : "") + song.title;
    TEMPLATES.picked.set(song.title, song.id);
    matchTemplateSongs();
  }, false);
});
$("tp-apply-btn").addEventListener("click", async event => {
  const button = event.currentTarget;
  const template = TEMPLATES.list.find(t => t.id === TEMPLATES.selected);
  if (!template) return;
  // The same question as every other replace or delete: at the key, "Ersetzen" to go on.
  if (PROGRAM_ITEMS.length && !(await confirmDelete(button,
    `Den Ablauf (Personen und Lieder) ins aktuelle Programm (${PROGRAM_ITEMS.length} Punkte) übernehmen? Zeilen, Reihenfolge und alle Einstellungen bleiben; nichts wird gelöscht.`, "Übernehmen"))) return;
  button.disabled = true;
  try {
    const result = await api("POST", `/program/templates/${encodeURIComponent(template.id)}/apply`, { songs: templateSongs(), persons: TEMPLATES.persons });
    if (!result.ok || result.data.ok === false) {
      templateError("tp-apply-error", result.data.reason || `HTTP ${result.status}`);
      return;
    }
    $("template-dialog").close();
    toast(`Vorlage „${template.name}“ angewendet: ${result.data.items.length} Programmpunkte`, true);
    for (const warning of result.data.warnings || []) toast(`${warning.title}: ${warning.reason}`, false);
    await loadProgramItems();
  } finally {
    button.disabled = false;
  }
});
$("tp-save-btn").addEventListener("click", () => saveTemplate(false));
async function saveTemplate(replace) {
  const button = $("tp-save-btn");
  const name = $("tp-name").value.trim();
  if (!name) { templateError("tp-save-error", "Bitte einen Namen eingeben."); $("tp-name").focus(); return; }
  const slots = [...$("tp-rows").querySelectorAll("input[data-slot]:checked")].map(input => input.dataset.slot);
  button.disabled = true;
  try {
    const result = await api("POST", "/program/templates", { name, slots, replace });
    if (result.status === 409) {
      button.disabled = false;
      if (await confirmDelete(button, `Es gibt schon eine Vorlage „${name}“. Durch das aktuelle Programm ersetzen?`, "Ersetzen")) {
        await saveTemplate(true);
      }
      return;
    }
    if (!result.ok || result.data.ok === false) {
      templateError("tp-save-error", result.data.reason || `HTTP ${result.status}`);
      return;
    }
    templateError("tp-save-error", "");
    toast(`Vorlage „${result.data.template.name}“ gespeichert (${result.data.template.slot_count} Liedplätze)`, true);
    TEMPLATES.selected = result.data.template.id;
    TEMPLATES.slotEdits.clear();  // stored with the template now
    TEMPLATES.slotStored = null;
    await loadTemplates();
    templateTab(false);
  } finally {
    button.disabled = false;
  }
}
$("tp-name").addEventListener("input", () => {
  templateError("tp-save-error", "");
  // Another template's name: its stored choice (switched rows stay as switched).
  clearTimeout(TEMPLATES.slotTimer);
  TEMPLATES.slotTimer = setTimeout(loadTemplateSlots, 300);
});
