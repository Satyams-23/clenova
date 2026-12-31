import React, { useEffect, useMemo, useReducer, useState, useCallback, useRef } from "react";
import { getApi, onEvent, isMock } from "./api.js";
import { human, tier, ago, sum } from "./format.js";
import Guide from "./Guide.jsx";

// ------------------------------------------------------------------ state
const initial = {
  info: null, root: "", phase: "home", status: "", scan: null,
  junk: [], installers: [], system: null, dupes: [], dupeProgress: null, dupeStats: null, dupesDone: false,
  winspace: null, adminTasks: null, admin: null, selected: new Set(), cleaning: null, purging: null, error: null,
  away: new Set(),   // cleaned since the scan: hidden from every list, back again after a restore
};

// The lists without what was moved away. No rescan needed after a clean.
function visible(s) {
  if (!s.away.size) return s;
  const here = (i) => !s.away.has(i.path);
  return { ...s, junk: s.junk.filter(here), installers: s.installers.filter(here), system: s.system && s.system.filter(here),
    dupes: s.dupes.map((g) => { const files = g.files.filter(here); return files.length === g.files.length ? g : { ...g, files, wasted: g.size * (files.length - 1) }; })
      // the copy to keep is gone, or nothing left to compare: never offer the last copy
      .filter((g) => g.files.length > 1 && g.files.some((f) => f.keep)) };
}
const withUpdate = (s, u) => (u && s.scan ? { ...s, scan: { ...s.scan, ...u } } : s);

const preselect = (items) => items.filter((i) => i.selected && !i.blocked).map((i) => i.path);

function reducer(s, a) {
  switch (a.type) {
    case "info": return { ...s, info: a.info };
    case "home": return { ...initial, info: s.info, admin: s.admin };
    case "start": return { ...initial, info: s.info, admin: s.admin?.result ? null : s.admin, root: a.root, phase: "scanning", status: "Starting…" };
    case "status": return { ...s, status: a.text };
    case "scan": return {
      ...s, phase: "ready", scan: a, junk: a.junk, installers: a.installers,
      status: `${a.files.toLocaleString()} files · ${human(a.total)} · ${a.took}s`,
      selected: new Set([...preselect(a.junk), ...preselect(a.installers)]),
    };
    case "system": return { ...s, system: a.items, selected: new Set([...s.selected, ...preselect(a.items)]) };
    case "winspace": return { ...s, winspace: { items: a.items, tools: a.tools } };
    case "admin_tasks": return { ...s, adminTasks: a.items };
    case "admin_start": return { ...s, admin: { text: "Waiting for the Windows permission prompt…" } };
    case "admin_progress": return { ...s, admin: { text: `${a.done + 1}/${a.total} · ${a.name}…` } };
    case "admin_done": return { ...s, admin: a.result ? { result: a.result } : null };
    case "dupe_status": return { ...s, dupeProgress: { text: a.text } };
    case "dupe_progress": return { ...s, dupeProgress: { text: `${a.stage === "partial" ? "partial hash" : "full SHA-256"} ${a.done.toLocaleString()}/${a.total.toLocaleString()}`, done: a.done, total: a.total } };
    case "dupe_group": return { ...s, dupes: [...s.dupes, a.group] };
    case "dupes_done": return { ...s, dupesDone: true, dupeStats: a.stats, dupeProgress: null };
    case "toggle": {
      const sel = new Set(s.selected);
      a.paths.forEach((p) => (a.on ? sel.add(p) : sel.delete(p)));
      return { ...s, selected: sel };
    }
    case "clean_progress": return { ...s, cleaning: { done: a.done + 1, total: a.total } };
    case "clean_done":
    case "left": {
      const selected = new Set(s.selected);
      (a.paths || []).forEach((p) => selected.delete(p));
      return withUpdate({ ...s, cleaning: a.type === "left" ? s.cleaning : null, selected,
        away: new Set([...s.away, ...(a.paths || [])]) }, a.update);
    }
    case "blocked": {   // an app was opened or closed since the scan
      const selected = new Set(s.selected);
      Object.entries(a.blocked).forEach(([p, why]) => why && selected.delete(p));
      return { ...s, selected, system: s.system && s.system.map((i) => (i.path in a.blocked ? { ...i, blocked: a.blocked[i.path] } : i)) };
    }
    case "clean_failed": return { ...s, cleaning: null };
    case "back": {
      const away = new Set(s.away);
      (a.paths || []).forEach((p) => away.delete(p));
      return withUpdate({ ...s, away }, a.update);
    }
    case "purge_progress": return { ...s, purging: { done: a.done, total: a.total } };
    case "purge_done": return withUpdate({ ...s, purging: null }, a.update);
    case "error": return { ...s, error: a.text, phase: s.phase === "scanning" ? "home" : s.phase };
    default: return s;
  }
}

// ------------------------------------------------------------------ small pieces
const THEMES = ["neon", "cyber", "sunset"];
const ICONS = { overview: "◈", space: "▦", junk: "⌫", installers: "⬇", dupes: "⧉", system: "⚙", history: "↺", guide: "?" };
const SEG_COLORS = { Junk: "var(--c-junk)", Installers: "var(--c-inst)", Duplicates: "var(--c-dupe)", System: "var(--c-sys)", Kept: "var(--c-rest)" };
const TYPE_COLORS = ["#FF2E97", "#7B5CFF", "#00E5FF", "#3DFF8E", "#FFC53D", "#FF8A5C", "#B98CFF"];

function Size({ n }) { return <span className={`size ${tier(n)}`}>{human(n)}</span>; }

function Bar({ part, whole, color }) {
  const pct = whole ? Math.max(0.5, (100 * part) / whole) : 0;
  return <div className="bar"><div className="bar-fill" style={{ width: `${pct}%`, background: color }} /></div>;
}

function Check({ on, partial, disabled, onChange }) {
  return (
    <button className={`check ${on ? "on" : ""} ${partial ? "partial" : ""} ${disabled ? "disabled" : ""}`} disabled={disabled}
      onClick={(e) => { e.stopPropagation(); onChange(!on); }} aria-pressed={on}>
      {disabled ? "" : on ? "✔" : partial ? "–" : ""}
    </button>
  );
}

function Toasts({ toasts }) {
  return (
    <div className="toasts">
      {toasts.map((t) => (
        <div key={t.id} className={`toast ${t.kind || ""}`}>
          {t.title && <b>{t.title}</b>}
          <span>{t.text}</span>
        </div>
      ))}
    </div>
  );
}

