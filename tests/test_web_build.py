"""The addresses of both panels, and that the compiled one belongs to its source."""

import hashlib
import json
import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from armlab.web import app as webapp
from tests.panel_page import html
from tests.test_web_app import FakeWorker

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"


@pytest.fixture
def static(tmp_path, monkeypatch):
    """A static folder of its own, so the tests do not depend on a compiled panel."""
    (tmp_path / "app" / "assets").mkdir(parents=True)
    monkeypatch.setattr(webapp, "STATIC_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def client(static):
    app = webapp.create_app(FakeWorker(), sessions=None)
    with TestClient(app, base_url="http://localhost") as made:
        yield made


def test_the_new_panel_is_the_start_page(client, static):
    (static / "app" / "index.html").write_text("<html>new panel é</html>", encoding="utf-8")
    page = client.get("/")
    assert page.status_code == 200 and page.text == "<html>new panel é</html>"
    assert page.headers["content-type"].startswith("text/html")
    assert page.headers["cache-control"] == "no-cache"


def test_the_old_panel_is_still_there(client):
    page = client.get("/old")
    assert page.status_code == 200 and page.text == html()
    assert page.headers["cache-control"] == "no-store"
    # its own links stay in it: only the one to the new panel leaves
    leaving = re.findall(r'href="(/(?!static/)[^"]*)"', page.text)
    assert leaving == ["/"]


@pytest.mark.parametrize("path", ["/next", "/next/", "/next?from=bookmark"])
def test_bookmarks_still_open(client, static, path):
    """A browser keeps the fragment (page, pairing ticket) only when the target names none."""
    (static / "app" / "index.html").write_text("<html>new</html>", encoding="utf-8")
    moved = client.get("/next", follow_redirects=False)
    assert moved.status_code == 307 and moved.headers["location"] == "/"
    assert moved.headers["cache-control"] == "no-store"  # the next version may use the address
    page = client.get(path)
    assert page.text == "<html>new</html>" and page.url.path == "/"


def test_the_new_panel_needs_no_eval(client, static):
    (static / "app" / "index.html").write_text("<html></html>", encoding="utf-8")
    new = client.get("/").headers["content-security-policy"]
    assert "unsafe-eval" not in new
    assert "script-src 'self';" in new
    assert "frame-ancestors 'none'" in new
    assert "'unsafe-eval'" in client.get("/old").headers["content-security-policy"]


def test_without_a_build_the_start_page_leads_to_the_old_panel(client):
    page = client.get("/")
    assert page.status_code == 503
    assert "npm run build" in page.text and 'href="/old"' in page.text
    policy = page.headers["content-security-policy"]
    assert "script-src 'self';" in policy
    assert "<script>" not in page.text  # the policy would block it
    # A one-time ticket is in the fragment, which a plain link would drop.
    assert '<script src="/static/js/nobuild.js"></script>' in page.text
    assert client.get("/old").status_code == 200


@pytest.mark.parametrize("path", ["/", "/old", "/next"])
def test_every_address_checks_the_host(client, path):
    answer = client.get(path, headers={"Host": "evil.example"}, follow_redirects=False)
    assert answer.status_code == 403


def test_only_files_named_by_their_content_are_kept_by_the_browser(client, static):
    (static / "app" / "assets" / "index-abc123.js").write_text("1", encoding="utf-8")
    (static / "app" / "build.json").write_text("{}", encoding="utf-8")
    kept = client.get("/static/app/assets/index-abc123.js")
    assert kept.headers["cache-control"] == "public, max-age=31536000, immutable"
    # a missing file must not be remembered as missing: the next version may bring it
    gone = client.get("/static/app/assets/old.js")
    assert gone.status_code == 404 and gone.headers["cache-control"] == "no-cache"
    assert client.get("/static/app/build.json").headers["cache-control"] == "no-cache"


def source_digest() -> str:
    """The same rule as web/scripts/stamp.mjs."""
    files = [WEB / name for name in ("index.html", "package-lock.json", "vite.config.ts")]
    for folder in ("public", "src"):
        files += [path for path in (WEB / folder).rglob("*") if path.is_file()]
    digest = hashlib.sha256()
    for name in sorted(path.relative_to(WEB).as_posix() for path in files):
        if ".test." in name or name.startswith("src/test/") or name.endswith(".DS_Store"):
            continue
        content = hashlib.sha256((WEB / name).read_bytes()).hexdigest()
        digest.update(f"{name}\0{content}\n".encode())
    return digest.hexdigest()


@pytest.mark.skipif(
    os.environ.get("ARMLAB_CHECK_BUILD") != "1", reason="the panel is compiled before a merge"
)
def test_built_panel_matches_the_source():
    stamp = json.loads((ROOT / "armlab/web/static/app/build.json").read_text(encoding="utf-8"))
    assert stamp["source"] == source_digest(), "run: cd web && npm run build"
