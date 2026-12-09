// Mixer Mute Service UI (dialogs.js): Delete confirmation popup.
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.

// ---- Delete confirmation -------------------------------------------------
// Instead of the browser's confirm() box, the delete key grows into a small
// popup at its own position: the question, "Abbrechen" and "Löschen". The
// popup lives on <body>, so lists that re-render every second cannot remove
// it, and scrolls with the page. Asked from inside an open modal dialog
// (e.g. "Ersetzen" in the channel settings), it lives in that dialog instead:
// a modal dialog sits in the browser's top layer, above everything else on
// the page, and leaves the rest of the page unclickable. A click elsewhere, Escape or a change of the
// window width (iPad turned) cancels; height-only resizes (Safari's address
// bar) do not.
let DELETE_CONFIRM = null;

function closeDeleteConfirm(confirmed) {
  const state = DELETE_CONFIRM;
  if (!state) return;
  DELETE_CONFIRM = null;
  document.removeEventListener("pointerdown", state.onOutside, true);
  document.removeEventListener("keydown", state.onKey, true);
  window.removeEventListener("resize", state.onResize);
  state.pop.remove();
  if (state.anchor.isConnected) state.anchor.focus({ preventScroll: true });
  state.resolve(confirmed);
}

// Resolves true when "Löschen" is pressed, false otherwise.
function confirmDelete(anchor, question, okLabel = "Löschen") {
  closeDeleteConfirm(false);
  // An entry of a "⋮" menu (open or already closed): ask at the menu's key,
  // which stays where it is when the menu goes.
  const menu = anchor && anchor.closest(".tile-menu");
  if (menu && menu._trigger && menu._trigger.isConnected) anchor = menu._trigger;
  return new Promise(resolve => {
    const pop = document.createElement("div");
    pop.className = "delete-confirm";
    pop.setAttribute("role", "alertdialog");
    const text = document.createElement("div");
    text.className = "delete-confirm-text";
    text.id = "delete-confirm-text";
    text.textContent = question;
    pop.setAttribute("aria-labelledby", text.id);
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.textContent = "Abbrechen";
    const ok = document.createElement("button");
    ok.type = "button";
    ok.className = "key-mute";
    ok.textContent = okLabel;
    const actions = document.createElement("div");
    actions.className = "delete-confirm-actions";
    actions.append(cancel, ok);
    pop.append(text, actions);
    const dialog = anchor.closest("dialog[open]");
    // A key of the sticky header ("Alles aus"): just below the header, fixed
    // like it. The popup lies under the header, so Panic stays on top.
    const header = !dialog && anchor.closest("header");
    // In a dialog: fixed to the window, so the dialog's own scrolling or
    // clipping cannot hide it.
    if (dialog || header) pop.style.position = "fixed";
    (dialog || document.body).appendChild(pop);
    // The dialog closed meanwhile: the question goes with it.
    if (dialog) dialog.addEventListener("close", () => {
      if (DELETE_CONFIRM && DELETE_CONFIRM.pop === pop) closeDeleteConfirm(false);
    }, { once: true });

    // Right edge and top on the delete key (it ends its row), kept on screen.
    const r = anchor.getBoundingClientRect();
    const w = pop.offsetWidth, h = pop.offsetHeight, margin = 8;
    const left = Math.min(Math.max(margin, r.right - w), innerWidth - w - margin);
    const below = header ? header.getBoundingClientRect().bottom + 6 : margin;
    const top = Math.min(Math.max(below, r.top), innerHeight - h - margin);
    const fixed = dialog || header;
    pop.style.left = `${left + (fixed ? 0 : scrollX)}px`;
    pop.style.top = `${top + (fixed ? 0 : scrollY)}px`;
    // Start at the key's size and place, then grow into the popup.
    pop.style.transformOrigin = `${r.left + r.width / 2 - left}px ${r.top + r.height / 2 - top}px`;
    pop.style.transform = `scale(${Math.max(r.width / w, .1)}, ${Math.max(r.height / h, .1)})`;
    pop.style.opacity = "0.4";
    pop.getBoundingClientRect();
    pop.style.transform = "none";
    pop.style.opacity = "1";

    const state = {
      pop, anchor, resolve,
      onOutside: (e) => { if (!pop.contains(e.target)) closeDeleteConfirm(false); },
      onKey: (e) => { if (e.key === "Escape") { e.preventDefault(); closeDeleteConfirm(false); } },
      width: innerWidth,
      onResize: () => { if (innerWidth !== state.width) closeDeleteConfirm(false); },
    };
    DELETE_CONFIRM = state;
    cancel.addEventListener("click", () => closeDeleteConfirm(false));
    ok.addEventListener("click", () => closeDeleteConfirm(true));
    document.addEventListener("pointerdown", state.onOutside, true);
    document.addEventListener("keydown", state.onKey, true);
    window.addEventListener("resize", state.onResize);
    cancel.focus({ preventScroll: true });
  });
}