// Stacked bar + legend: the "where does the space go" graph
function StackBar({ parts, total, height = 18 }) {
  const shown = parts.filter((p) => p.size > 0);
  return (
    <div className="stack-wrap">
      <div className="stack" style={{ height }}>
        {shown.map((p) => (
          <div key={p.label} className="stack-seg" title={`${p.label} · ${human(p.size)}`}
            style={{ width: `${Math.max(0.6, (100 * p.size) / (total || 1))}%`, background: p.color }} />
        ))}
      </div>
      <div className="legend">
        {shown.map((p) => (
          <div key={p.label} className="legend-item">
            <i style={{ background: p.color }} />
            <span>{p.label}</span>
            <b>{human(p.size)}</b>
            <span className="muted small">{total ? `${((100 * p.size) / total).toFixed(p.size / total < 0.01 ? 1 : 0)}%` : ""}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ app
export default function App() {
  const [raw, dispatch] = useReducer(reducer, initial);
  const s = useMemo(() => visible(raw), [raw]);
  const [view, setView] = useState("overview");
  const [theme, setTheme] = useState(() => { try { return localStorage.getItem("clenova-theme") || "neon"; } catch { return "neon"; } });
  const [api, setApi] = useState(null);
  const [toasts, setToasts] = useState([]);
  const [confirm, setConfirm] = useState(null);
  const [historyData, setHistoryData] = useState({ ops: [], vaultCount: 0, vaultSize: 0, binSize: 0, canUndo: false });
  const [useSystem, setUseSystem] = useState(true);
  const [drawer, setDrawer] = useState(false);
  const [focus, setFocus] = useState(null);       // {path, n} - row to scroll to + flash
  const [recent, setRecent] = useState(() => { try { return JSON.parse(localStorage.getItem("clenova-recent") || "[]"); } catch { return []; } });

  const toast = useCallback((text, opts = {}) => {
    const id = Math.random();
    setToasts((t) => [...t, { id, text, ...opts }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), opts.ms || 4500);
  }, []);

  const refreshHistory = useCallback(async () => {
    const a = await getApi();
    setHistoryData(await a.history());
  }, []);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("clenova-theme", theme); } catch { /* private mode */ }
  }, [theme]);

  useEffect(() => {
    const off = onEvent((ev) => dispatch(ev));
    getApi().then(async (a) => {
      setApi(a);
      const info = await a.get_info();
      dispatch({ type: "info", info });
      window.__clenovaInfo = info;
      window.__clenovaReady = true;
      setHistoryData(await a.history());
    });
    return off;
  }, []);

  // History re-checks the disk every time you open it (Recycle Bin may have been emptied in Windows)
  useEffect(() => { if (view === "history") refreshHistory(); }, [view, refreshHistory]);

  // Something deleted in Explorer or by another app? Take it off the lists (looks only at listed items).
  const ready = s.phase === "ready" && !s.cleaning;
  useEffect(() => {
    if (!ready) return;
    let last = 0;
    const look = async () => {
      if (Date.now() - last < 4000) return;
      last = Date.now();
      const r = await (await getApi()).check_lists();
      if (r.paths.length) dispatch({ type: "left", ...r });
      if (Object.keys(r.blocked || {}).length) dispatch({ type: "blocked", blocked: r.blocked });
    };
    look();
    window.addEventListener("focus", look);
    return () => window.removeEventListener("focus", look);
  }, [ready, view]);

  useEffect(() => onEvent((ev) => {
    if (ev.type === "clean_done") {
      const r = ev.result;
      const where = [r.bin && `♻ ${r.bin} to Recycle Bin`, r.vault && `🔒 ${r.vault} to vault`].filter(Boolean).join(" · ");
      let text = r.count ? `${human(r.size)} cleaned · ${where}` : "Nothing was cleaned.";
      if (r.blocked?.length) text += ` · ${r.blocked.length} skipped (${r.blocked[0][1]})`;
      if (r.failed?.length) text += ` · ${r.failed.length} failed (file in use?)`;
      if (r.count) setConfirm({ kind: "freeup", result: r, free: ev.update?.disk?.free, drive: ev.update?.disk?.drive });
      if (!r.count || r.blocked?.length || r.failed?.length || r.stopped) {
        toast(r.stopped ? `Stopped. ${text}` : text, { title: "Cleaned", kind: "warn", ms: 7000 });
      }
      refreshHistory();
    }
    if (ev.type === "admin_done") {
      const r = ev.result;
      const bad = r.results.filter((x) => !x.ok);
      toast(r.error || `${human(r.freed)} freed${bad.length ? ` · ${bad.length} task(s) not done` : ""}.`,
        { title: "System cleanup", kind: r.ok ? "ok" : "warn", ms: 7000 });
      refreshHistory();
      if (!r.error) getApi().then(async (a) => {
        dispatch({ type: "admin_tasks", items: await a.admin_tasks() });
        dispatch({ type: "winspace", ...(await a.win_insights()) });
      });
    }
    if (ev.type === "clean_failed") { toast(ev.text, { title: "Error", kind: "warn", ms: 8000 }); refreshHistory(); }
    if (ev.type === "error") toast(ev.text, { title: "Error", kind: "warn", ms: 8000 });
  }), [toast, refreshHistory]);

  const startScan = async (path) => {
    if (!api || !path) return;
    const r = await api.start_scan(path, { system: useSystem });
    if (!r.ok) return toast(r.error, { kind: "warn" });
    setView("overview");
    setDrawer(false);
    setRecent((cur) => {
      const next = [path, ...cur.filter((p) => p.toLowerCase() !== path.toLowerCase())].slice(0, 6);
      try { localStorage.setItem("clenova-recent", JSON.stringify(next)); } catch { /* private mode */ }
      return next;
    });
  };
  const pickFolder = async () => { const p = await api?.pick_folder(); if (p) startScan(p); };
  const goHome = async () => { await api?.cancel_scan(); dispatch({ type: "home" }); setView("overview"); setDrawer(false); };

  // ---- derived
  const dupeCopies = useMemo(() => s.dupes.flatMap((g) => g.files.filter((f) => !f.keep).map((f) => ({ ...f, size: g.size }))), [s.dupes]);
  const sizeOf = useMemo(() => {
    const m = new Map();
    [...s.junk, ...s.installers, ...(s.system || [])].forEach((i) => m.set(i.path, i.size));
    dupeCopies.forEach((f) => m.set(f.path, f.size));
    return m;
  }, [s.junk, s.installers, s.system, dupeCopies]);
  // One file can sit in two sections (a zip that is an installer AND a duplicate): count it once.
  // If every copy of a group is listed, one of them stays anyway, so it is not cleanable space.
  const cleanable = useMemo(() => [...sizeOf.values()].reduce((a, b) => a + b, 0)
    - sum(s.dupes.filter((g) => g.files.every((f) => sizeOf.has(f.path))), (g) => g.size), [sizeOf, s.dupes]);
  const selectedPaths = [...s.selected].filter((p) => sizeOf.has(p));
  const selectedSize = selectedPaths.reduce((a, p) => a + (sizeOf.get(p) || 0), 0);
  const sections = {
    junk: { items: s.junk, size: sum(s.junk) },
    installers: { items: s.installers, size: sum(s.installers) },
    dupes: { items: dupeCopies, size: sum(s.dupes, (g) => g.wasted) },
    system: { items: s.system || [], size: sum(s.system || []) },
  };
  const toggle = (paths, on) => dispatch({ type: "toggle", paths, on });

  // which section each selectable item lives in (for the Selected panel)
  const selectedList = useMemo(() => {
    const where = [["junk", "Junk", s.junk], ["installers", "Installers", s.installers], ["system", "System", s.system || []]];
    const out = [];
    const seen = new Set();
    where.forEach(([view, label, items]) => items.forEach((i) => {
      if (s.selected.has(i.path) && !seen.has(i.path)) { seen.add(i.path); out.push({ ...i, view, section: label }); }
    }));
    dupeCopies.forEach((f) => {
      if (s.selected.has(f.path) && !seen.has(f.path)) {
        seen.add(f.path); out.push({ ...f, view: "dupes", section: "Duplicates", kind: "copy", why: "duplicate copy" });
      }
    });
    return out;
  }, [s.selected, s.junk, s.installers, s.system, dupeCopies]);
  const showItem = (it) => { setView(it.view); setFocus({ path: it.path, n: Math.random() }); setDrawer(false); };

  const checkHistory = async () => {
    const before = new Map(historyData.ops.flatMap((o) => o.items.map((i) => [`${i.key}`, i.state])));
    const [after] = await Promise.all([(await getApi()).history(), new Promise((r) => setTimeout(r, 450))]);
    setHistoryData(after);
    const changed = after.ops.flatMap((o) => o.items).filter((i) => before.has(`${i.key}`) && before.get(`${i.key}`) !== i.state);
    toast(changed.length
      ? `${changed.length} item(s) changed on disk - e.g. "${changed[0].name}" is now ${changed[0].state === "gone" ? "gone (removed outside Clenova)" : changed[0].state}.`
      : `All ${after.ops.reduce((a, o) => a + o.count, 0)} item(s) checked - nothing changed.`,
    { title: "Check done", kind: changed.length ? "warn" : "ok" });
    return after;
  };

  // ---- actions
  const askClean = async () => {
    if (!selectedPaths.length) return toast("Nothing selected yet - tick items in Junk, Installers, Duplicates or System.", { kind: "warn" });
    setConfirm({ kind: "clean", plan: await api.plan(selectedPaths), paths: selectedPaths });
  };
  const doClean = async () => {
    const paths = confirm.paths;
    setConfirm(null);
    dispatch({ type: "clean_progress", done: -1, total: paths.length });
    const r = await api.clean(paths);
    if (!r.ok) { dispatch({ type: "clean_done" }); toast(r.error, { kind: "warn" }); }
  };
  const report = (r, verb) => {
    let text = `${verb} ${r.count} item(s), ${human(r.size)}.`;
    if (r.failed?.length) text += ` ${r.failed.length} not done: ${r.failed[0][1]}`;
    toast(text, { title: verb, kind: r.failed?.length ? "warn" : "ok", ms: 6000 });
  };
  const doUndo = async () => {
    const r = await api.undo();
    if (!r.ok) return toast(r.error === "nothing to undo" ? "Nothing left to undo." : r.error, { kind: "warn" });
    report(r, "Restored");
    dispatch({ type: "back", ...r });
    refreshHistory();
  };
  const doRestore = async (keys) => {
    const r = await api.restore(keys);
    report(r, "Restored");
    dispatch({ type: "back", ...r });
    refreshHistory();
  };
  const doEmptyBin = async () => {
    setConfirm(null);
    const r = await api.empty_recycle_bin();
    toast(r.ok ? `${human(r.freed)} freed · ${r.count} item(s) removed from the Recycle Bin.` : "Windows could not empty the Recycle Bin.",
      { title: "Recycle Bin", kind: r.ok ? "ok" : "warn", ms: 6000 });
    dispatch({ type: "winspace", ...(await api.win_insights()) });
    refreshHistory();
  };
  const doAdminClean = async (ids) => {
    setConfirm(null);
    dispatch({ type: "admin_start" });
    const r = await api.admin_clean(ids);
    if (!r.ok) { dispatch({ type: "admin_done" }); toast(r.error, { kind: "warn" }); }
  };
  const onWinAction = async (kind, ins) => {
    if (kind === "empty") return setConfirm({ kind: "emptybin", size: ins.size, count: ins.count });
    if (kind === "tool") return (await api.open_tool(ins.tool)) || toast("Could not open that Windows screen.", { kind: "warn" });
    if (kind === "copy") {
      const ok = await api.copy_text(ins.command);
      return toast(ok ? `Copied: ${ins.command}` : `Could not copy - type it yourself: ${ins.command}`, { kind: ok ? "ok" : "warn" });
    }
    if (kind === "reveal") return api.reveal(ins.paths[0]);
  };
  const doPurge = async (keys) => {
    setConfirm(null);
    dispatch({ type: "purge_progress", done: 0, total: 0 });
    let r;
    try { r = await api.purge(keys); } catch (e) { r = { count: 0, size: 0, failed: [["", String(e)]] }; }
    dispatch({ type: "purge_done", update: r.update });
    if (r.failed?.length) {
      toast(`${human(r.size)} freed. ${r.failed.length} item(s) could not be deleted completely: ${r.failed[0][1]}. They are still in History - close the app that uses them and try again.`,
        { title: "Not everything was deleted", kind: "warn", ms: 10000 });
    } else {
      toast(`${human(r.size)} freed${r.update?.disk ? ` · ${human(r.update.disk.free)} free now on ${r.update.disk.drive}` : ""}.`, { title: "Deleted for good", kind: "ok", ms: 7000 });
    }
    refreshHistory();
  };
  const doForget = async () => {
    setConfirm(null);
    const r = await api.forget_history();
    toast(`${r.count} old record(s) removed from the list. No file was touched.`, { title: "History", kind: "ok" });
    refreshHistory();
  };

  const nav = [
    ["overview", "Overview"], ["space", "Space"], ["junk", "Junk"], ["installers", "Installers"],
    ["dupes", "Duplicates"], ["system", "System"], ["history", "History"], ["guide", "Guide"],
  ];
  const restorable = historyData.ops.reduce((a, o) => a + o.liveCount, 0);

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand"><Logo className="logo" /> Clenova</div>
        <nav>
          {nav.map(([id, label]) => {
            const sec = sections[id];
            const live = id === "dupes" && s.phase === "ready" && !s.dupesDone;
            const waiting = id === "system" && s.phase === "ready" && s.system === null && useSystem;
            return (
              <button key={id} className={`nav ${view === id ? "active" : ""}`} onClick={() => setView(id)}>
                <span className="nav-icon">{ICONS[id]}</span>
                <span className="nav-label">{label}</span>
                {sec && s.phase === "ready" && (
                  <span className="nav-meta">{live || waiting ? <span className="pulse">●</span> : sec.items.length ? human(sec.size) : "–"}</span>
                )}
                {id === "history" && restorable > 0 && <span className="badge">{restorable}</span>}
              </button>
            );
          })}
        </nav>
        <div className="sidebar-foot">
          <div className="themes">
            {THEMES.map((t) => (
              <button key={t} className={`theme-dot ${t} ${theme === t ? "on" : ""}`} title={`${t} theme`} onClick={() => setTheme(t)} />
            ))}
          </div>
          <div className="muted small">v{s.info?.version || "…"}{isMock() && api ? " · demo data" : ""}</div>
          <button className="madeby" onClick={() => setView("guide")} title="About Clenova">Made by <b>Confuse Coder</b></button>
        </div>
      </aside>

      <main className="main">
        <header className="topbar">
          <FolderMenu root={s.root} recent={recent} places={s.info?.places || []} onBrowse={pickFolder}
            onPick={startScan} onHome={goHome} />
          {s.root && <button className="btn ghost" onClick={() => startScan(s.root)}>↻ Rescan</button>}
          <div className="status">
            <span>{s.status}</span>
            {s.phase === "ready" && !s.dupesDone && <span className="muted"> · searching duplicates…</span>}
          </div>
        </header>
        {(s.phase === "scanning" || (s.phase === "ready" && !s.dupesDone) || s.cleaning || s.purging) && (
          <div className={`progress ${s.dupeProgress?.total || s.cleaning || s.purging?.total ? "" : "indeterminate"}`}>
            <div className="progress-fill" style={{ width: s.purging ? `${(100 * s.purging.done) / Math.max(1, s.purging.total)}%` : s.cleaning ? `${(100 * s.cleaning.done) / Math.max(1, s.cleaning.total)}%`
              : s.dupeProgress?.total ? `${(100 * s.dupeProgress.done) / s.dupeProgress.total}%` : undefined }} />
          </div>
        )}

        <section className="content">
          {view === "guide" ? <Guide version={s.info?.version} onSite={() => api?.open_site()} /> :
            view === "history" ? (
              <History data={historyData} purging={s.purging} onForget={() => setConfirm({ kind: "forget" })} onUndo={doUndo} onRestore={doRestore} onCheck={checkHistory}
                onPurge={(keys, size) => setConfirm({ kind: "purge", keys, size })} />
            ) : s.phase !== "ready" ? (
              <Welcome info={s.info} scanning={s.phase === "scanning"} status={s.status} onPick={pickFolder}
                onPlace={startScan} useSystem={useSystem} setUseSystem={setUseSystem} recent={recent} onCancel={goHome} />
            ) : view === "overview" ? (
              <Overview cleanable={cleanable} s={s} sections={sections} selectedSize={selectedSize} selectedCount={selectedPaths.length}
                go={setView} history={historyData} onOpenSelected={() => setDrawer(true)} useSystem={useSystem} />
            ) : view === "space" ? <Space s={s} api={api} /> :
              view === "dupes" ? <Dupes s={s} selected={s.selected} toggle={toggle} api={api} focus={focus} /> :
              view === "system" ? (
                <>
                  <ItemList key={view} kind={view} items={sections.system.items} selected={s.selected} toggle={toggle}
                    api={api} waiting={s.system === null && useSystem} focus={focus} />
                  {useSystem && <AdminClean tasks={s.adminTasks} state={s.admin}
                    onClean={(tasks) => setConfirm({ kind: "admin", tasks })} />}
                  {useSystem && <WinSpace data={s.winspace} onAction={onWinAction} />}
                </>
              ) :
                <ItemList key={view} kind={view} items={sections[view].items} selected={s.selected} toggle={toggle}
                  api={api} waiting={view === "system" && s.system === null && useSystem} focus={focus} />}
        </section>

        {s.phase === "ready" && !["guide", "history"].includes(view) && (
          <footer className="actionbar">
            <button className="sel-summary" onClick={() => setDrawer(!drawer)} title="See what is selected and where">
              <b className="accent">{selectedPaths.length}</b> selected · <b className="accent">{human(selectedSize)}</b>
              <span className="sel-open">{drawer ? "▾ hide" : "▴ see what"}</span>
            </button>
            <div className="actions">
              {s.cleaning && <button className="btn ghost" onClick={() => api.stop_clean()}
                title="Stops after the current batch. What was moved stays in History.">■ Stop</button>}
              <button className="btn ghost" onClick={doUndo} disabled={!historyData.canUndo || !!s.cleaning || !!s.purging}
                title={historyData.canUndo ? "Put the last clean back" : "Nothing to undo"}>↺ Undo last</button>
              <button className="btn primary" onClick={askClean} disabled={!!s.cleaning || !!s.purging}>
                {s.cleaning ? `Cleaning ${Math.max(0, s.cleaning.done)}/${s.cleaning.total}…` : "Clean selected"}
              </button>
            </div>
          </footer>
        )}
      </main>

      {drawer && s.phase === "ready" && (
        <SelectedPanel items={selectedList} total={selectedSize} onClose={() => setDrawer(false)} onShow={showItem}
          onUntick={(paths) => toggle(paths, false)} onClean={() => { setDrawer(false); askClean(); }} />
      )}
      {confirm?.kind === "clean" && <ConfirmClean plan={confirm.plan} onYes={doClean} onNo={() => setConfirm(null)} />}
      {confirm?.kind === "freeup" && <FreeUp result={confirm.result} free={confirm.free} drive={confirm.drive} onLater={() => setConfirm(null)}
        onNow={() => setConfirm({ kind: "purge", size: confirm.result.size, keys: Array.from({ length: confirm.result.count }, (_, n) => [confirm.result.id, n]) })} />}
      {confirm?.kind === "forget" && (
        <Modal title="Clear old records?" onYes={doForget} onNo={() => setConfirm(null)} yes="Clear records">
          <p>Removes the lines of items that were already restored or deleted from this list.</p>
          <p className="muted">No file is touched. Items you can still restore stay here.</p>
        </Modal>
      )}
      {confirm?.kind === "purge" && (
        <Modal title="Delete for good?" danger onYes={() => doPurge(confirm.keys)} onNo={() => setConfirm(null)} yes="Delete for good">
          <p className="big-line"><b>{confirm.keys.length}</b> item(s) · <b className="accent">{human(confirm.size)}</b></p>
          <p className="muted">They are removed from the Recycle Bin / vault and the space is freed right away.
            <b> This cannot be undone</b> - not from Clenova, not from Windows.</p>
        </Modal>
      )}
      {confirm?.kind === "admin" && (
        <Modal title="Clean system files for good?" danger yes="Continue" onNo={() => setConfirm(null)}
          onYes={() => doAdminClean(confirm.tasks.map((t) => t.id))}>
          <ul className="admin-confirm">
            {confirm.tasks.map((t) => <li key={t.id}><b>{t.name}</b> {t.size != null && <span className="accent">{human(t.size)}</span>}
              <div className="muted small">{t.effect}</div></li>)}
          </ul>
          <p><b>This cannot be undone</b> - these files don't go to the Recycle Bin.</p>
          <p className="muted small">Next, Windows asks for permission (admin). Only the tasks listed here will run.</p>
        </Modal>
      )}
      {confirm?.kind === "emptybin" && (
        <Modal title="Empty the Recycle Bin?" danger onYes={doEmptyBin} onNo={() => setConfirm(null)} yes="Empty Recycle Bin">
          <p className="big-line"><b>{confirm.count}</b> item(s) · <b className="accent">{human(confirm.size)}</b></p>
          <p className="muted">This empties the <b>whole Windows Recycle Bin</b> - also things you deleted yourself, not only Clenova's.
            <b> This cannot be undone.</b> Items Clenova cleaned will show as "Gone" in History.</p>
        </Modal>
      )}
      {s.error && s.phase === "home" && <div className="error-banner">{s.error}</div>}
      <Toasts toasts={toasts} />
    </div>
  );
}

// ------------------------------------------------------------------ folder menu + selected panel
function useOutside(open, setOpen) {
  const ref = useRef(null);
  useEffect(() => {
    if (!open) return;
    const close = (e) => { if (ref.current && !ref.current.contains(e.target)) setOpen(false); };
    const esc = (e) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", close);
    window.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", close); window.removeEventListener("keydown", esc); };
  }, [open, setOpen]);
  return ref;
}

function FolderMenu({ root, recent, places, onBrowse, onPick, onHome }) {
  const [open, setOpen] = useState(false);
  const ref = useOutside(open, setOpen);
  const pick = (fn) => () => { setOpen(false); fn(); };
  const others = recent.filter((p) => p !== root);
  return (
    <div className="fmenu" ref={ref}>
      <button className={`folder ${open ? "open" : ""}`} onClick={() => setOpen(!open)} title="Change folder">
        <span>📁</span><span className="folder-path">{root || "Choose a folder…"}</span><span className="caret">▾</span>
      </button>
      {open && (
        <div className="fmenu-pop">
          <button className="fm-item strong" onClick={pick(onBrowse)}>📂 Browse for another folder…</button>
          {others.length > 0 && <div className="fm-label">Recent</div>}
          {others.map((p) => (
            <button key={p} className="fm-item" onClick={pick(() => onPick(p))}><span className="fm-path">{p}</span></button>
          ))}
          {places.length > 0 && <div className="fm-label">Places</div>}
          <div className="fm-places">
            {places.map((pl) => (
              <button key={pl.path} className="fm-chip" onClick={pick(() => onPick(pl.path))} title={pl.path}>{pl.name}</button>
            ))}
          </div>
          {root && <button className="fm-item muted" onClick={pick(onHome)}>⌂ Back to start screen</button>}
        </div>
      )}
    </div>
  );
}

function SelectedPanel({ items, total, onClose, onShow, onUntick, onClean }) {
  useEffect(() => {
    const esc = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [onClose]);
  const groups = ["Junk", "Installers", "Duplicates", "System"].map((name) => ({
    name, items: items.filter((i) => i.section === name).sort((a, b) => b.size - a.size),
  })).filter((g) => g.items.length);
  return (
    <div className="drawer-back" onClick={onClose}>
      <aside className="drawer" onClick={(e) => e.stopPropagation()}>
        <div className="drawer-head">
          <div><h3>Selected to clean</h3>
            <div className="muted small">{items.length} item(s) · <b className="accent">{human(total)}</b></div></div>
          <button className="icon-btn big-x" onClick={onClose} title="Close (Esc)">✕</button>
        </div>
        <div className="drawer-body">
          {!groups.length ? <div className="empty">Nothing selected.</div> : groups.map((g) => (
            <div key={g.name} className="dgroup">
              <div className="dgroup-head">
                <b>{g.name}</b><span className="muted small">{g.items.length} · {human(sum(g.items))}</span>
                <button className="link" onClick={() => onShow(g.items[0])}>open {g.name} →</button>
                <button className="link" onClick={() => onUntick(g.items.map((i) => i.path))}>untick all</button>
              </div>
              <Folded items={g.items} render={(i) => (
                <div key={i.path} className="ditem">
                  <div className="ditem-main" onClick={() => onShow(i)} title="Show where it is">
                    <span className="ditem-name">{(i.rel || i.path).split("\\").pop()}</span>
                    <span className="c-path muted">{i.rel || i.path}</span>
                  </div>
                  <Size n={i.size} />
                  <button className="icon-btn" onClick={() => onShow(i)} title="Show in its section">⤴ show</button>
                  <button className="icon-btn" onClick={() => onUntick([i.path])} title="Untick">✕</button>
                </div>
              )} />
            </div>
          ))}
        </div>
        <div className="drawer-foot">
          <button className="btn ghost" onClick={() => onUntick(items.map((i) => i.path))} disabled={!items.length}>Untick everything</button>
          <button className="btn primary" onClick={onClean} disabled={!items.length}>Clean {human(total)}</button>
        </div>
      </aside>
    </div>
  );
}

// scroll a list row into view and flash it (used when jumping from the Selected panel)
function useFocusRow(focus, reset) {
  useEffect(() => {
    if (!focus) return;
    reset?.();
    const t = setTimeout(() => {
      const el = document.querySelector(`[data-path="${CSS.escape(focus.path)}"]`);
      if (!el) return;
      el.scrollIntoView({ block: "center", behavior: "smooth" });
      el.classList.remove("flash");
      void el.offsetWidth; // restart the animation
      el.classList.add("flash");
    }, 60);
    return () => clearTimeout(t);
  }, [focus?.n]); // eslint-disable-line react-hooks/exhaustive-deps
}

// ------------------------------------------------------------------ views
function Welcome({ info, scanning, status, onPick, onPlace, useSystem, setUseSystem, recent, onCancel }) {
  return (
    <div className="welcome">
      <Logo className="hero-logo" />
      <h1>Find what fills your disk.<br /><span className="grad">Clean it safely. Undo anytime.</span></h1>
      {scanning ? (
        <div className="scanning"><div className="spinner" /> {status}
          <button className="btn ghost small-btn" onClick={onCancel}>Cancel</button></div>
      ) : (
        <>
          <button className="btn primary big" onClick={onPick}>📁 Choose a folder to scan</button>
          {recent.length > 0 && (
            <div className="recent">
              <span className="muted small">Recent:</span>
              {recent.slice(0, 4).map((p) => (
                <button key={p} className="fm-chip" onClick={() => onPlace(p)} title={p}>{p.split("\\").filter(Boolean).pop() || p}</button>
              ))}
            </div>
          )}
          <div className="places">
            {(info?.places || []).map((pl) => (
              <button key={pl.path} className="place" onClick={() => onPlace(pl.path)}>
                <b>{pl.name}</b><span className="muted small">{pl.path}</span>
              </button>
            ))}
          </div>
          <label className="toggle">
            <input type="checkbox" checked={useSystem} onChange={(e) => setUseSystem(e.target.checked)} />
            Also check Windows temp files & app caches
          </label>
        </>
      )}
      <div className="promise">
        <div><b>♻ Recycle Bin first</b><span>Cleaned items go to the Recycle Bin, like Explorer.</span></div>
        <div><b>↺ Real undo</b><span>Restore anything from History, item by item.</span></div>
        <div><b>🛡 Re-checked</b><span>Anything that changed since the scan is skipped.</span></div>
      </div>
    </div>
  );
}

function Overview({ s, sections, selectedSize, selectedCount, go, history, onOpenSelected, useSystem, cleanable }) {
  const win = s.winspace?.items || [];
  const winTotal = sum(win.filter((i) => i.size), (i) => i.size);
  const inFolder = Math.max(0, cleanable - sections.system.size);
  const onlyDupes = Math.max(0, inFolder - sections.junk.size - sections.installers.size);
  const total = s.scan.total;
  const disk = s.scan.disk;
  const cards = [
    ["junk", "Junk", "node_modules, caches, build output", "var(--c-junk)"],
    ["installers", "Installers", "setup files & archives you used", "var(--c-inst)"],
    ["dupes", "Duplicates", "identical files, one copy kept", "var(--c-dupe)"],
    ["system", "System", "Windows temp & app caches", "var(--c-sys)"],
  ];
  const st = s.dupeStats;
  const folderParts = [
    { label: "Junk", size: sections.junk.size, color: SEG_COLORS.Junk },
    { label: "Installers", size: sections.installers.size, color: SEG_COLORS.Installers },
    { label: "Duplicates", size: onlyDupes, color: SEG_COLORS.Duplicates },
    { label: "Kept", size: Math.max(0, total - inFolder), color: SEG_COLORS.Kept },
  ];
  const types = (s.scan.types || []).map(([label, size], i) => ({ label, size, color: TYPE_COLORS[i % TYPE_COLORS.length] }));
  return (
    <div className="overview-grid">
      <div className="overview">
        <div className="hero">
          <div>
            <div className="muted">Scanned {s.scan.files.toLocaleString()} files in {s.scan.took}s</div>
            <div className="hero-num">{human(total)}</div>
            <div className="muted ellipsis">in {s.root}</div>
          </div>
          <div className="hero-right">
            <div className="muted">Can be cleaned</div>
            <div className="hero-num grad">{human(cleanable)}</div>
            <div className="muted"><b className="accent">{human(selectedSize)}</b> selected ({selectedCount} items)</div>
          </div>
        </div>

        <div className="panel">
          <div className="panel-head"><b>Where the space goes</b><span className="muted small">in this folder</span></div>
          <StackBar parts={folderParts} total={total} />
        </div>

        <div className="cards">
          {cards.map(([id, title, sub, color]) => {
            const sec = sections[id];
            const live = (id === "dupes" && !s.dupesDone) || (id === "system" && s.system === null);
            return (
              <button key={id} className="card" onClick={() => go(id)}>
                <div className="card-top"><span className="card-icon" style={{ color }}>{ICONS[id]}</span>{title}</div>
                <div className="card-num">{live && !sec.items.length ? <span className="pulse">searching…</span> : <Size n={sec.size} />}</div>
                <div className="muted small">{sec.items.length} item(s) · {sub}</div>
                <Bar part={sec.size} whole={cleanable || 1} color={color} />
              </button>
            );
          })}
        </div>

        {useSystem && (
          <button className="win-strip" onClick={() => go("system")}>
            <span className="win-strip-icon">⊞</span>
            <span>
              <b>{s.winspace ? `+ ${human(winTotal)}` : "Measuring…"}</b> more that <b>Windows manages</b>
              <span className="muted"> - Recycle Bin, update files, hibernation file… Clenova shows how to free it safely.</span>
            </span>
            <span className="sel-open">see →</span>
          </button>
        )}

        {types.length > 0 && (
          <div className="panel">
            <div className="panel-head"><b>What kind of files</b><span className="muted small">by size</span></div>
            <StackBar parts={types} total={total} height={12} />
          </div>
        )}

        {st && (
          <div className="funnel">
            <div className="funnel-title">How duplicates were found</div>
            <div className="funnel-steps">
              <div><b>{st.filesIn.toLocaleString()}</b><span>files</span></div><i>→</i>
              <div><b>{st.sameSize.toLocaleString()}</b><span>same size</span></div><i>→</i>
              <div><b>{st.samePartial.toLocaleString()}</b><span>same start+end</span></div><i>→</i>
              <div className="win"><b>{st.confirmed.toLocaleString()}</b><span>truly identical</span></div>
            </div>
            <div className="muted small">Only {human(st.bytesHashed)} of {human(total)} had to be fully read.</div>
          </div>
        )}
      </div>

      <aside className="info">
        <div className="info-title">Info</div>
        {disk && (
          <div className="info-card">
            <div className="muted small">Drive {disk.drive}</div>
            <div className="info-num">{human(disk.free)} <span className="muted small">free</span></div>
            <div className="drive-bar">
              <div style={{ width: `${(100 * Math.max(0, disk.used - cleanable)) / disk.total}%` }} className="db-used" />
              <div style={{ width: `${(100 * Math.min(cleanable, disk.used)) / disk.total}%` }} className="db-clean" />
            </div>
            <div className="mini-legend">
              <span><i className="db-used" /> used {human(disk.used)}</span>
              <span><i className="db-clean" /> cleanable</span>
            </div>
            <div className="muted small">After cleaning everything: <b className="accent">{human(disk.free + cleanable)}</b> free</div>
          </div>
        )}
        <div className="info-card">
          <div className="muted small">This folder</div>
          <div className="info-num">{human(total)}</div>
          {disk && <Bar part={total} whole={disk.total} />}
          <div className="muted small">{disk ? `${((100 * total) / disk.total).toFixed(1)}% of the drive` : ""}</div>
        </div>
        <button className="info-card clickable" onClick={onOpenSelected} title="See what is selected and where">
          <div className="muted small">Selected to clean <span className="sel-open">see what →</span></div>
          <div className="info-num accent">{human(selectedSize)}</div>
          <Bar part={selectedSize} whole={cleanable || 1} />
          <div className="muted small">{selectedCount} item(s) of {human(cleanable)} cleanable</div>
        </button>
        <NotChecked scan={s.scan} root={s.root} useSystem={useSystem} go={go} />
        <div className="props">
          <div className="props-title">Properties</div>
          <div><span>Files</span><b>{s.scan.files.toLocaleString()}</b></div>
          <div><span>Folders</span><b>{s.scan.folders.toLocaleString()}</b></div>
          <div><span>Scan time</span><b>{s.scan.took}s</b></div>
          <div><span>Unreadable</span><b>{s.scan.errors}</b></div>
          <div><span>Links skipped</span><b>{s.scan.links}</b></div>
          <div><span>Online-only files</span><b>{(s.scan.cloudFiles || 0).toLocaleString()}</b></div>
          <div><span>In Recycle Bin</span><b>{human(history.binSize || 0)}</b></div>
          <div><span>In vault</span><b>{human(history.vaultSize || 0)}</b></div>
        </div>
        <button className="info-link" onClick={() => go("history")}>↺ History & undo</button>
        <button className="info-link" onClick={() => go("guide")}>? How it works</button>
      </aside>
    </div>
  );
}

// "What this scan didn't check" - honest limits, right next to the numbers
function NotChecked({ scan, root, useSystem, go }) {
  const [open, setOpen] = useState(false);
  const rows = [];
  if (scan.errors) rows.push({ icon: "⊘", text: <><b>{scan.errors}</b> location(s) need admin rights - not read</>,
    detail: scan.errorsSample?.length ? scan.errorsSample : null });
  if (scan.cloudFiles) rows.push({ icon: "☁", text: <><b>{scan.cloudFiles.toLocaleString()}</b> OneDrive online-only files ({human(scan.cloudBytes)}) - not counted: they use no disk space, and reading them would download them</> });
  if (scan.links) rows.push({ icon: "↪", text: <><b>{scan.links}</b> shortcut folders (links) not followed - their target is counted where it really is</> });
  if (!useSystem) rows.push({ icon: "⚙", text: <>Temp files & app caches - turned off on the start screen</> });
  rows.push({ icon: "⊞", text: <>Windows system files (update cache, hibernation, page file…) - <button className="link" onClick={() => go("system")}>shown in System</button>, freed with Windows' own tools</> });
  rows.push({ icon: "▢", text: <>Anything outside <b className="mono">{root.split("\\").pop() || root}</b> - pick another folder from the folder menu</> });
  rows.push({ icon: "≈", text: <>Similar (not identical) photos & videos, and files under 1 KB, for duplicates</> });
  const shown = open ? rows : rows.slice(0, 3);
  return (
    <div className="info-card notchecked">
      <div className="muted small">What this scan didn't check</div>
      {shown.map((r, i) => (
        <div key={i} className="nc-row">
          <span className="nc-icon">{r.icon}</span>
          <div>
            <div>{r.text}</div>
            {open && r.detail && <div className="nc-detail">{r.detail.map((d) => <div key={d} className="mono ellipsis" title={d}>{d}</div>)}</div>}
          </div>
        </div>
      ))}
      {rows.length > 3 && <button className="link" onClick={() => setOpen(!open)}>{open ? "less" : `+ ${rows.length - 3} more`}</button>}
    </div>
  );
}

// `code` spans inside how-to text
function Rich({ text }) {
  return <>{text.split(/(`[^`]+`)/).map((part, i) => part.startsWith("`") ? <code key={i}>{part.slice(1, -1)}</code> : part)}</>;
}

// System cleanup: a few Windows folders that need admin rights. Permanent - so it is separate from "Clean selected".
function AdminClean({ tasks, state, onClean }) {
  const [picked, setPicked] = useState({});      // id -> bool, only what the user changed
  if (!tasks) return <div className="win-section"><div className="empty"><div className="spinner" /> Checking system files…</div></div>;
  if (!tasks.length) return null;
  const isOn = (t) => t.size !== 0 && (picked[t.id] ?? t.selected);
  const chosen = tasks.filter(isOn);
  const known = chosen.reduce((a, t) => a + (t.size || 0), 0);
  const running = !!state?.text;
  const done = new Map((state?.result?.results || []).map((r) => [r.id, r]));
  return (
    <div className="win-section">
      <div className="view-head">
        <h2>System cleanup</h2>
        <span className="muted">Needs admin permission · deleted for good, no undo</span>
      </div>
      <div className="admin-list">
        {tasks.map((t) => {
          const r = done.get(t.id);
          return (
            <label key={t.id} className={`admin-row ${t.size === 0 ? "off" : ""}`}>
              <input type="checkbox" checked={isOn(t)} disabled={running || t.size === 0}
                onChange={(e) => setPicked((p) => ({ ...p, [t.id]: e.target.checked }))} />
              <span>
                <b>{t.name}</b>
                <span className="muted small"> {t.what}</span>
                <span className="admin-effect small">{t.size === 0 ? "Already clean." : `Afterwards: ${t.effect}`}</span>
                {r && <span className={`small ${r.ok ? "admin-ok" : "admin-bad"}`}>
                  {r.ok ? `✓ ${human(r.freed)} freed${r.skipped ? ` · ${r.skipped} in use, skipped` : ""}` : `Not done: ${r.error}`}</span>}
              </span>
              <span className="admin-size">{t.size != null ? <Size n={t.size} /> : <span className="muted">?</span>}
                {t.note && <span className="win-note">{t.note}</span>}</span>
            </label>
          );
        })}
      </div>
      <div className="admin-foot">
        <span className="muted" role="status">{running ? state.text : `${chosen.length} chosen${known ? ` · ${human(known)}` : ""}`}</span>
        <button className="btn danger-ghost" disabled={running || !chosen.length} onClick={() => onClean(chosen)}>
          {running ? "Working…" : "Clean system files…"}</button>
      </div>
    </div>
  );
}

// Space Windows manages: size + what + how to free it. Here Clenova only empties the Recycle Bin.
function WinSpace({ data, onAction }) {
  if (!data) return <div className="win-section"><div className="empty"><div className="spinner" /> Measuring space Windows manages…</div></div>;
  const items = data.items || [];
  return (
    <div className="win-section">
      <div className="view-head">
        <h2>Space Windows manages</h2>
        <span className="muted">Each card says how to free it safely.</span>
      </div>
      <div className="win-grid">
        {items.map((i) => (
          <div key={i.key} className={`win-card ${i.action ? "actionable" : ""}`}>
            <div className="win-top">
              <b>{i.name}</b>
              <span className="win-size">{i.size != null ? <Size n={i.size} /> : <span className="muted">?</span>}</span>
            </div>
            {i.size_note && <div className="win-note">{i.size_note}</div>}
            <p className="win-what">{i.what}</p>
            <p className="win-how"><b>How to free it: </b><Rich text={i.how} /></p>
            <div className="win-actions">
              {i.action === "empty_bin" && <button className="btn danger-ghost" onClick={() => onAction("empty", i)}>Empty Recycle Bin…</button>}
              {i.tool && <button className="btn ghost" onClick={() => onAction("tool", i)}>↗ {data.tools?.[i.tool] || "Open"}</button>}
              {i.command && <button className="btn ghost" onClick={() => onAction("copy", i)}>⧉ Copy <code>{i.command}</code></button>}
              {i.key === "wsl_disks" && i.paths?.length > 0 &&
                <button className="icon-btn" title="Show in Explorer" onClick={() => onAction("reveal", i)}>↗</button>}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function Space({ s, api }) {
  const [open, setOpen] = useState({});
  const [kids, setKids] = useState({ [s.root]: s.scan.children });
  // items were cleaned or restored: reload the folders that are open
  useEffect(() => {
    let on = true;
    const again = Object.keys(kids).filter((p) => p !== s.root);
    Promise.all(again.map((p) => api.children(p))).then((lists) => on &&
      setKids({ [s.root]: s.scan.children, ...Object.fromEntries(again.map((p, i) => [p, lists[i]])) }));
    return () => { on = false; };
  }, [s.scan.children]); // eslint-disable-line react-hooks/exhaustive-deps
  const total = s.scan.total;
  const toggle = async (n) => {
    if (n.small) return setOpen((o) => ({ ...o, [n.key]: !o[n.key] }));
    if (!n.hasKids) return;
    if (!kids[n.path]) {
      const c = await api.children(n.path);
      setKids((k) => ({ ...k, [n.path]: c }));
    }
    setOpen((o) => ({ ...o, [n.path]: !o[n.path] }));
  };
  const rows = [];
  const walk = (path, depth) => {
    const [big, small] = splitSmall((kids[path] || []).filter((n) => !n.more));
    const rest = (kids[path] || []).filter((n) => n.more);
    const add = (n) => { rows.push({ n, depth }); if (open[n.path]) walk(n.path, depth + 1); };
    big.forEach(add);
    if (small.length) {
      const key = `small:${path}`;
      rows.push({ depth, n: { path: "", key, name: `${small.length} small items under 1 MB`, size: sum(small), more: true, small: true } });
      if (open[key]) small.forEach(add);
    }
    rest.forEach(add);
  };
  walk(s.root, 0);
  return (
    <div className="space">
      <div className="view-head"><h2>Space</h2><span className="muted">Biggest first · click a folder to open it · double-click to show in Explorer</span></div>
      <div className="tree">
        <div className="tree-row root"><Size n={total} /><Bar part={total} whole={total} /><b>📁 {s.scan.tree.name}</b></div>
        {rows.map(({ n, depth }) => (
          <div key={n.path || n.key || `${depth}${n.name}`} className={`tree-row ${n.hasKids || n.small ? "clickable" : ""} ${n.more ? "more" : ""}`}
            style={{ paddingLeft: 14 + depth * 22 }} onClick={() => toggle(n)} onDoubleClick={() => n.path && api.reveal(n.path)}>
            <span className="caret">{n.hasKids || n.small ? (open[n.key || n.path] ? "▾" : "▸") : ""}</span>
            <Size n={n.size} /><Bar part={n.size} whole={total} />
            <span className={n.isDir ? "dir" : "file"}>{n.more ? "" : n.isDir ? "📁 " : "📄 "}{n.name}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ small items + long lists
const SMALL = 1024 ** 2;   // under 1 MB: not worth a row of its own
const PAGE = 200;          // rows drawn at once - thousands of rows make the window slow

// Tiny items are folded into one line. If EVERYTHING is tiny (a small folder), nothing is folded.
function splitSmall(items, sizeOf = (i) => i.size) {
  const big = items.filter((i) => sizeOf(i) >= SMALL);
  const small = items.filter((i) => sizeOf(i) < SMALL);
  return big.length && small.length > 3 ? [big, small] : [items, []];
}

function useLongList(items, { focus, foldable, sizeOf, has = (i, path) => i.path === path }) {
  const [open, setOpen] = useState(false);      // small items unfolded?
  const [limit, setLimit] = useState(PAGE);
  const [big, small] = foldable ? splitSmall(items, sizeOf) : [items, []];
  const all = open ? [...big, ...small] : big;
  useEffect(() => {                             // "show" in the Selected panel: make sure that row is drawn
    if (!focus) return;
    if (small.some((i) => has(i, focus.path))) { setOpen(true); setLimit((l) => Math.max(l, big.length + small.length)); return; }
    const n = all.findIndex((i) => has(i, focus.path));
    if (n >= 0) setLimit((l) => Math.max(l, n + 20));
  }, [focus]);
  return { big, small, open, setOpen, all, rows: all.slice(0, limit), more: () => setLimit((l) => l + PAGE) };
}

function SmallLine({ list, count, size, paths, selected, toggle, noun = "items" }) {
  if (!list.small.length) return null;
  const on = paths.filter((p) => selected.has(p)).length;
  return (
    <div className="small-line">
      <Check on={on > 0 && on === paths.length} partial={on > 0 && on < paths.length} disabled={!paths.length} onChange={(v) => toggle(paths, v)} />
      <span><b>{count.toLocaleString()} small {noun}</b> under 1 MB · {human(size)} in total
        {on > 0 && <span className="accent"> · {on.toLocaleString()} ticked</span>}</span>
      <button className="link" onClick={() => list.setOpen(!list.open)}>{list.open ? "Hide them" : "Show them"}</button>
    </div>
  );
}

function MoreRows({ list, noun = "items" }) {
  if (list.rows.length >= list.all.length) return null;
  return <button className="btn ghost more-rows" onClick={list.more}>
    Showing {list.rows.length.toLocaleString()} of {list.all.length.toLocaleString()} {noun} · show {Math.min(PAGE, list.all.length - list.rows.length)} more</button>;
}

// The same two rules for simple lists (Selected panel, History)
function Folded({ items, fold = true, render }) {
  const list = useLongList(items, { foldable: fold });
  return (
    <>
      {list.rows.map(render)}
      <MoreRows list={list} />
      {list.small.length > 0 && (
        <div className="small-line plain">
          <span>{list.open ? "Including" : "+"} <b>{list.small.length.toLocaleString()} small items</b> under 1 MB · {human(sum(list.small))} in total</span>
          <button className="link" onClick={() => list.setOpen(!list.open)}>{list.open ? "Hide them" : "Show them"}</button>
        </div>
      )}
    </>
  );
}

// ------------------------------------------------------------------ filter
const SIZE_STEPS = [["Any size", 0], ["≥ 1 MB", 1024 ** 2], ["≥ 100 MB", 100 * 1024 ** 2], ["≥ 1 GB", 1024 ** 3]];
const SORTS = [["Biggest first", "size-desc"], ["Smallest first", "size-asc"], ["Name A-Z", "name"], ["Path", "path"]];
const SHOWS = [["All", "all"], ["Selected", "sel"], ["Not selected", "unsel"]];
const EMPTY_FILTER = { kinds: [], min: 0, sort: "size-desc", show: "all" };

function useFilter() {
  const [f, setF] = useState(EMPTY_FILTER);
  const active = (f.kinds.length ? 1 : 0) + (f.min ? 1 : 0) + (f.sort !== "size-desc" ? 1 : 0) + (f.show !== "all" ? 1 : 0);
  return [f, setF, active];
}

function applyFilter(items, f, q, selected, keyOf = (i) => i.path, textOf = (i) => `${i.rel} ${i.kind}`) {
  const out = items.filter((i) =>
    (!q || textOf(i).toLowerCase().includes(q.toLowerCase())) &&
    (!f.kinds.length || f.kinds.includes(i.kind)) &&
    i.size >= f.min &&
    (f.show === "all" || (f.show === "sel") === selected.has(keyOf(i))));
  const name = (i) => (i.rel || i.name || "").split("\\").pop().toLowerCase();
  const cmp = {
    "size-desc": (a, b) => b.size - a.size, "size-asc": (a, b) => a.size - b.size,
    name: (a, b) => name(a).localeCompare(name(b)), path: (a, b) => (a.rel || "").localeCompare(b.rel || ""),
  }[f.sort];
  return [...out].sort(cmp);
}

function FilterButton({ f, setF, active, kinds, showKinds = true, sorts = SORTS, shows = SHOWS, kindLabel = "Kind" }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  useEffect(() => {
    if (!open) return;
    const close = (e) => { if (ref.current && !ref.current.contains(e.target)) setOpen(false); };
    const esc = (e) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", close);
    window.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", close); window.removeEventListener("keydown", esc); };
  }, [open]);
  const toggleKind = (k) => setF({ ...f, kinds: f.kinds.includes(k) ? f.kinds.filter((x) => x !== k) : [...f.kinds, k] });
  return (
    <div className="filter" ref={ref}>
      <button className={`btn ghost filter-btn ${active ? "has" : ""}`} onClick={() => setOpen(!open)}>
        ☰ Filter {active > 0 && <span className="badge">{active}</span>}
      </button>
      {open && (
        <div className="filter-pop">
          {showKinds && kinds.length > 1 && (
            <div className="fgroup"><div className="flabel">{kindLabel}</div>
              <div className="fchips">{kinds.map((k) => (
                <button key={k} className={`fchip ${f.kinds.includes(k) ? "on" : ""}`} onClick={() => toggleKind(k)}>{k}</button>
              ))}</div>
            </div>
          )}
          <div className="fgroup"><div className="flabel">Size</div>
            <div className="fchips">{SIZE_STEPS.map(([l, v]) => (
              <button key={l} className={`fchip ${f.min === v ? "on" : ""}`} onClick={() => setF({ ...f, min: v })}>{l}</button>
            ))}</div>
          </div>
          <div className="fgroup"><div className="flabel">Sort</div>
            <div className="fchips">{sorts.map(([l, v]) => (
              <button key={v} className={`fchip ${f.sort === v ? "on" : ""}`} onClick={() => setF({ ...f, sort: v })}>{l}</button>
            ))}</div>
          </div>
          <div className="fgroup"><div className="flabel">Show</div>
            <div className="fchips">{shows.map(([l, v]) => (
              <button key={v} className={`fchip ${f.show === v ? "on" : ""}`} onClick={() => setF({ ...f, show: v })}>{l}</button>
            ))}</div>
          </div>
          <div className="ffoot">
            <button className="btn ghost small-btn" onClick={() => setF(EMPTY_FILTER)} disabled={!active}>Reset</button>
            <button className="btn primary small-btn" onClick={() => setOpen(false)}>Done</button>
          </div>
        </div>
      )}
    </div>
  );
}

const TITLES = {
  junk: ["Junk", "Rebuildable stuff inside your folder. Ticked: caches, and projects you have not changed for 30 days."],
  installers: ["Installers", "Setup files & archives you already used. Only old installers in Downloads start ticked."],
  system: ["System", "Temp files & app caches outside your folders. Close a browser/app to clean its cache."],
};

function ItemList({ kind, items, selected, toggle, api, waiting, focus }) {
  const [q, setQ] = useState("");
  const [f, setF, active] = useFilter();
  useFocusRow(focus, () => { setQ(""); setF(EMPTY_FILTER); }); // make sure the row isn't filtered out
  const kinds = [...new Set(items.map((i) => i.kind))];
  const shown = applyFilter(items, f, q, selected);
  const list = useLongList(shown, { focus, foldable: !q && !active });
  const free = (arr) => arr.filter((i) => !i.blocked).map((i) => i.path);
  const selectable = free(list.all);
  const onCount = selectable.filter((p) => selected.has(p)).length;
  const [title, sub] = TITLES[kind];
  return (
    <div className="list">
      <div className="view-head">
        <h2>{title}</h2><span className="muted">{sub}</span>
        <div className="head-tools">
          <input className="search" placeholder="Search…" value={q} onChange={(e) => setQ(e.target.value)} />
          <FilterButton f={f} setF={setF} active={active} kinds={kinds} />
        </div>
      </div>
      {(active > 0 || q) && items.length > 0 && (
        <div className="filter-note">Showing {shown.length} of {items.length} · {human(sum(shown))}
          <button className="link" onClick={() => { setF(EMPTY_FILTER); setQ(""); }}>clear</button></div>
      )}
      {waiting ? <div className="empty"><div className="spinner" /> Checking temp & cache folders…</div> :
        !items.length ? <div className="empty">✨ Nothing found here.</div> :
          !shown.length ? <div className="empty">No items match the filter.</div> : (<>
            <SmallLine list={list} count={list.small.length} size={sum(list.small)} paths={free(list.small)} selected={selected} toggle={toggle} />
            <table>
              <thead><tr>
                <th className="c-check"><Check on={onCount > 0 && onCount === selectable.length} partial={onCount > 0 && onCount < selectable.length}
                  onChange={(on) => toggle(selectable, on)} /></th>
                <th className="c-size">Size</th><th>Kind</th><th>Path</th><th>Why it's safe</th><th />
              </tr></thead>
              <tbody>
                {list.rows.map((i) => (
                  <tr key={i.path} data-path={i.path} className={selected.has(i.path) ? "sel" : ""} onClick={() => !i.blocked && toggle([i.path], !selected.has(i.path))}>
                    <td className="c-check">{i.blocked ? <span className="blocked" title={i.blocked}>⊘</span> :
                      <Check on={selected.has(i.path)} onChange={(on) => toggle([i.path], on)} />}</td>
                    <td className="c-size"><Size n={i.size} /></td>
                    <td><span className={`chip k-${i.kind.replace(/\s+/g, "-").toLowerCase()}`}>{i.kind}</span></td>
                    <td className="c-path" title={i.path}>{i.rel}</td>
                    <td className={i.blocked ? "warn-text" : "muted"}>{i.blocked ? `⚠ ${i.blocked}` : i.why}</td>
                    <td><button className="icon-btn" title="Show in Explorer" onClick={(e) => { e.stopPropagation(); api.reveal(i.path); }}>↗</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
            <MoreRows list={list} />
          </>)}
    </div>
  );
}

function Dupes({ s, selected, toggle, api, focus }) {
  const [q, setQ] = useState("");
  const [f, setF, active] = useFilter();
  useFocusRow(focus, () => { setQ(""); setF(EMPTY_FILTER); });
  const groups = s.dupes.map((g, n) => ({ ...g, n: n + 1, rel: g.files.map((x) => x.rel).join(" "), kind: "" }))
    .filter((g) => (!q || g.rel.toLowerCase().includes(q.toLowerCase())) && g.size >= f.min &&
      (f.show === "all" || (f.show === "sel") === g.files.some((x) => selected.has(x.path))));
  const sorted = [...groups].sort({
    "size-desc": (a, b) => b.wasted - a.wasted, "size-asc": (a, b) => a.wasted - b.wasted,
    name: (a, b) => a.files[0].rel.split("\\").pop().localeCompare(b.files[0].rel.split("\\").pop()),
    path: (a, b) => a.files[0].rel.localeCompare(b.files[0].rel),
  }[f.sort]);
  const list = useLongList(sorted, { focus, foldable: !q && !active, sizeOf: (g) => g.wasted,
    has: (g, path) => g.files.some((x) => x.path === path) });
  const copies = (arr) => arr.flatMap((g) => g.files.filter((x) => !x.keep).map((x) => x.path));
  const allCopies = copies(list.all);
  const onCount = allCopies.filter((p) => selected.has(p)).length;
  return (
    <div className="list">
      <div className="view-head"><h2>Duplicates</h2>
        <span className="muted">{s.dupesDone ? `Nothing is pre-selected. One copy is always kept.${s.dupeStats?.minSize > 1024 ? ` Big scan: files under ${human(s.dupeStats.minSize)} were not compared.` : ""}`
          : `Searching… ${s.dupeProgress?.text || ""}`}</span>
        <div className="head-tools">
          <input className="search" placeholder="Search…" value={q} onChange={(e) => setQ(e.target.value)} />
          <FilterButton f={f} setF={setF} active={active} kinds={[]} showKinds={false}
            sorts={[["Most wasted", "size-desc"], ["Least wasted", "size-asc"], ["Name A-Z", "name"], ["Path", "path"]]}
            shows={[["All groups", "all"], ["With selection", "sel"], ["Untouched", "unsel"]]} />
        </div>
      </div>
      {allCopies.length > 0 && (
        <div className="bulk">
          <Check on={onCount > 0 && onCount === allCopies.length} partial={onCount > 0 && onCount < allCopies.length}
            onChange={(on) => toggle(allCopies, on)} />
          <span>Tick every extra copy shown ({allCopies.length}) - the KEEP copy always stays</span>
        </div>
      )}
      {!s.dupes.length ? <div className="empty">{s.dupesDone ? "✨ No duplicates found." : <><div className="spinner" /> Comparing files…</>}</div> :
        !sorted.length ? <div className="empty">No groups match the filter.</div> : (<>
          <SmallLine list={list} count={list.small.length} size={sum(list.small, (g) => g.wasted)} paths={copies(list.small)}
            selected={selected} toggle={toggle} noun="groups" />
          <div className="groups">
            {list.rows.map((g) => (
              <div key={g.id} className="group">
                <div className="group-head"><b>#{g.n}</b> <Size n={g.size} /> × {g.files.length}
                  <span className="muted"> · {human(g.wasted)} wasted</span></div>
                {g.files.map((x) => (
                  <div key={x.path} data-path={x.path} className={`group-row ${x.keep ? "keep" : ""} ${selected.has(x.path) ? "sel" : ""}`}
                    onClick={() => !x.keep && toggle([x.path], !selected.has(x.path))}>
                    {x.keep ? <span className="shield">🛡</span> : <Check on={selected.has(x.path)} onChange={(on) => toggle([x.path], on)} />}
                    <span className={`tag ${x.keep ? "tag-keep" : "tag-copy"}`} title={x.keep ? "Clenova keeps the oldest file of the group. It may not be the one you use - look at the path." : "Same content as the KEEP file (checked with SHA-256)"}>{x.keep ? "KEEP" : "EXTRA"}</span>
                    <span className="c-path" title={x.path}>{x.rel}</span>
                    <button className="icon-btn" title="Show in Explorer" onClick={(e) => { e.stopPropagation(); api.reveal(x.path); }}>↗</button>
                  </div>
                ))}
              </div>
            ))}
          </div>
          <MoreRows list={list} noun="groups" />
        </>)}
    </div>
  );
}

// The same C as the exe icon (packaging/make_icon.py). Its colours stay the same in every theme.
function Logo({ className }) {
  return (
    <svg className={className} viewBox="17 17 66 66" aria-hidden="true">
      <defs>
        <linearGradient id="clenova-c" gradientUnits="userSpaceOnUse" x1="50" y1="74" x2="50" y2="26">
          <stop offset="0" stopColor="#00E5FF" /><stop offset=".5" stopColor="#7B5CFF" /><stop offset="1" stopColor="#FF2E97" />
        </linearGradient>
      </defs>
      <path d="M65.9 69 A24.75 24.75 0 1 1 69 34.1" fill="none" stroke="url(#clenova-c)" strokeWidth="10.5" strokeLinecap="round" />
      <circle cx="50" cy="50" r="7" fill="#F4EEFF" />
    </svg>
  );
}

// ------------------------------------------------------------------ history
const STATE_LABEL = {
  in_bin: ["In Recycle Bin", "s-bin"], in_vault: ["In vault", "s-vault"], restored: ["Restored", "s-restored"],
  deleted: ["Deleted for good", "s-deleted"], gone: ["Removed outside Clenova", "s-gone"],
  partial: ["Partly deleted", "s-deleted"],
};
const stateText = (i) => i.method === "admin" ? ["System cleanup: deleted for good, can't be restored", i.skipped > 0 && `${i.skipped.toLocaleString()} in use, skipped`, i.note].filter(Boolean).join(" · ") : ({
  in_bin: "in the Recycle Bin, still uses disk space", in_vault: "in the vault, still uses disk space",
  restored: i.old ? "old record: it was put back then, and has been cleaned or removed since" : "put back in its place",
  deleted: i.old ? "old record: the same item was cleaned again later" : i.there ? "that copy is gone; an app has made a new one since" : "space is free; only this line is left", gone: "only this line is left",
  partial: "the delete stopped half way - can't be restored, delete it again to free the rest",
}[i.state]);
const HSHOWS = [["Still here", "open"], ["Restored", "restored"], ["Deleted", "deleted"], ["All records", "all"]];

function History({ data, purging, onUndo, onRestore, onPurge, onCheck, onForget }) {
  const [sel, setSel] = useState(new Set());   // "opId:index"
  const [show, setShow] = useState("open");
  const [q, setQ] = useState("");
  const [collapsed, setCollapsed] = useState({});
  const [checking, setChecking] = useState(false);
  const [checkedAt, setCheckedAt] = useState(null);
  const check = async () => {
    setChecking(true);
    try { await onCheck(); setCheckedAt(new Date()); } finally { setChecking(false); }
  };
  useEffect(() => { setCollapsed({}); }, [show, q]); // a tab/search change re-opens matching groups
  const k = (key) => `${key[0]}:${key[1]}`;
  const allItems = data.ops.flatMap((o) => o.items);
  const byKey = new Map(allItems.map((i) => [k(i.key), i]));

  // drop selections that are no longer restorable (after restore / delete / refresh)
  useEffect(() => {
    setSel((cur) => new Set([...cur].filter((x) => byKey.get(x)?.open)));
  }, [data]); // eslint-disable-line react-hooks/exhaustive-deps

  // One line per file, with its present state. Older lines of the same file are only in "All records".
  const match = (i) => (!q || i.path.toLowerCase().includes(q.toLowerCase())) &&
    (show === "all" || (show === "open" ? i.open : i.old ? false : i.state === show || (show === "deleted" && i.state === "gone")));
  const ops = data.ops.map((o) => ({ ...o, shown: o.items.filter(match) })).filter((o) => o.shown.length);
  const chosen = [...sel].map((x) => byKey.get(x)).filter(Boolean);
  const chosenSize = sum(chosen);
  const setMany = (items, on) => setSel((cur) => {
    const n = new Set(cur);
    items.filter((i) => i.open).forEach((i) => (on ? n.add(k(i.key)) : n.delete(k(i.key))));
    return n;
  });
  const chosenLive = chosen.filter((i) => i.live);
  const counts = { open: 0, restored: 0, deleted: 0 };
  allItems.forEach((i) => { if (i.open) counts.open++; else if (i.old) return; else if (i.state === "restored") counts.restored++; else counts.deleted++; });

  return (
    <div className="list history">
      <div className="view-head">
        <h2>History</h2><span className="muted" title="Status is checked on disk each time you open History">What Clenova cleaned, and where it is now</span>
        <div className="head-tools">
          <input className="search" placeholder="Search…" value={q} onChange={(e) => setQ(e.target.value)} />
          {checkedAt && !checking && (
            <span className="checked muted small">✓ checked {checkedAt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}</span>
          )}
          <button className={`btn ghost ${checking ? "busy" : ""}`} onClick={check} disabled={checking}
            title="Look at the Recycle Bin / vault again">
            {checking ? <><span className="spinner tiny" /> Checking…</> : "⟳ Check again"}
          </button>
        </div>
      </div>

      <div className="hstats">
        <div><span className="muted small">♻ In Recycle Bin</span><b>{human(data.binSize || 0)}</b><span className="muted small">restorable · frees space when the bin is emptied</span></div>
        <div><span className="muted small">🔒 In vault</span><b>{human(data.vaultSize || 0)}</b><span className="muted small">restorable · frees space when deleted for good</span></div>
        <div><span className="muted small">Restored</span><b>{counts.restored}</b><span className="muted small">item(s) put back</span></div>
        <div><span className="muted small">Deleted / gone</span><b>{counts.deleted}</b><span className="muted small">item(s) - cannot come back</span></div>
      </div>

      <div className="htoolbar">
        <div className="seg">
          {HSHOWS.map(([l, v]) => (
            <button key={v} className={show === v ? "on" : ""} onClick={() => setShow(v)}>
              {l}{v !== "all" && counts[v] ? ` (${counts[v].toLocaleString()})` : ""}
            </button>
          ))}
        </div>
        <div className="actions">
          {purging ? <span className="muted"><span className="spinner tiny" /> Deleting for good…{purging.total ? ` ${Math.round((100 * purging.done) / purging.total)}%` : ""}</span> : chosen.length > 0 ? (
            <>
              <span className="muted">{chosen.length} selected · {human(chosenSize)}</span>
              <button className="btn ghost" onClick={() => setSel(new Set())}>Clear</button>
              <button className="btn primary" disabled={!chosenLive.length} onClick={() => onRestore(chosenLive.map((i) => i.key))}>↺ Restore selected</button>
              <button className="btn danger" onClick={() => onPurge(chosen.map((i) => i.key), chosenSize)}>Delete selected for good</button>
            </>
          ) : <>
            {data.canUndo && <button className="btn ghost" onClick={onUndo}>↺ Undo last clean</button>}
            {show !== "open" && counts.restored + counts.deleted > 0 && <button className="btn ghost" onClick={onForget}
              title="Removes finished lines from this list. No file is touched.">Clear old records</button>}
          </>}
        </div>
      </div>

      {!data.ops.length ? <div className="empty">No cleans yet.</div> :
        !ops.length ? <div className="empty">{show === "open" && !q ? "Nothing is waiting: every cleaned item was either restored or deleted for good." : "Nothing matches."}</div> : ops.map((o) => {
          const live = o.shown.filter((i) => i.open);
          const on = live.filter((i) => sel.has(k(i.key))).length;
          // finished cleans fold up only in the plain "Everything" view; any tab/search shows the matches
          const isCollapsed = collapsed[o.id] ?? (show === "all" && !q && o.openCount === 0);
          return (
            <div key={o.id} className={`hop ${o.openCount ? "" : "done"}`}>
              <div className="hop-head" onClick={() => setCollapsed({ ...collapsed, [o.id]: !isCollapsed })}>
                {live.length > 0 ? <Check on={on > 0 && on === live.length} partial={on > 0 && on < live.length} onChange={(v) => setMany(live, v)} />
                  : <span className="check-space" />}
                <span className="caret">{isCollapsed ? "▸" : "▾"}</span>
                <b>{ago(o.time)}</b>
                <span className="muted ellipsis">{o.label.replace(/^clean /, "")}</span>
                <span className="hop-meta">{o.shown.length.toLocaleString()}{o.shown.length < o.count ? ` of ${o.count.toLocaleString()}` : ""} item(s) · <Size n={sum(o.shown)} /></span>
                <span className={`state s-${o.state}`}>{o.liveCount ? `${o.liveCount} can be restored` : o.openCount ? "delete again" : "done"}</span>
              </div>
              {!isCollapsed && <Folded items={o.shown} fold={show === "all" && !q} render={(i) => {
                const [label, cls] = STATE_LABEL[i.state] || [i.state, ""];
                const key = k(i.key);
                return (
                  <div key={key} className={`hitem ${sel.has(key) ? "sel" : ""} ${i.open ? "" : "dead"}`}
                    onClick={() => i.open && setMany([i], !sel.has(key))}>
                    {i.open ? <Check on={sel.has(key)} onChange={(v) => setMany([i], v)} /> : <span className="check-space" />}
                    <span className="hname"><span>{i.method === "admin" ? "⚙" : i.isDir ? "📁" : "📄"} <b>{i.name}</b></span>
                      {i.method !== "admin" && <span className="c-path muted">{i.path}</span>}
                      <span className="muted small">{stateText(i)}</span></span>
                    <Size n={i.size} />
                    <span className="hwhere muted">{i.method === "admin" ? "✕ permanent" : i.method === "recycle" ? "♻ bin" : "🔒 vault"}</span>
                    <span className={`state ${cls}`}>{label}</span>
                    {i.conflict && <span className="warn-text small" title="Restore will skip it">⚠ a new copy exists there</span>}
                  </div>
                );
              }} />}
            </div>
          );
        })}
    </div>
  );
}

function Modal({ title, children, onYes, onNo, yes = "Yes", danger }) {
  useEffect(() => {
    const key = (e) => { if (e.key === "Escape") onNo(); if (e.key === "Enter" && !danger) onYes(); };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onYes, onNo, danger]);
  return (
    <div className="modal-back" onClick={onNo}>
      <div className={`modal ${danger ? "danger" : ""}`} onClick={(e) => e.stopPropagation()}>
        <h3>{title}</h3>
        {children}
        <div className="modal-actions">
          <button className="btn ghost" onClick={onNo}>Cancel</button>
          <button className={`btn ${danger ? "danger" : "primary"}`} onClick={onYes}>{yes}</button>
        </div>
      </div>
    </div>
  );
}

// After a clean the space is not free yet - say so, and offer it. Esc / Enter / click outside = later.
function FreeUp({ result, free, drive, onNow, onLater }) {
  useEffect(() => {
    const key = (e) => { if (e.key === "Escape" || e.key === "Enter") { e.preventDefault(); onLater(); } };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onLater]);
  const where = result.vault && result.bin ? "the vault and the Recycle Bin" : result.vault ? "the Clenova vault" : "the Recycle Bin";
  return (
    <div className="modal-back" onClick={onLater}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <h3>Cleaned. The space is not free yet</h3>
        <p className="big-line"><b>{result.count.toLocaleString()}</b> item(s) · <b className="accent">{human(result.size)}</b> now in {where}</p>
        <p>You can still restore everything, so it still uses your disk{free != null ? <> - <b>{human(free)}</b> free on {drive}</> : null}.</p>
        <p className="muted">Need the space now? Delete these items for good. They can't be restored after that. Nothing else in the vault or Recycle Bin is touched.</p>
        <div className="modal-actions">
          <button className="btn danger-ghost" onClick={onNow}>Free the space now…</button>
          <button className="btn primary" autoFocus onClick={onLater}>Later (keep undo)</button>
        </div>
      </div>
    </div>
  );
}

function ConfirmClean({ plan, onYes, onNo }) {
  return (
    <Modal title="Clean these items?" onYes={onYes} onNo={onNo} yes={`Clean ${human(plan.size)}`}>
      <p className="big-line"><b>{plan.count}</b> item(s) · <b className="accent">{human(plan.size)}</b></p>
      <p className="muted">from {Object.entries(plan.tabs).map(([tab, t]) => `${tab} ${t.count} (${human(t.size)})`).join("  ·  ")}</p>
      <div className="dest">
        {plan.bin.count > 0 && <div><span>♻</span><b>{plan.bin.count}</b> → Recycle Bin <span className="muted">({human(plan.bin.size)})</span></div>}
        {plan.vault.count > 0 && <div><span>🔒</span><b>{plan.vault.count}</b> → Clenova vault <span className="muted">({human(plan.vault.size)}) · {plan.vault.reasons.join("; ")}</span></div>}
      </div>
      {plan.held?.length > 0 && <p className="warn-text">{plan.held.length} item(s) will stay: every other copy of that file is selected too, and one is always kept.</p>}
      <p>You can restore any of them later from <b>History</b>.</p>
      <p className="muted small">Each item is re-checked first - anything changed since the scan is skipped.</p>
    </Modal>
  );
}
