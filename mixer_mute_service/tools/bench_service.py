"""How fast the service answers while three pages poll it, with fakes only.

    cd mixer_mute_service
    python -m tools.bench_service                          # all scenarios, 20 s each
    python -m tools.bench_service --scenario offline --seconds 30
    python -m tools.bench_service --json after.json        # keep the numbers
    python -m tools.bench_service --compare before.json after.json
    python -m tools.bench_service --scenario healthy --profile   # where the CPU goes

The service runs in a child process on 127.0.0.1 with the fake mixer, the fake
devices and the network guard of tools/run_local_test.py: no real device is
ever asked. This process plays three browsers: the polls of
app/static/js/main.js with their intervals (each starts again once its answer
is in), at most six connections each like a real browser, the Bible long-poll
included, plus the OBS overlay's long-poll. Every few seconds each presses a
channel key and moves the stage light.

Scenarios:
  healthy   every device answers at once
  slow      they answer, but late (Shellys 0.3 s, display agents 0.4 s, OBS 0.3 s),
            and the disk is busy: 60 ms for each flushed file (assumed, for a
            PC that records video; not measured on the real one)
  offline   Shellys and display agents hang until their timeout, OBS refuses
            after 2 s (what Windows does for a closed local port)

The service sees a 4 core PC (asyncio's shared thread pool has 8 threads
there), like the streaming PC. Times are as the page feels them: waiting for a
free connection included. CPU is that of the service process, fakes and probe
included, in percent of one core of THIS machine.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SCENARIOS = ("healthy", "slow", "offline")
BROWSERS = 3
CONNECTIONS = 6
PORT = 8797
MIXER_PORT = 16597
POOL_CPUS = 4
IDLE_SECONDS = 5.0
PROBE_SECONDS = 0.005
PRESSES = ("POST channel toggle", "POST stage light")


# ---- the service (child process) ----------------------------------------------------

def write_data(data: Path, port: int, mixer_port: int) -> None:
    """A Sunday-sized setup: 24 Desktop keys, 30 program rows, 12 groups."""
    import yaml

    profiles = {}
    kinds = (("image", "png"), ("file", "mp4"), ("audio", "mp3"), ("file", "pptx"))
    for n in range(24):
        kind, ext = kinds[n % 4]
        profiles[f"key-{n}"] = {
            "title": f"Taste {n}", "kind": kind, "path": f"I:\\Beispiel\\Ordner {n}\\Datei {n}.{ext}",
            "target_ip": ("192.168.188.11", "192.168.188.20", "192.168.188.21")[n % 3]}
    config = {
        "mixer": {"ip": "127.0.0.1", "port": mixer_port, "max_channels": 16, "mode": "direct"},
        "safety": {"freshness_mode": "latest"},
        "server": {"host": "127.0.0.1", "port": port},
        "desktop_display": {"enabled": True, "profiles": profiles},
        "groups": {f"Gruppe {n}": {"channels": [1 + n, 2 + n, 3 + n]} for n in range(12)},
    }
    (data / "config.yaml").write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
    rows = [{"id": f"row{n:02d}", "time": f"{9 + n // 10:02d}:{n % 10 * 5:02d}", "title": f"Programmpunkt {n}",
             "person": f"Person {n % 7}", "group": f"Gruppe {n % 12}",
             "desktop": [f"key-{(n + k) % 24}" for k in range(3)]} for n in range(30)]
    (data / "program_items.json").write_text(json.dumps(rows), encoding="utf-8")
    (data / "channel_colors.json").write_text(json.dumps({str(n): "green" for n in range(1, 9)}), encoding="utf-8")


def slow_down(fakes, scenario: str) -> None:
    import app.display_agent as display_agent
    import app.native_controls as native

    if scenario == "slow":
        fakes.shelly_delay = 0.3
        os.fsync = lambda _fd: time.sleep(0.06)
        agent, batch = display_agent._post, native._obs_batch
        display_agent._post = lambda *a, **k: (time.sleep(0.4), agent(*a, **k))[1]
        native._obs_batch = lambda *a, **k: (time.sleep(0.3), batch(*a, **k))[1]
    elif scenario == "offline":
        fakes.dead_hosts = set(native.SHELLY_HOSTS.values())
        fakes.dead_agents = {"192.168.188.11", "192.168.188.20", "192.168.188.21"}

        def refused(*_args, **_kwargs):
            time.sleep(2.0)
            raise native.NativeControlError("OBS WebSocket unavailable")
        native._obs_batch = native._obs_request = refused


class Probe:
    """Event-loop lag, busy threads and CPU of the service, from the inside."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.lags, self.busy, self.queued = [], [], []
        self.cpu, self.wall = time.process_time(), time.perf_counter()

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            before = time.perf_counter()
            await asyncio.sleep(PROBE_SECONDS)
            self.lags.append(max(0.0, time.perf_counter() - before - PROBE_SECONDS))
            pool = getattr(loop, "_default_executor", None)
            if pool is not None:
                self.busy.append(len(pool._threads) - pool._idle_semaphore._value)
                self.queued.append(pool._work_queue.qsize())

    def report(self) -> dict:
        lags = sorted(self.lags) or [0.0]
        wall = time.perf_counter() - self.wall
        return {"cpu_percent": round(100 * (time.process_time() - self.cpu) / wall, 2),
                "loop_lag_p99_ms": round(1000 * lags[int(len(lags) * 0.99)], 2),
                "loop_lag_max_ms": round(1000 * lags[-1], 2),
                "loop_blocks_over_20ms": sum(lag > 0.02 for lag in lags),
                "shared_pool_busy_avg": round(sum(self.busy) / max(1, len(self.busy)), 2),
                "shared_pool_busy_max": max(self.busy, default=0),
                "shared_pool_queued_max": max(self.queued, default=0),
                "threads": threading.active_count()}


