# Clenova - User Guide

Clenova finds what fills your disk and cleans it safely: junk folders, old installers,
duplicate files, temp files and app caches. Everything it cleans can be undone - except **System cleanup**
and the other actions marked permanent, which always ask first.

You can use it three ways. All three use the same engine and share the same history,
so you can clean in one and undo in another.

| | What | Start it |
|---|---|---|
| **Desktop app** | a normal window with buttons | double-click `ClenovaApp.exe` |
| **Terminal app** | full-screen app inside the terminal | `clenova ui D:\Projects` |
| **Commands** | one command, one answer - good for scripts | `clenova scan D:\Projects` |

---

## 1. Getting it

**Ready-made (Windows 10/11):** put `ClenovaApp.exe` and `clenova.exe` in a folder, e.g. `C:\Tools\Clenova\`.

> **"Windows protected your PC"?** The files are not code-signed yet, so SmartScreen warns
> about any new app. Click **More info → Run anyway**. Some antivirus tools also flag
> new PyInstaller-built apps; that is a known false alarm for unsigned Python apps.

To type `clenova` from any folder, add its folder to PATH once:
```powershell
setx PATH "$env:PATH;C:\Tools\Clenova"
```
(open a new terminal afterwards)

**From source:**
```bash
python -m venv .venv
.venv\Scripts\python -m pip install -e .[dev]
.venv\Scripts\clenova --help
```
Build both `.exe` files yourself: `.venv\Scripts\python packaging\build.py` → `release\`.

---

## 2. Desktop app

1. **Open `ClenovaApp.exe`.** Pick a place (Downloads, Desktop, a drive…) or **Choose a folder to scan**.
   Leave **"Also check Windows temp files & app caches"** on to fill the System section.
2. **Overview** appears in seconds: total size, how much can be cleaned, a **"Where the space goes"** bar
   (Junk / Installers / Duplicates / kept), a **"What kind of files"** bar (videos, images, code…), four cards,
   and on the right an **Info** panel: drive free space (with the cleanable part highlighted and how much
   would be free after cleaning), this folder's share of the drive, what you selected, and scan properties.
   Results arrive in stages - you don't wait for everything:
   - Space, Junk, Installers → right after the scan
   - System → a moment later
   - Duplicates → group by group (a pulsing ● in the sidebar means "still searching")
3. **Review each section** (sidebar):
   | Section | What it shows | Starts ticked |
   |---|---|---|
   | **Space** | folder tree, biggest first. Click to open, double-click to show in Explorer | - |
   | **Junk** | node_modules, `__pycache__`, `.next`, build output, Thumbs.db… | caches, and folders of projects you have not changed for 30 days (`node_modules` only with a lockfile). A project in use says so in its row |
   | **Installers** | setup files, `.msi`, disk images, archives | only installers directly in Downloads for 90+ days |
   | **Duplicates** | identical files, grouped. 🛡 **KEEP** is the copy that stays | nothing |
   | **System** | Windows temp, crash dumps, caches of browsers, VS Code, Cursor, Teams, Slack, Spotify, Steam, npm, pip, uv… **plus apps found automatically** (see below) | rebuildable caches of known apps that are closed |
   Click a row (or its box) to tick/untick. The top box ticks everything **shown**. **↗** shows a file in Explorer.

   **Search & Filter** (Junk, Installers, Duplicates, System): type in **Search…**, or open **☰ Filter**:
   - **Kind** - e.g. only `dependencies`, or only `Chrome cache`
   - **Size** - any, ≥ 1 MB, ≥ 100 MB, ≥ 1 GB
   - **Sort** - biggest / smallest first, name, path (Duplicates: most / least wasted)
   - **Show** - all, only selected, only not selected
   A badge shows how many filters are on; "Showing 2 of 7 · clear" resets them. Filters only change what you
   see - ticks on hidden rows stay as they were.
   **See what is selected:** click **"N selected · size"** in the bottom bar (or the *Selected to clean* card in
   Overview). A panel lists every ticked item, grouped by section. **⤴ show** jumps to that row in its section
   and highlights it; **✕** unticks it; **untick all** clears a section.
   **Apps found automatically:** most desktop apps (Postman, Notion, Figma, WhatsApp, Claude…) are built on
   Chromium/Electron and keep the same cache folders (`Cache`, `Code Cache`, `GPUCache`). Clenova finds these
   in `AppData` even for apps it has no rule for. They start **unticked** - you decide. Your data (logins,
   settings, `Local Storage`) is never listed. If the app is open, its cache is blocked (⊘).

   **System cleanup** (System, below the list): Windows folders that need admin rights. **Permanent, no undo.**
   Tick the tasks, press **Clean system files…**, then say Yes to the Windows permission prompt (once for all tasks).
   | Task | Ticked at start | Afterwards |
   |---|---|---|
   | Windows Update downloads | yes | a waiting update is downloaded again |
   | Windows temp folder (older than 24 h) | yes | nothing |
   | Update sharing cache | yes | nothing |
   | System error reports | yes | old crash reports are gone |
   | Blue screen dumps | no | you can't look into old blue screens any more |
   | Old Windows components (WinSxS, done by Windows' own DISM) | no | installed updates can't be uninstalled; 5-20 minutes |

   A "?" means the size needs admin rights to read; you see what was freed afterwards.

   **Space Windows manages** (bottom of System): big space users, each with the safe way to free it:
   | Card | How it's freed |
   |---|---|
   | Recycle Bin | **Empty Recycle Bin…** (asks first, permanent - also things you deleted yourself) |
   | Windows Update & system temp | **System cleanup** above, or **Open Storage settings** → Temporary files |
   | Previous Windows (Windows.old) | Storage settings → Temporary files → Previous Windows installation(s) |
   | Hibernation file | **Copy** `powercfg /h off` → run it in an admin terminal (only if you never hibernate) |
   | Page file | best left alone; **Open Performance options** if you must |
   | WSL / Docker disks | never delete - **Copy** `docker system prune`, then compact the disk |
   | System Restore points | **Open System Protection** → Configure |
   Overview shows the total as **"+ X more that Windows manages"**.

   **What this scan didn't check** (Overview → Info): folders that need admin rights (with their paths),
   OneDrive online-only files (not counted - they use no disk space, and reading them would download them),
   links not followed, and what's outside the chosen folder.
4. **Clean selected** (bottom bar). The dialog tells you which sections the items come from and where they go
   (♻ Recycle Bin or 🔒 vault - see section 5). Press **Clean**. The biggest items go first, and **■ Stop** ends it early.
   Parts of installed apps (AppData, .vscode, .cursor...) are never listed as junk.
   When it is done, Clenova says how much was moved and that **the space is not free yet**: **Free the space now…**
   deletes just those items for good (asks once more), **Later** keeps undo. The lists update by themselves, without a
   rescan. Press **↻ Rescan** only when you want a completely new look at the folder.
5. **Undo last** (bottom bar) puts the last clean back. It is greyed out when there is nothing left to undo.
6. **History** - every clean, **item by item**:
   - Four counters: in Recycle Bin · in vault · restored · deleted/gone.
   - Each clean is a group; each item shows where it is: **In Recycle Bin**, **In vault**, **Restored**,
     **Deleted for good**, **Removed outside Clenova** (e.g. you emptied the Recycle Bin in Windows), or
     **Partly deleted** (a file was in use: it can't be restored, delete it again to free the rest).
   - Only items that still use disk space have a tick box. Tick items (or a whole clean with its top box), then
     **↺ Restore selected** or **Delete selected for good** (asks first, frees the space immediately - works for
     Recycle Bin items too).
   - With nothing ticked, **↺ Undo last clean** appears - but only if something is still restorable.
   - Tabs: **Still here** (opens first) · Restored · Deleted · All records. Restored and deleted items are only
     records. Each file shows once, with its **present** state; if you cleaned the same folder several times, the
     older lines are only in All records. **Clear old records** removes those lines without touching any file.
   - **System cleanup** shows in Deleted as one line per task (⚙, *permanent*): when, how much, and how many files
     were in use. It is only a record: those files can't be restored.
   - Status is **checked on disk** every time you open History. **⟳ Check again** re-checks now: it shows
     *Checking…*, then *✓ checked 10:31* and a message - "nothing changed", or which items changed
     (e.g. you emptied the Recycle Bin in Windows).
   - **⚠ a new copy exists there** = the app recreated that folder after cleaning; restoring will skip it
     (Clenova never overwrites). You can still delete the old copy for good.
7. **Change folder anytime:** click the folder path at the top. The menu has **Browse for another folder…**,
   your **Recent** folders, **Places** (Downloads, Desktop, drives…) and **Back to start screen**.
   The start screen also shows recent folders, and a running scan can be cancelled.
8. **Themes:** the three dots at the bottom of the sidebar (Neon, Cyber, Sunset). **Guide** in the sidebar is a short version of this page.

Keyboard in dialogs: **Enter** = confirm, **Esc** = cancel. A permanent delete never starts with Enter, only with a click.

---

## 3. Terminal app (`clenova ui`)

```bash
clenova ui                        # current folder
clenova ui D:\Projects            # a folder
clenova ui D:\ --no-system        # skip temp/cache check
clenova ui D:\Photos -m 1MB       # ignore duplicates smaller than 1 MB
clenova ui D:\ -x node_modules    # skip folders by name (repeatable)
```

Tabs: **Space · Junk · Installers · Duplicates · System · History**

| Key | Does |
|---|---|
| `←` `→` | switch tabs |
| `↑` `↓` | move in a list |
| `Enter` | open a folder (Space tab) |
| `Space` | tick / untick the row |
| `a` | tick all / none in this tab |
| `c` | clean ticked items (asks first) |
| `u` | undo last clean |
| `e` | delete vault items for good (asks first) |
| `r` | rescan |
| `t` | next colour theme |
| `q` | quit |
| `Ctrl+P` | command palette |

Use **Windows Terminal** for the best colours and emoji.

---

## 4. Commands

Every command: `clenova <command> --help`.

### Look (never changes anything)
| Command | Shows |
|---|---|
| `clenova scan [PATH] [-n 15] [-x NAME]` | biggest folders and biggest files |
| `clenova junk [PATH] [-x NAME]` | rebuildable junk and why it's safe |
| `clenova installers [PATH] [-x NAME]` | installers / archives you already used |
| `clenova dupes [PATH] [-m 1KB] [-n 20] [-x NAME]` | duplicate groups + the funnel (size → partial hash → SHA-256) |
| `clenova system [--no-windows]` | temp files and app caches (incl. auto-found apps), then **space Windows manages** with how to free each |
| `clenova sysclean` | System cleanup tasks and their sizes (only looks) |
| `clenova bin` | how much the Windows Recycle Bin holds |
| `clenova history` | every past clean |
| `clenova version` | version |

### Clean
```bash
clenova clean PATH --junk                  # safe junk (what starts ticked)
clenova clean PATH --all-junk              # + build/dist/venv/temp (the "ask" ones)
clenova clean PATH --installers            # old installers in Downloads
clenova clean PATH --system                # temp files + closed apps' caches
clenova clean PATH --dupes [-m 1MB]        # extra copies, keeps one per group
clenova clean PATH --junk --dupes --dry-run   # show what WOULD happen, change nothing
clenova clean PATH --junk -y               # no questions (for scripts)
```
Without `-y` it lists every item with a number, lets you **skip numbers** (`2,5-7`), then asks yes/no.
The **Goes to** column says ♻ Recycle Bin or 🔒 vault for each item.

### System cleanup (admin, permanent)
```bash
clenova sysclean                             # only look
clenova sysclean --go                        # clean the selected tasks: Clenova asks, then Windows asks
clenova sysclean update_cache crash_dumps --go   # chosen tasks only
```

### History, undo & free space
```bash
clenova history                       # one line per clean
clenova history -i                    # every item: key, size, bin/vault, status (checked on disk)
clenova undo                          # put the last clean back
clenova undo 20261112-0139            # a specific clean (id prefix is enough)
clenova restore 20261112-024315:3     # restore ONE item (key from `history -i`)
clenova restore 20261112-024315       # restore every restorable item of that clean
clenova purge 20261112-024315:0 20261112-024315:1   # delete chosen items for good - Recycle Bin or vault (asks first)
clenova empty                         # permanently delete everything in the vault (asks first)
clenova bin --empty                   # empty the WHOLE Windows Recycle Bin (asks first, permanent)
```
Item statuses: `in Recycle Bin` · `in vault` (both restorable) · `restored` · `deleted for good` · `gone (emptied in Windows)`.

### Examples
```bash
clenova scan C:\ -n 25                          # what's eating drive C?
clenova junk D:\code                            # how much do old projects waste?
clenova clean D:\code --junk --dry-run          # preview
clenova clean D:\code --junk                    # do it
clenova dupes "%USERPROFILE%\Pictures" -m 500KB
clenova installers "%USERPROFILE%\Downloads"
```

---

## 5. Where cleaned items go

| | ♻ Recycle Bin (normal) | 🔒 Clenova vault |
|---|---|---|
| Used for | almost everything | USB / network drives (no Recycle Bin), items bigger than 5% of the drive, folders with 5,000+ files, and any clean with more than 100 items (a rename each, so it takes seconds) |
| Why | familiar - you can also restore from Windows | Windows would delete those **for real**, or take minutes to recycle 100,000 tiny files |
| Undo in Clenova | ✔ | ✔ |
| Space is freed | when you empty the Windows Recycle Bin | when you **Delete for good** (app) / `e` (terminal app) / `clenova empty` |

Undo works from any of the three tools, because they share one history file.

---

## 6. Safety rules

- **Re-checked before moving:** if a file changed since the scan (size or date), it is skipped.
- **Undo never overwrites:** if something new now sits at the original path, that item is not restored.
- **Never touched:** drive roots, `Windows`, `Program Files`, `ProgramData`, your user folder and its
  Desktop / Documents / Downloads / Pictures / Music / Videos folders themselves (their contents can be cleaned).
- **Running apps:** a browser/app cache is blocked (⊘ / ⚠) while that app is open.
- **Portable apps:** a plain `.exe` is never pre-ticked - it might be a program you run from Downloads.
- **Programs inside Downloads:** anything under a `bin` folder or next to `.dll` files is never called an installer.
- **Permanent deletes** happen only when you choose **Delete for good** / **Empty Recycle Bin** (app),
  `e` (terminal app), `clenova purge` / `clenova empty` / `clenova bin --empty` - and every one of them asks first.
- **Admin rights:** Clenova itself never runs as admin. Only System cleanup starts a small helper through the
  Windows permission prompt. It knows six fixed tasks, accepts no paths, never follows links, and then quits.
- **Windows.old, hibernation, page file, restore points, WSL disks** are never deleted by Clenova - it only
  shows their size and opens the right Windows screen.
- **OneDrive online-only files** are never read, so scanning never downloads them.

---

## 7. Settings

| What | How |
|---|---|
| Keep list (never clean these) | create `%USERPROFILE%\.clenova\config.json`: `{"keep": ["D:\\Important", "C:\\Users\\me\\Work"]}` |
| Skip folders while scanning | `-x NAME` or `-x FULL\PATH` (repeatable) |
| Move Clenova's data folder | set env var `CLENOVA_HOME` |
| History file | `%USERPROFILE%\.clenova\history.json` |

---

## 8. Troubleshooting

| Problem | Fix |
|---|---|
| "Windows protected your PC" | More info → Run anyway (unsigned app) |
| Scanning a whole drive takes long | about a minute per million files is normal; duplicates keep searching after that and you can already clean. A single folder takes seconds |
| Where are the tiny files? | items under 1 MB are folded into one line (count + total size). Tick them all there, or press **Show them**. Long lists show 200 rows at a time |
| A small duplicate is missing after scanning a whole drive | above 200,000 files, only files of 100 KB or more are compared - scan just that folder. Copies inside Windows, Program Files and junk folders (node_modules) are never listed |
| Chrome/Edge cache shows ⊘ | close that browser fully (check the tray), then Rescan |
| "failed (file in use?)" | an app has the file open - close it and clean again |
| "skipped - changed since scan" | the file changed after scanning - Rescan and try again |
| "no longer in the Recycle Bin / vault" on undo | it was emptied from Windows (or restored there) already |
| Desktop app shows a blank window | it needs Microsoft Edge WebView2 (built into Windows 11; on Windows 10 install "WebView2 Runtime" from Microsoft) |
| Strange characters in old `cmd.exe` | use Windows Terminal |
| Scan of `C:\` says "N locations could not be read" | normal - some system folders need admin rights, and scanning never asks for them. Overview → *What this scan didn't check* lists them |
| A size shows "?" or "at least" in Space Windows manages | that folder needs admin rights to measure; System cleanup shows what was freed afterwards |
| System cleanup: "restart the PC first" | an installed update waits for a restart - restart, then clean |
| Windows asks about an "Unknown publisher" | normal - the .exe is not code-signed yet |
| Folder total is smaller than Explorer's "Size" | OneDrive online-only files aren't counted (they use no disk) - see *Online-only files* in Properties |
