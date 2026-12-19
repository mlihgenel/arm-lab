"""Tests for tools/release_notes.py (tag/version validation and changelog extraction)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

TOOL_PATH = Path(__file__).resolve().parents[1] / "tools" / "release_notes.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("release_notes", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_read_pyproject_version(tmp_path: Path):
    mod = _load_tool()
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\nname = "arm-lab"\nversion = "0.1.0"\n\n[tool.other]\nversion = "9.9.9"\n',
        encoding="utf-8",
    )
    assert mod.read_pyproject_version(pyproject) == "0.1.0"


def test_validate_tag_matches_stable_and_prerelease():
    mod = _load_tool()
    assert mod.validate_tag("v0.1.0", "0.1.0") == ("0.1.0", False)
    assert mod.validate_tag("v0.2.0rc1", "0.2.0rc1") == ("0.2.0rc1", True)
    assert mod.validate_tag("v0.2.0a1", "0.2.0a1") == ("0.2.0a1", True)
    assert mod.validate_tag("v0.2.0b2", "0.2.0b2") == ("0.2.0b2", True)


@pytest.mark.parametrize(
    ("tag", "version"),
    [
        ("0.1.0", "0.1.0"),  # missing v prefix
        ("v0.1.0", "0.1.1"),  # mismatch
        ("v0.1.0.dev0", "0.1.0.dev0"),  # dev build cannot be released
        ("v0.1", "0.1"),  # not X.Y.Z
        ("v1.0.0-extra", "1.0.0-extra"),  # non-PEP440
    ],
)
def test_validate_tag_rejects_invalid_or_mismatched(tag: str, version: str):
    mod = _load_tool()
    with pytest.raises(ValueError):
        mod.validate_tag(tag, version)


def test_extract_changelog_section_reads_only_requested_version():
    mod = _load_tool()
    changelog = (
        "# Changelog\n\n"
        "## Unreleased\n\n"
        "- Work in progress\n\n"
        "## 0.2.0 (2027-01-10)\n\n"
        "### Added\n\n"
        "- Feature B\n\n"
        "## 0.1.0 (2026-12-19)\n\n"
        "### Added\n\n"
        "- Feature A\n"
    )
    notes = mod.extract_changelog_section(changelog, "0.2.0")
    assert "Feature B" in notes
    assert "Work in progress" not in notes
    assert "Feature A" not in notes


def test_extract_changelog_section_rejects_unreleased_or_missing():
    mod = _load_tool()
    changelog = "# Changelog\n\n## 0.1.0 (unreleased)\n\n- Something\n"
    with pytest.raises(ValueError, match="unreleased"):
        mod.extract_changelog_section(changelog, "0.1.0")
    with pytest.raises(ValueError, match="not found"):
        mod.extract_changelog_section(changelog, "0.2.0")


def test_cli_check_and_extract_round_trip(tmp_path: Path, capsys):
    mod = _load_tool()
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "arm-lab"\nversion = "0.1.0"\n', encoding="utf-8")
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\n## 0.1.0 (2026-12-19)\n\n### Added\n\n- First release.\n",
        encoding="utf-8",
    )
    out = tmp_path / "notes.md"

    rc = mod.main(
        [
            "--check-tag",
            "v0.1.0",
            "--pyproject",
            str(pyproject),
            "--changelog",
            str(changelog),
            "--out",
            str(out),
        ]
    )
    assert rc == 0
    assert "First release." in out.read_text(encoding="utf-8")

    rc_pre = mod.main(["--is-prerelease", "v0.2.0rc1"])
    assert rc_pre == 0
    assert capsys.readouterr().out.strip() == "true"

    rc_bad = mod.main(
        [
            "--check-tag",
            "v0.1.1",
            "--pyproject",
            str(pyproject),
            "--changelog",
            str(changelog),
        ]
    )
    assert rc_bad == 1
