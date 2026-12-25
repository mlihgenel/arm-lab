"""Policy kind registry: ACT only today, without importing LeRobot or torch at startup."""

from __future__ import annotations

import dataclasses
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from armlab import training, trainruns
from armlab.web import app as webapp

COMMIT = "a" * 40
PARENT_COMMIT = "b" * 40


def test_act_recipes_keep_their_digest():
    from armlab import policykinds

    if (training.LEROBOT, training.PACKAGES_BEFORE) != ("lerobot[training]==0.7.1", "2026-12-20"):
        pytest.skip("the packages changed, and the digest with them")
    act = policykinds.kind("act")
    scratch = training.TrainSpec(
        dataset="me/data",
        revision=COMMIT,
        output=f"me/data-{act.name}-1",
        policy=act.name,
        steps=2000,
    )
    resume = training.TrainSpec(
        dataset="me/data",
        revision=COMMIT,
        output=f"me/data-{act.name}-2",
        policy=act.name,
        steps=4000,
        start="resume",
        parent=f"me/data-{act.name}-1",
        parent_revision=PARENT_COMMIT,
        base_step=2000,
    )
    finetune = training.TrainSpec(
        dataset="me/other",
        revision=COMMIT,
        output=f"me/other-{act.name}-3",
        policy=act.name,
        steps=2000,
        start="finetune",
        parent=f"me/data-{act.name}-1",
        parent_revision=PARENT_COMMIT,
    )
    assert scratch.digest() == "bf3f1309b8919f92c7dfbcfdf9ca01e3d968d2c24e27864644adb866832a4f8f"
    assert resume.digest() == "ec71292221275ffbe22f0d7652f8aafbae4426ca81301e648a5f669fd7046a90"
    assert finetune.digest() == "201fa0871c56f88caa71d4b774ebdaf2ad0f00b5cb336ca17f6dc37da6397cc4"


def test_an_unknown_kind_names_the_known_ones():
    from armlab import policykinds

    assert list(policykinds.KINDS) == ["act"]
    act = policykinds.kind("act")
    assert isinstance(act, policykinds.PolicyKind)
    assert act.name == "act" and act.title == "ACT"
    with pytest.raises(dataclasses.FrozenInstanceError):
        act.name = "other"  # type: ignore[misc]

    for unknown in ("smolvla", "", "ACT", None):
        with pytest.raises(ValueError) as exc:
            policykinds.kind(unknown)  # type: ignore[arg-type]
        message = str(exc.value)
        assert "act" in message
        assert repr(unknown) in message


def test_nothing_imports_lerobot_at_start():
    script = """
import sys
import armlab
import armlab.policykinds
import armlab.training
import armlab.trainruns
import armlab.policymodels
import armlab.web.app
import armlab.cli

bad = sorted(
    name for name in sys.modules
    if name in ("lerobot", "torch") or name.startswith(("lerobot.", "torch."))
)
assert not bad, f"heavy packages imported at startup: {bad}"
"""
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_act_wiring_across_training_trainruns_and_lerobot_policy(tmp_path, monkeypatch):
    from armlab import policykinds
    from armlab.hw import lerobot_policy

    act = policykinds.kind("act")
    assert lerobot_policy.POLICY_TYPE == act.name
    assert trainruns.output_name("me", "demo", "0123456789ab") == "me/demo-act-0123456789ab"
    with pytest.raises(ValueError, match="act"):
        trainruns.output_name("me", "demo", "0123456789ab", policy="smolvla")

    assert training.dataset_problems({}) == act.dataset_problems({})
    assert training.model_problems({"type": "smolvla"}, {"features": {}}) == act.model_problems(
        {"type": "smolvla"}, {"features": {}}
    )

    seen = []

    def fake_load(folder, device=None):
        seen.append((folder, device))
        return "loaded"

    monkeypatch.setattr(lerobot_policy, "_load_act", fake_load)
    (tmp_path / "config.json").write_text('{"type": "act"}', encoding="utf-8")
    assert lerobot_policy.load(tmp_path, device="cpu") == "loaded"
    assert act.load(tmp_path, "cpu") == "loaded"
    assert seen == [(tmp_path, "cpu"), (tmp_path, "cpu")]

    (tmp_path / "config.json").write_text('{"type": "smolvla"}', encoding="utf-8")
    with pytest.raises(ValueError, match="ACT.*smolvla"):
        lerobot_policy.load(tmp_path, device="cpu")


def test_policy_kinds_endpoint_and_auth():
    from tests.test_panel_sessions import ORIGIN, PanelSessions, issue, socket_for, tab
    from tests.test_web_app import FakeWorker

    with TestClient(webapp.create_app(FakeWorker(), sessions=None), base_url=ORIGIN) as client:
        response = client.get("/api/policy-kinds")
        assert response.status_code == 200
        assert response.json() == {"ok": True, "kinds": [{"name": "act", "title": "ACT"}]}

    sessions = PanelSessions()
    with TestClient(webapp.create_app(FakeWorker(), sessions=sessions), base_url=ORIGIN) as client:
        assert client.get("/api/policy-kinds").status_code == 401
        owner = tab(client, issue(client, sessions))
        assert client.get("/api/policy-kinds").status_code == 403  # paired cookie, no tab header
        with socket_for(client, owner):
            viewer = tab(client)
            assert client.get("/api/policy-kinds", headers=owner).status_code == 200
            r = client.get("/api/policy-kinds", headers=viewer)
            assert r.status_code == 200
            assert r.json()["kinds"] == [{"name": "act", "title": "ACT"}]


def test_policy_kinds_endpoint_is_documented():
    doc = (Path(__file__).resolve().parents[1] / "docs" / "protocol.md").read_text(encoding="utf-8")
    row = next((line for line in doc.splitlines() if "`/api/policy-kinds`" in line), None)
    assert row is not None, "/api/policy-kinds is missing from docs/protocol.md"
    for token in ("kinds", "name", "title"):
        assert token in row
