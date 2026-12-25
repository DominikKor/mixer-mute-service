"""The page must stay cheap to paint (css/*.css).

The streaming PC also runs OBS, its GPU is busy and the browser may draw in
software. Every frame an endless animation of box-shadow, filter or a
background repaints costs time the hover and press feedback then waits for.
So:

* an endless animation (`infinite`) animates only opacity and transform;
* no @keyframes animates box-shadow, filter or text-shadow;
* no `filter` (hover brightness etc.) and no `backdrop-filter` in the rules
  (the one exception is the page dimming of js/shell.js, `html[data-dim]`);
* nothing transitions box-shadow, filter or `all` (hover/press is immediate);
* every :hover rule sits in `@media (hover: hover)` (no sticky hover on touch);
* `body:has(...)` / `html:has(...)` only looks at direct children;
* no gradient masks (an extra surface per repaint);
* blurred (soft) box-shadows are limited to a small budget.
"""

import re
import unittest
from pathlib import Path

CSS_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "css"

# Soft box-shadows left on purpose (dialogs, popups, the thumbnails): one each, never on
# something that repeats. Lower this when one goes; raising it needs a reason in the commit.
SOFT_SHADOW_BUDGET = 16


def strip_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.S)


def all_css() -> dict:
    return {path.name: strip_comments(path.read_text(encoding="utf-8")) for path in sorted(CSS_DIR.glob("*.css"))}


def blocks(text: str):
    """(at_rule_stack, prelude, body) for every {} block, outermost first.
    A rule's body is reported as is; at-rule bodies are descended into."""
    out = []

    def walk(src: str, stack: tuple):
        i, n, start = 0, len(src), 0
        while i < n:
            ch = src[i]
            if ch in "\"'":
                j = i + 1
                while src[j] != ch:
                    j += 2 if src[j] == "\\" else 1
                i = j + 1
                continue
            if ch == "(":
                depth, j = 1, i + 1
                while depth:
                    depth += {"(": 1, ")": -1}.get(src[j], 0)
                    if src[j] in "\"'":
                        q = src[j]
                        j += 1
                        while src[j] != q:
                            j += 2 if src[j] == "\\" else 1
                    j += 1
                i = j
                continue
            if ch == ";":
                start = i + 1
                i += 1
                continue
            if ch == "{":
                depth, j = 1, i + 1
                while depth:
                    if src[j] in "\"'":
                        q = src[j]
                        j += 1
                        while src[j] != q:
                            j += 2 if src[j] == "\\" else 1
                    elif src[j] == "{":
                        depth += 1
                    elif src[j] == "}":
                        depth -= 1
                    j += 1
                prelude, body = src[start:i].strip(), src[i + 1:j - 1]
                if prelude.startswith("@") and not prelude.startswith(("@keyframes", "@font-face", "@property")):
                    walk(body, stack + (prelude,))
                else:
                    out.append((stack, prelude, body))
                i = start = j
                continue
            i += 1

    walk(text, ())
    return out


def declarations(body: str):
    for part in re.split(r";(?![^(]*\))", body):
        if ":" in part:
            name, value = part.split(":", 1)
            yield name.strip().lower(), value.strip()


