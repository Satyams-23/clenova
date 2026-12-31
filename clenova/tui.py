"""Clenova terminal UI (Textual). Same core engine as the CLI - this file only draws and reacts.

Results arrive in stages, each shown the moment it is ready:
  1. scan done        -> Space, Junk, Installers tabs fill  (seconds)
  2. system check     -> System tab fills                    (seconds)
  3. duplicate search -> Duplicates tab fills group by group (can take minutes)
All of it runs in a background thread; results reach the screen via call_from_thread().
"""
from __future__ import annotations

import os
import re
import time
from collections import Counter, defaultdict

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.theme import Theme
from textual.widgets import (
    Button, DataTable, Footer, Header, Label, ProgressBar, Static, TabbedContent, TabPane, Tree,
)
from textual.worker import get_current_worker

from clenova.core import (
    Target, Vault, auto_min_size, find_duplicates, find_installers, find_junk, find_system_junk, human,
    no_dupe_zones, scan,
)
from clenova.core.models import ScanResult

MAX_CHILDREN = 300  # per folder in the tree; huge folders stay snappy

# ---------------------------------------------------------------- themes
# Press `t` in the app to cycle. Each theme also drives the bar gradient + size colours.
THEMES = {
    "clenova-neon": Theme(
        name="clenova-neon", dark=True,
        primary="#FF2E97", secondary="#00E5FF", accent="#B6FF3B",
        foreground="#F4EEFF", background="#0A0614", surface="#130B22", panel="#1D1035",
        success="#3DFF8E", warning="#FFC53D", error="#FF4D6D",
        variables={"footer-key-foreground": "#FF2E97", "footer-background": "#1D1035",
                   "block-cursor-background": "#FF2E97", "block-cursor-foreground": "#0A0614"},
    ),
    "clenova-cyber": Theme(
        name="clenova-cyber", dark=True,
        primary="#00F0FF", secondary="#FFB000", accent="#FF3DF5",
        foreground="#E8FDFF", background="#03070D", surface="#08121C", panel="#0E1E2E",
        success="#28FFB4", warning="#FFB000", error="#FF3B5C",
        variables={"footer-key-foreground": "#FFB000", "footer-background": "#0E1E2E",
                   "block-cursor-background": "#00F0FF", "block-cursor-foreground": "#03070D"},
    ),
    "clenova-sunset": Theme(
        name="clenova-sunset", dark=True,
        primary="#FF6B35", secondary="#FFD23F", accent="#EE4266",
        foreground="#FFF4E8", background="#120608", surface="#1E0B10", panel="#2C1018",
        success="#7CFF6B", warning="#FFD23F", error="#EE4266",
        variables={"footer-key-foreground": "#FFD23F", "footer-background": "#2C1018",
                   "block-cursor-background": "#FF6B35", "block-cursor-foreground": "#120608"},
    ),
}
GRADIENTS = {  # bar colours, left -> right
    "clenova-neon": ("#00E5FF", "#7B5CFF", "#FF2E97"),
    "clenova-cyber": ("#28FFB4", "#00F0FF", "#FF3DF5"),
    "clenova-sunset": ("#FFD23F", "#FF6B35", "#EE4266"),
}
_gradient = GRADIENTS["clenova-neon"]

KIND_COLORS = {
    "dependencies": "#FF2E97", "build output": "#FFC53D", "cache": "#00E5FF", "environment": "#B98CFF",
    "system junk": "#7CFFCB", "temp file": "#FF8A5C",
    "installer": "#FF8A5C", "disk image": "#B98CFF", "archive": "#FFC53D",
}
MUTED = "#8f84a8"


def _mix(a: str, b: str, t: float) -> str:
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def _grad_color(t: float) -> str:
    """t in 0..1 along the current 3-stop gradient."""
    a, m, b = _gradient
    return _mix(a, m, t * 2) if t < 0.5 else _mix(m, b, (t - 0.5) * 2)


def bar(part: int, whole: int, width: int = 16) -> Text:
    n = round(width * part / whole) if whole else 0
    out = Text()
    for i in range(width):
        if i < n:
            out.append("█", style=_grad_color(i / max(width - 1, 1)))
        else:
            out.append("·", style="#3a2d55")
    return out


