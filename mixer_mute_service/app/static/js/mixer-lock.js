// Mixer Mute Service UI (mixer-lock.js): why the mixer keys are locked, in German, the state of a mute group and of OBS.
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.
//
// Everything here only reads the state the service reported (GET /state);
// nothing is sent. The service checks every command again (app/safety.py,
// app/controller.py): a lock shown here only saves the request and says why.
// Pure functions (tests/test_ui_mixer_lock.py).

// The service's reasons (app/safety.py, app/controller.py, app/native_controls.py,
// js/core.js) for the technician. Unknown reasons are shown as they are.
const MIXER_REASON_TEXTS = [
  [/^service disabled \(panic\)$/, "Panic: Senden gesperrt"],
  [/^no mixer connection$|^no live mixer session$/, "keine Verbindung zum Pult"],
  [/link stale/, "keine aktuellen Pult-Daten"],
  [/^fader value predates current session$/, "Faderwert von vor dem Neuverbinden"],
  [/^mute state predates current session$/, "Mute-Status von vor dem Neuverbinden"],
  [/^fader value stale$/, "Faderwert zu alt"],
  [/^mute state stale$/, "Mute-Status zu alt"],
  [/^no fader value known$/, "Faderwert unbekannt"],
  [/^invalid fader value$/, "Faderwert ungültig"],
  [/^invalid fader_hex$/, "gespeicherter Faderwert ungültig"],
  [/^solo state unknown$/, "Solo-Status unbekannt"],
  [/^mute state unknown$/, "Mute-Status unbekannt"],
  [/^invalid channel$/, "Kanal gibt es nicht"],
  [/^unsafe group operation$/, "nicht jeder Kanal sicher, nichts gesendet"],
  [/^unknown group$/, "Gruppe unbekannt"],
  [/^superseded$/, "durch einen neueren Befehl ersetzt"],
  [/^send failed\b/, "Senden fehlgeschlagen"],
  [/^service unreachable$/, "Dienst nicht erreichbar"],
  [/^service did not answer in time$/, "Dienst antwortet nicht"],
  [/^VISCA camera \S+ unreachable/, "Kamera nicht erreichbar"],
  [/^OBS (did not answer in time|connection closed|did not name its program scene|unreachable)|^OBS.*not reachable|^OBS WebSocket unavailable/i, "OBS nicht erreichbar"],
  [/^OBS WebSocket (password is required|identification failed)/, "OBS: Passwort fehlt oder ist falsch"],
  [/^Beamer (unreachable|did not answer in time|HTTP control unavailable)/, "Beamer nicht erreichbar"],
];

function mixerReasonText(reason) {
  const text = String(reason || "");
  for (const [pattern, german] of MIXER_REASON_TEXTS) if (pattern.test(text)) return german;
  return text;
}

// "ch3: mute state unknown, ch4: …" of a refused group command, in German.
function mixerReasonDetails(details) {
  if (!Array.isArray(details) || !details.length) return "";
  return details.map(d => `Kanal ${d.channel}: ${mixerReasonText(d.reason)}`).join(", ");
}

