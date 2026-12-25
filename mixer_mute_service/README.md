# Mixer Mute Service

A local HTTP service that provides **safe mute groups** for a digital mixing
console whose iPad app has no native mute groups. A Stream Deck (or any button)
calls HTTP endpoints; the service talks TCP to the mixer.

## The one rule that matters

Mute/unmute commands on this mixer **also rewrite the channel's fader value**.
Sending a wrong or stale fader value can move a live fader to a catastrophic
position. Therefore the service:

1. continuously tracks the mixer state (last observed fader value per channel),
2. **only sends** a mute/unmute when it knows a *fresh, valid, mixer-observed*
   fader value for that channel,
3. blocks otherwise, with a clear reason — never substitutes a default/dummy.

Safety first: an ignored button press is always preferable to a moved fader.

## Install & run

```bash
cd mixer_mute_service
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# uses ./config.yaml (or set MIXER_CONFIG=/path/to/config.yaml)
python -m app.main
# or: uvicorn app.main:app --host 0.0.0.0 --port 8765
```

Then open **http://localhost:8765/** for the web UI.

For trying the UI on a development machine, never start the service plainly
(its device code has the real LAN hosts built in). Use the local test runner:

```bash
python -m tools.run_local_test     # http://127.0.0.1:8770
```

It starts `tools/fake_mixer.py` (answers like the console: state dump on the
handshake, commands change its state, no echo), replaces every device
(Shellys, Art-Net, beamer, VISCA, OBS, display agents) with a fake that logs
"FAKE ..." lines, installs the tests' network guard (any non-loopback
connection raises) and keeps its data in `local-test/` (ignored by git;
delete it to start fresh). `--dead-shelly light-front` plays a room light circuit that
is off the network (each call hangs for the 1 s connect timeout, then fails), `--shelly-delay 0.3` slows
the other fake Shellys' answers, `--flaky-shelly light-left --flaky-rate 0.3`
makes one miss a share of the calls (a Shelly on poor Wi-Fi), `--fake-cameras` adds two
cameras when the data folder has none (10.255.0.x, not in the mixer LAN; no picture, PTZ
keys and presets work against the fake VISCA).

### Tests

```bash
pip install -r requirements-dev.txt
python -m unittest discover -s tests -t . -v   # all modules, each in its own process
python -m tests.test_url_clock                 # one module
```

No test reaches the network (guard in `tests/__init__.py`). Tests that open
real Tk windows (desktop agent: song window, clock, slides) are skipped on
macOS, where every Tk window makes the Python icon bounce in the Dock. To run
them there, set `MIXER_TK_TESTS=1`:

```bash
MIXER_TK_TESTS=1 python -m unittest discover -s tests -t . -v
```

CI sets `REQUIRE_TK=1`: the Tk tests always run there, and a Python without
tkinter fails instead of skipping. Make real Tk roots in tests only with
`tests.helpers.make_tk_root`; it frees each root on the main thread when its
test ends (a Tcl interpreter freed in another thread aborts Python).

## Web UI

The service serves a single-page control panel at `/`, built for a 13-inch
iPad in Safari (both orientations) and desktop browsers alike. The page has
two columns, each scrolling on its own (the page itself never scrolls): on the
left only the **Programm**, always open, its rows in their own scroll box
under the cue bar; on the right every other section (Desktop, Kameras,
Channels, Liedanzeige, Bibel, Licht, Mute Gruppen, Steuerung) one under the
other. Below 1100 px width (iPad upright) the two areas sit one above the
other. Above the right column a **jump bar** has a key per section (icon and
name): a tap scrolls the column to that section (and opens it if it was
folded); the key of the section in view is lit. Every section head of the
right column folds its section in and out; the choice is remembered per
device. **Anordnen** (switch in the header) shows ▲ ▼ in those heads to move a
section up or down; the order is remembered per device, also sets the order
of the jump bar and of the Stage miniatures, and **Standard** restores the
original one. What is inside a section follows the section's own width (CSS
container queries).

- **Status bar**: mixer connection, send-enabled state, last-update age, the
  **Panic** button (disable/re-enable all sends) and **UPDATE**. Update does
  both: first the service from GitHub (Windows release only), then the Display
  Service (desktop agent) of the PC whose browser pressed it, which the service
  replaces with the agent files of its own release and restarts. So: Update on
  the streaming PC updates the service and its agent; Update on the display PC
  then finds the service current and only brings that PC's agent up to date.
  Agents from before this self-update need the one-time download the dialog
  offers (`update.cmd`); the key also shows when only the agent is behind.
  Quick keys left of it (the same actions as in Steuerung, which keeps its
  own): **Alles aus** (switches off what is selected under "Alles
  ausschalten", after the same question; usable exactly when that key is, and
  never next to Panic) and **Beamer Hide | Unhide** (the idempotent keys; the
  lit one is the remembered state, both locked while it is unknown, an amber
  snowflake while the beamer is frozen). Below 1300 px they show icons only and
  the status display stacks the data age above the version, so the header
  stays one row down to iPad portrait (1024 px) with UPDATE showing.
- **Stage** switch (next to the title, remembered per device): like Stage
  Manager, one section fills the screen and the others sit as live miniatures
  on the left; a tap on one flies it onto the stage. The page itself never
  scrolls. The miniatures share the left rail's full height; at 40 px they
  stop shrinking and the rail scrolls instead (finger or mouse), so a low
  window never cuts one off. Programm and the full-size channel strips (300 px faders, as many
  per row as fit) keep their size and scroll on the stage, with a free strip
  on the right to swipe with the finger; Programm's "Weiter" bar stays at the
  top. Everything else is laid out to fit the screen (compact channels as
  tiles, Steuerung categories packed as tiles, Kameras as large as the stage
  allows) and only scaled down a little if that is not enough. Camera videos
  are not restarted when other sections switch; in Chrome/Edge they keep
  playing even when the Kameras section itself moves, in Safari they
  reconnect once when it moves onto or off the stage.
- **Action Buttons** (internally "desktop profiles"): one tile per profile from
  `desktop_display.profiles` (see below), plus tiles to add or edit them
  ("Neuer Action Button"); below them the folding **Programmpunkt-Vorlagen**.
- **Channels**: one strip per channel with the observed fader value, mute
  state and a `safe`/`unsafe` badge, mute key and a **vertical fader** with a
  dB scale. Only the fader cap can be dragged (finger or mouse; Shift = fine,
  arrow keys also work); clicking the track never jumps the fader. While
  dragging, the position is sent at most every 100 ms. The fader is locked while
  the channel's state is unknown. **Kompakt** hides the faders. Strips can get a
  colour, and **Immer an** protects a channel from group mutes and solo.
  Blocked actions show the reason as a toast (e.g. "fader value stale").
  **Ansichten** (tabs in the Channels head): "Alle" and your own views, each a
  name and an ordered list of channels (inputs and buses), so a service shows
  only the strips it uses. The "⋮" beside the tabs has Neue Ansicht,
  Bearbeiten (tick and order the channels, with the mixer's names),
  Umbenennen, Nach vorne / Nach hinten and Löschen. Views are stored on the
  service (`channel_views.json`), so every device shows the same ones; the
  selected view is remembered per device and falls back to "Alle" when it is
  gone. All views are also listed in the "⋮" (the tab row may be too narrow to
  show them all; faded edges show there is more). A view only filters what is
  drawn: it sends nothing to the mixer, and hidden channels keep their fader,
  mute and solo; groups are not affected. Voll / Kompakt / Ultra is the
  **Darstellung** of the strips, independent of the view.
- **Mute Gruppen**: per-group mute / unmute, **create / edit / delete**, and
  per-channel fader presets (**Use** / **Use All**). **Aus Pult-Status…**
  creates a group from the channels currently unmuted, with their observed
  fader values as presets. Each group is one line (display, Mute, Solo, "⋮");
  tapping the display shows its channels (Set / Use and the fader). The "⋮"
  menu has Kanäle bearbeiten (channel descriptions, remove and add channels; "Fertig"
  ends it), Umbenennen, Use All, Kanal-Einstellungen, Duplizieren, Löschen.
- **Kanal-Einstellungen** (in the "⋮" menu of each mute group): saves gain, high-pass,
  EQ, gate and compressor of the group's input channels as they are set on the
  console right now, and shows them per channel. Read-only: the values come
  from the mixer's state dump and nothing is sent back (buses are not
  included). Stored in `channel_settings.json`, raw as the console sent them.
