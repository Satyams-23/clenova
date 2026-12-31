"""Clenova CLI. Thin layer: parse args, call core, print. No cleaning logic lives here."""
from __future__ import annotations

import os
import time
from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from clenova import __version__
from clenova.core import (
    Target, Vault, find_duplicates, find_installers, find_junk, find_system_junk,
    human, no_dupe_zones, parse_size, scan,
)

app = typer.Typer(
    help="Clenova - find what fills your disk, clean it safely, undo anytime.",
    no_args_is_help=True, add_completion=False,
)
con = Console()


# ---------- helpers ----------
def _scan(path: str, exclude: list[str]):
    with con.status("[cyan]Scanning...") as status:
        def progress(files: int, size: int):
            status.update(f"[cyan]Scanning... {files:,} files · {human(size)}")
        t0 = time.perf_counter()
        result = scan(path, exclude=exclude, on_progress=progress)
    con.print(f"[dim]Scanned {len(result.files):,} files, {len(result.dir_sizes):,} folders "
              f"({human(result.total_size)}) in {time.perf_counter() - t0:.1f}s[/]")
    if result.errors:
        con.print(f"[yellow]Could not read {len(result.errors)} location(s) (no permission or path too long).[/]")
    if result.skipped_links:
        con.print(f"[dim]Skipped {result.skipped_links} shortcut link(s)/junction(s) - not followed.[/]")
    if result.cloud_files:
        con.print(f"[dim]Not counted: {result.cloud_files:,} OneDrive online-only file(s) "
                  f"({human(result.cloud_bytes)}) - they use no disk space.[/]")
    return result


def _rel(path: str, root: str) -> str:
    try:
        r = os.path.relpath(path, root)
        return path if r.startswith("..") else r
    except ValueError:
        return path


def _bar(part: int, whole: int, width: int = 20) -> str:
    n = round(width * part / whole) if whole else 0
    return "[magenta]" + "█" * n + "[/][dim]" + "░" * (width - n) + "[/]"


def _dupes(result, min_size: int):
    with con.status("[cyan]Comparing files...") as status:
        def progress(stage: str, done: int, total: int):
            label = "partial hash" if stage == "partial" else "full SHA-256"
            status.update(f"[cyan]Checking {label}... {done}/{total}")
        return find_duplicates(result.files, min_size=min_size, on_progress=progress,
                               skip=no_dupe_zones(find_junk(result)))


def _ask_skip(count: int) -> set[int]:
    raw = typer.prompt("Numbers to SKIP (e.g. 2,5-7) or Enter for none", default="", show_default=False)
    skip: set[int] = set()
    for part in filter(None, (p.strip() for p in raw.split(","))):
        a, _, b = part.partition("-")
        try:
            lo, hi = int(a), int(b or a)
        except ValueError:
            continue
        skip.update(i for i in range(lo, hi + 1) if 1 <= i <= count)
    return skip


ExcludeOpt = typer.Option(None, "--exclude", "-x", help="Folder name or full path to skip (repeatable).")


# ---------- commands ----------
@app.command("scan")
def scan_cmd(
    path: str = typer.Argument(".", help="Folder to scan."),
    top: int = typer.Option(15, "--top", "-n", help="How many items to show."),
    exclude: Optional[list[str]] = ExcludeOpt,
):
    """Show what takes the most space."""
    r = _scan(path, exclude or [])
    t = Table(title=f"Biggest items in {os.path.basename(r.root) or r.root}", title_justify="left")
    t.add_column("Size", justify="right", style="bold")
    t.add_column("", no_wrap=True)
    t.add_column("Name")
    for p, size, is_dir in r.top_level()[:top]:
        t.add_row(human(size), _bar(size, r.total_size), ("📁 " if is_dir else "   ") + os.path.basename(p))
    con.print(t)

    f = Table(title="Biggest files anywhere inside", title_justify="left")
    f.add_column("Size", justify="right", style="bold")
    f.add_column("File")
    for fi in r.biggest_files(top):
        f.add_row(human(fi.size), _rel(fi.path, r.root))
    con.print(f)


