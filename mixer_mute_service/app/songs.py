"""Song display: FoilPresenter songs from the display PC, shown slide by slide.

The song library stays where FoilPresenter keeps it, on the display PC. The
display agent there reads the .foil files from the configured folder (and
.pptx songs: app/pptx_song.py); this
service parses them (app/foil.py), keeps the result in song_library.json and
sends one slide at a time back to the agent, which shows it full screen. The
settings (folder, PC, monitor, look) are shared by all songs.

GET  /songs/settings              PUT|POST /songs/settings
POST /songs/library/reload        read the library again from the display PC
GET  /songs                       [{id, title, books, slide_count}] (slide_count: verses and
                                  refrains in order, without the title slide)
GET  /songs/{song_id}             one song with all its slides
GET  /songs/live[?have=<id>&rev=<n>]  what the screen shows: {song_id, slide, blank, song,
                                  slide_count, layout_rev} ("song" left out if the
                                  caller already has it in that layout). Slide numbers
                                  count the slides as shown: with "title_slide" on,
                                  slide 0 is the title slide; then one slide per verse
                                  or refrain (song.shown, song.layout)
POST /songs/layout                the layout of a song (or of an unsaved one) with the
                                  saved or given settings, for the page's previews
POST /songs/show {song_id, slide[, rev]}  show a slide (unblanks); rev: the layout_rev the
                                  number counts in (a page with an older one, e.g. from
                                  before the title slide was switched, lands on the same
                                  verse; an unknown one: 409)
POST /songs/next | /songs/prev    step through the current song; after the
                                  last slide "next" blanks the screen (the program's
                                  Weiter steps the running row's song the same way:
                                  song_weiter, app/api/program.py); optional body
                                  {"expected_step"} (the live state the press saw, as
                                  live_step_key): 409 "stale" if the song is no longer
                                  there (another device stepped first)
POST /songs/blank                 background only (song stays selected)
POST /songs/hide                  close the song window
POST /songs/create                a new song: written as .foil into the library
The phone remote (app/song_remote.py) reads remote_view() and steps through
remote_song_step(): the same plans, never past black after the last slide,
and only while no program row runs or the running row is this song.

Screens: the lyrics go to one or more screens at once ("targets": one PC
each, at most one per PC: a display agent has one song window), on one or
several of that PC's monitors ("monitor", or "monitors": the same slide on
each, in a window per monitor, laid out for that monitor's size: one text
size per song and monitor). A display agent from before several song
monitors refuses them (400): it gets its first monitor only (remembered as
its /song form, below), and the screen says so ("note").
Every show, blank and hide is queued for all of them at once (ScreenSender:
in order, 1 s timeout); a step waits only until one of them has it (the
others get SONG_SCREENS_GRACE more, then the answer names them "pending"),
never for one that is down, which keeps only the newest slide and gets it
again every 5 s until it answers. Answers and /songs/live carry "screens" (per screen: ok, or the
reason it failed). "target_ip" is the PC that holds the library; "monitor"
(the first screen's) is kept for older pages and files: settings without
"targets" mean that one screen, and an older page that saves "monitor"
changes the first screen only.

Layout: the service lays the song out for every screen (app/slide_layout.py:
one slide per verse or refrain, one text size per song and screen: the
largest at which every verse fits, line breaks) with the font widths and window size the screen's
display agent measures (POST /song/metrics), and sends each agent the lines
and size to draw ("layout"). Display agents from before refuse that; they
get the plain slide (and, older still, without preview and alignment) and
fit it themselves. The title slide carries
the song's number ("subtitle", e.g. "GHS 440"); an agent from before it
gets the title slide without it, still with the layout. What an agent refuses
(400: a field it does not know) is remembered for AGENT_MEMORY_SECONDS, so
it gets one request per slide, and forgotten as soon as the agent answers
with another start time (updated or restarted). A current agent that
refuses a value (422) gets that one slide again without the layout, nothing
remembered. Agents report the size of their song window with each slide: a
changed resolution lays the song out again. When the slides of a song on
screen change (the title slide switched on or off, the library reloaded),
the live slide follows its verse.
"""

from __future__ import annotations

import asyncio
import collections
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Literal, Optional, Tuple

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError, field_validator, model_serializer, model_validator

from . import agent_features, display_agent, program_steps
from .config import MAX_DESKTOP_MONITORS
from . import slide_layout as layout_engine
from .display_agent import AgentError
from .foil import FoilError, build_foil, parse_foil, song_file_name
from .jsonstore import read_json, write_json_atomic
from .pptx_song import parse_pptx
from .responses import reply

router = APIRouter()
log = logging.getLogger("mixer.songs")

TITLE_SLIDE_KEY = "Titel"
# The preferred songbook: its number goes under the title when a song is in several.
PREFERRED_BOOKS = ("ghs", "glauben hoffen singen")


def _book_abbr(name: str) -> str:
    """ "Glauben Hoffen Singen" -> "GHS"; a one-word name stays as it is."""
    words = str(name or "").split()
    return "".join(w[0] for w in words).upper() if len(words) > 1 else (words[0] if words else "")


def _book_number(book: dict) -> str:
    number = book.get("number")
    return "" if number is None else str(number).strip()


def song_number_text(song: dict) -> str:
    """ "GHS 440": the song's number as the program shows it in front of the
    title (songNumberText() in app/static/js/songs.js): the GHS number if it
    has one, else the first numbered book; "" for a song without a number."""
    numbered = [b for b in song.get("books") or [] if isinstance(b, dict) and _book_number(b)]
    preferred = [b for b in numbered
                 if any((n := " ".join(str(b.get("name") or "").lower().split())) == alias
                        or n.startswith(alias + " ") for alias in PREFERRED_BOOKS)]
    book = (preferred or numbered or [None])[0]
    if book is None:
        return ""
    return " ".join(part for part in (_book_abbr(book.get("name")), _book_number(book)) if part)
_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
# C:\... or \\server\share\...
_WINDOWS_PATH_RE = re.compile(r"^(?:[A-Za-z]:\\|\\\\[^\\]+\\[^\\]+)")
DEFAULT_SONG_PC = "192.168.188.11"
MAX_SONG_SCREENS = 4


MAX_SONG_MONITORS = 4   # monitors of one PC (the settings' monitor keys 1 to 4)
# The monitor numbers of several monitors: the same range as the display
# agent takes (its MAX_MONITORS), so a current agent never refuses one.
MAX_SONG_MONITOR_NUMBER = MAX_DESKTOP_MONITORS
SONG_MONITORS_FEATURE = "song_monitors"   # the display agent's /info "features"


class SongTarget(BaseModel):
    """One screen the lyrics are shown on: a PC's display agent and its
    monitor, or several of its monitors (the same slide on each). Empty
    "monitors" means just "monitor"; otherwise the sorted list, and
    "monitor" is its first."""
    ip: str
    monitor: int = Field(2, ge=1, le=8)
    monitors: List[int] = Field(default_factory=list, max_length=MAX_SONG_MONITORS)

    @field_validator("ip")
    @classmethod
    def _ip(cls, value: str) -> str:
        if not display_agent.allowed_target(value):
            raise ValueError("ip must be a LAN address of a PC with the display service")
        return value

    @field_validator("monitors")
    @classmethod
    def _monitors(cls, value: List[int]) -> List[int]:
        if any(type(m) is not int or not 1 <= m <= MAX_SONG_MONITOR_NUMBER for m in value):
            raise ValueError(f"monitors must be 1 to {MAX_SONG_MONITOR_NUMBER}")
        return sorted(set(value))

    @model_validator(mode="after")
    def _first_monitor(self):
        if len(self.monitors) == 1:
            self.monitor, self.monitors = self.monitors[0], []
        elif self.monitors:
            self.monitor = self.monitors[0]
        return self

    @model_serializer(mode="wrap")
    def _dump(self, handler):
        data = handler(self)
        if not self.monitors:   # one monitor: stored and answered as before
            data.pop("monitors", None)
        return data

    def all_monitors(self) -> List[int]:
        return list(self.monitors) or [self.monitor]


def clean_targets(targets: list) -> list:
    """The valid screens of a stored list, the first one per PC (a bad or
    doubled entry must not cost all the other song settings)."""
    cleaned, seen = [], set()
    for entry in targets[:MAX_SONG_SCREENS * 2]:
        try:
            target = SongTarget(**entry) if isinstance(entry, dict) else None
        except (ValidationError, TypeError):
            target = None
        if target is not None and target.ip not in seen:
            seen.add(target.ip)
            cleaned.append(target.model_dump())
    return cleaned[:MAX_SONG_SCREENS]


class SongSettings(BaseModel):
    library_path: str = Field("", max_length=260)
    target_ip: str = DEFAULT_SONG_PC         # the PC with the library
    monitor: int = Field(2, ge=1, le=8)      # the first screen's (older pages and files)
    targets: List[SongTarget] = Field(min_length=1, max_length=MAX_SONG_SCREENS)
    fullscreen: bool = True
    font: str = Field("Verdana", min_length=1, max_length=60)
    # Text size in px on a 1080 px high screen, the same on every slide of a
    # song (app/slide_layout.py): if a verse does not fit, the whole song gets
    # smaller until every verse fits on its one slide (never below the
    # readable minimum). Earlier this was the largest size of each slide on
    # its own; a saved value is taken over as it is.
    font_size: int = Field(72, ge=12, le=240)
    text_color: str = "#ffffff"
    background_color: str = "#000000"
    # Every song starts with a title slide: the title centred, the copyright
    # below it. show_title then has no effect (the title is on that slide).
    title_slide: bool = True
    show_title: bool = True
    show_copyright: bool = True
    # Text alignment of the slide (lyrics, preview, title, copyright).
    text_align: Literal["left", "center", "right"] = "center"
    # Below the slide, in grey, the first lines of the next slide where room is.
    show_next_preview: bool = True

    @model_validator(mode="before")
    @classmethod
    def _one_screen(cls, data):
        """Settings from before several screens: their PC and monitor are the one screen."""
        if isinstance(data, dict) and "targets" not in data:
            data = {**data, "targets": [{"ip": data.get("target_ip", DEFAULT_SONG_PC), "monitor": data.get("monitor", 2)}]}
        return data

    @model_validator(mode="after")
    def _screens(self):
        ips = [target.ip for target in self.targets]
        if len(set(ips)) != len(ips):
            raise ValueError("one screen per PC (a PC shows one song window)")
        self.monitor = self.targets[0].monitor
        return self

    def displays(self) -> List[SongTarget]:
        """Every monitor the lyrics go to, as (PC, monitor), in the order of
        the targets: what the song is laid out for (one layout each)."""
        return [SongTarget(ip=target.ip, monitor=monitor) for target in self.targets
                for monitor in target.all_monitors()]

    @field_validator("library_path")
    @classmethod
    def _library_path(cls, value: str) -> str:
        value = value.strip()
        if value and (not _WINDOWS_PATH_RE.match(value) or "\0" in value):
            raise ValueError("library_path must be an absolute Windows path")
        return value

    @field_validator("target_ip")
    @classmethod
    def _target_ip(cls, value: str) -> str:
        if not display_agent.allowed_target(value):
            raise ValueError("target_ip must be a LAN address of the display PC")
        return value

    @field_validator("font")
    @classmethod
    def _font(cls, value: str) -> str:
        value = value.strip()
        if not value or any(ord(c) < 32 for c in value):
            raise ValueError("invalid font name")
        return value

    @field_validator("text_color", "background_color")
    @classmethod
    def _color(cls, value: str) -> str:
        if not _COLOR_RE.match(value):
            raise ValueError("colors use #rrggbb")
        return value.lower()


