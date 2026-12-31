"""Windows Recycle Bin with undo.

`send2trash` can put things IN the Recycle Bin but cannot take them back out.
So after recycling, we find the item ourselves:

  C:\\$Recycle.Bin\\<your user SID>\\
      $I2A95P1.txt   <- small "info" file: original path, size, deletion time
      $R2A95P1.txt   <- the actual file/folder, renamed

Undo = rename $R back to the original path, then delete the $I file
(that removes the entry from the Recycle Bin window). Same drive, so instant.

$I format (Windows 10/11, version 2):
  int64 version | int64 size | int64 FILETIME | int32 path_len | UTF-16 path
"""
from __future__ import annotations

import ctypes
import glob
import os
import struct
import time
from dataclasses import dataclass

from send2trash import send2trash

FILETIME_EPOCH = 11644473600  # seconds between 1601-01-01 and 1970-01-01
DRIVE_KINDS = {2: "removable", 3: "fixed", 4: "network", 5: "cd-rom", 6: "ram disk"}


@dataclass(frozen=True, slots=True)
class BinEntry:
    original: str
    data_path: str   # $R...
    info_path: str   # $I...
    deleted_at: float


def supported() -> bool:
    return os.name == "nt"


def drive_kind(path: str) -> str:
    if not supported():
        return "unknown"
    anchor = os.path.splitdrive(os.path.abspath(path))[0] + "\\"
    try:
        return DRIVE_KINDS.get(ctypes.windll.kernel32.GetDriveTypeW(anchor), "unknown")
    except (AttributeError, OSError):
        return "unknown"


def _parse_info(raw: bytes) -> tuple[str, float] | None:
    if len(raw) < 28:
        return None
    version, _size, filetime = struct.unpack_from("<qqq", raw, 0)
    if version == 2:
        (n,) = struct.unpack_from("<i", raw, 24)
        path = raw[28:28 + n * 2].decode("utf-16-le", "replace").rstrip("\0")
    elif version == 1:  # Windows Vista/7/8: fixed 520-byte path field
        path = raw[24:24 + 520].decode("utf-16-le", "replace").split("\0")[0]
    else:
        return None
    return path, filetime / 1e7 - FILETIME_EPOCH


def entries(drive_path: str) -> list[BinEntry]:
    """Every Recycle Bin entry we can read on the drive holding `drive_path`."""
    anchor = os.path.splitdrive(os.path.abspath(drive_path))[0] + "\\"
    out = []
    for bin_dir in glob.glob(os.path.join(anchor, "$Recycle.Bin", "*")):
        try:
            names = os.listdir(bin_dir)  # other users' bins -> access denied, skipped
        except OSError:
            continue
        for name in names:
            if not name.startswith("$I"):
                continue
            info = os.path.join(bin_dir, name)
            try:
                with open(info, "rb") as f:
                    parsed = _parse_info(f.read())
            except OSError:
                continue
            if parsed:
                out.append(BinEntry(parsed[0], os.path.join(bin_dir, "$R" + name[2:]), info, parsed[1]))
    return out


def find(original: str, not_before: float = 0) -> BinEntry | None:
    """Newest Recycle Bin entry whose original path matches."""
    key = os.path.normcase(os.path.abspath(original))
    hits = [e for e in entries(original)
            if os.path.normcase(e.original) == key and e.deleted_at >= not_before]
    return max(hits, key=lambda e: e.deleted_at) if hits else None


def recycle(path: str) -> BinEntry | None:
    """Send to Recycle Bin and return where it landed (None = recycled but not found)."""
    path = os.path.abspath(path)  # send2trash on Windows breaks on forward slashes
    started = time.time() - 5
    send2trash(path)
    if os.path.lexists(path):
        raise OSError(f"Windows did not recycle {path}")
    return find(path, not_before=started) if supported() else None


def recycle_many(paths: list[str]) -> dict[str, BinEntry | OSError | None]:
    """Recycle several items in ONE Windows operation and look the bin up once, not once per item.
    Result per path: where it landed, None (recycled but not found) or the error."""
    paths = [os.path.abspath(p) for p in paths]
    started = time.time() - 5
    errors: dict[str, OSError] = {}

    def run(batch: list[str]) -> None:
        try:
            send2trash(batch)
        except OSError as e:
            left = [p for p in batch if os.path.lexists(p)]
            if len(batch) == 1:
                if left:
                    errors[batch[0]] = e
                return
            # Windows stops at the first item it can't move: split to find it, the rest still goes
            mid = (len(left) + 1) // 2
            for half in (left[:mid], left[mid:]):
                if half:
                    run(half)

    run(paths)
    newest: dict[str, BinEntry] = {}
    for e in entries(paths[0]) if paths else ():
        key = os.path.normcase(e.original)
        if e.deleted_at >= started and (key not in newest or e.deleted_at > newest[key].deleted_at):
            newest[key] = e
    out: dict[str, BinEntry | OSError | None] = {}
    for p in paths:
        if os.path.lexists(p):
            out[p] = errors.get(p) or OSError(f"Windows did not recycle {p}")
        else:
            out[p] = newest.get(os.path.normcase(p))
    return out


def restore(entry_data: str, entry_info: str | None, original: str) -> None:
    os.makedirs(os.path.dirname(original), exist_ok=True)
    os.rename(entry_data, original)
    if entry_info:
        try:
            os.remove(entry_info)
        except OSError:
            pass  # the file is back; a stale $I only leaves a ghost row in the bin window


def fixed_drives() -> list[str]:
    if not supported():
        return []
    import string
    return [f"{d}:\\" for d in string.ascii_uppercase
            if os.path.exists(f"{d}:\\") and drive_kind(f"{d}:\\") == "fixed"]


def summary(drives: list[str] | None = None) -> dict:
    """How much YOUR Recycle Bin holds, on every fixed drive: {"count", "size", "drives": {...}}.

    Each $I file stores the original size (int64 at byte 8), so we read 16 bytes per item
    instead of walking every recycled folder.
    """
    out = {"count": 0, "size": 0, "drives": {}}
    for anchor in drives if drives is not None else fixed_drives():
        count = size = 0
        for bin_dir in glob.glob(os.path.join(anchor, "$Recycle.Bin", "*")):
            try:
                names = os.listdir(bin_dir)
            except OSError:
                continue  # other users' bins
            for name in names:
                if not name.startswith("$I"):
                    continue
                try:
                    with open(os.path.join(bin_dir, name), "rb") as f:
                        head = f.read(16)
                except OSError:
                    continue
                if len(head) == 16:
                    count += 1
                    size += max(0, struct.unpack_from("<q", head, 8)[0])
        if count:
            out["drives"][anchor] = {"count": count, "size": size}
        out["count"] += count
        out["size"] += size
    return out


def empty() -> bool:
    """Empty the Windows Recycle Bin on all drives - PERMANENT, the caller must ask first."""
    if not supported():
        return False
    flags = 0x1 | 0x2 | 0x4  # no confirmation dialog, no progress UI, no sound
    hr = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, flags)
    return hr in (0, -2147418113)  # S_OK, or E_UNEXPECTED = it was already empty
