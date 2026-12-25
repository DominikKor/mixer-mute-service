// Phone remote (remote-songs.html): page through the song on screen, nothing else.
// The token comes from the QR code's URL (#t=...) and goes with every request
// (X-Remote-Token); the service answers only the song state and the two steps
// (app/song_remote.py). Weiter goes up to black after the last slide and stops;
// the next program row stays with the main page. Every step names the state it
// steps from ("expected_step"): a tap that another device beat is refused and
// the page just shows the new state, so no slide is skipped. A tap shows its
// slide at once and is sent meanwhile; quick taps are sent one after the
// other, and when one is refused the ones after it are dropped. Once the program
// runs a row that is not this song, the service says "ended" (no steps).

const RM = {
  token: new URLSearchParams(location.hash.slice(1)).get("t") || "",
  state: null,          // the last answer: {song_id, slide, blank, slide_count, step_key, at_start, at_end, ended, settings}
  song: null,           // the live song (kept while the poll says "song_unchanged")
  queue: [],            // taps shown but not sent yet: {direction, from, to} (step keys)
  sent: null,           // the tap on its way
  base: null,           // the state before the first of them: back to it without an answer
  steps: 0,             // counts the step answers: a poll sent before one is dropped
  timer: null,
  revoked: false,
  refusal: "",          // why the code was refused: "expired" or "token"
  offline: false,
  wakeLock: null,
};
const RM_POLL_MS = 1000;
const RM_TIMEOUT_MS = 4000;
const RM_QUEUE_MAX = 4;   // taps on their way; more are not taken
const RM_NEXT = 4;   // next slides drawn
const rm$ = id => document.getElementById(id);

async function rmFetch(method, path, body) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), RM_TIMEOUT_MS);
  const opt = { method, headers: { "X-Remote-Token": RM.token }, signal: ctrl.signal, cache: "no-store" };
  if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  try {
    const res = await fetch(path, opt);
    let data = {};
    try { data = await res.json(); } catch (_) {}
    return { ok: res.ok, status: res.status, data: data && typeof data === "object" ? data : {} };
  } catch (_) {
    return { ok: false, status: 0, data: {} };
  } finally {
    clearTimeout(timer);
  }
}

// An answer with the song state (poll, step, refused step): shown.
function rmTake(data) {
  if (!data || !("step_key" in data)) return;
  if (data.song) RM.song = data.song;
  else if (!data.song_unchanged) RM.song = null;
  RM.state = data;
  rmRender();
}

function rmMessage(text, kind = "") {
  const el = rm$("rm-msg");
  el.hidden = !text;
  el.textContent = text || "";
  el.className = `rm-msg ${kind}`;
}

function rmRefused(data) {
  RM.revoked = true;
  RM.refusal = data && data.code === "expired" ? "expired" : "token";
  RM.state = null;
  RM.song = null;
  clearTimeout(RM.timer);
  rmRender();
}

async function rmPoll() {
  clearTimeout(RM.timer);
  if (RM.revoked) return;
  if (document.hidden) return;   // asleep: polled again on wake (visibilitychange)
  const steps = RM.steps;
  const have = RM.song && RM.state && RM.state.song_id ? `?have=${encodeURIComponent(RM.state.song_id)}&rev=${RM.song.layout_rev || 0}` : "";
  const result = await rmFetch("GET", `/remote/api/songs/state${have}`);
  if (result.status === 401) { rmRefused(result.data); return; }
  RM.offline = result.status === 0 || result.status >= 500;
  if (result.ok && steps === RM.steps && !rmPending()) rmTake(result.data);
  else rmRender();
  if (!RM.revoked && !document.hidden) RM.timer = setTimeout(rmPoll, RM_POLL_MS);
}

function rmPulse(button) {
  button.classList.remove("pulse");
  void button.offsetWidth;   // restart the animation
  button.classList.add("pulse");
  if (navigator.vibrate) { try { navigator.vibrate(12); } catch (_) {} }
}

function rmPending() { return !!RM.sent || RM.queue.length > 0; }

// The state after a tap, as the service steps (remote_song_step, app/songs.py).
function rmAhead(s, direction) {
  const last = s.slide_count - 1;
  let slide = s.slide, blank = false;
  if (direction === "next") {
    if (!s.blank && slide >= last) blank = true;
    else if (!s.blank) slide += 1;
  } else if (!s.blank) slide = Math.max(0, slide - 1);
  return { ...s, slide, blank, step_key: `song:${s.song_id}:${slide}:${blank ? 1 : 0}`,
    at_start: !blank && slide <= 0, at_end: blank && slide >= last };
}

