"""The display agent's Bible windows (desktop_agent/show_image_agent.py,
POST /bible) in the look of the OBS overlay (app/static/overlay/bible.html).

Verifies: only valid requests are taken (unknown fields 400, bad values
422, a monitor that is not there 409, valid ones and "hide" 202 and
queued), "bible" is in the agent's features; the page's layout wraps the
words in their fonts (a verse number stays with its word, "…" marks where
a verse goes on), takes the largest size that fits in 2 px steps down to
the smallest (then cuts off), centres the full form with the head row
under the text, lets the band's height follow the text and places it
above the monitor's bottom; and real windows on monitor 1 (full and band)
draw the verse number in the accent colour and the text in the serif,
keep their window for the next page and close on hide.

Screens and the request queue are faked; nothing leaves the process. The
texts are invented.
"""

import json
import math
import os
import queue
import socket
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from tests.helpers import require_tk

tkinter = require_tk()
if tkinter is not None:
    import tkinter.font

    from desktop_agent import show_image_agent as agent

WORDS = "Im Anfang war das Licht und das Licht schien in die stille Nacht hinein"
PAGE = {"label": "Testbuch 1,1–2", "part": 1, "parts": 2, "translation": "tst", "numbers": True, "more": False,
        "verses": [{"n": 1, "text": WORDS, "cont": False}, {"n": 2, "text": "Lorem ipsum dolor sit amet", "cont": False}]}
BODY = {"action": "show", "screens": [{"monitor": 1, "band": True}, {"monitor": 2, "band": False}], "page": PAGE}


def measure(kind, text, size):
    """Every letter half the size wide; numbers and head runs alike."""
    return len(text) * size * 0.5


def page(**changes):
    return {**PAGE, **changes}


def verses(text, **changes):
    return page(verses=[{"n": 1, "text": text, "cont": False}], **changes)


def text_rows(layout):
    return [row for row in layout["rows"] if row["base"][0] == "text"]


def head_row(layout):
    return next(row for row in layout["rows"] if row["base"][0] == "ref")