def size_text(n: int, bold: bool = True) -> Text:
    """Colour by magnitude: GB shouts, MB speaks, KB whispers."""
    if n >= 1024**3:
        color = _gradient[2]
    elif n >= 100 * 1024**2:
        color = _mix(_gradient[1], _gradient[2], 0.5)
    elif n >= 1024**2:
        color = _gradient[1]
    elif n >= 1024:
        color = _gradient[0]
    else:
        color = "#6f6488"
    return Text(human(n).rjust(9), style=f"{'bold ' if bold else ''}{color}")


def kind_text(kind: str) -> Text:
    return Text(f"● {kind}", style=KIND_COLORS.get(kind, "#F4EEFF"))


class Cancelled(Exception):
    pass


def short_path(path: str) -> str:
    """C:\\Users\\me\\AppData\\Local\\Google\\... -> %LOCALAPPDATA%\\Google\\..."""
    for var in ("LOCALAPPDATA", "APPDATA", "TEMP", "USERPROFILE"):
        base = os.environ.get(var)
        if base and os.path.normcase(path).startswith(os.path.normcase(base) + os.sep):
            return ("~" if var == "USERPROFILE" else f"%{var}%") + path[len(base):]
    return path


def short_reason(why: str) -> str:
    return re.sub(r"[\d,]+ files", "many files", why)


# ---------------------------------------------------------------- dialogs
class Confirm(ModalScreen[bool]):
    BINDINGS = [Binding("y", "answer(True)", "Yes"), Binding("n,escape", "answer(False)", "No")]

    def __init__(self, title: str, body: str, danger: bool = False):
        super().__init__()
        self.title_text, self.body, self.danger = title, body, danger

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Label(self.title_text, id="dialog-title")
            yield Static(self.body, id="dialog-body")
            with Horizontal(id="dialog-buttons"):
                yield Button("Yes  (y)", variant="error" if self.danger else "success", id="yes")
                yield Button("No  (n)", variant="default", id="no")

    def action_answer(self, value: bool) -> None:
        self.dismiss(value)

    @on(Button.Pressed)
    def pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")


# ---------------------------------------------------------------- app
LIST_TABS = ("junk", "installers", "dupes", "system")


