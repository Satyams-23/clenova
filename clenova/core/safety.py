"""Phase 4a - Safety checks, run on every item RIGHT BEFORE it is moved.

Why right before and not at scan time? Time passes between scan and clean.
A file can be edited, replaced or deleted meanwhile (time-of-check vs
time-of-use). So we re-check: still there? still the same size/mtime?
not protected? not on the keep list?
"""
from __future__ import annotations

import os

from clenova.core.models import Target
from clenova.core.paths import long_path


def _norm(p: str) -> str:
    return os.path.normcase(os.path.abspath(p)).rstrip("\\/")


def protected_roots() -> set[str]:
    roots = set()
    for var in ("SystemRoot", "windir", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "ProgramW6432"):
        if os.environ.get(var):
            roots.add(_norm(os.environ[var]))
    if os.environ.get("LOCALAPPDATA"):   # apps installed for one user (VS Code, Cursor...)
        roots.add(_norm(os.path.join(os.environ["LOCALAPPDATA"], "Programs")))
    for p in ("/System", "/Library", "/Applications", "/usr", "/bin", "/sbin", "/etc", "/var", "/opt", "/boot"):
        if os.path.isdir(p):
            roots.add(_norm(p))
    return roots


def app_areas() -> set[str]:
    """Where installed apps keep their own parts: system folders, AppData, and dot-folders in the
    home folder (.vscode, .cursor, .cache...). A node_modules or .venv in there belongs to the app:
    you can't "npm install" it back, the app or extension just breaks. TEMP is not an app area."""
    areas = protected_roots()
    for var in ("LOCALAPPDATA", "APPDATA"):
        if os.environ.get(var):
            areas.add(_norm(os.environ[var]))
    return areas


def belongs_to_app(folder: str, areas: set[str] | None = None) -> bool:
    p = _norm(folder)
    for var in ("TEMP", "TMP"):
        # with a long user name Windows writes TEMP in its short form (C:\Users\RUNNER~1\...): compare both
        temp = os.environ.get(var)
        if temp and any(p.startswith(_norm(t) + os.sep) for t in {temp, os.path.realpath(temp)}):
            return False
    home = _norm(os.path.expanduser("~")) + os.sep
    if p.startswith(home + ".") and os.sep in p[len(home):]:
        return True
    if os.path.join(os.sep, "resources", "app") + os.sep in p + os.sep:   # any Electron app
        return True
    return any(p == a or p.startswith(a + os.sep) for a in (app_areas() if areas is None else areas))


def never_delete_exact() -> set[str]:
    """Folders that may contain junk, but must never be removed themselves."""
    home = os.path.expanduser("~")
    exact = {_norm(home)}
    for sub in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos", "OneDrive"):
        exact.add(_norm(os.path.join(home, sub)))
    return exact


def is_inside(path: str, folder: str) -> bool:
    p, f = _norm(path), _norm(folder)
    return p == f or p.startswith(f + os.sep)


def last_copies(targets: list[Target]) -> dict[str, str]:
    """Duplicates promise "one copy is always kept". The copy to keep can be on another list too (an old
    installer), be inside a chosen folder, or be deleted in Explorer meanwhile. So look at everything
    that is about to go: where no copy would be left, hold one back. Returns {path: reason}."""
    leaving = {_norm(t.path) for t in targets}
    folders = {_norm(t.path) for t in targets if t.is_dir}
    held: set[str] = set()

    def stays(f) -> bool:
        p = _norm(f.path)
        if p in leaving and p not in held:
            return False
        d = os.path.dirname(p)
        while d != os.path.dirname(d):
            if d in folders:
                return False
            d = os.path.dirname(d)
        try:
            st = os.stat(long_path(f.path))
        except OSError:
            return False
        return st.st_size == f.size and abs(st.st_mtime - f.mtime) <= 1

    out = {}
    for t in sorted((t for t in targets if t.copies), key=lambda t: (t.mtime, len(t.path), t.path)):
        if os.path.lexists(long_path(t.path)) and not any(stays(c) for c in t.copies):
            held.add(_norm(t.path))
            out[t.path] = "last copy - kept"
    return out


def check(target: Target, keep: list[str] = (), vault_dirs: list[str] = ()) -> str | None:
    """Return None if safe to move, else the reason it is blocked."""
    p = _norm(target.path)

    if os.path.splitdrive(p)[1] in ("", os.sep):
        return "drive root"
    if p in never_delete_exact():
        return "personal folder"
    for root in protected_roots():
        if is_inside(p, root):
            return "system location"
    for k in keep:
        if is_inside(p, k):
            return "on keep list"
    for v in vault_dirs:
        if is_inside(p, v):
            return "inside Clenova's own vault"

    real = long_path(target.path)
    if not os.path.lexists(real):
        return "already gone"
    if os.path.islink(real):
        return "is a link"
    try:
        st = os.stat(real)
    except OSError as e:
        return f"cannot read ({e.strerror})"
    if target.is_dir != os.path.isdir(real):
        return "changed type since scan"
    if not target.is_dir and (st.st_size != target.size or abs(st.st_mtime - target.mtime) > 1):
        return "changed since scan"
    return None