// ---- Service messages in German ------------------------------------------------
// The service answers a refused edit with an English "reason" (it is also in
// the logs and the API docs). The editors show it as a sentence the person
// can act on: reasonText() maps the known ones, anything else is shown as it
// is. failText(result) is the text for a failed api() answer.
const REASON_TEXTS = [
  [/^title must (?:contain|have) 1 to (\d+) characters$/i, m => `Bitte einen Titel eingeben (höchstens ${m[1]} Zeichen).`],
  [/^title must not be empty$/i, () => "Bitte einen Namen eingeben."],
  [/^title is too long \(max (\d+) characters\)$/i, m => `Der Name ist zu lang (höchstens ${m[1]} Zeichen).`],
  [/^time must use HH:MM$/i, () => "Uhrzeit bitte als HH:MM eingeben, z. B. 10:30."],
  [/^person must be at most (\d+) characters$/i, m => `Person: höchstens ${m[1]} Zeichen.`],
  [/^template name must contain 1 to (\d+) characters$/i, m => `Bitte einen Namen für die Vorlage eingeben (höchstens ${m[1]} Zeichen).`],
  [/^name must contain 1 to (\d+) characters$/i, m => `Bitte einen Namen eingeben (höchstens ${m[1]} Zeichen).`],
  [/^(?:category name|button label) must be 1 to (\d+) characters$/i, m => `Bitte einen Namen eingeben (höchstens ${m[1]} Zeichen).`],
  [/^invalid control button target$/i, () => "Bitte ein Ziel für die Taste wählen."],
  [/no song library folder configured/i, () => "Der Ordner der Liederbibliothek ist noch nicht eingetragen: in der Liedanzeige unter „Einstellungen…“ eintragen."],
  [/a song file with this name already exists/i, () => "Ein Lied mit diesem Titel gibt es schon in der Bibliothek. Bitte den Titel ändern."],
  [/^path must be an absolute Windows path/i, () => "Pfad: vollständiger Windows-Pfad, z. B. C:\\Ordner\\Datei.png"],
  [/^file path must be a full path on the target PC, a web link or a YouTube link$/i,
    () => "Pfad: vollständiger Windows-Pfad, Webadresse (https://…) oder YouTube-Link."],
  [/^programs must be on the target PC, not on a network share$/i,
    () => "Programme müssen auf dem Ziel-PC liegen, nicht auf einer Netzwerkfreigabe."],
  [/^a program path must point to an \.exe file$/i, () => "Ein Programm muss auf eine .exe zeigen."],
  [/^desktop profile already exists/i, () => "Einen Action Button mit dieser ID gibt es schon."],
  [/^unknown group$/i, () => "Diese Mute Gruppe gibt es nicht (mehr)."],
  [/^unknown program item$/i, () => "Den Programmpunkt gibt es nicht mehr (in einem anderen Fenster gelöscht?)."],
  [/display agent unavailable|agent .*unavailable|timed? ?out|no answer/i, () => "Der Anzeige-PC antwortet nicht. Läuft der Display-Dienst?"],
  [/^HTTP 413$/, () => "Die Datei ist zu groß."],
  [/^HTTP (5\d\d)$/, m => `Der Dienst meldet einen Fehler (HTTP ${m[1]}). Bitte noch einmal versuchen.`],
  [/^HTTP 0$|failed to fetch|networkerror|load failed/i, () => "Keine Verbindung zum Dienst. Bitte noch einmal versuchen."],
];

