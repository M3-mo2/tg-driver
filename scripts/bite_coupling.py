#!/usr/bin/env python3
"""Bite test for the zero-coupling gate.

A gate that has never failed proves nothing. This script proves this one bites:

1. it appends a forbidden import (``from cloudbot.presentation import catalog``)
   to a real source file inside the package;
2. it runs ``tests/test_no_coupling.py`` and asserts the gate FAILS;
3. it restores the file byte-for-byte;
4. it runs the gate again and asserts it PASSES.

It never touches anything outside ``src/tgdrive/`` and always restores on exit,
including on error (``try/finally``). Run it directly::

    python scripts/bite_coupling.py

Exit code 0 means "the gate bit, then was restored clean".
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "src" / "tgdrive" / "_bite_probe.py"
POISON = "from cloudbot.presentation import catalog  # noqa\n"


def _run_gate() -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_no_coupling.py", "-q", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def main() -> int:
    before = _run_gate()
    print("── before planting a violation ──")
    print(before.stdout.strip().splitlines()[-1] if before.stdout.strip() else before.stderr)
    if before.returncode != 0:
        print("!! the gate is already red before the bite; aborting", file=sys.stderr)
        return 2

    try:
        TARGET.write_text(POISON, encoding="utf-8")
        after = _run_gate()
        print("\n── after planting `import cloudbot` ──")
        print(after.stdout.strip()[-1200:])
        if after.returncode == 0:
            print("!! the gate did NOT bite on a planted violation", file=sys.stderr)
            return 1
        print("\n✓ the gate went RED as expected")
    finally:
        if TARGET.exists():
            TARGET.unlink()
        for pyc in TARGET.parent.rglob("_bite_probe*.pyc"):
            pyc.unlink()

    restored = _run_gate()
    print("\n── after restoring ──")
    print(restored.stdout.strip().splitlines()[-1] if restored.stdout.strip() else restored.stderr)
    if restored.returncode != 0:
        print("!! the gate did not go green after restore", file=sys.stderr)
        return 1
    print("\n✓ the gate bit, and is clean again")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
