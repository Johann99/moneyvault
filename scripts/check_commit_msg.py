#!/usr/bin/env python3
"""Enforce Conventional Commits v1.0.0 + trailing LLM/author tag locally (commit-msg hook) and in CI."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable, List, Optional, Set, Tuple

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

# Trailing author/LLM attribution tags:
#   [g] Gemini, [c] Claude, [o] OpenAI/Codex, [h] Human
ALLOWED_LLM_TAGS = ("g", "c", "o", "h")

# Commits reachable from this SHA predate the mandatory [g|c|o|h] tag requirement.
LLM_TAG_CUTOFF_COMMIT = "6069a950b357d98e22fef35c460b29b0880e8561"

MAX_HEADER_LENGTH = 120

_BASE_PATTERN = (
    r"^(?P<type>"
    + "|".join(ALLOWED_TYPES)
    + r")(?:\((?P<scope>[a-z0-9][a-z0-9._/-]*)\))?(?P<breaking>!)?: (?P<desc>[a-z0-9].{2,})$"
)
CONVENTIONAL_RE = re.compile(_BASE_PATTERN)
TRAILING_TAG_RE = re.compile(r" \[(?P<tag>[a-z0-9_-]+)\]$")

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


def validate_message(raw_message: str, require_tag: bool = True) -> Optional[str]:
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

    tag_match = TRAILING_TAG_RE.search(subject)
    if tag_match:
        tag = tag_match.group("tag")
        if tag not in ALLOWED_LLM_TAGS:
            allowed_fmt = ", ".join(f"[{t}]" for t in ALLOWED_LLM_TAGS)
            return f"Invalid trailing author/LLM tag '[{tag}]' (allowed: {allowed_fmt}): {subject!r}"
        core_subject = subject[: tag_match.start()]
    else:
        if require_tag:
            allowed_fmt = ", ".join(f"[{t}]" for t in ALLOWED_LLM_TAGS)
            return (
                f"Subject is missing required trailing author/LLM tag ({allowed_fmt}): {subject!r}"
            )
        core_subject = subject

    if core_subject.endswith("."):
        return f"Subject must not end with a trailing period: {subject!r}"
    if not CONVENTIONAL_RE.match(core_subject):
        return (
            "Subject does not match Conventional Commits v1.0.0 "
            f"`<type>(<scope>): <lowercase description> [<tag>]`: {subject!r}"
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


def _legacy_shas_before_cutoff(cutoff_sha: str = LLM_TAG_CUTOFF_COMMIT) -> Set[str]:
    """Return all commit SHAs reachable from the pre-tag cutoff commit."""
    res = subprocess.run(
        ["git", "rev-list", cutoff_sha],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return set()
    return {line.strip() for line in res.stdout.splitlines() if line.strip()}


def check_commits(
    commits: Iterable[Tuple[str, str]],
    *,
    require_tag: bool = True,
    legacy_shas: Optional[Set[str]] = None,
) -> int:
    exempt_legacy = legacy_shas or set()
    failures: List[Tuple[str, str]] = []
    checked = 0
    for sha, body in commits:
        checked += 1
        must_have_tag = require_tag and (sha not in exempt_legacy)
        err = validate_message(body, require_tag=must_have_tag)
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
        "\nExpected format: <type>(<optional-scope>)[!]: <lowercase imperative description> [<tag>]\n"
        "Spec:            https://www.conventionalcommits.org/en/v1.0.0/\n"
        f"Allowed types:   {', '.join(ALLOWED_TYPES)}\n"
        "Allowed tags:    [g] Gemini, [c] Claude, [o] OpenAI/Codex, [h] Human\n"
        "Examples:\n"
        "  feat(gmail): add credit-note detection [g]\n"
        "  fix(export): enforce 30s timeout for Google Sheets [c]\n"
        "  docs: document commit convention in AGENTS.md [h]\n"
        "  chore(git): enforce Conventional Commits via hook and CI [o]",
        file=sys.stderr,
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate git commit messages against Conventional Commits v1.0.0 + author/LLM tag."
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
        help="Validate every commit reachable from HEAD (pre-cutoff history exempt from tag).",
    )
    parser.add_argument(
        "--no-require-tag",
        action="store_true",
        help="Do not require the trailing [g|c|o|h] tag (still rejects invalid tags).",
    )
    args = parser.parse_args(argv)
    require_tag = not args.no_require_tag

    if args.rev_range:
        legacy = _legacy_shas_before_cutoff() if require_tag else set()
        return check_commits(
            _git_commits([args.rev_range]), require_tag=require_tag, legacy_shas=legacy
        )
    if args.all:
        legacy = _legacy_shas_before_cutoff() if require_tag else set()
        return check_commits(
            _git_commits(["HEAD"]), require_tag=require_tag, legacy_shas=legacy
        )

    path = Path(args.message_file)
    if not path.is_file():
        print(f"Commit message file not found: {path}", file=sys.stderr)
        return 1
    err = validate_message(path.read_text(encoding="utf-8"), require_tag=require_tag)
    if err:
        print(f"Commit rejected: {err}", file=sys.stderr)
        _print_usage_hint()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
