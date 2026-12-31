// Demo backend for browser preview: same methods + same events as clenova/desktop/api.py.
const MB = 1024 * 1024, GB = 1024 * MB;
const ROOT = "C:\\Users\\you\\Projects";
const p = (rel) => `${ROOT}\\${rel}`;

const item = (rel, size, kind, why, selected, isDir = true) =>
  ({ path: p(rel), rel, size, isDir, kind, why, selected, blocked: null });

const JUNK = [
  item("website\\node_modules", 1.8 * GB, "dependencies", "reinstall with npm install", true),
  item("shop-app\\node_modules", 940 * MB, "dependencies", "reinstall with npm install", true),
  item("website\\.next", 412 * MB, "build output", "next build recreates it", true),
  item("ml-notes\\.venv", 680 * MB, "environment", "recreate with python -m venv", false),
  item("ml-notes\\__pycache__", 12 * MB, "cache", "Python recreates it automatically", true),
  item("game\\build", 230 * MB, "build output", "rebuild to recreate", false),
  item("Thumbs.db", 48 * 1024, "system junk", "Windows thumbnail cache", true, false),
  ...Array.from({ length: 240 }, (_, n) => item(`apps\\app-${n + 1}\\node_modules`, (900 - n) * MB / 60, "dependencies", "reinstall with npm install", false)),
  ...Array.from({ length: 36 }, (_, n) => item(`scripts\\tool-${n + 1}\\__pycache__`, 10 + n * 2900, "cache", "Python recreates it automatically", n % 2 === 0)),
];
const INSTALLERS = [
  item("Downloads\\NodeSetup-20.11.msi", 31 * MB, "installer", "installer package · 210 days old", true, false),
  item("Downloads\\VSCodeUserSetup-x64.exe", 96 * MB, "installer", "setup file · 160 days old", true, false),
  item("Downloads\\ubuntu-24.04.iso", 5.7 * GB, "disk image", "disk image · 300 days old", false, false),
  item("Downloads\\photos-2024.zip", 1.2 * GB, "archive", "already extracted next to it · 90 days old", false, false),
];
const L = "%LOCALAPPDATA%";
const sys = (path, size, kind, why, selected, blocked = null) =>
  ({ path, rel: path, size, isDir: true, kind, why, selected: selected && !blocked, blocked });
const SYSTEM = [
  sys(`${L}\\npm-cache\\_cacache`, 4.1 * GB, "npm cache", "npm re-downloads packages", true),
  sys(`${L}\\Google\\Chrome\\User Data\\Default\\Cache`, 820 * MB, "Chrome cache", "Chrome re-downloads as needed", false, "chrome.exe is running - close it first"),
  sys(`${L}\\pip\\Cache`, 628 * MB, "pip cache", "pip re-downloads packages", true),
  sys(`%APPDATA%\\Code\\CachedExtensionVSIXs`, 196 * MB, "VS Code cache", "VS Code rebuilds it", true),
  sys(`${L}\\Temp\\old_setup_files`, 340 * MB, "Windows temp files", "left behind by installers and apps", true),
  sys(`~\\.gradle\\caches`, 4.9 * GB, "Gradle cache", "next build re-downloads (slow)", false),
  sys(`%APPDATA%\\Postman\\Cache`, 214 * MB, "Postman cache", "Postman re-downloads as needed", false),
  sys(`%APPDATA%\\Notion\\Code Cache`, 96 * MB, "Notion cache", "Notion re-downloads as needed", false, "the app is open - close it first"),
];
const TOOLS = { storage: "Open Storage settings", protection: "Open System Protection", performance: "Open Performance options" };
const insight = (key, name, size, what, how, extra = {}) =>
  ({ key, name, size, what, how, paths: [], size_note: "", tool: null, command: null, action: null, count: 0, ...extra });
