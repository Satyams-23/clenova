<div align="center">

<img src="docs/images/logo.png" width="96" alt="Clenova logo">

# Clenova

**Find what fills your disk. Clean it safely. Undo anytime.**

A free, open-source disk cleaner for Windows, made for people who write code.

[![Release](https://img.shields.io/github/v/release/Satyams-23/clenova?color=7B5CFF&label=release)](https://github.com/Satyams-23/clenova/releases/latest)
![Windows 10 | 11](https://img.shields.io/badge/Windows-10%20%7C%2011-00B8D4)
[![build](https://github.com/Satyams-23/clenova/actions/workflows/build.yml/badge.svg)](https://github.com/Satyams-23/clenova/actions/workflows/build.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-FF2E97)](LICENSE)

### [⬇ Download ClenovaApp.exe](https://github.com/Satyams-23/clenova/releases/latest/download/ClenovaApp.exe)

One file, about 30 MB. No installer, no account.

<img src="docs/images/demo.gif" width="860" alt="Clenova scanning a folder, cleaning old node_modules and putting them back with Undo">

</div>

## Why

One old project's `node_modules` was taking **3.5 GB** on my laptop, and a code editor's cache another **1.1 GB**.
None of it was my code. Clenova finds things like that, explains why each one is safe to remove, and lets you put it back.

## What it finds

| | Section | Examples | Ticked for you? |
|---|---|---|---|
| ⌫ | **Junk** | `node_modules`, `__pycache__`, `.next`, build output | Caches, and projects you have not changed for 30 days |
| ⬇ | **Installers** | old setup files, `.msi`, `.iso`, archives | Only installers in Downloads older than 90 days |
| ⧉ | **Duplicates** | identical files, one copy always stays | Never |
| ⚙ | **System** | Windows temp, browser, VS Code, npm and pip caches | Rebuildable caches of apps that are closed |

It also shows a folder-by-folder view of where your space went.

| Junk, with the reason for every row | Duplicates, with the copy that stays |
|---|---|
| ![Junk list](docs/images/junk.png) | ![Duplicates list](docs/images/duplicates.png) |

*Screenshots show the real app on a demo folder.*

## Is it safe?

A cleaner deletes files, so this part matters most.

- **You decide.** Nothing is removed until you press Clean and confirm.
- **Undo.** Cleaned items go to the Recycle Bin or to Clenova's own vault. You can put them back from History.
- **Checked twice.** If a file changed after the scan, it is skipped.
- **Off limits.** Windows, Program Files and your main folders themselves are blocked.
- **Private.** No login and no telemetry. Your files are never uploaded.

**Two things to know**

1. **System cleanup** (Windows Update files, system temp) and **Delete for good** are permanent. Both ask first.
2. Items you can undo **still use disk space** until you delete them for good or empty the Recycle Bin.

## Install

1. Download [`ClenovaApp.exe`](https://github.com/Satyams-23/clenova/releases/latest/download/ClenovaApp.exe).
2. Open it. Windows may say **"Windows protected your PC"**, because the file is new and not code-signed.
   To continue, choose **More info → Run anyway**.
3. Pick a folder and scan. Start with a small one, such as an old projects folder.

Want to be sure the file is the one published here? Compare its hash with `SHA256SUMS.txt` on the
[release page](https://github.com/Satyams-23/clenova/releases/latest):

```powershell
Get-FileHash .\ClenovaApp.exe
```

GitHub builds the files from this public code ([see the runs](https://github.com/Satyams-23/clenova/actions)).
You can also [build it yourself](#build-from-source).

> **Early release.** So far Clenova has been used on one Windows 11 PC. If something looks wrong on yours,
> please [open an issue](https://github.com/Satyams-23/clenova/issues).

## Prefer the terminal?

`clenova.exe` (also on the release page) uses the same engine and the same history.

```bash
clenova scan D:\Projects                      # what is big here?
clenova junk D:\Projects                      # what can be rebuilt?
clenova clean D:\Projects --junk --dry-run    # preview, changes nothing
clenova clean D:\Projects --junk              # clean, asks first
clenova undo                                  # put the last clean back
clenova ui D:\Projects                        # full-screen terminal app
```

Every command and setting is in the **[user guide](GUIDE.md)**.

## How duplicates are found

Reading every byte of every file would be slow, so Clenova goes from cheap checks to expensive ones:

```
all files  →  same size?  →  same first + last 64 KB?  →  same SHA-256?  →  duplicate
```

Only files that pass the first two checks are read in full. Two files are reported only when their SHA-256 matches.

## Build from source

You need Python 3.10+, Node.js and Windows.

```bash
git clone https://github.com/Satyams-23/clenova.git
cd clenova
python -m venv .venv
.venv\Scripts\python -m pip install -e .[dev] pywebview pyinstaller pillow

.venv\Scripts\python -m pytest -q          # run the tests
.venv\Scripts\python packaging\build.py    # tests + both .exe files in release\
```

<details>
<summary><b>Project layout</b></summary>

```
clenova/core/      the engine, shared by all three apps
  scanner.py         walks folders, does not follow links
  junk.py            what counts as junk, and what starts ticked
  duplicates.py      size → partial hash → SHA-256
  installers.py      setup files and archives in Downloads
  systemjunk.py      Windows temp and app caches
  safety.py          the check right before anything moves
  recyclebin.py      send to the Recycle Bin and restore from it
  vault.py           vault, history, undo
  admin.py           System cleanup, in a separate short-lived admin helper
clenova/cli.py     commands (Typer + Rich)
clenova/tui.py     terminal app (Textual)
clenova/desktop/   desktop app (pywebview + React)
packaging/         build scripts and icon
tests/             run on throwaway folders
```

</details>

## Contributing

Bug reports are the most useful help right now. For a new junk rule, say which app or tool creates the folder
and how it gets rebuilt. Please run the tests before you open a pull request.

## License

[MIT](LICENSE) · Made by **Confuse Coder** · [confuse-coder.site](https://www.confuse-coder.site) · [Instagram](https://www.instagram.com/confuse__coder.dev/)
