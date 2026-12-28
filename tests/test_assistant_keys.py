"""Keys for AI apps: made once, kept only as a digest, gone when a person deletes them."""

import json
import stat
import threading
from pathlib import Path

import pytest

from armlab import oscompat
from armlab.assistant.keys import MAX_KEYS, KeyStore

NOT_A_TIME = (
    '{"keys": [{"id": "a", "name": "x", "access": "act", "created_at": NaN, "sha256": "b"}]}'
)


@pytest.fixture
def file(tmp_path):
    return tmp_path / "assistant" / "keys.json"


def test_a_key_is_found_by_its_secret_and_only_a_digest_is_stored(file):
    key, secret = KeyStore(file).make("Claude", "look")
    assert secret.startswith("armlab_") and len(secret) > 40
    found = KeyStore(file).find(secret)  # another agent, or this one after a restart
    assert found == key and (found.name, found.access) == ("Claude", "look")
    assert secret not in file.read_text(encoding="utf-8")
    assert KeyStore(file).find(secret[:-1]) is None and KeyStore(file).find("") is None


@pytest.mark.skipif(oscompat.WINDOWS, reason="POSIX permissions")
def test_only_the_owner_can_read_the_file(file):
    KeyStore(file).make("Claude", "look")
    assert stat.S_IMODE(file.stat().st_mode) == 0o600


def test_a_key_deleted_by_one_agent_ends_in_the_other(file):
    one, other = KeyStore(file), KeyStore(file)
    key, _ = one.make("Claude", "act")
    assert other.still_there(key)
    assert one.delete(key.id) and not one.delete(key.id)
    assert not other.still_there(key)


def test_agents_that_write_at_once_do_not_lose_each_others_keys(file):
    def work(name):
        store = KeyStore(file)
        for n in range(5):
            store.make(f"{name} {n}", "look")

    threads = [threading.Thread(target=work, args=(name,)) for name in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(KeyStore(file).list()) == 10


def test_keys_that_cannot_be_read_now_are_not_replaced(file, monkeypatch):
    store = KeyStore(file)
    key, secret = store.make("Claude", "look")
    before, read = file.read_text(encoding="utf-8"), Path.read_bytes

    def refused(path, *args, **kwargs):
        if path == file:
            raise PermissionError(13, "Permission denied")
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_bytes", refused)
    for change in (lambda: store.make("Codex", "look"), lambda: store.delete(key.id)):
        with pytest.raises(OSError):
            change()
    monkeypatch.undo()
    assert file.read_text(encoding="utf-8") == before and KeyStore(file).find(secret) == key


def test_a_list_that_was_read_before_a_deletion_does_not_bring_the_key_back(file, monkeypatch):
    store = KeyStore(file)
    key, secret = store.make("Claude", "look")
    read, was_read, go_on = Path.read_bytes, threading.Event(), threading.Event()

    def slow(path):
        text = read(path)
        if threading.current_thread() is listing:
            was_read.set()
            go_on.wait(5)
        return text

    monkeypatch.setattr(Path, "read_bytes", slow)
    listing = threading.Thread(target=store.list)
    deleting = threading.Thread(target=store.delete, args=(key.id,))
    listing.start()
    assert was_read.wait(5)
    deleting.start()
    deleting.join(0.3)  # done by now, or waiting for the list
    go_on.set()
    listing.join(5)
    deleting.join(5)
    assert store.find(secret) is None


def test_looking_for_a_key_does_not_touch_the_disk(file, monkeypatch):
    """The event loop asks for every request, and E-STOP waits behind it."""
    store = KeyStore(file)
    _, secret = store.make("Claude", "look")

    used = []
    with monkeypatch.context() as patch:
        for name in ("stat", "open", "read_bytes"):
            patch.setattr(Path, name, lambda path, *args, **kwargs: used.append(path))
        found = store.find(secret), store.find("armlab_other")
    assert used == [] and found[0] is not None and found[1] is None


@pytest.mark.parametrize("text", ["{", "[]", '{"keys": [{"id": 3}]}', '{"keys": 4}', NOT_A_TIME])
def test_a_damaged_file_opens_nothing_and_is_kept_aside(file, text):
    file.parent.mkdir(parents=True)
    file.write_text(text, encoding="utf-8")
    store = KeyStore(file)
    assert store.list() == []
    _, secret = store.make("Claude", "look")
    assert store.find(secret)
    assert file.with_suffix(".json.broken").read_text(encoding="utf-8") == text


@pytest.mark.parametrize(
    "name, access", [("", "look"), ("  ", "look"), ("x" * 41, "look"), ("a\nb", "look")]
)
def test_a_name_that_cannot_be_shown_is_refused(file, name, access):
    with pytest.raises(ValueError, match="1 to 40"):
        KeyStore(file).make(name, access)


def test_an_unknown_permission_and_a_used_name_are_refused(file):
    store = KeyStore(file)
    with pytest.raises(ValueError, match="look or act"):
        store.make("Claude", "admin")
    store.make("Claude", "look")
    with pytest.raises(ValueError, match="already"):
        store.make(" claude ", "act")


def test_there_is_a_most(file):
    store = KeyStore(file)
    for n in range(MAX_KEYS):
        store.make(f"app {n}", "look")
    with pytest.raises(ValueError, match="Delete one"):
        store.make("one more", "look")
    assert len(json.loads(file.read_text(encoding="utf-8"))["keys"]) == MAX_KEYS


def test_picture_permission_roundtrip_and_legacy(file):
    store = KeyStore(file)
    key, secret = store.make("Pictures", "look", pictures=True)
    assert KeyStore(file).find(secret).pictures is True
    payload = json.loads(file.read_text())
    del payload["keys"][0]["pictures"]
    file.write_text(json.dumps(payload))
    assert KeyStore(file).find(secret).pictures is False
    payload["keys"][0]["pictures"] = 1
    file.write_text(json.dumps(payload))
    assert KeyStore(file).find(secret) is None
    assert key.pictures


def test_the_key_of_the_panel_lives_only_in_memory(file):
    store = KeyStore(file)
    secret = store.open_panel(pictures=False)
    key = store.find(secret)
    assert key is not None and (key.via, key.access, key.pictures) == ("panel", "act", False)
    assert store.still_there(key)
    assert store.list() == [] and not file.exists()
    assert KeyStore(file).find(secret) is None  # another agent does not know it


def test_the_key_of_the_panel_ends_when_it_is_closed_or_made_anew(file):
    store = KeyStore(file)
    first = store.open_panel(pictures=False)
    key = store.find(first)
    second = store.open_panel(pictures=True)
    assert store.find(first) is None and not store.still_there(key)
    now = store.find(second)
    assert now.pictures
    store.make("Claude", "act")  # a change of the file leaves it alone
    assert store.find(second) == now
    store.close_panel()
    assert store.find(second) is None and not store.still_there(now)


def test_a_file_cannot_say_that_a_key_is_that_of_the_panel(file):
    _, secret = KeyStore(file).make("Claude", "act")
    rows = json.loads(file.read_text(encoding="utf-8"))
    assert "via" not in rows["keys"][0]  # nor does it need to
    rows["keys"][0]["via"] = "panel"
    file.write_text(json.dumps(rows), encoding="utf-8")
    assert KeyStore(file).find(secret).via == "app"


def test_an_app_cannot_have_the_name_of_the_panel_assistant(file):
    with pytest.raises(ValueError, match="Choose another name"):
        KeyStore(file).make("panel ASSISTANT", "look")
