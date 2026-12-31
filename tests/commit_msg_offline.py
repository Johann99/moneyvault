"""Synthetic offline tests for Conventional Commits enforcement."""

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
        "feat: add bank FX tracking",
        "feat(export): add default 30s Google Sheets timeout and --ipv4 flag",
        "fix(gmail): prioritize subject cues over refund footers",
        "docs: mark project clearly as Early Beta",
        "ci: pin Python 3.9 to ubuntu-24.04",
        "chore(git): enforce Conventional Commits via git hook and CI",
        "refactor(warehouse/schema)!: split normalized views",
        "test(sync): cover overlap watermark edge cases",
        "Merge pull request #12 from Johann99/feat/example",
        'Revert "feat(gmail): temporary experiment"',
        "# comment line ignored\n\nfeat(cli): support --json output\n\nBody paragraph.\n# ------------------------ >8 ------------------------\nignored diff",
    ]
    for msg in valid:
        err = ccm.validate_message(msg)
        assert err is None, f"Expected valid message, got error {err!r} for {msg!r}"


def test_invalid_messages() -> None:
    invalid = [
        "",
        "   \n# only comments\n",
        "Add merchant aliases and Gmail context layer",
        "Initial public release: local-first aggregator",
        "security: harden escaping",
        "feat: Uppercase description is rejected",
        "feat(Export): uppercase scope is rejected",
        "feat: trailing period is rejected.",
        "feat:no space after colon",
        "feat: a",
        "feat: " + "x" * 120,
    ]
    for msg in invalid:
        err = ccm.validate_message(msg)
        assert err is not None, f"Expected invalid message to fail: {msg!r}"


def test_cli_file_mode() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        good_file = Path(tmp) / "GOOD_EDITMSG"
        good_file.write_text("fix(query): handle empty balance rows\n", encoding="utf-8")
        assert ccm.main([str(good_file)]) == 0

        bad_file = Path(tmp) / "BAD_EDITMSG"
        bad_file.write_text("Fix empty balance rows\n", encoding="utf-8")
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
