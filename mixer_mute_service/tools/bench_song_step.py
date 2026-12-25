"""How long a press of Weiter takes until the slide is on the screen.

    cd mixer_mute_service
    python -m tools.bench_song_step                 # quiet, loaded and jammed run
    python -m tools.bench_song_step --runs quiet --presses 100
    python -m tools.bench_song_step --tk            # real Tk drawing (windows pop up)

Fakes only, nothing leaves this PC: the network guard of the tests is
installed, and the display PCs' LAN addresses are led to agents on loopback.
What is real: the service (app.main over HTTP, asyncio loop as on Windows),
its display agent client, and the display agent's own HTTP handler and
request queue (desktop_agent/show_image_agent.py), each agent in a process of
its own. The drawing is a stand-in unless --tk is given.

Per press, all times from the moment the page asks for the step:

    sent      the request left the page (a browser has six connections per
              server: with all of them busy a press waits here)
    received  the agent has the request
    drawn     the slide is drawn on the healthy screen
    answer    the page has the service's answer

Runs:

    quiet     one healthy song screen, one page open
    loaded    a second song screen that answers after 0.6 s, a display PC, OBS
              and a room light that do not answer, two pages polling
    jammed    as quiet, with every worker thread the service shares between
              its features held by calls that do not come back

The numbers are for comparing two versions on one machine; the real PCs have
Windows timers and a real network.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import queue
import random
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tests  # noqa: E402,F401  (installs the network guard)

TOKEN = "bench"
HEALTHY, SLOW, DEAD = "192.168.188.11", "192.168.188.20", "192.168.188.21"
AGENT_PORT = 8766
SLIDES = 40
BROWSER_CONNECTIONS = 6   # per server, HTTP/1.1, every browser


# -- the display agent, in a process of its own ----------------------------------

class HeadlessRoot:
    """after() and events of a Tk root without a window. Only what the
    agent's request queue uses; event_generate may come from any thread."""

    def __init__(self) -> None:
        self.wake = threading.Condition()
        self.timers: list = []
        self.events: list = []
        self.bound: dict = {}

    def after(self, ms, function=None, *args):
        with self.wake:
            self.timers.append((time.perf_counter() + ms / 1000, len(self.timers), function, args))
            self.wake.notify()

    def after_idle(self, function, *args):
        self.after(0, function, *args)

    def bind(self, sequence, function, add=None):
        self.bound[sequence] = function

    def event_generate(self, sequence, **_options):
        with self.wake:
            self.events.append(sequence)
            self.wake.notify()

    def mainloop(self):
        while True:
            with self.wake:
                while not self.events:
                    now = time.perf_counter()
                    due = [timer for timer in self.timers if timer[0] <= now]
                    if due:
                        break
                    self.wake.wait(min((timer[0] for timer in self.timers), default=now + 1) - now)
                events, self.events = self.events, []
                due = [timer for timer in self.timers if timer[0] <= time.perf_counter()]
                self.timers = [timer for timer in self.timers if timer not in due]
            for sequence in events:
                if sequence in self.bound:
                    self.bound[sequence](None)
            for _at, _n, function, args in sorted(due, key=lambda timer: timer[:2]):
                function(*args)


def agent_main(port: int, delay: float, real_tk: bool) -> None:
    """The real handler and queue; reports what it received and drew on stdout."""
    os.environ["DESKTOP_AGENT_TOKEN"] = TOKEN
    from desktop_agent import show_image_agent as agent

    say_lock = threading.Lock()

    def say(what: str, body: dict) -> None:
        with say_lock:
            print(json.dumps([what, time.perf_counter(), body.get("text", ""), body.get("action")]), flush=True)

    size = (1920, 1080)
    agent._monitors = lambda: [((n * size[0], 0, (n + 1) * size[0], size[1]),) * 2 + (f"M{n}", n) for n in range(2)]
    agent.cached_tools = dict
    agent.prefetch_sources = lambda _sources: None

    class Handler(agent.DisplayHandler):
        def log_message(self, *_args):
            pass

    real_put = agent.requests.put

    def put(body, *args, **kwargs):
        if body.get("kind") == "song":
            say("received", body)
        real_put(body, *args, **kwargs)

    agent.requests.put = put
    real_window = agent._song_window

    def song_window(monitor, fullscreen):
        # Called while the answer is made: a slow PC.
        if delay and threading.current_thread() is not threading.main_thread():
            time.sleep(delay)
        return real_window(monitor, fullscreen)

    agent._song_window = song_window
    if real_tk:
        root, label, canvas = agent.create_root()
        agent._song_window_kept = lambda *_args: True
        agent._place_song_window = lambda *_args: None
        agent._keeps_style = lambda *_args: True
        real_show = agent._show_song

        def show(root, canvas, body):
            real_show(root, canvas, body)
            canvas.update_idletasks()   # painted, not only queued
            say("drawn", body)
    else:
        root = HeadlessRoot()
        label = canvas = None
        agent._measure_chars = lambda _font, chars: [60] * len(chars)

        def show(_root, _canvas, body):
            say("drawn", body)
    agent._show_song = show
    if hasattr(agent, "start_draining"):
        agent.start_draining(root, label, canvas)
    else:   # before the agent woke its Tk thread
        root.after(100, agent.drain_requests, root, label, canvas)
    server_class = getattr(agent, "AgentServer", agent.ThreadingHTTPServer)
    server = server_class(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=lambda: (sys.stdin.read(), os._exit(0)), daemon=True).start()   # ends with the bench
    print(json.dumps(["ready", 0, "", ""]), flush=True)
    root.mainloop()


