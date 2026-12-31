"""Space that Windows manages - shown, explained, but NOT cleaned here (see admin.py for System cleanup).

Some of the biggest space users on a PC are not junk Clenova should touch:
  - they need admin rights (Windows Update cache, C:\\Windows\\Temp) - admin.py cleans these, after asking
  - deleting them by hand breaks something (Windows.old = your way back to the old Windows,
    a WSL/Docker disk = your Linux files)
  - Windows must change them itself (hibernation file, page file, restore points)

So each one is an Insight: how big it is, what it is, and HOW to free it safely - usually a
button that opens the right Windows screen, or a command to copy. The Recycle Bin is the one
exception Clenova can act on (empty it), and only after asking.
"""
from __future__ import annotations

import glob
import os
from dataclasses import dataclass, field

from clenova.core import recyclebin
from clenova.core.systemjunk import measure_many

# Windows screens an Insight may open. The UI sends only these ids - never a command line.
TOOLS = {
    "storage": ("Open Storage settings", "ms-settings:storagesense"),
    "protection": ("Open System Protection", "SystemPropertiesProtection.exe"),
    "performance": ("Open Performance options", "SystemPropertiesPerformance.exe"),
}


@dataclass(slots=True)
class Insight:
    key: str
    name: str
    size: int | None                 # None = can't be measured without admin
    what: str
    how: str
    paths: list[str] = field(default_factory=list)
    size_note: str = ""              # e.g. "at least - some parts need admin to read"
    tool: str | None = None          # id from TOOLS
    command: str | None = None       # something the user can copy and run themselves
    action: str | None = None        # "empty_bin" - the one thing Clenova does itself
    count: int = 0


def _readable(path: str) -> bool:
    try:
        os.listdir(path)
        return True
    except OSError:
        return False


def _file_size(path: str) -> int | None:
    try:
        return os.stat(path).st_size  # works for locked system files too (Python falls back to the dir entry)
    except OSError:
        return None


def find_insights(system_drive: str | None = None, include_bin: bool = True) -> list[Insight]:
    if os.name != "nt":
        return []
    sd = system_drive or (os.environ.get("SystemDrive", "C:") + "\\")
    win = os.environ.get("SystemRoot", os.path.join(sd, "Windows"))
    out: list[Insight] = []

    if include_bin:
        b = recyclebin.summary()
        if b["count"]:
            out.append(Insight(
                "recycle_bin", "Recycle Bin", b["size"], count=b["count"], action="empty_bin",
                what=f"{b['count']:,} item(s) you (or Clenova) deleted. They still use disk space.",
                how="Empty it to free the space. This is permanent - check nothing in it is needed first.",
                paths=list(b["drives"])))

    # Windows Update downloads, system temp, Delivery Optimization (sharing updates with other PCs)
    sys_dirs = [os.path.join(win, "SoftwareDistribution", "Download"), os.path.join(win, "Temp"),
                os.path.join(win, "ServiceProfiles", "NetworkService", "AppData", "Local",
                             "Microsoft", "Windows", "DeliveryOptimization", "Cache")]
    present = [d for d in sys_dirs if os.path.isdir(d)]
    readable = [d for d in present if _readable(d)]
    size = sum(v[0] for v in measure_many(readable).values()) if readable else None
    note = "" if len(readable) == len(present) else (
        "needs admin to measure" if not readable else "at least - some parts need admin to read")
    out.append(Insight(
        "windows_update", "Windows Update & system temp", size, size_note=note, tool="storage", paths=present,
        what="Downloaded updates that are already installed, Windows' own temp folder, and update-sharing cache.",
        how="Use System cleanup in Clenova (`clenova sysclean` in the terminal) - Windows asks for permission "
            "once. Or let Windows do it: Settings → System → Storage → Temporary files → Remove files."))

    old = os.path.join(sd, "Windows.old")
    if os.path.isdir(old):
        sizes = measure_many([old])
        out.append(Insight(
            "windows_old", "Previous Windows (Windows.old)", sizes.get(old, (0, 0))[0] or None,
            size_note="at least - parts need admin to read", tool="storage", paths=[old],
            what="Your old Windows, kept after an upgrade so you can go back. Windows removes it by itself after ~10 days.",
            how="Only if you're happy with the new Windows: Settings → System → Storage → Temporary files → "
                "'Previous Windows installation(s)' → Remove files. Don't delete the folder by hand."))

    hib = _file_size(os.path.join(sd, "hiberfil.sys"))
    if hib:
        out.append(Insight(
            "hiberfil", "Hibernation file (hiberfil.sys)", hib, paths=[os.path.join(sd, "hiberfil.sys")],
            command="powercfg /h off",
            what="Holds your RAM's contents when the PC hibernates. Fast Startup uses it too.",
            how="If you never use Hibernate: open Terminal as administrator and run `powercfg /h off` - "
                "the file disappears and Fast Startup turns off. Undo with `powercfg /h on`."))

    page = [p for p in (os.path.join(sd, "pagefile.sys"), os.path.join(sd, "swapfile.sys")) if _file_size(p)]
    if page:
        out.append(Insight(
            "pagefile", "Page file (pagefile.sys)", sum(_file_size(p) or 0 for p in page), paths=page,
            tool="performance",
            what="Extra memory on disk that Windows uses when RAM is full.",
            how="Best left alone - too small a page file makes apps crash. If you must: Performance options → "
                "Advanced → Virtual memory → Change."))

    disks = []
    for pat in (r"%LOCALAPPDATA%\Packages\*\LocalState\ext4.vhdx", r"%LOCALAPPDATA%\wsl\*\ext4.vhdx",
                r"%LOCALAPPDATA%\Docker\wsl\*\*.vhdx", r"%LOCALAPPDATA%\Docker\wsl\*.vhdx"):
        disks += glob.glob(os.path.expandvars(pat))
    disks = sorted(set(disks))
    if disks:
        docker = any("docker" in d.lower() for d in disks)
        out.append(Insight(
            "wsl_disks", "WSL / Docker virtual disks", sum(_file_size(d) or 0 for d in disks), paths=disks,
            command="docker system prune" if docker else "wsl --shutdown", count=len(disks),
            what="Each file is a whole Linux disk (your WSL files, Docker images and containers). "
                 "They grow but never shrink by themselves.",
            how="Never delete them - you'd lose everything inside. Free space INSIDE first "
                "(`docker system prune`, delete files in WSL), then run `wsl --shutdown` and compact the disk "
                "(`Optimize-VHD -Path <file> -Mode Full` with Hyper-V, or diskpart `compact vdisk`)."))

    out.append(Insight(
        "restore_points", "System Restore points", None, size_note="needs admin to measure", tool="protection",
        what="Snapshots Windows takes before updates and installs, so it can roll back.",
        how="System Protection → choose the drive → Configure: lower 'Max Usage', or Delete old points. "
            "Keep at least a few GB - they rescue a broken update."))
    return out


def open_tool(tool_id: str) -> bool:
    """Open one of the whitelisted Windows screens."""
    if tool_id not in TOOLS or os.name != "nt":
        return False
    os.startfile(TOOLS[tool_id][1])
    return True