class ClenovaApp(App):
    TITLE = "Clenova"
    CSS = """
    Screen { background: $background; }
    Header { background: $panel; color: $primary; text-style: bold; }
    HeaderTitle { color: $primary; text-style: bold; }
    #status { height: 1; padding: 0 1; color: $secondary; background: $surface; }
    #progress { height: 1; padding: 0 1; background: $surface; }
    #progress Bar { width: 1fr; }
    #progress Bar > .bar--bar { color: $primary; }
    #progress Bar > .bar--indeterminate { color: $secondary; }
    #progress.done { display: none; }

    Tabs { background: $surface; }
    Tab { color: $foreground 55%; }
    Tab.-active { color: $primary; text-style: bold; }
    Tabs:focus Tab.-active { background: $primary; color: $background; }
    Tab:hover { color: $secondary; }
    Underline > .underline--bar { color: $primary; background: $panel; }

    TabbedContent { height: 1fr; }
    TabPane { height: 1fr; padding: 0; }
    DataTable { height: 1fr; background: $background; }
    DataTable > .datatable--header { background: $panel; color: $secondary; text-style: bold; }
    DataTable > .datatable--even-row { background: $surface 60%; }
    DataTable > .datatable--cursor { background: $primary 35%; color: $foreground; text-style: bold; }
    DataTable > .datatable--hover { background: $secondary 12%; }
    Tree { height: 1fr; background: $background; }
    Tree > .tree--guides { color: $secondary 45%; }
    Tree > .tree--guides-selected { color: $primary; }
    Tree > .tree--cursor { background: $primary 35%; color: $foreground; text-style: bold; }
    Tree:focus > .tree--cursor { background: $primary 35%; color: $foreground; text-style: bold; }

    .info { height: auto; padding: 0 2; margin: 1 1 0 1; border: round $primary; background: $surface; }
    #selection { height: 1; padding: 0 1; background: $primary 22%; color: $foreground; text-style: bold; }
    Footer { background: $panel; }

    Confirm { align: center middle; background: $background 70%; }
    #dialog { width: 80; height: auto; padding: 1 2; border: heavy $primary; background: $panel; }
    #dialog-title { text-style: bold; color: $primary; margin-bottom: 1; }
    #dialog-buttons { height: auto; margin-top: 1; align-horizontal: right; }
    #dialog-buttons Button { margin-left: 2; }
    """
    BINDINGS = [
        Binding("space", "toggle", "Select"),
        Binding("a", "toggle_all", "All/none"),
        Binding("c", "clean", "Clean"),
        Binding("u", "undo", "Undo"),
        Binding("e", "empty", "Empty vault"),
        Binding("r", "rescan", "Rescan"),
        Binding("t", "next_theme", "Theme"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, root: str, exclude: list[str] | None = None, min_dupe_size: int = 1024,
                 system: bool = True):
        super().__init__()
        self.root = os.path.abspath(root)
        self.exclude = exclude or []
        self.min_dupe_size = min_dupe_size
        self.check_system = system
        self.vault = Vault()
        self.result: ScanResult | None = None
        self.files_by_dir: dict[str, list] = {}
        self.targets: dict[str, Target] = {}       # every selectable row, keyed by path
        self.selected: set[str] = set()
        self.blocked: dict[str, str] = {}          # path -> why it can't be selected
        self.source: dict[str, str] = {}           # path -> tab it came from (for the confirm breakdown)
        self.gen = 0                               # bumps on every scan; stale results are ignored
        self.junk, self.installers, self.system_items = [], [], []
        self.dupe_groups, self.dupe_stats, self.dupes_done = [], None, False
        self.dupe_progress = ""

    # ---------- layout ----------
    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        yield Static("", id="status")
        yield ProgressBar(id="progress", show_eta=False, show_percentage=False)
        with TabbedContent(initial="space"):
            with TabPane("Space", id="space"):
                yield Tree("…", id="tree")
            with TabPane("Junk", id="junk"):
                yield DataTable(id="junk-table", cursor_type="row", zebra_stripes=True)
            with TabPane("Installers", id="installers"):
                yield DataTable(id="installers-table", cursor_type="row", zebra_stripes=True)
            with TabPane("Duplicates", id="dupes"):
                yield Static("", id="funnel", classes="info")
                yield DataTable(id="dupes-table", cursor_type="row", zebra_stripes=True)
            with TabPane("System", id="system"):
                yield Static("", id="system-info", classes="info")
                yield DataTable(id="system-table", cursor_type="row", zebra_stripes=True)
                yield Static("", id="win-info", classes="info")
            with TabPane("History", id="history"):
                yield DataTable(id="history-table", cursor_type="row", zebra_stripes=True)
        yield Static("", id="selection")
        yield Footer()

    def _columns(self, table_id: str, cols: tuple[tuple[str, str], ...]) -> None:
        t = self.query_one(table_id, DataTable)
        t.add_column(" ", key="sel", width=3)
        for label, key in cols:
            t.add_column(label, key=key)

    def on_mount(self) -> None:
        for th in THEMES.values():
            self.register_theme(th)
        self.apply_theme("clenova-neon")
        self.sub_title = self.root
        self._columns("#junk-table", (("Size", "size"), ("Kind", "kind"), ("Path", "path"), ("Why it's safe", "why")))
        self._columns("#installers-table", (("Size", "size"), ("Kind", "kind"), ("Path", "path"), ("Details", "why")))
        self._columns("#dupes-table", (("Group", "group"), ("Size", "size"), ("Role", "role"), ("Path", "path")))
        self._columns("#system-table", (("Size", "size"), ("What", "kind"), ("Path", "path"), ("Note", "why")))
        ht = self.query_one("#history-table", DataTable)
        for c in ("Id", "When", "Items", "Size", "Where", "State", "What"):
            ht.add_column(c)
        self.fill_history()
        self.run_scan()

    # ---------- background scan, in stages ----------
    @work(thread=True, exclusive=True, group="scan")
    def run_scan(self) -> None:
        worker = get_current_worker()
        gen = self.gen = self.gen + 1

        def ui(fn, *args):
            if worker.is_cancelled:
                raise Cancelled
            self.call_from_thread(fn, gen, *args)

        try:
            ui(self.stage_start)
            t0 = time.perf_counter()
            result = scan(self.root, exclude=self.exclude,
                          on_progress=lambda n, b: ui(self.set_status, f"Scanning… {n:,} files · {human(b)}"))
            junk, installers = find_junk(result), find_installers(result)
            ui(self.stage_scan, result, junk, installers, time.perf_counter() - t0)

            if self.check_system:
                self.run_winspace(gen)
                system = find_system_junk(on_progress=lambda name, n, total: ui(
                    self.set_dupe_progress, f"checking {name}…"))
                ui(self.stage_system, system)

            def dupe_progress(stage: str, done: int, total: int) -> None:
                label = "partial hash" if stage == "partial" else "full SHA-256"
                ui(self.set_dupe_progress, f"{label} {done:,}/{total:,}", (done, total))
            min_size = self.min_dupe_size if self.min_dupe_size != 1024 else auto_min_size(len(result.files))
            groups, stats = find_duplicates(result.files, min_size=min_size, on_progress=dupe_progress,
                                            on_group=lambda g: ui(self.add_dupe_group, g),
                                            skip=no_dupe_zones(junk))
            ui(self.stage_dupes_done, stats)
        except Cancelled:
            return

    def set_status(self, gen: int, msg: str) -> None:
        if gen == self.gen:
            self.query_one("#status", Static).update(msg)

    def show_progress(self, value: tuple[int, int] | None) -> None:
        pb = self.query_one("#progress", ProgressBar)
        pb.remove_class("done")
        if value is None:
            pb.update(total=None)
        else:
            pb.update(total=value[1], progress=value[0])

    def stage_start(self, gen: int) -> None:
        self.show_progress(None)
        self.dupe_groups, self.dupe_stats, self.dupes_done = [], None, False
        self.query_one("#dupes-table", DataTable).clear()
        self.render_funnel()

    # ---------- stage 1: scan -> Space, Junk, Installers ----------
    def stage_scan(self, gen: int, result, junk, installers, took: float) -> None:
        if gen != self.gen:
            return
        self.result = result
        self.files_by_dir = defaultdict(list)
        for f in result.files:
            self.files_by_dir[os.path.dirname(f.path)].append(f)
        self.targets.clear()
        self.blocked.clear()
        self.source.clear()
        self.junk, self.installers = junk, installers
        self.selected = {j.path for j in junk if j.selected} | {i.path for i in installers if i.selected}

        msg = f"{len(result.files):,} files · {human(result.total_size)} · {took:.1f}s"
        if result.errors:
            msg += f" · {len(result.errors)} unreadable"
        if result.skipped_links:
            msg += f" · {result.skipped_links} links skipped"
        self.scan_msg = msg
        self.set_status(gen, msg + "  ·  searching duplicates…")
        self.fill_tree()
        self.fill_junk()
        self.fill_installers()
        self.update_selection()

    # ---------- space Windows manages (own thread: the Update cache can be 100k files) ----------
    @work(thread=True, group="win")
    def run_winspace(self, gen: int) -> None:
        from clenova.core.winspace import find_insights
        try:
            ins = find_insights()
        except Exception:
            ins = []
        self.call_from_thread(self.fill_winspace, gen, ins)

    WIN_HINTS = {
        "recycle_bin": "run [b]clenova bin --empty[/] (permanent)",
        "windows_update": "run [b]clenova sysclean[/] (asks for admin)",
        "windows_old": "Settings › System › Storage › Temporary files › Previous Windows",
        "hiberfil": "admin terminal: [b]powercfg /h off[/] (if you never hibernate)",
        "pagefile": "best left alone",
        "wsl_disks": "never delete - prune inside, then compact the disk",
        "restore_points": "System Protection › Configure",
    }

    def fill_winspace(self, gen: int, ins) -> None:
        if gen != self.gen:
            return
        if not ins:
            self.query_one("#win-info", Static).update("")
            return
        lines = [f"[b]Space Windows manages[/] [{MUTED}]- how to free it (details: clenova system)[/]"]
        for i in ins:
            size = human(i.size) if i.size is not None else "?"
            lines.append(f"  [b #FF2E97]{size:>9}[/]  {i.name:<34} [{MUTED}]→ {self.WIN_HINTS.get(i.key, '')}[/]")
        self.query_one("#win-info", Static).update("\n".join(lines))

    # ---------- stage 2: system temp & caches ----------
    def stage_system(self, gen: int, items) -> None:
        if gen != self.gen:
            return
        self.system_items = items
        self.selected |= {i.path for i in items if i.selected}
        self.fill_system()
        self.update_selection()

    # ---------- stage 3: duplicates, streamed ----------
    def set_dupe_progress(self, gen: int, text: str, value: tuple[int, int] | None = None) -> None:
        if gen != self.gen:
            return
        self.dupe_progress = text
        if value:
            self.show_progress(value)
        self.render_funnel()

    def add_dupe_group(self, gen: int, g) -> None:
        if gen != self.gen:
            return
        self.dupe_groups.append(g)
        self._add_group_rows(len(self.dupe_groups), g)
        self.set_tab_label("dupes", "Duplicates", len(self.dupe_groups), live=True)

    def stage_dupes_done(self, gen: int, stats) -> None:
        if gen != self.gen:
            return
        self.dupe_stats, self.dupes_done = stats, True
        self.query_one("#progress", ProgressBar).add_class("done")
        self.set_tab_label("dupes", "Duplicates", len(self.dupe_groups))
        self.render_funnel()
        self.set_status(gen, self.scan_msg)

    # ---------- drawing ----------
    def set_tab_label(self, tab: str, name: str, count: int, live: bool = False) -> None:
        self.query_one(TabbedContent).get_tab(tab).label = f"{name} ({count}{'…' if live else ''})"

    def rel(self, path: str) -> str:
        r = os.path.relpath(path, self.root) if os.path.splitdrive(path)[0] == os.path.splitdrive(self.root)[0] else ".."
        return path if r.startswith("..") else r

    def node_label(self, name: str, size: int, is_dir: bool) -> Text:
        parent = self.result.total_size if self.result else 0
        icon = "📁 " if is_dir else "📄 "
        name_style = "bold #F4EEFF" if is_dir else "#b9aed6"
        return size_text(size) + Text(" ") + bar(size, parent) + Text(f" {icon}") + Text(name, style=name_style)

    def fill_tree(self) -> None:
        tree = self.query_one("#tree", Tree)
        tree.clear()
        tree.root.set_label(self.node_label(os.path.basename(self.root) or self.root, self.result.total_size, True))
        tree.root.data = self.root
        self.add_children(tree.root, self.root)
        tree.root.expand()

    def add_children(self, node, folder: str) -> None:
        r = self.result
        items = [(d, r.dir_sizes[d], True) for d in r.dir_children.get(folder, [])]
        items += [(f.path, f.size, False) for f in self.files_by_dir.get(folder, [])]
        items.sort(key=lambda x: x[1], reverse=True)
        for path, size, is_dir in items[:MAX_CHILDREN]:
            has_kids = is_dir and (r.dir_children.get(path) or self.files_by_dir.get(path))
            node.add(self.node_label(os.path.basename(path), size, is_dir), data=path,
                     allow_expand=bool(has_kids))
        if len(items) > MAX_CHILDREN:
            rest = sum(s for _, s, _ in items[MAX_CHILDREN:])
            node.add_leaf(Text(f"{human(rest):>9}  … {len(items) - MAX_CHILDREN} more items", style="dim"))

    @on(Tree.NodeExpanded)
    def expand(self, event: Tree.NodeExpanded) -> None:
        node = event.node
        if node.data and not node.children:
            self.add_children(node, node.data)

    def fill_junk(self) -> None:
        t = self.query_one("#junk-table", DataTable)
        t.clear()
        for j in self.junk:
            self.targets[j.path] = Target(j.path, j.size, j.mtime, j.is_dir, j.rule.category, j.files)
            self.source[j.path] = "Junk"
            t.add_row(self.check(j.path), size_text(j.size), kind_text(j.rule.category), self.rel(j.path),
                      Text(j.why, style=f"italic {MUTED}"), key=j.path)
        self.set_tab_label("junk", "Junk", len(self.junk))

    def fill_installers(self) -> None:
        t = self.query_one("#installers-table", DataTable)
        t.clear()
        for i in self.installers:
            self.targets[i.path] = Target(i.path, i.size, i.mtime, False, i.kind)
            self.source[i.path] = "Installers"
            t.add_row(self.check(i.path), size_text(i.size), kind_text(i.kind), self.rel(i.path),
                      Text(i.why, style=f"italic {MUTED}"), key=i.path)
        self.set_tab_label("installers", "Installers", len(self.installers))

    def fill_system(self) -> None:
        t = self.query_one("#system-table", DataTable)
        t.clear()
        total = sum(i.size for i in self.system_items)
        c2 = _gradient[2]
        self.query_one("#system-info", Static).update(
            f"[b]Temp files & app caches outside your folders[/] · [b {c2}]{human(total)}[/] found\n"
            f"[{MUTED}]Apps rebuild these. Close a browser/app first to clean its cache.[/]"
            if self.check_system else f"[{MUTED}]System check is off.[/]")
        for i in self.system_items:
            self.targets[i.path] = Target(i.path, i.size, i.mtime, i.is_dir, i.group, i.files, i.apps)
            if i.blocked_by:
                self.blocked[i.path] = i.blocked_by
                self.selected.discard(i.path)
            note = Text(f"⚠ {i.blocked_by}", style="bold #FFC53D") if i.blocked_by \
                else Text(i.why, style=f"italic {MUTED}")
            sel = Text(" ⊘", style="#FFC53D") if i.blocked_by else self.check(i.path)
            t.add_row(sel, size_text(i.size), Text(i.group, style="#00E5FF"), short_path(i.path), note, key=i.path)
            self.source[i.path] = "System"
        self.set_tab_label("system", "System", len(self.system_items))

    def render_funnel(self) -> None:
        c0, c1, c2 = _gradient
        st = self.dupe_stats
        if not self.dupes_done or st is None:
            self.query_one("#funnel", Static).update(
                f"[b {c1}]Searching for duplicates…[/] [{MUTED}]{self.dupe_progress}[/]\n"
                f"[{MUTED}]Groups appear below as soon as each one is proven identical. "
                f"Other tabs are ready - you can clean them now.[/]")
            return
        arrow = "[#6f6488]  ━━▶  [/]"
        self.query_one("#funnel", Static).update(
            f"[b {c0}]{st.files_in:,}[/] files{arrow}"
            f"[b {_mix(c0, c1, .5)}]{st.same_size:,}[/] same size{arrow}"
            f"[b {c1}]{st.same_partial:,}[/] same start+end{arrow}"
            f"[b {c2}]{st.confirmed:,} identical[/]\n"
            f"[{MUTED}]Fully read only [b]{human(st.bytes_fully_hashed)}[/b] of "
            f"{human(self.result.total_size)} · nothing pre-selected, pick copies with Space[/]")

    def _add_group_rows(self, n: int, g) -> None:
        t = self.query_one("#dupes-table", DataTable)
        keep = g.keeper()
        group = Text(f"#{n}", style=f"bold {_grad_color((n - 1) % 5 / 4)}")
        for f in g.files:
            if f is keep:
                t.add_row(Text(" 🛡", style="#3DFF8E"), group, size_text(f.size),
                          Text("KEEP", style="bold #0A0614 on #3DFF8E"),
                          Text(self.rel(f.path), style="#3DFF8E"), key=f"keep:{f.path}")
            else:
                self.targets[f.path] = Target(f.path, f.size, f.mtime, False, f"copy of {os.path.basename(keep.path)}",
                                              copies=tuple(x for x in g.files if x is not f))
                self.source[f.path] = "Duplicates"
                t.add_row(self.check(f.path), group, size_text(f.size),
                          Text("COPY", style="bold #0A0614 on #FF4D6D"), self.rel(f.path), key=f.path)

    def refill_dupes(self) -> None:
        self.query_one("#dupes-table", DataTable).clear()
        for n, g in enumerate(self.dupe_groups, 1):
            self._add_group_rows(n, g)
        self.render_funnel()

    def fill_history(self) -> None:
        t = self.query_one("#history-table", DataTable)
        t.clear()
        colors = {"cleaned": "bold #FFC53D", "undone": "bold #3DFF8E", "finished": "#6f6488"}
        for o in reversed(self.vault.history()):
            where = " · ".join(x for x in (f"♻ {o.count('recycle')} bin" if o.count("recycle") else "",
                                           f"🔒 {o.count('vault')} vault" if o.count("vault") else "",
                                           "✕ permanent" if o.count("admin") else "") if x)
            t.add_row(o.id, time.strftime("%Y-%m-%d %H:%M", time.localtime(o.time)), str(len(o.items)),
                      human(o.bytes_moved), where, Text(o.state, style=colors.get(o.state, "")), o.label)

    # ---------- selection ----------
    def check(self, path: str) -> Text:
        if path in self.selected:
            return Text(" ✔", style=f"bold {_gradient[2]}")
        return Text(" ○", style="#5a4d75")

    def active_table(self) -> DataTable | None:
        tab = self.query_one(TabbedContent).active
        return self.query_one(f"#{tab}-table", DataTable) if tab in LIST_TABS else None

    def set_selected(self, table: DataTable, path: str, value: bool) -> None:
        if path not in self.targets or path in self.blocked:
            return
        (self.selected.add if value else self.selected.discard)(path)
        table.update_cell(path, "sel", self.check(path))

    def action_toggle(self) -> None:
        table = self.active_table()
        if not table or table.row_count == 0:
            return
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        if key in self.blocked:
            self.notify(self.blocked[key], severity="warning")
        elif key in self.targets:
            self.set_selected(table, key, key not in self.selected)
            self.update_selection()
        else:
            self.notify("This is the copy Clenova keeps.", severity="warning")
        if table.cursor_row < table.row_count - 1:
            table.move_cursor(row=table.cursor_row + 1)

    def action_toggle_all(self) -> None:
        table = self.active_table()
        if not table:
            return
        keys = [rk.value for rk in table.rows if rk.value in self.targets and rk.value not in self.blocked]
        turn_on = not all(k in self.selected for k in keys)
        for k in keys:
            self.set_selected(table, k, turn_on)
        self.update_selection()

    def update_selection(self) -> None:
        size = sum(self.targets[p].size for p in self.selected if p in self.targets)
        in_vault = sum(i["size"] for i in self.vault.vault_items())
        c0, _, c2 = _gradient
        txt = f" ✔ [b {c2}]{len(self.selected)}[/] selected · [b {c2}]{human(size)}[/]"
        if in_vault:
            txt += f"     [#6f6488]│[/]     🔒 vault [b {c0}]{human(in_vault)}[/] [{MUTED}](e = delete for good)[/]"
        self.query_one("#selection", Static).update(txt)

    # ---------- actions ----------
    def action_clean(self) -> None:
        chosen = [self.targets[p] for p in self.selected if p in self.targets and p not in self.blocked]
        if not chosen:
            self.notify("Nothing selected. Use Space on Junk, Installers, Duplicates or System.", severity="warning")
            return
        plan = [(t, *m) for t, m in zip(chosen, self.vault.methods(chosen))]
        to_bin = [t for t, m, _ in plan if m == "recycle"]
        to_vault = [(t, why) for t, m, why in plan if m == "vault"]

        sizes: Counter = Counter()
        counts: Counter = Counter(self.source.get(t.path, "Other") for t in chosen)
        for t in chosen:
            sizes[self.source.get(t.path, "Other")] += t.size
        breakdown = "  ·  ".join(f"[b]{tab}[/] {n} ({human(sizes[tab])})" for tab, n in counts.most_common())
        body = (f"{len(chosen)} item(s) · [b]{human(sum(t.size for t in chosen))}[/]\n"
                f"[{MUTED}]from[/] {breakdown}\n\n")
        if to_bin:
            body += f"♻  [b]{len(to_bin)}[/] → Recycle Bin ({human(sum(t.size for t in to_bin))})\n"
        if to_vault:
            reasons = sorted({short_reason(why) for _, why in to_vault})
            body += (f"🔒 [b]{len(to_vault)}[/] → Clenova vault ({human(sum(t.size for t, _ in to_vault))})\n"
                     f"   [{MUTED}]{'; '.join(reasons[:2])}[/]\n")
        body += (f"\nPress [b]u[/] anytime to put everything back.\n"
                 f"[{MUTED}]Each item is re-checked first - anything changed since the scan is skipped.[/]")

        def done(ok: bool | None) -> None:
            if ok:
                self.run_clean(chosen)
        self.push_screen(Confirm("Clean these items?", body), done)

    @work(thread=True, exclusive=True, group="clean")
    def run_clean(self, chosen: list[Target]) -> None:
        self.call_from_thread(self.show_progress, (0, len(chosen)))
        op = self.vault.move(chosen, label=f"clean {self.root}", on_item=lambda n, total, t: self.call_from_thread(
            self.show_progress, (n, total)))
        self.call_from_thread(self.clean_finished, op)

    def clean_finished(self, op) -> None:
        self.query_one("#progress", ProgressBar).add_class("done")
        parts = []
        if op.count("recycle"):
            parts.append(f"♻ {op.count('recycle')} to Recycle Bin")
        if op.count("vault"):
            parts.append(f"🔒 {op.count('vault')} to vault")
        msg = f"{human(op.bytes_moved)} cleaned · " + " · ".join(parts) if op.items else "Nothing was cleaned."
        if op.blocked:
            msg += f"\n{len(op.blocked)} skipped: " + "; ".join(f"{os.path.basename(p)} ({w})" for p, w in op.blocked[:3])
        if op.failed:
            msg += f"\n{len(op.failed)} failed (file in use?)"
        self.notify(msg, title="Cleaned", severity="warning" if op.blocked or op.failed else "information")
        self.after_change()

    def action_undo(self) -> None:
        try:
            op = self.vault.undo()
        except LookupError as e:
            self.notify(str(e), severity="warning")
            return
        msg = f"Restored {len(op.items)} item(s)."
        if op.failed:
            msg += f"\n{len(op.failed)} not restored: {op.failed[0][1]}"
        self.notify(msg, title="Undo", severity="warning" if op.failed else "information")
        self.after_change()

    def action_empty(self) -> None:
        items = self.vault.vault_items()
        if not items:
            self.notify("Vault is empty. Recycle Bin items are emptied from Windows as usual.")
            return
        size = sum(i["size"] for i in items)

        def done(ok: bool | None) -> None:
            if not ok:
                return
            op = self.vault.empty()
            msg = f"Deleted {len(op.items)} item(s), freed {human(op.bytes_moved)}."
            if op.failed:
                msg += f" {len(op.failed)} failed."
            self.notify(msg, title="Vault emptied")
            self.after_change(rescan=False)

        self.push_screen(Confirm(
            "Delete vault items for good?",
            f"{len(items)} item(s) · [b]{human(size)}[/]\n\n"
            "These skipped the Recycle Bin (too big, too many files, or no Recycle Bin\n"
            "on that drive). Emptying [b]permanently deletes[/] them and frees the space.\n"
            "Clenova undo will no longer work for them.", danger=True), done)

    def action_rescan(self) -> None:
        self.run_scan()

    def apply_theme(self, name: str) -> None:
        global _gradient
        _gradient = GRADIENTS[name]
        self.theme = name

    def action_next_theme(self) -> None:
        names = list(THEMES)
        nxt = names[(names.index(self.theme) + 1) % len(names)] if self.theme in names else names[0]
        self.apply_theme(nxt)
        if self.result:  # redraw coloured cells with the new gradient
            self.fill_tree()
            self.fill_junk()
            self.fill_installers()
            self.fill_system()
            self.refill_dupes()
            self.update_selection()
        self.notify(f"Theme: {nxt.removeprefix('clenova-')}", timeout=1.5)

    def after_change(self, rescan: bool = True) -> None:
        self.fill_history()
        self.update_selection()
        if rescan:
            self.run_scan()


def run(root: str, exclude: list[str] | None = None, min_dupe_size: int = 1024, system: bool = True) -> None:
    ClenovaApp(root, exclude, min_dupe_size, system).run()