# Laying out runs in threads of its own: the shared ones may all be waiting
# for a device that does not answer.
_LAYOUT_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="song-layout")


class SongService:
    """Settings, the parsed library and what is on screen right now."""

    def __init__(self, data_dir: Path) -> None:
        self._settings_path = data_dir / "song_display.json"
        self._library_path = data_dir / "song_library.json"
        self.lock = asyncio.Lock()
        self.settings = self._load_settings()
        library = read_json(self._library_path, dict, default={})
        self.songs: dict = library.get("songs", {}) if isinstance(library.get("songs"), dict) else {}
        self.loaded_at: Optional[float] = library.get("loaded_at")
        self.errors: list = library.get("errors", []) if isinstance(library.get("errors"), list) else []
        self.live = {"song_id": None, "slide": 0, "blank": False}
        # One sender per screen's PC (ScreenSender), and the step numbers:
        # live is set when a step is sent, confirmed once a screen took it:
        # (seq, live, {ip: request}) of the last step a screen showed (each
        # screen's own request: its layout and monitor).
        self.senders: dict = {}
        self.seq = 0
        self.live_seq = 0
        self.confirmed = (0, dict(self.live), {})
        # Song layouts (app/slide_layout.py), newest last: song_id -> plan.
        self.layouts: dict = {}
        self.layout_rev = 0
        # Font widths and window size per (ip, monitor, fullscreen, font) from the agents.
        self.metrics: dict = {}
        # Per agent: what it could not do ("metrics", or the /song level it
        # takes), its start time and song window size, and since when.
        self.agent_memory: dict = {}
        # Earlier slide lists per song: {song_id: {rev: shown}} (a page with
        # an older numbering still lands on the slide it meant).
        self.layout_history: dict = {}
        # One layout worked out at a time (no stacked threads), previews in turn.
        self.layout_lock = asyncio.Lock()
        self.preview_lock = asyncio.Lock()
        self.preview_latest: dict = {}
        # The live song measured or laid out again beside the steps (_prepare_live).
        self.relayout_task: Optional[asyncio.Task] = None

    def _load_settings(self) -> SongSettings:
        data = read_json(self._settings_path, dict, default={})
        if isinstance(data.get("targets"), list):
            cleaned = clean_targets(data["targets"])
            if len(cleaned) != len(data["targets"]):
                log.warning("%s: dropped %s invalid or duplicate song screen(s)",
                            self._settings_path, len(data["targets"]) - len(cleaned))
            data = {**data, "targets": cleaned} if cleaned else {k: v for k, v in data.items() if k != "targets"}
        try:
            return SongSettings(**data)
        except (ValidationError, ValueError, TypeError) as exc:
            log.warning("Ignoring invalid %s: %s", self._settings_path, exc)
            return SongSettings()

    def save_settings(self, settings: SongSettings) -> None:
        write_json_atomic(self._settings_path, settings.model_dump(), ensure_ascii=False, indent=2)
        self.settings = settings
        keep = {target.ip for target in settings.targets}
        for ip in [ip for ip in self.senders if ip not in keep]:
            self.senders.pop(ip).close()

    def sender(self, ip: str) -> "ScreenSender":
        if ip not in self.senders:
            self.senders[ip] = ScreenSender(ip, self.agent_memory)
        return self.senders[ip]

    def screens(self) -> list:
        """Per screen: ok (None while nothing was sent there yet) or the reason it failed."""
        screens = []
        for target in self.settings.targets:
            sender = self.senders.get(target.ip)
            entry = {"ip": target.ip, "monitor": target.monitor,
                     "ok": sender.up if sender is not None and sender.tried else None}
            if target.monitors:
                entry["monitors"] = list(target.monitors)
            if entry["ok"] is False:
                entry["reason"] = sender.reason
            if target.monitors and (_remembered(self.agent_memory, target.ip, "song_level") or 0) >= LEVEL_ONE_MONITOR:
                # An agent from before several song monitors: its first one only.
                entry["note"] = f"nur Monitor {target.monitor} (Anzeige-Dienst zu alt: UPDATE)"
            screens.append(entry)
        return screens

    def close(self) -> None:
        if self.relayout_task is not None:
            self.relayout_task.cancel()
        for sender in self.senders.values():
            sender.close()
        self.senders.clear()

    @staticmethod
    def parse_library(files: list) -> Tuple[dict, list]:
        """(songs, errors) of the agent's file list. Slow for a big library:
        runs in a worker thread, not in the event loop (the mixer link)."""
        songs, errors = {}, []
        for entry in files:
            name = entry.get("name") if isinstance(entry, dict) else None
            if isinstance(name, str) and name.lower().endswith(".pptx") and "pptx_parts" in entry:
                # PowerPoint songs: one slide of the presentation is one slide of the song.
                try:
                    songs[name] = parse_pptx(name, entry["pptx_parts"])
                except FoilError as exc:
                    errors.append({"file": name, "reason": str(exc)})
                continue
            xml = entry.get("xml") if isinstance(entry, dict) else None
            if not isinstance(name, str) or not isinstance(xml, str) or not name.lower().endswith(".foil"):
                continue
            try:
                songs[name] = parse_foil(xml.encode("utf-8"))
            except FoilError as exc:
                errors.append({"file": name, "reason": str(exc)})
        return songs, errors

    def set_library(self, songs: dict, errors: list) -> dict:
        self.songs, self.errors, self.loaded_at = songs, errors, time.time()
        write_json_atomic(self._library_path, {
            "loaded_at": self.loaded_at, "songs": songs, "errors": errors,
        }, ensure_ascii=False)
        return {"ok": True, "count": len(songs), "errors": errors}

    def add_song(self, name: str, song: dict) -> None:
        self.songs[name] = song
        write_json_atomic(self._library_path, {
            "loaded_at": self.loaded_at, "songs": self.songs, "errors": self.errors,
        }, ensure_ascii=False)

    def base_slides(self, song_id: str, song: Optional[dict] = None,
                    settings: Optional["SongSettings"] = None) -> list:
        """The song's slides with the title slide first when it is switched
        on: one per verse or refrain."""
        song = song if song is not None else self.songs[song_id]
        settings = settings or self.settings
        if settings.title_slide:
            title = {"key": TITLE_SLIDE_KEY, "text": song["title"], "title_slide": True}
            number = song_number_text(song)
            return [{**title, "subtitle": number} if number else title, *song["slides"]]
        return song["slides"]

    def slides(self, song_id: str) -> list:
        """The slides as shown, in order (with the song's current layout:
        the rows each one has). Slide numbers (show, live, next) count these.
        The page takes them from the song's "shown"."""
        plan = self.layouts.get(song_id)
        if plan is not None and plan["inputs"] == self._inputs_key(song_id, self.songs[song_id], self.settings):
            return plan["shown"]
        return self.base_slides(song_id)

    @staticmethod
    def _inputs_key(song_id: str, song: dict, settings: "SongSettings") -> str:
        return json.dumps([song_id, song.get("title"), song.get("copyright"), song_number_text(song),
                           [slide["text"] for slide in song.get("slides", [])],
                           settings.title_slide, settings.show_title, settings.show_copyright,
                           settings.show_next_preview, settings.font, settings.font_size, settings.fullscreen,
                           [[t.ip, t.monitor] for t in settings.displays()]], ensure_ascii=False)

    def layout_inputs(self, song: dict, settings: "SongSettings") -> list:
        """The slides to lay out (title/copyright rows on the first lyrics
        slide only without a title slide)."""
        inputs = []
        for index, slide in enumerate(self.base_slides("", song, settings)):
            if slide.get("title_slide"):
                inputs.append(layout_engine.SlideInput(song["title"], False, bool(settings.show_copyright and song["copyright"]),
                                                       title_slide=True, key=TITLE_SLIDE_KEY,
                                                       subtitle=slide.get("subtitle", "")))
                continue
            first = index == 0
            inputs.append(layout_engine.SlideInput(
                slide["text"], bool(settings.show_title and first and song["title"]),
                bool(settings.show_copyright and first and song["copyright"]), key=slide.get("key", "")))
        return inputs

    def _slide_parts(self, song_id: str, slide: int) -> Tuple[str, str, str]:
        """(text, title, copyright) of a slide as shown."""
        song, s = self.songs[song_id], self.settings
        shown = self.slides(song_id)[slide]
        if shown.get("title_slide"):
            return song["title"], "", song["copyright"] if s.show_copyright else ""
        if "title_row" in shown:   # laid out: the rows as laid out
            return (shown["text"], song["title"] if shown["title_row"] else "",
                    song["copyright"] if shown["copyright_row"] else "")
        # Title and copyright on the first lyrics slide only without a title slide.
        first = slide == 0
        return (shown["text"], song["title"] if s.show_title and first else "",
                song["copyright"] if s.show_copyright and first else "")

    def slide_payload(self, song_id: str, slide: int, screen: int = 0) -> dict:
        """The /song request of a slide for one screen (index into the
        settings' displays(): each monitor of each target): with "layout"
        (lines and size to draw) where that screen's display agent measured
        the font."""
        s = self.settings
        slides = self.slides(song_id)
        text, title, copyright = self._slide_parts(song_id, slide)
        base = self._screen()
        plan = self.layouts.get(song_id)
        extra = {}
        if plan is not None and plan["shown"] is slides and screen < len(plan["screens"]):
            layout = plan["screens"][screen]
            if layout["source"] == "agent":
                drawn = layout["slides"][slide]
                extra = {"layout": {"screen": [layout["width"], layout["height"]], "px": drawn["px"],
                                    "lines": drawn["lines"], "preview": drawn["preview"]}}
                if layout["style"] != layout_engine.STYLE_CENTRED:
                    # Where the text starts and the copyright's size and lines (an
                    # agent from before them centres every slide, with a fixed row).
                    extra["layout"]["top"] = drawn["top"]
                    if drawn.get("copy"):
                        extra["layout"]["copy"] = drawn["copy"]
        if slides[slide].get("title_slide"):
            # Sent as an ordinary slide (the title as its text, always
            # centred), so every display agent version can show it; the
            # song's number under it ("subtitle") only where the song has one
            # (an agent from before it is sent the slide without it).
            base["style"]["align"] = "center"
            number = slides[slide].get("subtitle")
            return {"action": "show", **base, "text": text, "title": title,
                    "copyright": copyright, "next": "", **({"subtitle": number} if number else {}), **extra}
        # After the last slide "next" goes dark, so there is nothing to preview.
        upcoming = slides[slide + 1]["text"] if s.show_next_preview and slide + 1 < len(slides) else ""
        return {"action": "show", **base, "text": text, "title": title,
                "copyright": copyright, "next": upcoming, **extra}

    def blank_payload(self) -> dict:
        return {"action": "blank", **self._screen(), "text": "", "title": "", "copyright": "", "next": ""}

    def _screen(self) -> dict:
        s = self.settings
        return {
            "monitor": s.targets[0].monitor, "fullscreen": s.fullscreen,   # monitor: per screen (_step)
            "style": {
                "font": s.font, "font_size": s.font_size,
                "text_color": s.text_color, "background_color": s.background_color,
                "align": s.text_align,
            },
        }


