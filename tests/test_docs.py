"""The protocol document names everything the protocol models carry (it drifted once)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from armlab import protocol

DOC = (Path(__file__).resolve().parents[1] / "docs" / "protocol.md").read_text(encoding="utf-8")
WORKER = (Path(__file__).resolve().parents[1] / "armlab" / "worker.py").read_text(encoding="utf-8")


def test_training_model_response_names_its_wrapper():
    row = next(line for line in DOC.splitlines() if "`/api/training/{id}/model`" in line)
    assert "model: {" in row


def test_training_metrics_response_documents_more_and_has():
    from armlab.trainmetrics import MORE_KEYS

    row = next(line for line in DOC.splitlines() if "`/api/training/{id}/metrics`" in line)
    for name in ("more", "has", *MORE_KEYS):
        assert name in row, f"{name} missing from /api/training/{{id}}/metrics row"


def mentioned(name: str) -> bool:
    """In backticks (also as ``group.name``) or as a key of the JSON example."""
    return re.search(rf'(`|"|\.){re.escape(name)}(`|")', DOC) is not None


@pytest.mark.parametrize("state", [s.value for s in protocol.State])
def test_every_state_is_described(state):
    assert mentioned(state), f"state {state} is not in docs/protocol.md"


@pytest.mark.parametrize("command", [c.value for c in protocol.CommandType])
def test_every_command_is_described(command):
    assert mentioned(command), f"command {command} is not in docs/protocol.md"


@pytest.mark.parametrize("hint", [h.value for h in protocol.FailureHint])
def test_every_failure_hint_is_listed(hint):
    assert mentioned(hint), f"failure hint {hint} is not in docs/protocol.md"


@pytest.mark.parametrize("code", [c.value for c in protocol.ErrorCode])
def test_every_error_code_is_listed(code):
    assert re.search(rf"`{code}`", DOC), f"error code {code} is not in docs/protocol.md"


@pytest.mark.parametrize(
    "model",
    [
        protocol.JobStatus,
        protocol.RestStatus,
        protocol.CameraStatus,
        protocol.CameraKeyStatus,
        protocol.HostStatus,
        protocol.HealthSampleStatus,
        protocol.CalibrationStatus,
        protocol.EpisodeStats,
        protocol.StatusSnapshot,
    ],
)
def test_every_status_field_is_described(model):
    missing = [name for name in model.model_fields if not mentioned(name)]
    assert not missing, f"{model.__name__}: not in docs/protocol.md: {missing}"


def test_every_metric_is_described():
    keys = set(re.findall(r'metrics\["([a-z_0-9]+)"\]', WORKER))
    keys |= {"tick_p99_ms", "tick_jitter_p99_ms"}
    assert keys, "no metric found in worker.py: the pattern is out of date"
    missing = sorted(k for k in keys if not mentioned(k))
    assert not missing, f"metrics not in docs/protocol.md: {missing}"


# ---------------------------------------------------------------- tables, not just words


def _table_rows(text: str, heading: str, *, header: bool = False) -> list[list[str]]:
    """The cells of the table right after ``heading`` (a line of the document); with ``header``
    the heading is the table's own header row."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == heading)
    rows = []
    for line in lines[start + (0 if header else 1) :]:
        if line.startswith("|"):
            rows.append([c.strip() for c in line.strip().strip("|").split("|")])
        elif rows:
            break
    return rows[2:]  # without the header row and the separator


def _names(cell: str) -> set[str]:
    return set(re.findall(r"`([a-z_]+)`", cell))


def test_the_state_table_is_the_command_table_of_state_py():
    from armlab.state import ALLOWED, ALWAYS_ALLOWED

    rows = _table_rows(DOC, "`state` in a status message is one of:")
    documented = {re.sub(r"[^A-Z]", "", r[0]): _names(r[2]) for r in rows}
    expected = {
        s.value: {c.value for c in cmds} - {c.value for c in ALWAYS_ALLOWED}
        for s, cmds in ALLOWED.items()
    }
    assert documented == expected


