"""The look of the panel: its style variables, readable text, and one main button per page."""

import re
from html.parser import HTMLParser

import pytest

from armlab.web import page
from armlab.web.app import STATIC_DIR
from tests.panel_page import html

CSS = (STATIC_DIR / "style.css").read_text(encoding="utf-8")
COLOUR = re.compile(r"--([\w-]+):\s*(?:light-dark\((#\w{6}),\s*(#\w{6})\)|(#\w{6}));")


def own_files() -> str:
    """Every file that may use or set a style variable."""
    scripts = [p for p in (STATIC_DIR / "js").rglob("*") if p.suffix in (".js", ".mjs")]
    launcher = STATIC_DIR / "launcher.html"
    return "\n".join([CSS, html(), *(p.read_text(encoding="utf-8") for p in [launcher, *scripts])])


def test_every_css_variable_is_defined():
    text = own_files()
    used = set(re.findall(r"var\(--([\w-]+)", text))
    set_here = set(re.findall(r"(?<!var\()--([\w-]+)[\"']?\s*[:,]", text))
    assert used - set_here == set()


def colours(theme: int) -> dict[str, str]:
    return {m[1]: m[4] or m[2 + theme] for m in COLOUR.finditer(CSS)}


def luminance(colour: str) -> float:
    def linear(part: str) -> float:
        value = int(part, 16) / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(colour[i : i + 2]) for i in (1, 3, 5))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(one: str, other: str) -> float:
    dark, light = sorted((luminance(one), luminance(other)))
    return (light + 0.05) / (dark + 0.05)


GROUNDS = ("bg", "surface", "raised", "raised-2", "sunken")
TEXT = [(ink, ground) for ink in ("ink", "ink-2", "ink-3") for ground in GROUNDS]
TEXT += [(tone, f"{tone}-bg") for tone in ("ok", "info", "warn", "danger")]
TEXT += [(tone, "raised") for tone in ("ok", "info", "warn", "danger")]
TEXT += [("ink", f"{tone}-bg") for tone in ("ok", "info", "warn", "danger", "soft")]
TEXT += [("ink-2", f"{tone}-bg") for tone in ("warn", "danger")]  # the facts in a confirm box
TEXT += [("on-accent", "accent"), ("on-accent", "accent-2"), ("on-estop", "estop")]
TEXT += [("on-estop", "estop-2"), ("on-estop", "rec-strong"), ("soft-ink", "soft-bg")]
TEXT += [("term-ink", "term-bg"), ("term-dim", "term-bg"), ("term-err", "term-bg")]
MARKS = [(mark, "raised") for mark in ("chart", "rec", "warn-mark", "ok")]


@pytest.mark.parametrize("theme", [0, 1], ids=["light", "dark"])
def test_text_contrast_in_both_themes(theme):
    known = colours(theme)
    ratios = {pair: contrast(known[pair[0]], known[pair[1]]) for pair in TEXT}
    assert {pair: round(r, 2) for pair, r in ratios.items() if r < 4.5} == {}
    ratios = {pair: contrast(known[pair[0]], known[pair[1]]) for pair in MARKS}
    assert {pair: round(r, 2) for pair, r in ratios.items() if r < 3} == {}


class Primaries(HTMLParser):
    """The main buttons outside a confirm box, by the text or action they carry."""

    VOID = {"input", "img", "br", "meta", "link", "use"}

    def __init__(self) -> None:
        super().__init__()
        self.open: list[bool] = []
        self.found: list[str] = []

    def handle_starttag(self, tag, attrs):
        given = dict(attrs)
        classes = (given.get("class") or "").split()
        if tag not in self.VOID:
            self.open.append("confirm" in classes)
        if "primary" in classes and not any(self.open):
            self.found.append(given.get("x-text") or "")

    def handle_startendtag(self, tag, attrs):
        pass  # <path/>: nothing in it

    def handle_endtag(self, tag):
        if tag not in self.VOID:
            self.open.pop()


# These replace each other: a form is open, or the page's own button shows.
TAKE_TURNS = {
    "control.html": 2,  # the main button, and the link to a running recording
    "record.html": 2,  # the form before a recording, "next" during it
    "simulation.html": 2,  # its two cards belong to different pages
    "datasets.html": 2,  # record the first dataset, the action of an open one
}