# How long an agent's refusal is remembered (an updated agent is asked again after that).
AGENT_MEMORY_SECONDS = 600
# A live display agent measures at once; one that does not answer is asked again after METRICS_RETRY_SECONDS.
METRICS_TIMEOUT = 1.5
# An agent that did not answer the metrics request is asked again after this.
METRICS_RETRY_SECONDS = 60
# Window size assumed where the agent cannot tell (full screen / framed window).
ESTIMATE_SCREEN = {True: (1920, 1080), False: (1280, 720)}
# Characters always measured with a new font (so most songs need no second request).
BASE_CHARS = ("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZäöüÄÖÜß0123456789"
              " .,;:!?'\"-–—()|/„“”‚‘’…&")
MAX_METRICS_CHARS = 4000


def song_payload_levels(payload: dict) -> list:
    """The /song request in the forms the display agent versions take,
    newest first: as it is; without "mirrors" (the further monitors: agents
    from before several song monitors show the first one only); also
    without "subtitle" (the song's number on the title slide: agents from
    before it show the title alone); also without "layout" (agents from
    before the service's layout: they fit the slide themselves); also
    without the next-slide preview and text alignment (the oldest). Forms
    that are the same (no mirrors, no number) are skipped when sending."""
    one_monitor = {k: v for k, v in payload.items() if k != "mirrors"}
    without_subtitle = {k: v for k, v in one_monitor.items() if k != "subtitle"}
    without_layout = {k: v for k, v in without_subtitle.items() if k != "layout"}
    oldest = {k: v for k, v in without_layout.items() if k != "next"}
    if isinstance(oldest.get("style"), dict):
        oldest["style"] = {k: v for k, v in oldest["style"].items() if k != "align"}
    return [payload, one_monitor, without_subtitle, without_layout, oldest]


def without_layouts(payload: dict) -> dict:
    """The request without any layout (also its further monitors'): the agent fits the slide itself."""
    plain = {k: v for k, v in payload.items() if k != "layout"}
    if isinstance(plain.get("mirrors"), list):
        plain["mirrors"] = [{k: v for k, v in mirror.items() if k != "layout"} for mirror in plain["mirrors"]]
    return plain


# The forms of song_payload_levels(): what an agent that refused the one before gets.
LEVEL_ONE_MONITOR = 1
LEVEL_WITHOUT_LAYOUT = 3
LEVEL_NAMES = {1: "on its first monitor only (no further song monitors)", 2: "without the song number",
               3: "without the layout", 4: "without preview/alignment"}


def _remembered(memory: dict, ip: str, what: str, seconds: float = AGENT_MEMORY_SECONDS):
    entry = memory.get((ip, what))
    if entry is None or time.monotonic() - entry[1] > seconds:
        return None
    return entry[0]


DEMOTIONS = ("song_level", "no_metrics", "metrics_failed")


def note_agent(memory: dict, ip: str, answer) -> None:
    """What a display agent's answer tells about it: its start time
    ("started_at": an updated or restarted agent forgets what the old one
    could not do, and its font widths are asked again) and the size of its
    song window ("window", per monitor: a changed resolution lays the song
    out again)."""
    if not isinstance(answer, dict):
        return
    now = time.monotonic()
    started = answer.get("started_at")
    if isinstance(started, (int, float)) and not isinstance(started, bool):
        before = memory.get((ip, "started_at"))
        demoted = any((ip, what) in memory for what in DEMOTIONS)
        if (before is not None and before[0] != started) or (before is None and demoted):
            for what in DEMOTIONS:
                memory.pop((ip, what), None)
            generation = memory.get((ip, "generation"), (0, now))[0] + 1
            memory[(ip, "generation")] = (generation, now)
            log.info("Display agent %s (re)started: asking it for everything it can do again", ip)
        memory[(ip, "started_at")] = (started, now)
    windows = answer.get("windows") if isinstance(answer.get("windows"), list) else []
    for window in [answer.get("window"), *windows[:MAX_SONG_MONITORS]]:   # the further monitors' too
        if (isinstance(window, list) and len(window) == 3
                and all(isinstance(v, int) and not isinstance(v, bool) for v in window)):
            monitor, width, height = window
            memory[(ip, "window", monitor)] = ((width, height), now)


def slide_style(answer: dict) -> int:
    """How the agent draws slides, from its /song/metrics answer
    ("slide_style"): agents from before it draw every slide centred with the
    old margins (STYLE_CENTRED)."""
    style = answer.get("slide_style")
    return style if type(style) is int and style in layout_engine.STYLES else layout_engine.STYLE_CENTRED


def _valid_metrics(answer, asked: str) -> bool:
    widths = answer.get("widths") if isinstance(answer, dict) else None
    return (
        isinstance(widths, list) and len(widths) == len(asked)
        and all(isinstance(w, (int, float)) and not isinstance(w, bool) and 0 <= w <= 1000 for w in widths)
        and all(isinstance(answer.get(k), int) and not isinstance(answer.get(k), bool) and 100 <= answer[k] <= 20000
                for k in ("width", "height"))
    )


# Fonts whose widths are kept per screen (the settings preview measures every
# font name typed into the form, "V", "Ve", ...); the least recently used go,
# never the saved font.
METRICS_FONTS = 4


def _keep_metrics(service: "SongService", key: tuple, entry: dict) -> None:
    """Keep a screen's font widths ``key`` = (ip, monitor, fullscreen, font)
    as the most recently used, and forget that screen's oldest other fonts."""
    service.metrics.pop(key, None)
    service.metrics[key] = entry
    others = [k for k in service.metrics if k[:3] == key[:3] and k[3] != service.settings.font]
    for old in others[:max(0, len(others) - (METRICS_FONTS - 1))]:
        del service.metrics[old]


def _known_screen(service: "SongService", target: "SongTarget", settings: "SongSettings", chars: set) -> tuple:
    """(metrics entry or None, the characters to ask the display agent for):
    what is known of a screen without asking anybody."""
    memory = service.agent_memory
    key = (target.ip, target.monitor, settings.fullscreen, settings.font)
    entry = service.metrics.get(key)
    if entry is not None:
        _keep_metrics(service, key, entry)   # used: the newest
    generation = memory.get((target.ip, "generation"), (0, 0))[0]
    if entry is not None and entry.get("generation", 0) != generation:
        entry = None   # an updated or restarted agent: measure again
    if entry is not None:
        window = memory.get((target.ip, "window", target.monitor))
        if window is not None and window[1] > entry.get("at", 0) and window[0] != (entry["width"], entry["height"]):
            # The agent's window has another size now (resolution changed).
            log.info("Song window on %s monitor %s is now %sx%s", target.ip, target.monitor, *window[0])
            entry = {**entry, "width": window[0][0], "height": window[0][1], "at": window[1]}
            _keep_metrics(service, key, entry)
    missing = (chars - entry["metrics"].widths.keys()) if entry else (chars | set(BASE_CHARS))
    sender = service.senders.get(target.ip)
    # Never wait for a screen that is down (the step does not either).
    if ((sender is not None and not sender.up)
            or _remembered(memory, target.ip, "no_metrics")
            or _remembered(memory, target.ip, "metrics_failed", METRICS_RETRY_SECONDS)):
        missing = set()
    return entry, missing


def _screen_of(entry: Optional[dict], settings: "SongSettings") -> tuple:
    """(Screen, source) from a metrics entry, or the estimate without one."""
    if entry:
        return layout_engine.Screen(entry["metrics"], entry["width"], entry["height"], entry["style"]), "agent"
    # An agent that fits the slides itself: a current one draws them like STYLE_TOP.
    width, height = ESTIMATE_SCREEN[settings.fullscreen]
    return layout_engine.Screen(layout_engine.estimate_metrics(), width, height), "estimate"


