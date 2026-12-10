"""Application entrypoint: wire config, state, mixer client and controller
together, start the background listener, and expose the FastAPI app.

Run with:
    uvicorn app.main:app --host 0.0.0.0 --port 8765
or:
    python -m app.main
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .bible.service import BibleService, install as install_bible
from .buses import BusRegistry
from .channel_settings import ChannelSettingsCache, ChannelSettingsStore
from .camera_program import device_camera_program
from .obs_status import ObsStatus
from .camera_ptz import PanTiltControl
from .camera_streams import CameraStreamStore, MediaMTXRelay
from .channel_preferences import ChannelPreferences
from .companion_buttons import COMPANION_BUTTONS, CompanionButtonStore
from .config import default_config_path, load_config
from .controller import Controller
from .channel_views import ChannelViewStore
from .group_presets import GroupPresetStore
from .groups import GroupStore
from .mixer_client import MixerClient
from .lights import CircuitCache, LightSceneStore
from .names import NameStore
from .native_controls import NativeControlService, close_obs_clients
from .power_control import PowerControlStore
from .target_pcs import TargetPcStore
from .mission_spotlight import SpotlightSettings
from .proxy import ProxyServer
from .request_guard import refusal
from .program_items import ProgramItemStore
from .program_pdf import ProgramPdfStore
from .shortcuts import ShortcutStore
from .media import MediaPcs
from .profile_stops import ShownProfiles
from .row_files import migrate_stores, remove_overall_references
from .api.bible import hide_left_over, migrate_bible_keys, obs_went_down, refresh_overlay
from .program_templates import ProgramTemplateStore
from .api import router
from .song_remote import RemoteToken, token_scope_refusal
from .songs import SongService
from .state import StateStore

if getattr(sys, "frozen", False):
    # Running as a PyInstaller bundle: prefer app/static/ next to the .exe
    # (updateable without a full rebuild) and fall back to the bundled copy.
    _exe_dir = Path(sys.executable).parent
    _override = _exe_dir / "app" / "static"
    STATIC_DIR = _override if _override.exists() else Path(sys._MEIPASS) / "app" / "static"
else:
    STATIC_DIR = Path(__file__).resolve().parent / "static"


def _configure_logging() -> None:
    level = os.environ.get("MIXER_LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


def _build_id() -> str:
    env = os.environ.get("MIXER_BUILD_ID", "").strip()
    if env:
        return env
    if getattr(sys, "frozen", False):
        bid_file = Path(sys.executable).parent / "build-id.txt"
        if bid_file.exists():
            try:
                value = bid_file.read_text(encoding="utf-8").strip()
                if value:
                    return value
            except OSError:
                pass
    return "dev"


log = logging.getLogger("mixer.main")


def _optional(app: FastAPI, name: str, factory):
    """Start an optional feature. A failure there (a bad camera entry, an
    unreadable songs file, ...) must never stop the mixer control: it is
    logged, the feature stays unavailable (None) and is listed in
    app.state.feature_errors."""
    try:
        return factory()
    except Exception as exc:  # noqa: BLE001
        log.exception("%s could not start; the service runs without it", name)
        app.state.feature_errors[name] = f"{type(exc).__name__}: {exc}"
        return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.feature_errors = {}
    cfg = load_config()
    data_dir = default_config_path().parent

    # -- core: the mixer link and everything a mute or fader command needs --
    store = StateStore()
    # Buses come from config plus those discovered from earlier dumps; new ones
    # are added from every dump (see app/buses.py).
    buses = BusRegistry(cfg, data_dir / "buses.json")
    # Gain/EQ/dynamics of every input, refreshed from each state dump.
    settings_cache = ChannelSettingsCache()
    link_args = dict(
        bus_map=buses.bus_map,
        on_bus_objects=buses.discover,
        dump_listeners=[settings_cache.on_dump],
    )
    if cfg.mixer.mode == "proxy":
        client = ProxyServer(cfg, store, **link_args)
    else:
        client = MixerClient(cfg, store, **link_args)
    seed = {name: g.channels for name, g in cfg.groups.items()}
    groups = GroupStore(data_dir / "groups.json", cfg.valid_channels(), seed)
    buses.on_new_bus(groups.allow_channel)
    channel_preferences = ChannelPreferences(data_dir / "channel_preferences.json")
    controller = Controller(
        cfg, store, client, groups, channel_preferences, panic_path=data_dir / "panic_state.json"
    )

    app.state.cfg = cfg
    app.state.store = store
    app.state.client = client
    app.state.groups = groups
    app.state.channel_preferences = channel_preferences
    app.state.controller = controller
    app.state.settings_cache = settings_cache
    app.state.build_id = _build_id()
    client.start()

    # -- optional features: each one may fail on its own -------------------
    app.state.group_presets = _optional(
        app, "group presets", lambda: GroupPresetStore(data_dir / "group_presets.json"))
    app.state.channel_settings = _optional(
        app, "channel settings", lambda: ChannelSettingsStore(data_dir / "channel_settings.json"))
    app.state.channel_views = _optional(
        app, "channel views", lambda: ChannelViewStore(data_dir / "channel_views.json"))
    # Shortcuts first: rows saved with a reference to one get its fields
    # copied in once (app/program_items.py unlink_shortcut).
    app.state.shortcuts = _optional(app, "shortcuts", lambda: ShortcutStore(data_dir / "shortcuts.json"))
    # None (shortcuts unreadable): the references stay for a later start.
    shortcuts_by_id = app.state.shortcuts.by_id() if app.state.shortcuts is not None else None
    app.state.program_items = _optional(
        app, "program", lambda: ProgramItemStore(data_dir / "program_items.json", shortcuts_by_id))
    app.state.preflight_runs = {}   # Startklar-Check: shared runs and their answers (app/preflight.py)
    app.state.songs = _optional(app, "songs", lambda: SongService(data_dir))
    # The phone remote's token (app/song_remote.py): only good for paging the song.
    app.state.song_remote = _optional(app, "phone remote", lambda: RemoteToken(data_dir / "song_remote.json"))
    app.state.bible = _optional(app, "bible", lambda: BibleService(data_dir))
    install_bible(app.state.bible)
    if app.state.bible is not None:   # translation files are large: read them once, off the event loop
        bible = app.state.bible
        asyncio.get_running_loop().run_in_executor(None, lambda: (bible.library.list(), bible.translation()))
    app.state.program_templates = _optional(
        app, "program templates", lambda: ProgramTemplateStore(data_dir / "program_templates.json", shortcuts_by_id))
    app.state.program_pdf = _optional(
        app, "program PDF import", lambda: ProgramPdfStore(data_dir / "program_pdf.json"))
    camera_ptz = _optional(app, "camera pan/tilt", PanTiltControl)
    # One preset save per camera at a time (app/api/cameras.py), per event loop.
    app.state.camera_preset_locks = {}
    app.state.camera_ptz = camera_ptz
    # Desktop profiles shown or playing; stopped when the program moves on.
    app.state.shown_profiles = ShownProfiles()
    # The PC that showed a document last: paging goes there (app/documents.py).
    app.state.document_shown = None
    # What each display PC plays or shows, its last answer (app/media.py).
    app.state.media_pcs = MediaPcs()
    # What each display agent can show besides files (app/agent_features.py).
    app.state.agent_features = {}
    app.state.native_controls = _optional(
        app, "native controls", lambda: NativeControlService(data_dir / "native_control_state.json"))
    camera_program = None
    if app.state.native_controls is not None:
        # The stage light needs its frame resent every second (Art-Net).
        app.state.native_controls.start_keepalive()
        # The beamer starts un-hidden, and a hide remembered from the last run
        # is worthless after it restarted: like choosing "Unhide" in the
        # Beamerzustand selector, nothing is sent to the beamer.
        await app.state.native_controls.set_beamer_state(False)
        # Freeze likewise: live (the beamer starts live, and the operator
        # works from that); unknown only once a Freeze may or may not have
        # arrived (app/native_controls.py).
        await app.state.native_controls.set_beamer_frozen_state(False)
        log.info("Beamer: remembered state set to visible and live (service start)")
        camera_program = _optional(
            app, "program camera presets", lambda: device_camera_program(app.state.native_controls))
    app.state.camera_program = camera_program
    app.state.obs_status = ObsStatus()
    # OBS (re)connected: reload our Bible browser source once, in case it
    # failed to load before the service ran (always enabled, app/api/bible.py).
    app.state.background_tasks = set()

    def _obs_up() -> None:
        task = asyncio.get_running_loop().create_task(refresh_overlay(app.state, "OBS connected"))
        app.state.background_tasks.add(task)
        task.add_done_callback(app.state.background_tasks.discard)

    app.state.obs_status.on_up = _obs_up
    # Bible windows left open on display PCs by the last run: closed (best effort, in the background).
    if getattr(app.state, "bible", None) is not None and app.state.bible.agent_shown:
        left_over = asyncio.get_running_loop().create_task(hide_left_over(app.state))
        app.state.background_tasks.add(left_over)
        left_over.add_done_callback(app.state.background_tasks.discard)
    app.state.obs_status.on_down = lambda: obs_went_down(app.state)
    app.state.light_scenes = _optional(app, "light scenes", lambda: LightSceneStore(data_dir / "light_scenes.json"))
    app.state.names = _optional(app, "names", lambda: NameStore(data_dir / "display_names.json"))
    app.state.light_circuits = CircuitCache()
    app.state.light_last_scene = None  # id of the light scene applied last
    app.state.power_control = _optional(
        app, "power control", lambda: PowerControlStore(data_dir / "power_off_config.json"))
    app.state.target_pcs = _optional(
        app, "target PCs", lambda: TargetPcStore(data_dir / "target_pcs.json"))
    # The one Mission Spotlight folder; keys from before give theirs (logged).
    app.state.spotlight = _optional(
        app, "Mission Spotlight", lambda: SpotlightSettings(data_dir / "mission_spotlight.json"))
    if app.state.spotlight is not None:
        try:
            app.state.spotlight.migrate(app.state.cfg.desktop_display.profiles)
        except Exception:  # noqa: BLE001 - the keys keep their own folder
            log.exception("Mission Spotlight folder migration failed; the keys keep their own folder")
    # The old Playback / Übersetzung / Liedtext fields of program rows,
    # templates and shortcuts become Desktop steps (a file on a PC: through a
    # Desktop key on that PC), and a row's song its Liedtext step
    # (app/row_files.py); logged, only what is still to move.
    try:
        await migrate_stores(app.state)
    except Exception:  # noqa: BLE001 - the old values keep working
        log.exception("Desktop steps migration failed; the rows keep their fields as they are")
    # Bibeltext keys are gone: their monitors become Bible outputs, the keys
    # are deleted (after the rows' steps became "Bibeltext" above).
    try:
        await migrate_bible_keys(app.state)
    except Exception:  # noqa: BLE001 - the keys only do nothing
        log.exception("Moving the Bibeltext keys into the Bible outputs failed")
    app.state.companion_button_store = _optional(
        app, "control keys", lambda: CompanionButtonStore(data_dir / "companion_buttons.json", COMPANION_BUTTONS))
    # The Overall keys are gone (catalog v12): rows, templates and shortcuts
    # drop the steps that ran one (logged; idempotent).
    try:
        store = app.state.companion_button_store
        await remove_overall_references(app.state, store.removed_overall_keys if store is not None else ())
    except Exception:  # noqa: BLE001 - such a row only refuses to start
        log.exception("Removing Overall key steps failed; those rows refuse to start until edited")
    camera_streams = _optional(
        app, "cameras", lambda: CameraStreamStore(data_dir / "camera_streams.json"))
    camera_relay = _optional(app, "camera relay", lambda: MediaMTXRelay(data_dir))
    if camera_streams is not None and camera_relay is not None:
        try:
            relay_status = await camera_relay.configure(await camera_streams.relay_snapshot())
            if not relay_status["ready"]:
                logging.getLogger("mixer.camera_streams").warning(
                    "Camera relay unavailable: %s", relay_status["reason"]
                )
        except Exception as exc:  # noqa: BLE001 - cameras must never stop the mixer
            log.exception("camera relay could not start; the service runs without it")
            app.state.feature_errors["camera relay"] = f"{type(exc).__name__}: {exc}"
        else:
            camera_relay.start_supervision()
    app.state.camera_streams = camera_streams
    app.state.camera_relay = camera_relay

    log.info(
        "service up: build=%s mode=%s mixer=%s:%s max_channels=%s freshness=%s "
        "max_fader_age=%s max_mute_age=%s buses=%s groups=%s sending=%s",
        app.state.build_id,
        cfg.mixer.mode, cfg.mixer.ip, cfg.mixer.port, cfg.mixer.max_channels,
        cfg.safety.freshness_mode, cfg.safety.max_fader_age_seconds,
        cfg.safety.max_mute_age_seconds,
        [b.channel for b in cfg.mixer.buses], sorted(await groups.list()),
        "enabled" if controller.enabled else "DISABLED (panic, from before the restart)",
    )
    if app.state.feature_errors:
        log.error("features unavailable: %s", app.state.feature_errors)
    try:
        yield
    finally:
        if getattr(app.state, "songs", None) is not None:
            app.state.songs.close()   # the song screens' senders
        if camera_program is not None:
            camera_program.cancel()
        for task in list(getattr(app.state, "background_tasks", ())):
            task.cancel()
        if app.state.native_controls is not None:
            await app.state.native_controls.stop_keepalive()
        await asyncio.to_thread(close_obs_clients)
        try:
            await client.stop()
        finally:
            try:
                if camera_ptz is not None:
                    await camera_ptz.close()
            finally:
                if camera_relay is not None:
                    await camera_relay.stop()


_configure_logging()
app = FastAPI(title="Mixer Mute Service", version="0.1.0", lifespan=lifespan)
app.include_router(router)
app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="ui")


@app.exception_handler(RequestValidationError)
async def _invalid_request(request, exc: RequestValidationError):
    """Invalid bodies get the same answer shape as every other refusal (the
    page shows "reason"); FastAPI's "detail" list stays for API clients."""
    errors = exc.errors()
    first = errors[0] if errors else {}
    where = ".".join(str(part) for part in first.get("loc", ()) if part != "body")
    reason = f"{where}: {first.get('msg', 'invalid request')}" if where else first.get("msg", "invalid request")
    return JSONResponse({"ok": False, "reason": reason, "detail": jsonable_encoder(errors)}, status_code=422)


@app.middleware("http")
async def _guard(request, call_next):
    """No requests from other web sites (app/request_guard.py), and the
    phone remote's token nowhere but on its own paths."""
    cfg = getattr(request.app.state, "cfg", None)
    extra = cfg.server.allowed_hosts if cfg is not None else ()
    reason = refusal(request.method, request.headers, extra)
    # The phone remote's token opens its own paths only (app/song_remote.py).
    reason = reason or token_scope_refusal(request.url.path, request.headers)
    if reason is not None:
        log.warning("Refused %s %s: %s", request.method, request.url.path, reason)
        return JSONResponse({"ok": False, "reason": reason}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def _revalidate_ui(request, call_next):
    """Browsers (iPad Safari in particular) may otherwise keep showing an old
    UI after an update; make them check the page and its scripts and styles
    on every load (an unchanged file is answered with 304, no download)."""
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.endswith((".html", ".js", ".css")):
        response.headers["Cache-Control"] = "no-cache"
    return response


def main() -> None:
    import uvicorn

    cfg = load_config()
    uvicorn.run(
        "app.main:app",
        host=cfg.server.host,
        port=cfg.server.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
