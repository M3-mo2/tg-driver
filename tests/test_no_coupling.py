"""The architecture gate: zero coupling to any target bot.

This is not a style check. It is the test that keeps the "generic, reusable" claim
true over time. It fails if the package:

1. imports anything outside its own package (except stdlib / declared deps);
2. mentions a known target-bot module/package name anywhere in source;
3. reads or writes a path belonging to a target bot.

If someone later "just imports the bot to reuse its catalog", this test goes red.
``scripts/bite_coupling.py`` proves the gate actually bites: it plants a forbidden
import into the real tree, shows this test failing, then removes it.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "tgdrive"

# Names that would betray coupling to a specific bot. Kept as a data list so the
# bite script can plant one and watch the gate fail.
TARGET_BOT_NAMES = (
    "cloudbot",
    "cloud_bot",
    "cloud-service",
    "cloudbot.handlers",
    "cloudbot.presentation",
    "cloudbot.domain",
    "cloudbot.adapters",
)

FORBIDDEN_PATH_FRAGMENTS = (
    "/var/www/cloudbot",
    "cloudbot/",
    "cloud_bot/",
    "cloud-bot",
    "cloud-service/",
)

# Third-party roots the package is allowed to import. Extending this list is a
# deliberate act; anything else is coupling or a new dependency to justify.
ALLOWED_THIRD_PARTY = {
    "yaml",
    "telethon",
}

STDLIB = set(sys.stdlib_module_names)


# --------------------------------------------------------------------------- #
# Pure checkers (reused by the bite script and unit-tested directly)
# --------------------------------------------------------------------------- #

def forbidden_imports_in_source(text: str) -> list[str]:
    """Return dotted imports that fall outside the package and its allow-list."""

    tree = ast.parse(text)
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                offenders += _check_root(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                continue
            if node.module:
                offenders += _check_root(node.module)
    return offenders


def _check_root(dotted: str) -> list[str]:
    root = dotted.split(".")[0]
    if root == "tgdrive" or root in STDLIB or root in ALLOWED_THIRD_PARTY:
        return []
    return [dotted]


def target_names_in_source(text: str) -> list[str]:
    return [name for name in TARGET_BOT_NAMES if name in text]


def forbidden_paths_in_source(text: str) -> list[str]:
    return [frag for frag in FORBIDDEN_PATH_FRAGMENTS if frag in text]


def dynamic_imports_in_ast(tree: ast.AST) -> list[str]:
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "__import__":
                offenders.append("__import__")
        if isinstance(node, ast.Attribute) and node.attr == "import_module":
            offenders.append("importlib.import_module")
    return offenders


# --------------------------------------------------------------------------- #
# Filesystem-driven gate
# --------------------------------------------------------------------------- #

def _iter_source_files() -> list[Path]:
    return sorted(p for p in SRC.rglob("*.py") if "__pycache__" not in p.parts)


def _module_name(path: Path) -> str:
    rel = path.relative_to(SRC).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) or "tgdrive"


def test_source_files_exist() -> None:
    assert _iter_source_files(), "no source files found — the gate would be vacuous"


@pytest.mark.parametrize("path", _iter_source_files(), ids=_module_name)
def test_no_imports_outside_package(path: Path) -> None:
    offenders = forbidden_imports_in_source(path.read_text(encoding="utf-8"))
    assert not offenders, f"{path.relative_to(ROOT)} imports outside the package: {offenders}"


def test_no_dynamic_imports() -> None:
    offenders: list[str] = []
    for path in _iter_source_files():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        offenders += [f"{path.name}: {o}" for o in dynamic_imports_in_ast(tree)]
    assert not offenders, f"dynamic import would defeat the coupling gate: {offenders}"


def test_no_target_bot_name_in_source() -> None:
    hits: list[str] = []
    for path in _iter_source_files():
        for name in target_names_in_source(path.read_text(encoding="utf-8")):
            hits.append(f"{path.relative_to(ROOT)} mentions {name!r}")
    assert not hits, "coupling to a target bot: " + "; ".join(hits)


def test_no_target_bot_paths_in_source() -> None:
    hits: list[str] = []
    for path in _iter_source_files():
        for frag in forbidden_paths_in_source(path.read_text(encoding="utf-8")):
            hits.append(f"{path.relative_to(ROOT)} mentions {frag!r}")
    assert not hits, "coupling to a target bot path: " + "; ".join(hits)


def test_package_imports_cleanly_without_bot() -> None:
    import importlib

    for module in ("tgdrive", "tgdrive.driver", "tgdrive.script", "tgdrive.cli"):
        importlib.import_module(module)


# --------------------------------------------------------------------------- #
# Self-test: the gate's own detectors must detect a planted violation.
# --------------------------------------------------------------------------- #

def test_detectors_catch_planted_violation() -> None:
    assert forbidden_imports_in_source("import cloudbot.handlers\n")
    assert forbidden_imports_in_source("from cloudbot.presentation import catalog\n")
    assert target_names_in_source("# we reuse cloudbot's catalog\n")
    assert forbidden_paths_in_source('p = "/var/www/cloudbot/cloudbot"\n')
    assert dynamic_imports_in_ast(ast.parse("importlib.import_module('cloudbot')\n"))
