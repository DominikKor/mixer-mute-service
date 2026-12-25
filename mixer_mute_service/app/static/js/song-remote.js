// Mixer Mute Service UI (song-remote.js): the phone remote's QR code (Liedanzeige → Handy-Fernbedienung).
// Classic script: all files share one global scope and load in the order
// of index.html; main.js runs last and starts everything.
//
// The service makes the code (GET /song-remote: a random token, made the first
// time) and the URL a phone in the LAN reaches; the QR code is drawn here
// (js/qr.js, no internet needed). "Neuer Code" revokes the old one, "Aus" stops
// the remote; a code expires 12 h after it was made (opening the dialog then
// makes a new one). While the dialog is open it shows whether a phone is connected.

const SONG_REMOTE = { timer: null, url: null };

function songRemoteStatusText(data) {
  if (!data.enabled) return { text: "Aus – kein Code gültig. „Neuer Code“ schaltet die Fernbedienung ein.", cls: "off" };
  if (data.connected) return { text: "Handy verbunden", cls: "on" };
  if (data.last_seen_seconds === null || data.last_seen_seconds === undefined) return { text: "Noch kein Handy verbunden", cls: "" };
  const s = data.last_seen_seconds;
  const ago = s < 90 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} Min.` : `${Math.round(s / 3600)} Std.`;
  return { text: `Kein Handy verbunden (zuletzt vor ${ago})`, cls: "" };
}

// "Gültig bis 21:40 Uhr": the code expires 12 h after it was made (the service
// counts; the time is shown in this device's clock).
function songRemoteExpiresText(data) {
  const left = data.expires_in_seconds;
  if (!data.enabled || left === null || left === undefined) return "";
  if (left <= 0) return "Code abgelaufen – „Neuer Code“ macht einen neuen.";
  const at = new Date(Date.now() + left * 1000);
  const time = at.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
  const day = at.toDateString() === new Date().toDateString() ? "" : "morgen ";
  return `Code gültig bis ${day}${time} Uhr`;
}

function renderSongRemote(data) {
  const status = songRemoteStatusText(data);
  $("sr-expires").textContent = songRemoteExpiresText(data);
  const el = $("sr-status");
  el.textContent = status.text;
  el.className = `sr-status ${status.cls}`;
  put($("song-remote-dot"), "hidden", !data.connected);
  $("sr-off").disabled = !data.enabled;
  $("sr-error").hidden = true;
  $("sr-lan").hidden = !data.url || data.lan !== false;
  if (data.url !== SONG_REMOTE.url) {
    SONG_REMOTE.url = data.url;
    $("sr-url").textContent = data.url || "—";
    $("sr-qr").innerHTML = data.url ? qrSvg(data.url, "M") : "";
    $("sr-qr").classList.toggle("off", !data.url);
  }
}

// The Handy key's green dot: from every /songs/live poll (songs.js renderSongLive),
// which says whether a phone remote polls; a step's answer leaves it as it is.
function renderSongRemoteDot() {
  if ("remote_connected" in SONG_LIVE) put($("song-remote-dot"), "hidden", !SONG_LIVE.remote_connected);
}

function songRemoteError(result) {
  const el = $("sr-error");
  el.hidden = false;
  el.textContent = `Handy-Fernbedienung: ${failText(result)}`;
}

async function refreshSongRemote() {
  clearTimeout(SONG_REMOTE.timer);
  const result = await api("GET", "/song-remote");
  if (result.ok && result.data.ok !== false) renderSongRemote(result.data);
  else songRemoteError(result);
  if ($("song-remote-dialog").open) SONG_REMOTE.timer = setTimeout(refreshSongRemote, 2000);
}

async function songRemoteAction(path, okText) {
  const result = await api("POST", path);
  if (!result.ok || result.data.ok === false) { songRemoteError(result); return; }
  renderSongRemote(result.data);
  toast(okText, true);
}

function openSongRemoteDialog() {
  SONG_REMOTE.url = undefined;   // drawn again
  $("song-remote-dialog").showModal();
  refreshSongRemote();
}

$("song-remote-btn").addEventListener("click", openSongRemoteDialog);
$("sr-close").addEventListener("click", () => $("song-remote-dialog").close());
$("song-remote-dialog").addEventListener("close", () => clearTimeout(SONG_REMOTE.timer));
$("sr-new").addEventListener("click", async event => {
  if (SONG_REMOTE.url && !(await confirmDelete(event.currentTarget,
    "Neuer Code? Ein Handy mit dem alten QR-Code kann dann nicht mehr weiterschalten.", "Neuer Code"))) return;
  songRemoteAction("/song-remote/token", "Handy-Fernbedienung: neuer Code – der alte gilt nicht mehr");
});
$("sr-off").addEventListener("click", async event => {
  if (!(await confirmDelete(event.currentTarget, "Handy-Fernbedienung ausschalten? Kein QR-Code gilt dann mehr.", "Aus"))) return;
  songRemoteAction("/song-remote/off", "Handy-Fernbedienung: aus");
});
