"""Validate a release tag against pyproject.toml and extract CHANGELOG notes.

Used by .github/workflows/release.yml and locally before tagging a release.
Standard library only; works on Python 3.10+.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

RELEASE_VERSION_RE = re.compile(r"^(?P<core>\d+\.\d+\.\d+)(?P<pre>(?:a|b|rc)\d+)?$")
SECTION_HEADER_RE = re.compile(r"^\[(?P<name>[^\]]+)\]\s*$")
VERSION_LINE_RE = re.compile(r'^version\s*=\s*"(?P<version>[^"]+)"\s*(?:#.*)?$')


def read_pyproject_version(path: Path) -> str:
    """Read [project].version without requiring tomllib (Python 3.11+)."""
    in_project = False
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        header = SECTION_HEADER_RE.match(line)
        if header is not None:
            in_project = header.group("name").strip() == "project"
            continue
        if in_project:
            match = VERSION_LINE_RE.match(line)
            if match is not None:
                return match.group("version")
    raise ValueError(f"Could not find [project].version in {path}")


def parse_release_tag(tag: str) -> tuple[str, bool]:
    """Parse a release tag like 'v0.1.0' or 'v0.2.0rc1' -> (version, is_prerelease)."""
    if not tag.startswith("v"):
        raise ValueError(f"Release tag must start with 'v', got {tag!r}")
    version = tag[1:]
    match = RELEASE_VERSION_RE.fullmatch(version)
    if match is None:
        raise ValueError(
            f"Release tag {tag!r} must match vX.Y.Z or vX.Y.Z(a|b|rc)N (no .dev builds)"
        )
    return version, match.group("pre") is not None


def validate_tag(tag: str, pyproject_version: str) -> tuple[str, bool]:
    """Ensure tag is a valid release tag and matches pyproject.toml's version."""
    version, is_prerelease = parse_release_tag(tag)
    if version != pyproject_version:
        raise ValueError(f"Tag {tag!r} does not match pyproject.toml version {pyproject_version!r}")
    return version, is_prerelease


def extract_changelog_section(changelog_text: str, version: str) -> str:
    """Return the markdown body for ``## <version> ...`` in CHANGELOG.md."""
    escaped = re.escape(version)
    heading_re = re.compile(rf"^##\s+\[?{escaped}\]?(?:\s+\((?P<meta>[^)]*)\)|\s+-.*)?\s*$")
    lines = changelog_text.splitlines()
    start_idx: int | None = None
    for idx, line in enumerate(lines):
        match = heading_re.match(line)
        if match is not None:
            meta = (match.group("meta") or "").strip().lower()
            if "unreleased" in meta:
                raise ValueError(f"CHANGELOG.md heading for {version!r} is still marked unreleased")
            start_idx = idx + 1
            break
    if start_idx is None:
        raise ValueError(f"CHANGELOG.md section for version {version!r} not found")

    body: list[str] = []
    for line in lines[start_idx:]:
        if line.startswith("## "):
            break
        body.append(line)
    notes = "\n".join(body).strip()
    if not notes:
        raise ValueError(f"CHANGELOG.md section for version {version!r} is empty")
    return notes + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check-tag", metavar="TAG", help="Validate tag, pyproject and CHANGELOG")
    group.add_argument("--is-prerelease", metavar="TAG", help="Print 'true' or 'false' for a tag")
    parser.add_argument(
        "--pyproject",
        type=Path,
        default=Path("pyproject.toml"),
        help="Path to pyproject.toml",
    )
    parser.add_argument(
        "--changelog",
        type=Path,
        default=Path("CHANGELOG.md"),
        help="Path to CHANGELOG.md",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Write extracted release notes to this file (with --check-tag)",
    )
    args = parser.parse_args(argv)

    try:
        if args.is_prerelease is not None:
            _, is_pre = parse_release_tag(args.is_prerelease)
            print("true" if is_pre else "false")
            return 0

        pyproject_version = read_pyproject_version(args.pyproject)
        version, _ = validate_tag(args.check_tag, pyproject_version)
        notes = extract_changelog_section(
            args.changelog.read_text(encoding="utf-8"),
            version,
        )
        if args.out is not None:
            args.out.write_text(notes, encoding="utf-8")
        return 0
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