def serve(scenario: str, data: Path, port: int, mixer_port: int) -> None:
    os.cpu_count = lambda: POOL_CPUS
    if hasattr(os, "process_cpu_count"):
        os.process_cpu_count = lambda: POOL_CPUS
    from tools import run_local_test   # installs the network guard first

    write_data(data, port, mixer_port)
    os.environ["MIXER_CONFIG"] = str(data / "config.yaml")
    os.environ["DESKTOP_AGENT_TOKEN"] = "local-test"
    os.environ["MIXER_LOG_LEVEL"] = "INFO"
    os.environ["MIXER_BUILD_ID"] = "bench"
    fakes = run_local_test.install_fakes()
    slow_down(fakes, scenario)
    run_local_test.start_fake_mixer(mixer_port)

    import uvicorn
    from fastapi import APIRouter

    import app.main as service

    app = service.app
    options = getattr(service, "SERVER_OPTIONS", {"log_level": "info"})   # those of the Windows service
    probe, router = Probe(), APIRouter(prefix="/_bench", include_in_schema=False)
    state: dict = {}

    @router.post("/start")
    async def start(profile: bool = False):
        state.setdefault("task", asyncio.create_task(probe.run()))
        if profile:
            import cProfile
            state["profile"] = cProfile.Profile()
            state["profile"].enable()
        probe.reset()
        return {"ok": True}

    @router.post("/report")
    async def report():
        answer = probe.report()
        if "profile" in state:
            import io
            import pstats
            state["profile"].disable()
            text = io.StringIO()
            pstats.Stats(state.pop("profile"), stream=text).sort_stats("tottime").print_stats(45)
            answer["profile"] = text.getvalue()
        return answer

    run_local_test.mount_fake_router(app, router)
    # As the Windows service: no uvloop there.
    uvicorn.run(app, host="127.0.0.1", port=port, loop="asyncio", **options)


# ---- the browsers (this process) ----------------------------------------------------