@app.command()
def dupes(
    path: str = typer.Argument(".", help="Folder to search."),
    min_size: str = typer.Option("1KB", "--min-size", "-m", help="Ignore files smaller than this."),
    top: int = typer.Option(20, "--top", "-n", help="How many groups to show."),
    exclude: Optional[list[str]] = ExcludeOpt,
):
    """Find identical files (size -> partial hash -> SHA-256)."""
    r = _scan(path, exclude or [])
    groups, st = _dupes(r, parse_size(min_size))

    con.print(Panel.fit(
        f"[bold]{st.files_in:,}[/] files\n"
        f"  → [bold]{st.same_size:,}[/] share a size with another file\n"
        f"  → [bold]{st.same_partial:,}[/] also share start+end bytes\n"
        f"  → [bold green]{st.confirmed:,}[/] are truly identical (SHA-256)\n"
        f"[dim]Fully read only {human(st.bytes_fully_hashed)} of {human(r.total_size)}[/]",
        title="The duplicate funnel"))

    if not groups:
        con.print("[green]No duplicates found.[/]")
        return
    wasted = sum(g.wasted for g in groups)
    con.print(f"[bold]{len(groups)} group(s), {human(wasted)} wasted[/]\n")
    for i, g in enumerate(groups[:top], 1):
        keep = g.keeper()
        con.print(f"[bold]{i}.[/] {human(g.size)} × {len(g.files)}  [dim]({human(g.wasted)} wasted)[/]")
        for fi in g.files:
            mark = "[green]keep[/]  " if fi is keep else "[red]extra[/] "
            con.print(f"     {mark}{_rel(fi.path, r.root)}")


@app.command()
def junk(
    path: str = typer.Argument(".", help="Folder to search."),
    exclude: Optional[list[str]] = ExcludeOpt,
):
    """Find rebuildable junk: node_modules, caches, build output, temp files."""
    r = _scan(path, exclude or [])
    items = find_junk(r)
    if not items:
        con.print("[green]No junk found.[/]")
        return
    t = Table(title="Junk found", title_justify="left")
    t.add_column("Size", justify="right", style="bold")
    t.add_column("Kind")
    t.add_column("Path")
    t.add_column("Why it's safe", style="dim")
    t.add_column("Default")
    for j in items:
        t.add_row(human(j.size), j.rule.category, _rel(j.path, r.root), j.why,
                  "[green]selected[/]" if j.selected else "[yellow]ask[/]")
    con.print(t)
    sel = sum(j.size for j in items if j.selected)
    con.print(f"Total {human(sum(j.size for j in items))} · selected by default {human(sel)}")
    con.print("[dim]Run [bold]clenova clean PATH --junk[/] to clean it.[/]")


@app.command()
def installers(
    path: str = typer.Argument(".", help="Folder to search (try your Downloads)."),
    exclude: Optional[list[str]] = ExcludeOpt,
):
    """Find installers, disk images and archives you already used."""
    r = _scan(path, exclude or [])
    items = find_installers(r)
    if not items:
        con.print("[green]No installers or leftover archives found.[/]")
        return
    t = Table(title="Installers & archives", title_justify="left")
    t.add_column("Size", justify="right", style="bold")
    t.add_column("Kind")
    t.add_column("Path")
    t.add_column("Details", style="dim")
    t.add_column("Default")
    for i in items:
        t.add_row(human(i.size), i.kind, _rel(i.path, r.root), i.why,
                  "[green]selected[/]" if i.selected else "[yellow]ask[/]")
    con.print(t)
    con.print(f"Total {human(sum(i.size for i in items))} · "
              f"selected by default {human(sum(i.size for i in items if i.selected))}")
    con.print("[dim]Run [bold]clenova clean PATH --installers[/] to clean the selected ones.[/]")


@app.command()
def system(windows: bool = typer.Option(True, "--windows/--no-windows",
                                        help="Also show space Windows manages (Recycle Bin, updates, hiberfil...).")):
    """Find Windows temp files and app caches (browsers, VS Code, npm, pip, Electron apps...)."""
    with con.status("[cyan]Checking temp & cache folders..."):
        items = find_system_junk()
    if not items:
        con.print("[green]No temp files or caches found (or not on Windows).[/]")
    else:
        t = Table(title="Temp files & app caches - Clenova can clean these", title_justify="left")
        t.add_column("Size", justify="right", style="bold")
        t.add_column("What")
        t.add_column("Path")
        t.add_column("Note")
        for i in items:
            note = f"[yellow]⚠ {i.blocked_by}[/]" if i.blocked_by else f"[dim]{i.why}[/]"
            if not i.selected and not i.blocked_by:
                note += " [dim](not ticked by default)[/]"
            t.add_row(human(i.size), i.group, i.path, note)
        con.print(t)
        con.print(f"Total {human(sum(i.size for i in items))} · "
                  f"selected by default {human(sum(i.size for i in items if i.selected))}")
        con.print("[dim]Run [bold]clenova clean PATH --system[/] to clean the selected ones.[/]")
    if windows:
        _print_insights()


