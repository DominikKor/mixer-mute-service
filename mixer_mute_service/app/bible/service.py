"""The Bible display: which translation, what is live, which page.

One passage is live at a time (chosen in the Bibel panel or by a program
row). The OBS overlay page (static/overlay/bible.html) and the display
agent screens show its current page; ◀ ▶ page through it. Whether the
overlay is visible is OBS's business (the "Bibeltext live" key switches it in
the scene on air, app/native_controls.py), so the live state never
touches OBS.

Text source: a translation installed on the service (offline, app/bible/
store.py); without one, the web API of app/bible/online.py if BIBLE_API_URL
is set. Without either the "Bibeltext live" key keeps switching BibleShow.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import List, Optional

from ..jsonstore import read_json, write_json_atomic, write_json_behind
from . import online, outputs as bible_outputs
from .books import BOOKS, GENRES, genre_of, grid_label, testament_of
from .errors import BibleError
from .pages import BUDGETS, paginate
from .parse import Reference, parse
from .store import Library, Translation, Verse

log = logging.getLogger("mixer.bible")

# The OBS source names the "Bibeltext live" key switches (catalog source "@bibel").
OVERLAY_TOKEN = "@bibel"
MIXER_SOURCE = "Bibel (Mixer)"
LEGACY_SOURCE = "BibleShow"
OVERLAY_MODES = ("mixer", "bibleshow")
LAYOUTS = tuple(BUDGETS)
RECENT = 8                # passages kept as "zuletzt gezeigt"
LONG_POLL_SECONDS = 8.0   # short, so a service restart never waits long for an open overlay page


class BibleService:
    def __init__(self, data_dir: Path) -> None:
        self.library = Library(data_dir / "bibles")
        self._settings_path = data_dir / "bible_settings.json"
        self.settings = {"translation": None, "overlay": "mixer", "layout": "lower", "numbers": True,
                         "outputs": bible_outputs.default_outputs(),
                         # one-time steps done (app/api/bible.py): OBS items enabled, Bibeltext keys moved
                         "obs_items_on": False, "keys_migrated": False}
        stored = {}
        try:
            stored = read_json(self._settings_path, dict) if self._settings_path.exists() else {}
            self.settings.update({k: v for k, v in stored.items() if k in self.settings and k != "outputs"})
        except Exception as exc:  # noqa: BLE001 - defaults rather than no Bible display
            log.error("Bible settings unreadable, defaults used: %s", exc)
        if self.settings["layout"] not in LAYOUTS:
            self.settings["layout"] = "lower"
        # Settings from before outputs: OBS in the form they had ("layout").
        self.settings["outputs"] = bible_outputs.default_outputs(self.settings["layout"])
        if isinstance(stored, dict) and "outputs" in stored:
            try:
                self.settings["outputs"] = bible_outputs.clean(stored["outputs"])
            except BibleError as exc:
                log.error("Bible outputs unreadable, OBS only: %s", exc)
        self.version = 0
        self.value = ""           # what was typed / the row's references
        self.pages: List[dict] = []
        self.page = 0
        self.setup = 0
        self.translation_name = ""
        self.screens: List[str] = []   # unused since the Bibeltext keys are gone (kept for old callers)
        # A passage is shown: every output that is not switched off for the
        # moment (``off``, output keys of app/bible/outputs.py) shows it. OBS
        # by the overlay page itself (it is transparent otherwise), the
        # monitors through their agents (app/api/bible.py apply_live).
        self.on_air = False
        # Our browser source in OBS reloaded since OBS (re)connected (app/api/bible.py refresh_overlay).
        self.overlay_fresh = False
        self.off: set = set()
        self.recent: List[str] = []    # the passages shown last, newest first
        # PC -> how its Bible windows were shown ("bible" / "song"); kept in
        # bible_screens.json, so windows left open by a restart are closed
        # at the next start (app/api/bible.py hide_left_over).
        self._screens_path = data_dir / "bible_screens.json"
        self.agent_shown: dict = {}
        try:
            if self._screens_path.exists():
                self.agent_shown = {ip: how for ip, how in read_json(self._screens_path, dict).items()
                                    if isinstance(ip, str) and how in ("bible", "song")}
        except Exception as exc:  # noqa: BLE001 - only the clean-up after a restart is lost
            log.error("Bible screens of the last run unreadable: %s", exc)
        self._screens_saved: Optional[dict] = dict(self.agent_shown)   # None: not saved
        self.source_row: Optional[str] = None
        self._changed = asyncio.Event()
        # One show / hide / page / output change at a time (app/api/bible.py).
        self.lock = asyncio.Lock()

    def note_agents(self) -> None:
        """agent_shown into bible_screens.json, when it changed (best effort)."""
        if self.agent_shown == self._screens_saved:
            return
        # Noted before it is written, so a change back while the disk is slow is
        # written too; forgotten when the write failed: the next call tries again.
        saving = self._screens_saved = dict(self.agent_shown)

        def failed() -> None:
            if self._screens_saved is saving:
                self._screens_saved = None
        write_json_behind(self._screens_path, saving, "the Bible screens", on_error=failed)

    # -- settings ----------------------------------------------------------------

    def save_settings(self, changes: dict) -> dict:
        new = dict(self.settings)
        if "translation" in changes:
            value = changes["translation"]
            if value is not None:
                self.library.get(value)  # BibleError if not installed
            new["translation"] = value
        if "overlay" in changes:
            if changes["overlay"] not in OVERLAY_MODES:
                raise BibleError("overlay: mixer oder bibleshow")
            new["overlay"] = changes["overlay"]
        if "outputs" in changes:
            new["outputs"] = bible_outputs.clean(changes["outputs"])
            obs = bible_outputs.obs_output(new["outputs"])
            if obs is not None:
                new["layout"] = obs["mode"]
        if "layout" in changes:   # an older page: the OBS output's form
            if changes["layout"] not in LAYOUTS:
                raise BibleError("layout: lower oder full")
            new["layout"] = changes["layout"]
            new["outputs"] = [{**output, "mode": changes["layout"]} if output["kind"] == bible_outputs.OBS else output
                              for output in new["outputs"]]
        if "numbers" in changes:
            if not isinstance(changes["numbers"], bool):
                raise BibleError("numbers: true oder false")
            new["numbers"] = changes["numbers"]
        write_json_atomic(self._settings_path, new)
        self.settings = new
        self.setup += 1
        self._bump()
        return self.status()

    def remember(self, flag: str) -> None:
        """A one-time step is done (saved; the panels need not know)."""
        new = {**self.settings, flag: True}
        write_json_atomic(self._settings_path, new)
        self.settings = new

    def translation(self) -> Optional[Translation]:
        """The chosen translation, else Schlachter 2000, else the first installed one, else None."""
        chosen = self.settings.get("translation")
        if chosen:
            try:
                return self.library.get(chosen)
            except BibleError as exc:
                log.warning("Chosen Bible translation unusable: %s", exc)
        fallback = self.library.default_id()
        if fallback and fallback != chosen:
            try:
                return self.library.get(fallback)
            except BibleError as exc:
                log.warning("Bible translation %s unusable: %s", fallback, exc)
        return None

    def has_text(self) -> bool:
        """A usable translation is there, or the web API. Cheap after the
        first call (a key press asks it): each file is read once, a broken
        one counts as missing, so the keys fall back to BibleShow."""
        return bool(self.library.list()) or online.configured()

    def overlay_mode(self) -> str:
        """"mixer" only when there is text to show; otherwise BibleShow, so
        the camera keys keep working before a translation is installed."""
        if self.settings["overlay"] != "mixer":
            return "bibleshow"
        if self.has_text():
            self._fallback_logged = False
            return "mixer"
        if self.library.ids() and not getattr(self, "_fallback_logged", False):
            self._fallback_logged = True
            log.warning("No usable Bible translation (the files in %s are broken): the Bible keys use BibleShow",
                        self.library.folder)
        return "bibleshow"

    def outputs(self) -> List[dict]:
        return list(self.settings["outputs"])

    def page_layout(self) -> str:
        return bible_outputs.page_layout(self.settings["outputs"])

    def retarget(self, moves: dict) -> bool:
        """A PC's address changed (Ziel-PCs): its Bible monitors move with it."""
        moved = bible_outputs.retarget(self.settings["outputs"], moves)
        if moved == self.settings["outputs"]:
            return False
        new = {**self.settings, "outputs": moved}
        write_json_atomic(self._settings_path, new)
        self.settings = new
        self.setup += 1
        self._bump()
        return True

    def overlay_source(self) -> str:
        return MIXER_SOURCE if self.overlay_mode() == "mixer" else LEGACY_SOURCE

    def status(self) -> dict:
        translation = self.translation()
        return {
            "settings": dict(self.settings),
            "translation": translation.info() if translation else None,
            "translations": self.library.list(),
            "online": online.configured(),
            "overlay_mode": self.overlay_mode(),
            "overlay_source": self.overlay_source(),
            "hint": None if self.has_text() else "Keine Übersetzung installiert – BibleShow wird verwendet",
        }

    # -- text --------------------------------------------------------------------

    async def lookup(self, value: str, layout: Optional[str] = None) -> dict:
        """The pages of a value ("Joh 3,16-18; Röm 8,28"), not live yet."""
        references = parse(value)
        translation = await asyncio.to_thread(self.translation)
        if translation is not None:
            passages = [(ref, translation.resolve(ref)) for ref in references]
            name = translation.abbreviation or translation.name
        elif online.configured():
            passages = await _online_passages(references)
            name = "Online"
        else:
            raise BibleError("Keine Übersetzung installiert (Bibel → Übersetzung importieren)")
        pages = paginate(passages, layout or self.page_layout())
        return {"value": value.strip(), "references": [ref.label for ref, _ in passages],
                "pages": pages, "translation": name}

    async def show(self, value: str, source_row: Optional[str] = None) -> dict:
        found = await self.lookup(value)
        self.value, self.pages, self.page = found["value"], found["pages"], 0
        self.translation_name = found["translation"]
        self.source_row = source_row
        self._bump()
        log.info("Bible live: %s (%d page%s)", "; ".join(found["references"]), len(self.pages), "" if len(self.pages) == 1 else "s")
        return self.live()

    def turn(self, delta: int = 0, index: Optional[int] = None) -> dict:
        if not self.pages:
            raise BibleError("Keine Bibelstelle aktiv")
        target = index if index is not None else self.page + delta
        if not 0 <= target < len(self.pages):
            raise BibleError("Erste Seite" if target < 0 else "Letzte Seite")
        self.page = target
        self._bump()
        return self.live()

    def set_on_air(self, shown: bool) -> None:
        if shown != self.on_air:
            self.on_air = shown
            self._bump()

    def note_shown(self) -> None:
        """The passage reached an output: first in "Zuletzt gezeigt"."""
        if self.value:
            self.recent = [self.value, *[v for v in self.recent if v != self.value]][:RECENT]
            self._bump()

    def set_off(self, key: str, off: bool) -> None:
        """An output left out for the moment (the chips of the live bar), or back."""
        changed = (key in self.off) != off
        if off:
            self.off.add(key)
        else:
            self.off.discard(key)
        if changed:
            self._bump()

    def obs_shows(self) -> bool:
        """The OBS overlay page shows the passage (else it is transparent)."""
        return (self.on_air and self.current() is not None and self.overlay_mode() == "mixer"
                and bible_outputs.obs_output(self.outputs()) is not None and bible_outputs.OBS not in self.off)

    def clear(self) -> dict:
        self.value, self.pages, self.page, self.screens, self.source_row = "", [], 0, [], None
        self.on_air = False
        self._bump()
        return self.live()

    def current(self) -> Optional[dict]:
        return self.pages[self.page] if self.pages else None

    def books(self) -> dict:
        """The book picker's data from the translation in use: its books in
        canon order with genre, testament and the verse count of each
        chapter (only books the translation has)."""
        translation = self.translation()
        if translation is None:
            raise BibleError("Keine Übersetzung installiert (Bibel → Übersetzung importieren)")
        books = []
        for book in BOOKS:
            chapters = translation.books.get(book.code)
            if not chapters:
                continue
            books.append({"code": book.code, "name": book.name, "short": grid_label(book),
                          "genre": genre_of(book.code), "testament": testament_of(book.code),
                          "verses": [len(chapter) for chapter in chapters]})
        return {"translation": translation.id, "books": books,
                "genres": [{"key": key, "name": name} for key, name, _last in GENRES]}

    def live(self) -> dict:
        page = self.current()
        return {
            "version": self.version, "value": self.value, "page": self.page, "pages": len(self.pages),
            "current": page, "next": self.pages[self.page + 1] if self.page + 1 < len(self.pages) else None,
            "labels": [p["label"] for p in self.pages], "translation": self.translation_name,
            "layout": self.settings["layout"], "numbers": self.settings["numbers"], "on_air": self.on_air,
            "setup": self.setup,   # settings or translations changed: panels read /bible/status again
            "screens": list(self.screens), "row": self.source_row,
            "obs": self.obs_shows(), "off": sorted(self.off), "recent": list(self.recent),
            "targets": [{"key": bible_outputs.key(o), "kind": o["kind"], "mode": o["mode"],
                         **({"ip": o["ip"], "monitor": o["monitor"]} if o["kind"] == bible_outputs.SCREEN else {})}
                        for o in self.outputs()],
        }

    async def wait(self, after: int, timeout: float = LONG_POLL_SECONDS) -> dict:
        """The live state once its version is past ``after`` (or after
        timeout). Another version (a page from before a restart): at once."""
        if self.version == after:
            event = self._changed
            try:
                await asyncio.wait_for(event.wait(), timeout)
            except asyncio.TimeoutError:
                pass
        return self.live()

    def translation_changed(self) -> None:
        """A translation was installed or removed: every panel reads the status again."""
        self.setup += 1
        self._bump()

    def _bump(self) -> None:
        self.version += 1
        event, self._changed = self._changed, asyncio.Event()
        event.set()


async def _online_passages(references: List[Reference]) -> List[tuple]:
    out = []
    for ref in references:
        verse = await online.fetch_verse_async(ref.label)
        out.append((ref, [Verse(ref.spans[0].c1, None, verse["text"])]))
    return out


# The service the "Bibeltext live" key asks for its source (set at start, app/main.py).
_SERVICE: Optional[BibleService] = None


def install(service: Optional[BibleService]) -> None:
    global _SERVICE
    _SERVICE = service


def active() -> Optional[BibleService]:
    return _SERVICE


def overlay_source() -> str:
    return _SERVICE.overlay_source() if _SERVICE is not None else LEGACY_SOURCE


def resolve_source(source: str) -> str:
    """A catalog overlay source: "@bibel" -> the source in use, others as they are."""
    return overlay_source() if source == OVERLAY_TOKEN else source


def overlay_empty() -> bool:
    """Our overlay would show nothing (mixer mode and no passage chosen)."""
    return _SERVICE is not None and _SERVICE.overlay_mode() == "mixer" and not _SERVICE.pages