class Browser:
    """HTTP/1.1 with at most six connections, kept open; requests queue."""

    HEADERS = ("Accept: */*\r\nAccept-Encoding: gzip, deflate\r\nAccept-Language: de-DE,de;q=0.9,en;q=0.8\r\n"
               "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
               "Chrome/143.0.0.0 Safari/537.36\r\nSec-Fetch-Site: same-origin\r\nSec-Fetch-Mode: cors\r\n"
               "Sec-Fetch-Dest: empty\r\nReferer: http://127.0.0.1/\r\n")

    def __init__(self, port: int, times: dict) -> None:
        self.port, self.times = port, times
        self.free: asyncio.LifoQueue = asyncio.LifoQueue()
        for _ in range(CONNECTIONS):
            self.free.put_nowait(None)
        self.bytes = self.reconnects = 0
        self.cache: dict = {}   # path -> (etag, body), as the browser's own cache
        self.kept: dict = {}    # path -> body, answers marked "immutable": not asked again

    async def request(self, method: str, path: str, body=None, name=None, keep: bool = True):
        if method == "GET" and path in self.kept:
            return 200, self.kept[path]
        begun = time.perf_counter()
        connection = await self.free.get()
        try:
            if connection is None:
                connection = await asyncio.open_connection("127.0.0.1", self.port, limit=1 << 22)
            reader, writer = connection
            payload = b"" if body is None else json.dumps(body).encode()
            head = f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n{self.HEADERS}"
            if method == "GET" and path in self.cache:
                head += f"If-None-Match: {self.cache[path][0]}\r\n"
            if method != "GET":
                head += (f"Origin: http://127.0.0.1:{self.port}\r\nContent-Type: application/json\r\n"
                         f"Content-Length: {len(payload)}\r\n")
            message = head.encode() + b"\r\n" + payload
            try:
                writer.write(message)
                raw = await reader.readuntil(b"\r\n\r\n")
            except (asyncio.IncompleteReadError, ConnectionError) as exc:
                if getattr(exc, "partial", b""):
                    raise
                # The service closed this idle connection meanwhile: a new one, as a browser does.
                writer.close()
                self.reconnects += 1
                connection = reader, writer = await asyncio.open_connection("127.0.0.1", self.port, limit=1 << 22)
                writer.write(message)
                raw = await reader.readuntil(b"\r\n\r\n")
            lines = raw.decode("latin-1").split("\r\n")
            status = int(lines[0].split(" ")[1])
            headers = {k.lower(): v for k, v in (line.split(": ", 1) for line in lines[1:] if ": " in line)}
            data = await reader.readexactly(int(headers.get("content-length", 0)))
            self.bytes += len(data)
            if headers.get("connection", "").lower() == "close":
                writer.close()
                connection = None
        except BaseException:
            if connection is not None:
                connection[1].close()
            connection = None
            raise
        finally:
            self.free.put_nowait(connection)
        if keep:
            self.times.setdefault(name or f"{method} {path.split('?')[0]}", []).append(time.perf_counter() - begun)
        if method == "GET" and status == 304:
            data = self.cache[path][1]
        elif method == "GET" and "etag" in headers:
            self.cache[path] = (headers["etag"], data)
        if method == "GET" and "immutable" in headers.get("cache-control", ""):
            self.kept[path] = data
        return status, data

    async def get(self, path: str, **kwargs):
        status, data = await self.request("GET", path, **kwargs)
        return json.loads(data) if status in (200, 304) else None


async def page(browser: Browser, index: int) -> None:
    """The polls of app/static/js/main.js, all sections open."""
    get = browser.get

    async def poll(work, seconds: float) -> None:
        while True:
            await work()
            await asyncio.sleep(seconds)

    slow_at = [0.0]

    async def refresh():
        paths = ["/health", "/state"]
        if time.perf_counter() - slow_at[0] >= 5:
            slow_at[0] = time.perf_counter()
            paths += ["/desktop/profiles", "/camera-streams", "/beamer/state", "/power/off-config"]
        await asyncio.gather(*(get(path) for path in paths))

    async def program():
        await asyncio.gather(get("/program/items"), get("/program/status"))

    async def groups():
        await get("/groups")
        await get("/group-presets")

    async def media():
        while True:
            answer = await get("/media")
            await asyncio.sleep(1.0 if answer and answer["media"] else 4.0)

    async def bible():
        version = None
        while True:
            answer = await get("/bible/live" + ("" if version is None else f"?after={version}"),
                               name="GET /bible/live (long-poll)", keep=False)
            version = answer["version"]

    async def presses():
        await asyncio.sleep(1 + index)
        level = 40
        while True:
            await browser.request("POST", f"/channels/{3 + index}/toggle", name=PRESSES[0])
            level = 100 - level
            await browser.request("POST", "/lights/stage", {"zones": {"left": level}, "fade": False}, name=PRESSES[1])
            await asyncio.sleep(3)

    await asyncio.sleep(0.31 * index)   # the pages were not opened in the same instant
    await asyncio.gather(
        poll(refresh, 1), poll(program, 5), poll(lambda: get("/program/status"), 1.5),
        poll(lambda: get("/songs/live"), 1.5), poll(groups, 5), poll(lambda: get("/obs/status"), 1.5),
        poll(lambda: get("/update/status"), 30), poll(lambda: get("/channel-colors"), 5),
        poll(lambda: get("/channel-views"), 10), poll(lambda: get("/lights"), 3), media(), bible(), presses())