def _print_insights():
    from clenova.core.winspace import TOOLS, find_insights
    with con.status("[cyan]Measuring space Windows manages..."):
        ins = find_insights()
    if not ins:
        return
    t = Table(title="Space Windows manages - here's how to free it",
              title_justify="left", show_lines=True)
    t.add_column("Size", justify="right", style="bold", max_width=16)
    t.add_column("What", ratio=1)
    t.add_column("How to free it", ratio=1)
    for i in ins:
        size = human(i.size) if i.size is not None else "?"
        if i.size_note:
            size += f"\n[dim]{i.size_note}[/]"
        how = i.how
        if i.tool:
            how += f"\n[cyan]→ {TOOLS[i.tool][0]}: run [bold]start {TOOLS[i.tool][1]}[/][/]"
        if i.action == "empty_bin":
            how += "\n[cyan]→ clenova bin --empty[/]"
        t.add_row(size, f"[bold]{i.name}[/]\n[dim]{i.what}[/]", how)
    con.print(t)


@app.command()
def sysclean(
    tasks: Optional[list[str]] = typer.Argument(None, help="Task ids (default: the ones marked 'selected')."),
    go: bool = typer.Option(False, "--go", help="Clean (asks first, then Windows asks for permission)."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip Clenova's own question (Windows still asks)."),
):
    """System cleanup: update files, Windows temp, crash dumps... Needs admin. PERMANENT, no undo."""
    from clenova.core import admin
    if os.name != "nt":
        con.print("[yellow]Windows only.[/]")
        raise typer.Exit(1)
    unknown = [t for t in tasks or [] if t not in admin.BY_ID]
    if unknown:
        con.print(f"[red]Unknown task: {', '.join(unknown)}[/]  Known: {', '.join(admin.BY_ID)}")
        raise typer.Exit(2)
    with con.status("[cyan]Measuring..."):
        items = admin.list_tasks()
    ids = admin.valid_ids(tasks) if tasks else [i["id"] for i in items if i["selected"]]
    t = Table(title="System cleanup - permanent, no undo", title_justify="left", show_lines=True)
    t.add_column("Size", justify="right", style="bold", max_width=16)
    t.add_column("Task id", no_wrap=True)
    t.add_column("What", ratio=1)
    t.add_column("Afterwards", ratio=1)
    t.add_column("")
    for i in items:
        size = (human(i["size"]) if i["size"] is not None else "?") + (f"\n[dim]{i['note']}[/]" if i["note"] else "")
        t.add_row(size, i["id"], f"[bold]{i['name']}[/]\n[dim]{i['what']}[/]", i["effect"],
                  "[green]selected[/]" if i["id"] in ids else "[dim]-[/]")
    con.print(t)
    if not ids:
        con.print("[green]Nothing to clean.[/]")
        return
    if not go:
        con.print(f"[dim]Nothing deleted. To clean the selected ones: [bold]clenova sysclean {' '.join(tasks or [])}"
                  f"{' ' if tasks else ''}--go[/][/]")
        return
    names = ", ".join(admin.BY_ID[i].name for i in ids)
    if not yes and not typer.confirm(f"Permanently delete: {names}? This cannot be undone."):
        con.print("Cancelled.")
        return
    with con.status("[cyan]Waiting for the Windows permission prompt...") as status:
        r = admin.clean(ids, on_progress=lambda m: status.update(
            f"[cyan]{m['done'] + 1}/{m['total']} {m['name']}..."))
    if r["error"]:
        con.print(f"[yellow]{r['error']}[/]")
        raise typer.Exit(1)
    for x in r["results"]:
        if x["ok"]:
            extra = f" [dim]({x['skipped']} in use, skipped)[/]" if x["skipped"] else ""
            con.print(f"[green]✔[/] {x['name']}: {human(x['freed'])}{extra}")
        else:
            con.print(f"[yellow]✖[/] {x['name']}: {x['error']}")
    con.print(f"[bold]Freed {human(r['freed'])}[/]")
    Vault().log_system(r["results"])
    if not r["ok"]:
        raise typer.Exit(1)


WHERE = {"recycle": "bin", "admin": "permanent"}


@app.command("bin")
def bin_cmd(empty_it: bool = typer.Option(False, "--empty", help="Empty the Windows Recycle Bin (asks first)."),
            yes: bool = typer.Option(False, "--yes", "-y")):
    """Show how much the Windows Recycle Bin holds; --empty frees it (permanent)."""
    from clenova.core import recyclebin
    s = recyclebin.summary()
    if not s["count"]:
        con.print("[green]Recycle Bin is empty.[/]")
        return
    for drive, d in s["drives"].items():
        con.print(f"  {drive}  {d['count']:,} item(s)  [bold]{human(d['size'])}[/]")
    con.print(f"Recycle Bin: [bold]{s['count']:,}[/] item(s), [bold]{human(s['size'])}[/]")
    if not empty_it:
        con.print("[dim]Run [bold]clenova bin --empty[/] to free it (permanent).[/]")
        return
    if not yes and not typer.confirm(
            f"Empty the WHOLE Recycle Bin ({human(s['size'])}) - also things you deleted yourself? "
            "This cannot be undone."):
        con.print("Cancelled.")
        return
    ok = recyclebin.empty()
    after = recyclebin.summary()
    con.print(f"[green]Freed {human(max(0, s['size'] - after['size']))}.[/]" if ok
              else "[red]Windows could not empty the Recycle Bin.[/]")


@app.command()
def clean(
    path: str = typer.Argument(".", help="Folder to clean."),
    do_junk: bool = typer.Option(False, "--junk", help="Include junk selected by default."),
    all_junk: bool = typer.Option(False, "--all-junk", help="Include 'ask' junk too (build, dist, venv, temp)."),
    do_installers: bool = typer.Option(False, "--installers", help="Include installers selected by default (old ones)."),
    do_system: bool = typer.Option(False, "--system", help="Include temp files & app caches selected by default."),
    do_dupes: bool = typer.Option(False, "--dupes", help="Include extra copies of duplicates (keeps one)."),
    min_size: str = typer.Option("1KB", "--min-size", "-m", help="Duplicate size floor."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Only show what would happen."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Don't ask (no skip prompt)."),
    exclude: Optional[list[str]] = ExcludeOpt,
):
    """Clean to the Recycle Bin (undo anytime). Huge or many-file items use the fast vault."""
    if not (do_junk or all_junk or do_installers or do_system or do_dupes):
        con.print("[yellow]Choose what to clean: --junk, --all-junk, --installers, --system and/or --dupes[/]")
        raise typer.Exit(2)

    r = _scan(path, exclude or [])
    targets: list[Target] = []
    if do_junk or all_junk:
        for j in find_junk(r):
            if j.selected or all_junk:
                targets.append(Target(j.path, j.size, j.mtime, j.is_dir, j.rule.category, j.files))
    if do_installers:
        for i in find_installers(r):
            if i.selected:
                targets.append(Target(i.path, i.size, i.mtime, False, i.kind))
    if do_system:
        with con.status("[cyan]Checking temp & cache folders..."):
            for i in find_system_junk():
                if i.selected:
                    targets.append(Target(i.path, i.size, i.mtime, i.is_dir, i.group, i.files, i.apps))
    if do_dupes:
        taken = [t.path for t in targets]
        groups, _ = _dupes(r, parse_size(min_size))
        for g in groups:
            for fi in g.extras():
                if not any(fi.path == p or fi.path.startswith(p + os.sep) for p in taken):
                    targets.append(Target(fi.path, fi.size, fi.mtime, False,
                                          f"copy of {os.path.basename(g.keeper().path)}",
                                          copies=tuple(x for x in g.files if x is not fi)))

    if not targets:
        con.print("[green]Nothing to clean.[/]")
        return

    v = Vault()
    t = Table(title="Will clean", title_justify="left")
    t.add_column("#", justify="right", style="dim")
    t.add_column("Size", justify="right", style="bold")
    t.add_column("Reason")
    t.add_column("Goes to")
    t.add_column("Path")
    for i, (tg, (method, why)) in enumerate(zip(targets, v.methods(targets)), 1):
        where = "[cyan]♻ Recycle Bin[/]" if method == "recycle" else f"[magenta]🔒 vault[/] [dim]({why})[/]"
        t.add_row(str(i), human(tg.size), tg.reason, where, _rel(tg.path, r.root))
    con.print(t)

    if dry_run:
        con.print(f"[dim]Dry run: {len(targets)} item(s), {human(sum(x.size for x in targets))}. Nothing moved.[/]")
        return
    if not yes:
        skip = _ask_skip(len(targets))
        targets = [tg for i, tg in enumerate(targets, 1) if i not in skip]
        if not targets:
            con.print("Nothing selected.")
            return
        if not typer.confirm(f"Clean {len(targets)} item(s), {human(sum(x.size for x in targets))}?"):
            con.print("Cancelled. Nothing moved.")
            return

    with con.status("[cyan]Cleaning...") as status:
        op = v.move(targets, label=f"clean {r.root}",
                    on_item=lambda n, total, tg: status.update(f"[cyan]Cleaning {n + 1}/{total}..."))
    con.print(f"[green]Cleaned {len(op.items)} item(s), {human(op.bytes_moved)}: "
              f"{op.count('recycle')} to Recycle Bin, {op.count('vault')} to vault.[/]")
    for p, why in op.blocked:
        con.print(f"[yellow]  skipped[/] {_rel(p, r.root)} - {why}")
    for p, why in op.failed:
        con.print(f"[red]  failed[/]  {_rel(p, r.root)} - {why}")
    if op.items:
        tip = "Undo: [bold]clenova undo[/]"
        if op.count("vault"):
            tip += "   ·   Delete vault items for good: [bold]clenova empty[/]"
        con.print(f"[dim]{tip}[/]")


@app.command()
def undo(op_id: Optional[str] = typer.Argument(None, help="Operation id (default: the last one).")):
    """Put the last cleaned items back (from the Recycle Bin or the vault)."""
    try:
        op = Vault().undo(op_id)
    except LookupError as e:
        con.print(f"[yellow]{e}[/]")
        raise typer.Exit(1)
    con.print(f"[green]Restored {len(op.items)} item(s) from {op.id}.[/]")
    for p, why in op.failed:
        con.print(f"[red]  not restored[/] {p} - {why}")


ITEM_STATES = {"in_bin": "[yellow]in Recycle Bin[/]", "in_vault": "[cyan]in vault[/]",
               "restored": "[green]restored[/]", "deleted": "[red]deleted for good[/]",
               "gone": "[dim]gone (removed outside Clenova)[/]",
               "partial": "[red]partly deleted - purge again[/]"}


@app.command()
def history(items: bool = typer.Option(False, "--items", "-i", help="Show every item with its key and status.")):
    """List past cleans. Status is checked on disk right now."""
    v = Vault()
    v.refresh()
    ops = v.history()
    if not ops:
        con.print("No history yet.")
        return
    if items:
        for o in ops:
            con.print(f"\n[bold]{o.id}[/]  {time.strftime('%Y-%m-%d %H:%M', time.localtime(o.time))}  "
                      f"[dim]{o.label}[/]")
            t = Table(show_header=True, box=None, pad_edge=False)
            for c in ("Key", "Size", "Where", "Status", "Path"):
                t.add_column(c)
            for n, i in enumerate(o.items):
                t.add_row(f"{o.id[:15]}:{n}", human(i["size"]), WHERE.get(i.get("method"), "vault"),
                          ITEM_STATES.get(i.get("state", ""), i.get("state", "")), i["original"])
            con.print(t)
        con.print("\n[dim]Restore: [bold]clenova restore KEY...[/]   Delete for good: [bold]clenova purge KEY...[/]"
                  "   (KEY = id:number, or just an id for all its items)[/]")
        return
    t = Table(title="Clenova history", title_justify="left")
    for c in ("Id", "When", "What", "Items", "Size", "Where", "State"):
        t.add_column(c)
    colors = {"cleaned": "yellow", "undone": "green", "finished": "dim"}
    for o in ops:
        where = ", ".join(x for x in (f"{o.count('recycle')} bin" if o.count("recycle") else "",
                                      f"{o.count('vault')} vault" if o.count("vault") else "",
                                      "permanent" if o.count("admin") else "") if x)
        t.add_row(o.id, time.strftime("%Y-%m-%d %H:%M", time.localtime(o.time)), o.label,
                  str(len(o.items)), human(o.bytes_moved), where, f"[{colors.get(o.state, '')}]{o.state}[/]")
    con.print(t)
    con.print("[dim]Per item: [bold]clenova history -i[/][/]")


def _resolve_keys(v: Vault, keys: list[str]) -> list[tuple[str, int]]:
    """'20261112-0243:3' -> one item; '20261112-0243' -> every live item of that clean."""
    out = []
    ops = v.history()
    for k in keys:
        prefix, _, idx = k.partition(":")
        matches = [o for o in ops if o.id.startswith(prefix)]
        if len(matches) != 1:
            con.print(f"[yellow]'{prefix}' matches {len(matches)} cleans - use a longer id.[/]")
            raise typer.Exit(2)
        o = matches[0]
        if idx:
            out.append((o.id, int(idx)))
        else:
            out += [(o.id, n) for n, i in enumerate(o.items) if i.get("state") in ("in_bin", "in_vault", "partial")]
    return out


@app.command()
def restore(keys: list[str] = typer.Argument(..., help="Item keys from `clenova history -i`.")):
    """Put chosen items back (from the Recycle Bin or the vault)."""
    v = Vault()
    op = v.restore(_resolve_keys(v, keys))
    con.print(f"[green]Restored {len(op.items)} item(s), {human(op.bytes_moved)}.[/]")
    for p, why in op.failed:
        con.print(f"[red]  not restored[/] {p} - {why}")


@app.command()
def purge(keys: list[str] = typer.Argument(..., help="Item keys from `clenova history -i`."),
          yes: bool = typer.Option(False, "--yes", "-y")):
    """PERMANENTLY delete chosen items from the Recycle Bin / vault (frees the space now)."""
    v = Vault()
    chosen = _resolve_keys(v, keys)
    if not chosen:
        con.print("Nothing to delete.")
        return
    if not yes and not typer.confirm(f"Permanently delete {len(chosen)} item(s)? This cannot be undone."):
        con.print("Cancelled.")
        return
    op = v.purge(chosen)
    con.print(f"[green]Deleted {len(op.items)} item(s) for good, freed {human(op.bytes_moved)}.[/]")
    for p, why in op.failed:
        con.print(f"[red]  failed[/] {p} - {why}")


@app.command()
def empty(yes: bool = typer.Option(False, "--yes", "-y")):
    """PERMANENTLY delete what is in the vault (frees the space; undo stops working for them)."""
    v = Vault()
    items = v.vault_items()
    if not items:
        con.print("Vault is empty. (Recycle Bin items are emptied from Windows as usual.)")
        return
    total = sum(i["size"] for i in items)
    if not yes and not typer.confirm(
            f"Permanently delete {len(items)} vault item(s), {human(total)}? This cannot be undone."):
        con.print("Cancelled.")
        return
    op = v.empty()
    con.print(f"[green]Deleted {len(op.items)} item(s), freed {human(op.bytes_moved)}.[/]")
    for p, why in op.failed:
        con.print(f"[red]  failed[/] {p} - {why}")


@app.command()
def ui(
    path: str = typer.Argument(".", help="Folder to open."),
    min_size: str = typer.Option("1KB", "--min-size", "-m", help="Duplicate size floor."),
    no_system: bool = typer.Option(False, "--no-system", help="Skip the temp & cache check."),
    exclude: Optional[list[str]] = ExcludeOpt,
):
    """Open the full-screen terminal app."""
    from clenova.tui import run  # imported lazily so plain commands stay fast
    if not os.path.isdir(path):
        con.print(f"[red]Not a folder: {path}[/]")
        raise typer.Exit(2)
    run(path, exclude or [], parse_size(min_size), system=not no_system)


@app.command()
def version():
    """Show the version."""
    con.print(f"Clenova {__version__}")


if __name__ == "__main__":
    app()