// Nothing reaches the mixer at all right now, or null. stale: the service
// itself did not answer the last poll (the page shows its last state).
function mixerLock(state, stale) {
  if (stale) {
    return { kind: "service", text: "Dienst nicht erreichbar", reason: "Dienst nicht erreichbar",
      detail: "Zu sehen ist der letzte bekannte Stand. Es wird nichts gesendet." };
  }
  if (!state || state.enabled === false) {
    return { kind: "panic", text: "Panic: Senden an das Pult gesperrt", reason: "Panic aktiv",
      detail: "Mute, Solo und Fader senden nichts, bis oben „Senden ein“ gedrückt wird." };
  }
  if (!state.mixer_connected) {
    return { kind: "offline", text: "Keine Verbindung zum Pult", reason: "keine Verbindung zum Pult",
      detail: "Die Werte sind von vor der Trennung und können am Pult inzwischen anders sein. Gesperrt, bis das Pult wieder Daten schickt." };
  }
  if (state.block_reason) {
    const reason = mixerReasonText(state.block_reason);
    return { kind: "offline", text: reason.replace(/^./, c => c.toUpperCase()), reason,
      detail: "Das Pult antwortet nicht. Gesperrt, bis es wieder Daten schickt." };
  }
  // Every channel locked (e.g. right after a reconnect, before the console's
  // first state arrives): one line, not a list. perChannel: each strip keeps
  // its own reason (channelLockReason), only the banner sums them up.
  const reasons = Object.values(state.channels || {}).map(c => c.block_reason);
  if (reasons.length > 1 && reasons.every(Boolean)) {
    const texts = [...new Set(reasons.map(mixerReasonText))];
    if (texts.length === 1) {
      return { kind: "offline", perChannel: true, text: "Alle Kanäle gesperrt", reason: texts[0],
        detail: `${texts[0].replace(/^./, c => c.toUpperCase())}. Gesperrt, bis das Pult sie wieder meldet.` };
    }
    return { kind: "offline", perChannel: true, text: "Alle Kanäle gesperrt (verschiedene Gründe)", reason: null,
      detail: `${texts.join(", ").replace(/^./, c => c.toUpperCase())}. Gesperrt, bis das Pult sie wieder meldet.` };
  }
  return null;
}

// Why a toggle or fader move of one channel would not be sent, in German, or
// null. The service's own reason when it gives one (block_reason), else the
// checks an older service allows.
function channelLockReason(state, ch, stale = false) {
  const lock = mixerLock(state, stale);
  if (lock && !lock.perChannel) return lock.reason;
  const c = state.channels && state.channels[ch];
  if (!c) return "Kanal unbekannt";
  if (c.block_reason) return mixerReasonText(c.block_reason);
  if (c.fader_value === null || c.fader_value === undefined) return "Faderwert unbekannt";
  if (c.muted === null || c.muted === undefined) return "Mute-Status unbekannt";
  if (c.block_reason === undefined && !c.safe) return "Kanal unsicher";
  return null;
}

// Channels locked on their own (not by a lock of everything): [{ch, reason}].
function lockedChannels(state, stale = false) {
  if (mixerLock(state, stale)) return [];
  return Object.keys((state && state.channels) || {}).map(Number).sort((a, b) => a - b)
    .map(ch => ({ ch, reason: channelLockReason(state, ch) }))
    .filter(entry => entry.reason);
}

// Groups and solo never switch the main output, and never mute an "Immer an" channel.
function channelProtected(c) {
  return !!(c && (c.always_on || c.main_output));
}

// What a mute group's keys show: muted (all / some / none of its switchable
// channels seen muted), soloed (all of the group's channels open and every
// other switchable channel muted), and the channels that would block each
// key. The same commands as groups.js sends: Mute mutes the group's channels
// not seen muted, never an "Immer an" channel or the main output; Solo mutes
// every other channel not seen muted (except "Immer an" and the main output)
// and unmutes the group's channels not seen open ("Immer an" included, the
// main output not). A channel needing no command blocks nothing.
// unknown: the shown state may be old (service or mixer gone, reconnected).
function groupKeyState(state, channels, stale = false) {
  const chans = (state && state.channels) || {};
  const own = channels.map(Number).filter(ch => !channelProtected(chans[ch]));
  const soloOwn = channels.map(Number).filter(ch => !(chans[ch] && chans[ch].main_output));
  const muted = own.filter(ch => chans[ch] && chans[ch].muted === true).length;
  const inGroup = new Set(channels.map(Number));
  const others = Object.keys(chans).map(Number).sort((a, b) => a - b)
    .filter(ch => !inGroup.has(ch) && !channelProtected(chans[ch]));
  const soloed = soloOwn.length > 0 && soloOwn.every(ch => chans[ch] && chans[ch].muted === false)
    && others.every(ch => chans[ch].muted === true);
  const lock = mixerLock(state, stale);
  const blocking = (list, skip) => lock ? [] : list
    .filter(ch => !(chans[ch] && chans[ch].muted === skip))
    .map(ch => ({ ch, reason: channelLockReason(state, ch) }))
    .filter(entry => entry.reason);
  const muteLocked = blocking(own, true);
  const soloLocked = blocking(others, true).concat(blocking(soloOwn, false))
    .sort((a, b) => a.ch - b.ch);
  return {
    total: own.length, muted,
    all: own.length > 0 && muted === own.length,
    soloed, lock, muteLocked, soloLocked,
    unknown: !!lock && lock.kind !== "panic",
  };
}

