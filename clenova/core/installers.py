"""Installers & archives you already used.

An .exe could be a real program, so we only call something an installer when
the evidence says so:
  - .msi .msix .appx .iso .img   installer / disk image formats
  - .exe     sitting DIRECTLY in Downloads, or named setup/install/installer
  - archive  sitting DIRECTLY in Downloads, or (>= 1 MB) with its extracted
             folder right next to it ("photos.zip" + "photos/")

Never inside a program: anything under a `bin` folder, or next to .dll files,
is part of an installed/extracted app (lesson learned from a real MinGW folder
in Downloads whose gcc tools looked like "installers").

Pre-selected only when: directly in Downloads AND a real installer (.msi/.msix or a
setup/install .exe) AND on this PC for over 90 days. A plain .exe may be a portable
app you actually use, so it is listed but never pre-selected.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass

from clenova.core.paths import long_path
from clenova.core.models import ScanResult

DISK_IMAGES = {".iso", ".img", ".dmg"}
PACKAGES = {".msi", ".msix", ".msixbundle", ".appx", ".appxbundle", ".pkg"}
ARCHIVES = (".zip", ".rar", ".7z", ".tar.gz", ".tgz", ".tar.xz", ".tar")
_MAYBE = DISK_IMAGES | PACKAGES | {".exe"} | {"." + a.rsplit(".", 1)[1] for a in ARCHIVES}
SETUP_WORDS = re.compile(r"setup|install", re.I)
OLD_DAYS = 90
MIN_EXTRACTED_ARCHIVE = 1024 * 1024
PROGRAM_DIRS = {"bin", "lib", "libexec", "sbin", "program files", "program files (x86)"}


@dataclass(frozen=True, slots=True)
class InstallerItem:
    path: str
    size: int
    mtime: float
    kind: str         # installer | disk image | archive
    why: str
    selected: bool

    @property
    def age_days(self) -> int:
        return max(0, int((time.time() - self.mtime) // 86400))


def _directly_in_downloads(path: str) -> bool:
    return os.path.basename(os.path.dirname(path)).lower() in ("downloads", "download")


def _inside_program(path: str, dll_dirs: set[str]) -> bool:
    parent = os.path.dirname(path)
    parts = {p.lower() for p in parent.split(os.sep)}
    return bool(parts & PROGRAM_DIRS) or parent in dll_dirs


def _archive_ext(name: str) -> str | None:
    low = name.lower()
    return next((e for e in ARCHIVES if low.endswith(e)), None)


def find_installers(result: ScanResult, old_days: int = OLD_DAYS) -> list[InstallerItem]:
    now = time.time()
    dirs = set(result.dir_sizes)
    dll_dirs = {os.path.dirname(f.path) for f in result.files if f.path.lower().endswith(".dll")}
    out: list[InstallerItem] = []
    for f in result.files:
        name = os.path.basename(f.path)
        ext = os.path.splitext(name)[1].lower()
        if ext not in _MAYBE or _inside_program(f.path, dll_dirs):   # cheapest check first: no disk access
            continue
        in_dl = _directly_in_downloads(f.path)
        # When did it land on this PC? Archives often carry fake 1980 mtimes; on Windows
        # st_ctime is the creation (= download) time, so take the newer of the two.
        try:
            landed = max(f.mtime, os.stat(long_path(f.path)).st_ctime if os.name == "nt" else 0)
        except OSError:
            landed = f.mtime
        old = (now - landed) > old_days * 86400
        age = f"{int((now - landed) // 86400)} days old"

        if ext in PACKAGES:
            out.append(InstallerItem(f.path, f.size, f.mtime, "installer", f"installer package · {age}", in_dl and old))
        elif ext in DISK_IMAGES:
            out.append(InstallerItem(f.path, f.size, f.mtime, "disk image", f"disk image · {age}", False))
        elif ext == ".exe" and (in_dl or SETUP_WORDS.search(name)):
            is_setup = bool(SETUP_WORDS.search(name))
            why = "setup file" if is_setup else "downloaded program (may be portable - check)"
            # a plain .exe may be a portable app you run from Downloads: never pre-select it
            out.append(InstallerItem(f.path, f.size, f.mtime, "installer", f"{why} · {age}",
                                     in_dl and old and is_setup))
        elif (aext := _archive_ext(name)):
            extracted = os.path.join(os.path.dirname(f.path), name[: -len(aext)])
            if extracted in dirs and f.size >= MIN_EXTRACTED_ARCHIVE:
                out.append(InstallerItem(f.path, f.size, f.mtime, "archive",
                                         f"already extracted next to it · {age}", False))
            elif in_dl:
                out.append(InstallerItem(f.path, f.size, f.mtime, "archive", f"download · {age}", False))

    out.sort(key=lambda i: i.size, reverse=True)
    return out
