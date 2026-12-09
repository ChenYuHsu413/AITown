"""Every event verb the backend can publish has a zh label (and, where it is a beat,
an icon and a chronicle chip) in the frontend. A new verb the frontend has not
learned fails here instead of reaching the page as "瓏 estranged"."""
import pathlib
import re
import unittest

from backend.app.simulation import engine as engine_mod
from backend.app.simulation import narrative

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP = ROOT / "backend" / "app"
NAMES = (ROOT / "frontend" / "js" / "names.js").read_text(encoding="utf-8")
ICONS = (ROOT / "frontend" / "js" / "icons.js").read_text(encoding="utf-8")

# Verbs that exist only inside the backend and never reach the page as a line.
NOT_SHOWN = {"move", "__object__", "meetup_go", "repair_go", "repair"}


def _section(text: str, start: str, end: str) -> str:
    i = text.index(start)
    return text[i:text.index(end, i)]


def backend_verbs() -> set[str]:
    found: set[str] = set()
    for f in APP.rglob("*.py"):
        s = f.read_text(encoding="utf-8")
        found |= set(re.findall(r'_publish\(\s*"\w+",\s*"(\w+)"', s))
        found |= set(re.findall(r'"verb":\s*"(\w+)"', s))
        found |= set(re.findall(r'narrative_verb\s*=\s*"(\w+)"', s))
    found |= set(engine_mod._EN_TEMPLATES) | set(engine_mod.CHRONICLE_VERBS) | set(engine_mod.WORK_VERBS)
    found |= set(narrative.MAJOR) | set(narrative.NOTABLE)
    return found - NOT_SHOWN


def labelled() -> set[str]:
    ev = _section(NAMES, "export function evText", "export function beatShort")
    amb = _section(NAMES, "const AMB_PHRASE", "const ZH_NUM")
    return set(re.findall(r"case '(\w+)'", ev)) | set(re.findall(r"(\w+):'", amb))


def chips() -> set[str]:
    return set(re.findall(r"(\w+):\s*'", _section(NAMES, "export function beatShort", "export const CARD_KIND")))


def icons() -> set[str]:
    return set(re.findall(r"(\w+):\s*'", _section(ICONS, "const VERB_ICON", "export const verbIcon")))


class EventLabels(unittest.TestCase):
    def test_the_inventory_sees_the_verbs_it_must(self):
        verbs = backend_verbs()
        for v in ("estranged", "romance_rejected", "work_done", "died", "say", "sleep", "shop_opened"):
            self.assertIn(v, verbs)

    def test_every_backend_verb_has_a_zh_line(self):
        self.assertEqual(sorted(backend_verbs() - labelled()), [])

    def test_every_beat_has_an_icon_and_a_chip(self):
        beats = (set(narrative.MAJOR) | set(narrative.NOTABLE) | set(engine_mod.CHRONICLE_VERBS)) - NOT_SHOWN
        self.assertEqual(sorted(beats - icons()), [])
        self.assertEqual(sorted((set(narrative.MAJOR) | set(narrative.NOTABLE)) - chips()), [])


class StaticRevalidates(unittest.TestCase):
    def test_the_modules_are_never_served_stale(self):
        import asyncio
        from types import SimpleNamespace
        from backend.app import server

        class Resp:
            def __init__(self):
                self.headers = {}

        for path, want in (("/static/js/names.js", "no-cache"), ("/", "no-cache"), ("/api/agents", None)):
            req = SimpleNamespace(url=SimpleNamespace(path=path))
            out = asyncio.run(server.revalidate_static(req, lambda r: asyncio.sleep(0, Resp())))
            self.assertEqual(out.headers.get("Cache-Control"), want)


if __name__ == "__main__":
    unittest.main()
