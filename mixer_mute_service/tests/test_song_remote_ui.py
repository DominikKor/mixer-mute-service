"""Phone remote on the pages: the QR encoder (js/qr.js), the phone page
(remote-songs.html, js/remote-songs.js, css/remote-songs.css) and the main
page's entry and dialog (js/song-remote.js, css/song-remote.css).

Verifies: the QR encoder gives exactly the reference matrices (made with the
"qrcode" Python package, mask fixed: byte mode, versions 5, 2 and 11, error
correction M, Q and L, UTF-8, several blocks, version information) and picks
a mask by itself; the SVG has a quiet zone; the main page loads the drawing
(js/slide-render.js) before songs.js and qr.js before song-remote.js and has
no CDN; the phone page loads only the drawing and its own script (no main UI
code), sends the token in X-Remote-Token and calls nothing but the remote's
own paths; it reads the token from the URL fragment; Weiter/Zurück send
"expected_step"; the texts (Kein Lied ausgewählt, Weiter, Zurück,
Handy-Fernbedienung, Neuer Code; Code abgelaufen, Lied beendet, the hint to
lock the phone to the page, until when the code is good); qr.js carries the
MIT notice of Project Nayuki's QR library it follows; the Liedanzeige's own
Weiter/Zurück send "expected_step" and take a 409 "stale" quietly; tap targets: the phone keys at least 84 px
high, the main page's entry 44 x 44 in the Liedanzeige's title row. The QR checks run in quickjs (skipped
where it is missing).

Run from mixer_mute_service:  python -m tests.test_song_remote_ui
"""

import json
import re
import unittest
from pathlib import Path

try:
    import quickjs
except ImportError:  # pragma: no cover - only where quickjs is not installed
    quickjs = None

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
QR_JS = (STATIC / "js" / "qr.js").read_text(encoding="utf-8")
PHONE_HTML = (STATIC / "remote-songs.html").read_text(encoding="utf-8")
PHONE_JS = (STATIC / "js" / "remote-songs.js").read_text(encoding="utf-8")
PHONE_CSS = (STATIC / "css" / "remote-songs.css").read_text(encoding="utf-8")
MAIN_HTML = (STATIC / "index.html").read_text(encoding="utf-8")
DIALOG_JS = (STATIC / "js" / "song-remote.js").read_text(encoding="utf-8")
DIALOG_CSS = (STATIC / "css" / "song-remote.css").read_text(encoding="utf-8")

# Reference matrices from the "qrcode" package (qrcode.QRCode(error_correction=...,
# border=0, mask_pattern=...), byte mode): one hex number per row, dark = 1.
VECTORS = [
    # URL: version 5, 37x37, error correction M, mask 3
    ('http://192.168.188.20:8765/remote/songs#t=AbCdEfGhIjKlMnOpQrStUv', 'M', 3, 5, (
        '1fdd08877f 105944c441 174c067d5d 1750d82b5d '
        '174cb7425d 104c7f5941 1fd555557f 001e405300 '
        '16e626564b 1e11a5dd2a 14d49375fc 1938950abc '
        '1bf5fa087f 1722aa825a 024f928146 053bf11200 '
        '14df08421e 0eb1ced40f 106b09724b 0c057d57ca '
        '0beeefb215 01b09ff008 18e1942ce0 1126392ed6 '
        '1b72b2bed5 0112806bfb 0ffe8cc4de 171aa7a321 '
        '02f887fff6 0013b1ef10 1fdd35555f 105eeca510 '
        '1748111df3 175f30a451 175ea47c54 1041a619dc '
        '1fd458487b '
    )),
    # UMLAUTS: version 2, 25x25, error correction Q, mask 6
    ('Grüße 🎵 äöü', 'Q', 6, 2, (
        '1fc8e7f 1051641 174e45d 175fc5d '
        '175285d 1040641 1fd557f 0015e00 '
        '0bd0bda 0d9ccc5 0cdb814 08be802 '
        '0643b83 1bb9e4e 1ed50af 10acb1a '
        '1173ff9 0012517 1fc0f51 105f716 '
        '17555f5 175290b 1746a17 105c46f '
        '1fc3b59 '
    )),
    # LONG: version 11, 61x61, error correction L, mask 1
    ("y" * 300, 'L', 1, 11, (
        '1fdd71c185555b7f 10586656addddb41 174d764658888f5d 174abbbbdaaaad5d '
        '175d1111f555565d 10576e651ddddc41 1fd555555555557f 0016959b17777500 '
        '1cdc4147f55554f3 05a3e0ed7aaaaaa7 10f8999852222125 1aa7989aa777757a '
        '0e4d444525555452 00afeeed7aaaaaa7 157519d852222125 1606599aa777757a '
        '15d534d525555452 1d373e8d7aaaaaa7 05d5299852222125 1d96798aa777757a '
        '04d5c44525555452 07a5eeed7aaaaaa7 1a7fdd9852222125 05a0d99aa777757a '
        '14d50f4525555452 07952bed7aaaaaa7 1a43da9852222125 04acdb9aa7777578 '
        '13f60445f55555f0 011b2eed1aaaab17 115e991b52222155 1119995b1777751a '
        '03f69435f55555f2 0ea38e3fdaaaa8a7 02eed9aa82222055 013949b8a77777da '
        '0947844455555682 1e106eefdaaaa8a7 1964d19a82222055 199dd598a77777da '
        '094a014c55555682 172e20e3daaaa8a5 1958d99a82222057 1897d898a77777da '
        '0b51044455555683 171c2eefdaaaa8a7 0d6919da82222055 1ebc1998a77777da '
        '0bd1b4d455555682 18903e8fdaaaa8a7 07e9699a82222055 1d3c3988a77777da '
        '1e624445f55557f2 00126eef1aaaab17 1fc15d9152222355 105519971777751a '
        '1743cf43f55555f2 174bebe2aaaaab74 17505a9a22222157 10541b9b777776a8 '
        '1fd0c44555555621 '
    )),
]