@pytest.mark.parametrize("path", sorted(page.TEMPLATES.glob("pages/*.html")), ids=lambda p: p.stem)
def test_no_page_has_two_primary_buttons(path):
    parser = Primaries()
    parser.feed(path.read_text(encoding="utf-8"))
    assert len(parser.found) <= TAKE_TURNS.get(path.name, 1), parser.found
    assert parser.open == [], "every element is closed"


def test_letters_are_not_smaller_than_12_px():
    sizes = re.findall(r"font(?:-size)?:[^;}]*?(\d+(?:\.\d+)?)px", CSS)
    assert sizes and min(map(float, sizes)) >= 12


def test_a_confirm_box_does_not_use_the_faint_ink():
    """The faint ink is 4.4:1 on the warning ground in the dark theme: too weak for a price."""
    known = colours(1)
    assert contrast(known["ink-3"], known["warn-bg"]) < 4.5
    assert re.search(r"\.confirm \.facts dt[^{]*\{ color: var\(--ink-2\)", CSS)


def test_view_only_is_shown_in_the_top_bar():
    """It was a full-width line under the bar on every page; the bar itself says it now."""
    top = (page.TEMPLATES / "shell/topbar.html").read_text(encoding="utf-8")
    banners = (page.TEMPLATES / "shell/banners.html").read_text(encoding="utf-8")
    assert "changeControl" not in banners
    assert 'x-show="connected && statusReady && !operator"' in top
    assert 'x-text="T.viewOnly"' in top and "changeControl('take')" in top
    assert 'x-show="connected && statusReady && operator"' in top
    assert 'x-text="T.haveControl"' in top and "changeControl('release')" in top
    # a menu in the bar must not take the place of the emergency stop
    assert top.index("changeControl('release')") < top.index('class="estop"')


def test_take_control_stays_reachable_when_the_worker_is_stale():
    top = (page.TEMPLATES / "shell/topbar.html").read_text(encoding="utf-8")
    button = re.search(r"<button[^>]*changeControl\('take'\)[^>]*>", top)[0]
    assert ':disabled="status.worker_stale"' in button and "x-show" not in button


def test_every_page_link_has_a_name_and_its_own_icon():
    side = (page.TEMPLATES / "shell/sidebar.html").read_text(encoding="utf-8")
    links = re.findall(r'<a class="navlink".*?</a>', side, re.S)
    assert len(links) == 9
    assert all(':title="T.pages.' in link and 'class="label"' in link for link in links)
    icons = [re.search(r"<svg.*?</svg>", link, re.S)[0] for link in links]
    assert len(set(icons)) == 9 and all('aria-hidden="true"' in icon for icon in icons)


def test_emergency_stop_keeps_its_place_in_the_top_bar():
    """At 200 % text on a 1280 px window it left the screen on the right. The other things in the
    bar wrap among themselves; the stop button stays at the top right."""
    top = (page.TEMPLATES / "shell/topbar.html").read_text(encoding="utf-8")
    info, stop = top.split('class="estop"')
    assert re.search(r'<header class="topbar">\s*<div class="topinfo">', info)
    assert re.search(r"</div>\s*<button $", info), "the button is beside .topinfo, not in it"
    assert "changeControl" not in stop
    rule = re.search(r"\n  \.topinfo \{(.*?)\}", CSS, re.S)[1]
    assert "flex-wrap: wrap" in rule and "min-width: 0" in rule
    assert "flex: none" in re.search(r"\n  \.estop \{(.*?)\}", CSS, re.S)[1]


@pytest.mark.parametrize("theme", [0, 1], ids=["light", "dark"])
def test_simulation_badge_has_a_distinct_readable_fill(theme):
    top = (page.TEMPLATES / "shell/topbar.html").read_text(encoding="utf-8")
    tag = re.search(r'<span[^>]*x-text="T\.simulation"[^>]*>', top)[0]
    assert 'class="lamp simulation"' in tag
    assert 'x-show="status.sim || cfg?.sim"' in tag
    rule = re.search(r"\.lamp\.simulation\s*\{([^}]+)\}", CSS)[1]
    assert "background: var(--accent)" in rule
    assert "--c: var(--on-accent)" in rule
    assert "font-weight: 700" in rule
    known = colours(theme)
    assert contrast(known["on-accent"], known["accent"]) >= 4.5