async def _screen_for(request: Request, target: "SongTarget", settings: "SongSettings", chars: set):
    """(Screen, source) of one target: the font widths and window size its
    display agent measured ("agent"), asked for the characters still
    missing; else an estimate ("estimate": an agent from before /song/metrics
    or one that does not answer)."""
    service: SongService = request.app.state.songs
    memory = service.agent_memory
    key = (target.ip, target.monitor, settings.fullscreen, settings.font)
    entry, missing = _known_screen(service, target, settings, chars)
    if missing:
        asked = "".join(sorted(missing))[:MAX_METRICS_CHARS]
        payload = {"font": settings.font, "monitor": target.monitor, "fullscreen": settings.fullscreen, "chars": asked}
        try:
            answer = await display_agent.call(request.app.state.cfg.desktop_display, target.ip, "/song/metrics",
                                              payload, METRICS_TIMEOUT)
        except AgentError as exc:
            if exc.agent_status in (400, 404):
                log.info("Display agent %s cannot measure fonts (old version); estimating the song layout", target.ip)
                service.agent_memory[(target.ip, "no_metrics")] = (True, time.monotonic())
            else:
                log.warning("Display agent %s did not measure the font: %s", target.ip, exc)
                service.agent_memory[(target.ip, "metrics_failed")] = (True, time.monotonic())
        except Exception:  # noqa: BLE001 - a song is shown with an estimated layout rather than not at all
            log.exception("Font widths from display agent %s failed", target.ip)
            service.agent_memory[(target.ip, "metrics_failed")] = (True, time.monotonic())
        else:
            if _valid_metrics(answer, asked):
                note_agent(memory, target.ip, answer)
                generation = memory.get((target.ip, "generation"), (0, 0))[0]
                widths = {**(entry["metrics"].widths if entry else {}), **dict(zip(asked, answer["widths"]))}
                default = sum(widths.values()) / len(widths) if widths else 60.0
                entry = {"metrics": layout_engine.Metrics(widths, default), "width": answer["width"],
                         "height": answer["height"], "generation": generation, "at": time.monotonic(),
                         "style": slide_style(answer)}
                _keep_metrics(service, key, entry)
            else:
                log.warning("Display agent %s sent invalid font widths", target.ip)
                service.agent_memory[(target.ip, "metrics_failed")] = (True, time.monotonic())
    return _screen_of(entry, settings)


def _metrics_key(found: list) -> list:
    return [(source, screen.width, screen.height, len(screen.metrics.widths), screen.style)
            for screen, source in found]


def _layout_chars(inputs: list) -> set:
    return set("".join(slide.text for slide in inputs)) | {" "}


def current_layout(service: "SongService", song_id: str) -> Optional[dict]:
    """The song's layout if it is still right: nothing to measure, nothing
    to lay out again. None: ensure_layout() has work to do. Asks nobody."""
    plan = service.layouts.get(song_id)
    song, settings = service.songs[song_id], service.settings
    if plan is None or plan["inputs"] != SongService._inputs_key(song_id, song, settings):
        return None
    chars = _layout_chars(service.layout_inputs(song, settings))
    known = [_known_screen(service, target, settings, chars) for target in settings.displays()]
    if any(missing for _entry, missing in known):
        return None
    if plan["metrics"] != _metrics_key([_screen_of(entry, settings) for entry, _missing in known]):
        return None
    return plan


async def plan_layout(request: Request, song_id: str, song: dict, settings: "SongSettings",
                      known: Optional[dict] = None) -> dict:
    """The song laid out for all screens of the settings (not stored);
    ``known`` (an earlier layout) is returned as it is if nothing changed."""
    service: SongService = request.app.state.songs
    inputs = service.layout_inputs(song, settings)
    chars = _layout_chars(inputs)
    found = await asyncio.gather(*(_screen_for(request, t, settings, chars) for t in settings.displays()))
    inputs_key = SongService._inputs_key(song_id, song, settings)
    metrics_key = _metrics_key(found)
    if known is not None and known["inputs"] == inputs_key and known["metrics"] == metrics_key:
        return known
    screens = [screen for screen, _source in found]
    layouts = await asyncio.get_running_loop().run_in_executor(
        _LAYOUT_POOL, layout_engine.plan_song, screens, inputs, settings.font_size,
        settings.show_next_preview, song["copyright"])
    # One slide per verse: the song's slides, with the rows each one has.
    entries = [{**origin, "title_row": slide.title, "copyright_row": slide.copyright}
               for origin, slide in zip(service.base_slides(song_id, song, settings), inputs)]
    return {
        "inputs": inputs_key,
        "metrics": metrics_key,
        "shown": entries,
        "screens": [{"width": l.width, "height": l.height, "px": l.px, "slides": l.slides, "source": source,
                     "style": l.style} for l, (_screen, source) in zip(layouts, found)],
    }


# Layouts kept (songs stepped through recently), and older slide lists per song.
MAX_LAYOUTS = 16
MAX_HISTORY = 4


def _has_title_slide(slides: list) -> bool:
    return bool(slides) and bool(slides[0].get("title_slide"))


def remap_slide(old: list, new: list, index: int) -> int:
    """The slide of ``new`` that shows what slide ``index`` of ``old``
    showed: the same verse (the title slide switched on or off moves every
    verse by one), the title slide stays the title slide (or the first
    verse when there is none any more)."""
    if not new:
        return 0
    if _has_title_slide(old) and index == 0:
        return 0
    verse = index - (1 if _has_title_slide(old) else 0)
    return max(0, min(len(new) - 1, verse + (1 if _has_title_slide(new) else 0)))


def _apply_layout(service: "SongService", song_id: str, plan: dict) -> dict:
    """Keep a new layout of a song (the caller holds ``service.lock``): the
    live slide (and the last one a screen showed) moved to where the same
    verse is now, the old numbering kept for pages that still use it."""
    old = service.layouts.get(song_id)
    if old is not None and old["inputs"] == plan["inputs"] and old["metrics"] == plan["metrics"]:
        return old   # laid out meanwhile by another call
    old_shown = old["shown"] if old is not None else service.base_slides(song_id)
    service.layout_rev += 1
    plan["rev"] = service.layout_rev
    history = service.layout_history.setdefault(song_id, {})
    if old is not None:
        history[old["rev"]] = old["shown"]
        while len(history) > MAX_HISTORY:
            history.pop(next(iter(history)))
    service.layouts.pop(song_id, None)
    service.layouts[song_id] = plan
    while len(service.layouts) > MAX_LAYOUTS:
        dropped = next(iter(service.layouts))
        service.layouts.pop(dropped)
        service.layout_history.pop(dropped, None)
    if service.live["song_id"] == song_id:
        moved = remap_slide(old_shown, plan["shown"], service.live["slide"])
        if moved != service.live["slide"]:
            log.info("SONG %r: the live slide %s is slide %s in the new layout", song_id,
                     service.live["slide"] + 1, moved + 1)
        service.live = {**service.live, "slide": moved}
    seq, confirmed_live, bodies = service.confirmed
    if confirmed_live.get("song_id") == song_id:
        service.confirmed = (seq, {**confirmed_live, "slide": remap_slide(old_shown, plan["shown"],
                                                                          confirmed_live["slide"])}, bodies)
    log.info("SONG layout %r: %s slides, size %s", song_id, len(plan["shown"]),
             ", ".join(f"{l['px']:.0f}px@{l['height']}" if l["px"] else "-" for l in plan["screens"]))
    for screen in plan["screens"]:
        long = [plan["shown"][i].get("key", str(i)) for i, slide in enumerate(screen["slides"]) if slide["overflow"]]
        if long:
            log.warning("SONG %r: %s too long for one slide even at the smallest size on %sx%s: cut at the bottom",
                        song_id, ", ".join(long), screen["width"], screen["height"])
    return plan


async def ensure_layout(request: Request, song_id: str, locked: bool = False) -> dict:
    """The song's layout with the current settings and font widths, worked
    out again only when one of them changed (one at a time, in a worker
    thread, without the song lock: stepping never waits for a long song).
    locked: the caller holds ``service.lock`` (then it is kept under it)."""
    service: SongService = request.app.state.songs
    ready = current_layout(service, song_id)
    if ready is not None:
        return ready   # also while another song is being laid out or measured
    async with service.layout_lock:
        song, settings = service.songs[song_id], service.settings
        old = service.layouts.get(song_id)
        plan = await plan_layout(request, song_id, song, settings, old)
    if plan is old:
        return old
    if song_id not in service.songs or service.songs[song_id] is not song or service.settings is not settings:
        return plan   # changed meanwhile: the next call lays it out again
    if locked:
        return _apply_layout(service, song_id, plan)
    async with service.lock:
        return _apply_layout(service, song_id, plan)


async def relayout_live(request: Request) -> None:
    """Lay the live song out again (after settings, library or screens
    changed): its size and lines change, the title slide may come or go;
    the live slide follows its verse."""
    service: SongService = request.app.state.songs
    song_id = service.live["song_id"]
    if song_id in service.songs:
        await ensure_layout(request, song_id)


async def _call_agent(request: Request, path: str, payload: dict, timeout: float = 3) -> Tuple[dict, int]:
    """(result, status) of a call to the display agent of the PC with the library."""
    return await _agent_call(request.app.state.cfg.desktop_display, request.app.state.songs.settings.target_ip,
                             path, payload, timeout)


async def _agent_call(cfg, target: str, path: str, payload: dict, timeout: float,
                      memory: Optional[dict] = None) -> Tuple[dict, int]:
    """(result, status) of a call to the display agent at ``target``.
    memory: SongService.agent_memory, where a refused /song form is kept."""
    memory = memory if memory is not None else {}
    try:
        if path != "/song":
            return await display_agent.call(cfg, target, path, payload, timeout), 200
        # Older display agents refuse newer parts with 400: the next older
        # form, remembered, so the next slides go there in one request.
        levels = song_payload_levels(payload)
        level = _remembered(memory, target, "song_level") or 0
        body = levels[level]
        while True:
            try:
                answer = await display_agent.call(cfg, target, path, body, timeout)
                note_agent(memory, target, answer)
                return answer, 200
            except AgentError as exc:
                plain = without_layouts(body)
                if exc.agent_status == 422 and plain == body and "mirrors" in body:
                    # Still refused without layouts: a value of the further
                    # monitors (a monitor it does not take?). This slide on
                    # the first monitor only; not an old agent (that answers
                    # 400), so nothing is remembered.
                    log.warning("Display agent %s refused the further song monitors (%s); this slide on "
                                "monitor %s only", target, (exc.body or {}).get("reason") or exc.reason,
                                body.get("monitor"))
                    body = {k: v for k, v in body.items() if k != "mirrors"}
                    continue
                if exc.agent_status == 422 and plain != body:
                    # A current agent refuses a value (a layout it cannot
                    # draw?): this slide once more without the layout (the
                    # agent fits it itself, on every monitor) rather than a
                    # dark screen sent again and again. Not remembered: the
                    # next slide has its own layout.
                    log.warning("Display agent %s refused the song request (%s); sending this slide without "
                                "the layout", target, (exc.body or {}).get("reason") or exc.reason)
                    body = plain
                    continue
                # 400: a field this agent does not know (an older version).
                following = next((n for n in range(level + 1, len(levels)) if levels[n] != body), None)
                if exc.agent_status != 400 or following is None:
                    raise
                level = following
                body = levels[level]
                memory[(target, "song_level")] = (level, time.monotonic())
                log.warning("Display agent %s refused the song request (old version?); sending it %s", target,
                            LEVEL_NAMES[level])
    except AgentError as exc:
        if exc.agent_status == 409 and path == "/songs/save":
            return {"ok": False, "reason": "a song file with this name already exists in the library"}, 409
        if exc.agent_status == 404 and path in ("/songs/library", "/songs/save"):
            return {"ok": False, "reason": "song library folder not found on the display PC"}, 502
        if exc.agent_status is not None:
            return {"ok": False, "reason": "display agent rejected the request (update the display service?)"}, 502
        return exc.answer(), exc.status


