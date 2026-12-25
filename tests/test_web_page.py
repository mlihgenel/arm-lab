"""The panel page is put together from armlab/web/templates once, when the agent starts."""

import base64
import hashlib
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from armlab.sim import scenelook
from armlab.web import page
from armlab.web.app import create_app
from tests.panel_page import html
from tests.test_web_app import FakeWorker

ROOT = Path(__file__).parents[1]


def write(folder: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return folder


def test_parts_take_the_place_of_their_include_line(tmp_path):
    folder = write(
        tmp_path,
        {
            "index.html": "<main>\n  <!-- include: pages/a.html -->\n</main>\n",
            "pages/a.html": "<p>Çok</p>\n<!-- include: parts/b.html -->\n",
            "parts/b.html": "<!-- a note -->\n<b>b</b>\n",
        },
    )
    assert page.render(folder) == "<main>\n<p>Çok</p>\n<!-- a note -->\n<b>b</b>\n</main>\n"


@pytest.mark.parametrize("name", ["gone.html", "../secret.html", "/etc/hosts", "pages"])
def test_missing_or_outside_include_is_refused(tmp_path, name):
    write(tmp_path, {"secret.html": "secret", "t/pages/a.html": "a"})
    folder = write(tmp_path / "t", {"index.html": f"<!-- include: {name} -->\n"})
    with pytest.raises(ValueError, match=re.escape(name)):
        page.render(folder)


def test_link_leaving_the_folder_is_refused(tmp_path):
    write(tmp_path, {"secret.html": "secret"})
    folder = write(tmp_path / "t", {"index.html": "<!-- include: a.html -->\n"})
    try:
        (folder / "a.html").symlink_to(tmp_path / "secret.html")
    except OSError:
        pytest.skip("links need a permission here")
    with pytest.raises(ValueError, match="a.html"):
        page.render(folder)


def test_include_cycle_is_refused(tmp_path):
    folder = write(
        tmp_path,
        {
            "index.html": "<!-- include: a.html -->\n",
            "a.html": "<!-- include: b.html -->\n",
            "b.html": "<!-- include: a.html -->\n",
        },
    )
    with pytest.raises(ValueError, match="a.html"):
        page.render(folder)


@pytest.mark.parametrize(
    "line", ["<p><!-- include: a.html --></p>", "<!--include: a.html -->", "<!-- include: -->"]
)
def test_include_that_would_stay_a_comment_is_refused(tmp_path, line):
    folder = write(tmp_path, {"index.html": line + "\n", "a.html": "a\n"})
    with pytest.raises(ValueError, match="include"):
        page.render(folder)


def test_every_part_is_used():
    """A part nobody includes is a page that silently disappeared."""
    used = {"index.html"}
    files = {p.relative_to(page.TEMPLATES).as_posix(): p for p in page.TEMPLATES.rglob("*.html")}
    for path in files.values():
        used |= set(re.findall(r"<!-- include: (\S+) -->", path.read_text(encoding="utf-8")))
    assert used == set(files)


def test_camera_and_3d_view_exist_once():
    """A second copy, or one rebuilt on a page change, would restart the stream and WebGL."""
    text = html()
    assert text.count('x-ref="cam"') == 1
    assert text.count('id="view3d"') == 1


def test_old_serves_the_composed_page_with_its_policy():
    with TestClient(create_app(FakeWorker(), sessions=None), base_url="http://127.0.0.1") as client:
        answer = client.get("/old")
    assert answer.status_code == 200
    assert answer.headers["content-type"] == "text/html; charset=utf-8"
    assert "no-store" in answer.headers["cache-control"]
    assert answer.content.decode("utf-8") == html()
    script = re.search(r'<script type="importmap">(.*?)</script>', answer.text, re.S).group(1)
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert f"'sha256-{digest}'" in answer.headers["content-security-policy"]


def test_static_index_is_gone():
    """It opened the panel without its security policy."""
    with TestClient(create_app(FakeWorker(), sessions=None), base_url="http://127.0.0.1") as client:
        assert client.get("/static/index.html").status_code == 404
        assert client.get("/static/style.css").status_code == 200


def test_wheel_contains_the_templates(tmp_path):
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
    parts = {
        f"armlab/web/templates/{p.relative_to(page.TEMPLATES).as_posix()}"
        for p in page.TEMPLATES.rglob("*.html")
    }
    assert parts and parts <= names
    assert {f"armlab/web/static/assets/table/{n}.png" for n in scenelook.MATERIALS} <= names


def test_the_sidebar_links_to_the_new_panel():
    assert '<a class="navlink newpanel" href="/"' in html()
