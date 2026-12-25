"""What the page does between a press on Weiter and the painted preview.

    cd mixer_mute_service
    python -m tools.run_local_test --port 8774 --mixer-port 16574 --data DIR     # in another terminal
    python -m tools.bench_song_page http://127.0.0.1:8774 [--throttle 6] [--presses 24] [--latency 0] [--json]

Drives the installed Google Chrome (headless, a profile of its own) over its
debugging port, with a slowed-down CPU: a real mouse press on the dock's
Weiter key, then the time until the changed preview was painted, for the
song dock and for the Liedanzeige (both open). Only for a service of
tools.run_local_test: the address must be loopback. It fills that service
with a small program first.

  key      press -> the page's click handler begins (waits for whatever runs)
  sent     press -> the step's request is given to the browser
  dock     press -> the dock's preview painted with the new slide
  section  press -> the Liedanzeige's preview painted
  busy     what the main thread worked in the 500 ms after the press
Then which functions that time went to, per press (own and called ones).
"""

from __future__ import annotations

import argparse
import itertools
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

CHROMES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
           r"C:\Program Files\Google\Chrome\Application\chrome.exe", "google-chrome", "chromium"]
WATCHED = ["songAction", "takeSongAnswer", "renderSongLive", "renderSongDock", "renderSongDockPreview",
           "songDockScrollChip", "applySongDockShield", "renderSlide", "updateProgramCue", "renderSongScreens",
           "renderSongRemoteDot", "renderProgramLive", "renderProgramItems", "renderMediaDock", "followProgramRun",
           "loadProgramItems", "startProgram"]

PROBE = """(() => {
  const S = window.__bench = { t0: 0, key: null, sent: null, dock: null, section: null, cost: {} };
  for (const name of %s) {
    const real = window[name];
    if (typeof real !== 'function') continue;
    window[name] = function (...args) {
      const t = performance.now();
      try { return real.apply(this, args); } finally {
        const c = S.cost[name] = S.cost[name] || { ms: 0, n: 0 }; c.ms += performance.now() - t; c.n++;
      }
    };
  }
  document.addEventListener('click', e => { if (S.t0 && S.key === null) S.key = performance.now() - S.t0; }, true);
  document.addEventListener('pointerup', e => { S.t0 = e.timeStamp; S.key = S.sent = S.dock = S.section = null; }, true);
  const send = window.fetch;
  window.fetch = function (path, options) {
    if (S.t0 && S.sent === null && options && options.method === 'POST') S.sent = performance.now() - S.t0;
    return send.call(window, path, options);
  };
  const painted = field => () => {
    if (!S.t0 || S[field] !== null) return;
    S[field] = -1;
    requestAnimationFrame(() => { const c = new MessageChannel(); c.port1.onmessage = () => { S[field] = performance.now() - S.t0; }; c.port2.postMessage(0); });
  };
  const watch = (el, field) => { if (el) new MutationObserver(painted(field)).observe(el, { childList: true, subtree: true, characterData: true, attributes: true }); };
  watch(document.querySelector('.song-dock .sd-preview'), 'dock');
  watch(document.getElementById('song-preview'), 'section');
})()"""