SONG_SCREEN_TIMEOUT = 1.0   # a live display agent answers at once (202)
SONG_SCREEN_RETRY = 5.0     # a screen that is down gets the newest slide again this often
UNREACHABLE = "display agent unavailable"
# Once a screen has the slide, the others get this long to say so too; a
# slower one goes on in the background (GET /songs/live says how it went).
SONG_SCREENS_GRACE = 0.05


class ScreenSender:
    """Sends /song requests to one PC's display agent, one at a time and in
    order: a screen that keeps up gets every step. One that is slower than
    the presses goes straight to the newest request (never through the old
    slides one by one); the steps it skipped are answered with that one's
    result. While the PC does not answer it is "down": steps do not wait for it, only the newest request
    is kept for it (it shows the current slide when it is back, without
    replaying the ones it missed), and that is tried again every
    SONG_SCREEN_RETRY seconds until it answers. The requests are passed
    through as they are (the payload is the caller's business)."""

    MAX_QUEUE = 8

    def __init__(self, ip: str, memory: Optional[dict] = None) -> None:
        self.ip = ip
        self.memory = memory if memory is not None else {}   # SongService.agent_memory
        self.up = True          # until a request fails
        self.tried = False
        self.reason: Optional[str] = None
        self.latest = None      # (cfg, payload): what the screen should show now
        self.queue = collections.deque()   # (seq, cfg, payload): not sent yet
        self.done_seq = 0
        self.waiters: list = []  # (seq, future): steps waiting for this screen
        self.task: Optional[asyncio.Task] = None
        self.wake: Optional[asyncio.Event] = None

    def submit(self, seq: int, cfg, payload: dict) -> asyncio.Future:
        """Queue a request; the future gets (ok, result, status) once it or
        a newer one was sent."""
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        self.waiters.append((seq, future))
        if not self.up:
            self.queue.clear()   # down: only the newest counts
        self.queue.append((seq, cfg, payload))
        while len(self.queue) > self.MAX_QUEUE:
            self.queue.popleft()
        self.latest = (cfg, payload)
        if self.wake is None:
            self.wake = asyncio.Event()
        self.wake.set()
        if self.task is None or self.task.done():
            self.task = loop.create_task(self._run(), name=f"song screen {self.ip}")
        return future

    def reset(self, cfg, payload: Optional[dict]) -> None:
        """Forget the steps not sent yet; the screen is to show ``payload``
        (what the screens last showed), also after a send still on its way."""
        self.queue.clear()
        self.latest = (cfg, payload) if payload is not None else None
        if payload is None:
            return
        self.queue.append((self.done_seq, cfg, payload))
        if self.wake is not None:
            self.wake.set()
        if self.task is None or self.task.done():
            self.task = asyncio.get_running_loop().create_task(self._run(), name=f"song screen {self.ip}")

    def close(self) -> None:
        if self.task is not None:
            self.task.cancel()
        for _, future in self.waiters:
            if not future.done():
                future.cancel()
        self.waiters = []

    async def _run(self) -> None:
        while True:
            self.wake.clear()
            if not self.queue:
                if self.up or self.latest is None:
                    return
                try:
                    await asyncio.wait_for(self.wake.wait(), SONG_SCREEN_RETRY)
                except asyncio.TimeoutError:
                    if not self.queue:
                        self.queue.append((self.done_seq, *self.latest))
                continue
            # Behind: only the newest. The waiters of the ones left out have a
            # lower seq, so they get its result below.
            seq, cfg, payload = self.queue.pop()
            self.queue.clear()
            result, status = await _agent_call(cfg, self.ip, "/song", payload, SONG_SCREEN_TIMEOUT, self.memory)
            ok = status == 200 and result.get("ok") is not False
            if not ok and (self.up or not self.tried):
                log.warning("SONG screen %s down: %s", self.ip, result.get("reason"))
            elif ok and not self.up:
                log.info("SONG screen %s back", self.ip)
            self.tried = True
            self.up = ok
            self.reason = None if ok else (result.get("reason") or f"HTTP {status}")
            self.done_seq = max(self.done_seq, seq)
            waiting = []
            for waiting_seq, future in self.waiters:
                if waiting_seq > seq:
                    waiting.append((waiting_seq, future))
                elif not future.done():
                    future.set_result((ok, result, status))
            self.waiters = waiting


def _for_screen(payload: dict, target: SongTarget) -> dict:
    """The request for one screen with its own monitor (the payload is that
    screen's: with its layout)."""
    return payload if payload["action"] == "hide" else {**payload, "monitor": target.monitor}


def screen_bodies(settings: "SongSettings", payload) -> dict:
    """Each PC's /song request: its first monitor's (its layout, its
    monitor) and, with several monitors, "mirrors": the same slide on each
    further monitor, with that monitor's own layout. payload: one request
    for every monitor, or a function (index into settings.displays() ->
    that monitor's request)."""
    bodies, index = {}, 0
    for target in settings.targets:
        monitors = target.all_monitors()
        own = [payload(index + n) if callable(payload) else payload for n in range(len(monitors))]
        index += len(monitors)
        body = _for_screen(own[0], SongTarget(ip=target.ip, monitor=monitors[0]))
        if len(monitors) > 1 and body["action"] != "hide":
            body["mirrors"] = [{"monitor": monitor, **({"layout": request["layout"]} if "layout" in request else {})}
                               for monitor, request in zip(monitors[1:], own[1:])]
        bodies[target.ip] = body
    return bodies


def _any_taken(futures: list) -> bool:
    return any(future.done() and not future.cancelled() and future.result()[0] for future in futures)


async def _first_taken(futures: list) -> None:
    """Wait until one of the screens took the request and the others had
    SONG_SCREENS_GRACE more, or until all are done or SONG_SCREEN_TIMEOUT is over."""
    end = time.monotonic() + SONG_SCREEN_TIMEOUT + 0.2
    pending = set(futures)
    while pending and not _any_taken(futures):
        _done, pending = await asyncio.wait(pending, timeout=max(0.0, end - time.monotonic()),
                                            return_when=asyncio.FIRST_COMPLETED)
        if time.monotonic() >= end:
            return
    if pending:
        await asyncio.wait(pending, timeout=min(SONG_SCREENS_GRACE, max(0.0, end - time.monotonic())))


async def _step(request: Request, plan):
    """One show/blank/hide on every screen. ``plan(service)`` runs under the
    lock (a coroutine: awaited) and returns (payload, new live state, log
    text), or an answer; the payload is one request for all screens or a
    function (screen index -> request), as each screen gets its own layout. The
    lock is held only to decide and queue (the next press steps on from the
    new state); then the step waits until a screen has taken it, the others
    only SONG_SCREENS_GRACE longer: a slow screen holds up neither the
    answer nor the other screens (the answer names it under "pending"). While
    none has, it waits at most SONG_SCREEN_TIMEOUT, never for one that is
    down. If no screen took it, the live state AND every screen's queue go back to the last step a screen
    took: the page and the screens (also the ones that come back later)
    always agree, and the presses that reached no screen are dropped."""
    service: SongService = request.app.state.songs
    cfg = request.app.state.cfg.desktop_display
    began = time.monotonic()
    async with service.lock:
        planned = plan(service)
        if asyncio.iscoroutine(planned):
            planned = await planned
        if not isinstance(planned, tuple):
            return planned
        payload, live, note = planned
        service.seq += 1
        seq = service.seq
        targets = list(service.settings.targets)
        senders = {target.ip: service.sender(target.ip) for target in targets}
        up = [target.ip for target in targets if senders[target.ip].up]
        # Each screen's own request (its layout, its monitor, its further monitors).
        bodies = screen_bodies(service.settings, payload)
        futures = {target.ip: senders[target.ip].submit(seq, cfg, bodies[target.ip]) for target in targets}
        service.live, service.live_seq = live, seq
    queued = time.monotonic()
    waited = [futures[ip] for ip in (up or futures)]
    await _first_taken(waited)
    screens, failure = [], None
    for target in targets:
        future = futures[target.ip]
        if future.done() and not future.cancelled():
            ok, result, status = future.result()
        elif target.ip in up and _any_taken(waited):   # still on its way there; it says later how it went
            ok, result, status = None, {}, 202
        else:   # down (not waited for) or still busy
            ok, result, status = False, {"ok": False, "reason": senders[target.ip].reason or UNREACHABLE}, 502
        entry = {"ip": target.ip, "monitor": target.monitor, "ok": ok}
        if target.monitors:
            entry["monitors"] = list(target.monitors)
        if ok is False:
            entry["reason"] = result.get("reason") or f"HTTP {status}"
            failure = failure or (result, status)
        screens.append(entry)
    reached = any(entry["ok"] for entry in screens)
    async with service.lock:
        if reached and seq > service.confirmed[0]:
            service.confirmed = (seq, dict(live), bodies)
        elif not reached and service.live_seq == seq:
            _, confirmed_live, confirmed_bodies = service.confirmed
            service.live = dict(confirmed_live)
            for target in service.settings.targets:
                # A screen added since then has no request of its own: it shows nothing new.
                service.sender(target.ip).reset(cfg, confirmed_bodies.get(target.ip))
    if not reached:
        result, status = failure
        return reply({**result, "screens": screens}, status)
    # Where a slow step lost its time: before it was sent, or at the screens.
    log.info("%s (sent after %.0f ms, answered after %.0f ms)", note, (queued - began) * 1000,
             (time.monotonic() - began) * 1000)
    failed = [entry for entry in screens if entry["ok"] is False]
    pending = [entry["ip"] for entry in screens if entry["ok"] is None]
    return {"ok": True, **_live_view(service), **({"failed": failed} if failed else {}),
            **({"pending": pending} if pending else {})}


