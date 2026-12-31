"""Start the Clenova desktop window.

    ClenovaApp.exe                     open the app
    ClenovaApp.exe --selftest out.json [FOLDER]
        open hidden, check UI + Python bridge (and a full scan of FOLDER), write result, quit
"""
from __future__ import annotations

import json
import os
import sys
import time

import webview

from clenova.desktop.api import Api


def ui_path() -> str:
    base = getattr(sys, "_MEIPASS", None)  # inside a PyInstaller .exe
    if base:
        return os.path.join(base, "clenova", "desktop", "dist", "index.html")
    return os.path.join(os.path.dirname(__file__), "dist", "index.html")


def _selftest(window, out: str, scan_path: str | None) -> None:
    report = {"ok": False}
    try:
        for _ in range(100):  # up to 20 s for the page + bridge
            if window.evaluate_js("!!(window.__clenovaReady && window.__clenovaInfo)"):
                break
            time.sleep(0.2)
        report["ui"] = window.evaluate_js("document.querySelector('.brand') ? document.querySelector('.brand').innerText : null")
        report["info"] = window.evaluate_js("window.__clenovaInfo || null")
        report["ok"] = bool(report["ui"] and report["info"] and report["info"].get("version"))
        if scan_path:  # full round trip: JS -> Python scan thread -> events -> React
            full = os.environ.get("CLENOVA_SELFTEST_SYSTEM") == "1"   # also temp/caches + space Windows manages
            window.evaluate_js(f"window.pywebview.api.start_scan({json.dumps(scan_path)}, {{system: {json.dumps(full)}}})")
            need = ("dupes_done", "system", "winspace") if full else ("dupes_done",)
            for _ in range(600):
                counts = window.evaluate_js("window.__clenovaEventCounts") or {}
                if all(counts.get(k) for k in need) or counts.get("error"):
                    break
                time.sleep(0.2)
            report["events"] = counts
            report["overview"] = window.evaluate_js(
                "document.querySelector('.hero-num') ? document.querySelector('.hero-num').innerText : null")
            report["ok"] = report["ok"] and bool(counts.get("scan") and report["overview"]) \
                and all(counts.get(k) for k in need)
            if full:
                report["winStrip"] = window.evaluate_js(
                    "document.querySelector('.win-strip') ? document.querySelector('.win-strip').innerText : null")
    except Exception as e:
        report["error"] = repr(e)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    window.destroy()


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    api = Api()
    path = ui_path()
    if not os.path.exists(path):
        raise SystemExit(f"UI not built: {path}\nRun: cd clenova/desktop/web && npm install && npm run build")
    selftest = argv[1] if len(argv) >= 2 and argv[0] == "--selftest" else None
    scan_path = argv[2] if selftest and len(argv) >= 3 else None
    window = webview.create_window(
        "Clenova", url=path, js_api=api, width=1320, height=860, min_size=(980, 640),
        background_color="#0A0614", hidden=bool(selftest),
    )
    api._window = window
    if selftest:
        webview.start(_selftest, (window, selftest, scan_path))
    else:
        webview.start()


if __name__ == "__main__":
    main()
