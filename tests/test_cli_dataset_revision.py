import json

from armlab.cli import main
from armlab.jobs import lock_dataset


def test_cli_revision_prints_digest_and_status(tmp_path, capsys):
    path = tmp_path / "sample"
    (path / "meta").mkdir(parents=True)
    (path / "meta/info.json").write_text("{}")
    args = ["dataset", "revision", str(path), "--device", "mock"]
    assert main([*args, "--json", "--rehash"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "unverified" and len(result["digest"]) == 64
    assert main(args) == 0
    assert result["digest"] in capsys.readouterr().out
    with lock_dataset(path):
        assert main(args) == 2
