import hashlib
import json
from pathlib import Path

import pytest

from armlab import dataset_revision as rev
from armlab.transfer_files import dataset_files

VIDEO = "videos/front/chunk-000/file-000.mp4"


@pytest.fixture
def ds(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    p = tmp_path / "sample"
    (p / VIDEO).parent.mkdir(parents=True)
    (p / VIDEO).write_bytes(b"abc")
    (p / "meta").mkdir()
    (p / "meta/info.json").write_text("{}")
    (p / "meta/armlab.json").write_text('{"episodes_saved":1}')
    return p


def digest(ds):
    return rev.content_digest(rev.manifest(ds))


def test_digest_is_stable_and_independent_of_walk_order(ds):
    entries = rev.manifest(ds)
    expected = "\n".join(f"{e['path']}\0{e['bytes']}\0{e['sha256']}" for e in entries)
    assert rev.content_digest(entries[::-1]) == hashlib.sha256(expected.encode()).hexdigest()


def test_same_episode_count_different_video_bytes_changes_digest(ds):
    before = digest(ds)
    (ds / VIDEO).write_bytes(b"def")
    assert digest(ds) != before


def test_sidecar_transfer_history_does_not_change_digest(ds):
    before = digest(ds)
    (ds / "meta/armlab.json").write_text(
        json.dumps(dict(episodes_saved=1, hub={}, revision={}, transfers=[1]))
    )
    assert digest(ds) == before


def test_manifest_covers_exactly_transfer_files(ds):
    (ds / "meta/private").touch()
    entries = rev.manifest(ds)
    assert [e["path"] for e in entries] == sorted(dataset_files(ds))
    assert {e["path"]: e["bytes"] for e in entries} == dataset_files(ds)


def test_no_absolute_paths_in_manifest(ds):
    assert all(not Path(e["path"]).is_absolute() for e in rev.manifest(ds))


def test_cache_skips_unchanged_files_and_rehashes_changed_ones(ds, monkeypatch):
    calls = []
    original = rev._hash_file

    def count(path, *args):
        calls.append(path)
        return original(path, *args)

    monkeypatch.setattr(rev, "_hash_file", count)
    cache = rev.HashCache.load()
    first = rev.manifest(ds, cache=cache)
    cache.save()
    calls.clear()
    assert rev.manifest(ds, cache=rev.HashCache.load()) == first
    assert not calls
    (ds / VIDEO).write_bytes(b"abcd")
    assert rev.manifest(ds, cache=cache) != first
    assert calls == [ds / VIDEO]
    rev.manifest(ds, cache=rev.HashCache.load(rehash=True))
    assert ds / "meta/info.json" in calls


def test_large_file_is_read_in_chunks(ds, monkeypatch):
    (ds / VIDEO).write_bytes(b"a" * 3000000)
    sizes = []
    original = Path.open

    class Reader:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.file.close()

        def read(self, size=-1):
            sizes.append(size)
            return self.file.read(size)

    def opened(path, *args, **kwargs):
        file = original(path, *args, **kwargs)
        if path != ds / VIDEO:
            return file
        reader = Reader()
        reader.file = file
        return reader

    monkeypatch.setattr(Path, "open", opened)
    progress = []
    entries = rev.manifest(ds, progress=lambda a, b: progress.append((a, b)))
    assert len(sizes) >= 3 and all(0 < s <= 2**20 for s in sizes)
    assert progress[-1] == (sum(e["bytes"] for e in entries),) * 2


def test_record_revision_writes_sidecar_when_writable(ds):
    result = rev.record_revision(ds, rev.manifest(ds))
    assert (
        result
        == rev.read_revision(ds)
        == json.loads((ds / "meta/armlab.json").read_text())["revision"]
    )
    assert result["digest"] == digest(ds) and result["files"] == 3
    assert result["bytes"] == sum(dataset_files(ds).values())


@pytest.mark.skipif(__import__("os").name == "nt", reason="POSIX mode bits")
def test_record_revision_falls_back_to_state_dir_when_read_only(ds, monkeypatch):
    ds.chmod(0o555)
    try:
        monkeypatch.setattr(rev, "update_sidecar", lambda *_: pytest.fail("write attempted"))
        result = rev.record_revision(ds, rev.manifest(ds))
        assert rev.read_revision(ds) == result
        assert list((ds.parent / "state/revisions").glob("sample-????????.json"))
    finally:
        ds.chmod(0o755)


def test_read_only_dataset_is_not_written(ds):
    side = ds / "meta/armlab.json"
    side.unlink()
    assert rev.read_revision(ds) is None
    assert rev.record_revision(ds, rev.manifest(ds)) == rev.read_revision(ds)
    assert not side.exists()


def test_local_status_unverified_without_hub_record(ds):
    assert rev.local_status(ds) == "unverified"


def test_local_status_uploaded_when_digest_matches(ds):
    side = ds / "meta/armlab.json"
    data = json.loads(side.read_text())
    data["hub"] = {"digest": digest(ds), "verified": True, "revision": "abc"}
    side.write_text(json.dumps(data))
    assert rev.local_status(ds) == "uploaded"
    (ds / "meta/tasks.jsonl").touch()
    assert rev.local_status(ds) == "local_changes"
    data["hub"]["verified"] = False
    side.write_text(json.dumps(data))
    assert rev.local_status(ds) == "unverified"


@pytest.mark.parametrize("status", ["in_progress", "incomplete"])
def test_unfinished_dataset_rejected(ds, status):
    (ds / "meta/armlab.json").write_text(json.dumps({"recording_status": status}))
    with pytest.raises(RuntimeError, match="dataset was not completed"):
        rev.manifest(ds)


def uploaded(ds):
    entries = rev.cached_manifest(ds)
    side = ds / "meta/armlab.json"
    data = json.loads(side.read_text())
    data["hub"] = dict(
        digest=rev.content_digest(entries),
        verified=True,
        revision="a" * 40,
        files=len(entries),
        last_check=dict(state="unreachable", checked_at="2026-12-22T14:20:00", detail="private"),
    )
    side.write_text(json.dumps(data))


def test_quick_status_never_reads_file_contents(ds, monkeypatch):
    uploaded(ds)
    original = Path.open

    def guarded(self, *args, **kwargs):
        if self in (ds / VIDEO, ds / "meta/info.json"):
            pytest.fail("payload read")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded)
    monkeypatch.setattr(rev, "_hash_file", lambda *_: pytest.fail("hash"))
    assert rev.quick_status(ds) == "uploaded"
    (ds / "meta/tasks.jsonl").touch()
    assert rev.quick_status(ds) == "local_changes"