def _song_view(song_id: str, song: dict, plan: Optional[dict], slides: list) -> dict:
    """A song for the page: with "shown" (the slides as shown: the title
    slide, one per verse) and "layout" (how the first screen draws them), if laid out."""
    view = {"id": song_id, **song, "shown": [_shown_entry(slide) for slide in slides]}
    if plan is not None and plan["shown"] is slides and plan["screens"]:
        first = plan["screens"][0]
        view["layout"] = {k: first[k] for k in ("width", "height", "px", "slides", "source")}
        # The margins that screen's agent draws with (renderSlide()).
        view["layout"]["pad"] = list(layout_engine.STYLES[first["style"]][:2])
        view["layout_rev"] = plan["rev"]
    return view


def _shown_entry(slide: dict) -> dict:
    keep = ("key", "text", "title_slide", "subtitle", "title_row", "copyright_row")
    return {k: slide[k] for k in keep if k in slide}


def _live_view(service: SongService) -> dict:
    live = dict(service.live)
    song_id = live["song_id"]
    if song_id in service.songs:
        slides = service.slides(song_id)
        live["song"] = _song_view(song_id, service.songs[song_id], service.layouts.get(song_id), slides)
        live["layout_rev"] = live["song"].get("layout_rev", 0)
        # Slides as shown (title slide first when it is on, then one per verse).
        live["slide_count"] = len(slides)
    else:
        live["song"], live["layout_rev"], live["slide_count"] = None, 0, 0
    live["screens"] = service.screens()
    return live


async def show_slide(request: Request, song_id: str, slide: int, rev: Optional[int] = None):
    """Show one slide of a song (also used by program rows). Unblanks.
    rev: the layout the slide number counts in (the page's), if known."""
    service: SongService = request.app.state.songs
    if song_id in service.songs:
        await ensure_layout(request, song_id)   # outside the lock: the step only takes it then
    return await _step(request, lambda service: _plan_show(request, service, song_id, slide, rev))


async def _plan_show(request: Request, service: SongService, song_id: str, slide: int, rev: Optional[int] = None,
                     step: bool = False):
    """step: one step in the live song, which never waits for an agent to
    measure its font (_prepare_live has asked)."""
    song = service.songs.get(song_id)
    if song is None:
        reason = "song library not loaded" if not service.songs else "unknown song"
        return JSONResponse({"ok": False, "reason": reason, "song_id": song_id}, 409 if not service.songs else 404)
    plan = _step_layout(service, song_id) if step else None
    if plan is None:
        plan = await ensure_layout(request, song_id, locked=True)   # the slide numbers as they are now
    if rev is not None and rev != plan.get("rev"):
        # The page counted in an older layout (title slide switched): the same verse now.
        older = service.layout_history.get(song_id, {}).get(rev)
        if older is None:
            return JSONResponse({"ok": False, "reason": "the song's slides changed; reload", "song_id": song_id,
                                 **_live_view(service)}, 409)
        slide = remap_slide(older, plan["shown"], slide)
    count = len(service.slides(song_id))
    if not 0 <= slide < count:
        return JSONResponse({"ok": False, "reason": "no such slide", "song_id": song_id}, 400)
    return (lambda screen: service.slide_payload(song_id, slide, screen),
            {"song_id": song_id, "slide": slide, "blank": False}, f"SONG show {song_id!r} slide {slide + 1}/{count}")


def _plan_blank(service: SongService):
    return service.blank_payload(), {**service.live, "blank": True}, "SONG blank"


@router.get("/songs/settings")
async def get_song_settings(request: Request):
    return request.app.state.songs.settings.model_dump()


@router.put("/songs/settings")
@router.post("/songs/settings")
async def set_song_settings(request: Request, body: dict = Body(...)):
    service: SongService = request.app.state.songs
    merged = {**service.settings.model_dump(), **body}
    if "targets" not in body and "monitor" in body:
        # An older page knows one screen (its PC and monitor): that is the
        # first one; the others stay.
        first = {"ip": body.get("target_ip", service.settings.targets[0].ip), "monitor": body["monitor"]}
        merged["targets"] = [first, *[t.model_dump() for t in service.settings.targets[1:]]]
    try:
        settings = SongSettings(**merged)
    except (ValidationError, TypeError) as exc:
        first = exc.errors()[0] if isinstance(exc, ValidationError) and exc.errors() else {}
        reason = f"{'.'.join(str(p) for p in first.get('loc', ()))}: {first.get('msg', 'invalid settings')}".strip(": ")
        return JSONResponse({"ok": False, "reason": reason}, 400)
    async with service.lock:
        before = service.settings
        service.save_settings(settings)
    # The live song's layout may change now (size, title slide): the live
    # slide follows its verse, and the screens show it with the new settings.
    await relayout_live(request)
    if settings != before:
        await resend_live(request)
    answer = {"ok": True, "settings": settings.model_dump()}
    warnings = []
    for target in settings.targets:
        if target.monitors:
            # Several monitors need an agent that knows them; an older one shows the first.
            reason = await agent_features.missing_reason(request, target.ip, SONG_MONITORS_FEATURE)
            if reason:
                warnings.append(f"{reason} Bis dahin nur Monitor {target.monitor}.")
    if warnings:
        answer["warnings"] = warnings
    return answer


async def resend_live(request: Request) -> None:
    """Show the live slide again where it looks different now (other
    settings: size, layout, colours, screens), so the screens do not wait
    for the next press. Nothing while no slide is shown (hidden, blank) or
    when every screen already has exactly this request."""
    def plan(service: SongService):
        live = service.live
        if (live["song_id"] not in service.songs or live["blank"]
                or not 0 <= live["slide"] < len(service.slides(live["song_id"]))):
            return None
        _, confirmed_live, bodies = service.confirmed
        fresh = screen_bodies(service.settings,
                              lambda index: service.slide_payload(live["song_id"], live["slide"], index))
        if confirmed_live == live and fresh == bodies:
            return None
        return _plan_show(request, service, live["song_id"], live["slide"])

    result = await _step(request, plan)
    if isinstance(result, JSONResponse) or (isinstance(result, dict) and result.get("ok") is False):
        log.warning("SONG: the live slide did not reach the screens with the new settings")


@router.post("/songs/library/reload")
async def reload_song_library(request: Request):
    service: SongService = request.app.state.songs
    if not service.settings.library_path:
        return JSONResponse({"ok": False, "reason": "no song library folder configured"}, 400)
    result, status = await _call_agent(
        request, "/songs/library", {"path": service.settings.library_path}, timeout=30)
    if status != 200 or result.get("ok") is False or not isinstance(result.get("files"), list):
        return reply(result if result.get("ok") is False else {"ok": False, "reason": "invalid library answer"}, status)
    songs, errors = await asyncio.to_thread(SongService.parse_library, result["files"])
    async with service.lock:
        summary = service.set_library(songs, errors)
    await relayout_live(request)
    log.info("Song library loaded: %s songs, %s unreadable", summary["count"], len(summary["errors"]))
    return {**summary, "truncated": bool(result.get("truncated"))}


@router.get("/songs")
async def list_songs(request: Request):
    service: SongService = request.app.state.songs
    songs = [
        {"id": song_id, "title": song["title"], "books": song["books"], "slide_count": len(song["slides"])}
        for song_id, song in service.songs.items()
    ]
    songs.sort(key=lambda s: s["title"].casefold())
    return {"loaded_at": service.loaded_at, "errors": service.errors, "songs": songs}


@router.get("/songs/live")
async def song_live(request: Request, have: Optional[str] = None, rev: Optional[int] = None):
    """What the screen shows. With ?have=<song_id>&rev=<layout_rev> (the
    page already has that song in that layout) the song itself is left out
    while it is still the live one: the page polls this every 1.5 s.
    "remote_connected": a phone remote polls (the Handy key's green dot)."""
    view = _live_view(request.app.state.songs)
    if (have is not None and view["song_id"] == have and view["song"] is not None
            and (rev is None or rev == view["layout_rev"])):
        view["song"] = None
        view["song_unchanged"] = True
    remote = getattr(request.app.state, "song_remote", None)   # the phone remote (app/song_remote.py)
    view["remote_connected"] = bool(remote is not None and remote.status()["connected"])
    return view


@router.post("/songs/show")
async def song_show(request: Request, body: dict = Body(...)):
    song_id, slide, rev = body.get("song_id"), body.get("slide", 0), body.get("rev")
    if not isinstance(song_id, str) or not isinstance(slide, int) or isinstance(slide, bool):
        return JSONResponse({"ok": False, "reason": "song_id and slide required"}, 400)
    if rev is not None and (not isinstance(rev, int) or isinstance(rev, bool)):
        return JSONResponse({"ok": False, "reason": "rev must be the layout_rev the slide number counts in"}, 400)
    return await show_slide(request, song_id, slide, rev)


# Next/back read the current slide under the lock: two quick presses step
# two slides instead of both showing the same one.

# A step waits this long for the live song's new layout (a live display agent
# measures within milliseconds); the slide is not held up longer than that.
STEP_LAYOUT_WAIT = 0.05


async def _prepare_live(request: Request) -> None:
    """Lay the live song out before a step takes the lock. Where its layout
    is no longer right (an agent was restarted, a window has another size),
    a step does not wait for an agent that is slow to measure: it goes on
    with the layout there is, and the slide is sent again once the new one
    is ready."""
    service: SongService = request.app.state.songs
    song_id = service.live["song_id"]
    if song_id not in service.songs or current_layout(service, song_id) is not None:
        return
    if _step_layout(service, song_id) is None:
        await relayout_live(request)   # no layout for these slides yet
        return
    if service.relayout_task is None or service.relayout_task.done():
        service.relayout_task = asyncio.get_running_loop().create_task(_relayout_beside(request))
    await asyncio.wait([service.relayout_task], timeout=STEP_LAYOUT_WAIT)


