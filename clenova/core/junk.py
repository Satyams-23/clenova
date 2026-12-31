"""Phase 3 - Junk detector.

Rules match folder/file NAMES, but a name alone is not proof:
a folder called `build` could be your real work. So risky names
(build, dist, target, venv) only count when a project marker sits next to them
(package.json, pyproject.toml, Cargo.toml...). Rules also say whether an item
starts selected - only things that are 100% rebuildable do.
"""
from __future__ import annotations

import fnmatch
import os
import re
import time
from dataclasses import dataclass, replace

from clenova.core.models import ScanResult
from clenova.core.paths import long_path
from clenova.core.safety import app_areas, belongs_to_app


@dataclass(frozen=True, slots=True)
class Rule:
    pattern: str                # folder or file name, glob allowed
    kind: str                   # "dir" or "file"
    category: str
    why: str
    selected: bool = True
    needs_marker: tuple[str, ...] = ()  # sibling files, any one must exist


JS = ("package.json",)
JS_LOCK = ("package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb")
IDLE_DAYS = 30             # a project changed more recently is in use: its folders are listed, not ticked
PY = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt")

RULES: tuple[Rule, ...] = (
    Rule("node_modules", "dir", "dependencies", "reinstall with npm install", needs_marker=JS),
    Rule("__pycache__", "dir", "cache", "Python recreates it automatically"),
    Rule(".pytest_cache", "dir", "cache", "pytest recreates it"),
    Rule(".mypy_cache", "dir", "cache", "mypy recreates it"),
    Rule(".ruff_cache", "dir", "cache", "ruff recreates it"),
    Rule(".next", "dir", "build output", "next build recreates it", needs_marker=JS),
    Rule(".nuxt", "dir", "build output", "nuxt recreates it", needs_marker=JS),
    Rule(".parcel-cache", "dir", "cache", "parcel recreates it"),
    Rule(".turbo", "dir", "cache", "turborepo recreates it", needs_marker=JS),
    Rule(".gradle", "dir", "cache", "gradle recreates it", needs_marker=("build.gradle", "build.gradle.kts", "settings.gradle")),
    Rule("target", "dir", "build output", "cargo build recreates it", needs_marker=("Cargo.toml",)),
    Rule("dist", "dir", "build output", "rebuild to recreate", selected=False, needs_marker=JS + PY),
    Rule("build", "dir", "build output", "rebuild to recreate", selected=False, needs_marker=JS + PY + ("CMakeLists.txt",)),
    Rule(".venv", "dir", "environment", "recreate with python -m venv", selected=False, needs_marker=PY),
    Rule("venv", "dir", "environment", "recreate with python -m venv", selected=False, needs_marker=PY),
    Rule("Thumbs.db", "file", "system junk", "Windows thumbnail cache"),
    Rule(".DS_Store", "file", "system junk", "macOS folder settings"),
    Rule("~$*", "file", "temp file", "Office lock file left behind", selected=False),
    Rule("*.tmp", "file", "temp file", "temporary file", selected=False),
)


@dataclass(frozen=True, slots=True)
class JunkItem:
    path: str
    size: int
    mtime: float
    is_dir: bool
    rule: Rule
    files: int = 1
    selected: bool = True      # starts ticked?
    note: str = ""             # why it does not

    @property
    def why(self) -> str:
        return f"{self.rule.why} · {self.note}" if self.note else self.rule.why


def _match(name: str, rule: Rule) -> bool:
    return fnmatch.fnmatchcase(name.lower(), rule.pattern.lower())


def _any_of(rules: list[Rule]):
    if not rules:
        return lambda name: None
    return re.compile("|".join(f"(?:{fnmatch.translate(r.pattern.lower())})" for r in rules)).match


def _has_marker(folder: str, rule: Rule) -> bool:
    if not rule.needs_marker:
        return True
    parent = os.path.dirname(folder)
    return any(os.path.exists(long_path(os.path.join(parent, m))) for m in rule.needs_marker)


def _has_lockfile(project: str) -> bool:
    """Next to it, or a few levels up (monorepo). Without one, npm install may bring other versions."""
    for _ in range(4):
        if any(os.path.exists(long_path(os.path.join(project, n))) for n in JS_LOCK):
            return True
        project = os.path.dirname(project)
    return False


def _newest_change(result: ScanResult, projects: set[str], inside: set[str]) -> dict[str, float]:
    """{project folder: newest file in it, generated folders left out}."""
    newest = dict.fromkeys(projects, 0.0)
    owners: dict[str, tuple[str, ...]] = {}

    def owner(d: str) -> tuple[str, ...]:
        if d not in owners:
            up = os.path.dirname(d)
            owners[d] = ((d,) if d in projects else ()) + (owner(up) if up != d else ())
        return owners[d]
    for f in result.files:
        d = os.path.dirname(f.path)
        for p in owner(d):
            if f.mtime > newest[p] and d not in inside:
                newest[p] = f.mtime
    return newest


def _choose(found: list[JunkItem], result: ScanResult, inside: set[str]) -> list[JunkItem]:
    """Which items start ticked: caches always; a project's folders only when the project rests."""
    mine = {os.path.dirname(j.path) for j in found if j.rule.needs_marker and j.rule.selected}
    newest = _newest_change(result, mine, inside) if mine else {}
    now, out = time.time(), []
    for j in found:
        ok, note = j.rule.selected, ""
        if ok and j.rule.needs_marker:
            project = os.path.dirname(j.path)
            days = int((now - max(newest[project], j.mtime)) // 86400)
            if days < IDLE_DAYS:
                ok, note = False, "project in use: changed " + ("today" if days < 1 else f"{days} day(s) ago")
            elif j.rule.pattern == "node_modules" and not _has_lockfile(project):
                ok, note = False, "no lockfile: versions may change"
        out.append(replace(j, selected=ok, note=note))
    return out


def find_junk(result: ScanResult, rules: tuple[Rule, ...] = RULES) -> list[JunkItem]:
    found: list[JunkItem] = []
    dir_rules = [r for r in rules if r.kind == "dir"]
    file_rules = [r for r in rules if r.kind == "file"]
    # one combined pattern first: 99.9% of names match nothing, so they cost a single check
    any_dir, any_file = _any_of(dir_rules), _any_of(file_rules)
    areas = app_areas()
    inside: set[str] = set()   # junk folders and everything below them

    # Shallowest first, so node_modules/x/node_modules is covered by the outer one.
    for d in sorted(result.dir_sizes, key=lambda p: p.count(os.sep)):
        if d == result.root:
            continue
        parent, name = os.path.split(d)
        if parent in inside:
            inside.add(d)
            continue
        if not any_dir(name.lower()):
            continue
        if belongs_to_app(d, areas):   # part of an installed app, not of your project
            continue
        for rule in dir_rules:
            if _match(name, rule) and _has_marker(d, rule):
                try:
                    mtime = os.stat(long_path(d)).st_mtime
                except OSError:
                    break
                found.append(JunkItem(d, result.dir_sizes[d], mtime, True, rule, result.dir_counts.get(d, 0)))
                inside.add(d)
                break

    for f in result.files:
        parent, name = os.path.split(f.path)
        if not any_file(name.lower()) or parent in inside:
            continue
        for rule in file_rules:
            if _match(name, rule):
                found.append(JunkItem(f.path, f.size, f.mtime, False, rule))
                break

    found = _choose(found, result, inside)
    found.sort(key=lambda j: j.size, reverse=True)
    return found