function rmStep(direction) {
  const s = RM.state;
  if (RM.revoked || !s || !s.step_key) return;
  if (direction === "next" ? s.at_end : s.at_start) return;
  if (RM.queue.length + (RM.sent ? 1 : 0) >= RM_QUEUE_MAX) return;
  rmPulse(rm$(direction === "next" ? "rm-weiter" : "rm-prev"));
  if (!rmPending()) RM.base = s;
  RM.state = rmAhead(s, direction);
  RM.queue.push({ direction, from: s.step_key, to: RM.state.step_key });
  RM.steps++;
  rmSend();
  rmRender();
}

async function rmSend() {
  if (RM.sent) return;
  while (RM.queue.length) {
    const tap = RM.sent = RM.queue.shift();
    const result = await rmFetch("POST", `/remote/api/songs/${tap.direction === "next" ? "next" : "prev"}`, { expected_step: tap.from });
    RM.sent = null;
    RM.steps++;
    if (result.status === 401) { RM.queue = []; rmRefused(result.data); return; }
    RM.offline = result.status === 0;
    const dropped = (!result.ok || result.data.step_key !== tap.to) && RM.queue.length > 0;
    if (dropped) RM.queue = [];   // not where the later taps went on from (all are steps: the phone has no black or off)
    rmAnswerMessage(result);
    if (dropped && (result.ok || result.data.code === "stale")) rmMessage("Jemand war schneller – bitte nochmal tippen.", "warn");
    // More on the way: the phone stays at the slide of the last tap.
    if ("step_key" in result.data) RM.base = result.data;
    if (!RM.queue.length) rmTake(RM.base);
  }
  rmRender();
  rmPoll();   // also puts the slide right that got no answer
}

function rmAnswerMessage(result) {
  const code = result.data.code;
  if (result.ok) {
    rmMessage(result.data.screens_failed ? "Ein Liedbildschirm hat nicht geantwortet." : "", "warn");
  } else if (code === "stale" || code === "ended" || code === "no_song") {
    rmMessage("");   // someone else stepped first, or the song is over: just the new state
  } else if (code === "screens") {
    rmMessage("Liedfenster nicht erreichbar – bitte am Hauptbildschirm prüfen.", "err");
  } else if (result.status === 0) {
    rmMessage("Keine Verbindung – nochmal tippen.", "err");
  } else {
    rmMessage("Ging nicht – bitte nochmal tippen.", "err");
  }
}

// "Titelfolie · 1 / 9", "Folie 4 / 9": the position as the main page counts it.
function rmSlideName(song, index, count) {
  const slide = songDisplaySlides(song, RM.state.settings)[index];
  return slide && slide.title_slide ? `Titelfolie · 1 / ${count}` : `Folie ${index + 1} / ${count}`;
}

function rmThumb(content) {
  const wrap = document.createElement("div");
  wrap.className = "rm-thumb";
  const box = document.createElement("div");
  box.className = "slide-box";
  wrap.appendChild(box);
  rm$("rm-next").appendChild(wrap);
  if (content === null) {
    box.classList.add("rm-black");
    box.style.background = "#000";
  } else {
    renderSlide(box, content, RM.state.settings);
  }
}