const WINSPACE = () => [
  insight("recycle_bin", "Recycle Bin", 1.6 * GB, "8 item(s) you (or Clenova) deleted. They still use disk space.",
    "Empty it to free the space. This is permanent - check nothing in it is needed first.", { action: "empty_bin", count: 8, paths: ["C:\\"] }),
  insight("windows_update", "Windows Update & system temp", 2.9 * GB,
    "Downloaded updates that are already installed, Windows' own temp folder, and update-sharing cache.",
    "Settings → System → Storage → Temporary files → tick 'Windows Update Cleanup', 'Delivery Optimization Files' and 'Temporary files' → Remove files.",
    { tool: "storage", size_note: "at least - some parts need admin to read", paths: ["C:\\Windows\\SoftwareDistribution\\Download"] }),
  insight("hiberfil", "Hibernation file (hiberfil.sys)", 6.3 * GB, "Holds your RAM's contents when the PC hibernates. Fast Startup uses it too.",
    "If you never use Hibernate: open Terminal as administrator and run `powercfg /h off`. Undo with `powercfg /h on`.",
    { command: "powercfg /h off", paths: ["C:\\hiberfil.sys"] }),
  insight("pagefile", "Page file (pagefile.sys)", 13.2 * GB, "Extra memory on disk that Windows uses when RAM is full.",
    "Best left alone - too small a page file makes apps crash.", { tool: "performance", paths: ["C:\\pagefile.sys"] }),
  insight("wsl_disks", "WSL / Docker virtual disks", 18.4 * GB, "Each file is a whole Linux disk (your WSL files, Docker images and containers).",
    "Never delete them. Free space INSIDE first (`docker system prune`), then `wsl --shutdown` and compact the disk.",
    { command: "docker system prune", count: 2, paths: ["C:\\Users\\you\\AppData\\Local\\Docker\\wsl\\disk\\docker_data.vhdx"] }),
  insight("restore_points", "System Restore points", null, "Snapshots Windows takes before updates and installs.",
    "System Protection → choose the drive → Configure: lower 'Max Usage', or Delete old points.",
    { tool: "protection", size_note: "needs admin to measure" }),
];
const adminTask = (id, name, size, what, effect, selected, note = "") => ({ id, name, size, what, effect, selected, note });
const ADMIN = () => [
  adminTask("update_cache", "Windows Update downloads", 2.6 * GB, "Update files Windows already downloaded.", "An update that is still waiting gets downloaded again.", true),
  adminTask("system_temp", "Windows temp folder", 310 * MB, "Temp files of Windows and installers, older than 24 hours.", "Nothing - files in use are skipped.", true, "at least - some parts need admin to read"),
  adminTask("delivery", "Update sharing cache", null, "Update pieces kept to share with other PCs (Delivery Optimization).", "Nothing - Windows deletes them with its own command.", true, "size is known after cleaning"),
  adminTask("error_reports", "System error reports", 0, "Windows error reports for the whole PC.", "Old crash reports are gone.", false),
  adminTask("crash_dumps", "Blue screen dumps", 1.1 * GB, "Memory saved when Windows crashed.", "You can't find out the reason of old blue screens any more.", false),
  adminTask("component_store", "Old Windows components", null, "Older versions of system files, replaced by updates (WinSxS).", "Installed updates can't be uninstalled any more. Can take 5-20 minutes.", false, "size is known after cleaning"),
];
const GROUPS = [
  { id: "a1", size: 1.4 * GB, files: [{ rel: "Videos\\goa-trip.mp4", keep: true }, { rel: "Downloads\\goa-trip (1).mp4" }, { rel: "Backup\\old\\goa-trip.mp4" }] },
  { id: "b2", size: 380 * MB, files: [{ rel: "Pictures\\wedding.zip", keep: true }, { rel: "Desktop\\wedding.zip" }] },
  { id: "c3", size: 4.2 * MB, files: [{ rel: "Pictures\\IMG_2041.jpg", keep: true }, { rel: "WhatsApp\\IMG-20240112.jpg" }] },
];
const TREE = [
  ["Videos", 9.4 * GB], ["website", 2.6 * GB], ["Downloads", 7.4 * GB], ["shop-app", 1.3 * GB],
  ["ml-notes", 900 * MB], ["Pictures", 2.1 * GB], ["Backup", 1.6 * GB], ["game", 600 * MB],
].map(([name, size]) => ({ path: p(name), name, size, isDir: true, hasKids: true }))
  .sort((a, b) => b.size - a.size);