// ---- OBS: what its keys can tell ------------------------------------------
// GET /obs/status: {ok, program, preview, reason}; null when the service
// itself did not answer.

// A short line where OBS keys are, while OBS does not answer: a key without
// colour would otherwise read as "not on air". "" while OBS answers.
function obsHealthText(status) {
  if (!status || status.ok !== false) return "";
  const reason = mixerReasonText(status.reason || "");
  const what = /^OBS\b/.test(reason) ? reason : `OBS: ${reason || "Fehler"}`;
  return `${what} – was live ist, ist unbekannt`;
}

// "live" (on air), "preview" (studio mode preview), "unknown" (OBS does not
// answer) or null for one scene.
function obsSceneState(status, scene) {
  if (!scene) return null;
  if (!status || status.ok !== true) return status && status.ok === false ? "unknown" : null;
  if (status.program === scene) return "live";
  if (status.preview === scene) return "preview";
  return null;
}

// ---- Banners at the top of Channels and Mute Gruppen -----------------------
// Locked as a whole (panic, no connection, service gone): one line with the
// reason in both sections. Single channels locked: listed in Channels (a view
// may hide the strip); each group says it on its own card.

// Seconds since the newest value the page has from the mixer, or null.
function mixerDataAge(state) {
  const ages = Object.values((state && state.channels) || {})
    .flatMap(c => [c.fader_age_seconds, c.mute_age_seconds])
    .filter(a => typeof a === "number");
  return ages.length ? Math.min(...ages) : null;
}

const MIXER_LOCK_LIST_MAX = 3;

function mixerLockHtml(state, stale, withChannels) {
  const lock = mixerLock(state, stale);
  if (lock) {
    const age = lock.kind === "panic" ? null : mixerDataAge(state);
    const when = age === null ? "" : ` Letzte Pult-Daten ${fmtAge(age)}.`;
    return { kind: lock.kind, html: `<strong class="mixer-lock-title">${escapeHtml(lock.text)}</strong>`
      + `<span class="mixer-lock-detail">${escapeHtml(lock.detail + when)}</span>` };
  }
  const locked = withChannels ? lockedChannels(state, stale) : [];
  if (!locked.length) return null;
  const chans = state.channels || {};
  const shown = locked.slice(0, MIXER_LOCK_LIST_MAX).map(({ ch, reason }) => {
    const name = getChannelDisplayName(ch, chans[ch] && chans[ch].name);
    return `CH ${ch} ${escapeHtml(name)}: ${escapeHtml(reason)}`;
  });
  const more = locked.length - shown.length;
  const title = locked.length === 1 ? "1 Kanal gesperrt" : `${locked.length} Kanäle gesperrt`;
  return { kind: "channels", html: `<strong class="mixer-lock-title">${title}</strong>`
    + `<span class="mixer-lock-detail">${shown.join(" · ")}${more > 0 ? ` · und ${more} weitere` : ""}. Mute und Fader dieser Kanäle senden nichts, bis das Pult sie wieder sicher meldet.</span>` };
}

function renderMixerLockBox(box, banner) {
  const key = banner ? banner.kind + banner.html : "";
  if (box.dataset.key === key) return;
  box.dataset.key = key;
  box.hidden = !banner;
  box.dataset.kind = banner ? banner.kind : "";
  box.innerHTML = banner ? banner.html : "";
}

function renderMixerLock() {
  const state = LAST_STATE;
  renderMixerLockBox($("channels-lock"), mixerLockHtml(state, STATE_STALE, true));
  renderMixerLockBox($("groups-lock"), mixerLockHtml(state, STATE_STALE, false));
  const lock = mixerLock(state, STATE_STALE);
  // The shown values may be old: dimmed, as while the service is gone.
  $("channels").classList.toggle("offline", !!lock && lock.kind === "offline");
}