@unittest.skipIf(tkinter is None, "the desktop agent needs tkinter")
class RequestTests(unittest.TestCase):
    def test_valid_and_bad_values(self):
        self.assertIn("bible", agent.FEATURES)
        self.assertTrue(agent._valid_bible_request(BODY))
        self.assertTrue(agent._valid_bible_request({"action": "hide"}))
        self.assertTrue(agent._valid_bible_request({**BODY, "page": page(verses=[{"n": None, "text": "", "cont": True}])}))
        bad_pages = (
            page(label="x" * 201), page(label=5), page(translation="x" * 41), page(part=0), page(part=3),
            page(parts=True), page(numbers="ja"), page(more=None), page(verses=[]),
            page(verses=[{"n": 1, "text": "a", "cont": False}] * 61),
            page(verses=[{"n": "1", "text": "a", "cont": False}]),
            page(verses=[{"n": True, "text": "a", "cont": False}]),
            page(verses=[{"n": 1, "text": "a" * 2001, "cont": False}]),
            page(verses=[{"n": 1, "text": "a", "cont": 0}]), page(verses=[{"n": 1, "text": "a"}]),
            {k: v for k, v in PAGE.items() if k != "more"},
        )
        bad = [{**BODY, "page": p} for p in bad_pages] + [
            {**BODY, "screens": []}, {**BODY, "screens": [{"monitor": 1, "band": True}] * 2},
            {**BODY, "screens": [{"monitor": 9, "band": True}]}, {**BODY, "screens": [{"monitor": 1, "band": "ja"}]},
            {**BODY, "screens": [{"monitor": 1}]}, {**BODY, "page": "Johannes"},
            {"action": "show", "page": PAGE}, {"action": "hide", "screens": []}, {**BODY, "action": "zeigen"},
        ]
        for body in bad:
            with self.subTest(body=body):
                self.assertFalse(agent._valid_bible_request(body))
                self.assertTrue(agent._known_bible_fields(body), "a bad value: 422, not 400")

    def test_unknown_fields(self):
        newer = (
            {**BODY, "style": {}}, {**BODY, "screens": [{"monitor": 1, "band": True, "x": 1}]},
            {**BODY, "page": page(reference="Joh 1")},
            {**BODY, "page": page(verses=[{"n": 1, "text": "a", "cont": False, "red": True}])},
            {"action": "hide", "all": True},
        )
        for body in newer:
            with self.subTest(body=body):
                self.assertFalse(agent._known_bible_fields(body), "a newer field: 400")

    def post(self, body):
        jobs = queue.Queue()
        bounds = {1: (0, 0, 800, 600), 2: (800, 0, 1600, 600)}

        def monitor_bounds(monitor):
            if monitor not in bounds:
                raise RuntimeError(f"monitor {monitor} not found")
            return bounds[monitor]

        with patch.dict(os.environ, {"DESKTOP_AGENT_TOKEN": "t"}), patch.object(agent, "requests", jobs), \
                patch.object(agent, "monitor_bounds", monitor_bounds):
            server = ThreadingHTTPServer(("127.0.0.1", 0), agent.DisplayHandler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                data = json.dumps(body).encode()
                with socket.create_connection(server.server_address, timeout=5) as sock:
                    sock.sendall(b"POST /bible HTTP/1.1\r\nHost: x\r\nX-Display-Token: t\r\n"
                                 b"Content-Type: application/json\r\nContent-Length: " + str(len(data)).encode()
                                 + b"\r\nConnection: close\r\n\r\n" + data)
                    raw = b""
                    while chunk := sock.recv(4096):
                        raw += chunk
            finally:
                server.shutdown()
                server.server_close()
        head, _sep, payload = raw.partition(b"\r\n\r\n")
        return int(head.split()[1]), [jobs.get_nowait() for _ in range(jobs.qsize())]

    def test_answers(self):
        status, jobs = self.post(BODY)
        self.assertEqual(status, 202)
        self.assertEqual(jobs, [{"kind": "bible", "id": "bible", **BODY}])
        self.assertEqual(self.post({"action": "hide"}), (202, [{"kind": "bible", "id": "bible", "action": "hide"}]))
        self.assertEqual(self.post({**BODY, "page": page(part=5)}), (422, []))
        self.assertEqual(self.post({**BODY, "page": page(font="Arial")}), (400, []))
        self.assertEqual(self.post({**BODY, "screens": [{"monitor": 3, "band": False}]}), (409, []))
        # a long page (umlauts escaped by JSON) is not too large a request
        long = page(verses=[{"n": n, "text": "Größe " * 300, "cont": False} for n in range(1, 41)])
        self.assertEqual(self.post({**BODY, "page": long})[0], 202)


@unittest.skipIf(tkinter is None, "the desktop agent needs tkinter")
class LayoutTests(unittest.TestCase):
    def test_numbers_stay_with_their_word(self):
        text = " ".join(["Wort"] * 6)
        many = page(numbers=True, verses=[{"n": n, "text": text, "cont": False} for n in range(1, 13)])
        layout = agent._bible_layout(measure, many, True, 1920, 1080)
        rows = text_rows(layout)
        self.assertGreater(len(rows), 2)
        numbers = []
        for row in rows:
            kinds = [item[0] for item in row["items"]]
            self.assertNotEqual(kinds[-1], "num", "a verse number never ends a line")
            for i, item in enumerate(row["items"]):
                if item[0] == "num":
                    numbers.append(item[1])
                    word = row["items"][i + 1]
                    self.assertEqual(word[:2], ("text", "Wort"))
                    # small, raised, the word right after it (gap .22em of the number)
                    self.assertEqual(item[3], layout["px"] * 0.5)
                    self.assertGreater(item[4], 0)
                    self.assertAlmostEqual(word[2] - item[2], measure("num", item[1], item[3]) + 0.22 * item[3])
            right = max(x + measure(kind, t, size) for kind, t, x, size, _r in row["items"])
            self.assertLessEqual(right, 1920 - 2 * 96 - 40, "inside the card's padding")
        self.assertEqual(numbers, [str(n) for n in range(1, 13)])

    def test_no_numbers_and_continuation_marks(self):
        layout = agent._bible_layout(measure, page(numbers=False, more=True, verses=[
            {"n": 3, "text": "und es ward", "cont": True}]), False, 1920, 1080)
        items = [(k, t) for row in text_rows(layout) for k, t, *_ in row["items"]]
        self.assertEqual(items, [("more", "…"), ("text", "und"), ("text", "es"), ("text", "ward"), ("more", "…")])

    def test_the_largest_size_that_fits(self):
        short = agent._bible_layout(measure, verses("Kurz und gut"), True, 1920, 1080)
        self.assertEqual((short["size"], len(text_rows(short)), short["clipped"]), (50, 1, False))
        longer = agent._bible_layout(measure, verses(" ".join(["Licht"] * 60)), True, 1920, 1080)
        self.assertLess(longer["size"], 50)
        self.assertEqual(longer["size"] % 2, 0, "2 px steps")
        rows = text_rows(longer)
        self.assertLessEqual(len(rows) * 1.32 * longer["px"], 266 + 1)
        # one step larger would not have fit
        bigger = longer["size"] + 2
        lines = agent._bible_wrap(measure, agent._bible_tokens(verses(" ".join(["Licht"] * 60))), bigger,
                                  1920 - 192 - 84)
        self.assertGreater(len(lines) * 1.32 * bigger, 266 + 1)

    def test_the_smallest_size_cuts_off(self):
        for band, smallest, max_h, line in ((True, 32, 266, 1.32), (False, 40, 760, 1.36)):
            with self.subTest(band=band):
                layout = agent._bible_layout(measure, verses(" ".join(["Lorem"] * 400)), band, 1920, 1080)
                self.assertEqual(layout["size"], smallest)
                self.assertTrue(layout["clipped"])
                self.assertLessEqual(len(text_rows(layout)) * line * smallest, max_h + 1)

    def test_band_follows_the_text(self):
        one = agent._bible_layout(measure, verses("Kurz"), True, 1920, 1080)
        three = agent._bible_layout(measure, verses(" ".join(["Licht"] * 40)), True, 1920, 1080)
        self.assertEqual(len(text_rows(one)), 1)
        x, y, w, h = one["box"]
        self.assertEqual((x, w), (96, 1920 - 192))
        self.assertEqual(h, math.ceil(26 + 28 * 1.33 + 10 + 50 * 1.32 + 30))
        self.assertEqual(y + h, 1080 - 72, "72 px above the monitor's bottom")
        rows = len(text_rows(three))
        self.assertGreater(rows, 1)
        self.assertAlmostEqual(three["box"][3], 26 + 28 * 1.33 + 10 + rows * three["size"] * 1.32 + 30, delta=1)
        # the head row on top: reference left, translation right in the padding
        head = head_row(one)
        self.assertEqual(head["top"], 26)
        ref = head["items"][0]
        self.assertEqual((ref[0], ref[1], ref[2]), ("ref", PAGE["label"], 44))
        self.assertEqual(head["items"][1][:2], ("part", "1/2"))
        letters = [item for item in head["items"] if item[0] == "tr"]
        self.assertEqual("".join(item[1] for item in letters), "TST")
        last = letters[-1]
        self.assertAlmostEqual(last[2] + measure("tr", last[1], last[3]) + 0.12 * 28, w - 40)
        self.assertEqual(one["bar"], (0.0, 22.0, 6.0, h - 22.0))
        self.assertEqual(text_rows(one)[0]["items"][0][2], 44, "the text left in the padding")

    def test_band_scales_with_the_monitor(self):
        small = agent._bible_layout(measure, verses("Kurz"), True, 960, 540)
        self.assertEqual(small["px"], 25)
        self.assertEqual(small["box"][0], 48)

    def test_full_is_centred(self):
        layout = agent._bible_layout(measure, verses(" ".join(["Licht", "und", "Wort"] * 30)), False, 1920, 1080)
        self.assertEqual(layout["box"], (0, 0, 1920, 1080))
        self.assertIsNone(layout["bar"])
        rows = text_rows(layout)
        self.assertGreater(len(rows), 1)
        for row in rows + [head_row(layout)]:
            left = min(item[2] for item in row["items"])
            right = max(x + measure(k, t, s) + (0.12 * s if k == "tr" else 0) for k, t, x, s, _r in row["items"])
            self.assertAlmostEqual(left, 1920 - right, delta=0.01, msg="centred")
            self.assertGreaterEqual(left, 160 - 0.01)
        head = head_row(layout)
        text_bottom = rows[-1]["top"] + rows[-1]["height"]
        self.assertAlmostEqual(head["top"], text_bottom + 34, msg="the head row under the text")
        self.assertAlmostEqual(rows[0]["top"], 1080 - (head["top"] + head["height"]), msg="centred vertically")
        # a smaller monitor of another shape: scaled by the smaller side, centred on it
        small = agent._bible_layout(measure, verses("Kurz"), False, 1280, 1024)
        self.assertAlmostEqual(small["px"], 74 * 1280 / 1920)

    def test_a_word_wider_than_the_line_is_broken(self):
        layout = agent._bible_layout(measure, verses("A" * 200), True, 1920, 1080)
        rows = text_rows(layout)
        self.assertGreater(len(rows), 1)
        self.assertEqual("".join(item[1] for row in rows for item in row["items"] if item[0] == "text"),
                         "A" * 200)


@unittest.skipIf(tkinter is None, "the desktop agent needs tkinter")
class WindowTests(unittest.TestCase):
    def test_windows(self):
        try:
            root, _label, _canvas = agent.create_root()
        except tkinter.TclError as exc:
            self.skipTest(f"no display: {exc}")
        self.addCleanup(root.destroy)
        self.addCleanup(agent._close_bible_windows)
        bounds = {1: (0, 0, 800, 600), 2: (800, 0, 1600, 600)}
        with patch.object(agent, "monitor_bounds", lambda m: bounds[m]), patch.object(agent, "_place_song_window"):
            agent.handle_request(root, None, None, {"kind": "bible", "id": "bible", **BODY})
            root.update_idletasks()
            windows = dict(agent._bible_windows)
            self.assertEqual(sorted(windows), [1, 2])
            band, width, height, x, y = windows[1].bible_place
            self.assertEqual((band, width, x), (True, 720, 40), "the card, 96 px of 1920 in from the sides")
            self.assertEqual(y + height, 600 - 30, "72 px of 1080 above the bottom")
            self.assertEqual(windows[2].bible_place, (False, 800, 600, 800, 0))
            for monitor, background in ((1, agent.BIBLE_BAND_BG), (2, agent.BIBLE_FULL_BG)):
                canvas = windows[monitor].canvas
                with self.subTest(monitor=monitor):
                    self.assertEqual(canvas.cget("background"), background)
                    numbers = canvas.find_withtag("num")
                    self.assertEqual([canvas.itemcget(i, "text") for i in numbers], ["1", "2"])
                    self.assertEqual(canvas.itemcget(numbers[0], "fill"), agent.BIBLE_ACCENT)
                    words = canvas.find_withtag("text")
                    self.assertEqual(canvas.itemcget(words[0], "text"), "Im")
                    font = tkinter.font.nametofont(canvas.itemcget(words[0], "font"), root=root)
                    self.assertEqual(font.cget("family"), "Georgia")
                    self.assertEqual(canvas.itemcget(words[0], "fill"), "#ffffff")
                    ref = canvas.find_withtag("ref")
                    self.assertEqual(canvas.itemcget(ref[0], "fill"), agent.BIBLE_ACCENT)
                    self.assertEqual(canvas.itemcget(ref[0], "text"), PAGE["label"])
            self.assertTrue(windows[1].canvas.find_withtag("bar"), "the band's accent bar")
            self.assertFalse(windows[2].canvas.find_withtag("bar"))
            # The next page: the same window; a monitor no longer listed closes
            agent.handle_request(root, None, None, {"kind": "bible", "id": "bible", **BODY,
                                                    "screens": [{"monitor": 1, "band": False}],
                                                    "page": page(part=2, more=True)})
            self.assertEqual(list(agent._bible_windows), [1])
            self.assertIs(agent._bible_windows[1], windows[1])
            self.assertEqual(agent._bible_windows[1].bible_place, (False, 800, 600, 0, 0))
            canvas = windows[1].canvas
            self.assertEqual(canvas.cget("background"), agent.BIBLE_FULL_BG)
            self.assertEqual([canvas.itemcget(i, "text") for i in canvas.find_withtag("more")], ["…"])
            agent.handle_request(root, None, None, {"kind": "bible", "id": "bible", "action": "hide"})
            self.assertEqual(agent._bible_windows, {})


if __name__ == "__main__":
    unittest.main()
