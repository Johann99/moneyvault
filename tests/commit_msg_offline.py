"""Synthetic offline tests for Conventional Commits v1.0.0 + author/LLM tag enforcement."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import check_commit_msg as ccm  # noqa: E402


def test_valid_messages() -> None:
    valid = [
        "feat: add bank FX tracking [g]",
        "feat(export): add default 30s Google Sheets timeout and --ipv4 flag [c]",
        "fix(gmail): prioritize subject cues over refund footers [o]",
        "docs: mark project clearly as Early Beta [h]",
        "ci: pin Python 3.9 to ubuntu-24.04 [g]",
        "chore(git): enforce Conventional Commits via git hook and CI [c]",
        "refactor(warehouse/schema)!: split normalized views [g]",
        "test(sync): cover overlap watermark edge cases [o]",
        "Merge pull request #12 from Johann99/feat/example",
        'Revert "feat(gmail): temporary experiment [g]"',
        "# comment line ignored\n\nfeat(cli): support --json output [g]\n\nBody paragraph.\n# ------------------------ >8 ------------------------\nignored diff",
    ]
    for msg in valid:
        err = ccm.validate_message(msg, require_tag=True)
        assert err is None, f"Expected valid message, got error {err!r} for {msg!r}"

    # Legacy mode (pre-cutoff history without tag) still validates Conventional Commits
    assert ccm.validate_message("feat(export): legacy commit without tag", require_tag=False) is None
    assert ccm.validate_message("feat(export): tagged commit in legacy mode [g]", require_tag=False) is None


def test_invalid_messages() -> None:
    invalid = [
        "",
        "   \n# only comments\n",
        "Add merchant aliases and Gmail context layer [g]",
        "Initial public release: local-first aggregator [g]",
        "security: harden escaping [g]",
        "feat: missing required LLM tag",
        "feat: unknown tag rejected [x]",
        "feat: uppercase tag rejected [G]",
        "feat: multi-char unknown tag [gpt]",
        "feat: Uppercase description is rejected [g]",
        "feat(Export): uppercase scope is rejected [g]",
        "feat: trailing period before tag is rejected. [g]",
        "feat: trailing period after tag [g].",
        "feat:no space after colon [g]",
        "feat: a [g]",
        "feat: " + "x" * 116 + " [g]",
    ]
    for msg in invalid:
        err = ccm.validate_message(msg, require_tag=True)
        assert err is not None, f"Expected invalid message to fail: {msg!r}"

    # Unknown tags are rejected even when require_tag=False
    assert ccm.validate_message("feat: bad tag [x]", require_tag=False) is not None


def test_cli_file_mode() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        good_file = Path(tmp) / "GOOD_EDITMSG"
        good_file.write_text("fix(query): handle empty balance rows [g]\n", encoding="utf-8")
        assert ccm.main([str(good_file)]) == 0

        missing_tag = Path(tmp) / "NO_TAG_EDITMSG"
        missing_tag.write_text("fix(query): handle empty balance rows\n", encoding="utf-8")
        assert ccm.main([str(missing_tag)]) == 1

        bad_file = Path(tmp) / "BAD_EDITMSG"
        bad_file.write_text("Fix empty balance rows [g]\n", encoding="utf-8")
        assert ccm.main([str(bad_file)]) == 1


def test_repo_history_compliant() -> None:
    res = subprocess.run(
        [sys.executable, str(ROOT / "scripts/check_commit_msg.py"), "--all"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"Repo history check failed:\n{res.stdout}\n{res.stderr}"


def main() -> int:
    test_valid_messages()
    test_invalid_messages()
    test_cli_file_mode()
    test_repo_history_compliant()
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
