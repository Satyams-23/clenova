"""Temp files & app caches - places outside your folders that quietly grow.

Unlike junk.py (which looks inside the folder you scan), this checks fixed
Windows locations. Everything here is rebuildable by the app that made it.

Safety:
  - %TEMP%: only items older than 24 h (newer ones may belong to a running installer)
  - if the owning app is running (chrome.exe, Code.exe...), its cache is blocked:
    cleaning a cache under a running app can corrupt its profile
  - per-user locations only; nothing that needs admin
  - apps we have no rule for are found automatically (Electron/Chromium cache folders)
    but start unticked
"""
from __future__ import annotations

import csv
import glob
import io
import os
import queue
import re
import stat
import subprocess
import threading
import time
from dataclasses import dataclass

from clenova.core.paths import long_path



@dataclass(frozen=True, slots=True)
class Location:
    name: str
    patterns: tuple[str, ...]        # env vars allowed, globs allowed
    why: str
    selected: bool = True
    contents: bool = False           # clean the items INSIDE (folder itself must stay)
    min_age_hours: float = 0
    apps: tuple[str, ...] = ()       # process names that must not be running


@dataclass(frozen=True, slots=True)
class SystemItem:
    path: str
    size: int
    mtime: float
    is_dir: bool
    files: int
    group: str
    why: str
    selected: bool
    blocked_by: str | None = None    # e.g. "chrome.exe is running"
    apps: tuple[str, ...] = ()       # asked again right before cleaning


_CHROMIUM = ("Cache", "Code Cache", "GPUCache")
# folders every Electron / Chromium-based desktop app keeps (Discord, Postman, Notion, Figma, Teams...)
_ELECTRON = _CHROMIUM + ("DawnCache", "DawnGraphiteCache", "DawnWebGPUCache", r"Service Worker\CacheStorage")
_ELECTRON_MARKERS = ("Local Storage", "Preferences", "Session Storage", "Network Persistent State")


def _chromium(root: str) -> tuple[str, ...]:
    return tuple(os.path.join(root, "User Data", "*", sub) for sub in _CHROMIUM)


