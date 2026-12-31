"""Build both Windows executables.

    .venv\\Scripts\\python packaging\\build.py          -> release\\clenova.exe + release\\ClenovaApp.exe

Steps: all tests -> React UI (npm) -> icon -> PyInstaller x2 -> self-tests.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(ROOT, "packaging")
WEB = os.path.join(ROOT, "clenova", "desktop", "web")
RELEASE = os.path.join(ROOT, "release")
ICON = os.path.join(PKG, "clenova.ico")
NPM = "npm.cmd" if os.name == "nt" else "npm"


def run(cmd, cwd=ROOT):
    print("\n>>", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, check=True)


def version_file(name: str) -> str:
    """What Windows shows under Properties > Details."""
    text = open(os.path.join(ROOT, "clenova", "__init__.py"), encoding="utf-8").read()
    version = re.search(r'__version__\s*=\s*"([\d.]+)"', text).group(1)
    nums = tuple(([int(x) for x in version.split(".")] + [0] * 4)[:4])
    info = {"CompanyName": "Confuse Coder", "FileDescription": "Clenova - disk cleaner", "FileVersion": version,
            "InternalName": name, "OriginalFilename": f"{name}.exe", "ProductName": "Clenova",
            "ProductVersion": version, "LegalCopyright": "\u00a9 2026 Confuse Coder",
            "Comments": "https://www.confuse-coder.site"}
    rows = ", ".join(f"StringStruct({k!r}, {v!r})" for k, v in info.items())
    path = os.path.join(ROOT, "build", f"{name}-version.txt")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"VSVersionInfo(ffi=FixedFileInfo(filevers={nums}, prodvers={nums}), kids=["
                f"StringFileInfo([StringTable('040904B0', [{rows}])]), "
                "VarFileInfo([VarStruct('Translation', [1033, 1200])])])\n")
    return path


def pyinstaller(name: str, entry: str, windowed: bool, extra: list[str]) -> None:
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile",
           "--name", name, "--icon", ICON, "--version-file", version_file(name),
           "--distpath", RELEASE, "--workpath", os.path.join(ROOT, "build", name),
           "--specpath", os.path.join(ROOT, "build"),
           "--windowed" if windowed else "--console", *extra, os.path.join(PKG, entry)]
    run(cmd)


def main() -> None:
    run([sys.executable, "-m", "pytest", "-q"])   # a failing test stops the build
    if not os.path.isdir(os.path.join(WEB, "node_modules")):
        run([NPM, "install", "--no-audit", "--no-fund"], cwd=WEB)
    run([NPM, "run", "build"], cwd=WEB)
    run([sys.executable, os.path.join(PKG, "make_icon.py")])
    os.makedirs(RELEASE, exist_ok=True)
    for name in ("clenova.exe", "ClenovaApp.exe"):   # a running .exe can't be overwritten, but it can be moved
        exe = os.path.join(RELEASE, name)
        if os.path.exists(exe):
            os.makedirs(os.path.join(ROOT, "build"), exist_ok=True)
            os.replace(exe, os.path.join(ROOT, "build", f"previous-{int(time.time())}-{name}"))

    # Terminal: commands + full-screen TUI. Textual/Rich load some modules lazily -> collect all.
    pyinstaller("clenova", "cli_entry.py", windowed=False,
                extra=["--collect-all", "textual", "--collect-all", "rich", "--collect-submodules", "clenova"])

    # Desktop: pywebview + WebView2 (pythonnet), with the one-file React UI inside.
    dist = os.path.join(ROOT, "clenova", "desktop", "dist")
    pyinstaller("ClenovaApp", "app_entry.py", windowed=True,
                extra=["--add-data", f"{dist}{os.pathsep}clenova/desktop/dist",
                       "--collect-all", "webview", "--collect-all", "clr_loader", "--collect-all", "pythonnet",
                       "--collect-submodules", "clenova"])
    shutil.copy(os.path.join(ROOT, "GUIDE.md"), RELEASE) if os.path.exists(os.path.join(ROOT, "GUIDE.md")) else None

    # Self-tests on the BUILT files
    print("\n== self-tests ==")
    out = subprocess.run([os.path.join(RELEASE, "clenova.exe"), "version"], capture_output=True, text=True,
                         encoding="utf-8")
    print("clenova.exe version ->", out.stdout.strip() or out.stderr.strip())
    report = os.path.join(tempfile.gettempdir(), "clenova_selftest.json")
    subprocess.run([os.path.join(RELEASE, "ClenovaApp.exe"), "--selftest", report, PKG], timeout=180)
    with open(report, encoding="utf-8") as f:
        r = json.load(f)
    print("ClenovaApp.exe selftest ->", "OK" if r.get("ok") else "FAILED", json.dumps(r.get("events", {})))
    for name in ("clenova.exe", "ClenovaApp.exe"):
        print(f"  {name}: {os.path.getsize(os.path.join(RELEASE, name)) / 1e6:.1f} MB")
    if not r.get("ok"):
        sys.exit(1)


if __name__ == "__main__":
    main()