def test_quick_status_unverified_without_cache(ds):
    uploaded(ds)
    rev.HashCache.load().path.unlink()
    assert rev.quick_status(ds) == "unverified"


def test_quick_status_local_changes_after_file_touch(ds):
    uploaded(ds)
    (ds / VIDEO).write_bytes(b"changed")
    assert rev.quick_status(ds) == "local_changes"
    rev.cached_manifest(ds)
    assert rev.quick_status(ds) == "local_changes"


def test_list_row_has_revision_status_and_last_hub_state(ds):
    from armlab.recording import list_datasets

    uploaded(ds)
    row = list_datasets(ds.parent, [])[0]
    assert row["revision_status"] == "uploaded"
    assert row["hub_state"] == dict(state="unreachable", checked_at="2026-12-22T14:20:00")


def test_read_only_dataset_label_uses_state_dir_record(ds):
    (ds / "meta/armlab.json").unlink()
    entries = rev.cached_manifest(ds)
    file = rev.history_file(ds)
    file.parent.mkdir(exist_ok=True)
    file.write_text(
        json.dumps(
            dict(hub=dict(verified=True, digest=rev.content_digest(entries), revision="a" * 40))
        )
    )
    assert rev.quick_status(ds) == "uploaded"


def test_list_row_has_the_uploaded_commit(ds):
    from armlab.recording import list_datasets

    assert list_datasets(ds.parent, [])[0]["hub_revision"] is None
    uploaded(ds)
    assert list_datasets(ds.parent, [])[0]["hub_revision"] == "a" * 40


@pytest.mark.parametrize("change", [{"revision": "main"}, {"revision": 7}, {"verified": False}])
def test_list_row_hides_an_unusable_commit(ds, change):
    from armlab.recording import list_datasets

    uploaded(ds)
    side = ds / "meta/armlab.json"
    data = json.loads(side.read_text())
    data["hub"].update(change)
    side.write_text(json.dumps(data))
    assert list_datasets(ds.parent, [])[0]["hub_revision"] is None


@pytest.mark.parametrize("rehash", [False, True])
def test_saving_the_hash_cache_keeps_what_others_wrote(ds, rehash):
    """The agent and a job hash different datasets at once; --rehash redoes only one of them."""
    mine = rev.HashCache.load(rehash=rehash)
    other = rev.HashCache.load()
    other.store("/elsewhere/file", 1, 2, "a" * 64)
    other.save()
    rev.manifest(ds, cache=mine)
    mine.save()
    records = rev.HashCache.load().records
    assert "/elsewhere/file" in records and str((ds / VIDEO).resolve()) in records