async def load_page(port: int, build: str = "bench") -> float:
    """Seconds for the page's files, over a browser's six connections, the
    second time it is opened (the browser cache filled by the first)."""
    browser = Browser(port, {})
    _, html = await browser.request("GET", "/", keep=False)
    files = re.findall(r'(?:src|href)="((?:js|css)/[^"]+)"', html.decode("utf-8"))
    paths = ["/"] + ["/" + name.replace("__BUILD_ID__", build) for name in files]
    for _ in range(2):
        begun = time.perf_counter()
        await asyncio.gather(*(browser.request("GET", path, keep=False) for path in paths))
    return time.perf_counter() - begun


def percentile(values: list, share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * share))]


async def play(scenario: str, seconds: float, port: int, profile: bool) -> dict:
    times: dict = {}
    control = Browser(port, {})
    for _ in range(200):
        try:
            if await control.get("/health", keep=False):
                break
        except OSError:
            await asyncio.sleep(0.1)
    else:
        raise RuntimeError("the service did not start")
    await asyncio.sleep(1.0)   # the first state dump
    page_seconds = await load_page(port)
    if scenario != "offline":  # something plays: the media dock asks every second
        await control.request("POST", "/desktop/key-2/audio/play", keep=False)
    # First without a page: what the service (and this probe) uses anyway.
    await control.request("POST", "/_bench/start", keep=False)
    await asyncio.sleep(IDLE_SECONDS)
    idle = json.loads((await control.request("POST", "/_bench/report", keep=False))[1])["cpu_percent"]
    await control.request("POST", f"/_bench/start?profile={'true' if profile else 'false'}", keep=False)
    browsers = [Browser(port, times) for _ in range(BROWSERS)]
    overlay = Browser(port, {})

    async def overlay_poll():
        version = (await overlay.get("/bible/live"))["version"]
        while True:
            version = (await overlay.get(f"/bible/live?after={version}"))["version"]
    tasks = [asyncio.create_task(page(b, n)) for n, b in enumerate(browsers)] + [asyncio.create_task(overlay_poll())]
    done, _ = await asyncio.wait(tasks, timeout=seconds, return_when=asyncio.FIRST_EXCEPTION)
    for task in done:
        task.result()   # a page that failed: shown, not hidden
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    _, report = await control.request("POST", "/_bench/report", keep=False)
    endpoints = {name: {"n": len(v), "median_ms": round(1000 * percentile(v, 0.5), 1),
                        "p95_ms": round(1000 * percentile(v, 0.95), 1), "max_ms": round(1000 * max(v), 1),
                        "over_20ms": sum(value > 0.02 for value in v)}
                 for name, v in sorted(times.items())}
    return {"endpoints": endpoints, "service": {"cpu_percent_without_pages": idle, **json.loads(report)},
            "page_files_ms": round(1000 * page_seconds, 1),
            "kbytes_per_second": round(sum(b.bytes for b in browsers) / seconds / 1024, 1),
            "reconnects": sum(b.reconnects for b in browsers),
            "requests_per_second": round(sum(map(len, times.values())) / seconds, 1)}