function rmRender() {
  const s = RM.state, song = RM.song;
  const live = !!(s && s.song_id && song);
  const main = rm$("rm");
  main.classList.toggle("idle", !live);
  rm$("rm-link").className = `rm-link ${RM.revoked || !RM.token ? "" : RM.offline ? "off" : "on"}`;
  if (RM.revoked || !RM.token) {
    rm$("rm-title").textContent = "Fernbedienung";
    rm$("rm-pos").textContent = "";
    const expired = RM.refusal === "expired";
    rm$("rm-idle-title").textContent = expired ? "Code abgelaufen" : "Code nicht gültig";
    rm$("rm-idle-text").textContent = expired
      ? "Code abgelaufen – neuen QR-Code scannen (am Hauptbildschirm: Liedanzeige → Handy)."
      : "Dieser QR-Code gilt nicht (mehr). Bitte den aktuellen QR-Code am Hauptbildschirm scannen.";
    main.classList.add("idle", "refused");
  } else {
    main.classList.remove("refused");
    const ended = !!(s && s.ended);
    rm$("rm-idle-title").textContent = RM.offline && !s ? "Keine Verbindung" : ended ? "Lied beendet" : "Kein Lied ausgewählt";
    rm$("rm-idle-text").textContent = RM.offline && !s
      ? "Der Streaming-PC antwortet nicht. Ist das Handy im WLAN der Kirche?"
      : ended ? "Lied beendet – warte auf das nächste. Es erscheint hier von selbst."
      : "Sobald ein Lied auf dem Bildschirm ist, erscheint es hier.";
  }
  if (RM.offline && s) rmMessage("Keine Verbindung – versuche es weiter…", "err");
  else if (!RM.offline && rm$("rm-msg").textContent.startsWith("Keine Verbindung")) rmMessage("");
  const prev = rm$("rm-prev"), weiter = rm$("rm-weiter");
  if (!live) {
    if (!RM.revoked && RM.token) { rm$("rm-title").textContent = "Lied-Fernbedienung"; rm$("rm-pos").textContent = ""; }
    prev.disabled = weiter.disabled = true;
    rm$("rm-weiter-sub").textContent = "";
    rm$("rm-next").replaceChildren();
    return;
  }
  const settings = s.settings;
  const last = s.slide_count - 1;
  rm$("rm-title").textContent = song.title || "Lied";
  rm$("rm-pos").textContent = s.at_end ? `Schwarz · Ende des Liedes`
    : s.blank ? `Schwarz · danach ${rmSlideName(song, s.slide, s.slide_count)}`
    : rmSlideName(song, s.slide, s.slide_count);
  const box = rm$("rm-preview");
  box.classList.toggle("blank", !!s.blank);
  renderLiveSlide(box, s.blank ? { blank: true } : songSlide(song, s.slide, settings), settings);
  // The next slides: from black the slide it hid, after the last one black.
  // Drawn again for another slide, song, look or size, not at every poll.
  const next = rm$("rm-next");
  const size = slideBoxSize(box);
  const sig = JSON.stringify([s.step_key, s.slide_count, song.layout_rev || 0, settings, size.w, size.h]);
  const same = next.dataset.sig === sig && next.childElementCount > 0;
  next.dataset.sig = sig;
  if (!same) next.replaceChildren();
  if (same) {
    // as drawn
  } else if (s.at_end) {
    const end = document.createElement("div");
    end.className = "rm-end";
    end.textContent = "Ende des Liedes – weiter geht es am Hauptbildschirm.";
    next.appendChild(end);
  } else {
    const first = s.blank ? s.slide : s.slide + 1;
    // Up to four (the page shows as many as fit: css/remote-songs.css), black after the last slide.
    for (let i = first; i <= Math.min(last, first + RM_NEXT - 1); i++) rmThumb(songSlide(song, i, settings));
    if (last - first < RM_NEXT - 1) rmThumb(null);
  }
  const offline = RM.offline;
  prev.disabled = offline || s.at_start;
  weiter.disabled = offline || s.at_end;
  weiter.classList.toggle("ended", !!s.at_end);
  rm$("rm-weiter-sub").textContent = s.at_end ? "Ende" : !s.blank && s.slide >= last ? "dann schwarz" : "";
}

// The screen stays on while the page is shown (where the browser allows it).
async function rmKeepAwake() {
  if (!("wakeLock" in navigator) || document.hidden || RM.revoked) return;
  try { RM.wakeLock = await navigator.wakeLock.request("screen"); } catch (_) {}
}

rm$("rm-weiter").addEventListener("click", () => rmStep("next"));
rm$("rm-prev").addEventListener("click", () => rmStep("back"));
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) { rmPoll(); rmKeepAwake(); }
});
window.addEventListener("pageshow", () => rmPoll());
window.addEventListener("online", () => rmPoll());
window.addEventListener("hashchange", () => {
  RM.token = new URLSearchParams(location.hash.slice(1)).get("t") || "";
  RM.revoked = false;
  rmPoll();
});
new ResizeObserver(() => { if (RM.state && RM.song) rmRender(); }).observe(rm$("rm-preview"));

if (RM.token) { rmPoll(); rmKeepAwake(); } else rmRender();
