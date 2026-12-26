# Copyright 2026 NG-NeXT Tech Private Limited
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The console's colours are named in one place (static/app.css) and can be read, by day and in the dark."""
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent / "sutradhar_console"
CSS = (HERE / "static" / "app.css").read_text(encoding="utf-8")


def themes() -> tuple[dict, dict]:
    day, dark = {}, {}
    for m in re.finditer(r"(@media \(prefers-color-scheme: dark\) \{\s*)?:root \{([^}]*)\}", CSS):
        (dark if m.group(1) else day).update(re.findall(r"--([a-z-]+):\s*(#[0-9a-fA-F]{6})", m.group(2)))
    return day, {**day, **dark}


def contrast(a: str, b: str) -> float:
    def light(h: str) -> float:
        parts = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        return sum(w * (x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4) for w, x in zip((0.2126, 0.7152, 0.0722), parts))
    x, y = sorted((light(a), light(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def test_words_can_be_read_on_every_ground():
    for name, t in zip(("day", "dark"), themes()):
        assert {"paper", "card", "side", "hover", "on", "ink", "soft", "mute", "accent", "accent-ink", "ok", "warn", "warn-ink"} <= set(t), name
        poor = [(w, g, round(contrast(t[w], t[g]), 1)) for g in ("paper", "card", "side", "hover", "on") for w in ("ink", "soft", "accent", "ok", "warn")
                if contrast(t[w], t[g]) < 4.5]
        poor += [("mute", g, round(contrast(t["mute"], t[g]), 1)) for g in ("paper", "card") if contrast(t["mute"], t[g]) < 4.5]
        poor += [(a, b, round(contrast(t[a], t[b]), 1)) for a, b in (("accent-ink", "accent"), ("warn-ink", "warn")) if contrast(t[a], t[b]) < 4.5]
        assert not poor, f"{name}: too little contrast: {poor}"


def test_the_phone_bar_and_the_installed_app_have_the_papers_colour():
    day, dark = themes()
    base = (HERE / "templates" / "base.html").read_text(encoding="utf-8")
    man = json.loads((HERE / "static" / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert re.findall(r'name="theme-color" content="(#[0-9a-f]{6})"', base) == [day["paper"], dark["paper"]]
    assert man["theme_color"] == man["background_color"] == day["paper"]