function reasonText(reason) {
  const text = String(reason ?? "").trim();
  if (!text) return "Unbekannter Fehler.";
  for (const [pattern, make] of REASON_TEXTS) {
    const match = pattern.exec(text);
    if (match) return make(match);
  }
  return text;
}

// The text of a failed api() answer ({ok, status, data}).
function failText(result) {
  const data = (result && result.data) || {};
  return reasonText(data.reason || data.detail && typeof data.detail === "string" && data.detail || `HTTP ${result ? result.status : 0}`);
}

// ---- Field errors beside the field ---------------------------------------------
// A refused entry is said where it was typed: the field is marked, its
// message stands right under it and it takes the focus. Typing in the
// field clears the mark again.
function clearFieldError(field) {
  if (!field) return;
  field.classList.remove("invalid");
  field.removeAttribute("aria-invalid");
  field.removeAttribute("aria-describedby");
  const note = field._errorNote;
  if (note) { note.remove(); field._errorNote = null; }
}

function setFieldError(field, message) {
  clearFieldError(field);
  field.classList.add("invalid");
  field.setAttribute("aria-invalid", "true");
  const note = document.createElement("span");
  note.className = "field-error";
  note.setAttribute("role", "alert");
  note.id = `field-error-${++FIELD_ERROR_SEQ}`;
  note.textContent = message;
  field.setAttribute("aria-describedby", note.id);
  field.after(note);
  field._errorNote = note;
  field.focus({ preventScroll: false });
  note.scrollIntoView({ block: "nearest" });
}
let FIELD_ERROR_SEQ = 0;
document.addEventListener("input", event => {
  if (event.target.classList && event.target.classList.contains("invalid") && event.target._errorNote) clearFieldError(event.target);
}, true);

// ---- A toast with one action (Rückgängig) -----------------------------------
// The toast stays 8 s; the action runs once. Resolves to true when it was used.
function toastAction(message, actionLabel, action) {
  return new Promise(resolve => {
    const el = document.createElement("div");
    el.className = "toast ok toast-action";
    const text = document.createElement("span");
    text.textContent = message;
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = actionLabel;
    el.append(text, button);
    $("toasts").appendChild(el);
    const timer = setTimeout(() => { el.remove(); resolve(false); }, 8000);
    button.addEventListener("click", async () => {
      clearTimeout(timer);
      button.disabled = true;
      try { await action(); } finally { el.remove(); resolve(true); }
    });
  });
}

// ---- Toasts above modal dialogs ---------------------------------------------------
// An open modal dialog sits in the browser's top layer, above everything on
// the page: a toast on the page would be hidden under it (and a refusal
// toasted from a dialog never seen). While one is open the toast box lives
// in it; when it closes, the box goes back to the page.
function placeToasts() {
  const wrap = $("toasts");
  const modals = [...document.querySelectorAll("dialog[open]")].filter(dialog => {
    try { return dialog.matches(":modal"); } catch (_) { return true; }
  });
  const target = modals.length ? modals[modals.length - 1] : document.body;
  if (wrap.parentElement !== target) target.appendChild(wrap);
}
window.addEventListener("close", placeToasts, true);

// ---- The on-screen keyboard (iPad) ---------------------------------------------
// Safari does not shrink the page for the keyboard: a field near the bottom
// of a window or of an open program row stays under it. When a field takes
// the focus and the keyboard covers it, it is scrolled into the middle of what
// is left. Desktop browsers have no such keyboard: nothing happens there.
function fieldUnderKeyboard(rect, viewport) {
  if (!viewport) return false;
  const margin = 12;
  return rect.bottom > viewport.offsetTop + viewport.height - margin || rect.top < viewport.offsetTop + margin;
}

document.addEventListener("focusin", event => {
  const field = event.target;
  const viewport = window.visualViewport;
  if (!viewport || !field.matches || !field.matches("input:not([type=checkbox]):not([type=radio]):not([type=range]), textarea, select")) return;
  // the keyboard needs a moment to come up
  setTimeout(() => {
    if (!field.isConnected || document.activeElement !== field) return;
    if (innerHeight - viewport.height < 120) return;  // no keyboard
    if (fieldUnderKeyboard(field.getBoundingClientRect(), viewport)) field.scrollIntoView({ block: "center", behavior: "smooth" });
  }, 350);
});