async def _relayout_beside(request: Request) -> None:
    started = time.monotonic()
    try:
        await relayout_live(request)
        if time.monotonic() - started > STEP_LAYOUT_WAIT:   # a step went out with the old one
            await resend_live(request)
    except Exception:  # noqa: BLE001 - the steps go on with the layout there is
        log.exception("SONG: the live song could not be laid out again")


def _step_layout(service: SongService, song_id: str) -> Optional[dict]:
    """The song's layout for a step: the slides are the right ones, even if
    a screen is to be measured again."""
    plan = service.layouts.get(song_id)
    if plan is None or plan["inputs"] != SongService._inputs_key(song_id, service.songs[song_id], service.settings):
        return None
    return plan


def _plan_next(request: Request, service: SongService):
    """One step on in the live song: the next slide (the same one again if
    it was blanked), black after the last one, nothing once it is black
    after the end. /songs/next and the program's Weiter (song_weiter) both
    step through this."""
    live = service.live
    if live["song_id"] not in service.songs:
        return JSONResponse({"ok": False, "reason": "no song selected"}, 409)
    last = len(service.slides(live["song_id"])) - 1
    if live["blank"] and live["slide"] >= last:
        return {"ok": True, **_live_view(service)}  # already dark after the end
    if live["slide"] >= last:
        return _plan_blank(service)
    return _plan_show(request, service, live["song_id"], live["slide"] + (0 if live["blank"] else 1), step=True)


async def _expected_step(request: Request) -> Optional[str]:
    """The optional {"expected_step"} of /songs/next and /songs/prev (the
    Liedanzeige's keys send it). Without a body, or with any other body,
    None: older clients and Companion step as before."""
    read = getattr(request, "body", None)   # tests call the routes with a stand-in request
    if not callable(read):
        return None
    try:
        body = json.loads(await read() or b"null")
    except ValueError:
        return None
    expected = body.get("expected_step") if isinstance(body, dict) else None
    return expected if isinstance(expected, str) and expected else None


def _guarded(request: Request, expected: Optional[str], plan):
    """``plan`` only from the state ``expected`` names (live_step_key):
    another device (the phone remote, a second iPad) that stepped first
    makes this a 409 "stale" with the live state instead of a second step."""
    def guarded(service: SongService):
        if expected is not None and service.live["song_id"] in service.songs \
                and expected != live_step_key(service.live):
            return JSONResponse({"ok": False, "code": "stale", "reason": "song moved on",
                                 **_live_view(service)}, 409)
        return plan(request, service)
    return guarded


@router.post("/songs/next")
async def song_next(request: Request):
    """Optional body {"expected_step": live_step_key}: see _guarded."""
    expected = await _expected_step(request)
    await _prepare_live(request)
    return await _step(request, _guarded(request, expected, _plan_next))


# ---- Weiter in a program row's song ------------------------------------------
# While the running row's song is on screen, the program's Weiter (the cue
# bar's key, the song dock's key, Companion, POST /program/next) steps
# through the song first: every slide, then black, and only the press after
# black starts the next row (app/api/program.py). PLAY on a row still jumps.

SONG_DOWN_REASON = "Liedfenster nicht erreichbar – Weiter startet den nächsten Programmpunkt"


def song_screens_down(service: SongService) -> bool:
    """Every song screen failed its last request (no song window answers).
    Then Weiter leaves the song alone and starts the next row: a dead
    display PC must never trap the program in a song."""
    screens = service.screens()
    return bool(screens) and all(screen["ok"] is False for screen in screens)


def song_weiter_state(service: SongService, song_id: Optional[str]) -> Optional[dict]:
    """What Weiter does now in the running row's song (``song_id``):
    {"step": "slide", "slide": the one it shows} or {"step": "blank"}, with
    "key" (the state it steps from: a page sends it back as
    "expected_step", so a second device's or a double press is refused
    instead of stepping twice). None when that song is not on screen
    (another song, none, the window closed) or already black after its
    last slide, or when every song screen is down (song_screens_down):
    Weiter then starts the next row."""
    return song_step_state(service, song_id, "next")


def song_zurueck_state(service: SongService, song_id: Optional[str]) -> Optional[dict]:
    """What Zurück does now in the running row's song: {"step": "slide",
    "slide"} (the previous slide; from black the slide it hid, after the end
    the last one) or {"step": "start"} on the first slide (or the title
    slide): it stays there, the song does not hand Zurück on to the
    program. None when that song is not on screen or no screen answers."""
    return song_step_state(service, song_id, "back")


def live_step_key(live: dict) -> str:
    """The state a step starts from, as pages send it back ("expected_step")."""
    return f"song:{live['song_id']}:{live['slide']}:{1 if live['blank'] else 0}"


def song_step_state(service: SongService, song_id: Optional[str], direction: str) -> Optional[dict]:
    live = service.live
    if not song_id or live["song_id"] != song_id or song_id not in service.songs:
        return None
    if song_screens_down(service):
        return None   # no song window answers: the song cannot hold the program up
    last = len(service.slides(song_id)) - 1
    slide, blank = live["slide"], bool(live["blank"])
    key = live_step_key(live)
    if direction == "back":
        if blank:
            return {"step": "slide", "key": key, "slide": min(slide, last), "slide_count": last + 1}
        if slide <= 0:
            return {"step": "start", "key": key, "slide": 0, "slide_count": last + 1}
        return {"step": "slide", "key": key, "slide": slide - 1, "slide_count": last + 1}
    if blank and slide >= last:
        return None
    if slide >= last:
        return {"step": "blank", "key": key, "slide_count": last + 1}
    return {"step": "slide", "key": key, "slide": slide + (0 if blank else 1), "slide_count": last + 1}


SONG_START_HINT = "Erste Folie – Zurück bleibt im Lied (den Punkt davor mit PLAY starten)"


async def song_weiter(request: Request, song_id: Optional[str], expected: Optional[str] = None):
    """Weiter in the running row's song (song_step)."""
    return await song_step(request, song_id, "next", expected)


async def song_step(request: Request, song_id: Optional[str], direction: str, expected: Optional[str] = None):
    """Weiter ("next": _plan_next) or Zurück ("back": _plan_prev) in the
    running row's song: one step, decided and queued under the song lock.
    None when the song does not take it (not on screen, done for Weiter, no
    screen answers): the caller goes on with the program. 409 "program moved
    on" when ``expected`` names a state the song has already left. The
    answer carries "weiter_step" or "zurueck_step"."""
    service: SongService = request.app.state.songs
    if not song_id or service.live["song_id"] != song_id:
        return None
    await _prepare_live(request)
    taken: dict = {}
    field = "weiter_step" if direction == "next" else "zurueck_step"

    def plan(service: SongService):
        state = song_step_state(service, song_id, direction)
        if state is None:
            return None
        if expected is not None and expected != state["key"]:
            return JSONResponse({"ok": False, "reason": "program moved on",
                                 "weiter" if direction == "next" else "zurueck": state}, 409)
        taken.update(state)
        if state["step"] == "start":   # first slide: Zurück stays (no accidental jump)
            return {"ok": True, "hint": SONG_START_HINT, **_live_view(service)}
        return _plan_next(request, service) if direction == "next" else _plan_prev(request, service)

    answer = await _step(request, plan)
    if isinstance(answer, dict) and taken:
        return {**answer, field: taken["step"]}
    if taken and getattr(answer, "status_code", 200) != 200 and song_screens_down(service):
        # No screen took it and they are down now: said so, the next press goes on with the program.
        body = json.loads(answer.body)
        return JSONResponse({**body, "ok": False, "reason": SONG_DOWN_REASON, "agent_reason": body.get("reason"),
                             field: taken["step"], **_live_view(service)}, answer.status_code)
    return answer


# The song as a stepper of Weiter / Zurück (app/program_steps.py).
program_steps.register(program_steps.FunctionStepper(
    "song", 10,
    lambda app_state, item, direction: song_step_state(app_state.songs, item.get("song"), direction),
    lambda request, item, direction, expected: song_step(request, item.get("song"), direction, expected)))


def _plan_prev(request: Request, service: SongService):
    """One step back in the live song: the previous slide; from black the
    slide it hid (after the end the last one). /songs/prev and Zurück."""
    live = service.live
    if live["song_id"] not in service.songs:
        return JSONResponse({"ok": False, "reason": "no song selected"}, 409)
    return _plan_show(request, service, live["song_id"], live["slide"] if live["blank"] else max(0, live["slide"] - 1),
                      step=True)


@router.post("/songs/prev")
async def song_prev(request: Request):
    """Optional body {"expected_step": live_step_key}: see _guarded."""
    expected = await _expected_step(request)
    await _prepare_live(request)
    return await _step(request, _guarded(request, expected, _plan_prev))


# ---- the phone remote (app/song_remote.py) ------------------------------------
# Only what the phone draws (no PCs, paths or library), and steps that stay in
# the song: Weiter up to black after the last slide and no further (the next
# program row stays with the main page), Zurück from black to the last slide.

REMOTE_LOOK = ("font", "font_size", "text_color", "background_color", "text_align",
               "title_slide", "show_title", "show_copyright")
REMOTE_SONG = ("id", "title", "copyright", "shown", "layout", "layout_rev")


# What the phone shows instead of a failure's own reason (an agent's text is
# not for the phone).
REMOTE_SCREENS_DOWN = "Liedfenster nicht erreichbar – bitte am Hauptbildschirm prüfen"
REMOTE_REFUSED = "Ging nicht – bitte am Hauptbildschirm prüfen"


async def remote_song_allowed(request: Request, song_id: Optional[str]) -> bool:
    """Whether the phone may step ``song_id``: while no program row runs
    (none started today), or while the running row is this song. A song
    left on screen (blanked) after the program moved on is the operator's:
    the phone must not put its last slide back up during the sermon."""
    store = getattr(request.app.state, "program_items", None)
    if store is None or not song_id:
        return True
    status = await store.status()
    if not status["current_id"]:
        return True
    current = await store.get(status["current_id"])
    return current is None or current.get("song") == song_id


