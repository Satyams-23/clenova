"""System cleanup - the few Windows folders that need admin rights. PERMANENT, no undo.

How it works
  Clenova itself never runs as admin. When the user presses "Clean", we start a second, short-lived
  copy of Clenova through the Windows UAC prompt. It does the chosen tasks, reports back, and quits.

        Clenova (normal)  --UAC-->  worker (admin)
              ^                         |
              +------ named pipe -------+   progress + results as JSON

Safety (an admin process that deletes files is a target, so it trusts nobody)
  - the worker accepts only task IDS from TASKS below - never a path or a command
  - Windows folders come from the Windows API, not from env vars (a user can change %windir%)
  - tools (sc, dism, powershell) run by full path with a clean environment
  - results go through a pipe, so the worker never writes a file somewhere it was told to
  - links/junctions are never followed, and each file is checked again THROUGH ITS OPEN HANDLE:
    if its real location is not inside the task's folder, it is not deleted (see _delete)
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import threading
import time
from dataclasses import dataclass

from clenova.core.systemjunk import measure_many

WORKER_FLAG = "--admin-worker"
PIPE_PREFIX = "\\\\.\\pipe\\clenova-"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ------------------------------------------------------------------ what can be cleaned
@dataclass(frozen=True, slots=True)
class Task:
    id: str
    name: str
    what: str
    effect: str                      # what the user loses / notices afterwards
    selected: bool
    folders: tuple[str, ...] = ()    # clean what is INSIDE these; {win} and {data} are filled in
    files: tuple[str, ...] = ()      # single files
    min_age_hours: float = 0
    services: tuple[str, ...] = ()   # must be stopped while we clean
    tool: str = ""                   # "delivery" / "dism": let Windows do it itself


TASKS: tuple[Task, ...] = (
    Task("update_cache", "Windows Update downloads", "Update files Windows already downloaded.",
         "An update that is still waiting gets downloaded again.", True,
         folders=(r"{win}\SoftwareDistribution\Download",), services=("wuauserv", "bits")),
    Task("system_temp", "Windows temp folder", "Temp files of Windows and installers, older than 24 hours.",
         "Nothing - files in use are skipped.", True, folders=(r"{win}\Temp",), min_age_hours=24),
    Task("delivery", "Update sharing cache", "Update pieces kept to share with other PCs (Delivery Optimization).",
         "Nothing - Windows deletes them with its own command.", True,
         folders=(r"{win}\ServiceProfiles\NetworkService\AppData\Local\Microsoft\Windows\DeliveryOptimization\Cache",),
         tool="delivery"),
    Task("error_reports", "System error reports", "Windows error reports for the whole PC.",
         "Old crash reports are gone.", True,
         folders=(r"{data}\Microsoft\Windows\WER\ReportArchive", r"{data}\Microsoft\Windows\WER\ReportQueue")),
    Task("crash_dumps", "Blue screen dumps", "Memory saved when Windows crashed.",
         "You can't find out the reason of old blue screens any more.", False,
         folders=(r"{win}\Minidump", r"{win}\LiveKernelReports"), files=(r"{win}\MEMORY.DMP",)),
    Task("component_store", "Old Windows components", "Older versions of system files, replaced by updates (WinSxS).",
         "Installed updates can't be uninstalled any more. Can take 5-20 minutes.", False, tool="dism"),
)
BY_ID = {t.id: t for t in TASKS}


def valid_ids(ids) -> list[str]:
    """Known ids only, in our order, each once."""
    wanted = {i for i in ids if isinstance(i, str)}
    return [t.id for t in TASKS if t.id in wanted]


def windows_dir() -> str:
    buf = ctypes.create_unicode_buffer(260)
    if not ctypes.windll.kernel32.GetSystemWindowsDirectoryW(buf, 260):
        raise OSError("Windows folder not found")
    return buf.value


def _bases() -> dict[str, str]:
    win = windows_dir()
    return {"win": win, "data": os.path.join(os.path.splitdrive(win)[0] + "\\", "ProgramData")}


def task_paths(task: Task, bases: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    b = bases or _bases()
    return [f.format(**b) for f in task.folders], [f.format(**b) for f in task.files]


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def list_tasks(bases: dict[str, str] | None = None) -> list[dict]:
    """For the UI: every task with its size as far as we can see WITHOUT admin (None = unknown)."""
    if os.name != "nt":
        return []
    out = []
    for t in TASKS:
        folders, files = task_paths(t, bases)
        present, hidden = [], False
        for d in folders:
            try:
                os.listdir(d)
                present.append(d)
            except FileNotFoundError:
                pass
            except OSError:
                hidden = True
        present += [f for f in files if os.path.exists(f)]
        size = sum(v[0] for v in measure_many(present).values()) if present else 0
        if t.tool == "dism" or (hidden and not size):
            size, note = None, "size is known after cleaning"
        else:
            note = "at least - some parts need admin to read" if hidden else ""
        out.append({"id": t.id, "name": t.name, "what": t.what, "effect": t.effect, "size": size,
                    "note": note, "selected": t.selected and size != 0})
    return out


# ------------------------------------------------------------------ deleting (worker side)
_DELETE, _READ_ATTRIBUTES = 0x00010000, 0x80
_OPEN_EXISTING, _SHARE_ALL = 3, 7
_BACKUP_SEMANTICS, _OPEN_REPARSE_POINT = 0x02000000, 0x00200000


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = ctypes.c_void_p
    k.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                              ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    k.GetFinalPathNameByHandleW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
    k.SetFileInformationByHandle.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    return k


def _final_path(k, handle) -> str:
    buf = ctypes.create_unicode_buffer(32768)
    if not k.GetFinalPathNameByHandleW(handle, buf, 32768, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    return os.path.normcase(buf.value)


def _open(k, path: str, access: int):
    h = k.CreateFileW(path, access, _SHARE_ALL, None, _OPEN_EXISTING, _BACKUP_SEMANTICS | _OPEN_REPARSE_POINT, None)
    if h is None or h == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return h


def real_path(path: str) -> str:
    k = _kernel32()
    h = _open(k, path, _READ_ATTRIBUTES)
    try:
        return _final_path(k, h)
    finally:
        k.CloseHandle(h)


def _delete(path: str, real_base: str) -> None:
    """Delete one file, empty folder or link - only if it REALLY lives inside `real_base`.

    Normal users may create files in C:\\Windows\\Temp. Someone could swap a folder for a junction to
    C:\\Windows\\System32 between our look and our delete. So: open it (without following links), ask
    Windows where the opened thing really is, and delete that same open handle. No gap to exploit.
    """
    k = _kernel32()
    h = _open(k, path, _DELETE | _READ_ATTRIBUTES)
    try:
        if not _final_path(k, h).startswith(real_base.rstrip("\\") + "\\"):
            raise PermissionError(f"{path} points outside its folder")
        flags = ctypes.c_uint32(0x1 | 0x10)  # DELETE | IGNORE_READONLY_ATTRIBUTE (Windows 10 1809+)
        if not k.SetFileInformationByHandle(h, 21, ctypes.byref(flags), 4):
            yes = ctypes.c_ubyte(1)          # older Windows: plain FileDispositionInfo
            if not k.SetFileInformationByHandle(h, 4, ctypes.byref(yes), 1):
                raise ctypes.WinError(ctypes.get_last_error())
    finally:
        k.CloseHandle(h)


def _is_link(st: os.stat_result) -> bool:
    return bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def clean_folder(folder: str, min_age_hours: float = 0) -> dict:
    """Permanently delete what is INSIDE `folder` (the folder stays). Files in use are skipped."""
    got = {"freed": 0, "deleted": 0, "skipped": 0}
    try:
        if _is_link(os.lstat(folder)):       # the folder itself was replaced by a link
            got["skipped"] += 1
            return got
        base = real_path(folder)
    except FileNotFoundError:
        return got
    except OSError:
        got["skipped"] += 1
        return got
    newest_ok = time.time() - min_age_hours * 3600

    def walk(d: str) -> None:
        try:
            entries = list(os.scandir(d))
        except OSError:
            got["skipped"] += 1
            return
        for e in entries:
            try:
                st = os.lstat(e.path)
                is_real_dir = stat.S_ISDIR(st.st_mode) and not _is_link(st)
                if is_real_dir:
                    walk(e.path)
                    if min_age_hours and st.st_mtime > newest_ok:
                        continue             # new folder: an installer may be about to use it
                    try:
                        _delete(e.path, base)
                    except OSError:
                        pass                 # not empty: something inside was skipped and counted already
                elif min_age_hours and max(st.st_mtime, st.st_ctime) > newest_ok:
                    continue                 # too new - not an error, just not ours yet
                else:
                    _delete(e.path, base)
                    got["freed"] += st.st_size
                    got["deleted"] += 1
            except OSError:
                got["skipped"] += 1
    walk(folder)
    return got


# ------------------------------------------------------------------ running Windows' own tools
def _run(args: list[str], timeout: float) -> tuple[int, str]:
    """Run <system32>\\args[0] with a minimal environment (nothing inherited that could redirect it)."""
    win = windows_dir()
    sys32 = os.path.join(win, "System32")
    env = {"SystemRoot": win, "windir": win, "SystemDrive": os.path.splitdrive(win)[0], "PATH": sys32,
           "TEMP": os.path.join(win, "Temp"), "TMP": os.path.join(win, "Temp")}
    r = subprocess.run([os.path.join(sys32, args[0]), *args[1:]], capture_output=True, text=True, errors="replace",
                       timeout=timeout, env=env, cwd=sys32, stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def _service_state(name: str) -> int:
    """1 = stopped, 4 = running, 0 = unknown. (The number is the same in every Windows language.)"""
    code, out = _run(["sc.exe", "query", name], 15)
    if code == 1060:                         # no such service on this PC
        return 1
    numbers = re.findall(r":\s+(\d+)\s", out)   # labels are translated, the order is not: TYPE, STATE, ...
    return int(numbers[1]) if len(numbers) > 1 else 0


def _stop_service(name: str, wait: float = 30) -> bool:
    _run(["sc.exe", "stop", name], 15)
    end = time.time() + wait
    while time.time() < end:
        if _service_state(name) == 1:
            return True
        time.sleep(0.5)
    return False


def restart_pending() -> bool:
    """An installed update waits for a restart - its files must stay until then."""
    import winreg
    key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired"
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key))
        return True
    except OSError:
        return False


def _free_space() -> int:
    import shutil
    return shutil.disk_usage(os.path.splitdrive(windows_dir())[0] + "\\").free


def run_task(task: Task, bases: dict[str, str] | None = None) -> dict:
    """Do one task. Returns {"id", "ok", "freed", "deleted", "skipped", "error"}."""
    res = {"id": task.id, "ok": True, "freed": 0, "deleted": 0, "skipped": 0, "error": ""}

    def fail(why: str) -> dict:
        res.update(ok=False, error=why)
        return res

    folders, files = task_paths(task, bases)
    if task.id in ("update_cache", "component_store") and restart_pending():
        return fail("an update is waiting for a restart - restart the PC first")

    if task.tool == "delivery":
        before = sum(v[0] for v in measure_many(folders).values())
        # full module path: PowerShell would otherwise look in the user's own Documents first
        mod = os.path.join(windows_dir(), "System32", "WindowsPowerShell", "v1.0", "Modules", "DeliveryOptimization")
        code, out = _run([r"WindowsPowerShell\v1.0\powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                          f"$ErrorActionPreference='Stop'; Import-Module '{mod}'; "
                          "Delete-DeliveryOptimizationCache -Force"], 180)
        if code:
            return fail("Windows could not clear it: " + (out.strip().splitlines() or ["unknown error"])[0][:200])
        res["freed"] = max(0, before - sum(v[0] for v in measure_many(folders).values()))
        return res

    if task.tool == "dism":
        before = _free_space()
        code, out = _run(["dism.exe", "/Online", "/Cleanup-Image", "/StartComponentCleanup", "/NoRestart"], 3600)
        if code not in (0, 3010):            # 3010 = done, finishes at the next restart
            return fail(f"Windows (DISM) reported error {code & 0xFFFFFFFF:#x}")
        res["freed"] = max(0, _free_space() - before)
        return res

    stopped = []
    try:
        for name in task.services:
            if _service_state(name) != 1:
                stopped.append(name)         # was running: start it again afterwards, whatever happens
                if not _stop_service(name):
                    return fail(f"the Windows service '{name}' is busy - try again later")
        for d in folders:
            for k, v in clean_folder(d, task.min_age_hours).items():
                res[k] += v
        for f in files:
            try:
                size = os.lstat(f).st_size
                _delete(f, real_path(os.path.dirname(f)))
                res["freed"] += size
                res["deleted"] += 1
            except FileNotFoundError:
                pass
            except OSError:
                res["skipped"] += 1
    finally:
        for name in reversed(stopped):
            _run(["sc.exe", "start", name], 15)
    return res


def run_tasks(ids: list[str], send) -> None:
    ids = valid_ids(ids)
    results = []
    for n, i in enumerate(ids):
        send({"type": "progress", "id": i, "name": BY_ID[i].name, "done": n, "total": len(ids)})
        try:
            results.append(run_task(BY_ID[i]))
        except Exception as e:               # one failed task must not stop the others
            results.append({"id": i, "ok": False, "freed": 0, "deleted": 0, "skipped": 0,
                            "error": f"{type(e).__name__}: {e}"})
    send({"type": "done", "results": results})


# ------------------------------------------------------------------ the admin worker process
def worker_main(argv: list[str]) -> bool:
    """Called first by every entry point. True = this process was the worker and is finished."""
    if not argv or argv[0] != WORKER_FLAG:
        return False
    from multiprocessing.connection import Client
    if len(argv) != 4 or not argv[1].startswith(PIPE_PREFIX) or not is_admin():
        return True
    conn = Client(argv[1], family="AF_PIPE", authkey=bytes.fromhex(argv[2]))

    def send(msg):
        try:
            conn.send_bytes(json.dumps(msg).encode())
        except OSError:
            pass                             # Clenova was closed: finish the running work cleanly anyway
    run_tasks(argv[3].split(","), send)
    conn.close()
    return True


class _ShellExecuteInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("fMask", ctypes.c_ulong), ("hwnd", ctypes.c_void_p),
                ("lpVerb", ctypes.c_wchar_p), ("lpFile", ctypes.c_wchar_p), ("lpParameters", ctypes.c_wchar_p),
                ("lpDirectory", ctypes.c_wchar_p), ("nShow", ctypes.c_int), ("hInstApp", ctypes.c_void_p),
                ("lpIDList", ctypes.c_void_p), ("lpClass", ctypes.c_wchar_p), ("hkeyClass", ctypes.c_void_p),
                ("dwHotKey", ctypes.c_uint32), ("hIcon", ctypes.c_void_p), ("hProcess", ctypes.c_void_p)]


class Declined(Exception):
    """The user pressed No on the Windows permission prompt."""


def _start_elevated(args: list[str]):
    """Start ourselves through UAC. Returns the process handle."""
    params = args if getattr(sys, "frozen", False) else ["-m", "clenova", *args]
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"   # the one-file .exe must unpack its own copy
    info = _ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40 | 0x400                # keep the process handle, no Windows error pop-up
    info.lpVerb, info.lpFile = "runas", sys.executable
    info.lpParameters = subprocess.list2cmdline(params)
    # dev mode needs the project folder to find the package; the .exe does not
    info.lpDirectory = None if getattr(sys, "frozen", False) else os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    info.nShow = 0
    try:
        if not ctypes.WinDLL("shell32", use_last_error=True).ShellExecuteExW(ctypes.byref(info)):
            err = ctypes.get_last_error()
            if err == 1223:                  # ERROR_CANCELLED
                raise Declined
            raise ctypes.WinError(err)
    finally:
        os.environ.pop("PYINSTALLER_RESET_ENVIRONMENT", None)
    return info.hProcess


def _wait_process(handle) -> None:
    k = ctypes.WinDLL("kernel32")
    k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    k.WaitForSingleObject(handle, 0xFFFFFFFF)
    k.CloseHandle(handle)


def clean(ids, on_progress=None, start=_start_elevated, wait=_wait_process) -> dict:
    """Ask for admin once, run the tasks there, return {"ok", "freed", "results", "error"}. Blocks."""
    ids = valid_ids(ids)
    if not ids:
        return {"ok": False, "error": "Nothing chosen", "freed": 0, "results": []}
    results: list[dict] | None = None

    def handle(msg: dict) -> None:
        nonlocal results
        if msg.get("type") == "progress" and on_progress:
            on_progress(msg)
        elif msg.get("type") == "done":
            results = msg["results"]

    if is_admin():
        run_tasks(ids, handle)
    else:
        from multiprocessing.connection import Client, Listener
        key = secrets.token_bytes(16)
        pipe = PIPE_PREFIX + secrets.token_hex(12)
        with Listener(pipe, family="AF_PIPE", authkey=key) as listener:
            def receive():
                try:
                    with listener.accept() as conn:
                        while True:
                            handle(json.loads(conn.recv_bytes()))
                except Exception:            # EOF = worker finished; anything else = no result
                    pass
            t = threading.Thread(target=receive, daemon=True)
            t.start()
            try:
                proc = start([WORKER_FLAG, pipe, key.hex(), ",".join(ids)])
                wait(proc)
                t.join(5)
                error = "The admin helper stopped before it finished."
            except Declined:
                error = "You chose No in the Windows permission prompt - nothing was deleted."
            except OSError as e:
                error = f"Could not start with admin rights: {e}"
            if t.is_alive():                 # nobody connected: free the thread that waits in accept()
                try:
                    Client(pipe, family="AF_PIPE").close()
                except OSError:
                    pass
        if results is None:
            return {"ok": False, "error": error, "freed": 0, "results": []}
    results = results or []
    return {"ok": all(r["ok"] for r in results), "error": "", "freed": sum(r["freed"] for r in results),
            "results": [{**r, "name": BY_ID[r["id"]].name} for r in results if r.get("id") in BY_ID]}