const TOTAL = TREE.reduce((a, x) => a + x.size, 0);

export function createMock(emit) {
  let history = [];
  let removed = new Set();
  let binEmpty = false;
  let stopClean = false;
  const adminClean = new Set();
  const adminTasks = () => ADMIN().map((t) => adminClean.has(t.id) ? { ...t, size: 0, note: "", selected: false } : t);
  const all = () => [...JUNK, ...INSTALLERS, ...SYSTEM];
  let freed = 0;
  const update = () => ({ total: TOTAL, children: [...TREE], disk: { drive: "C:", total: 476 * GB, used: 402 * GB - freed, free: 74 * GB + freed } });
  const later = (ms, fn) => setTimeout(fn, ms);

  return {
    async get_info() {
      return {
        version: "0.2.9 (demo)", recycleBin: true, home: "~\\.clenova",
        places: [{ name: "Home", path: "C:\\Users\\you" }, { name: "Downloads", path: "C:\\Users\\you\\Downloads" },
          { name: "Desktop", path: "C:\\Users\\you\\Desktop" }, { name: "Documents", path: "C:\\Users\\you\\Documents" },
          { name: "Drive C:", path: "C:\\" }, { name: "Drive D:", path: "D:\\" }],
      };
    },
    async pick_folder() { return ROOT; },
    async reveal() { return true; },
    async cancel_scan() {},
    async start_scan(root, opts = {}) {
      emit({ type: "start", root });
      let n = 0;
      const tick = setInterval(() => emit({ type: "status", text: `Scanning… ${(n += 4211).toLocaleString()} files` }), 80);
      later(700, () => {
        clearInterval(tick);
        const live = (arr) => arr.filter((i) => !removed.has(i.path));
        emit({ type: "scan", root, total: TOTAL, files: 48211, folders: 6120, errors: 3, links: 2, took: 1.4,
          cloudFiles: 412, cloudBytes: 6.8 * GB,
          errorsSample: [p("System Volume Information"), p("Backup\\locked"), p("game\\.secrets")],
          disk: { drive: "C:", total: 476 * GB, used: 402 * GB, free: 74 * GB },
          types: [["Videos", 10.8 * GB, 41], ["Archives & installers", 7.1 * GB, 22], ["Code & dev", 3.9 * GB, 41200],
            ["Images", 2.2 * GB, 5300], ["Other", 1.3 * GB, 1500], ["Documents", 0.6 * GB, 148]],
          tree: { path: root, name: "Projects", size: TOTAL, isDir: true, hasKids: true }, children: TREE,
          junk: live(JUNK), installers: live(INSTALLERS) });
        if (opts.system !== false) later(400, () => emit({ type: "system", items: live(SYSTEM) }));
        if (opts.system !== false) later(1500, () => emit({ type: "winspace", items: binEmpty ? WINSPACE().slice(1) : WINSPACE(), tools: TOOLS }));
        if (opts.system !== false) later(1700, () => emit({ type: "admin_tasks", items: adminTasks() }));
        let done = 0;
        const dp = setInterval(() => {
          done = Math.min(done + 37, 220);
          emit({ type: "dupe_progress", stage: done < 150 ? "partial" : "full", done, total: 220 });
        }, 90);
        GROUPS.forEach((g, i) => later(900 + i * 600, () => emit({
          type: "dupe_group", group: { ...g, wasted: g.size * (g.files.length - 1),
            files: g.files.map((f) => ({ ...f, path: p(f.rel), keep: !!f.keep })) } })));
        later(900 + GROUPS.length * 600, () => {
          clearInterval(dp);
          emit({ type: "dupes_done", stats: { filesIn: 48211, sameSize: 1830, samePartial: 214, confirmed: 7, bytesHashed: 3.9 * GB } });
        });
      });
      return { ok: true };
    },
    async children(path) {
      const base = TREE.find((t) => t.path === path);
      if (!base) return [];
      return [["2024", 0.55], ["2023", 0.3], ["clip.mp4", 0.1], ["notes.txt", 0.0001]].map(([name, f]) => ({
        path: `${path}\\${name}`, name, size: base.size * f, isDir: !name.includes("."), hasKids: false }));
    },
    async plan(paths) {
      const items = all().filter((i) => paths.includes(i.path));
      const dupes = paths.filter((x) => x.includes("(1)") || x.includes("Backup") || x.includes("Desktop\\wedding") || x.includes("WhatsApp"));
      const tabs = {};
      const add = (tab, size) => { tabs[tab] = tabs[tab] || { count: 0, size: 0 }; tabs[tab].count++; tabs[tab].size += size; };
      items.forEach((i) => add(JUNK.includes(i) ? "Junk" : INSTALLERS.includes(i) ? "Installers" : "System", i.size));
      dupes.forEach(() => add("Duplicates", 500 * MB));
      const size = Object.values(tabs).reduce((a, t) => a + t.size, 0);
      const vaultItems = items.filter((i) => i.kind === "dependencies" || i.kind === "npm cache");
      const vs = vaultItems.reduce((a, i) => a + i.size, 0);
      return { count: items.length + dupes.length, size, tabs,
        bin: { count: items.length + dupes.length - vaultItems.length, size: size - vs },
        vault: { count: vaultItems.length, size: vs, reasons: vaultItems.length ? ["many files - fast move"] : [] } };
    },
    async clean(paths) {
      const known = new Map([...all()].map((i) => [i.path, i]));
      const items = paths.map((path, n) => {
        const it = known.get(path);
        const size = it ? it.size : 500 * MB;
        const vault = it && (it.kind === "dependencies" || it.kind === "npm cache");
        return { key: null, n, path, name: path.split("\\").pop(), size, isDir: it ? it.isDir : false,
          method: vault ? "vault" : "recycle", state: vault ? "in_vault" : "in_bin" };
      });
      paths.forEach((x) => removed.add(x));
      let i = 0;
      stopClean = false;
      const t = setInterval(() => {
        emit({ type: "clean_progress", done: i++, total: items.length, name: "…" });
        if (stopClean) items.splice(i).forEach((x) => removed.delete(x.path));
        if (i >= items.length) {
          clearInterval(t);
          const id = `demo-${Date.now()}`;
          items.forEach((it) => (it.key = [id, it.n]));
          history.unshift({ id, time: Date.now() / 1000, label: `clean ${ROOT}`, items });
          const size = items.reduce((a, x) => a + x.size, 0);
          emit({ type: "clean_done", paths: items.map((x) => x.path), update: update(), result: { id, count: items.length, size, blocked: [], failed: [],
            bin: items.filter((x) => x.method === "recycle").length, vault: items.filter((x) => x.method === "vault").length } });
        }
      }, 60);
      return { ok: true, count: items.length };
    },
    async stop_clean() { stopClean = true; },
    _act(keys, fn) {
      const want = new Set(keys.map((k) => `${k[0]}:${k[1]}`));
      let count = 0, size = 0;
      history.forEach((o) => o.items.forEach((it) => {
        if (want.has(`${it.key[0]}:${it.key[1]}`) && ["in_bin", "in_vault", "partial"].includes(it.state)) { fn(it); count++; size += it.size; }
      }));
      return { ok: true, count, size, failed: [], update: update() };
    },
    async restore(keys) {
      const paths = [];
      return { ...this._act(keys, (it) => { it.state = "restored"; removed.delete(it.path); paths.push(it.path); }), paths };
    },
    async check_lists() { return { paths: [], update: null, blocked: {} }; },
    async forget_history() {
      const open = (it) => ["in_bin", "in_vault", "partial"].includes(it.state);
      const count = history.flatMap((o) => o.items).filter((it) => !open(it)).length;
      history = history.map((o) => ({ ...o, items: o.items.filter(open) })).filter((o) => o.items.length);
      return { ok: true, count };
    },
    async purge(keys) {
      for (let n = 1; n <= 10; n++) { emit({ type: "purge_progress", done: n, total: 10 }); await new Promise((r) => setTimeout(r, 120)); }
      const failed = [];
      const r = this._act(keys, (it) => {   // the demo's biggest folder needs two tries: shows "Partly deleted"
        if (it.name === "node_modules" && it.state !== "partial" && it.size > GB) { it.state = "partial"; it.size *= 0.8; failed.push([it.name, "in use"]); } else { it.state = "deleted"; freed += it.size; }
      });
      return { ...r, failed, update: update() };
    },
    async undo() {
      const op = history.find((o) => o.items.some((it) => ["in_bin", "in_vault"].includes(it.state)));
      if (!op) return { ok: false, error: "nothing to undo" };
      return this.restore(op.items.map((it) => it.key));
    },
    async win_insights() { return { items: binEmpty ? WINSPACE().slice(1) : WINSPACE(), tools: TOOLS }; },
    async admin_tasks() { return adminTasks(); },
    async admin_clean(ids) {
      const chosen = adminTasks().filter((t) => ids.includes(t.id));
      chosen.forEach((t, n) => later(900 + n * 700, () => emit({ type: "admin_progress", name: t.name, done: n, total: chosen.length })));
      later(900 + chosen.length * 700, () => {
        const results = chosen.map((t) => t.id === "component_store"
          ? { id: t.id, name: t.name, ok: false, freed: 0, skipped: 0, error: "an update is waiting for a restart - restart the PC first" }
          : { id: t.id, name: t.name, ok: true, freed: t.size ?? 420 * MB, skipped: t.id === "system_temp" ? 3 : 0, error: "" });
        results.filter((r) => r.ok).forEach((r) => adminClean.add(r.id));
        const id = `s${Date.now()}`;
        const items = results.filter((r) => r.ok).map((r, n) => ({ key: [id, n], path: r.name, name: r.name, size: r.freed, isDir: true, method: "admin", state: "deleted", skipped: r.skipped, note: "" }));
        if (items.length) history.unshift({ id, time: Date.now() / 1000, label: "System cleanup", items });
        emit({ type: "admin_done", result: { ok: results.every((r) => r.ok), error: "", results, freed: results.reduce((a, r) => a + r.freed, 0) } });
      });
      return { ok: true, count: chosen.length };
    },
    async open_tool() { return true; },
    async open_site() { return true; },
    async copy_text(text) { try { await navigator.clipboard.writeText(text); return true; } catch { return false; } },
    async empty_recycle_bin() {
      const was = binEmpty;
      binEmpty = true;
      history.forEach((o) => o.items.forEach((it) => { if (it.state === "in_bin") it.state = "gone"; }));
      return { ok: true, freed: was ? 0 : 1.6 * GB, count: was ? 0 : 8, left: 0 };
    },
    async empty_vault() {
      return this.purge(history.flatMap((o) => o.items.filter((it) => it.state === "in_vault").map((it) => it.key)));
    },
    async history() {
      const live = (it) => ["in_bin", "in_vault"].includes(it.state);
      const seen = new Set();
      const old = (it) => { const newer = it.method !== "admin" && seen.has(it.path); seen.add(it.path); return newer && !live(it) && it.state !== "partial"; };
      const ops = history.map((o) => {
        const items = o.items.map((it) => ({ ...it, old: old(it), live: live(it), open: live(it) || it.state === "partial", there: it.state === "restored", conflict: false }));
        const liveCount = items.filter((x) => x.live).length;
        const state = liveCount ? "cleaned" : items.every((x) => x.state === "restored") ? "undone" : "finished";
        return { ...o, items, count: items.length, size: items.reduce((a, x) => a + x.size, 0), liveCount, openCount: items.filter((x) => x.open).length, state };
      });
      const flat = ops.flatMap((o) => o.items);
      const sz = (st) => flat.filter((x) => x.state === st).reduce((a, x) => a + x.size, 0);
      return { ops, vaultCount: flat.filter((x) => x.state === "in_vault").length, vaultSize: sz("in_vault"),
        binSize: sz("in_bin"), canUndo: flat.some((x) => x.live), liveSize: sz("in_bin") + sz("in_vault") };
    },
  };
}