LOCATIONS: tuple[Location, ...] = (
    Location("Windows temp files", (r"%TEMP%",), "left behind by installers and apps",
             contents=True, min_age_hours=24),
    Location("Crash dumps", (r"%LOCALAPPDATA%\CrashDumps",), "memory dumps from crashed apps", contents=True),
    Location("Error reports", (r"%LOCALAPPDATA%\Microsoft\Windows\WER\ReportArchive",
                               r"%LOCALAPPDATA%\Microsoft\Windows\WER\ReportQueue"),
             "already-sent Windows error reports", contents=True),
    Location("Chrome cache", _chromium(r"%LOCALAPPDATA%\Google\Chrome"), "Chrome re-downloads as needed",
             apps=("chrome.exe",)),
    Location("Edge cache", _chromium(r"%LOCALAPPDATA%\Microsoft\Edge"), "Edge re-downloads as needed",
             apps=("msedge.exe",)),
    Location("Brave cache", _chromium(r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser"),
             "Brave re-downloads as needed", apps=("brave.exe",)),
    Location("Firefox cache", (r"%LOCALAPPDATA%\Mozilla\Firefox\Profiles\*\cache2",),
             "Firefox re-downloads as needed", apps=("firefox.exe",)),
    Location("VS Code cache", tuple(rf"%APPDATA%\Code\{s}" for s in
                                    ("Cache", "CachedData", "Code Cache", "GPUCache", "CachedExtensionVSIXs")),
             "VS Code rebuilds it", apps=("code.exe",)),
    Location("Discord cache", (r"%APPDATA%\discord\Cache", r"%APPDATA%\discord\Code Cache"),
             "Discord re-downloads as needed", apps=("discord.exe",)),
    Location("npm cache", (r"%LOCALAPPDATA%\npm-cache\_cacache",), "npm re-downloads packages"),
    Location("pip cache", (r"%LOCALAPPDATA%\pip\Cache",), "pip re-downloads packages"),
    Location("Yarn cache", (r"%LOCALAPPDATA%\Yarn\Cache",), "yarn re-downloads packages"),
    Location("Gradle cache", (r"%USERPROFILE%\.gradle\caches",), "next build re-downloads (slow)",
             selected=False),
    Location("NuGet packages", (r"%USERPROFILE%\.nuget\packages",), "next build re-downloads (slow)",
             selected=False),
    Location("Opera cache", tuple(rf"%LOCALAPPDATA%\Opera Software\{v}\{c}" for v in ("Opera Stable", "Opera GX Stable")
                                  for c in _CHROMIUM), "Opera re-downloads as needed", apps=("opera.exe",)),
    Location("Teams cache", tuple(rf"%APPDATA%\Microsoft\Teams\{c}" for c in _ELECTRON) +
             tuple(rf"%LOCALAPPDATA%\Packages\MSTeams_8wekyb3d8bbwe\LocalCache\Microsoft\MSTeams\EBWebView\*\{c}"
                   for c in _CHROMIUM),
             "Teams re-downloads as needed", apps=("teams.exe", "ms-teams.exe")),
    Location("Slack cache", tuple(rf"%APPDATA%\Slack\{c}" for c in _ELECTRON), "Slack re-downloads as needed",
             apps=("slack.exe",)),
    Location("Spotify cache", (r"%LOCALAPPDATA%\Spotify\Data",
                               r"%LOCALAPPDATA%\Packages\SpotifyAB.SpotifyMusic_*\LocalCache\Spotify\Data"),
             "cached songs - Spotify streams them again", contents=True, apps=("spotify.exe",)),
    Location("Steam web cache", (r"%LOCALAPPDATA%\Steam\htmlcache",), "Steam store pages - re-downloads",
             apps=("steam.exe", "steamwebhelper.exe")),
    Location("Cursor cache", tuple(rf"%APPDATA%\Cursor\{s}" for s in
                                   ("Cache", "CachedData", "Code Cache", "GPUCache", "CachedExtensionVSIXs")),
             "Cursor rebuilds it", apps=("cursor.exe",)),
    Location("uv cache", (r"%LOCALAPPDATA%\uv\cache",), "uv re-downloads packages"),
    Location("JetBrains caches", (r"%LOCALAPPDATA%\JetBrains\*\caches",),
             "IDE rebuilds its index (slow first start)", selected=False,
             apps=("idea64.exe", "pycharm64.exe", "webstorm64.exe", "clion64.exe", "rider64.exe",
                   "goland64.exe", "studio64.exe")),
    Location("Graphics shader cache", (r"%LOCALAPPDATA%\D3DSCache", r"%LOCALAPPDATA%\NVIDIA\DXCache",
                                       r"%LOCALAPPDATA%\NVIDIA\GLCache", r"%LOCALAPPDATA%\AMD\DxCache"),
             "games rebuild it (may stutter once)", contents=True, selected=False),
)


def running_processes() -> set[str]:
    if os.name != "nt":
        return set()
    try:
        out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, text=True,
                             timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    return {row[0].lower() for row in csv.reader(io.StringIO(out)) if row}


def app_open(path: str, apps: tuple[str, ...], procs: set[str]) -> str | None:
    """Why this cache can't be cleaned right now (its app is open), or None."""
    if not apps:
        return None
    running = next((a for a in apps if a.lower() in procs), None)
    if running:
        return f"{running} is running - close it first"
    return "the app is open - close it first" if profile_in_use(path) else None


def _is_link(e: os.DirEntry) -> bool:
    return e.is_symlink() or bool(getattr(e, "is_junction", lambda: False)())


def measure_many(paths: list[str], workers: int = 8) -> dict[str, tuple[int, int]]:
    """{path: (bytes, files)} for many files/folders at once.

    Caches like Gradle or uv hold 100,000+ small files. Walking them one folder at a time is
    slow because each directory listing waits on the disk. Here several threads take folders
    from one shared queue - os.scandir releases Python's GIL while it waits, so the waits overlap.
    Links/junctions are never followed (same rule as the scanner).
    """
    totals: dict[str, list[int]] = {}
    q: queue.Queue = queue.Queue()
    for path in paths:
        try:
            st = os.stat(long_path(path), follow_symlinks=False)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode):
            totals[path] = [0, 0]
            q.put((path, path))
        else:
            totals[path] = [st.st_size, 1]
    lock = threading.Lock()

    def work():
        while True:
            job = q.get()
            if job is None:
                q.task_done()
                return
            root, folder = job
            size = files = 0
            try:
                with os.scandir(long_path(folder)) as it:
                    for e in it:
                        try:
                            if _is_link(e):
                                continue
                            if e.is_dir(follow_symlinks=False):
                                q.put((root, e.path))
                            elif e.is_file(follow_symlinks=False):
                                size += e.stat(follow_symlinks=False).st_size
                                files += 1
                        except OSError:
                            pass
            except OSError:
                pass
            with lock:
                totals[root][0] += size
                totals[root][1] += files
            q.task_done()

    threads = [threading.Thread(target=work, daemon=True) for _ in range(workers)]
    for t in threads:
        t.start()
    q.join()
    for _ in threads:
        q.put(None)
    for t in threads:
        t.join()
    return {k: (v[0], v[1]) for k, v in totals.items()}


def profile_in_use(path: str, levels: int = 4) -> bool:
    """True if a Chromium/Electron app has this profile open right now.

    While such an app runs it keeps a file called `lockfile` in its profile folder open with
    no sharing; when it quits the file is gone (or free). Opening it tells us - no need to
    guess the app's .exe name.
    """
    d = path
    for _ in range(levels):
        lf = os.path.join(d, "lockfile")
        if os.path.exists(lf):
            try:
                os.close(os.open(lf, os.O_RDWR))
            except PermissionError:
                return True
            except OSError:
                pass
            return False
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return False


