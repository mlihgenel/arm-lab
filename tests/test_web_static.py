"""The files that the agent serves beside the compiled panel: the list of devices, the drawings of
the arm, the logo and the fonts."""

from __future__ import annotations

import json
import re
import shutil
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from armlab.sim import scenelook
from armlab.web.app import MIME_TYPES

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "armlab/web/static"
PYPROJECT = (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def test_nothing_is_loaded_from_another_site():
    for path in STATIC.rglob("*"):
        if path.suffix not in (".html", ".js", ".css", ".json"):
            continue
        text = path.read_text(encoding="utf-8")
        # react.dev/errors/ is text in React's own error messages, nothing is loaded from there
        # and the bridge is in the command that a person copies to connect an AI app
        version = r"\$\{[^{}]*(?:\$\{\w+\})?[^{}]*\}"  # chosen while the panel runs
        bridge = rf"github\.com/mlihgenel/arm-lab{version}#subdirectory=mcp-bridge"
        allowed = rf"127\.0\.0\.1|localhost|www\.w3\.org/|react\.dev/errors/|{bridge}"
        assert not re.search(rf"https?://(?!{allowed})", text), path.name


def test_only_what_a_page_uses_is_in_the_package():
    """The old panel is gone, with its library, its scripts and its copy of three.js."""
    beside = {p.relative_to(STATIC).as_posix() for p in STATIC.rglob("*") if p.is_file()}
    beside = {name for name in beside if not name.startswith(("app/", "assets/", "vendor/fonts/"))}
    assert beside == {"launcher.html", "launcher.css", "js/launcher.js", "js/theme.js"}
    assert not (ROOT / "armlab/web/templates").exists()
    fonts = set(re.findall(r"/static/vendor/fonts/([\w-]+\.woff2)", read("launcher.css")))
    assert fonts == {p.name for p in (STATIC / "vendor/fonts").glob("*.woff2")}
    for name in re.findall(r'(?:src|href)="/static/([^"]+)"', read("launcher.html")):
        assert (STATIC / name).is_file(), name


def test_every_static_file_has_a_mime_type():
    for path in STATIC.rglob("*"):
        if path.is_dir() or path.name.startswith("."):
            continue
        if path.suffix not in {".html", ".md", ".txt", ""}:
            assert path.suffix in MIME_TYPES, path.name


def test_the_wheel_has_every_static_file(tmp_path):
    """Built from a copy, so that the source tree gets no build files."""
    pytest.importorskip("setuptools", "77")

    for name in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copy(ROOT / name, tmp_path / name)
    ignore = shutil.ignore_patterns("__pycache__")
    shutil.copytree(ROOT / "armlab", tmp_path / "armlab", ignore=ignore)
    build = "from setuptools.build_meta import build_wheel; print(build_wheel('out'))"
    run = subprocess.run(
        [sys.executable, "-c", build], cwd=tmp_path, capture_output=True, text=True
    )
    assert run.returncode == 0, run.stderr[-2000:]
    names = set(zipfile.ZipFile(next((tmp_path / "out").glob("*.whl"))).namelist())
    files = [p for p in STATIC.rglob("*") if p.is_file() and not p.name.startswith(".")]
    assert {f"armlab/web/static/{p.relative_to(STATIC).as_posix()}" for p in files} <= names
    assert {f"armlab/web/static/assets/table/{n}.png" for n in scenelook.MATERIALS} <= names


def test_vendored_files_carry_their_licences():
    for name in ("assets/so101/LICENSE", "vendor/fonts/Anton-OFL.txt"):
        assert (STATIC / name).is_file(), name
    listed = re.search(r"license-files = \[(.*?)\]", PYPROJECT, re.S)
    assert listed is not None
    for pattern in re.findall(r'"([^"]+)"', listed[1]):
        assert list(ROOT.glob(pattern)), pattern
    assert "armlab/web/static/assets/so101/LICENSE" in listed[1]


def test_every_page_has_the_icon_of_arm_lab_in_its_tab():
    """The panel, and the list of devices that `armlab open` shows first."""
    pages = {
        "panel": (ROOT / "web/index.html").read_text(encoding="utf-8"),
        "devices": read("launcher.html"),
    }
    for page, html in pages.items():
        for name in ("favicon.svg", "favicon.png", "apple-touch-icon.png"):
            assert f'href="/static/assets/brand/{name}"' in html, page
    for name in ("favicon.png", "apple-touch-icon.png"):
        assert (STATIC / "assets/brand" / name).read_bytes().startswith(b"\x89PNG")
    for theme in ("light", "dark"):
        assert f"/static/assets/brand/logo-{theme}.svg" in pages["devices"]


def test_the_logo_is_the_same_drawing_everywhere():
    """The gripper: alone in the panel, in the orange box of the icon, and there beside the name."""
    brand = STATIC / "assets/brand"
    paths = re.compile(r'"(M[^"]+)"')

    def points(drawing):
        return [float(number) for number in re.findall(r"-?\d+\.?\d*", drawing)]

    icon = (brand / "favicon.svg").read_text(encoding="utf-8")
    logo = (ROOT / "web/src/shell/Logo.tsx").read_text(encoding="utf-8")
    ink, accent = re.findall(r'^const (?:INK|ACCENT) = "(M[^"]+)"', logo, re.M)
    for panel, copy in zip((ink, accent), paths.findall(icon), strict=True):
        assert re.sub(r"[^A-Z]", "", panel) == re.sub(r"[^A-Z]", "", copy)
        # the panel has it where it stood in the older logo, 52.5 to the right and 109 down
        moved = [n - (109 if i % 2 else 52.5) for i, n in enumerate(points(panel))]
        assert moved == pytest.approx(points(copy), abs=0.11)
    for theme in ("light", "dark"):
        drawing = (brand / f"logo-{theme}.svg").read_text(encoding="utf-8")
        assert all(path in drawing for path in paths.findall(icon))
        assert "<text" not in drawing  # GitHub does not have the font
        assert (ROOT / f"docs/img/logo-{theme}.svg").read_text(encoding="utf-8") == drawing
        assert f"docs/img/logo-{theme}.svg" in (ROOT / "README.md").read_text(encoding="utf-8")
    for file in brand.glob("*.svg"):
        svg = file.read_text(encoding="utf-8")
        assert svg.startswith("<svg") and "<script" not in svg, file.name


def test_the_3d_model_matches_the_arm():
    info = json.loads(read("assets/so101/so101.json"))
    for arm in ("follower", "leader"):
        joints = [j["name"] for j in info["arms"][arm]["joints"] if j["type"] != "fixed"]
        assert sorted(joints) == sorted(
            ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"]
        )
        data = (STATIC / "assets/so101" / info["arms"][arm]["model"]).read_bytes()
        magic, version, length = struct.unpack("<4sII", data[:12])
        assert (magic, version, length) == (b"glTF", 2, len(data))
        assert len(data) < 700_000
        size, kind = struct.unpack("<I4s", data[12:20])
        assert kind == b"JSON"
        names = {n.get("name") for n in json.loads(data[20 : 20 + size])["nodes"]}
        links = {info["arms"][arm]["root"]} | {j["child"] for j in info["arms"][arm]["joints"]}
        assert links <= names


def test_every_colour_of_the_device_list_is_defined():
    css = read("launcher.css")
    assert set(re.findall(r"var\(--([\w-]+)", css)) <= set(re.findall(r"--([\w-]+):", css))


def luminance(colour: str) -> float:
    def linear(part: str) -> float:
        value = int(part, 16) / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(colour[i : i + 2]) for i in (1, 3, 5))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


GROUNDS = ("bg", "surface", "raised", "raised-2", "sunken")
TEXT = [(ink, ground) for ink in ("ink", "ink-2") for ground in GROUNDS]
TEXT += [("ok", "ok-bg"), ("danger", "danger-bg")]


@pytest.mark.parametrize("theme", [1, 2], ids=["light", "dark"])
def test_the_device_list_can_be_read_in_both_themes(theme):
    pair = re.compile(r"--([\w-]+):\s*light-dark\((#\w{6}),\s*(#\w{6})\)")
    colours = {m[1]: m[1 + theme] for m in pair.finditer(read("launcher.css"))}
    for ink, ground in TEXT:
        dark, light = sorted((luminance(colours[ink]), luminance(colours[ground])))
        assert (light + 0.05) / (dark + 0.05) >= 4.5, (ink, ground)
