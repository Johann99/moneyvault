#!/usr/bin/env python3
"""Enforce Conventional Commits locally (commit-msg hook) and in CI."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

ALLOWED_TYPES = (
    "feat",
    "fix",
    "docs",
    "style",
    "refactor",
    "perf",
    "test",
    "build",
    "ci",
    "chore",
    "revert",
)

MAX_HEADER_LENGTH = 120

CONVENTIONAL_RE = re.compile(
    r"^(?P<type>"
    + "|".join(ALLOWED_TYPES)
    + r")(?:\((?P<scope>[a-z0-9][a-z0-9._/-]*)\))?(?P<breaking>!)?: (?P<desc>[a-z0-9].{2,})$"
)

EXEMPT_PREFIXES = (
    "Merge ",
    'Revert "',
)

SCISSORS_MARKER = "# ------------------------ >8 ------------------------"


def extract_subject(raw_message: str) -> str:
    """Return the first non-comment, non-empty line before git scissors."""
    if SCISSORS_MARKER in raw_message:
        raw_message = raw_message.split(SCISSORS_MARKER, 1)[0]
    for line in raw_message.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        return stripped
    return ""


def validate_message(raw_message: str) -> Optional[str]:
    """Return an error string if the commit message violates the convention, else None."""
    subject = extract_subject(raw_message)
    if not subject:
        return "Commit message is empty."
    if any(subject.startswith(prefix) for prefix in EXEMPT_PREFIXES):
        return None
    if len(subject) > MAX_HEADER_LENGTH:
        return (
            f"Subject exceeds {MAX_HEADER_LENGTH} characters "
            f"({len(subject)}): {subject!r}"
        )
    if subject.endswith("."):
        return f"Subject must not end with a trailing period: {subject!r}"
    if not CONVENTIONAL_RE.match(subject):
        return (
            f"Subject does not match Conventional Commits "
            f"`<type>(<scope>): <lowercase description>`: {subject!r}"
        )
    return None


def _git_commits(rev_spec: List[str]) -> List[Tuple[str, str]]:
    res = subprocess.run(
        ["git", "log", "--format=%H%x1f%B%x1e", *rev_spec],
        capture_output=True,
        text=True,
        check=True,
    )
    entries: List[Tuple[str, str]] = []
    for record in res.stdout.split("\x1e"):
        record = record.strip("\n")
        if not record:
            continue
        sha, _, body = record.partition("\x1f")
        entries.append((sha.strip(), body))
    return entries


def check_commits(commits: Iterable[Tuple[str, str]]) -> int:
    failures: List[Tuple[str, str]] = []
    checked = 0
    for sha, body in commits:
        checked += 1
        err = validate_message(body)
        if err:
            failures.append((sha[:7], err))
    if failures:
        print("Conventional Commits check failed:\n", file=sys.stderr)
        for short_sha, err in failures:
            print(f"  - {short_sha}: {err}", file=sys.stderr)
        _print_usage_hint()
        return 1
    print(f"Conventional Commits check passed ({checked} commit(s)).")
    return 0


def _print_usage_hint() -> None:
    print(
        "\nExpected format: <type>(<optional-scope>): <lowercase imperative description>\n"
        f"Allowed types:   {', '.join(ALLOWED_TYPES)}\n"
        "Examples:\n"
        "  feat(gmail): add credit-note detection\n"
        "  fix(export): enforce 30s timeout for Google Sheets\n"
        "  docs: document commit convention in AGENTS.md\n"
        "  chore(git): enforce Conventional Commits via hook and CI",
        file=sys.stderr,
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate git commit messages against Conventional Commits."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "message_file",
        nargs="?",
        help="Path to commit message file (passed by git commit-msg hook).",
    )
    group.add_argument(
        "--range",
        dest="rev_range",
        help="Git revision range to validate (e.g. origin/main..HEAD).",
    )
    group.add_argument(
        "--all",
        action="store_true",
        help="Validate every commit reachable from HEAD.",
    )
    args = parser.parse_args(argv)

    if args.rev_range:
        return check_commits(_git_commits([args.rev_range]))
    if args.all:
        return check_commits(_git_commits(["HEAD"]))

    path = Path(args.message_file)
    if not path.is_file():
        print(f"Commit message file not found: {path}", file=sys.stderr)
        return 1
    err = validate_message(path.read_text(encoding="utf-8"))
    if err:
        print(f"Commit rejected: {err}", file=sys.stderr)
        _print_usage_hint()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