def test_the_metrics_table_is_the_set_of_metrics_the_worker_publishes():
    rows = _table_rows(
        DOC,
        "`metrics` is a free-form map of measurements, all optional and `null` when not measured:",
    )
    documented = {re.sub(r"[^a-z_0-9]", "", r[0]) for r in rows}
    published = set(re.findall(r'metrics\["([a-z_0-9]+)"\]', WORKER))
    published |= {"tick_p99_ms", "tick_jitter_p99_ms"}
    assert published, "no metric found in worker.py: the pattern is out of date"
    assert documented == published


def test_the_safety_defaults_in_the_configuration_doc_are_the_models():
    from armlab.config import SafetyConfig

    text = (Path(__file__).resolve().parents[1] / "docs" / "configuration.md").read_text()
    text = text[text.index("## `safety.yaml`") :]  # other sections reuse the same table header
    rows = {
        re.sub(r"[^a-z_]", "", r[0]): r[1]
        for r in _table_rows(text, "| Key | Default | Meaning |", header=True)
        if "/" not in r[0]  # the paired thresholds are written "warn / stop"
    }
    model = SafetyConfig().model_dump()
    checked = 0
    for key, shown in rows.items():
        shown = shown.strip("`")
        if key in model and isinstance(model[key], (int, float, str)):
            assert (
                float(shown) == float(model[key])
                if shown.replace(".", "").isdigit()
                else (shown == model[key])
            ), key
            checked += 1
    assert checked >= 8, f"the table no longer parses: only {checked} defaults compared"


def test_replay_on_a_real_arm_answers_unsupported_as_documented():
    from armlab.protocol import Command, CommandType, ErrorCode, ErrorMsg
    from tests.test_worker import C, Rig

    rows = {
        row[0].strip("`"): row
        for row in _table_rows(DOC, "| `type` | `args` | Note |", header=True)
    }
    rig = Rig()
    try:
        rig.cmd(C.CONNECT)
        rig.worker.device.robot.type = "so101_follower"
        for command in (CommandType.REPLAY_HOME, CommandType.REPLAY_START):
            assert "`unsupported`" in rows[command.value][-1]
            reply = rig.worker.submit(Command(type=command)).result(3)
            assert isinstance(reply, ErrorMsg) and reply.code == ErrorCode.UNSUPPORTED
    finally:
        rig.close()


def test_websocket_heartbeat_table_matches_protocol():
    rows = _table_rows(DOC, "| Frame | Direction | Meaning |", header=True)
    assert {row[0].strip("`") for row in rows} == {
        "ping",
        protocol.WS_PING_PREFIX + "<nonce>",
        protocol.WS_PONG_PREFIX + "<nonce>",
    }
    assert f"1–{protocol.WS_NONCE_MAX_DIGITS} ASCII digits" in DOC
    assert protocol.WS_RTT_INTERVAL_S == 1.0


def test_installation_check_endpoint_table_matches_the_agent_routes():
    from armlab.web.app import create_app
    from tests.test_web_app import FakeWorker

    app = create_app(FakeWorker(), sessions=None, doctor_report=lambda: {})
    actual = {
        method for route in app.routes if route.path == "/api/doctor" for method in route.methods
    }
    documented = {row[0] for row in _table_rows(DOC, "## Endpoints") if row[1] == "`/api/doctor`"}
    assert actual == documented == {"GET", "POST"}


ROOT = Path(__file__).resolve().parents[1]
GUIDES = ["README.md", "CONTRIBUTING.md", "SECURITY.md"]
GUIDES += sorted(f"docs/{path.name}" for path in (ROOT / "docs").glob("*.md"))


