#!/usr/bin/env python3
"""Bite test for the four edit-in-place defects (task tgfix).

A fix is only proven when the test that guards it can actually go red. This
script, for **each** of the four measured defects:

1. reintroduces the *old* assumption in the real source,
2. runs the one test that guards it and asserts it FAILS,
3. restores the source byte-for-byte,
4. runs that test again and asserts it PASSES.

Every patch is applied with an exact string replacement and undone in a
``finally``, so the tree is always restored, even on error. Run directly::

    python scripts/bite_edit_in_place.py

Exit code 0 means all four bites happened and the tree is clean again.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable

DRIVER = ROOT / "src" / "tgdrive" / "driver.py"
SCRIPT = ROOT / "src" / "tgdrive" / "script.py"

# (defect label, source file, old snippet, poisoned snippet, test node id)
BITES = [
    (
        "D1 tap waits only for a new message (an edit is invisible)",
        DRIVER,
        '    if after.id != before.id:\n'
        '        return "new_message"\n'
        '    if after.fingerprint() != before.fingerprint():\n'
        '        return "edited"\n'
        '    return "no_change"',
        '    if after.id != before.id:\n'
        '        return "new_message"\n'
        '    return "no_change"',
        "tests/unit/test_edit_in_place.py::test_tap_in_place_edit_is_classified_edited",
    ),
    (
        "D2 a button-only screen cannot be asserted (has-button is a no-op)",
        SCRIPT,
        '        if "has-button" in args:\n'
        '            if not screen.has_button(args["has-button"]):',
        '        if "has-button" in args:\n'
        '            if True:  # bite: pretend the button-assertion cannot pass',
        "tests/unit/test_edit_in_place.py::test_button_assertions_work_with_no_text",
    ),
    (
        "D3 read ignores the floor (returns stale history)",
        DRIVER,
        "            if (m.edit_date or m.ts) >= floor and (min_id is None or m.id > min_id)",
        "            if min_id is None or m.id > min_id",
        "tests/unit/test_edit_in_place.py::test_read_floor_excludes_pre_session_history",
    ),
    (
        "D4 wait_changed only sees a new id (misses an in-place edit)",
        DRIVER,
        "                    or current.fingerprint() != baseline.fingerprint()",
        "                    or current.id != baseline.id",
        "tests/unit/test_edit_in_place.py::test_wait_changed_observes_in_place_edit",
    ),
]


def _run_test(nodeid: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [PY, "-m", "pytest", nodeid, "-q", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def _assert_green(nodeid: str, *, when: str) -> None:
    result = _run_test(nodeid)
    if result.returncode != 0:
        print(f"!! {nodeid} is NOT green {when}", file=sys.stderr)
        print(result.stdout[-2000:], file=sys.stderr)
        raise SystemExit(1)


def main() -> int:
    for label, path, old, new, nodeid in BITES:
        original = path.read_text(encoding="utf-8")
        if old not in original:
            print(f"!! anchor not found for: {label}", file=sys.stderr)
            return 2
        # Pre-condition: the guarding test is green before we poison.
        _assert_green(nodeid, when="before the bite")
        try:
            path.write_text(original.replace(old, new, 1), encoding="utf-8")
            result = _run_test(nodeid)
            if result.returncode == 0:
                print(f"!! the test did NOT bite: {label}", file=sys.stderr)
                return 1
            print(f"✓ RED  — {label}")
        finally:
            path.write_text(original, encoding="utf-8")
        _assert_green(nodeid, when="after restore")
        print(f"✓ GREEN— {label} (restored)")

    print("\nall four bites happened; the tree is clean")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