class EndlessAnimationTests(unittest.TestCase):
    def keyframes(self):
        found = {}
        for name, text in all_css().items():
            for m in re.finditer(r"@keyframes\s+([\w-]+)\s*\{", text):
                depth, j = 1, m.end()
                while depth:
                    depth += {"{": 1, "}": -1}.get(text[j], 0)
                    j += 1
                found[m.group(1)] = (name, text[m.end():j - 1])
        return found

    def animated_properties(self, body: str):
        props = set()
        for _, decls in re.findall(r"([^{}]+)\{([^{}]*)\}", body):
            props.update(n for n, _ in declarations(decls))
        return props

    def test_no_keyframes_animate_shadows_or_filters(self):
        for name, (file, body) in self.keyframes().items():
            bad = self.animated_properties(body) & {"box-shadow", "filter", "text-shadow", "backdrop-filter"}
            self.assertFalse(bad, f"@keyframes {name} ({file}) animates {sorted(bad)}: repaints every frame")

    def test_endless_animations_only_move_opacity_or_transform(self):
        keyframes = self.keyframes()
        endless = []
        for file, text in all_css().items():
            for stack, prelude, body in blocks(text):
                for prop, value in declarations(body):
                    if prop in ("animation", "animation-iteration-count") and "infinite" in value:
                        used = [w for w in re.findall(r"[\w-]+", value) if w in keyframes]
                        endless.append((file, prelude, used))
        self.assertTrue(endless, "the check found no endless animation at all: is the parser broken?")
        for file, prelude, used in endless:
            for name in used:
                extra = self.animated_properties(keyframes[name][1]) - {"opacity", "transform"}
                self.assertFalse(extra, f"{prelude} ({file}): endless @keyframes {name} animates {sorted(extra)}")

    def test_no_endless_glow_on_the_program_rows(self):
        app = all_css()["app.css"]
        self.assertNotIn("program-next-glow", app)
        self.assertNotIn("@keyframes stop-live", app)


class CheapStyleTests(unittest.TestCase):
    def test_no_filter_except_the_dimming_of_dialogs(self):
        for file, text in all_css().items():
            for stack, prelude, body in blocks(text):
                for prop, value in declarations(body):
                    if prop in ("filter", "backdrop-filter") and value != "none":
                        self.assertIn("data-dim", prelude, f"{file}: {prelude} {{ {prop}: {value} }}")

    def test_no_gradient_masks(self):
        # a mask-image gradient needs an extra surface whenever its element repaints (strips, chip lines)
        for file, text in all_css().items():
            for stack, prelude, body in blocks(text):
                for prop, value in declarations(body):
                    if prop in ("mask-image", "-webkit-mask-image"):
                        self.assertNotIn("gradient", value, f"{file}: {prelude}")

    def test_nothing_transitions_shadow_filter_or_all(self):
        for file, text in all_css().items():
            for stack, prelude, body in blocks(text):
                for prop, value in declarations(body):
                    if prop.startswith("transition"):
                        self.assertNotRegex(value, r"\b(box-shadow|filter|all)\b", f"{file}: {prelude}")

    def test_hover_only_where_there_is_a_pointer(self):
        for file, text in all_css().items():
            for stack, prelude, body in blocks(text):
                if ":hover" in prelude:
                    self.assertTrue(any("hover: hover" in s or "hover:hover" in s for s in stack),
                                    f"{file}: {prelude[:80]} is not inside @media (hover: hover)")

    def test_has_on_the_page_only_looks_at_children(self):
        for file, text in all_css().items():
            for m in re.finditer(r"(?<![\w#.-])(?:body|html):has\(([^)]*)", text):
                self.assertTrue(m.group(1).lstrip().startswith(">"), f"{file}: {m.group(0)}: use :has(> …)")

    def test_few_soft_shadows(self):
        soft = 0
        for file, text in all_css().items():
            for stack, prelude, body in blocks(text):
                for prop, value in declarations(body):
                    if prop != "box-shadow":
                        continue
                    for layer in re.split(r",(?![^(]*\))", value):
                        numbers = re.findall(r"(?<![\w.#-])(-?\d*\.?\d+)(?:px)?(?![\w.%])", re.sub(r"(rgba?|hsla?)\([^)]*\)", "", layer))
                        if len(numbers) >= 3 and float(numbers[2]) > 0:
                            soft += 1
        self.assertLessEqual(soft, SOFT_SHADOW_BUDGET, f"{soft} blurred box-shadows: each one is repainted with its element")

    def test_reduced_motion_switches_the_rest_off(self):
        shell = all_css()["shell.css"]
        self.assertRegex(shell, r"prefers-reduced-motion: reduce\)\s*\{\s*\*")


if __name__ == "__main__":
    unittest.main()