def _commands(text: str) -> list[list[str]]:
    """The words of every `armlab ...` in code: a line of a block, or between backticks."""
    code = re.findall(r"```[a-z]*\n(.*?)```", text, re.S)
    lines = [line for block in code for line in block.splitlines()]
    lines += re.findall(r"(?<!`)`([^`]+)`(?!`)", re.sub(r"```.*?```", "", text, flags=re.S))
    found = []
    for line in lines:
        for part in re.split(r"&&|;|\|(?!\|)", line.split(" #")[0].replace("\\|", " ")):
            if match := re.search(r"(?:^|\s|/)armlab\s+(.+)", part.strip()):
                found.append(match[1].split())
    return found


def _subcommands(parser) -> dict:
    return next((a.choices for a in parser._actions if isinstance(a.choices, dict)), {})


@pytest.mark.parametrize("name", GUIDES)
def test_every_command_in_the_guides_exists(name):
    from armlab.cli import _parser

    wrong = []
    for words in _commands((ROOT / name).read_text(encoding="utf-8")):
        parser, rest = _parser(), list(words)
        while rest and (inner := _subcommands(parser)):
            if not re.fullmatch(r"[a-z][a-z-]*", rest[0]):
                break
            if rest[0] not in inner:
                wrong.append(" ".join(words))
                break
            parser = inner[rest.pop(0)]
        for word in rest:
            option = re.match(r"\[?(--[a-z][a-z-]*|-[a-zA-Z]\b)", word)
            if option and option[1] not in parser._option_string_actions:
                wrong.append(" ".join(words))
    assert not wrong, f"{name}: not a command or option of armlab: {wrong}"


def test_every_make_and_start_cmd_task_in_the_guides_exists():
    """And the other way round: README or install.md names each one."""
    tasks = set(re.findall(r'"make ([a-z]+) ', (ROOT / "Makefile").read_text()))
    windows = set(re.findall(r'^    "([a-z]+)" \{', (ROOT / "scripts/setup.ps1").read_text(), re.M))
    named, named_windows = set(), set()
    for name in GUIDES:
        text = (ROOT / name).read_text(encoding="utf-8")
        named |= set(re.findall(r"(?:^|`|&& )make ([a-z]+)", text, re.M))
        named_windows |= set(re.findall(r"start\.cmd ([a-z]+)", text))
    assert named == tasks == {"start", "arms", "here", "update", "link", "clean"}
    assert named_windows == {"arms", "update", "clean"} <= windows


README = (ROOT / "README.md").read_text(encoding="utf-8")
PICTURES = re.findall(r"<picture>.*?</picture>", README, re.DOTALL)
MB = 1024 * 1024


def shown(text: str) -> set[str]:
    """The files of this repository that ``text`` shows as pictures."""
    return set(re.findall(r'(?:src|srcset)="(docs/[^"]+)"', text))


def is_film(path: str) -> bool:
    return b"ANIM" in (ROOT / path).read_bytes()[:64]


def test_every_picture_of_the_readme_is_there_and_is_described():
    assert shown(README)
    assert not [path for path in sorted(shown(README)) if not (ROOT / path).is_file()]
    for tag in re.findall(r"<img [^>]+>", README):
        assert re.search(r'alt="[^"]+"', tag), f"no alt text: {tag}"


def test_no_picture_is_kept_that_nothing_shows():
    kept = {
        f"docs/{p.parent.name}/{p.name}"
        for d in ("img", "media")
        for p in (ROOT / "docs" / d).iterdir()
    }
    pages = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "docs").glob("*.md"))
    assert not {p for p in kept - shown(README) if p.removeprefix("docs/") not in pages}


def test_films_are_small_and_stand_still_for_who_wants_that():
    films = {path for path in shown(README) if path.endswith(".webp") and is_film(path)}
    assert films, "the README has no film"
    sizes = {path: (ROOT / path).stat().st_size for path in films}
    assert max(sizes.values()) < 4 * MB, sizes
    assert sum(sizes.values()) < 10 * MB, sizes  # everyone who clones gets them
    for film in films:
        (around,) = [p for p in PICTURES if f'src="{film}"' in p]
        still = re.search(r'media="\(prefers-reduced-motion: reduce\)" srcset="([^"]+)"', around)
        assert still, f"{film} has no still picture"
        assert not is_film(still[1])