class Agent:
    def __init__(self, delay: float = 0.0, real_tk: bool = False) -> None:
        self.port = free_port()
        self.seen: dict = {}
        self.changed = threading.Condition()
        self.process = subprocess.Popen(
            [sys.executable, "-m", "tools.bench_song_step", "--agent", str(self.port), "--delay", str(delay)]
            + (["--tk"] if real_tk else []),
            cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.ready = threading.Event()
        threading.Thread(target=self._read, daemon=True).start()
        if not self.ready.wait(20):
            raise RuntimeError("the display agent did not start")

    def _read(self) -> None:
        for line in self.process.stdout:
            what, at, text, _action = json.loads(line)
            if what == "ready":
                self.ready.set()
                continue
            with self.changed:
                self.seen[(what, text)] = at
                self.changed.notify_all()

    def wait(self, what: str, text: str, after: float, timeout: float = 2.0):
        """When the agent last did ``what`` with this slide since ``after``; None: never."""
        end = time.perf_counter() + timeout
        with self.changed:
            while True:
                at = self.seen.get((what, text))
                if at is not None and at >= after:
                    return at
                left = end - time.perf_counter()
                if left <= 0:
                    return None
                self.changed.wait(left)

    def close(self) -> None:
        self.process.stdin.close()
        self.process.wait(10)


# -- the network of the bench ----------------------------------------------------

def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def lead_to(agents: dict) -> None:
    """Connections to a display PC go to its agent here; a PC without one is
    off: the connection attempt hangs until the caller's timeout."""
    guarded = socket.socket.connect

    def connect(self, address, *args):
        if isinstance(address, tuple) and address[1] == AGENT_PORT and not address[0].startswith("127."):
            if address[0] not in agents:
                time.sleep(self.gettimeout() or 21.0)
                raise TimeoutError("fake display PC is off")
            address = ("127.0.0.1", agents[address[0]].port)
        return guarded(self, address, *args)

    socket.socket.connect = connect


class Page:
    """An open page as the server sees it: six connections, first come first
    served, and the polls of js/main.js."""

    POLLS = [
        (1.0, ["/health", "/state"]), (5.0, ["/desktop/profiles", "/camera-streams", "/beamer/state",
                                             "/power/off-config"]),
        (5.0, ["/program/items", "/program/status"]), (5.0, ["/groups"]), (1.5, ["/obs/status"]),
        (1.5, ["/program/status"]), (1.0, ["/media"]), (1.5, ["/songs/live"]), (3.0, ["/lights"]),
        (5.0, ["/channel-colors"]), (10.0, ["/channel-views"]),
    ]

    def __init__(self, port: int) -> None:
        self.port = port
        self.jobs: queue.Queue = queue.Queue()
        self.stopped = threading.Event()
        for _ in range(BROWSER_CONNECTIONS):
            threading.Thread(target=self._connection, daemon=True).start()
        for period, paths in self.POLLS:
            threading.Thread(target=self._poll, args=(period, paths), daemon=True).start()
        threading.Thread(target=self._long_poll, daemon=True).start()

    def _connection(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        while not self.stopped.is_set():
            method, path, body, done = self.jobs.get()
            sent = time.perf_counter()
            for attempt in (1, 2):
                try:
                    conn.request(method, path, body=json.dumps(body) if body is not None else None,
                                 headers={"Content-Type": "application/json"} if body is not None else {})
                    response = conn.getresponse()
                    raw = response.read()
                    done.put((sent, time.perf_counter(), response.status, raw))
                    break
                except (OSError, http.client.HTTPException) as exc:
                    conn.close()
                    if attempt == 2:
                        done.put((sent, time.perf_counter(), 0, str(exc).encode()))

    def ask(self, method: str, path: str, body=None):
        """(asked, sent, answered, status, data)"""
        done: queue.Queue = queue.Queue()
        asked = time.perf_counter()
        self.jobs.put((method, path, body, done))
        sent, answered, status, raw = done.get()
        try:
            data = json.loads(raw)
        except ValueError:
            data = {}
        return asked, sent, answered, status, data

    def _poll(self, period: float, paths: list) -> None:
        while not self.stopped.is_set():
            waits = [threading.Thread(target=self.ask, args=("GET", path), daemon=True) for path in paths]
            for wait in waits:
                wait.start()
            for wait in waits:
                wait.join()
            self.stopped.wait(period)

    def _long_poll(self) -> None:
        version = None
        while not self.stopped.is_set():
            *_, status, data = self.ask("GET", "/bible/live" + (f"?after={version}" if version is not None else ""))
            version = data.get("version") if status == 200 else None
            if status != 200:
                self.stopped.wait(5)


def install_devices(loaded: bool):
    """The devices of tools/run_local_test, except that the display agents
    are asked over HTTP (the real client). loaded: OBS and a Shelly hang."""
    import app.display_agent as display_agent
    import app.native_controls as native
    from tools.run_local_test import install_fakes

    real_post = display_agent._post
    fakes = install_fakes()
    display_agent._post = real_post
    if loaded:
        fakes.dead_hosts = {native.SHELLY_HOSTS["light-front"]}

        def obs_off(*_args, **_kwargs):
            time.sleep(native.OBS_TIMEOUT_SECONDS)
            raise native.NativeControlError("OBS did not answer (bench)")

        native._obs_request = native._obs_batch = obs_off
    return fakes


# -- one run ---------------------------------------------------------------------

CONFIG = """\
mixer: {{ip: 127.0.0.1, port: 9, max_channels: 16}}
server: {{host: 127.0.0.1, port: {port}}}
desktop_display:
  enabled: true
  profiles:
    bild: {{title: Bild, kind: image, path: 'C:\\Bild.png', target_ip: {healthy}}}
    musik: {{title: Musik, kind: audio, path: 'C:\\Musik.mp3', target_ip: {slow}}}
    aus: {{title: Aus, kind: image, path: 'C:\\Aus.png', target_ip: {dead}}}
"""


def write_data(folder: Path, port: int, screens: list, dead: bool) -> None:
    config = CONFIG.format(port=port, healthy=HEALTHY, slow=SLOW if len(screens) > 1 else HEALTHY,
                           dead=DEAD if dead else HEALTHY)
    (folder / "config.yaml").write_text(config, encoding="utf-8")
    verses = [{"key": str(n + 1), "text": "\n".join(
        [f"Strophe {n + 1} im Messlauf", "eine zweite Zeile mit etwas Text,", "die dritte Zeile, auch nicht kurz,",
         "und eine vierte zum Schluss."])} for n in range(SLIDES)]
    song = {"title": "Messlied", "copyright": "Bench", "books": [], "slides": verses}
    (folder / "song_library.json").write_text(json.dumps({"loaded_at": 1, "songs": {"mess.foil": song}}), "utf-8")
    (folder / "song_display.json").write_text(json.dumps({
        "target_ip": HEALTHY, "title_slide": False, "targets": [{"ip": ip, "monitor": 1} for ip in screens]}), "utf-8")


def serve(port: int, folder: Path):
    os.environ.update(MIXER_CONFIG=str(folder / "config.yaml"), DESKTOP_AGENT_TOKEN=TOKEN)
    import logging

    import uvicorn
    from app.main import app
    logging.getLogger().setLevel(logging.CRITICAL)
    logging.getLogger("mixer").setLevel(logging.CRITICAL)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="critical", loop="asyncio"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
        if not thread.is_alive():
            raise RuntimeError("the service did not start")
    return server, thread, app


def run(name: str, presses: int, pause: float, real_tk: bool) -> dict:
    loaded, jammed = name == "loaded", name == "jammed"
    if jammed:
        presses = min(presses, 12)   # a lost press takes its whole timeout
    agents = {HEALTHY: Agent(real_tk=real_tk)}
    if loaded:
        agents[SLOW] = Agent(delay=0.6)
    lead_to(agents)
    install_devices(loaded)
    port = free_port()
    with tempfile.TemporaryDirectory(prefix="bench_song_") as name_:
        folder = Path(name_)
        write_data(folder, port, list(agents), loaded)
        server, thread, app = serve(port, folder)
        pages = [Page(port) for _ in range(2 if loaded else 1)]
        page = pages[0]
        *_, status, row = page.ask("POST", "/program/items", {"title": "Messlied", "time": "10:00", "song": "mess.foil"})
        if status not in (200, 201):
            raise RuntimeError(f"program row refused: {status} {row}")
        row_id = row["item"]["id"]
        *_, status, played = page.ask("POST", f"/program/items/{row_id}/play")
        if status != 200:
            raise RuntimeError(f"row did not start: {status} {played}")
        release = threading.Event()
        if jammed:
            loop = next(iter(app.state.songs.senders.values())).task.get_loop()
            for _ in range(64):
                loop.call_soon_threadsafe(lambda: loop.run_in_executor(None, release.wait, 60))
            time.sleep(0.2)
        time.sleep(2.0)   # the pages' first polls
        samples = {key: [] for key in ("sent", "received", "drawn", "answer")}
        lost = 0
        slide = 0
        for _ in range(presses):
            if slide >= SLIDES - 1:
                page.ask("POST", "/songs/show", {"song_id": "mess.foil", "slide": 0})
                slide = 0
                time.sleep(0.3)
            asked, sent, answered, status, data = page.ask(
                "POST", "/program/next", {"expected_step": f"song:mess.foil:{slide}:0"})
            samples["sent"].append(sent - asked)
            samples["answer"].append(answered - asked)
            if status == 502:   # no screen took it: the song stays where it was
                lost += 1
                continue
            if status != 200:
                raise RuntimeError(f"step refused: {status} {data}")
            slide += 1
            text = f"Strophe {slide + 1} im Messlauf\neine zweite Zeile mit etwas Text,\n" \
                   "die dritte Zeile, auch nicht kurz,\nund eine vierte zum Schluss."
            received, drawn = (agents[HEALTHY].wait(what, text, asked) for what in ("received", "drawn"))
            if drawn is None:
                lost += 1
            else:
                samples["received"].append(received - asked)
                samples["drawn"].append(drawn - asked)
            time.sleep(pause * random.uniform(0.6, 1.4))
        release.set()
        for open_page in pages:
            open_page.stopped.set()
        server.should_exit = True
        thread.join(5)
    for agent in agents.values():
        agent.close()
    return {"run": name, "presses": presses, "lost": lost,
            **{key: [round(statistics.median(values) * 1000, 1), round(p95(values) * 1000, 1)] if values else None
               for key, values in samples.items()}}


def p95(values: list) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))]