# Our own window (pywebview/WebView2) and vendors/apps whose cache we already list by name.
_DISCOVER_SKIP = {"clenova", "pywebview", "code", "cursor", "discord", "slack", "teams", "google", "microsoft",
                  "bravesoftware", "mozilla", "opera software", "packages", "temp", "programs", "spotify", "steam"}
_GENERIC_PARTS = {"com", "ai", "app", "io", "org", "net", "desktop", "electron", "user data", "default", "data"}


def pretty_app_name(name: str) -> str:
    """'claude_pzs8sxrjxfjjc' -> 'Claude', 'ai.opencode.desktop' -> 'Opencode', 'pgadmin4' -> 'Pgadmin4'."""
    name = re.sub(r"_[a-z0-9]{13}$", "", name)          # Microsoft Store package suffix
    if "." in name:
        parts = [x for x in name.split(".") if x.lower() not in _GENERIC_PARTS]
        name = max(parts, key=len) if parts else name
    return name[:1].upper() + name[1:]


def discover_app_caches(roots: tuple[str, ...] = (r"%APPDATA%", r"%LOCALAPPDATA%")) -> tuple[Location, ...]:
    """Find caches of apps we have no rule for.

    Most desktop apps today (Postman, Notion, Figma, WhatsApp, Telegram...) are Electron/Chromium
    inside, so they all keep the same folders: Cache, Code Cache, GPUCache... We look one and two
    levels down in AppData for a folder that has those AND a Chromium marker (Local Storage,
    Preferences...) - that combination means "browser-engine profile", whose caches are rebuildable.
    Unknown apps start unticked: the user decides.
    """
    found: list[Location] = []
    seen: set[str] = set()

    def consider(folder: str, raw_name: str):
        try:
            kids = set(os.listdir(folder))
        except OSError:
            return
        caches = [c for c in _ELECTRON if c.split("\\")[0] in kids]
        if not caches or not any(m in kids for m in _ELECTRON_MARKERS):
            return
        key = os.path.normcase(folder)
        if key in seen:
            return
        seen.add(key)
        name = pretty_app_name(raw_name)
        exe = name.lower().replace(" ", "") + ".exe"
        found.append(Location(f"{name} cache", tuple(os.path.join(folder, c) for c in caches),
                              f"{name} re-downloads as needed", selected=False, apps=(exe,)))

    for root in roots:
        base = os.path.expandvars(root)
        try:
            level1 = [e for e in os.scandir(base) if e.is_dir(follow_symlinks=False)]
        except OSError:
            continue
        for e in level1:
            if e.name.lower() in _DISCOVER_SKIP:
                continue
            consider(e.path, e.name)
            try:  # vendor\app layout, e.g. %APPDATA%\Vendor\App
                for sub in os.scandir(e.path):
                    if sub.is_dir(follow_symlinks=False) and sub.name.lower() not in _DISCOVER_SKIP:
                        generic = sub.name.lower() in ("user data", "default", "app", "data")
                        consider(sub.path, e.name if generic else sub.name)
            except OSError:
                pass
    return tuple(sorted(found, key=lambda l: l.name.lower()))


def find_system_junk(locations: tuple[Location, ...] = LOCATIONS, on_progress=None,
                     discover: bool | None = None) -> list[SystemItem]:
    if os.name != "nt" and locations is LOCATIONS:
        return []
    if discover is None:
        discover = locations is LOCATIONS
    if discover:
        locations = tuple(locations) + discover_app_caches()
    procs = running_processes()
    now = time.time()
    taken: set[str] = set()
    found: list[tuple[str, Location, float, bool, str | None]] = []   # path, rule, mtime, is_dir, blocked

    # 1) where are the candidates? (fast: listings + one stat each)
    for n, loc in enumerate(locations):
        if on_progress:
            on_progress(loc.name, n, len(locations))
        for pattern in loc.patterns:
            for base in glob.glob(os.path.expandvars(pattern)):
                if not os.path.isdir(base):
                    continue
                try:
                    paths = [e.path for e in os.scandir(base)] if loc.contents else [base]
                except OSError:
                    continue
                blocked = app_open(base, loc.apps, procs)
                for p in paths:
                    if os.path.normcase(p) in taken:  # two rules matched the same folder
                        continue
                    try:
                        st = os.stat(p, follow_symlinks=False)
                    except OSError:
                        continue
                    if now - st.st_mtime < loc.min_age_hours * 3600:
                        continue
                    taken.add(os.path.normcase(p))
                    found.append((p, loc, st.st_mtime, stat.S_ISDIR(st.st_mode), blocked))

    # 2) how big? (slow part, done in parallel)
    if on_progress:
        on_progress("measuring sizes", len(locations), len(locations))
    sizes = measure_many([f[0] for f in found])

    out: list[SystemItem] = []
    for p, loc, mtime, is_dir, blocked in found:
        size, files = sizes.get(p, (0, 0))
        if size == 0:
            continue
        out.append(SystemItem(p, size, mtime, is_dir, files, loc.name, loc.why,
                              loc.selected and not blocked, blocked, loc.apps))
    out.sort(key=lambda i: (i.group, -i.size))
    return out