def remote_view(service: SongService, ended: bool = False) -> dict:
    """The live song for the phone remote: the slides as shown, the first
    screen's layout and the look (renderSlide() draws it like the beamer),
    the position, and "step_key" to send back as "expected_step".
    ``ended`` (remote_song_allowed said no): no song, "ended" true - the
    phone waits for the next one."""
    live = service.live
    song_id = live["song_id"]
    look = {key: getattr(service.settings, key) for key in REMOTE_LOOK}
    if song_id not in service.songs or ended:
        return {"song_id": None, "slide": 0, "blank": False, "slide_count": 0, "song": None, "layout_rev": 0,
                "step_key": None, "at_start": True, "at_end": True, "ended": song_id in service.songs,
                "settings": look}
    slides = service.slides(song_id)
    full = _song_view(song_id, service.songs[song_id], service.layouts.get(song_id), slides)
    song = {key: full[key] for key in REMOTE_SONG if key in full}
    slide, blank = live["slide"], bool(live["blank"])
    return {"song_id": song_id, "slide": slide, "blank": blank, "slide_count": len(slides), "song": song,
            "layout_rev": full.get("layout_rev", 0), "step_key": live_step_key(live),
            "at_start": not blank and slide <= 0, "at_end": blank and slide >= len(slides) - 1,
            "ended": False, "settings": look}


async def remote_song_step(request: Request, direction: str, expected: str):
    """One step of the phone remote ("next" or "back") in the live song, on
    the same path as /songs/next and /songs/prev (_plan_next, _plan_prev,
    _step: decided under the song lock). 409 "stale" when ``expected`` is
    not the state the song is in now (another device stepped first): the
    phone shows the new state, nothing is stepped twice. Weiter at black
    after the end and Zurück on the first slide do nothing ("stopped").
    409 "ended" when the program runs a row that is not this song
    (remote_song_allowed, checked under the lock)."""
    service: SongService = request.app.state.songs
    await _prepare_live(request)

    async def plan(service: SongService):
        live = service.live
        if live["song_id"] not in service.songs:
            return JSONResponse({"ok": False, "code": "no_song", "reason": "no song selected",
                                 **remote_view(service)}, 409)
        if not await remote_song_allowed(request, live["song_id"]):
            return JSONResponse({"ok": False, "code": "ended", "reason": "the program moved on",
                                 **remote_view(service, ended=True)}, 409)
        if expected != live_step_key(live):
            return JSONResponse({"ok": False, "code": "stale", "reason": "song moved on",
                                 **remote_view(service)}, 409)
        view = remote_view(service)
        if direction == "next" and view["at_end"]:
            return {"ok": True, "stopped": "end"}
        if direction == "back" and view["at_start"]:
            return {"ok": True, "stopped": "start"}
        planned = _plan_next(request, service) if direction == "next" else _plan_prev(request, service)
        return await planned if asyncio.iscoroutine(planned) else planned

    answer = await _step(request, plan)
    if isinstance(answer, dict):
        extra = {"stopped": answer["stopped"]} if "stopped" in answer else {}
        if answer.get("failed"):
            extra["screens_failed"] = len(answer["failed"])
        if answer.get("ok") is not False and "stopped" not in answer:
            log.info("SONG remote %s (phone)", direction)
        return {"ok": answer.get("ok", True), **extra, **remote_view(service)}
    body = json.loads(answer.body)
    if "step_key" in body:
        return answer
    # No screen took it (or the slide went away): a short German text, not the
    # agent's own reason (that is in the service log and on the main page).
    down = answer.status_code >= 500
    log.warning("SONG remote %s failed: %s", direction, body.get("reason") or f"HTTP {answer.status_code}")
    return JSONResponse({"ok": False, "code": "screens" if down else "refused",
                         "reason": REMOTE_SCREENS_DOWN if down else REMOTE_REFUSED, **remote_view(service)},
                        answer.status_code)


@router.post("/songs/blank")
async def song_blank(request: Request):
    return await _step(request, _plan_blank)


@router.post("/songs/hide")
async def song_hide(request: Request):
    return await _step(request, lambda service: (
        {"action": "hide"}, {"song_id": None, "slide": 0, "blank": False}, "SONG hide"))


def _new_song_fields(body: dict) -> Tuple[str, str, list, list]:
    """(title, copyright, verses, order) of a new song, or ValueError."""
    title, copyright = body.get("title"), body.get("copyright", "")
    slides, refrain, order = body.get("slides"), body.get("refrain"), body.get("order")
    if not isinstance(title, str) or not 0 < len(title.strip()) <= 120:
        raise ValueError("title must have 1 to 120 characters")
    if not isinstance(copyright, str) or len(copyright) > 500:
        raise ValueError("copyright must be at most 500 characters")
    if (not isinstance(slides, list) or not 0 < len(slides) <= 40
            or not all(isinstance(t, str) and t.strip() and len(t) <= 2000 for t in slides)):
        raise ValueError("1 to 40 slides with text are needed")
    if refrain is not None and (not isinstance(refrain, int) or isinstance(refrain, bool) or not 0 <= refrain < len(slides)):
        raise ValueError("refrain must name one of the slides")
    if (not isinstance(order, list) or not 0 < len(order) <= 100
            or not all(isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(slides) for i in order)):
        raise ValueError("order must list the slides to show")
    # Slides keep their order in the file; verses are numbered, the refrain is "Ref".
    verses, number = [], 0
    for index, text in enumerate(slides):
        if index == refrain:
            key = "Ref"
        else:
            number += 1
            key = str(number)
        verses.append({"key": key, "text": text.strip()})
    return title.strip(), copyright.strip(), verses, order


@router.post("/songs/create")
async def create_song(request: Request, body: dict = Body(...)):
    service: SongService = request.app.state.songs
    if not service.settings.library_path:
        return JSONResponse({"ok": False, "reason": "no song library folder configured"}, 400)
    try:
        title, copyright, verses, order = _new_song_fields(body)
        xml = build_foil(title, verses, order, copyright)
        song = parse_foil(xml)  # the same reader as for the library
        name = song_file_name(title)
    except (ValueError, FoilError) as exc:
        return JSONResponse({"ok": False, "reason": str(exc)}, 400)
    if name in service.songs:
        return JSONResponse({"ok": False, "reason": "a song file with this name already exists in the library",
                             "song_id": name}, 409)
    result, status = await _call_agent(request, "/songs/save", {
        "path": service.settings.library_path, "name": name, "xml": xml.decode("utf-8"),
    }, timeout=10)
    if status != 200 or result.get("ok") is False:
        return JSONResponse(result, status if status != 200 else 502)
    async with service.lock:
        service.add_song(name, song)
    log.info("SONG created %r (%s slides)", name, len(song["slides"]))
    return {"ok": True, "song_id": name, "song": {"id": name, **song}}


def _layout_song(body: dict) -> dict:
    """An unsaved song for /songs/layout: {title, copyright, slides: [{key, text}], books?}, or ValueError."""
    song = body.get("song")
    if not isinstance(song, dict):
        raise ValueError("song or song_id required")
    title, copyright, slides = song.get("title", ""), song.get("copyright", ""), song.get("slides")
    if not isinstance(title, str) or len(title) > 200 or not isinstance(copyright, str) or len(copyright) > 1000:
        raise ValueError("invalid title or copyright")
    if (not isinstance(slides, list) or len(slides) > 200
            or not all(isinstance(x, dict) and isinstance(x.get("text"), str) and len(x["text"]) <= 8000
                       and isinstance(x.get("key", ""), str) and len(x.get("key", "")) <= 20 for x in slides)):
        raise ValueError("slides must be up to 200 {key, text}")
    books = song.get("books", [])
    if (not isinstance(books, list) or len(books) > 10
            or not all(isinstance(b, dict) and isinstance(b.get("name", ""), str) and len(b.get("name", "")) <= 100
                       and isinstance(b.get("number", ""), (str, int)) and not isinstance(b.get("number"), bool)
                       and len(str(b.get("number", ""))) <= 20 for b in books)):
        raise ValueError("books must be up to 10 {name, number}")
    return {"title": title, "copyright": copyright,
            "books": [{"name": b.get("name", ""), "number": str(b.get("number", ""))} for b in books],
            "slides": [{"key": x.get("key", ""), "text": x["text"]} for x in slides]}


@router.post("/songs/layout")
async def song_layout(request: Request, body: dict = Body(...)):
    """How a song is laid out (slides as shown, the first screen's lines and
    sizes) with the saved settings or, for the settings preview, with the
    given ones (not saved): {song_id} or {song: {title, copyright, slides}},
    optional {settings}."""
    service: SongService = request.app.state.songs
    changes = body.get("settings") or {}
    if not isinstance(changes, dict):
        return JSONResponse({"ok": False, "reason": "settings must be an object"}, 400)
    merged = {**service.settings.model_dump(), **changes}
    if "targets" not in changes and "monitor" in changes:
        del merged["targets"]
    try:
        settings = SongSettings(**merged)
        song_id = body.get("song_id")
        if isinstance(song_id, str):
            if song_id not in service.songs:
                return JSONResponse({"ok": False, "reason": "unknown song"}, 404)
            song = service.songs[song_id]
        else:
            song_id, song = "", _layout_song(body)
    except (ValidationError, ValueError, TypeError) as exc:
        return JSONResponse({"ok": False, "reason": str(exc).splitlines()[0]}, 400)
    if song_id and settings == service.settings:
        plan = await ensure_layout(request, song_id)   # the stored layout (also what is shown)
        return {"ok": True, "song": _song_view(song_id, song, plan, plan["shown"])}
    # Previews in turn; a newer one from the same page makes an older one
    # that still waits pointless (it would only be drawn over).
    client = body.get("client") if isinstance(body.get("client"), str) else ""
    if len(service.preview_latest) > 200:
        service.preview_latest.clear()
    service.preview_latest[client[:40]] = mine = service.preview_latest.get(client[:40], 0) + 1
    async with service.preview_lock:
        if service.preview_latest.get(client[:40]) != mine:
            return JSONResponse({"ok": False, "reason": "superseded by a newer preview"}, 409)
        plan = await plan_layout(request, song_id, song, settings)
    plan["rev"] = 0
    view = _song_view(song_id, song, plan, plan["shown"])
    view.pop("layout_rev", None)
    return {"ok": True, "song": view}


@router.get("/songs/{song_id:path}")
async def get_song(song_id: str, request: Request):
    service: SongService = request.app.state.songs
    song = service.songs.get(song_id)
    if song is None:
        return JSONResponse({"ok": False, "reason": "unknown song"}, 404)
    return {"id": song_id, **song}