def main() -> None:
    parser = argparse.ArgumentParser(description="Time from Weiter to the slide on the screen (fakes only).")
    parser.add_argument("--runs", default="quiet,loaded,jammed")
    parser.add_argument("--presses", type=int, default=50)
    parser.add_argument("--pause", type=float, default=0.35, metavar="SECONDS", help="between two presses (varied)")
    parser.add_argument("--cores", type=int, default=8, help="as if the PC had this many (sizes the shared threads)")
    parser.add_argument("--tk", action="store_true", help="draw in a real Tk window")
    parser.add_argument("--json", action="store_true", help="print one JSON line per run only")
    parser.add_argument("--agent", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--delay", type=float, default=0.0, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.agent:
        agent_main(args.agent, args.delay, args.tk)
        return
    names = [name for name in args.runs.split(",") if name]
    if len(names) > 1:   # a process per run: each starts fresh
        # Side by side: each run is idle nearly all of the time.
        started = [subprocess.Popen([sys.executable, "-m", "tools.bench_song_step", "--runs", name, "--json",
                                     "--presses", str(args.presses), "--pause", str(args.pause),
                                     "--cores", str(args.cores)] + (["--tk"] if args.tk else []),
                                    cwd=ROOT, stdout=subprocess.PIPE, text=True) for name in names]
        rows = []
        for name, process in zip(names, started):
            output, _ = process.communicate()
            if process.returncode:
                sys.exit(f"run {name} failed")
            rows.append(json.loads(output.splitlines()[-1]))
    else:
        os.cpu_count = lambda: args.cores
        if hasattr(os, "process_cpu_count"):
            os.process_cpu_count = lambda: args.cores
        try:
            rows = [run(names[0], args.presses, args.pause, args.tk)]
        except Exception:  # noqa: BLE001 - said, then out: threads held by the fakes must not keep it alive
            traceback.print_exc()
            os._exit(1)
    if args.json:
        print(json.dumps(rows[0] if len(rows) == 1 else rows), flush=True)
        os._exit(0)   # worker threads still waiting for the fakes that never answer
    print(f"{'ms (median / p95)':<18}" + "".join(f"{key:>18}" for key in ("sent", "received", "drawn", "answer")) + "   lost")
    for row in rows:
        cells = "".join(f"{(f'{row[key][0]} / {row[key][1]}' if row[key] else '-'):>18}"
                        for key in ("sent", "received", "drawn", "answer"))
        print(f"{row['run']:<18}{cells}   {row['lost']}/{row['presses']}")
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