- **Programm**: a cue list with planned time, title, person, mute group
  (optional: a row without one changes no mutes), light scene, a file each
  for playback and translation, for lyrics a song *or* a file (small keys
  "Lied" / "Datei", ✕ removes it; a row saved with both keeps the song),
  camera presets with an OBS scene per camera, desktop profiles (only the
  chosen ones show, numbered in the order they run, ✕ removes one, ‹ moves
  one earlier, **+** adds another at the end), and the beamer (hide before
  the row shows anything, unhide after its files, desktop profiles and
  song; "Beamer bleibt" leaves it alone). A row always runs its own fields.
  **Programmpunkt-Vorlage laden** (row's "⋮"; a new row has the key next to ✓) copies a
  shortcut's fields into them: a copy, they stay visible and can be
  changed, and later edits of the shortcut change no row. Time, title,
  person and song stay the row's; with a song the shortcut's Liedtext file
  is left out. Rows and templates saved while rows could refer to a
  shortcut (v1.2.1-210 and before) get that shortcut's fields copied in
  once when the service starts (logged as warnings, a deleted shortcut is
  just dropped); an imported program file of that time too. A
  choice with only one entry (e.g. one light scene) is a key that
  switches it on and off instead of a dropdown (not the OBS scenes).
  Each row is one compact line (time, delay, title, person, chips of what it
  does, Play / hide / "⋮"); tapping the line opens its fields for editing
  (one row at a time, Esc or another tap closes it).
  Play activates the group first, then runs
  the rest **best effort per area**. **Musik ausfaden lassen:** an audio
  Desktop key with Ein-/Ausfaden can name **Mischpult-Kanal(e) dieser
  Audioquelle** (profile editor; `mixer_channels` in config.yaml; set by
  hand, never guessed). When "Weiter" stops that music with its fade and the
  next row's group would mute those channels (exclusive unmute), the group
  is set at once as before (its speakers are live at once, all other
  channels muted at once), only those channels stay open until the fade is
  over (fade + 1.5 s, at most 35 s; GET /state `held_mutes`). Then they are
  muted through the normal path and checks; nothing is sent when a newer
  command for the channel replaced it (a group or channel key; a newer row
  that mutes it too keeps the time, one that opens it drops it), panic, a
  lost or renewed connection, an unknown fader / mute / solo, or the channel
  is already muted. The check and the send happen under both locks, and
  every mute/unmute of a channel counts up its command number: a held mute
  never goes out after a newer command, even one queued in between. Every
  step is logged (`HELD`, once per hold). The key's own stop and a step's
  stop key with a fade let a held mute wait for that fade (still on the
  connection it was decided on). A held mute cancelled by panic or not sent
  when due (reconnect, unknown state, failed send) leaves the channel
  possibly **open**: GET /state `held_open`, and the page shows „Kanal 3
  noch offen (Ausblenden abgebrochen …)“ with **Jetzt stummschalten**
  (`POST /channels/3/mute`, the normal guarded path). The service tries the
  mute once more by itself only if it could not go out because the link was
  stale or the send failed, and only while the channel is exactly as observed when it was held
  (same connection, fader, mute and solo, no change seen in between, even
  one put back) and no newer command came, within 120 s. Panic, a lost or
  renewed connection, or any change at the console (or through the
  service) cancels that for good („Am Pult geändert, nicht
  stummgeschaltet.“); the warning goes
  when the channel is seen muted or a newer command for it was sent. If
  working out the fading channels fails, the row mutes at once as before.
  `mixer_channels` in config.yaml are checked at start: invalid entries
  and a non-audio key's channels are logged and ignored. Without
  channels: muted at once with the group, as before (app/fade_mutes.py).
  **Faders** (always, no switch per row):
  before the group unmutes, the channels it opens (those
  observed **muted** now) with a stored fader value (Mute Gruppen, **Use**)
  are set to it, the same commands as the Use key, while they are still
  muted (so a video's channel never opens at −∞ or at an old level); then
  the group unmutes at the new values. Rows, shortcuts and imported
  programs from older versions may still carry the former switch
  `group_faders`: it is ignored (one switched off is logged once and the
  file saved without it), so those rows set the faders too. A channel that is already open keeps
  its fader (a level raised by hand during the sermon never jumps back), as
  does one that is opened by hand in between (checked again at sending);
  always-on channels and main L/R are never moved.
  The fader part is all or nothing on its own (area `faders`): every
  channel with a stored value must have its fader, mute and solo observed
  on the current connection (no panic, a live link), the value must be a
  real position (0..1000); one unknown or unsafe channel blocks all of the
  fader part with a reason ("unsafe group operation" + `details`) and
  nothing of it is sent. The group still unmutes as before and the rest of
  the row runs. A group without stored values: only the mutes, as before,
  and no message. Then: the light, the cameras and the content
  (beamer, the file / key fields, the desktop profiles, the song) side by
  side, each on its own, so a light that does not answer or a mixer that is
  not connected costs only that part (steps on the same PC keep their
  order; other PCs do not wait for one that is off). The mixer part stays
  all or nothing: a blocked group sends nothing to the mixer. A key, group,
  profile or light scene deleted since only skips its own part. The row
  counts as started in any case; the answer lists every area
  (`areas: {mixer: {ok, reason}, …}`, `ok`, `partial`) and the page shows
  one short line for what did not work ("„Predigt“ gestartet – Mischpult:
  nicht verbunden; Licht: keine Antwort"). The delay records the click
  offset from the planned time. A row's `HH:MM` means one moment: with no other row
  started today the occurrence closest to now (yesterday, today or tomorrow: 10:30 at
  11:00 is "30 min zu spät", 00:10 at 23:50 is "in 20 min"; exactly 12 h away counts as
  today); once a row has started today the rows of the run stay on that row's day, so
  a rehearsal at another time of day or a run past midnight does not flip between
  neighbours. The cue shows only the duration: `12:30` to go, `1:05:30` from an hour on, late with a minus (`-12:30`) and in the amber of late rows
  (`scheduled_occurrence` in app/program_items.py, `programDue` in js/program.js). As soon as a row starts (Play, **Weiter**), the desktop
  profiles the rows before started stop, unless the new row starts them
  itself (app/profile_stops.py): music fades out with its profile's fade,
  a file's window (e.g. the Mission Spotlight video) closes and an image is
  hidden (agent `POST /close`; only windows of the process the agent
  started itself: a file handed to an app that was already running, e.g.
  a single-instance player, cannot be closed and is logged). A profile the
  new row starts again is sent again, and the agent decides: music that
  still plays and a video window an earlier row opened that is still open
  stay as they are (no new fade-in, no reopened video), music that ended
  starts again, an image is shown again; a window left open by hand is
  opened again by the row. A start the agent did not answer in time is
  stopped later by its profile alone. Music is never stopped on a PC where the new row starts
  audio itself (a profile or a file). Every start carries a stamp and a
  stop names the start it means, so the agent never lets a late stop end
  a newer start; no start waits for a stop. What the operator started by hand (a Desktop key,
  a shortcut key) keeps running, also a profile the program started whose
  Desktop key was used by hand since. Programs (e.g. OBS),
  song windows, files of the row's file fields, the beamer and the light
  are left alone. The stops run in the background with short timeouts; an
  agent that does not answer is skipped for 30 s and tried again on the
  next row. After a restart nothing counts as started by the program. The cue bar shows the clock, the next row and how long until
  it is due; **Weiter** starts the next row (also from a Stream Deck via
  `POST /program/next`). The row that ran last today is marked "Läuft", the
  next one "Nächster", earlier ones are dimmed; rows above the running one
  that did not run today (a jump with Play) say "Übersprungen". Before the
  run has started, a next row more than 3 h away gets no countdown (another
  day's plan). Under the cue bar, **Noch sichtbar** names a song or Bible
  text still on the screens that does not belong to the running row, with
  its Schwarz / Ausblenden key. A running row with Bibelverse gets a Bible
  line: **Einblenden** (all its passages, Weiter pages through them) or a key
  per passage; while shown, its pages and Ausblenden. A second device
  follows a Weiter elsewhere within about 1.5 s (`GET /program/status`).
  "?" or "⋮ → Tasten…" lists the presenter keys. **Duplizieren** puts the copy
  right below its original, **Ablauf zurücksetzen** (the section head's "⋮",
  with JSON export and import) forgets all start times.
  **Als Programmpunkt-Vorlage speichern** (row's "⋮") copies what the row does into a
  new shortcut (`shortcuts.json`; on the page "Programmpunkt-Vorlage"). They are keys in the
  Action Buttons section (block Programmpunkt-Vorlagen, folded at first): a tap runs them without touching the program's order or start
  times; their "⋮" edits all their assignments (same fields as a row),
  duplicates or deletes them; "+ Programmpunkt-Vorlage hinzufügen" makes a new one.
  The eye key top right of a row hides it: the row turns grey and stays in
  the list, but **Weiter** skips it (its own Play still works); tap it again
  to show the row. Times can be typed as `930`, `9:30` or `9.30`.
- **Steuerung**: the keys imported from the former Companion setup (lights,
  OBS, beamer), grouped in categories; the camera
  keys live in the Kameras section. With
  **Bearbeiten** switched on, every key, category and *Alles ausschalten*
  target shows a "⋮" (Umbenennen; keys also Nach „…“ verschieben and Löschen),
  a tap on a key opens its menu instead of pressing it, and each category
  ends in "+ Taste hinzufügen", the list in "+ Kategorie hinzufügen".

**One pattern for editing:** everything that can be renamed, moved or deleted
has one "⋮" key (desktop keys, shortcuts, program rows, mute groups, light
presets, cameras, templates, Steuerung in Bearbeiten); the menu lists what can
be done, deleting asks once at the "⋮". A tap outside an open menu only closes
it. Section heads show their tools with an icon (the main "+" lit blue), rare
ones sit in the head's "⋮".

**One pattern for adding:** a list that can grow ends in the next object's
place, a dashed, see-through placeholder as large as that object with
"+ … hinzufügen": Action Button, Programmpunkt-Vorlage, Programmpunkt, Mute Gruppe (head:
only "Aus Pult-Status…"), Preset (no head key any more), an Action Buttons step in a
row, and with Steuerung *Bearbeiten* Taste and Kategorie (no head keys any
more). All share one class (`ghost-add`) and one dispatcher (`data-ghost-add`,
`js/menus.js`); they hide while arranging and while that object is created.

The page polls `/state` and `/health` once per second and the rest every 1.5 to
30 seconds (`js/main.js`); nothing while it is hidden, and a folded section again
the moment it opens. A press never waits behind the polls: requests a poll starts
(`poll()` in `js/app.js`) go through a small queue in `js/core.js` (at most four on
the way, the live state first, the others wait while an action runs, at most
0.8 s); a key's request starts at once and, if the browser's six connections are
taken, ends a read on the way, which is then asked again. A poll that brings the same data writes
nothing to the page: code that runs with a poll uses `put()`, `putAttr()` and
`putStyle()` (`js/core.js`) instead of setting `textContent`, `title`, `hidden` …
directly. Camera players exist only while their picture is in sight.
`python -m tests.test_ui_idle` checks this.

## Beamer Hide / Unhide

The Beamer category has separate **Beamer hide** and **Beamer unhide** actions.
Because the projector command is a toggle, first set the actual current mode in
the **Beamerzustand** selector. This only records the current state; it does not
send a projector command. A Hide/Unhide action sends one `avmute=AV Mute`
HTTP form POST only when its target differs from the recorded state. The state is persisted in
`native_control_state.json`. The projector starts un-hidden, so on every service
start and after **Beamer on** or **Beamer off** (also through **Alles
ausschalten**) the recorded state is set to **Unhide**, without sending anything
to the projector. It becomes **unknown** only when an AV Mute toggle got no
answer; Hide and Unhide then stay blocked until the operator declares the
current mode. If the projector is toggled by another device or its remote,
update the selector before using the web controls.
Freeze, Beamer on and Beamer off also use direct HTTP form POSTs to
`http://192.168.6.40/form/control_cgi`; no local Beamer scripts are needed.

## Agent PCs und Alles ausschalten

In **Steuerung** kannst du die Agent-PCs aus `desktop_display.profiles` und den
Beamer fuer **Alles ausschalten** auswaehlen. Die Auswahl wird neben
`config.yaml` in `power_off_config.json` gespeichert. Der Button fragt vor dem
Ausfuehren nach einer Bestaetigung, schaltet den Beamer aus und sendet an jeden
gewaehlten Agent-PC den authentifizierten Shutdown-Auftrag. Der Desktop-Agent
plant `shutdown /s /t 10` und beendet danach laufende Prozesse des angemeldeten
Windows-Benutzers mit `taskkill`. Die Agenten muessen dafuer aktualisiert sein;
der Shutdown-Endpunkt ist nur fuer IP-Adressen konfigurierter Desktop-Profile
erreichbar.

Jede Agent-PC-Zeile hat zusaetzlich eine eigene, bestaetigungspflichtige
**Herunterfahren**-Taste.

## Startklar-Check

Die Taste **Startklar?** im Kopf des Programms prueft alles vor dem
Gottesdienst und zeigt eine Liste nach Bereichen: gruen (in Ordnung), gelb
(Warnung), rot (Problem), grau (nicht geprueft, mit Grund). Jeder Eintrag
nennt den Grund und einen Hinweis; ein Eintrag mit › fuehrt zum Bereich oder
scrollt das Programm zum betroffenen Programmpunkt. Oben steht die
Zusammenfassung („Alles startklar“ / „3 Warnungen, 1 Problem“) mit der Uhrzeit,
**Nochmal prüfen** fragt erneut. Alle Bereiche laufen gleichzeitig mit eigenem
Zeitlimit (je 4,5 s); jeder erscheint, sobald seine Antwort da ist. Gleichzeitige
Abfragen (zwei Geräte, Doppeltipp) teilen sich einen Lauf, dessen Ergebnis 2 s
lang wieder ausgeliefert wird.

Eine Prüfung, die **scheitert** (Zeitlimit, Fehler, keine Antwort vom Dienst),
ist nie grau, sondern gelb: „… konnte nicht geprüft werden“ mit Grund.
„Alles startklar“ (grün) heißt: nichts gelb oder rot **und** jeder Bereich hat
geantwortet. Grau bleiben nur die Punkte, die sich grundsätzlich nur durch
Handeln prüfen ließen (siehe unten).

**Der Check liest nur.** Er schickt nichts ans Pult, schaltet keine OBS-Szene,
aendert kein Licht und keinen Beamer und startet nichts auf den PCs. Er nutzt,
was der Dienst schon weiss, und reine Abfragen: OBS nur `Get*`-Anfragen (alles
andere wird vor dem Senden abgewiesen), Display Service nur `/info` ohne
Audioquellen, Shellys nur `Switch.GetStatus`, Art-Net nur ArtPoll, Kameras nur
ein TCP-Verbindungsaufbau zum VISCA-Port (nichts gesendet).

| Bereich | Geprueft |
| --- | --- |
| Mischpult | Verbindung, Zustands-Dump auf der aktuellen Verbindung, kein Panic, keine Sperre (`block_reason`), jede im Programm verwendete Mute Gruppe mit allen Kanalwerten bekannt (sonst rot: sie schaltet nur ganz oder gar nicht) |
| Programm | Lieder in der Bibliothek, Bibelstellen in der Uebersetzung, Action Buttons, Steuerungstasten und Licht-Presets vorhanden, Startzeiten plausibel (Luecke ueber 3 h, ueber 8 h insgesamt, heute schon gestartet), Punkte ohne Mute Gruppe (gelb, nur zur Info) |
| OBS | erreichbar, die Szenen des Programms (Kamera-Szenen, „Cam N Live“, OBS-Tasten) vorhanden, „Bibel (Mixer)“ in den verwendeten Szenen |
| Kameras | erreichbar (rot, wenn das Programm ihre Presets nutzt), Presets benannt, Kamerabilder auf der Seite bereit |
| Display-PCs | Display Service erreichbar, Version und Funktionen neu genug, mpv / yt-dlp vorhanden, wo gebraucht |
| Licht und Beamer | Raumlicht-Kreise erreichbar und Zustand, Buehnenlicht (Art-Net) antwortet, kein zweiter Sender |
| Dienst | Version, laufendes oder fehlgeschlagenes Update, nicht gestartete Funktionen |

**Nicht geprueft** (grau), weil es nur durch Handeln ginge: der Beamer (er nimmt
nur Befehle an; gezeigt wird der gemerkte Zustand), Dateien auf den PCs (der
Display Service kann es nicht sagen, ohne sie zu oeffnen), in der Kamera
gespeicherte Presets (nicht abfragbar; nur benannte sind bekannt), ein neueres
Release auf GitHub, die Online-Bibel, mpv / yt-dlp kurz nach dem Start des
Display Service.

## Endpoints

### Startklar-Check

- `GET /preflight` – alle Bereiche: `{status, complete, summary: {ok, warn,
  bad, unchecked, text}, checked_at, duration_ms, areas: [{id, title, section,
  status, answered, items: [{id, status, title, detail, hint, section, row,
  failed?}]}]}`. `status` ist `ok`, `warn`, `bad` oder `unchecked`; `section`
  ist der Bereich der Seite, `row` ein Programmpunkt. Eine gescheiterte Prüfung
  ist `warn` mit `failed: true`, ihr Bereich `answered: false`, das Ganze
  `complete: false`. Liest nur (siehe oben).
- `GET /preflight?area=<id>` – nur ein Bereich (`mixer`, `program`, `obs`,
  `cameras`, `pcs`, `lights`, `service`); die Seite fragt alle gleichzeitig.
  Ein unbekannter Bereich gibt 404.

### Beamer hide/unhide

The **Beamerzustand** selector declares the projector's current physical mode;
it does not send a command. Service start, **Beamer on** and **Beamer off** set
it to Unhide (nothing is sent). While it is unknown (a toggle without an
answer), **Beamer hide** and **Beamer unhide** stay blocked until the operator
sets it. Each action sends an
AV Mute HTTP form POST only when the requested target differs from the stored
state. On success, the new state is persisted in
`native_control_state.json`. If the projector is toggled by another device,
update the selector before using the web buttons.

| Method | Path | Purpose |
| ------ | ---- | ------- |
| GET | `/beamer/state` | read the stored state (`hidden: true`, `false` or `null`) |
| POST | `/beamer/state` | declare the current state `{ "hidden": true/false }` without toggling |
| GET | `/power/off-config` | read the selected agent PCs and Beamer for **Alles ausschalten** |
| PUT | `/power/off-config` | save `{ "target_ips": [...], "beamer": true/false }` |
| POST | `/power/off` | execute the saved shutdown selection |
| POST | `/power/agents/{target_ip}/shutdown` | shut down one configured agent PC |

### Steuerung keys (`/companion/...`)

The keys started as a Companion export and now run directly from the service
(Shelly lights, Art-Net stage light, VISCA cameras, OBS WebSocket and direct
Beamer HTTP controls); Companion itself is no longer needed. The two
mixer keys of the export are mapped to the safe channel endpoints instead of
replaying its raw HEX. Categories and key changes are stored in
`companion_buttons.json` next to `config.yaml`. New keys can call one of the
built-in actions, a mixer channel or a mute group; arbitrary shell commands and
raw HEX are not accepted.

The "Overall" scene macros (mute group, stage zones, cameras and OBS in one
key, catalog versions 4 to 11) are gone since catalog version 12: the
migration removes them, own keys that ran one and the empty Overall
category (other categories and keys stay as they are). Program rows,
templates and shortcuts drop the steps that ran one at the next start
(logged); `POST /program/import` drops them with a warning.

"Licht AN/AUS" leave the Technik circuit alone, as in Companion,
and switch all other circuits at once. "Cam N Live" makes the camera's source
visible in its own scene and puts that scene on air; a scene without the
source no longer stops the switch; the page then shows a warning (renamed
source?).

Catalog version 10 keeps each OBS key once: the duplicates of Companion's
first page (Cam 2 Live twice, PC2 Live three times, Start/Ende twice) left
Steuerung; program rows, shortcuts and own keys that name an old ID
(`BUTTON_ALIASES`) run the native key. "Übergang Langsamer/Schneller" set
OBS's transition time in 50 ms steps (50 ms to 20 s); the keys show the
current value. As on the Companion buttons, a key whose scene is on air in
OBS is red, one in the preview (studio mode) green. The page asks
`GET /obs/status` every 1.5 s; one OBS query serves every page for a
second, and while OBS does not answer no key is coloured and OBS is asked
only every 5 s.

**Bibel** (catalog v15; text and outputs: see "Bibel"): "Bibel ein/aus"
(`native-bible-toggle`, type `bible-toggle`) shows the last chosen passage on
every active **output** of the Bibel settings (OBS and/or monitors of
display-agent PCs) or hides it; it is red while the text is on air (`bible`
in `GET /obs/status`, `{"on_air", "obs"}`). "Bibel ◀" / "Bibel ▶"
(`native-bible-prev` / `native-bible-next`, type `bible-page`, delta -1 / +1)
turn the page. Nothing is switched in OBS (the overlay source stays enabled
in every scene), so it works in studio mode, and the projector is no longer
hidden. The old IDs `native-obs-bible-live`, `native-obs-bible-cam1` and
`native-obs-bible-cam2` ("Bibel Cam1/Cam2 Beamer", Companion page 7) stay as
aliases (`_V15_ALIASES`, `BUTTON_ALIASES`): Companion buttons, program rows and
shortcuts that press them run "Bibel ein/aus". The v15 migration turns the old
key into "Bibel ein/aus" where it stood (with the label the user gave it); an
old key the user renamed or moved stays as an own key running it; old keys the
user deleted bring nothing back. There is no Bible key in the camera section
any more.

The service keeps ONE WebSocket connection to OBS open (`app/obs_client.py`)
for every key, program row, camera sequence and status query; OBS no longer
reports a new client and a disconnect on every click. Requests from several
places at once share it (answers matched by requestId), each waits at most
3 s in all, connecting included (a connect runs in its own thread; callers
only wait for it, and stopping the service does not), and a request without
an answer drops the connection so the next one connects anew. When OBS is gone, connecting is retried after 1, 2, 4 ... up
to 15 s; meanwhile requests fail at once with "OBS WebSocket unavailable".
The connection closes when the service stops.

| Method | Path | Purpose |
| ------ | ---- | ------- |
| GET  | `/companion/buttons` | list imported controls |
| GET  | `/obs/status` | OBS program and preview scene, studio mode, transition (cached 1 s) |
| POST | `/companion/buttons/{button_id}/press` | press one allowlisted control |
| POST | `/companion/categories` | create a category `{name}` |
| POST | `/companion/categories/{category_id}/visibility` | set `{visible}` |
| POST | `/companion/buttons` | create a safe custom button |
| POST | `/companion/buttons/{button_id}/update` | rename or reassign a button |
| POST | `/companion/buttons/{button_id}/delete` | delete a button |
| GET  | `/health` | service + connection status |
| GET  | `/state` | per-channel fader/mute/safe view |
| GET  | `/channels/{channel}` | single channel state |
| POST | `/channels/{channel}/mute` | mute if safe |
| POST | `/channels/{channel}/unmute` | unmute if safe |
| POST | `/channels/{channel}/toggle` | toggle (needs fresh mute state) |
| POST | `/channels/{channel}/fader` | move fader `{value}` 0..1000, keeps mute state |
| POST | `/channels/{channel}/recall-fader` | same with a stored `{fader_hex}` |
| POST | `/channels/{channel}/always-on` | `{enabled}`: protect from group mutes and solo |
| GET  | `/channel-colors` | strip colours and palette |
| POST | `/channels/{channel}/color` | `{color}` from the palette, or `null` |
| GET  | `/channel-views` | views of the Channels section ("Alle" first) |
| POST | `/channel-views` | `{name, channels}`: new view |
| PUT  | `/channel-views/{id}` | `{name}` and/or `{channels}` (ordered); with `revision` (from GET) 409 when another device changed the views meanwhile, also for DELETE and order |
| DELETE | `/channel-views/{id}` | delete a view ("Alle" cannot be deleted) |
| POST | `/channel-views/order` | `{ids}`: order of the saved views |
| POST | `/groups/{group}/mute` | mute group (all-or-nothing) |
| POST | `/groups/{group}/unmute` | unmute group (all-or-nothing) |
| POST | `/groups/{group}/toggle` | toggle group |
| POST | `/groups/from-current-status` | create a group from currently unmuted channels and their observed faders `{name}` |
| GET  | `/program/items` | list saved program points |
| POST | `/program/items` | create a program point |
| PUT  | `/program/items/{item_id}` | update a program point |
| DELETE | `/program/items/{item_id}` | delete a program point |
| POST | `/program/items/{item_id}/play` | activate group and linked actions |
| POST | `/program/items/{item_id}/duplicate` | copy a row, placed right after it |
| POST | `/program/items/{item_id}/hidden` | `{"hidden": true}` greys a row out, `/program/next` skips it |
| POST | `/program/items/{item_id}/shortcut` | save what the row does as a new shortcut |
| GET/POST | `/shortcuts` | list shortcuts / create one (`title` and the row's action fields) |
| PUT/DELETE | `/shortcuts/{id}` | edit / delete (program rows keep what they loaded from it) |
| POST | `/shortcuts/{id}/duplicate`, `/shortcuts/{id}/play` | copy ("… (Kopie)") / run now |
| GET  | `/program/obs-scenes` | OBS's scenes for a row's OBS scene (503 if OBS is not reachable) |
| GET  | `/program/status` | `current_id` (started last today), `next_id` (hidden rows skipped), `live_seconds` (how long the current row runs; `null` without a start today), `weiter` (what the next Weiter does: `step` `slide`/`blank`/`page`/`hide`/`row`/`end` and `key`; `page` adds `page`, `page_count`; key `bible:<row>:<version>:<page>`), `zurueck` (Zurück: `slide`/`page`/`start`/`row`/`none`), `back_id` (the row Zurück would choose), `next_chosen` (Zurück chose `next_id`) |
| GET  | `/bible/status` | translation, settings, overlay source in use, hint, live state |
| PUT  | `/bible/settings` | `{translation, overlay: mixer\|bibleshow, outputs, numbers}`; `outputs`: `[{"kind": "obs", "mode": "lower"\|"full"}, {"kind": "screen", "ip", "monitor": 1-5, "mode"}]` (`layout` from older pages: the OBS output's form) |
| GET  | `/bible/lookup?ref=...` | only checks a reference: its pages (nothing goes live) |
| POST | `/bible/show` | `{"ref": "Joh 3,16-18"}`: shown at once on every active output, at its first page (409 no output on, 503 no output reached) |
| POST | `/bible/toggle` | "Bibel ein/aus": show the last chosen passage or hide it |
| POST | `/bible/output` | `{"key": "obs"\|"<ip>:<monitor>", "on": bool}`: switch one output on/off for the moment (not saved; `off` in `/bible/live`) |
| POST | `/bible/page` | `{"delta": 1}` / `{"delta": -1}` / `{"index": n}` |
| POST | `/bible/clear` | no passage; off on every output |
| POST | `/bible/hide` | off on every output, the passage stays (✕ Ausblenden; the stop next to a row's verse keys) |
| GET  | `/bible/live?after=<version>` | live page (`on_air`, `obs`, `off`, `recent`, `targets`); with `after` waits (up to 8 s) for a change (the overlay page) |
| GET  | `/bible/translations` | installed translations (by name; Schlachter 2000 is the default) |
| POST | `/bible/translations/import?filename=[&id=&name=&abbreviation=&license=]` | the file as body: .json or a .zip of them (all installed), or .zip/.usfm/.xml/.txt text with `id`; only from the service PC (403 otherwise) |
| DELETE | `/bible/translations/{id}` | remove a translation (only from the service PC) |
| GET  | `/bible/obs-setup` | what "OBS einrichten" would do (nothing changes) |
| POST | `/bible/obs-setup` | create / repair the browser source "Bibel (Mixer)", enabled, in every scene (enables hidden ones) |
| GET  | `/bible/books` | the book picker: books of the translation in use (`code`, `name`, `short`, `genre`, `testament`, `verses` per chapter) |
| POST | `/program/items/{item_id}/bible/show` | `{"reference": "Johannes 3,16"}`: shown at once on every active output; `outputs` / `warning` say what did not follow |
| POST | `/program/next` | Weiter: in the running row's song (on screen) its next slide, after the last one black, then the running row's Bible text (next page, after the last one hide; a Bible text shown by hand does not hold Weiter); otherwise start the next row (409 `program finished` at the end). If no song window answers, the next row (`weiter.song_down`). `{"expected_step": key}` (from `/program/status` `weiter`) or `{"expected_next_id": id}`: 409 `program moved on` if that already happened |
| POST | `/program/back` | Zurück: in the running row's Bible text (shown) its previous page, else in its song the previous slide (both stay on the first, `hint`); otherwise `back_id` becomes `next_id` (nothing starts; 409 `nothing before`). `{"expected_step": key}` from `/program/status` `zurueck` |
| POST | `/program/reset` | forget all start times and delays |
| GET  | `/groups` | list all groups and their channels |
| POST | `/groups` | create group `{name, channels}` |
| GET  | `/groups/{group}` | one group's channels |
| POST | `/groups/{group}/update` | replace a group's channels `{channels}` |
| POST | `/groups/{group}/delete` | delete a group |
| GET  | `/groups/{group}/settings-snapshot` | saved gain/HPF/EQ/gate/compressor of the group's channels |
| POST | `/groups/{group}/settings-snapshot` | save them now, read from the mixer's state dump (nothing is sent) |
| POST | `/groups/{group}/rename` | rename `{name}`; Programm rows and Steuerung keys follow |
| PUT  | `/groups/{group}` | legacy alias for group update |
| DELETE | `/groups/{group}` | legacy alias for group deletion |
| GET  | `/desktop/profiles` | list desktop profiles |
| POST | `/desktop/profiles` | add a profile (with `id`) |
| PUT  | `/desktop/profiles/{id}` | change a profile (also `POST .../update`) |
| POST | `/desktop/profiles/{id}/duplicate` | copy a profile ("… (Kopie)", new id), placed right after it |
| DELETE | `/desktop/profiles/{id}` | delete a profile |
| PUT  | `/desktop/spotlight` | `{"folder": "I:\\Mission Spotlight"}`: the one folder of all Mission Spotlight keys |
| POST | `/desktop/{id}/open` | show/open the profile on its target PC |
| GET  | `/desktop/agent/update.cmd` | one-click agent update (first install, agents without self-update) |
| GET  | `/update/status` | installed release, update progress and log tail |
| GET  | `/diagnostics/performance` | how fast the service answers here (see "Performance") |
| POST | `/update/start` | start the GitHub update (Windows release only) |
| GET  | `/update/agent` | the display agent of the requesting PC: present, version, current |
| POST | `/update/agent` | push this release's agent files to it; waits until it is back |
| GET  | `/update/agents` | the same for every PC the service sends to (Ziel-PCs, desktop profiles, song display, this PC) |
| POST | `/update/agents` | start every agent again, all at once (the Update key uses this): one that is behind through its self-update, a current one through a plain restart; per PC `updated`, `restarted`, `self_update: false` (too old) or `present: false` (not reachable) |
| POST | `/panic/disable` | block all sends (tracking continues) |
| POST | `/panic/enable` | re-enable sends |

Groups created/edited in the UI are persisted to `groups.json` next to
`config.yaml`; the `groups:` block in `config.yaml` is only the initial seed, so
your hand-written config (comments, mixer/safety settings) is never overwritten.
Group capture requires a connected mixer and known mute states for every
channel. It stores only unmuted channels, blocks if any included channel lacks
a safe observed fader value, and saves those values as the group's **Use All**
presets. Muted channels are omitted.
All group changes can be issued with POST requests. For example:

```bash
curl -X POST http://localhost:8765/groups/drums/update \\
  -H 'Content-Type: application/json' \\
  -d '{"channels":[1,2,3,4]}'
curl -X POST http://localhost:8765/groups/drums/delete
```

Blocked operations return HTTP **409** (unsafe/stale/disabled/no connection),
**404** (unknown group), or **400** (invalid channel), each with a JSON `reason`.

**No login:** the API has no authentication. Anyone who can reach port 8765
can mute, move faders, edit groups, start the update and add desktop profiles,
and a `program` profile starts any `.exe` on its target PC. Run the service
only in a trusted network (the mixer network) and never forward the port to
the internet.

### Group semantics

Group actions are **all-or-nothing**: if any channel is unsafe, the whole action
is blocked and nothing is sent (unless `allow_partial_groups: true`). Group
*toggle* unmutes only when **all** channels are currently muted, otherwise mutes.

**Solo on unmute** (`safety.exclusive_group_unmute`, default on): unmuting a
group also **mutes every other channel** (buses included, unless a bus is in the
group) — so the group becomes the only thing audible. Muting a group does the
opposite of nothing to the others — it leaves them exactly as they were. Other
channels that have no safe (observed) fader value are **skipped**, not forced,
and reported under `others_skipped` in the response.

## Stream Deck

Configure buttons to run HTTP requests — never raw bytes:

```bash
curl -X POST http://localhost:8765/groups/drums/toggle
curl -X POST http://localhost:8765/channels/2/mute
curl -X POST http://localhost:8765/channels/2/unmute
curl -X POST http://localhost:8765/program/next     # Programm: "Weiter"
curl -X POST http://localhost:8765/program/next -H 'Content-Type: application/json' \
     -d '{"expected_next_id": "<id>"}'                # only if that row is still next
```

PowerShell (Windows):

```powershell
Invoke-WebRequest -Method POST http://localhost:8765/groups/drums/toggle
```

## RTSP-Kameras im Web

Das Kamerapanel nimmt RTSP-Adressen ueber **Kamera** auf. Adressen muessen auf
eine private IPv4-Kamera zeigen und duerfen keine Zugangsdaten enthalten;
Benutzername und Passwort kommen in die separaten Felder. Die Weboberflaeche
spielt RTSP nicht direkt ab: Der Dienst startet MediaMTX und zeigt das Bild
per WebRTC in einer responsiven Kachel (siehe unten). Quellen werden nur abgerufen,
waehrend ein Viewer verbunden ist.

MediaMTX muss zusaetzlich auf dem Service-PC installiert sein. Lade die
passende Windows-Version von den [offiziellen Releases](https://github.com/bluenviron/mediamtx/releases),
entpacke `mediamtx.exe` und setze `MEDIAMTX_PATH` als Systemvariable, zum Beispiel:

```powershell
[Environment]::SetEnvironmentVariable("MEDIAMTX_PATH", "C:\Tools\mediamtx.exe", "Machine")
```

Danach den Mixer-Service neu starten. Auf iPad und anderen PCs muss nichts
installiert werden.

### Kamerabild mit geringer Verzoegerung (WebRTC fuer alle Geraete)

Jede Kachel laedt `camera-player.html?cam=<kamera>` vom Dienst. Der Player
verbindet sich per WebRTC, auf jedem Geraet (iPad, andere PCs, Streaming-PC):

- **Signalisierung** (WHEP: ein HTTP-POST mit dem Angebot des Browsers) geht
  ueber den Service-Port 8765 (`/camera-webrtc/<kamera>/whep`,
  `app/camera_webrtc.py`). MediaMTX lauscht dafuer nur noch auf
  `127.0.0.1:8889`; Port 8889 muss nicht mehr freigegeben sein.
- **Bild** kommt direkt von MediaMTX ueber Port **8189**, per UDP oder, wo UDP
  verworfen wird, per TCP. Gemessen auf einem Mac (Python-Testsender anstelle
  von MediaMTX, Player im Browser, Signalisierung ueber den Dienst): ca. 40 ms
  vom Senden bis zum fertigen Bild. Kamera-Encoder und WLAN kommen dazu
  (typisch 100-300 ms), HLS liegt dagegen mehrere Sekunden zurueck.
- **Rueckfall:** Kommt die WebRTC-Verbindung binnen 6 s nicht zustande (Port
  8189 gesperrt), zeigt die Kachel dasselbe Bild als HLS ueber Port 8765
  (`/camera-hls/<kamera>/`, MediaMTX nur auf `127.0.0.1:8888`) und oben links
  ein kleines **HLS**. Das Bild ist dann mehrere Sekunden verzoegert. Siehst du
  „HLS“, ist die Firewall am Streaming-PC noch nicht richtig eingerichtet.
  Bricht ein laufendes WebRTC-Bild ab (Kamera weg, Dienst-Neustart), verbindet
  der Player neu und bleibt bei WebRTC.

**Sparbild:** Zwei Kamerabilder in voller Bewegung (je 1080p, 30 Bilder/s) kosten
den Browser ein Mehrfaches der uebrigen Seite, und am Streaming-PC braucht OBS
diese Leistung. Dort (Aufruf ueber `localhost` oder die eigene Adresse, `this_pc`
in `GET /camera-streams`) zeigt die Seite deshalb ab Werk nur die Keyframes, also
etwa ein Bild pro Sekunde; oben links steht dann „Sparbild“. iPad und andere PCs
zeigen volle Bewegung. Die Taste **Sparbild** im Abschnitt Kameras schaltet um,
gemerkt je Geraet. Wird eine Kamera von dieser Seite aus bewegt (Preset, Schwenken,
Zoom), laeuft ihr Bild bis 15 s danach voll, im Vollbild immer. Liegen die Keyframes
einer Kamera mehr als 4 s auseinander oder kann der Browser es nicht
(`RTCRtpScriptTransform`), bleibt es bei voller Bewegung. Der Netzverkehr aendert
sich nicht. Noch sparsamer, fuer alle Geraete: bei der Kamera den zweiten, kleineren
RTSP-Stream eintragen.

`install-service.ps1` (laeuft auch bei jedem Update) richtet die Firewall dafuer ein:

- Regeln fuer **UDP und TCP 8189**, fuer **alle Netzwerkprofile**
  (Domaene, Privat, Oeffentlich), aber nur fuer private Absender
  (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`). Bisher galt die Regel nur
  im Profil „Privat“ und nur fuer `LocalSubnet`; ist das Netz des PCs als
  „Oeffentlich“ eingestuft, griff sie nicht, und das iPad bekam kein
  WebRTC-Bild. Der Port selbst liefert nichts ohne eine ueber den Dienst
  ausgehandelte Sitzung.
- Die alte Regel fuer TCP 8889 wird entfernt.
- **Blockier-Regeln fuer `mediamtx.exe`** werden entfernt. Windows legt sie an,
  wenn die Rueckfrage „Zugriff zulassen“ einmal abgebrochen wurde (z. B. nach
  einem manuellen Start von `mediamtx.exe`); eine Blockier-Regel schlaegt jede
  Zulassen-Regel.
- Das Skript zeigt, wie jedes Netzwerk eingestuft ist, und warnt bei
  „Oeffentlich“ (die Regel fuer die Weboberflaeche, TCP 8765, gilt nur fuer
  „Privat“) und bei „Alle eingehenden Verbindungen blocken“.

**Einmalig am Streaming-PC nach dem Update:**

1. Update wie gewohnt einspielen (UPDATE-Taste bzw. `update-from-github.ps1`);
   das fuehrt `install-service.ps1` als Administrator aus und setzt die Regeln.
   Alternativ `install-service.ps1` direkt in einer Administrator-PowerShell
   starten.
2. Die Ausgabe des Skripts lesen: Steht dort bei einem Netzwerk „Public“, das
   Netz auf „Privat“ stellen (Einstellungen > Netzwerk und Internet >
   Ethernet > Netzwerkprofiltyp: Privat, oder
   `Set-NetConnectionProfile -InterfaceAlias "<Name>" -NetworkCategory Private`).
3. Auf dem iPad die Seite neu laden. Erscheint in der Kachel kein „HLS“, laeuft
   WebRTC. Den TCP-Weg pruefst du von einem anderen Windows-PC aus mit
   `Test-NetConnection 192.168.188.20 -Port 8189`.

Laeuft zusaetzlich eine andere Firewall (Virenscanner-Suite), braucht sie
dieselbe Freigabe fuer UDP und TCP 8189. Bei mehreren Netzwerkkarten (z. B.
eigene Karte fuer das Kameranetz 192.168.5.x) meldet MediaMTX alle Adressen;
der Browser waehlt die erreichbare. Klappt das nicht, `CAMERA_WEBRTC_HOST` als
Systemvariable auf die LAN-Adresse setzen, unter der iPad und PCs den Dienst
erreichen (z. B. `192.168.188.20`).

**Kamera-Einstellungen fuer wenig Verzoegerung** (an der Kamera selbst, nicht
im Dienst einstellbar):

- Codec **H.264** ohne B-Frames (Profil Baseline oder Main). H.265 koennen
  nicht alle Browser per WebRTC abspielen.
- **Keyframe-Abstand (GOP/I-Frame-Intervall) ca. 1 s**, also gleich der
  Bildrate (z. B. 25 bei 25 fps, 30 bei 30 fps). Ein neuer Betrachter sieht
  erst ab dem naechsten Keyframe ein Bild, und der HLS-Rueckfall kann ein
  Segment nur an einem Keyframe beginnen: Bei 4 s Abstand liegt HLS deutlich
  weiter zurueck.
- Konstante Bitrate passend zum WLAN (fuer 1080p etwa 4-6 Mbit/s); das iPad
  im 5-GHz-WLAN betreiben.

Kameraliste und Relay-Konfiguration liegen in `camera_streams.json` und
`mediamtx-cameras.yml` neben `config.yaml`; beide koennen Zugangsdaten
enthalten. `mediamtx.log` kann ebenfalls Quelladressen protokollieren. Diese
Dateien sind vom Git ausgeschlossen und sollten wie Zugangsdaten behandelt
werden. Der Dienst hat keine Web-Anmeldung: nur in einem vertrauenswuerdigen
LAN verwenden und Kamera-Zugangsdaten nicht ueber ein untrusted WLAN eingeben.
MediaMTX leitet Codecs unveraendert weiter; fuer breite Browser-Kompatibilitaet
sollte die Kamera H.264 ohne B-Frames liefern.

Heisst eine Kamera **Cam1** oder **Cam2** (Gross-/Kleinschreibung und
Leerzeichen egal), zeigt ihre Kachel unter dem Bild die VISCA-Steuerung dieser
Kamera: ihre Preset-Tasten (das zuletzt aufgerufene Preset leuchtet), vier
Pfeiltasten zum Schwenken/Neigen in zwei Reihen wie die Pfeiltasten einer
Tastatur, oben neben ↑ **Zoom −** (links) und **Zoom +** (rechts).
Pfeile und Zoom bewegen die Kamera nur, solange die Taste gedrueckt ist;
Loslassen (auch neben der Taste), Fensterwechsel oder spaetestens 30 s
(Schwenken) bzw. 15 s (Zoom) stoppen sie
(`POST /cameras/{cam1|cam2}/pan-tilt` mit
`{"direction": "left"|"right"|"up"|"down"|"stop"}`,
`POST /cameras/{cam1|cam2}/zoom` mit `{"direction": "in"|"out"|"stop"}`).
Eine gehaltene Pfeiltaste wiederholt ihre Richtung jede Sekunde; kommt 3 s
lang weder Wiederholung noch Stop an (z. B. WLAN weg), stoppt der Dienst die
Kamera selbst.

Rechts daneben steht **Cam N Live**: dieselben Tasten
wie in der Steuerung (`native-obs-camN-live`,
gedrückt über `POST /companion/buttons/{id}/press`) mit denselben Farben aus
`GET /obs/status` (rot = live, grün = in
der Vorschau). Eine Taste, die aus der Steuerung entfernt wurde, fehlt auch
hier. Einen Bibel-Schlüssel gibt es in diesem Bereich nicht mehr. In einer schmalen Kachel steht Cam N Live unter den Pfeiltasten.

Jede Preset-Taste zeigt ihre Nummer vor dem Namen („3 · Kanzel“), ebenso die
Preset-Auswahl der Programmzeilen. Rechts neben „Presets“ fährt
**Nr. [ ] Anfahren** jede Preset-Nummer 1 bis 16 an, auch eine ohne Namen in
der App (`POST /cameras/{cam1|cam2}/preset/recall` mit `{"preset": 11}`;
derselbe Weg wie eine Preset-Taste). „⋮“ der Kamera → **Aktuelle Position
speichern** fragt Nummer und Name; vorbelegt ist die kleinste Nummer, die in
der App keinen Namen hat und die nichts benutzt. Die Kamera speichert dort
ihre aktuelle Position (VISCA `81 01 04 3F 01 pp FF`), der Dienst den Namen
(`POST /cameras/{cam1|cam2}/presets` mit `{"preset", "name", "overwrite"}`).
Hat die Nummer schon einen Namen oder benutzt sie eine Programmzeile, ein
Shortcut, eine Vorlage oder eine Taste der Steuerung, antwortet der Dienst ohne `"overwrite": true` mit 409, dem
Namen und der Liste `users`, und die Seite fragt, ob überschrieben werden
soll (`GET /cameras/{cam1|cam2}/presets/usage` liefert diese Liste für alle
Nummern). „In der App ohne Namen“ heißt nicht, dass die Kamera dort nichts
gespeichert hat (Companion, Fernbedienung). Zwei gleichzeitige Speichervorgänge
derselben Kamera laufen nacheinander. Nummern ohne Katalog-Taste stehen als
`saved_camera_presets` in `companion_buttons.json`.

Die Kamera-Tasten (Presets, Zoom) stehen seit Katalog-Version 7 nicht mehr in
der Steuerung; eine bestehende `companion_buttons.json` wird beim Start
umgestellt (umbenannte Presets behalten ihre Beschriftung im Kamera-Bereich).
Programmpunkte rufen die Presets weiter per ID auf.

## Dateien und Programme auf Netzwerk-PCs oeffnen

Die Webseite zeigt je Profil aus `desktop_display.profiles` einen Action Button.
Jedes Profil hat seine eigene `target_ip`; Bild und Programmeinstellungen
werden auf dem jeweiligen Ziel-PC ausgefuehrt. Der Windows-Agent muss dort als
angemeldeter Benutzer laufen, weil der Mixer-Webdienst als Windows-Dienst keine
Fenster auf dem Desktop anzeigen kann.

### Ziel-PCs

In der Weboberfläche wird keine IP-Adresse eingetippt: Profile, Liedanzeige und
Datei-Aktionen im Programm wählen **Streaming PC** oder **Anzeige PC** (mit der
IP in Klammern). Namen und Adressen der beiden stehen im Fenster **Ziel-PCs**
(Taste im Kopf der Desktop-Sektion oder „PCs…“ neben jeder Auswahl), gespeichert
in `target_pcs.json` neben `config.yaml` (Start: Streaming PC `192.168.188.20`,
Anzeige PC `192.168.188.11`). Wird dort eine Adresse geändert, stellt der Dienst
alles um, was die alte Adresse benutzt: Profile in `config.yaml` (nur die
`target_ip`-Zeile), Liedanzeige, Auswahl für „Alles ausschalten“ sowie
Datei-Aktionen in Programmzeilen und Vorlagen; ein Tausch der beiden Adressen
klappt ebenso. Eine Adresse, die zu keinem der beiden PCs passt, bleibt als
„Andere IP“ erhalten. API: `GET /target-pcs`, `PUT /target-pcs`
`{"pcs": [{"id": "streaming"|"display", "name", "ip"}, …]}`.

Beispielprofil fuer das QR-Bild auf PC `.11`:

```yaml
desktop_display:
  enabled: true
  token_env: "DESKTOP_AGENT_TOKEN"
  profiles:
    gemeindegaben:
      title: "Gemeindegaben-QR"
      kind: "image"
      path: 'I:\Googledrive\Streamingbilder\GemeindegabenQR.png'
      target_ip: "192.168.188.11"
      fullscreen: true
      monitor: 2
```

Weitere Profile erhalten eigene IDs und Ziel-IPs.

**Art der Taste:** Oben im Profilfenster wird gewählt, was die Taste ist:
**Datei / Link** (der Pfad wie unten), **Mission Spotlight** oder **Uhr**. Die
beiden besonderen Arten haben kein Pfadfeld; es bleiben
Ziel-PC, Monitor, Vollbild und Position. Gespeichert
werden sie in den Feldern, die `config.yaml` schon immer hatte
(`app/profile_kind.py`, `type_of` / `type_fields`): Uhr als `path: "clock:"`
(`kind: image`), Mission Spotlight als
`mission_spotlight: true`. `GET /desktop/profiles` nennt die Art als `type`
(`path`, `spotlight`, `clock`); beim Speichern schickt die Seite
`type` und nur bei `path` einen Pfad (Pfad, `kind` oder `mission_spotlight`
zu einer besonderen Art: 400; `clock:` / Spotlight als Datei: 400).
Eine Seite ohne `type` (ältere Seite im Cache) speichert wie bisher. An den
Display-Agenten geht nichts Neues: Uhr und Spotlight wie bisher.

Die frühere Art **Bibeltext** (`path: "bible:"`) ist entfallen: Beim Start des
Dienstes werden vorhandene Bibeltext-Tasten zu Bibel-Ausgaben (ihr PC, ihre
Monitore, Vollbild); ihre Schritte in Programmzeilen werden zum Schritt
„Bibeltext“ (`@bible`). Gelöscht wird eine Taste erst, wenn ihre Ausgaben
gespeichert sind und ihr ganzer Eintrag in `bibeltext_keys_backup.json` neben
`config.yaml` steht (Logzeile „Bibeltext key X deleted (backup in …)“);
sonst bleibt sie, das Log sagt warum, und der nächste Start versucht es
wieder. Ein Schritt einer gelöschten Bibeltext-Taste in einer alten
Programmdatei (gefunden über ihre ID oder ihren Namen in der Sicherung) wird
beim Import ebenfalls „Bibeltext“. Eine neue anlegen: 400; eine alte drücken
oder schließen: 410.

Bibel-Fenster, die ein Neustart auf Anzeige-PCs offen gelassen hat
(`bible_screens.json`), schließt der Dienst beim nächsten Start (best effort).
Zeigen, Blättern, Ausblenden und das Abschalten einer Ausgabe laufen einzeln
nacheinander; OBS und die PCs werden dabei gleichzeitig angesprochen, jedes
mit eigener Zeitgrenze, so hält ein hängendes OBS die Monitore nicht auf. Ein
Agent ohne das Feature `bible` (älterer Display Service) bekommt den Text im
Liedfenster; eine Ablehnung eines aktuellen Agenten ist ein Fehler, kein
Rückfall. In „Zuletzt gezeigt“ steht nur, was mindestens eine Ausgabe
erreicht hat.

`kind` ist `image`,
`program`, `file` oder `audio`. Im Profilfenster wird die Art nicht mehr
gewählt: der Dienst leitet sie beim Speichern aus dem Pfad ab
(`app/profile_kind.py`), das Fenster zeigt sie vorher als „Erkannt: …“.
Bildendungen, die der Agent zeigen kann (PNG, JPG, GIF, BMP, WebP, TIFF, ICO;
nicht SVG und HEIC), ergeben `image`, Audioendungen und YouTube-Links `audio`
(Groß-/Kleinschreibung von Schema und Host egal, gespeichert wird der Link
klein), `.exe` `program`, alles andere `file` (Video, PDF, Folien, `.url` …;
Windows öffnet die Datei mit der Standard-App, `.lnk`, `.bat` und `.cmd` führt
es aus). Ein Pfad ohne Endung (z. B.
`…\obs64*`) und ein Mission-Spotlight-Ordner sagen nichts: ein bestehendes
Profil behält dann seine Art (Spotlight-Audio bleibt Audio, ein Programm wird
mit Spotlight zu `file`), ein neues wird `file`. Ein
bestehendes Profil behält seine gespeicherte Art, solange Pfad und Mission
Spotlight gleich bleiben; ein `kind` von einer älteren Seite zählt nur bei
einem Pfad ohne Endung. Bei `program` muss `path` auf eine `.exe` zeigen;
`args` ist eine Liste separater Argumente, die ohne Shell gestartet werden.
Bei `file` oeffnet Windows die Datei mit der Standardanwendung. `monitor` ist
1-basiert; `fullscreen` aktiviert fuer Bilder bzw. Programmfenster den
Vollbildmodus. Bei `fullscreen: false` legt `position` die Ausrichtung des
Fensters fest: `top-left` (Standard), `top-right`, `bottom-left`,
`bottom-right` oder `center`. Ein Bild in einer Ecke fuellt wie beim Einrasten
in Windows ein Viertel des Arbeitsbereichs (ohne Taskleiste); bei `center`
richtet sich das Fenster nach dem Bild. Nach Aenderung der Konfiguration von Hand den
Service neu starten.

**Mission Spotlight** (Art „Mission Spotlight“, `mission_spotlight: true`):
Alle Spotlight-Tasten nehmen **einen** Ordner, eine Einstellung des Dienstes
(`mission_spotlight.json` neben `config.yaml`; im Profilfenster bei Mission
Spotlight „Ordner…“, API `PUT /desktop/spotlight` `{"folder": "I:\\Mission Spotlight"}`).
Eine neue Spotlight-Taste ist `kind: file` (das Video der Woche: der Agent
spielt Videos in mpv, anderes öffnet die Standard-App) und hat `path: ""`.
Tasten von früher hatten den Ordner als `path`: beim Start wird der erste
davon die Einstellung, wenn noch keine gesetzt ist (Logzeile; nennt Tasten mit
anderem Ordner), `config.yaml` bleibt unverändert. Ihr alter Ordner zählt nur,
solange kein Ordner eingestellt ist; Art (auch Bild oder Audio) und Ordner
bleiben beim Bearbeiten erhalten. Ohne jeden Ordner lehnt die Taste ab („noch
kein Ordner festgelegt“), es wird nichts gesendet. Beim Ausloesen nimmt der Service
Jahr und Quartal des heutigen Datums und die Woche darin und schickt `<Ordner>\<JJJJ>_<Q>.Quartal\<WW>*`; der
Agent nimmt die Datei, deren Name mit der zweistelligen Woche beginnt, z. B.
`I:\Mission Spotlight\2026_3.Quartal\01_Testvideo.mp4` (bei mehreren die neueste;
Ordner ohne Jahr, z. B. `3.Quartal`, werden nicht mehr beachtet).
Die Woche zaehlt in Kalenderwochen von Montag 00:00 (= Sonntag 24:00): Woche 01
ist die Woche mit dem ersten Tag des Quartals (sie kann kurz sein, z. B.
1.–4. Okt. 2026), jeder weitere Montag beginnt die naechste Woche. Massgebend ist
die Uhr des Streaming-PCs (Ortszeit), die Woche wechselt also um Mitternacht
von Sonntag auf Montag.
Das Profilfenster zeigt den Ordner, das aktuelle Jahr, Quartal und die Woche.
Videos (`.mp4`, `.mov`, `.mkv`, …; ein Datei-Profil wie Mission Spotlight
oder eine Datei im Programmpunkt) spielt der Agent selbst in **mpv**, wenn er
dort eine echte `mpv.exe` findet (nicht MPV.NET, keine Store-App) auf dem
eingestellten Monitor (Monitor N wie bei Bildern; mpv bekommt dessen Nummer in
Windows' eigener Reihenfolge, `--screen` / `--fs-screen`, denn `--screen-name`
kennt mpv unter Windows nicht), bei Vollbild-Profilen im Vollbild per mpv
(`--fs`). Das Video liegt immer **über allen anderen Fenstern** (`--ontop`, und
der Agent setzt das Fenster nach dem Start noch einmal nach oben). Den Fokus
nimmt es nur, wenn sonst niemand die Tastatur hat (nichts, der Desktop, die
Taskleiste oder ein Fenster des Agenten vorne, auf dem Beamer-PC der
Normalfall); ein anderes Programm vorne behält ihn. `--focus-on=open` ist mpvs
Standard und wird nicht genannt, weil ältere mpv-Versionen unbekannte Optionen
ablehnen und dann gar nicht starten. Am Ende bleibt
das letzte Bild stehen, bis der nächste Programmpunkt es schließt. So kennt der
Agent das Fenster, schließt es, wenn das Programm weitergeht, und startet nie
zwei Player für dasselbe Profil. Befehlszeile und Monitor stehen im Agent-Log.
Ohne mpv (oder mit einem älteren Agent) öffnet die Standard-App das Video wie bisher.

**Mehrere Monitore** (`monitors: [1, 2, 3]`, im Dialog mehrere Monitor-Tasten):
jede sichtbare Quelle zeigt auf jedem gewählten Monitor ihres PCs dasselbe, startet
zusammen und schließt zusammen (Stopp, `/close`, Programm geht weiter, Stopp im
Medien-Dock) – `app/monitors.py`. Bild und Uhr: ein Agent-Fenster je Monitor;
Dokument: ein Fenster je Monitor, geblättert wird auf allen; Video: ein mpv je
Monitor, nur der erste mit Ton (`--no-audio` für die anderen), Pause, Springen
und Neustart im Medien-Dock setzen die anderen auf Stelle und Zustand des ersten
(bestmöglich synchron); Webseite: ein Edge/Chrome je Monitor mit eigenem
Profilordner (`<Taste>` für den ersten, `<Taste>.m<N>` für Monitor N; ein Punkt
kommt in keiner Taste vor, also gibt es keine Verwechslung), nur der erste mit Ton
(`--mute-audio`); Mission Spotlight: je nach Datei der Woche (ein Bild in einem
Datei-Profil zeigt der Agent dann selbst). Programme, Audio, der Bibeltext und
Dateien, die Windows mit ihrer App öffnet (ein Fenster), bleiben auf einem
Monitor; ein Programmpunkt-Schritt nimmt die Monitore seiner Taste, wenn seine
Datei das kann. Videos, Webseiten und die Uhr auf mehreren Monitoren braucht
einen Agent mit dem Merkmal `monitors` (`/info` „features“); ein älterer bekommt
nur den ersten Monitor, und die Antwort (Toast) sagt „Nur auf Monitor N gezeigt …
bitte über UPDATE aktualisieren“.
Endet der erste mpv (beendet, abgestürzt), enden seine stummen Kopien mit ihm –
nichts läuft ohne Ton und Steuerung weiter. Fehlt ein weiterer Monitor oder
startet dort nichts, zeigen die anderen trotzdem (Video, Webseite, Uhr, Bild);
fehlt der erste, wird wie bisher nichts gezeigt. Nur der erste Monitor holt sich
den Vordergrund; jede mpv-Instanz schreibt ihr eigenes Log (`mpv-video.log`,
`mpv-video-m2.log`, …).

**Platzhalter `*` in Pfaden:** In allen Pfaden (Profile, Datei-Aktionen im
Programm, Liederbibliothek) steht `*` fuer einen unbekannten Teil eines Namens,
auch eines Ordners, z. B. `I:\Musik\Ansage_*.mp3`,
`C:\Program Files\obs-studio*\bin\64bit\obs64.exe` oder
`C:\Users\*\foilpresenter Bibliothek`. Der Display-Agent setzt ihn auf dem
Ziel-PC ein; passen mehrere Eintraege, gilt der zuletzt geaenderte. Ein
Programmpfad schreibt den Platzhalter vor der Endung (`obs64*.exe`), sonst wird
er nicht als Programm erkannt; ein älteres Profil, das auf `*` endet, bleibt
Programm, dann kommen nur `.exe`-Dateien in Frage. Programme auf Netzlaufwerken bleiben auch mit `*`
gesperrt. Der Platzhalter braucht den aktuellen Display-Agent auf dem Ziel-PC;
die Update-Taste aktualisiert die Display-Agents aller PCs mit und startet sie
immer neu, auch wenn sie schon aktuell sind (dann über `POST /restart` am
Agenten, auf demselben Weg wie nach einem Update). Findet der
Agent keine passende Datei, nennt die Meldung Muster und Ordner.

Ein `audio`-Profil enthaelt den Pfad zu einer Musikdatei auf dem Ziel-PC. Dort
muss mpv installiert sein. Der Agent sucht es in dieser Reihenfolge: die
Variable `MPV_PATH`, `PATH` (auch der Benutzer- und System-PATH aus der
Registry), der Agent-Ordner, WinGet (Links und Pakete, Benutzer und System),
scoop, Chocolatey, `Program Files`, `Program Files (x86)` und
`%LOCALAPPDATA%\Programs` (dort auch Ordner, deren Name „mpv“ enthaelt: winget
`shinchiro.mpv` installiert nach `C:\Program Files\MPV Player` und setzt kein
PATH) und der Installationsordner, den ein Installer in der Registry eintraegt
(Programme und Features, Name mit „mpv“, ohne MPV.NET). Ein echtes `mpv.exe` geht immer vor MPV.NET (`mpvnet.exe`, auch wenn
`MPV_PATH` darauf zeigt): MPV.NET startet langsam, und sein Steuerkanal
antwortet nicht; es wird nur genommen, wenn sonst nichts da ist. Dasselbe gilt
fuer jedes Programm unter einem `WindowsApps`-Ordner (Store-Apps und ihre
Aufruf-Aliasse). Die Registry wird in der 64- und der 32-Bit-Ansicht gelesen,
`%ProgramFiles%` in den Eintraegen aufgeloest; `mpv_search` nennt sie immer,
auch wenn kein Eintrag passt. Statt
`mpv.com` (Konsolen-Huelle) wird das `mpv.exe` daneben gestartet. yt-dlp (fuer
YouTube-Links) genauso, zuerst neben mpv. Ein Play nimmt den Pfad der letzten
Suche im Hintergrund (hoechstens 5 Minuten alt, Datei noch vorhanden,
`MPV_PATH`/`YTDLP_PATH` unveraendert, kein MPV.NET und keine Store-App) und
sucht nur sonst neu, damit mpv ohne Ordnersuche startet. Startet der Agent ohne die Umgebung des Benutzers (nach dem Selbst-Update
startet ihn Windows ueber WMI neu), uebernimmt er fehlende Benutzer- und
System-Variablen und PATH-Eintraege beim Start aus der Registry. Findet er mpv
nicht, nennt die Meldung die durchsuchten Orte; der Update-Dialog zeigt pro PC
„mpv nicht gefunden“, und `GET /update/agents` liefert pro Agent `mpv`, `ytdlp`
(Pfad oder `null`), `restored_env` (beim Start ergaenzte Variablen),
`mpv_search` (jeder durchsuchte Ort mit dem Fund) und `agent_user` /
`agent_localappdata` (das Windows-Konto, unter dem der Agent laeuft: ein
Programm, das ein anderes Konto nur fuer sich installiert hat, findet er nicht). Die Audio-Kachel spielt den Titel ohne Player-Fenster ab; ein
erneuter Play-Klick ersetzt die laufende, vom Agenten gestartete Wiedergabe.
Stop beendet nur diesen Agenten-Player, keine anderen mpv-Instanzen.
Auch jede Kachel, die etwas zeigt (Bild, Video, Dokument; nicht Programme wie
OBS), hat ein rotes **Stop**: es schließt das auf ihrem PC, egal ob von Hand
oder vom Programmablauf gestartet (`POST /desktop/{id}/close`; ein mpv-Video
endet, ein Dokument wird ausgeblendet, ein Bild nur, wenn es noch das dieser
Kachel ist; der Agent ignoriert es für einen neueren Start). Meldet der Agent,
dass nichts davon offen war, kommt „War nicht offen“; ein PC, der nicht
antwortet, meldet sich nach 2 s. Der Agent
laeuft im angemeldeten Benutzerkonto, sodass die normale Windows-Audioausgabe
des Ziel-PCs verwendet wird. Bei Netzwerkdateien muss der Pfad fuer dieses
Benutzerkonto erreichbar sein; ein UNC-Pfad ist robuster als ein verbundenes
Laufwerk.

Damit die Musik sofort startet, spielt der Agent eine lokale Kopie der Quelle
(`%LOCALAPPDATA%\MixerMuteDisplayAgent\audio-cache`, hoechstens 4 GB, je Datei
hoechstens 1 GB, nur Audiodateien: mp3, wav, flac, m4a, aac, ogg, opus, wma;
es bleiben immer mindestens 2 GB frei). Auf einem Google-Drive-Laufwerk
(`I:\GoogleDrive`) laedt Drive eine Datei erst beim Oeffnen, mpv kann darauf
warten. Bei YouTube-Links laedt yt-dlp den Ton einmal herunter. Die Kopien
entstehen im Hintergrund: fuer die Audioquellen, die der Dienst bei jeder
Abfrage von `/update/agents` mitschickt (jede offene Seite alle 30 s und bei
jedem Update; der Agent schaut sich jede Quelle hoechstens alle 5 Minuten an
und versucht eine fehlgeschlagene erst nach einer wachsenden Pause wieder,
5 Minuten bis 1 Stunde), beim Start des Agenten fuer die zuletzt geschickte
Liste, und nach einem Play ohne Kopie (das spielt dann noch direkt von der
Quelle). Eine geaenderte Datei (Groesse oder Aenderungszeit) spielt nie die
alte Kopie. Wo mpvs letzter Start
Zeit gebraucht hat, liefert `GET /update/agents` pro Agent unter `audio_start`
(aus mpvs eigenem Log: Sekunden bis Datei offen, Audioausgabe bereit, Ton
laeuft, und die laengsten Pausen bis zum ersten Ton mit den Logzeilen davor
und danach).

Beispiel fuer eine Systemvariable auf dem Ziel-PC:

```powershell
[Environment]::SetEnvironmentVariable("MPV_PATH", "C:\Tools\mpv\mpv.exe", "Machine")
```

Die Wiedergabesteuerung verwendet `POST /desktop/{profile_id}/audio/play` und
`POST /desktop/{profile_id}/audio/stop`.

**YouTube statt Datei**: Im Audio-Profil darf statt eines Pfades ein YouTube-Link
stehen (`youtube.com/watch?v=…`, `youtu.be/…`, `music.youtube.com`, Shorts,
Live). Der Link wird beim Eintippen erkannt, das Profil wird dabei automatisch
zu *Audio*. Der Agent spielt nur den Ton ohne Fenster (mpv holt ihn mit
yt-dlp), nur das eine Video (keine Playlist); Ein-/Ausblenden und Stop wie bei
einer Datei, das Einblenden beginnt erst, wenn der Ton wirklich läuft (Laden
dauert ein paar Sekunden). Andere Web-Adressen nimmt der Agent nicht an.
Dafür braucht der Ziel-PC zusätzlich **yt-dlp**. Der Display Service holt es
sich selbst, wenn er keins findet (Agenten mit dem Feature `ytdlp_install`):
beim Start und beim ersten YouTube-Start lädt er im Hintergrund das offizielle
`yt-dlp.exe` aus den GitHub-Releases von yt-dlp nach
`%LOCALAPPDATA%\MixerMuteDisplayAgent\tools\yt-dlp.exe`. Nur über HTTPS und nur
von GitHub (auch jede Weiterleitung); die Datei muss zu ihrer Zeile in
`SHA2-256SUMS` desselben Releases passen, sonst wird sie verworfen und nie
gestartet. Sie wird erst als Temp-Datei geschrieben und dann umbenannt.
Solange das läuft, meldet ein Start sofort „yt-dlp wird gerade auf dem … geladen,
gleich nochmal versuchen“. Die eigene Kopie wird höchstens einmal am Tag mit dem
neuesten Release verglichen und bei einer neuen Version ersetzt (YouTube ändert
sein Format öfter); ein fehlgeschlagener Versuch wartet eine Stunde, ein
YouTube-Start versucht es sofort wieder. Ein selbst installiertes yt-dlp
(`winget install yt-dlp.yt-dlp`, `yt-dlp.exe` neben `mpv.exe`, PATH oder die
Variable `YTDLP_PATH`) hat immer Vorrang und wird nie angefasst; aktuell hält
man es mit `winget upgrade yt-dlp.yt-dlp` bzw. `yt-dlp -U`. Mit
`YTDLP_AUTO_INSTALL=0` lädt der Agent nichts. Klappt das Laden nicht (kein
Internet), meldet „Play“, dass yt-dlp fehlt, mit dem Grund und wie man es
installiert. Der Stand steht pro PC in `GET /update/agents` (`ytdlp`: der
gefundene Pfad, `ytdlp_own`: `state` none/downloading/installed/failed,
`tag`, `error`, `checked_at`). Ältere Agenten laden nichts selbst; der Agent
auf dem Ziel-PC braucht die neue Version (Update-Knopf).

**Ein-/Ausfaden:** Im Profil-Editor eines Audio-Profils schaltet
**Ein-/Ausfaden** sanftes Ein- und Ausblenden ein. Play blendet ueber die
eingestellte Dauer (Standard 5 s) **von 0 auf 100 %** ein; das macht mpv
selbst (Audiofilter `afade`) ab dem ersten Ton, die Musik startet also so
schnell wie ohne Fade. Stop blendet ueber mpvs Steuerkanal (IPC-Pipe) auf 0
aus und beendet erst dann den Player; antwortet der Steuerkanal nicht, endet
die Musik bei Stop sofort (im Agent-Log steht dann der Windows-Fehler).
Eine Lautstaerke-Einstellung gibt es nicht, das Mischpult wird nicht
angefasst. Die Lautstaerke im Saal stellst du am
Mischpult-Kanal des Ziel-PCs ein. In `config.yaml`:

```yaml
    hintergrundmusik:
      kind: "audio"
      path: 'I:\Musik\Hintergrund.mp3'
      fade: true
      fade_seconds: 5
```

Fruehere Versionen hatten eine Zielstufe `fade_db` (Standard -30 dB). Eine
solche Zeile in einer alten `config.yaml` wird ignoriert; gefadete Musik kommt
deshalb jetzt bis zu 30 dB lauter aus dem Ziel-PC als vorher. Den Pegel einmal
am Mischpult (Gain/Fader des PC-Kanals) neu einstellen.

Dafuer muss der Desktop-Agent auf dem Ziel-PC aktuell sein; ein aelterer Agent
lehnt Play/Stop mit Fade ab (die Meldung sagt das), ohne Fade laeuft alles wie
bisher. Dateien, die ein Programmpunkt direkt abspielt, werden nicht gefadet.

**Wenn die Musik nicht startet:** Die Meldung nennt den Grund, z. B. „mpv ended
at once (exit code 2): Could not open audio device“ (kein Audiogerät, etwa
ein ausgeschalteter HDMI-Monitor). Früher scheiterte jedes Play mit Einblenden
auf dem Streaming-PC nach 10 s mit „mpv did not open its control channel“:
mpv spielte, aber seine Steuer-Pipe antwortete nicht. Seit das Einblenden
ohne Steuerkanal läuft, startet die Musik trotzdem. mpvs eigenes Protokoll des letzten Starts liegt auf dem Ziel-PC
unter `%LOCALAPPDATA%\MixerMuteDisplayAgent\mpv-last.log`.

Profile lassen sich auch in der Weboberflaeche anlegen (gestrichelte Kachel
„+ Desktop-Taste hinzufügen“ hinter den Profilen) und ueber das Drei-Punkte-Menue bearbeiten, duplizieren
(die Kopie "… (Kopie)" steht direkt hinter dem Original) oder loeschen;
die Buttons erscheinen sofort, ohne Neustart. Fuer ein Audio-Profil **Audio**
waehlen, Titel und den vollstaendigen Musikdatei-Pfad auf dem Ziel-PC eintragen
und die IP-Adresse dieses PCs angeben. Play startet die Wiedergabe ohne
Player-Fenster, Stop beendet die laufende Agenten-Wiedergabe auf diesem PC.
Dabei wird `config.yaml` nie neu geschrieben: ein neues Profil wird
hinter dem letzten eingefuegt, beim Bearbeiten werden nur die geaenderten Werte
ersetzt. Kommentare, andere Profile und alle anderen Einstellungen bleiben
unveraendert. Vor dem Speichern wird geprueft, dass sich wirklich nur dieses
Profil geaendert hat, sonst wird nichts geschrieben. Die vorige Fassung liegt
als `config.yaml.bak` daneben. API: `POST /desktop/profiles` (mit `id`) und
`PUT /desktop/profiles/{id}` bzw. `POST /desktop/profiles/{id}/update`. Updates
ueberschreiben die `config.yaml` in ProgramData ebenfalls nie.

Der Desktop-Agent und sein Installer liegen in `desktop_agent/`; der
Windows-Release-Build legt diesen Ordner neben die Installationsskripte. Auf
jedem Ziel-PC Python 3 mit Tkinter bereitstellen, den Agentenordner kopieren und
als angemeldeter Benutzer `install-agent.ps1` ausfuehren. Das Skript installiert
Pillow, registriert den unsichtbaren Hintergrundstart bei Benutzeranmeldung
(ohne Konsolenfenster) und erlaubt TCP 8766 in der Firewall nur von
`192.168.188.20`. Agentenmeldungen werden unter
`%LOCALAPPDATA%\MixerMuteDisplayAgent\agent.log` gespeichert.

Erzeuge einen gemeinsamen Token auf dem Webserver-PC `.20` in einer
administrativen PowerShell:

```powershell
$bytes = New-Object byte[] 32
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($bytes)
$token = [Convert]::ToBase64String($bytes)
$rng.Dispose()
[Environment]::SetEnvironmentVariable("DESKTOP_AGENT_TOKEN", $token, "Machine")
$token
```

Setze denselben Wert als Systemvariable `DESKTOP_AGENT_TOKEN` auf jedem
Ziel-PC. Nach dem Setzen ab- und wieder anmelden, damit der Agent den Wert
einliest; den Mixer-Service auf `.20` neu starten. In der Produktivkonfiguration
unter `C:\\ProgramData\\MixerMuteService\\config.yaml` muss
`desktop_display.enabled: true` stehen. Die API listet Profile ueber
`GET /desktop/profiles`; ein Button sendet `POST /desktop/{profile_id}/open`.

## Desktop-Schritte eines Programmpunkts

Was ein Programmpunkt zeigt und abspielt, steht in seiner Zeile *Action Buttons* als
Folge von Schritten, die in dieser Reihenfolge laufen (`app/row_files.py`,
`app/api/program.py`). Mit **+** (gestrichelt) kommt ein Schritt hinzu, mit **‹**
rückt er vor, **✕** entfernt ihn:

- **ein Action Button** – wie er unter Action Buttons eingerichtet ist. Mit **Pfad…**
  zeigt er stattdessen eine andere Datei oder einen Link: PC, Monitor(e), Vollbild,
  Position und Ein-/Ausblenden kommen von der Taste, die Datei vom Schritt; die Art
  (Bild, Musik, Programm, Datei) kommt aus dem Pfad, wie bei einem Action Button
  (`app/profile_kind.py`): ein YouTube-Link spielt seinen Ton (mpv + yt-dlp), ein
  http(s)-Link öffnet als Webseite im eigenen Browserfenster (nur http(s), keine
  Steuerzeichen). Der Schritt zeigt die Datei, bei einem Link den Host bzw. „YouTube“.
  ✕ daneben nimmt wieder die Datei der Taste. Gespeichert als `via:<profil-id>|<pfad>`.
- **Beamer einfrieren** / **Beamer auftauen** (`@freeze` / `@unfreeze`) – Freeze
  ist am Beamer ein Umschalter; der Dienst merkt sich den Zustand und sendet nur,
  wenn er anders ist. Nach dem Start des Dienstes gilt er als *live* (nicht
  eingefroren, wie „Unhide“ beim Beamer-Zustand), ebenso nach Beamer an/aus;
  die Taste „Beamer freeze“ schaltet um. Unbekannt wird er nur, wenn ein Freeze
  vielleicht nicht ankam (keine Antwort vom Beamer): dann wird nichts gesendet
  (im Log, der Schritt meldet es, der Programmkopf zeigt „Freeze: unbekannt“) – im Steuerung-Bereich unter *Freeze-Zustand festlegen* setzen.
  Ist der Beamer am Gerät selbst eingefroren, dort ebenso. Aufgetaut wird nur durch
  einen Schritt *Beamer auftauen* oder die Taste. Solange er eingefroren ist,
  zeigen der Programmkopf („Beamer eingefroren“) und der Steuerung-Bereich das an.
- **Liedtext** (`@song`) – das Lied des Programmpunkts aus der Liedbibliothek,
  höchstens einmal. Das Lied wird **auf diesem Schritt** gewählt: antippen öffnet
  die Liedsuche, der Schritt zeigt dann „Liedtext · GHS 123 · Titel“, ohne Lied
  „Liedtext · Lied wählen…“. „Kein Lied“ in der Suche leert ihn, sein ✕ entfernt
  ihn mitsamt dem Lied. Ein **neuer Programmpunkt** beginnt mit einem leeren
  Liedtext-Schritt; leer läuft er nicht (still übersprungen, keine Fehlermeldung,
  nicht in den Chips der Zeile). Bekommt eine Zeile ein Lied aus Vorlage oder
  Gottesdienstablauf, bekommt sie den Schritt (am Ende, falls sie keinen hat).
  Ältere Zeilen mit Lied ohne Schritt zeigen ihn am Ende (so lief das Lied schon).
  In einem Shortcut steht der Schritt für das Lied der Zeile, in die er geladen wird.

Ablauf: Mischpult, Licht und Kameras wie bisher; dann *Beamer* (hide / unhide,
vor allen Schritten), dann die Schritte. Schritte auf demselben PC laufen
nacheinander, ein Freeze/Auftauen nach allem davor und alles danach nach ihm;
Schritte auf anderen PCs warten nicht auf einen PC, der nicht antwortet. Ein
Schritt, der etwas zeigt, bekommt 2 s (`SETTLE_SECONDS`), bevor ein Freeze oder
das nächste Bild auf demselben PC kommt – außer der Agent meldet `"shown": true`
(er hat es schon gezeichnet). Ein Schritt, der nicht klappt, steht im Log und in
der Meldung; die folgenden laufen trotzdem. Nur ein Freeze direkt nach einem
gescheiterten Schritt entfällt (er würde das falsche Bild einfrieren).
Beispiel: Übersetzung (Taste Beamer + PDF) → Beamer einfrieren → Liedtext.

**Stopp** im Programmkopf beendet, was der Programmablauf gestartet hat (Musik
blendet aus, Fenster und Bilder gehen zu, `POST /program/stop`); von Hand
Gestartetes läuft weiter. Der Agent kennt einen Schritt mit anderer Datei als
`<profil-id>--<kurzer Hash des Pfads>`, so dass „offen lassen“ und das Beenden
beim nächsten Programmpunkt (`app/profile_stops.py`) Taste *und* Datei unterscheiden.
Im **laufenden** Programmpunkt trägt jeder Schritt, den der Ablauf gestartet
hat und der noch spielen oder zeigen kann (Musik, Video, Dokument, Bild), ein
kleines rotes Stopp-Quadrat auf seinem Chip: es beendet nur diesen Schritt
(Musik blendet mit der Ausblendzeit ihrer Taste aus, Fenster gehen zu), die
anderen laufen weiter (`POST /program/stop {"step": <Start-Id>}`; welche
Schritte das sind, steht in `GET /program/status` unter `running`).

Früher gab es eigene Felder *Playback*, *Übersetzung* und *Liedtext* (als Datei).
Beim Start des Dienstes (und bei Zeilen von älteren Seiten oder aus
Programmdateien) werden sie zu Schritten, in der Reihenfolge, in der sie liefen:
Playback, Übersetzung, Liedtext, dann die bisherigen Desktop-Profile, das Lied
als letzter Schritt. Eine Datei `file:<ip>|<pfad>` bekommt eine Desktop-Taste auf
demselben PC (am liebsten gleiche Art, Musik eine Taste ohne Einblenden, bei
Übersetzung Monitor 2; `127.0.0.1` ist der Streaming-PC; gibt es für Musik nur
eine Taste mit Einblenden, wird sie genommen und das steht im Log); gibt es dort keine, bleibt sie ein Datei-Schritt, läuft wie
bisher und zeigt „Desktop-Taste wählen“ (Auswahl direkt im Schritt).
`desktop:<id>` wird die Taste (außer sie ist schon ein Schritt), eine
Steuerung-Taste ein Schritt `key:<id>`. Das gilt auch für Vorlagen (eine
Lied-Lücke bekommt den Liedtext-Schritt) und Shortcuts und steht im Log. In
der Programmdatei steht eine selbst benannte Steuerung-Taste (Benutzer-Taste,
gespeichertes Kamera-Preset) als `key:<Name>` (wie Licht und Tasten sonst
auch; ist der Name nicht eindeutig oder sieht er wie eine ID aus, bleibt die
ID und der Export warnt), Action Buttons und `via:<profil-id>|<pfad>` bleiben
wie sie sind; `desktop_names` nennt jeden Schritt nur zum Lesen. Der Import
sucht eine unbekannte Taste über ihren Namen (benannte Tasten zuerst), dann
über den Namen daneben.

**Webseiten und Links als Vollbild:** Ein Desktop-Profil (oder ein Schritt
über eine Desktop-Taste) mit einem http(s)-Link als Pfad oder einer
`.url`-Verknüpfung öffnet der Display-Agent nicht als Tab im Browser des
Benutzers, sondern in einem eigenen Edge-Fenster (sonst Chrome) mit eigenem
Profilordner je Desktop-Taste (`%LOCALAPPDATA%\MixerMuteDisplayAgent\browser\<taste>`,
nach 30 Tagen ohne Nutzung gelöscht; läuft dort noch ein Browser, etwa nach einem
Neustart des Agenten, beendet der Agent ihn vor dem Start): auf
dem eingestellten Monitor (dieselbe Nummerierung wie bei Bildern), im Vollbild
als Kiosk, sonst als Fenster in Monitorgröße. Landet das Fenster auf einem
anderen Monitor, schiebt der Agent es hinüber. Prozess und Fenster merkt er
sich wie bei Videos: Weiter im Programm und Schließen beenden es, ein neuer
Start ersetzt das alte Fenster. Ein Vollbild steht oben; den Tastaturfokus
nimmt es nur, wenn sonst niemand am PC arbeitet. Ohne Edge und Chrome öffnet
wie bisher die Standard-App. Eine `.url`, die nicht auf http(s) zeigt (z. B. auf
eine Datei oder ein Programm), öffnet der Agent nie.

**Eigene Uhr:** Die Art „Uhr“ (gespeichert als Pfad `clock:`; wer `clock:`
noch ins Pfadfeld tippt, landet bei der Art „Uhr“) zeigt im
Fenster des Display-Agenten eine Uhr, die genau wie lifeofriley.de aussieht
(dort ausgemessen, Darstellung „Dunkel“, mit Sekunden, ohne Datum): Hintergrund
#0d1117, Uhrzeit HH:MM:SS in #e6edf3, Systemschrift fett (unter Windows Segoe
UI), Zeichenabstand 0,05 em, jede Ziffer so breit wie die breiteste (nichts
springt), mittig und wie dort ein wenig über der Mitte. Größer als die Seite
selbst (sie lief immer vergrößert): die Zeile HH:MM:SS ist halb so breit wie
das Fenster, links und rechts je ein Viertel frei (Full-HD: 234 px Schrift);
bei sehr breiten Fenstern höchstens 60 % der Fensterhöhe hoch;
ohne Bedienelemente und ohne Auswahl der Darstellung. Auf dem eingestellten
Monitor im Vollbild (oben, wie die Liedanzeige) oder als Fenster. Sie springt
genau zur vollen Sekunde um und schließt wie ein Bild. Eine `.url`, die auf lifeofriley.de zeigt (das bisherige „Uhrzeit“-Profil),
zeigt der Agent ebenfalls als eigene Uhr; beim ersten Öffnen stellt der Dienst
das Profil dann auf `clock:` um (PC, Monitor und Vollbild bleiben, Log-Zeile
„switched to the own clock“). Uhr und Links gehen nur an einen Display Service,
der sie kennt (`/info` meldet `features`); ein älterer bekommt nichts, die
Meldung sagt „bitte über UPDATE aktualisieren“.

**Dokumente (PDF, PowerPoint, Word) als Vollbild:** Zeigt ein Schritt eine
`.pdf`, `.ppt/.pptx/.pps/.ppsx/.odp` oder `.doc/.docx/.odt/.rtf` (die Datei
einer Desktop-Taste oder eine andere Datei über **Pfad…**), öffnet der
Display-Agent sie nicht mit der Standard-App, sondern zeigt die Seiten selbst,
in einem eigenen Fenster über Bild und Liedanzeige. Monitor(e), Vollbild und
Position kommen von der Taste, wie bei einem Bild (dieselbe Nummerierung):
ohne Vollbild ein Fenster im Arbeitsbereich (Mitte: der ganze, Ecke: ein
Viertel), mit mehreren Monitoren dieselbe Seite auf jedem. Der Dienst wartet
bis zu 20 s, bis die erste Seite steht (`"shown": true`); erst dann kommt ein
folgendes *Beamer einfrieren* (steht sie nicht rechtzeitig, entfällt es).
Ältere Datei-Schritte `file:<ip>|<pfad>` gehen auf den Monitor der Liedanzeige
dieses PCs (Anzeige-PC: der Beamer), sonst Monitor 1, immer im Vollbild. PDFs rendert der Agent mit `pypdfium2`; PowerPoint- und
Word-Dateien wandelt einmal das installierte Office (unsichtbar, per COM) oder
sonst LibreOffice in ein PDF um. Die Kopie liegt unter
`%LOCALAPPDATA%\MixerMuteDisplayAgent\documents`, ein zweites Öffnen geht sofort.
Animationen und Übergänge aus PowerPoint gibt es dabei nicht.
Blättern: `POST /documents/next` bzw. `prev`, `first`, `last` (optional
`{"pc": ip}`, sonst der PC, der zuletzt ein Dokument geöffnet hat),
`GET /documents/current` liefert Seite und Seitenzahl; am Anzeige-PC selbst
blättern Pfeiltasten, Bild auf/ab, Pos1/Ende und ein Presenter, Esc blendet
aus (Leertaste, Enter und Rücktaste blättern nie: Tippen an dem PC bleibt
harmlos). Den Tastaturfokus nimmt der Agent nur, wenn gerade kein anderes
Fenster ihn hat; ein Klick auf die Seite gibt ihn dem Dokument, ohne zu blättern.
Im laufenden Programmpunkt hat das Dokument in der Medienleiste (siehe
unten) „‹ Seite“ / „Seite ›“ mit der Seitenzahl. Eine Umwandlung endet nach spätestens gut drei Minuten; hängt
Office dabei, beendet der Agent genau die Office-Instanz, die er selbst
gestartet hat (nie ein vom Benutzer geöffnetes Office), und ein mit Kennwort
geschütztes Word-Dokument schlägt sofort fehl. Geht das Programm weiter, schließt der nächste Programmpunkt das Dokument;
zeigt er dieselbe Datei über dieselbe Taste, bleibt sie auf ihrer Seite stehen. Fehlt `pypdfium2`,
installiert der Agent genau diese Version (`pypdfium2==5.15.2`) beim Start selbst
(`pip`, im Hintergrund, einmal je Agent-Version, nach einem Fehlschlag erst nach
einer Stunde wieder, dann seltener; das Update über den UPDATE-Knopf führt kein
pip aus, `update-agent.ps1` schon). Kann der Agent ein Dokument nicht
anzeigen (kein pypdfium2, weder Office noch LibreOffice, älterer Agent), öffnet
es wie bisher die Standard-App; der Grund steht im Agent-Log, `/info` meldet unter
`documents`, was vorhanden ist.

### Medienleiste: Restzeit, Pause, von vorn, Stopp

Was ein Display-Agent gerade abspielt oder zeigt, steht in einer Leiste mit
einer Zeile je Medium: Musik und Videos mit Restzeit („-2:34“), dünnem
Fortschrittsbalken und den Tasten ⏮ (von vorn), ⏯ (Pause/weiter; am Ende
eines Videos: noch einmal), −10 s / +10 s und ■ (Stopp); ein Dokument mit
„‹ Seite“, „Seite 3/12“, „Seite ›“ und Stopp. Was nur einen Stopp hätte
(ein Bild, die Uhrzeit, eine Webseite, eine Datei in einem anderen Programm
wie ein Video in MPV.NET, ein Schritt auf einem PC mit altem Agent), bekommt
keine Zeile: sein Stopp steht schon am Schritt-Chip der Zeile bzw. an der
Desktop-Taste, deren Kachel trotzdem den dünnen Balken zeigt. Die Leiste
steht am laufenden Programmpunkt (die Schritte, die er gestartet hat; unter
der Lied-Leiste) und unter den Desktop-Tasten (was eine Taste gerade zeigt,
von Hand oder vom Programm gestartet; die Kachel bekommt einen dünnen
Fortschrittsbalken). Die Seite fragt `GET /media` etwa jede Sekunde, solange
etwas läuft, sonst alle paar Sekunden, und zählt die Zeit dazwischen selbst
weiter. Eine Zeile, die gerade erscheint, nimmt 0,6 s lang keine Taps an.
Ist die Leiste schmal (Bereich ½ oder ⅓ breit), stehen die Tasten in einer
zweiten Zeile; −10 s / +10 s fallen erst unter 300 px weg. Ändert sich die
Leiste oberhalb der sichtbaren Fläche, bleibt das Bild stehen (der Scroller
der Leiste – Programm-Box, Stage oder Seite – rollt mit).

- `GET /media` → `{"media": [{"id", "pc", "kind": audio|video|image|document|window,
  "state": playing|paused|ended|shown|unknown, "controls", "title", "media_title",
  "position", "duration", "remaining", "page", "pages"}], "pcs": {ip: ok|old|down|off}}`.
  Der Dienst fragt jeden Display-PC (die PCs der Desktop-Tasten ohne
  Programme, die Ziel-PCs, die Liedanzeige), höchstens einmal gleichzeitig;
  eine Antwort gilt für alle Seiten 0,6 s, ein PC ohne Medien wird nach 5 s
  wieder gefragt, ein alter Agent nach 60 s, einer, der nicht antwortet, nach 30 s.
  Einen PC, der nicht antwortet, wartet `GET /media` nicht ab: er steht gleich
  als `down` da und wird im Hintergrund neu gefragt.
  Ein Start über den Dienst fragt seinen PC sofort neu.
- `POST /media/{id}/{status|pause|resume|toggle|restart|seek|stop}`
  (`{"pc"}` optional, `{"seconds": ±1..3600}` für `seek`). Stopp geht die
  bekannten Wege: ein vom Programm gestarteter Schritt wie seine Stopp-Taste
  am Chip, sonst Musik mit dem Fade ihrer Taste und alles andere über
  `POST /close`, jeweils nur der zuletzt bekannte Start.
- Agent: `POST /media {"action": "list"}` bzw. `{"id", "action", "seconds"?}`.
  Jedes echte mpv, das der Agent startet (Musik und Videos), hat einen
  Steuerkanal (`--input-ipc-server`); MPV.NET bekommt keinen (nur für einen
  Fade), er bekommt keine Zeile (nur Stopp am Chip). Ein mpv, das nicht
  antwortet, steht nur einmal im Log, und wieder, wenn es antwortet. Restzeit und Zustand kommen aus mpvs
  `time-pos`, `duration`, `pause`, `eof-reached`, über eine eigene Verbindung
  in einem eigenen Thread, höchstens 0,8 s: ein hängendes mpv gibt „Status
  unbekannt“ und hält weder die HTTP- noch die Tk-Seite auf.
- Ein Agent von vor der Medienleiste antwortet 404: ein Programmschritt
  dort bekommt keine Zeile, nur den Stopp an seinem Chip. Ein
  Dokument dort blättert weiter über die alten Wege (`/documents/next|prev`,
  Seite aus `POST /document {"action": "status"}`, alle 2 s). Nach dem
  UPDATE-Knopf gibt es die vollen Tasten.

**Durchsuchen…** gibt es nur, wenn die Weboberfläche auf dem Streaming-PC selbst
geöffnet ist (`http://127.0.0.1:8765`). Es öffnet dort den normalen
Windows-Dialog „Datei öffnen“ (`POST /files/pick`): Der Display-Agent des
Streaming-PCs zeigt ihn auf dessen Bildschirm, der Knopf zeigt solange
„Dialog am PC offen…“, und der gewählte Pfad landet im Programmpunkt.
Abbrechen lässt alles, wie es war. Der Dienst selbst kann keinen Dialog
zeigen (er läuft als Windows-Dienst ohne Bildschirm), und der Datei-Dialog
eines Browsers verrät der Seite nie den vollständigen Pfad; deshalb der Weg
über den Agenten. Kann der Agent den Dialog nicht zeigen (älterer Agent, Agent
nicht gestartet), erscheint stattdessen die eingebaute Ordnerliste
(`GET /files/browse`). Anfragen von anderen Geräten lehnt der Service bei
beidem ab (403); dort wird der Pfad eingetippt. Für den Windows-Dialog muss
der Desktop-Agent auf dem Streaming-PC aktuell sein.

## Bibel

Der Dienst zeigt Bibelstellen selbst an (`app/bible/`), ohne BibleShow und
ohne Internet: eine Übersetzung liegt als Datei auf dem Dienst, die
Einblendung ist eine Seite des Dienstes, die OBS als Browserquelle zeigt.

**Übersetzungen:** liegen als `bibles/<id>.json` neben `config.yaml`, nur auf
dem PC des Dienstes: Bibeltexte sind lizenziert und das Repository ist
öffentlich, deshalb kommt **nie** ein Bibeltext, eine `.bib` oder eine
umgewandelte Datei ins Repository oder ins Release (`.gitignore`,
`tests/test_no_bible_data.py`). Installieren: **Bibel → Einstellungen… →
Übersetzung importieren…** am Dienst-PC selbst (von anderen Geräten nur
auswählen): `.json` (auch mehrere oder alle in einem `.zip`), oder eine Datei
von eBible.org bzw. Zefania (`.zip` mit USFM/VPL, `.usfm`, `.xml`, `.txt`).
Oder die `.json`-Dateien einfach in den Ordner `bibles` kopieren (wird sofort
erkannt). Ist nichts gewählt, gilt **Schlachter 2000** (`sch2000`), sonst die
erste; gewählt wird mit dem Feld neben der Eingabe oder in den Einstellungen.
Ohne Übersetzung arbeiten die Bibel-Tasten wie bisher mit BibleShow, und der
Bereich sagt: „Keine Übersetzung installiert – BibleShow wird verwendet“.

**BibleShow-Übersetzungen umwandeln** (einmal, auf einem Mac oder PC mit
Python; der Dienst liest nie Access, nichts muss installiert werden):

```bash
python -m tools.convert_bibleshow ~/Bibles --out ~/bibles-converted
```

Eine `.bib` ist eine Access-2000-Datenbank (Tabellen `Bible(Book, Chapter,
Verse, Scripture)` und `Info`); `tools/jet_reader.py` liest sie. Jede wird
`<id>.json` (`SCH2000.bib` → `sch2000`, `NGÜ2011.bib` → `ngue2011`), dazu
`bibles-bundle.zip` mit allen (ein Import installiert alle) und `report.txt`:
übersprungene Bücher (Apokryphen), Verse ohne Text und die Verszahlen gegenüber
KJV1769. Entfernt werden HTML, Fußnotenzeichen (`*`, `|ba`) und die Zeichen um
ergänzte Wörter der NGÜ (´Diener`); NLB-Anführungen `…´ werden ›…‹, eckige
Klammern (ergänzte Wörter) bleiben. Die Buchnummern 1–66 werden an bekannten
Kapitelzahlen geprüft; passt die Nummerierung nicht, wird die Datei abgelehnt.
`--out` muss außerhalb des Repositorys liegen.

Zusammengezogene Verse (Hoffnung für alle: Text von „2–3“ bei Vers 2) findet
die Stelle „1 Mo 2,3“ trotzdem; Verse, die moderne Übersetzungen auslassen
(Apg 8,37, Mt 23,14 …), werden mit Grund abgelehnt („steht nicht in …“).

**Stellen** werden wie gewohnt geschrieben: `Joh 3,16-18`, `Johannes 3,16–4,2`,
`Röm 8,28.31-39`, `Mk 16,8f`, `Mt 5,3ff`, `Ps 23`, `Ps 23-24`, `1. Kor 13`,
`1Kor 13:13`, `I Kor 13`, `Hohes Lied 2,1`, `Jud 3`, auch `joh 3 16`; mehrere
mit `;` oder je Zeile, eine Stelle ohne Buch gehört zum Buch davor
(`Joh 3,16; 4,1`). Alle 66 Bücher mit Namen, Lutherkürzel und gängigen
Varianten (Umlaute auch als ae/oe/ue). Unklares wird mit Grund abgelehnt
(„Jo“ ist nicht eindeutig: Josua, Hiob, Joel, Jona, Johannes; Johannes hat
21 Kapitel; Bereich rückwärts …).

**Seiten:** Eine Stelle wird in Seiten geteilt, die in die Einblendung passen
(Bauchbinde etwa 230 Zeichen, ganzes Bild etwa 520), so wenige wie möglich und
gleich lang; geteilt wird zwischen Versen, ein zu langer Vers nach einem Satz.
Jede Seite trägt ihre Verse als Titel („Psalm 23,3–4 · 2/4“).

**Ausgaben** (**Einstellungen… → Ausgaben**, `outputs` in
`bible_settings.json`, `app/bible/outputs.py`): wo der Text erscheint, wenn
er live ist. **OBS (Stream)** und die **Monitore 1–5** eines gewählten
**Anzeige-PCs** (Ziel-PCs) haben je **Aus / Bauchbinde / Vollbild**; OBS ist
eine Ausgabe wie ein Monitor. Bauchbinde oder Vollbild wird nur hier je
Ausgabe gewählt. Ältere Einstellungen werden beim Start zur
Ausgabe OBS in ihrer bisherigen Form („Form“ gibt es nicht mehr). Ein anderer
Anzeige-PC übernimmt die gewählten Monitore; ändert sich die IP eines
Ziel-PCs, ziehen seine Monitore mit. **Antippen ist live**: jede angetippte
Stelle (siehe „Bereich Bibel“), die Bibelvers-Tasten eines Programmpunkts und
`@bible` zeigen die Stelle sofort auf **allen** aktiven Ausgaben
gleichzeitig und ersetzen die gezeigte; Blättern, eine neue Stelle und
Ausblenden folgen überall. Jede
Ausgabe für sich (best effort): Ist OBS nicht eingerichtet oder ein PC aus,
zeigen die anderen den Text trotzdem, und die Meldung nennt, was nicht
folgte (`outputs`, `warning`); nur wenn keine Ausgabe ihn zeigt, wird
abgelehnt (`POST /bible/show`: 409 keine Ausgabe an, 503 keine Ausgabe
erreicht). Die Seitengröße richtet sich nach den Ausgaben (eine
Bauchbinde dabei: Bauchbinden-Seiten, auch im Vollbild), damit alle immer
dieselben Verse zeigen. Der Beamer wird beim Einblenden nicht mehr
verborgen (`hide_beamer_while_shown` gibt es nicht mehr).

Auf dem PC bekommt jeder Monitor ein eigenes Fenster des Agenten
(`POST /bible`, ein Aufruf je PC mit allen Monitoren; das Liedfenster bleibt
unberührt). Die Monitore zeigen den Look des Overlays (Serifenschrift,
farbige Versnummern, **Bauchbinde** als Band über das untere Drittel über
dem, was der Monitor zeigt, oder Vollbild), vom Agenten mit Tk gezeichnet
(`_draw_bible` in `desktop_agent/show_image_agent.py`). Der Aufruf nimmt
`{"action": "show", "screens": [{"monitor", "band"}], "page": {label, part,
parts, translation, numbers, more, verses: [{n, text, cont}]}}` oder
`{"action": "hide"}`. Die nächste Seite wird in die offenen
Fenster gezeichnet (kein Flackern). Ein Agent von vor dieser Version kennt
`/bible` nicht (404/400): er zeigt die Seite im Liedfenster im Vollbild auf
einem Monitor (dem ersten Vollbild-Monitor), und die Meldung („Display Service
zu alt…“) sagt, ihn über UPDATE zu aktualisieren. Der Agent nennt `bible` in
`features` (`/info`).

**Bereich Bibel:** **Antippen ist live.** Es gibt keine Vorschau, kein „Live“,
kein „Leeren“ und keine Taste „Bibeltext live“ mehr: eine angetippte Stelle
steht sofort auf allen aktiven Ausgaben (OBS und die Monitore aus
**Einstellungen → Ausgaben**) und ersetzt die gezeigte. Das gilt für die
Stellen des laufenden Programmpunkts (große Tasten oben, „Programmpunkt“), die
zuletzt gezeigten („Zuletzt gezeigt“, `recent` in `GET /bible/live`, bis zu 8),
einen Vers in der Auswahl (siehe unten) und eine eingetippte Stelle mit Enter.
Oben im Bereich steht die **Live-Leiste**: groß, was gerade auf Sendung ist
(„Johannes 3,16–18 · Seite 1/2“), **◀ ▶** zum Blättern und **✕ Ausblenden**;
steht nichts im Bild, steht dort grau „Kein Bibeltext“. Je Ausgabe ein Chip
(OBS, „PC-Name · Monitor n“) schaltet diese Ausgabe für den Moment ein oder
aus (`POST /bible/output`, nicht gespeichert; `off` in `GET /bible/live`).
Mehrere iPads und PCs sehen dasselbe sofort (Long-Poll auf `GET /bible/live`).

**Auswahl wie in BibleShow** (unter der Eingabe): erst alle Bücher der
gewählten Übersetzung als Tasten mit Lutherkürzel (1Mo, Joh, 1Kor …; der
volle Name steht im Tooltip und für Screenreader), farbig nach Art (Gesetz,
Geschichte, Poesie, große und kleine Propheten, Evangelien,
Apostelgeschichte, Paulusbriefe, allgemeine Briefe, Offenbarung), Altes und
Neues Testament getrennt; dann die Kapitel, dann die Verse (Zahlen aus der
Übersetzung, `GET /bible/books`). Ein Vers antippen zeigt ihn sofort, ein
zweiter Vers macht daraus den Bereich dazwischen (16 → 16–18, in beliebiger
Reihenfolge), der nächste Tipp fängt neu an; **Ganzes Kapitel** zeigt das
Kapitel. Die Wahl steht im Eingabefeld („Johannes 3,16-18“). Zurück-Taste und
Pfad („Bücher › Johannes › 3 › 16–18“)
führen zurück; ein Buch mit einem Kapitel (Judas …) geht gleich zu den
Versen. Ohne Übersetzung (BibleShow) fehlt die Auswahl.

**OBS:** **Einstellungen… → OBS einrichten…** zeigt zuerst, was angelegt
wird, und legt es erst nach **Jetzt einrichten** an: die Browserquelle
„Bibel (Mixer)“ (`http://127.0.0.1:<port>/overlay/bible.html`, 1920 × 1080),
**eingeblendet** in **jeder Szene** (eine neue Szene bietet die nächste
Prüfung an); eine ausgeblendete Quelle wird eingeblendet (Schritt „enable“).
Eine Quelle mit falscher Adresse wird korrigiert. Jede Szene bekommt
ihre eigene Zeile derselben Quelle (keine verschachtelte „Bibel“-Szene): so
bleibt der Aufbau der Szenen unverändert, eine Szene lässt sich in OBS von
Hand ausnehmen, und eine bestehende Einrichtung (Cam 1, Cam 2) bekommt nur
die übrigen Szenen dazu. Ausgelassen (im Plan als Hinweis) werden
Hilfsszenen, die nur in anderen Szenen stecken und von keiner Taste live
geschaltet werden (z. B. „Preview Scene“), und Szenen, die den Text schon
über eine verschachtelte Szene zeigen, damit er nie doppelt oder verkleinert
erscheint. Die Quelle bleibt **immer eingeblendet**; die Overlay-Seite ist
durchsichtig, solange nichts gezeigt wird (`obs` false in `GET /bible/live`).
Beim Zeigen und Ausblenden wird in OBS nichts geschaltet, deshalb geht es auch
im Studio-Modus (der frühere Schalter änderte nur die Vorschau-Kopie der Szene:
der Fehler „Bibeltext live nur in der Vorschau“). Zeilen, die der alte
Schalter ausgeblendet hatte, blendet der Dienst beim ersten Einblenden einmal
ein (Flag `obs_items_on` in `bible_settings.json`, mit Logzeile). Weil die
Quelle immer an ist, lädt der Dienst sie einmal je OBS-Verbindung neu
(`PressInputPropertiesButton` „refreshnocache“): sobald OBS zum ersten Mal
(oder nach einem Ausfall wieder) antwortet und vor dem ersten Zeigen. So
erholt sich eine Seite, die nicht laden konnte, weil OBS vor dem Dienst
gestartet ist (PC-Start). Die Seite selbst versucht es bei jedem Fehler
weiter und bleibt dabei durchsichtig; ist der Dienst länger als 20 s weg,
nimmt sie den Text vom Bild. Steckt eine
Kamera-Szene verkleinert in einer anderen
(Bild-in-Bild), zeigt sie den Text dort verkleinert mit: dann die Quelle in
dieser Szene in OBS von Hand entfernen. Nur im BibleShow-Modus (ohne
Übersetzung oder in den Einstellungen gewählt, „bibleshow“) schaltet der Dienst
weiter die Quelle „BibleShow“ in der Szene auf Sendung ein und aus; die steckt
meist nur in Cam 1 und Cam 2, in einer anderen Live-Szene wird deshalb mit
Grund abgelehnt (OBS einrichten legt nur „Bibel (Mixer)“ an). Diese Quelle
kann nicht wie unsere immer an bleiben: sie nimmt das Fenster von BibleShow
auf, das der Dienst nicht zeichnet und das leer nicht durchsichtig ist. Im
Studio-Modus erreicht das Umschalten deshalb erst mit dem nächsten Übergang
das Programmbild; mit einer installierten Übersetzung gilt das nicht. In den
Einstellungen lässt sich auch
BibleShow wieder wählen (dann nur OBS, ohne die Monitore) und die
Versnummern.

**Im Programm:** Ein Programmpunkt hat das Feld **Bibelverse** (eine Stelle
pro Zeile oder mit `;`, höchstens 20, je höchstens 120 Zeichen). Beim Start
des Punkts wird die Stelle live (erste Seite) auf allen aktiven Ausgaben. Ein
Punkt hat **einen** Bibel-Schritt, **Bibeltext** (`@bible`): er zeigt die
Stelle auf allen Ausgaben, ohne Schnitt in OBS (hat OBS keine Bibel-Quelle:
dort abgelehnt, die Monitore zeigen den Text trotzdem); in einem Punkt ohne
Stelle zeigt er die Stelle, die gerade live ist. Bild-, Datei- und Audio-Tasten
zeigen bzw. spielen ihre eigene Datei. Unter dem Feld steht pro Stelle eine
Taste, die sie sofort live schaltet (auf allen Ausgaben), und daneben ein
**Stop**, der den Bibeltext auf allen Ausgaben wieder ausblendet (OBS und die
Monitore; die Stelle bleibt, `POST /bible/hide`). Mit Weiter blättert der
laufende Punkt seinen Bibeltext durch (siehe „Weiter im Lied“). Ein daraus
gespeicherter Shortcut übernimmt die Stellen nicht.

Die frühere Action-Button-Art Bibeltext ist entfallen (siehe „Art der
Taste“): Beim Start werden ihre Tasten zu Bibel-Ausgaben, die Schritte
solcher Tasten in Punkten zu `@bible`, mit Logzeile.

Die frühere Lower-Third-Textquelle je Desktop-Taste ist entfallen: ein
Schritt `lower-third:<id>` wird beim Start, beim Speichern und beim Import zu
`@bible` (mit Logzeile), `obs_output` / `obs_lower_third_source` einer Taste
werden ignoriert (Logzeile).

**Web-API (nur ohne Übersetzung):** Ist `BIBLE_API_URL` gesetzt (http/https,
mit Platzhalter `{reference}` oder ohne, dann `?reference=...`), holt der
Dienst den Text dort, solange keine Übersetzung installiert ist. Antwort JSON
mit `text`; 6 s je Anfrage, 10 s je Stelle, 6 Stunden gemerkt.

## Lieder (FoilPresenter) im Programm

Die FoilPresenter-Bibliothek bleibt auf dem Anzeige-PC (z. B. `.11`). Der
Display-Agent dort liest die `.foil`-Dateien aus dem eingestellten Ordner (dessen
Unterordner `Songs`, oder den Ordner selbst); der Service liest sie ein
(`app/foil.py`), merkt sie sich in `song_library.json` und schickt zum Anzeigen
immer nur eine Folie an den Agent, der sie im Vollbild zeichnet. Eine Folie ist
eine Strophe in der Reihenfolge des Lieds (der Refrain wiederholt sich).

PowerPoint-Dateien (`.pptx`) im selben Ordner werden ebenfalls eingelesen
(`app/pptx_song.py`): Jede Folie der Präsentation ist in ihrer Reihenfolge eine
Folie des Lieds, mit dem Text der Folie (ausgeblendete und leere Folien fallen
weg); der Titel ist der Dateiname. Gezeigt wird wie bei allen Liedern mit den
Einstellungen der Liedanzeige (Bilder und Gestaltung der Präsentation nicht).
Der Agent schickt dafür nur die XML-Teile der Folien (höchstens 200 Folien,
4 MB entpackt); dafür muss er aktualisiert sein.

In der Weboberfläche unter **Liedanzeige → Einstellungen…** (gilt für alle Lieder,
gespeichert in `song_display.json`): Ordner der Bibliothek und der PC, auf dem
sie liegt, **Liedtext zeigen auf** (siehe unten), Vollbild, Schrift, Schriftgröße
(px bei 1080p, gleich auf allen Folien eines Liedes, siehe unten), Text- und
Hintergrundfarbe, Titel und Copyright auf der ersten Folie,
Ausrichtung (links, mittig, rechts) und **Vorschau nächste Folie**: wo unter dem
Text Platz bleibt, stehen dort in Grau (Textfarbe in den Hintergrund gemischt)
die ersten Zeilen der nächsten Folie, höchstens halb so groß, unten auf der
Folie und so viele Zeilen, wie unter den Text passen. Der Text selbst bleibt
dabei unverändert groß und an seiner Stelle; nach der letzten Folie gibt
es keine Vorschau. Ein Anzeige-PC mit älterem Display-Agent bekommt die Folie
ohne Vorschau und Ausrichtung, bis der Agent aktualisiert ist (die Update-Taste
aktualisiert die Agents aller PCs).
**Folien, Zeilen und Schriftgröße** (`app/slide_layout.py`): Der Service setzt
jedes Lied selbst, für jeden Bildschirm; Display-Agent und Seite zeichnen nur
noch die Zeilen in der Größe, die er schickt (`layout`).
1. **Jede Strophe und jeder Refrain der Datei ist genau eine Folie**; geteilt
   wird nie.
2. Alle Folien eines Liedes haben auf einem Bildschirm **dieselbe
   Schriftgröße**: die eingestellte, wenn jede Strophe damit auf ihre Folie
   passt, sonst die größte, bei der jede passt.
3. Die Zeilen der Datei bleiben, wie sie sind. Nur eine Zeile, die zu breit
   ist (FoilPresenter-Dateien haben oft eine ganze Strophe in einer Zeile), wird
   umgebrochen – bevorzugt nach Satzende, dann nach Komma, Semikolon,
   Doppelpunkt oder Gedankenstrich, eine Zeile nie mit „und“, „die“ & Co. am
   Ende, die Zeilen etwa gleich lang; wo Platz ist, lieber eine Zeile mehr als
   ein Umbruch mitten in der Wendung. Zeilen der Datei werden nie
   zusammengezogen; Wiederholungszeichen (`|:` / `:|`) bleiben an ihrem Wort.
4. Kleiner als 40 px (bei 1080p) wird nichts. Eine Strophe, die selbst dann
   nicht passt, steht allein in dieser Größe auf ihrer Folie und wird unten
   abgeschnitten; die Vorschau markiert sie mit „zu lang“, das Log nennt sie.
   Sie zieht die übrigen Folien nicht mit herunter, ebenso wenig ein Titel, der
   für die Titelfolie zu lang ist.

Die Breiten misst der Display-Agent: Der Service fragt ihn einmal je Schrift
nach den Zeichenbreiten und der Fenstergröße seines Monitors (`/song/metrics`)
und merkt sie sich; gesetzt wird im Service (in einem eigenen Thread, auch
300 Folien in Bruchteilen einer Sekunde) und nur neu, wenn sich Lied,
Einstellungen oder Breiten ändern. Wird die Titelfolie ein- oder
ausgeschaltet oder die Bibliothek neu geladen, bleibt die gezeigte Folie bei
ihrer Strophe, und ein Sprung von einer Seite mit älterer Nummerierung (`rev`)
landet auf der gemeinten Strophe.
Nach dem Speichern geänderter Einstellungen zeigen die Bildschirme die
aktuelle Folie gleich neu (nicht erst beim nächsten Weiter; nichts, solange
schwarz oder ausgeblendet). Gemessen wird je Bildschirm für höchstens vier
Schriften (die Einstellungs-Vorschau misst jeden getippten Schriftnamen); die
zuletzt benutzten und die gespeicherte bleiben.
**Feste Starthöhe, kleine Ränder**: Jede Liedfolie beginnt oben auf derselben
Höhe, egal wie viele Zeilen sie hat – die erste Zeile springt zwischen zwei
Folien nicht (nur die Titelfolie steht in der Mitte). Ohne Titelfolie, mit
*Titel*: Die Titelzeile steht nur auf der ersten Folie, ihr Platz bleibt aber
auf jeder Liedfolie frei, damit alle auf derselben Höhe beginnen. Die Ränder sind klein (2 % links und rechts,
2,5 % oben und unten), schwarze Ränder an der Wand sind verschenkter Platz; der
Platz unter einer kurzen Strophe gehört der Vorschau. Der Service schickt dafür
im `layout` die Höhe der ersten Zeile mit (`top`, px). Ein Display-Agent meldet
mit den Zeichenbreiten, wie er Folien zeichnet (`slide_style`: 2); ein Agent von
davor meldet nichts und bekommt sein Layout wie bisher: breite Ränder (6 %/7 %),
jede Folie mittig, ohne `top` – er sieht aus wie vorher, bis er aktualisiert ist.
**Copyright** bleibt immer auf dem Bildschirm: unten, die letzte Zeile am
unteren Rand, 28 px (bei 1080p); ist es länger, wird es umgebrochen und
kleiner, bis es in zwei Zeilen passt (höchstens bis 20 px), darunter in so
vielen Zeilen wie nötig, höchstens ein Viertel der Bildschirmhöhe (der Rest
wird mit „…“ abgeschnitten). Seine Höhe hält das Layout frei, Liedtext und
Vorschau laufen nie hinein (`layout.copy`: Größe und Zeilen; ein älterer Agent
zeigt die feste Copyright-Zeile wie bisher).
**Mehrere Bildschirme** zeigen dieselben Folien (eine je Strophe) und bleiben
im Takt; jeder bekommt seine eigene einheitliche Größe. Meldet ein
Agent eine andere Fenstergröße (Auflösung geändert), wird neu gesetzt.
Die Vorschau auf der Seite zeigt den ersten Bildschirm genau so, wie der Service
ihn setzt (`tests/test_slide_parity.py`); Einstellungs- und Neues-Lied-Vorschau
fragen dafür `POST /songs/layout`. **Ältere Display-Agents** kennen weder
`/song/metrics` noch `layout`: Der Service schätzt die Breiten dann (Verdana,
1920 × 1080), schickt die Folie ohne `layout` (der
Agent passt sie wie früher selbst ein) und merkt sich das je PC für 10 Minuten,
damit jede Folie nur eine Anfrage braucht – aber nur bei einer Absage wegen
eines unbekannten Felds (400), und vergessen, sobald der Agent mit einer
anderen Startzeit antwortet (aktualisiert oder neu gestartet). Lehnt ein
aktueller Agent einen Wert ab (422), bekommt er diese Folie gleich noch einmal
ohne `layout`, statt dunkel zu bleiben; gemerkt wird das nicht. Die Liste der
Lieder zählt Strophen und Refrains (`slide_count`), ohne die Titelfolie.
**Titelfolie** (Standard: an): Jedes Lied beginnt mit einer eigenen Folie, auf
der der Titel in der Mitte steht und das Copyright darunter (mit dem Schalter
*Copyright*). Der Titel ist größer als der Liedtext (1,5-mal die eingestellte
Größe) und steht notfalls in zwei Zeilen; erst wenn er auch so nicht passt,
wird er kleiner (in zwei Zeilen bis zur eingestellten Größe, darunter in mehr
Zeilen). Sie ist Folie 0, die Liedfolien zählen ab 1; ein Programmpunkt
startet mit ihr. Der Schalter *Titel* (Titel oben auf der ersten Liedfolie) gilt
nur ohne Titelfolie. Unter dem Titel steht die Liednummer, wie das Programm sie
vor den Titel setzt (z. B. „GHS 440“: GHS, sonst das erste Liederbuch mit
Nummer), drei Viertel so groß wie der Titel (also größer als der Liedtext,
von hinten lesbar) und nur leicht gedämpft; ein Lied ohne Nummer zeigt nur den
Titel. Die Titelfolie wird als normale, zentrierte Folie geschickt, die Nummer
im eigenen Feld `subtitle`: Ein Display-Agent von davor lehnt das Feld ab (400)
und bekommt die Titelfolie ohne Nummer (gemerkt wie bei `layout`), alle anderen
Folien wie bisher.
**Speichern und Bibliothek laden** liest die Bibliothek (neu) ein.
**Mehrere Bildschirme**: Unter *Liedtext zeigen auf* wird je PC ein Schalter
(und dann dessen Monitor) gewählt, z. B. der Beamer am Anzeige-PC und ein Monitor
am Streaming-PC (`targets`: bis zu 4, je PC einer – ein Display-Agent hat ein
Liedfenster). Jede Folie, Schwarz und Aus geht gleichzeitig an alle, je
Bildschirm der Reihe nach; jeder Agent passt den Text an seinen eigenen
Bildschirm an. Ein Schritt wartet höchstens 1 s und nie auf einen PC, der schon
nicht geantwortet hat: der bekommt nur die jeweils neueste Folie, alle 5 s neu,
bis er wieder antwortet (dann zeigt er gleich die aktuelle). Die Liedanzeige
nennt ihn in Gelb mit Grund, die Leiste am Programmpunkt zeigt ⚠ (antippen nennt
ihn), und beim ersten Mal kommt eine Meldung (auch beim Start eines
Programmpunkts). Erst wenn kein Bildschirm erreichbar ist, bleibt die Folie
stehen (502); die Tasten, die keinen Bildschirm erreicht haben, zählen dann
nicht, und zurückkommende Bildschirme zeigen dieselbe Folie wie die Seite.
**Mehrere Monitore je PC**: Unter einem PC lassen sich mehrere Monitor-Tasten
wählen (`targets: [{"ip": …, "monitor": 2, "monitors": [2, 3]}]`, bis zu 4).
Alle zeigen dieselbe Folie; jeder Monitor wird einzeln vermessen und bekommt
sein eigenes Layout (eine Schriftgröße je Lied und Monitor, mindestens 40 px).
Der PC bekommt dabei eine `/song`-Anfrage: das Layout des ersten Monitors und
`mirrors` (je weiterem Monitor `monitor` und sein `layout`); Weiter, Zurück,
Schwarz, Titelfolie und Aus gehen so gleichzeitig an alle seine Monitore. Ein
Display-Agent von davor lehnt `mirrors` ab (400): er bekommt nur den ersten
Monitor (gemerkt wie bei `layout`), der Bildschirm wird in der Liedanzeige mit
„nur Monitor N“ markiert, und das Speichern der Einstellungen meldet, dass der
Agent ein UPDATE braucht (Funktion `song_monitors` in `/info`). Ältere Einstellungen (`target_ip` + `monitor`) gelten als ein
Bildschirm; `target_ip` ist seither der PC mit der Bibliothek, `monitor` der
des ersten Bildschirms; eine ältere Seite ändert damit nur den ersten
Bildschirm. Ein ungültiger oder doppelter Bildschirm in `song_display.json`
fällt allein weg. Im Test-Dienst spielt `--dead-agent IP` einen PC, dessen
Agent aus ist (jeder Aufruf hängt bis zum Timeout).

Ein Programmpunkt bekommt sein Lied auf seinem Desktop-Schritt *Liedtext* („Lied
wählen…“, Suche nach Titel oder Liederbuch-Nummer; eine eingetippte Nummer zeigt die
Lieder mit genau dieser Nummer zuerst); beim Start zeigt er die erste Folie.
Die Steuerung dafür ist der eigene Bereich **Liedanzeige**: eine 16:9-Vorschau,
alle Folien als Miniaturen (antippen = anzeigen), **Zurück / Weiter / Schwarz /
Aus** sowie *Lied zeigen…*, *Neues Lied…* und *Einstellungen…*. Er wird wie
alle anderen Bereiche der rechten Spalte auf- und zugeklappt und mit *Anordnen* verschoben.
Im Stage-Modus ist er ein eigener Bereich wie alle anderen. Nach
der letzten Folie schaltet *Weiter* auf schwarz.
**Am laufenden Programmpunkt**: Hat der laufende Programmpunkt ein Lied, fährt
über seiner Zeile eine Leiste aus dem oberen Rand heraus (`js/song-dock.js`):
links eine kleine Vorschau dessen, was die Bildschirme zeigen (auch schwarz oder
aus), rechts Zurück, je Folie ein Knopf (T, 1, R, 2 …; antippen = anzeigen),
Aus, Schwarz und ein großes Weiter, dazu die erste Zeile der nächsten Folie. Sie
steuert dasselbe Lied wie der Bereich Liedanzeige (gleiche Aufrufe, beide zeigen
immer dasselbe). Ist ein anderes oder kein Lied auf dem Bildschirm, bleibt eine
Zeile mit *Zeigen* (das Lied des Programmpunkts ab der ersten Folie); läuft ein
anderer Programmpunkt, fährt sie wieder ein.
Wird ein Programmpunkt hier mit PLAY gestartet, bleibt PLAY unter dem Finger
(die Seite oder die Stage scrollt um die Höhe der Leiste). Geht das nicht (Stage,
deren Programm ganz hineinpasst), bleiben die Tasten der Leiste, die jetzt dort
liegen, wo PLAY war, gelb markiert gesperrt, bis woanders getippt wird; ein
zweites Tippen „auf PLAY“ löst nie Schwarz oder Weiter aus.
**Weiter im Lied**: Solange das Lied des laufenden Programmpunkts auf dem
Bildschirm ist, tun das große **Weiter** oben im Programm, das Weiter der Leiste,
Bild ab und `POST /program/next` (Companion, Fernbedienung) dasselbe: erst jede
Folie, nach der letzten schwarz (das Liedfenster bleibt). Danach, solange der
Bibeltext **des laufenden Programmpunkts** zu sehen ist, zeigt Weiter dessen
nächste Seite („Nächste Seite“), nach der letzten blendet es ihn aus
(„Ausblenden“); erst der Druck danach startet den nächsten Programmpunkt. Ein
von Hand gezeigter Bibeltext (nicht der des Punkts) hält Weiter nicht auf. Die
Taste und die Zeile „Als Nächstes“ sagen, was der nächste Druck tut („Nächste
Folie“ mit Folie und erster Zeile, „Schwarz“, „Nächste Seite“, „Ausblenden“,
sonst der nächste Programmpunkt). Wer das Lied nicht ganz zeigen
will, drückt PLAY an einem anderen Punkt. Der Dienst entscheidet das (eine
Stelle: `song_step` in `app/songs.py` und `bible_step` in `app/api/bible.py`,
eingehängt über `app/program_steps.py`); zwei Drücke gleichzeitig von zwei
Geräten schalten nur einen Schritt weiter (`expected_step`, bei der Bibel
`bible:<Zeile>:<Version>:<Seite>`; der zweite Druck: 409 „program moved on“).
**Zurück** (kleinere Taste links neben Weiter, Bild auf, ←, die Zurück-Taste der
Leiste, Companion „Programm zurück“) ist das Gegenstück, in umgekehrter
Reihenfolge: im gezeigten Bibeltext des Punkts die vorige Seite; sonst im Lied
die vorige Folie, aus Schwarz die Folie davor wieder (nach dem Ende die
letzte). Auf der ersten Seite bzw. Folie (oder der Titelfolie) bleibt es dort,
mit Hinweis – es springt nie versehentlich in den Punkt davor. Ohne Lied und
Bibeltext wird der Punkt davor **Als Nächstes** gewählt (amber „mit Zurück
gewählt“), gestartet wird nichts: erst Weiter startet ihn. Einen Punkt neu zu
starten würde Mutegruppe, Licht und Kameras live noch einmal setzen; ein
versehentlicher Presenter-Klick soll das nie tun. Jeder Start (Weiter oder
PLAY) beendet die Wahl.

Tastatur und Presenter (immer, solange die Seite offen ist; nicht beim Tippen in
einem Feld oder bei offenem Dialog):

| Taste | Wirkung |
|---|---|
| Bild ab, → (Presenter vor) | das große Weiter (im Lied des laufenden Programmpunkts: nächste Folie, dann schwarz; zeigt er seinen Bibeltext: nächste Seite, dann ausblenden; dann der nächste Punkt) |
| Bild auf, ← (Presenter zurück) | Zurück (im Bibeltext die vorige Seite, im Lied die vorige Folie; sonst den Punkt davor als Nächstes wählen, ohne ihn zu starten) |
| Leertaste | nur nächste Folie des gezeigten Lieds, nie ein Programmpunkt |
| B oder . | Bildschirm schwarz / wieder an (ohne Lied: Anzeige-PC schwarz / aus) |
| H | Beamer hide / unhide (wie die Tasten „Beamer hide/unhide“; nach dem Start gilt der Beamer als sichtbar) |

**Neues Lied…** (im Liedauswahl-Fenster) legt ein Lied an: Titel, Copyright
und Liedtext einfügen; jede Leerzeile beginnt eine neue Folie, die Folien werden
durchnummeriert. Eine Folie kann als Refrain markiert werden; er kommt dann
automatisch nach jeder Strophe (Schalter: am Anfang, nach jeder Strophe, am
Ende). Die Reihenfolge lässt sich auch von Hand eintippen, z. B. `R 1 2 R 3 R`
(R = Refrain); die Vorschau zeigt alle Folien in dieser Reihenfolge. Gespeichert
wird als FoilPresenter-`.foil`-Datei in der Bibliothek auf dem Anzeige-PC
(Dateiname wie in FoilPresenter, z. B. `Gott_ du bist da.foil`); eine vorhandene
Datei wird nie überschrieben.

Der Agent braucht dafür die neue Version (Weboberfläche auf dem Anzeige-PC:
*Update*). Endpunkte, z. B. für Companion:

| Methode | Pfad | |
|---|---|---|
| GET/PUT | `/songs/settings` | Liedanzeige-Einstellungen |
| POST | `/songs/library/reload` | Bibliothek vom Anzeige-PC lesen |
| GET | `/songs`, `/songs/{datei}` | Liste, ein Lied mit allen Folien |
| GET | `/songs/live` | was gerade angezeigt wird; `screens`: je Bildschirm ok oder Grund |
| POST | `/songs/create` `{"title", "copyright", "slides", "refrain", "order"}` | neues Lied in der Bibliothek speichern |
| POST | `/songs/show` `{"song_id", "slide"}` | Folie anzeigen |
| POST | `/songs/next`, `/songs/prev`, `/songs/blank`, `/songs/hide` | weiter, zurück, schwarz, aus; weiter/zurück optional `{"expected_step"}` (409 „stale“, wenn ein anderes Gerät schneller war) |
| GET | `/song-remote` | Handy-Fernbedienung: Adresse für den QR-Code (mit Code), `connected`, `expires_in_seconds` (siehe unten) |
| POST | `/song-remote/token`, `/song-remote/off` | neuer Code (der alte gilt sofort nicht mehr), aus |

### Handy-Fernbedienung (QR-Code)

Für jemanden, der nur ein Lied weiterklicken soll: **Liedanzeige → Taste „Handy“** (QR-Symbol rechts in der Zeile „Lied“, mit grünem Punkt,
solange ein Handy verbunden ist) zeigt einen QR-Code. Mit dem Handy scannen und das Handy
weitergeben. Die Seite (`/remote/songs`, Hochformat, dunkel, ohne Zoom und Scrollen)
zeigt „Kein Lied ausgewählt“, bis ein Lied auf dem Bildschirm ist, dann oben die
aktuelle Folie genau wie auf dem Beamer (`js/slide-render.js`, dieselbe Zeichnung
wie im Bereich Liedanzeige; schwarz, wenn schwarz geschaltet ist), darunter klein
die nächsten Folien, Titel und Position, und unten ein großes grünes **Weiter**
und daneben **Zurück**. Weiter schaltet Folie für Folie bis schwarz nach der
letzten und hält dort an: den nächsten Programmpunkt startet nur die Hauptseite.
Zurück geht eine Folie zurück, aus Schwarz wieder auf die letzte. Die Seite fragt
jede Sekunde nach (nicht, solange das Handy schläft; beim Aufwachen sofort) und
hält den Bildschirm an, wo der Browser das erlaubt.

Das Handy schaltet nur, solange kein Programmpunkt läuft oder der laufende
Programmpunkt dieses Lied ist. Ist das Programm weiter (z. B. bei der Predigt)
und das Lied nur noch schwarz stehen geblieben, zeigt das Handy „Lied beendet –
warte auf das nächste“ und schaltet nichts: Weder bringt Zurück die letzte Folie
zurück, noch hebt Weiter das Schwarz auf.

Jeder Schritt nennt den Stand, von dem er ausgeht (`expected_step`, derselbe
Schlüssel wie beim Weiter im Programm). Das tun auch Weiter und Zurück im
Bereich Liedanzeige (`/songs/next`, `/songs/prev` mit `{"expected_step"}`; ohne
ihn schalten ältere Aufrufer wie bisher). Haben iPad und Handy gleichzeitig
gedrückt, gilt nur einer; das andere bekommt 409 („stale“) und zeigt einfach den
neuen Stand – es wird nie eine Folie übersprungen.

Zugang (`app/song_remote.py`): Der Dienst hat weiter keine Anmeldung (nur im
Kirchen-LAN, keine Aufrufe von fremden Seiten, s. `app/request_guard.py`). Die
Fernbedienung bekommt zusätzlich einen zufälligen Code (128 Bit, in
`song_remote.json`, bleibt über einen Neustart). Er steht im QR-Code hinter `#t=`
(der Teil hinter `#` geht nie an den Server, also in kein Log) und geht von der
Seite im Kopf `X-Remote-Token` mit. Jeder Aufruf unter `/remote/api/` prüft ihn
(fehlt oder falsch: 401; älter als 12 Stunden: 401 „expired“, das Handy zeigt
„Code abgelaufen – neuen QR-Code scannen“, und beim nächsten Öffnen des Dialogs
entsteht ein neuer; der Dialog zeigt, bis wann der Code gilt); **mit** diesem Kopf wird jeder andere Pfad abgelehnt
(403), der Code öffnet also nur das Weiterschalten. Die Antworten enthalten nur,
was das Handy zeichnet (Folien, Layout, Schrift und Farben), keine PCs, Pfade oder
Bibliothek. *Neuer Code* macht den alten sofort ungültig (das Handy zeigt „Code
nicht gültig“), *Aus* lässt keinen Code mehr gelten, bis wieder *Neuer Code*
gedrückt wird. Der Dialog zeigt „Handy verbunden“, solange ein Handy nachfragt.
Die Adresse im QR-Code ist die, unter der die Hauptseite geöffnet ist (die IP des
Streaming-PCs); ist sie über `localhost` geöffnet, nimmt der Dienst seine eigene
LAN-Adresse, und ohne eine solche (oder bei `127.0.0.1`) warnt der Dialog. Der
QR-Code entsteht auf der Seite selbst (`js/qr.js`, ein kleiner Encoder nach dem
Algorithmus von Project Nayuki, MIT-Lizenz, Hinweis in der Datei; kein Internet
nötig). Das Handy muss im selben Netz sein. Weil die Hauptseite ohne Anmeldung
offen ist, könnte jemand mit dem Handy sie trotzdem von Hand aufrufen; der Code
selbst gibt dafür nichts her. Deshalb rät der Dialog, das Handy vor dem
Weitergeben auf die Seite zu sperren (iPhone: Geführter Zugriff, Android:
Bildschirm anheften). `GET /song-remote` liefert den Code mit (in `url`), weil
die Hauptseite daraus den QR-Code zeichnet; diese Antwort ist damit so offen wie
die Hauptseite selbst, mit dem Code allein kommt man aber nicht an sie heran.
Schlägt ein Schritt fehl, bekommt das Handy nur einen kurzen deutschen Text, nicht
die Meldung des Display-PCs (die steht im Dienst-Log).

| Methode | Pfad | |
|---|---|---|
| GET | `/remote/songs` | die Handy-Seite (enthält keine Daten) |
| GET | `/remote/api/songs/state` | das Lied auf dem Bildschirm, `step_key`, `at_start`, `at_end`, `ended` (Kopf `X-Remote-Token`) |
| POST | `/remote/api/songs/next`, `/remote/api/songs/prev` `{"expected_step"}` | eine Folie weiter (bis schwarz) / zurück |

## Kamera-Presets im Programm

Jeder Programmpunkt hat eine Zeile **Kamera-Presets**: pro Kamera (Cam 1,
Cam 2) ein VISCA-Preset (Namen wie bei den Preset-Tasten der Kamera-Sektion)
und **Umschalten nach … s** (Standard 5 s, 1 bis 30 s). Ein Preset faehrt
die Kamera sichtbar an; damit diese Bewegung nie im Stream zu sehen ist,
bewegt der Dienst nur die Kamera, die in OBS gerade **nicht** live ist
(`app/camera_program.py`):

1. OBS wird gefragt, welche Kamera live ist. Heisst die Programmszene wie eine
   Kamera („Cam 1“, „Cam 2“), ist es diese. In jeder anderen Szene zaehlt jede
   sichtbare Kamera-Quelle („Cam1_klein“, auch in verschachtelten Szenen).
   Ist OBS nicht erreichbar, bewegt sich keine Kamera.
2. Die Kamera, die nicht live ist, faehrt ihr Preset an.
3. Nach der Wartezeit schaltet OBS auf sie um (wie die Taste „Cam N Live“).
   Hat inzwischen jemand OBS umgeschaltet, passiert nichts mehr.
4. Nach der Ueberblendung faehrt die vorher aktive Kamera ihr Preset an; auf
   sie wird **nicht** umgeschaltet, das macht der Bediener von Hand.

Sonderfaelle: Ist keine Kamera live (Titel, PC, Beamer), fahren beide sofort
an und es wird nicht umgeschaltet. Ein Preset nur fuer die Kamera, die live ist,
wird uebersprungen; ebenso alles, wenn beide live sind (Bild im Bild). Der
naechste Programmpunkt bricht ein noch wartendes Umschalten ab. Die Meldung
nach dem Start nennt den ersten Schritt, das Ergebnis des Umschaltens folgt
als zweite Meldung (`GET /program/status` → `camera`).

**OBS-Szene pro Kamera** (Dropdown neben dem Preset der Kamera, Liste aus OBS):
Statt automatisch „Cam N Live“ zu schalten, schaltet OBS in Schritt 3 auf die
Szene der Kamera, die ihr Preset angefahren hat. Ist keine Kamera live, kommt
die Szene einer bewegten Kamera (Cam 1 zuerst) ebenfalls erst nach der
Wartezeit (die Kameras fahren noch). Eine Szene zählt nur für eine Kamera,
deren Preset angefahren wird; bewegt sich nichts, bleibt OBS, wie es ist.
*OBS · automatisch* lässt alles wie oben beschrieben.

Die Wartezeit ist fest: Ob eine Kamera ihr Ziel erreicht hat, meldet VISCA
nicht zuverlaessig. Langsame Preset-Fahrten brauchen einen groesseren Wert.

## Programm-Vorlagen

Ein Gottesdienst sieht meist gleich aus: **Programm → Vorlagen… → Speichern**
legt das aktuelle Programm unter einem Namen ab (`program_templates.json`). Pro
Zeile gibt es den Schalter **Liedplatz**: dort kommen beim Anwenden die Lieder
des Tages hinein. Die Wahl wird mit der Vorlage gespeichert: wird eine Vorlage
mit diesem Namen wieder gespeichert (ersetzt), stehen die Schalter so, wie sie
zuletzt gespeichert wurden (`GET /program/templates/{id}/slots`). Die Zeilen
werden dazu zugeordnet über die Programmzeile, aus der sie gespeichert wurden
(auch wenn ihr Titel sich seitdem geändert hat, z. B. „Lied 1“ nach dem
Anwenden), sonst über den Titel, sonst über die Stelle zwischen zwei
zugeordneten Zeilen. Nur für Zeilen ohne gespeicherte Wahl (neue Zeilen, eine
neue Vorlage) wird geraten: Zeilen mit Lied oder mit „Lied“/„Lobpreis“ im
Titel. Was im Dialog von Hand umgeschaltet wurde, bleibt bis zum Schließen
so. Ein Lied in einer Zeile ohne Liedplatz bleibt fest in der Vorlage.

**Anwenden**: Vorlage wählen, Lieder eintragen, entweder als Text (ein Lied pro
Zeile, Titel oder Liederbuch-Nummer wie `GHS 20`, Nummerierung wie `1.` wird
ignoriert) oder einzeln über **Lied aus der Bibliothek**. Jede Zeile wird in der
Bibliothek gesucht; ist sie nicht eindeutig oder fehlt sie, gibt es **Wählen**
(Vorschläge zuerst). Die Lieder füllen die Liedplätze der Reihe nach; mehr Lieder
als Liedplätze werden direkt nach dem letzten Liedplatz angehängt (als Kopie
dieser Zeile), übrige Liedplätze bleiben ohne Lied, ein Lied, das nicht in der
Bibliothek ist, steht als Text im Titel. Die Vorschau zeigt das Programm genau so,
wie es danach aussieht. **Programm ersetzen** (mit Rückfrage) ersetzt das ganze
Programm und setzt den Ablauf zurück.

**Gottesdienstablauf-PDF**: **PDF importieren** liest das ausgefüllte Formular
„Gottesdienstablauf“ (AcroForm-Textfelder `Lied1`…`Lied6`, `Textlesung`,
`Predigt`, `Begrüßung1.Stunde`, …). Die Lieder kommen in die Liedzeilen (eine
reine Nummer wie `101` findet das Lied, wenn sie nur in einem Liederbuch
vorkommt), die Personen in die Vorlagenzeilen mit passendem Titel – in der
Reihenfolge des Ablaufs, Liedplätze ausgenommen. Personen ohne passende Zeile
nennt die Vorschau. Der letzte Import bleibt gespeichert (`program_pdf.json`)
und steht als **Zuletzt empfangen** bereit; so kann auch ein anderes Programm
das PDF schicken, z. B.
`curl -X POST --data-binary @Gottesdienstablauf-20261126.pdf -H "Content-Type: application/pdf" "http://192.168.188.20:8765/program/pdf?filename=Gottesdienstablauf-20261126.pdf"`.

**PrivatePlanner**: Unter **Vorlagen → Anwenden → PrivatePlanner: Termine laden**
einen Gottesdienst auswählen und **Aus PrivatePlanner übernehmen** drücken. Der
kommende Samstag (einschließlich heute, wenn Samstag ist) ist vorausgewählt;
fehlt er im Dienstplan, muss ein anderer Termin gewählt werden. Der Mixer-Dienst
liest die Besetzungen und manuellen Werte aus der Tagesübersicht unter
`https://privateplanner.tail4de269.ts.net`. Dafür muss `PRIVATEPLANNER_MIXER_TOKEN`
als Umgebungsvariable beim PrivatePlanner gesetzt sein. Auf Windows liest der
Mixer denselben Token aus `C:\ProgramData\MixerMuteService\privateplanner-mixer-token.txt`;
die Datei ist nur für Administratoren und SYSTEM lesbar und bleibt bei Updates
erhalten. Den Token nie ins Repository übernehmen. Der Rechner des Mixer-Dienstes muss
mit Tailscale verbunden sein. Bei Liedern wird der manuelle Wert übernommen, nicht
der Name der Musikbegleitung. Der Import füllt die Vorschau, ändert das Programm
aber erst beim Anwenden der Vorlage. Der PrivatePlanner muss vom Rechner des
Mixer-Dienstes erreichbar sein und die Felder in der Tagesübersicht anzeigen.

**Personen zuordnen**: Unter **Vorlagen → Anwenden → Personen zuordnen** lässt
sich für jede Programmzeile ein Ablaufpunkt oder ein einzelner PrivatePlanner-Dienst
auswählen. Die Dienste stehen nach dem Import des PrivatePlanner-Ablaufs zur
Verfügung. **Automatisch** verwendet die bisherige Titelzuordnung, **Nicht ändern**
lässt die Person der Zeile unverändert. Mehrere Zeilen dürfen dieselbe Quelle
verwenden. Die Auswahl wird für die gewählte Vorlage gespeichert; die Vorschau
zeigt das Ergebnis. Nach Änderungen an Zeit oder Titel einer zugeordneten Zeile
muss die Zuordnung zurückgesetzt und neu gewählt werden. Fehlt ein zugeordneter
PrivatePlanner-Dienst im importierten Ablauf, wird die Übernahme blockiert.

| Methode | Pfad | |
|---|---|---|
| GET | `/program/templates` | Vorlagen |
| POST | `/program/templates` `{"name", "slots", "replace"}` | aktuelles Programm speichern (`slots`: IDs der Liedplatz-Zeilen) |
| GET | `/program/templates/{id}/slots` | gespeicherte Liedplatz-Wahl für die aktuellen Programmzeilen (`{"slots": {Zeilen-ID: true/false}}`; fehlende Zeilen: keine gespeicherte Wahl) |
| DELETE | `/program/templates/{id}` | Vorlage löschen |
| GET | `/program/templates/{id}/person-mapping` | Programmzeilen und verfügbare Personenquellen |
| PUT | `/program/templates/{id}/person-mapping` `{"row", "point"}` | Quelle für eine Programmzeile festlegen (`null`: automatisch, `""`: nicht ändern) |
| DELETE | `/program/templates/{id}/person-mapping` | alle Personenzuordnungen der Vorlage zurücksetzen |
| POST | `/program/templates/{id}/apply` `{"songs": [{"song_id", "text"}], "persons": [{"id", "person"}], "dry_run"}` | anwenden (`dry_run`: nur Vorschau; `persons` aus dem PDF-Import) |
| POST | `/songs/match` `{"lines"}` | Liedzeilen in der Bibliothek suchen |
| POST | `/program/pdf?filename=` (Body: PDF, max. 5 MB) | Gottesdienstablauf-PDF einlesen und als letzten Import speichern |
| GET | `/program/pdf` | letzter Import (`songs`, `points`, `date`) oder `null` |
| GET | `/program/planner` | verfügbare Daten und kommender Samstag |
| POST | `/program/planner?day=YYYY-MM-DD` | ausgewählten PrivatePlanner-Ablauf als letzten Import speichern |

## PDF für Mikrohelfer

**Programm → ⋮ → PDF für Mikrohelfer** öffnet das Programm als eine A4-Seite
(Hochformat) in einem neuen Tab, zum Drucken oder Teilen (iPad und Desktop). Der
Dienst schreibt das PDF selbst (`app/mic_sheet.py`, Standardschrift Helvetica,
ohne zusätzliches Paket) und liest dafür nur Programm, Gruppen und Konfiguration;
**ans Pult geht nichts**.

Pro Programmpunkt, in Programmreihenfolge: Zeit, Titel (mit Lied die Nummer wie
im Programm: `GHS 440 · Titel`), Person, Mutegruppe mit den Mikrofonen
(`Nummer Name`, ohne bekannten Namen nur die Nummer) und die Änderung zum
vorherigen Punkt der Liste: **NEU** (schwarzes Feld) = einschalten / ausgeben,
**AUS** (umrandet) = nicht mehr gebraucht. Ein Punkt ohne Mutegruppe lässt die
Mutes, wie sie sind („bleibt“). Ohne exklusives Unmute
(`exclusive_group_unmute: false`) bleiben die Kanäle der vorigen Gruppe offen.

Weggelassen werden:
- Punkte mit „Ankündigung“ im Titel (auch „Ankündigungen“, Groß/klein egal),
  aber nur ohne „+“: „Ankündigungen + Gebet“ bleibt drin –
  ihre Mutegruppe zählt aber für das, was danach offen ist; ausgeblendete Punkte
  („Weiter“ überspringt sie) ganz;
- OBS, Kameras, Licht, Desktop-Schritte und Bibel-Einblendungen.

Als Mikrofon zählen nur Eingänge (1…`max_channels`), außer:
- Busse (Echo/FX, Monitor, Main L/R): alles über `max_channels`;
- Kanäle mit **immer an**;
- die `mixer_channels` der Audio-Desktop-Tasten (Musik, Playback);
- Eingänge, deren Name ein Zuspieler-, Effekt- oder Monitor-Wort enthält (ganzes
  Wort, Ziffern trennen): `PC`, `USB`, `AUX`, `Laptop`, `Handy`, `Tablet`,
  `iPad`, `Bluetooth`, `BT`, `CD`, `Playback`, `Zuspiel(er)`, `Musik`, `Media`,
  `Stream`, `Stereo`, `Echo`, `Hall`, `Reverb`, `FX`, `Effekt`, `Delay`,
  `Monitor`, `Return`, `Main`, `Summe`, `Master` (z. B. `PC1`, `USB`,
  `Ear Monitor`). Die Liste steht in `_NOT_MIC_WORDS`.

Kopf: Datum (das des importierten Gottesdienstablaufs, wenn es zwischen gestern
und in einer Woche liegt, sonst heute), Fuß: Druckzeit. Die Schrift ist so groß
wie möglich (10,5 bis 7,5 pt); wird es eng, steht die Person hinter dem Titel und
NEU/AUS in einer Zeile. Passt es auch bei 7,5 pt nicht, geht es auf einer zweiten
Seite weiter (kleiner wird es nicht).

| Methode | Pfad | |
|---|---|---|
| GET | `/program/mic-sheet.pdf` | das PDF (`inline`, `Cache-Control: no-store`) |

## Licht

Die Section **Licht** steuert das ganze Licht; in der Steuerung gibt es die
Kategorien Licht und Mixer nicht mehr (Katalog v8 räumt sie aus, eigene Tasten
darin bleiben). Programmzeilen und eigene Tasten, die diese
Tasten per ID nutzen, funktionieren weiter; Companion/Stream Deck kann sie auch
weiter über `/companion/buttons/{id}/press` drücken.

- **Presets** (oben, die Hauptsache im Alltag): große Kacheln, Antippen blendet
  das Preset mit dem eingestellten Übergang ein. Eine Kachel leuchtet („aktiv“),
  solange das Licht genau so ist, wie das Preset es setzt (ein ausgeschalteter
  Scheinwerfer zählt dabei unabhängig vom gemerkten Wert; ein Raumlicht-Kreis
  des Presets ohne Antwort heißt „nicht sicher gleich“, die Kachel leuchtet dann
  nicht). Das zuletzt abgerufene Preset, das danach
  von Hand verändert wurde, zeigt „geändert“. Die Punkte auf der Kachel zeigen
  jeden Scheinwerfer (Farbe und Helligkeit, Ring = aus, Strich = bleibt, wie er
  ist), dazu die Raumlicht-Kreise („Raum 2 an · 1 aus“). *+ Preset hinzufügen*
  (die gestrichelte Kachel hinter den Presets) speichert
  das aktuelle Licht der gewählten Lichter: jeder gewählte Scheinwerfer mit
  an/aus, Helligkeit und Farbe, jeder gewählte Kreis mit seinem Zustand.
  Das „⋮“ jeder Kachel hat Umbenennen, Mit aktuellem Licht überschreiben… (die
  Auswahl der Lichter lässt sich dabei ändern, Platz und Programmzeilen bleiben;
  ein Kreis des Presets, der gerade nicht antwortet, behält seinen bisherigen
  Zustand, die Meldung sagt es), Nach vorne / Nach hinten und Löschen (mit
  Rückfrage).
  Presets heißen in der API weiter `scenes`. Alte Szenen (ein Warm/Kalt für alle,
  0 = aus) werden beim Start umgewandelt: jede Zone mit ihrer Helligkeit bzw. aus
  (den gemerkten Wert behält der Scheinwerfer), die gespeicherte Farbe für jeden
  dieser Scheinwerfer; die Reihenfolge wird einmal nach Namen gesetzt.
- **Bühne** (Art-Net, 4 Scheinwerfer): je Scheinwerfer eine Karte mit An/Aus,
  Helligkeit und Farbe. **Aus behält die Helligkeit**: Der Regler bleibt stehen
  und wird grau, gesendet wird 0; Einschalten bringt den Wert zurück (ohne
  gemerkten Wert: *Einschalten auf*). Ein Regler eines ausgeschalteten
  Scheinwerfers merkt sich den Wert nur, das Licht bleibt aus (ein versehentlich
  berührter Regler schaltet im Gottesdienst kein Licht ein). Die Farbe ist ein
  Regler warm ↔ kalt über die beiden Weiß-Kanäle (0–510): von links nur Warm
  (255), Kalt wird bis zur Mitte (beide 255) dazugemischt, dann nimmt Warm nach
  rechts ab. Der stärkere Kanal steht immer auf 255, die Helligkeit regelt Kanal 1.
  Companions Farbe (Warm 255, Kalt 50) liegt genau darauf. *Alle gleich*: ein
  Regler bewegt Helligkeit bzw. Farbe aller vier (pro Gerät gemerkt). *Alle an*
  schaltet jeden auf seinen Wert, *Alle aus* aus. Beim Ziehen folgt das Licht
  direkt, Tasten und Presets blenden mit dem Übergang. Darunter zwei kleine
  Chips: *Übergang* und *Einschalten auf* (Antippen öffnet den Regler). Der
  Dimmschritt der Heller/Dunkler-Tasten (über Companion/Stream Deck) steht nicht
  mehr auf der Seite, bleibt aber gespeichert (`PUT /lights/settings {"steps"}`).
  Die Tasten der Steuerung arbeiten wie bisher: An/Aus-Taste einer Zone
  bringt den gemerkten Wert zurück (ohne gemerkten Wert *Einschalten auf*),
  Wärmer/Kälter ändert jeden Scheinwerfer um denselben
  Schritt (Antwort `level`: der gemeinsame Wert bzw. der Mittelwert, sobald die
  Scheinwerfer sich unterscheiden; `levels`: je Scheinwerfer). Eine ungültige
  Eingabe an `POST /lights/stage` (unbekannte Zone, Wert außerhalb 0–255, leere
  oder unbekannte Änderung) gibt 400, es wird nichts gesendet; 502 heißt: Senden
  gescheitert. Ist der gespeicherte Frame beim Start ungültig, werden alle
  Scheinwerfer als aus geladen (ihre Werte bleiben), ein Scheinwerfer ohne
  gültigen Eintrag nimmt Helligkeit und Farbe aus dem gespeicherten Frame.
  Art-Net wie in Companion (Verbindung `generic-artnet`): Knoten
  192.168.188.48, Universe 0, je Scheinwerfer Kanal 1 Helligkeit, 2 Warm,
  3 Kalt (Links 1–3, Mitte links 5–7, Mitte rechts 9–11, Rechts 13–15).
  Ein Frame hat immer alle 512 Kanäle, Sequenz 0. Wie Companion schickt der
  Dienst den aktuellen Frame **jede Sekunde neu**, auch ohne Änderung, und
  beim Blenden alle 40 ms. Ohne dieses Dauersenden fällt die Bühne nach
  wenigen Sekunden auf schwarz. Das Dauersenden beginnt mit dem ersten
  Bühnenbefehl aus der App und läuft danach auch nach einem Neustart weiter
  (`stage_active` in `native_control_state.json`). Bis dahin sendet der
  Dienst nichts, damit er ein noch genutztes Companion nicht stört.
  Alle Pakete gehen über einen Socket mit festem Absender-Port 6454. Ein Regler
  schickt höchstens alle 60 ms und nie zwei Werte gleichzeitig (sonst konnten
  sie sich überholen und das Licht flackerte).
  **Nur ein Programm darf die Bühne steuern: In Companion muss die
  Verbindung „artnet“ dauerhaft deaktiviert sein.** Der Knoten (Electroconcept
  „Node 1“) mischt zwei Quellen nach HTP, pro Kanal gewinnt der höhere Wert:
  Solange Companion mitsendet, kann die App nicht unter Companions Werte
  dimmen oder ausschalten. Jeder Bühnenbefehl schaltet das Dauersenden ein,
  auch eine Programmzeile mit Lichtszene, und es
  bleibt an. Ein Zurückgeben an Companion gibt es nicht. Ist der gespeicherte
  Frame nach einem Neustart ungültig, wartet das Dauersenden auf den nächsten
  Befehl (kein Null-Frame, keine Verdunkelung). `GET /lights/artnet` fragt den Knoten per ArtPoll und
  meldet mit `"merging": true`, dass er zwei Quellen mischt; `"sending"` zeigt,
  ob der Dienst die Bühne hält und ob das Senden scheitert.
- **Raumlicht** (Shelly, 7 Kreise): An/Aus je Kreis mit dem Zustand, den der
  Shelly meldet (alle paar Sekunden gefragt); ein Kreis, der nicht antwortet,
  zeigt „Offline“ und wird über der Section genannt („Raumlicht nicht
  erreichbar: …“). Ein Shelly, der nicht im Netz ist, wird nach 1 s Verbindungsaufbau
  aufgegeben (`SHELLY_CONNECT_TIMEOUT`); ein verbundener hat 2,5 s für die Antwort.
  Schalten versucht den Verbindungsaufbau ein zweites Mal (WLAN-Aussetzer; vor dem
  Verbinden ist nichts gesendet, es schaltet also nie doppelt), Abfragen nicht.
  Eine einzelne verpasste Abfrage ändert nichts: Ein Kreis mit bekanntem Zustand
  gilt erst nach 3 Abfragen ohne Antwort in Folge als nicht erreichbar
  (`CIRCUIT_FAILURES_UNREACHABLE`); bis dahin zeigt er seinen letzten Zustand
  (`"stale": true` in `GET /lights`, nur im Tooltip sichtbar). Alle offenen Seiten
  teilen sich die Abfragen: Jeder Shelly wird höchstens einmal je 2 s gefragt,
  egal wie viele Seiten offen sind, in eigenen Threads des Dienstes. Angetippt zeigt die Taste den
  neuen Zustand sofort (die Lampe pulsiert), bis der Shelly ihn bestätigt; schlägt
  es fehl, kommt der echte Zustand zurück. Jeder Shelly wird für sich gefragt:
  `GET /lights` wartet höchstens 0,4 s und nie auf einen Kreis, der schon zuletzt
  nicht geantwortet hat, ein toter Kreis bremst also weder die Seite noch die
  anderen. „Alle an/aus“ (auch die Steuerung-Tasten) schaltet alle gleichzeitig
  und jeden Kreis, der antwortet; ein Preset schaltet Raumlicht und Bühne
  gleichzeitig.

Im **Programm** hat jede Zeile die Spalte *Licht*: ein Preset, das beim Start
der Zeile eingeblendet wird (vor Tasten und Lied). Wird das Preset gelöscht,
startet die Zeile nicht mehr („unknown light scene“), bis ein anderes gewählt ist.

| Methode | Pfad | |
|---|---|---|
| GET | `/lights` | Bühne (`stage.fixtures`: je Scheinwerfer `on`, `level`, `warm`, `cold`; `stage.zones`: was er zeigt, 0 = aus), Einstellungen, Raumlicht-Kreise, Presets (`active`), `last_scene` |
| POST | `/lights/stage` `{"zones": {"left": {"on", "level", "warm", "cold"}}, "warm", "cold", "fade"}` | Scheinwerfer setzen (je Wert optional; eine Zahl statt Objekt: > 0 an auf diesen Wert, 0 aus mit gemerktem Wert; `warm`/`cold` oben: für alle; `fade: false` springt) |
| PUT | `/lights/settings` `{"start", "steps", "fade_ms"}` | Einstellungen |
| POST | `/lights/circuits` `{"states": {"light-front": true}}` | Raumlicht schalten; Antwort `circuits`: Zustand aller Kreise |
| GET | `/lights/scenes` | nur die Szenen |
| POST | `/lights/scenes` `{"name", "replace", "id", "lights": {"zones", "circuits"}}` | aktuelles Licht als Preset speichern; mit `id`: dieses Preset überschreiben |
| POST | `/lights/scenes/order` `{"ids"}` | Reihenfolge der Presets (jede ID genau einmal) |
| POST | `/lights/scenes/{id}/apply` | Szene einblenden |
| GET  | `/lights/artnet` | Bühnen-Knoten per ArtPoll fragen: Name, `merging` (zweiter Sender), `sending` (Dauersenden aktiv, Fehler) |
| DELETE | `/lights/scenes/{id}` | Szene löschen |

## Umbenennen

„Umbenennen“ im „⋮“-Menü macht den Namen zum Textfeld: Enter oder Wegtippen
speichert, Escape bricht ab. Die Namen speichert der Dienst, alle Geräte sehen
sie.

- **Licht**: Presets (ihr „⋮“). Scheinwerfer und Raumlicht-Kreise: das „⋮“ des
  Blocks (Bühne bzw. Raumlicht) startet einen Umbenennen-Modus (Namen
  gestrichelt, Leiste mit „Fertig“); dann öffnet ein Tipp den Namen, statt das
  Licht zu schalten. Bei Zonen und Kreisen stellt ein leerer Name den
  eingebauten Namen wieder her.
- **Steuerung** (mit *Bearbeiten*): Tasten, Kategorien und die Geräte unter
  *Alles ausschalten* (Beamer, Agent-PCs; leer = Name aus den Desktop-Profilen).
- **Programm → Vorlagen**: die Vorlagen (ihr „⋮“).
- **Kameras**: „⋮“ der Kamera → Presets umbenennen (Tasten gestrichelt); dann
  öffnet ein Tippen auf ein Preset den Namen, statt die Kamera zu bewegen.
  Gespeichert wird mit der Kamera davor („CAM1 Kanzel“), damit Programmzeilen
  die Kameras unterscheiden; leer = Name aus dem Katalog (ein selbst
  gespeichertes Preset braucht einen Namen).

Ein Umbenennen-Modus endet mit „Fertig“, wenn ein anderer beginnt, wenn sein
Bereich zugeklappt wird, und von selbst nach 30 s ohne Umbenennen; danach
schalten die Tasten wieder.

Kanäle, Mutegruppen, Steuerungstasten, Kameras und Desktop-Profile ließen sich
schon vorher umbenennen.

| Methode | Pfad | |
|---|---|---|
| PUT | `/names/{art}/{id}` `{"name"}` | `light-zone`, `light-circuit`, `power-target` (IP oder `beamer`); `""` = eingebauter Name |
| PUT | `/lights/scenes/{id}` `{"name"}` | Szene umbenennen |
| PUT | `/program/templates/{id}` `{"name"}` | Vorlage umbenennen |
| POST | `/companion/categories/{id}/rename` `{"name"}` | Kategorie umbenennen |
| PUT | `/camera-presets/{tasten-id}/label` `{"name"}` | Kamera-Preset umbenennen (`""` = Katalogname) |

## Configuration (`config.yaml`)

- `mixer.ip` / `mixer.port` / `mixer.max_channels` (input channels, default 16)
- `mixer.mode`: `direct` (default and recommended; state dump every 10 s) or
  `proxy`. Any other value stops the service from starting.
- `mixer.buses`: optional, pins a bus to a channel number/name (the others are
  discovered from the mixer). Bus channels must be above `max_channels` and
  unique.
- `safety.freshness_mode`: `latest` (default), `session` or `age`, see
  [Freshness model](#freshness-model)
- `safety.max_fader_age_seconds`: optional age cap. Leave it `null` in direct
  mode: the dump only arrives every 10 s, so a short cap blocks almost every
  send between dumps.
- `safety.allow_partial_groups`: keep `false`
- `safety.group_send_delay_ms`: delay between per-channel sends in a group
- `groups`: named channel lists (only the seed for `groups.json`)
- `server.allowed_hosts`: host names with a dot under which the page may be
  opened (for example `mixer.gemeinde.de`). IP addresses, `localhost`, names
  without a dot and `.local`/`.lan`/`.fritz.box`/... always work; any other
  name gets 403, so a web page elsewhere cannot reach the service through
  its own domain (DNS rebinding). Changing requests from a browser must also
  come from this page itself (same Origin); curl, Stream Deck and Companion
  send no Origin and are not affected.

## Connection modes

**Direct** (default): the service opens its own TCP connection to the mixer,
next to the iPad app (the mixer accepts several clients). Its subscribe
handshake, repeated as a keepalive every 10 s, makes the mixer answer with a
full state dump, so every channel's fader and mute state is known about 0.1 s
after connecting and refreshed every 10 s. If nothing arrives for 2.5
keepalive periods the link counts as dead: sends are refused ("no data from
mixer (link stale)") and the service reconnects.

**Proxy**: the iPad app connects to this host (`listen_host:listen_port`) and
the service relays everything to the real mixer, parsing every frame both ways
and injecting its own commands on the same link (only between complete app
frames; otherwise "mixer link busy (app frame in progress)").

```
iPad app --TCP--> [ this service :6400 ] --TCP--> Mixer (192.168.188.30:6400)
                         |  parses every frame both ways
Stream Deck --HTTP-->----'  injects safe mute commands on the same link
```

Caveat: the mixer does not echo a client's own commands, so the iPad never
learns about commands the service injected on its connection. Its display
stays stale, and its next touch on that channel can resend the old mute state.
Prefer direct mode.

### What the service observes

- iPad app changes (faders + mutes): `6e` command frames — fully parsed.
- Physical mute/unmute and physical fader moves: `6d` status frames — fully parsed.
- **Full state dump** (frame type `01`): the mixer answers every subscribe
  handshake about 0.1 s later with the complete state. In direct mode the
  service re-sends the handshake as a keepalive every 10 s, so every input
  channel and configured bus gets a start value right after connecting and is
  refreshed every 10 s (stable over ~60 dumps in a live test). Inputs come from
  top-level fields 1/2 (fader section in field 7), buses from top-level field 3
  (fader section in field 6, byte-identical to their `71` status frames —
  verified live for Echo and Monitor). A section must name the same channel/id
  as the object holding it; buses are discovered automatically (see below).
  In proxy mode the app sends the handshake only once, so there is one dump per
  app connection and no periodic refresh.
- Changes on the console are not always visible as live frames (a dump showed
  channel 1 moving without any status frame in between), so the periodic dump
  is the reliable source in direct mode.

### Channel addressing (important quirk)

Input channels 2–16 are addressed **positionally** in the payload: `08 XX` with
`XX = channel − 1` (channel 2 = `08 01` … channel 16 = `08 0f`). **Channel 1 is
the exception** — it is addressed by a fixed object id (`15 00abc93d`) rather
than `08 00`, which the mixer never uses. The service handles this for both
reading and sending (see `CHANNEL_ID_FIELDS` in `app/protocol.py`).

**Buses/auxes** (e.g. Echo, Monitor) are a separate object class with their own
frame format:

| | input channels | buses |
| --- | --- | --- |
| command type | `6e` | `72` |
| status type | `6d` | `71` |
| mute flag | `20 01` | `18 01` |
| fader marker | `2d` | `3d` |
| id | `08 XX` (or `15…` for ch 1) | `08 <varint>` (Echo=`8001`, Monitor=`8301`) |

Buses are **discovered automatically** from the state dump (`app/buses.py`):
every bus the console reports gets the next free API/UI channel number and its
console name, and is then controllable like any other channel (including in
groups). The assignment is saved in `buses.json` next to `groups.json`, so a
bus keeps its number across restarts. Buses listed under `mixer.buses` in
`config.yaml` keep the number and name given there (Echo = 17, Monitor = 18,
because existing groups use them); the rest follow in id order (19 Hall 2 …
24 Bus 8, then 25 for the main L/R output). The main L/R output (id 255,
"Saal L/R MIX OUTPUT") is a channel with its own fader and mute like any bus,
but because a mistake there silences the whole room, **groups never switch it**:
not on mute, unmute or toggle (a member is reported as `protected`), not in the
solo-on-unmute (reported in `protected_others`), and "group from current status"
leaves it out. Only its own channel controls (UI strip, `/channels/<n>/…`, a
channel key) send to it. Its command frame (`72 … 08 ff01 [18 01] 3d <fader>`)
follows the bus format verified on the other buses; the main output itself was
not switched live before this was added, so test it once on the console before
a service. Built commands are
byte-identical to what the iPad app sends. Channel labels (`name`) flow
through `/state` to the UI.

## Freshness model

A stored value may only be sent if it was **observed on the current mixer
link**: after a reconnect, nothing from before counts until the mixer reports
it again (in direct mode: the dump right after connecting).
`safety.freshness_mode` adds:

- `latest` (default): any age on the current link.
- `session`: the same as `latest` (kept for older configs).
- `age`: additionally newer than `max_fader_age_seconds` (1 s if unset).

In all modes a value must have been **observed** (never a default/dummy), the
fader hex must be valid (finite, 0..1000), the link must be live and the
service not in panic. Commands are serialised, so two requests for the same
channel can never both act on the same old state.

## Architecture

```
Stream Deck --HTTP--> Local Service --TCP command--> Mixer
                          ^---------TCP state updates-----'
```

- `app/protocol.py` — `COMMAND_PREFIX`, `build_mute_command()`, fader encoding
  (`fader_value_to_hex()` / `fader_hex_to_value()`), and the byte-based frame
  parser (`StreamBuffer`, `parse_hex_stream()`), which also reads the input
  channels from the mixer's start dump.
- `app/state.py` — async-safe per-channel state store (monotonic timestamps).
- `app/mixer_client.py` — direct link (default): persistent TCP connection,
  subscribe/keepalive, liveness check, reconnect with backoff (1/2/5/10s), sender.
- `app/proxy.py` — transparent TCP proxy (`mode: proxy`): relays iPad<->mixer
  traffic, parses every frame into state, injects safe commands between frames.
- `app/safety.py` — per-channel and per-group safety checks.
- `app/controller.py` — the only sanctioned send path (state → safety → build →
  send → log), serialised by one command lock.
- `app/groups.py` / `app/buses.py` — mute groups (`groups.json`) and discovered
  buses (`buses.json`).
- `app/jsonstore.py` — atomic writes for all JSON files, also off the event loop;
  an unreadable file is kept as `<name>.corrupt` instead of being overwritten.
- `app/native_controls.py` / `app/companion_buttons.py` — Steuerung keys (lights,
  cameras, OBS, beamer) and their catalog.
- `app/api/` — the HTTP routes, one module per area (`mixer`, `groups`,
  `program`, `controls`, `desktop`, `power`, `cameras`); handlers stay thin.
- `app/actions.py` — runs a key, desktop profile or file by its ID; Steuerung,
  the camera section and Programm rows all use it.
- `app/display_agent.py` — the one client for the display agents (port 8766);
  the agent token is only ever sent to LAN addresses.
- `app/responses.py` — answer shapes: every refusal is `{"ok": false, "reason": ...}`
  with 400/404/409/502/503.
- `app/web_layer.py` — what every request passes: the refusals, `Cache-Control`,
  timings and the request log.
- `app/pools.py` / `app/performance.py` — worker threads per kind of device;
  the numbers of `GET /diagnostics/performance`.
- `app/request_guard.py` — refuses requests from other web sites (Origin) and
  foreign host names (DNS rebinding); extra names via `server.allowed_hosts`.
- `app/main.py` — app setup, start order of the features, static UI.
- `app/static/` — the web control panel, no build step: `index.html` (markup),
  `css/app.css`, and `js/*.js` as classic scripts that share one global scope
  and load in the order listed in `index.html` (`core.js` first with `api()`,
  `toast()` and the shared state, `main.js` last, which starts the polls).
  A function a file calls while it loads must be in that file or an earlier
  one. The release build writes its id into `<meta name="mixer-build">` and
  the `?v=` of every script and stylesheet.
- `tools/probe.py`, `tools/analyze.py` — read-only capture/decode helpers used to
  reverse-engineer the protocol.
- `tools/capture_proxy.py` — passive relay between the mixer app and the mixer
  that logs and decodes every frame (never sends anything of its own). Point
  the app's IP at `127.0.0.1`; logs go to `captures/`.

## Performance

The streaming PC also runs OBS, and several pages poll the service all the time.
Everything runs on one event loop, so three rules keep it quick:

- **No polled page waits for a device.** `/lights`, `/media` and `/obs/status`
  give the last answer after about 12 ms; the newer one comes with the next poll.
  Only without an answer (right after the service started) or right after a key
  they wait for one, up to 1 s (`/media` 1.6 s). A room light state older than 10 s
  is waited for too (0.4 s), and is unknown without a new answer. An answer asked for before a key is never shown
  after it. The mixer's safety checks use none of this: they read the live state.
- **Nothing blocks the event loop.** Calls to devices run in worker threads, each
  kind of device in its own pool (`app/pools.py`), so one that hangs delays no
  other. What the service saves by itself during a service (light levels, a
  row's start) is written in the background, what a user saves in a thread
  (`app/jsonstore.py`).
- **Browsers keep what cannot change.** Scripts and styles with the running build
  id in their address are kept for good; the page itself is checked every time.

`GET /diagnostics/performance` shows how this works out on the real PC: the median
and p95 of every route's last 200 answers, how late the event loop was and which code
held it (`event_loop.last[].where`; "waiting" means the PC gave the service no
processor time, e.g. because OBS took it), processor time, and the worker
threads. Slow polls (over 0.25 s) and a standing event loop are also logged as
warnings, at most once a minute each. The log has a line for each request
that does something or fails, not for the polls.

Measuring on a developer's machine, with fakes only (three browsers, devices
quick, slow or switched off):

```bash
python -m tools.bench_service --seconds 20 --json after.json
python -m tools.bench_service --compare before.json after.json
```

## Protocol (reverse-engineered)

```
COMMAND_PREFIX = 5a5a5a5a5a5a0000006e000000     (App -> Mixer, accepted)
STATUS frames  = 5a5a5a5a5a5a0000006d00000100   (Mixer -> iPad, status only)

Channel N: XX = N - 1 (one byte hex)
Mute:   PREFIX + 090908 XX 20012d FFFFFFFF
Unmute: PREFIX + 070708 XX     2d FFFFFFFF
FFFFFFFF = current fader value (exactly 4 bytes / 8 hex chars)
```

Status (`6d`) frames carry the same channel/fader structure and may contain a
lot of trailing null padding; they are parsed for state but never sent.

Frames are a length-delimited protobuf message behind the header:
`5a×6 | type u32 | length u32 | varint msg_len | message`. In a channel's
fader section field 1 = index, 4 = muted, 5 = fader; fields that are 0 are
omitted (so channel 1 has no index, and a fader at −∞ has no fader field).

**Fader value:** `FFFFFFFF` is a little-endian float32 position from `0.0`
(−∞, bottom) to `1000.0` (top). Captures match an X32-style law: about 750 =
0 dB, 500 = −10 dB, 375 = −20 dB, 1000 = +10 dB (used for display only).
NaN or out-of-range values are never parsed as state and never sent. There is
no fader-only command: a fader move always re-sends the observed mute flag.

## Notes / open questions

- It is not yet confirmed whether the mixer pushes status updates to an extra
  TCP connection or requires an initial sync request. If no fresh updates
  arrive, **every send is blocked by design** and `/state` shows the channels
  as unsafe — this is the intended fail-safe behaviour, not a bug.
- No safe mute-only command (without a fader value) has been found, hence the
  observed-fader-value requirement.
- The protocol is reverse-engineered and incomplete; `07 07` / `09 09` appear to
  be length/type markers but are not officially confirmed.

## systemd (Linux autostart)

See `systemd/mixer-mute-service.service`; adjust paths, then:

```bash
sudo cp systemd/mixer-mute-service.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now mixer-mute-service
```