class Chrome:
    def __init__(self, size) -> None:
        from websockets.sync.client import connect
        binary = next((c for c in CHROMES if Path(c).exists() or shutil.which(c)), None)
        if binary is None:
            sys.exit("Google Chrome is not installed")
        self.dir = tempfile.mkdtemp(prefix="bench_song_page_")
        self.proc = subprocess.Popen(
            [binary, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={self.dir}", "--no-first-run",
             "--no-default-browser-check", "--disable-background-networking", "--disable-component-update",
             "--disable-sync", "--disable-extensions", "--mute-audio", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port_file = Path(self.dir) / "DevToolsActivePort"
        deadline = time.monotonic() + 20
        while not (port_file.exists() and port_file.read_text().strip()):
            if time.monotonic() > deadline:
                self.close()
                sys.exit("Chrome did not start")
            time.sleep(0.1)
        port = port_file.read_text().split()[0]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=5) as answer:
            page = next(target for target in json.load(answer) if target["type"] == "page")
        self.ws = connect(page["webSocketDebuggerUrl"], max_size=None, proxy=None)
        self.ids = itertools.count(1)
        for domain in ("Page", "Runtime", "Network", "Performance"):
            self.cmd(f"{domain}.enable")
        self.cmd("Emulation.setDeviceMetricsOverride", width=size[0], height=size[1], deviceScaleFactor=1, mobile=False)

    def cmd(self, method, **params):
        number = next(self.ids)
        self.ws.send(json.dumps({"id": number, "method": method, "params": params}))
        while True:
            message = json.loads(self.ws.recv(timeout=60))
            if message.get("id") == number:
                if "error" in message:
                    raise RuntimeError(f"{method}: {message['error']}")
                return message["result"]

    def js(self, code):
        result = self.cmd("Runtime.evaluate", expression=code, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in result:
            raise RuntimeError(result["exceptionDetails"])
        return result["result"].get("value")

    def metrics(self):
        return {m["name"]: m["value"] * 1000 for m in self.cmd("Performance.getMetrics")["metrics"]}

    def press(self, x, y):
        for kind in ("mousePressed", "mouseReleased"):
            self.cmd("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=1)

    def close(self):
        self.proc.kill()
        self.proc.wait()
        shutil.rmtree(self.dir, ignore_errors=True)


def seed(base: str) -> None:
    def call(method, path, body=None):
        request = urllib.request.Request(base + path, method=method, headers={"Content-Type": "application/json"},
                                         data=None if body is None else json.dumps(body).encode())
        with urllib.request.urlopen(request, timeout=20) as answer:
            return json.load(answer)
    call("PUT", "/songs/settings", {"library_path": "C:\\Lieder"})
    call("POST", "/songs/library/reload")
    songs = sorted(call("GET", "/songs")["songs"], key=lambda song: -song["slide_count"])
    for item in call("GET", "/program/items"):
        call("DELETE", f"/program/items/{item['id']}")
    rows = [call("POST", "/program/items", {"time": f"{9 + n // 6:02d}:{n % 6 * 10:02d}", "title": f"Punkt {n + 1}",
                                            **({"song": songs[n // 2 % len(songs)]["id"]} if n % 2 == 0 else {})})
            for n in range(15)]
    call("POST", f"/program/items/{rows[0]['item']['id']}/play")


def run(args) -> dict:
    seed(args.url)
    chrome = Chrome(args.size)
    try:
        chrome.cmd("Page.navigate", url=args.url)
        time.sleep(3)
        # The Liedanzeige open too, wherever it is on the page.
        chrome.js("(() => { const p = document.getElementById('songs-panel');"
                  " if (!p.classList.contains('open')) p.querySelector('.panel-head, summary, h2, button').click(); })()")
        time.sleep(1)
        chrome.js(PROBE % json.dumps(WATCHED))
        chrome.cmd("Network.emulateNetworkConditions", offline=False, latency=args.latency,
                   downloadThroughput=-1, uploadThroughput=-1)
        chrome.cmd("Emulation.setCPUThrottlingRate", rate=args.throttle)
        time.sleep(1)
        out = {name: [] for name in ("key", "sent", "dock", "section", "busy", "script", "style", "layout")}
        idle_from = chrome.metrics()
        time.sleep(5)
        idle = (chrome.metrics()["TaskDuration"] - idle_from["TaskDuration"]) / 10   # per 500 ms
        chrome.js("__bench.cost = {}; 0")
        for n in range(args.presses):
            state = chrome.js("(() => { const b = document.querySelector('.song-dock .sd-next').getBoundingClientRect();"
                              " return [b.x + b.width / 2, b.y + b.height / 2, SONG_LIVE.slide,"
                              " songDisplaySlides(SONG_LIVE.song, SONG_SETTINGS).length] })()")
            if state[2] >= state[3] - 2:   # stay inside the song
                chrome.js("songAction('/songs/show', { song_id: SONG_LIVE.song_id, slide: 0 }); 0")
                time.sleep(1)
                chrome.js("0")
            before = chrome.metrics()
            chrome.press(*state[:2])
            time.sleep(0.5 + args.latency / 1000)
            after = chrome.metrics()
            time.sleep(0.2 + 0.037 * (n % 5))   # not in step with the polls
            seen = chrome.js("({ key: __bench.key, sent: __bench.sent, dock: __bench.dock, section: __bench.section })")
            for name, value in seen.items():
                out[name].append(value)
            for name, metric in (("busy", "Task"), ("script", "Script"), ("style", "RecalcStyle"), ("layout", "Layout")):
                out[name].append(after[f"{metric}Duration"] - before[f"{metric}Duration"])
        cost = chrome.js("__bench.cost")
        visible = chrome.js("document.getElementById('song-preview').clientWidth")
    finally:
        chrome.close()

    def two(values):
        seen = sorted(value for value in values if value is not None and value >= 0)
        if not seen:
            return None
        return [round(statistics.median(seen), 1), round(seen[min(len(seen) - 1, int(len(seen) * 0.95))], 1)]
    return {"throttle": args.throttle, "latency": args.latency, "section_width": visible, "idle_busy": round(idle, 1),
            "ms": {name: two(values) for name, values in out.items()},
            "missed": sum(1 for value in out["dock"] if value is None or value < 0),
            "per_press": {name: [round(c["ms"] / args.presses, 2), round(c["n"] / args.presses, 1)]
                          for name, c in sorted(cost.items(), key=lambda item: -item[1]["ms"])}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url")
    parser.add_argument("--throttle", type=float, default=6)
    parser.add_argument("--latency", type=float, default=0, help="ms added to every request")
    parser.add_argument("--presses", type=int, default=24)
    parser.add_argument("--size", type=lambda text: tuple(int(n) for n in text.split("x")), default=(1920, 1080))
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    args.url = args.url.rstrip("/")
    if urlsplit(args.url).hostname not in ("127.0.0.1", "localhost"):
        parser.error("only a local test service (tools.run_local_test) on 127.0.0.1")
    result = run(args)
    if args.json:
        print(json.dumps(result))
        return
    print(f"CPU {args.throttle:g}x slower, {args.latency:g} ms added per request, {args.presses} presses"
          f" ({result['missed']} without a new preview), idle {result['idle_busy']} ms per 500 ms")
    print("  ms (median / p95)  " + "  ".join(f"{name} {v[0]}/{v[1]}" if v else f"{name} -" for name, v in result["ms"].items()))
    print("  per press          " + "  ".join(f"{name} {ms}ms×{n}" for name, (ms, n) in list(result["per_press"].items())[:14]))


if __name__ == "__main__":
    main()