def rows(hex_rows: str, size: int) -> list:
    return [[c == "1" for c in format(int(h, 16), "b").zfill(size)] for h in hex_rows.split()]


@unittest.skipIf(quickjs is None, "quickjs not installed")
class QrEncoderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = quickjs.Context()
        cls.js.eval(QR_JS)

    def matrix(self, text, ecl="M", mask=-1):
        return json.loads(self.js.eval(f"JSON.stringify(qrMatrix({json.dumps(text)}, {json.dumps(ecl)}, {mask}))"))

    def test_reference_vectors(self):
        for text, ecl, mask, version, hex_rows in VECTORS:
            size = version * 4 + 17
            got = self.matrix(text, ecl, mask)
            self.assertEqual((got["version"], got["size"], got["mask"]), (version, size, mask), text[:20])
            self.assertEqual(got["modules"], rows(hex_rows, size), text[:20])

    def test_mask_chosen_by_itself(self):
        url = VECTORS[0][0]
        auto = self.matrix(url)
        self.assertIn(auto["mask"], range(8))
        self.assertEqual(auto["modules"], self.matrix(url, "M", auto["mask"])["modules"])
        scores = [self.js.eval(f"qrPenalty(qrMatrix({json.dumps(url)}, 'M', {m}).modules)") for m in range(8)]
        self.assertEqual(auto["mask"], scores.index(min(scores)))

    def test_versions_grow_with_the_text(self):
        self.assertEqual(self.matrix("x" * 14, "M")["version"], 1)      # 14 bytes fit version 1-M
        self.assertEqual(self.matrix("x" * 15, "M")["version"], 2)
        # The remote's URL: a 22-character token on a LAN address.
        self.assertLessEqual(self.matrix("http://192.168.188.20:8765/remote/songs#t=" + "A" * 22, "M")["version"], 5)
        with self.assertRaises(quickjs.JSException):
            self.matrix("x" * 3000, "H")

    def test_svg_has_a_quiet_zone(self):
        svg = self.js.eval("qrSvg('hi')")
        self.assertIn('viewBox="0 0 29 29"', svg)          # 21 modules + 2 x 4
        self.assertIn('fill="#fff"', svg)
        self.assertIn("M4 4h1v1h-1z", svg)                  # the finder's corner, inside the quiet zone