def run_scenario(scenario: str, seconds: float, port: int, mixer_port: int, profile: bool) -> dict:
    data = Path(tempfile.mkdtemp(prefix="mixer-bench-"))
    log = (data / "service.log").open("wb")
    child = subprocess.Popen([sys.executable, "-m", "tools.bench_service", "--serve", scenario, "--data", str(data),
                              "--port", str(port), "--mixer-port", str(mixer_port)],
                             cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    try:
        return asyncio.run(play(scenario, seconds, port, profile))
    except BaseException:
        log.flush()
        print((data / "service.log").read_text(encoding="utf-8", errors="replace")[-4000:], file=sys.stderr)
        raise
    finally:
        child.terminate()
        try:
            child.wait(10)
        except subprocess.TimeoutExpired:
            child.kill()
        log.close()
        shutil.rmtree(data, ignore_errors=True)


def show(result: dict) -> None:
    for scenario, run in result.items():
        service = dict(run["service"])
        profile = service.pop("profile", None)
        print(f"\n== {scenario}: {run['requests_per_second']} requests/s, {run['kbytes_per_second']} KB/s, "
              f"{run['reconnects']} reconnects, page files again {run['page_files_ms']} ms")
        print("   " + ", ".join(f"{k} {v}" for k, v in service.items()))
        print(f"   {'endpoint':34}{'n':>5}{'median':>10}{'p95':>10}{'max':>10}  ms")
        for name, t in run["endpoints"].items():
            print(f"   {name:34}{t['n']:>5}{t['median_ms']:>10}{t['p95_ms']:>10}{t['max_ms']:>10}")
        if profile:
            print(profile)


def compare(before: dict, after: dict) -> None:
    for scenario in before:
        if scenario not in after:
            continue
        old, new = before[scenario], after[scenario]
        print(f"\n### {scenario}\n\n| | before | after |\n|---|---:|---:|")
        for key in ("cpu_percent_without_pages", "cpu_percent", "loop_lag_p99_ms", "loop_lag_max_ms", "loop_blocks_over_20ms",
                    "shared_pool_busy_avg", "shared_pool_busy_max", "shared_pool_queued_max"):
            print(f"| {key} | {old['service'].get(key)} | {new['service'].get(key)} |")
        print("| polls answered in over 20 ms | " + " | ".join(
            f"{sum(t['over_20ms'] for n, t in run['endpoints'].items() if n.startswith('GET'))} of "
            f"{sum(t['n'] for n, t in run['endpoints'].items() if n.startswith('GET'))}" for run in (old, new)) + " |")
        for key in ("page_files_ms", "kbytes_per_second", "reconnects"):
            print(f"| {key} | {old[key]} | {new[key]} |")
        print("\n| ms (median / p95) | before | after |\n|---|---:|---:|")
        for name, t in old["endpoints"].items():
            u = new["endpoints"].get(name)
            print(f"| {name} | {t['median_ms']} / {t['p95_ms']} | "
                  f"{'-' if u is None else str(u['median_ms']) + ' / ' + str(u['p95_ms'])} |")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scenario", choices=SCENARIOS + ("all",), default="all")
    parser.add_argument("--seconds", type=float, default=20.0)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--mixer-port", type=int, default=MIXER_PORT)
    parser.add_argument("--json", type=Path, help="write the numbers to this file")
    parser.add_argument("--profile", action="store_true", help="cProfile of the event loop's thread (slows it down)")
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("BEFORE", "AFTER"), help="two --json files as tables")
    parser.add_argument("--serve", choices=SCENARIOS, help=argparse.SUPPRESS)
    parser.add_argument("--data", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.compare:
        compare(*(json.loads(path.read_text(encoding="utf-8")) for path in args.compare))
        return
    if args.serve:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
        serve(args.serve, args.data, args.port, args.mixer_port)
        return
    scenarios = SCENARIOS if args.scenario == "all" else (args.scenario,)
    result = {name: run_scenario(name, args.seconds, args.port, args.mixer_port, args.profile) for name in scenarios}
    show(result)
    if args.json:
        args.json.write_text(json.dumps(result, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