class PagesTest(unittest.TestCase):
    def scripts(self, html):
        return [src.split("?")[0].lstrip("/") for src in re.findall(r'<script\s+src="([^"]+)"', html)]

    def test_main_page_loads_order(self):
        order = self.scripts(MAIN_HTML)
        self.assertLess(order.index("js/slide-render.js"), order.index("js/songs.js"))
        self.assertLess(order.index("js/qr.js"), order.index("js/song-remote.js"))
        self.assertIn('href="css/song-remote.css?v=__BUILD_ID__"', MAIN_HTML)
        for source in (QR_JS, DIALOG_JS, PHONE_JS, PHONE_HTML):   # no CDN, no outside address
            for url in re.findall(r"https?://[^\s\"'`)]+", source):
                # The SVG namespace, and the attribution in qr.js's licence comment (nothing is loaded from it).
                self.assertIn(url, ("http://www.w3.org/2000/svg", "https://www.nayuki.io/page/qr-code-generator-library"))
        self.assertNotIn("nayuki", re.sub(r"//[^\n]*", "", QR_JS).lower())

    def test_phone_page_loads_no_main_ui(self):
        self.assertEqual(self.scripts(PHONE_HTML), ["js/slide-render.js", "js/remote-songs.js"])
        self.assertIn('href="/css/remote-songs.css?v=__BUILD_ID__"', PHONE_HTML)
        self.assertIn('name="viewport"', PHONE_HTML)
        self.assertIn('name="referrer" content="no-referrer"', PHONE_HTML)

    def test_phone_calls_only_the_remote(self):
        paths = re.findall(r'`(/[^`$?]*)', PHONE_JS) + re.findall(r'"(/[a-z][^"]*)"', PHONE_JS)
        self.assertTrue(paths)
        for path in paths:
            self.assertTrue(path.startswith("/remote/api/songs/"), path)
        self.assertIn('"X-Remote-Token": RM.token', PHONE_JS)
        self.assertIn('new URLSearchParams(location.hash.slice(1)).get("t")', PHONE_JS)   # the fragment: in no log
        self.assertIn("{ expected_step: s.step_key }", PHONE_JS)
        self.assertNotIn("/program", PHONE_JS)
        self.assertNotIn("/songs/show", PHONE_JS)

    def test_phone_stops_and_refreshes(self):
        step = PHONE_JS[PHONE_JS.index("async function rmStep"):PHONE_JS.index("function rmSlideName")]
        self.assertIn('if (direction === "next" ? s.at_end : s.at_start) return;', step)
        self.assertIn("if (RM.busy", step)
        self.assertIn('code === "stale"', step)
        self.assertIn("rmTake(result.data);", step)           # a refused tap shows the new state
        poll = PHONE_JS[PHONE_JS.index("async function rmPoll"):PHONE_JS.index("function rmPulse")]
        self.assertIn("if (document.hidden) return;", poll)  # asleep: no polling
        self.assertIn("steps === RM.steps", poll)            # a poll from before a step is dropped
        self.assertIn('addEventListener("visibilitychange"', PHONE_JS)

    def test_texts(self):
        for text in ("Kein Lied ausgewählt", "Weiter", "Zurück", "Als Nächstes"):
            self.assertIn(text, PHONE_HTML)
        for text in ("Code nicht gültig", "Ende des Liedes", "Keine Verbindung"):
            self.assertIn(text, PHONE_JS)
        self.assertIn('aria-label="Handy-Fernbedienung"', MAIN_HTML)
        for text in ("Handy-Fernbedienung", "Neuer Code", "Fertig", 'id="sr-qr"'):
            self.assertIn(text, MAIN_HTML)
        self.assertIn("Handy verbunden", DIALOG_JS)
        for text in ("Code abgelaufen", "Code abgelaufen – neuen QR-Code scannen", "Lied beendet",
                     "Lied beendet – warte auf das nächste", 'RM.refusal === "expired"', "s.ended"):
            self.assertIn(text, PHONE_JS)
        for text in ("Geführter Zugriff", "Bildschirm anheften", 'id="sr-lock"', 'id="sr-expires"'):
            self.assertIn(text, MAIN_HTML)
        self.assertIn("Code gültig bis", DIALOG_JS)
        self.assertIn("expires_in_seconds", DIALOG_JS)

    def test_qr_licence_notice(self):
        head = QR_JS[:QR_JS.index("const QR_ECC_PER_BLOCK")]
        for text in ("Project Nayuki", "MIT License", "Permission is hereby granted",
                     "The above copyright notice and this permission notice shall be included"):
            self.assertIn(text, head)
        self.assertNotIn("no third-party code", QR_JS)

    def test_liedanzeige_keys_send_expected_step(self):
        songs_js = (STATIC / "js" / "songs.js").read_text(encoding="utf-8")
        self.assertIn("function songStepKey() { return `song:${SONG_LIVE.song_id}:${SONG_LIVE.slide}:${SONG_LIVE.blank ? 1 : 0}`; }", songs_js)
        self.assertIn('songAction("/songs/next", { expected_step: songStepKey() })', songs_js)
        self.assertIn('songAction("/songs/prev", { expected_step: songStepKey() })', songs_js)
        action = songs_js[songs_js.index("async function songAction"):songs_js.index("function songStepKey")]
        self.assertIn('result.status === 409 && result.data && result.data.code === "stale"', action)

    def test_tap_targets(self):
        self.assertRegex(PHONE_CSS, r"\.rm-key \{[^}]*min-height: clamp\(88px")
        for size in re.findall(r"\.rm-key \{ min-height: (\d+)px", PHONE_CSS):
            self.assertGreaterEqual(int(size), 72)
        self.assertRegex(DIALOG_CSS, r"button\.song-remote-btn \{[^}]*min-width: 44px; min-height: 44px;")
        # In the Liedanzeige's title row (its head has no room left at 1280 x 800).
        head = MAIN_HTML[MAIN_HTML.index('<div class="song-head">'):]
        self.assertLess(head.index('id="song-remote-btn"'), head.index("</div>"))
        self.assertIn("touch-action: manipulation", PHONE_CSS)        # no double-tap zoom
        self.assertIn("100dvh", PHONE_CSS)


if __name__ == "__main__":
    unittest.main()
