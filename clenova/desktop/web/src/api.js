// Talks to Python through pywebview. Outside the app (browser preview), a mock with demo data is used.
import { createMock } from "./mock.js";

let listeners = [];
window.__clenovaEventCounts = {}; // read by `ClenovaApp.exe --selftest` to prove events arrive
window.clenovaEvent = (ev) => {
  window.__clenovaEventCounts[ev.type] = (window.__clenovaEventCounts[ev.type] || 0) + 1;
  listeners.forEach((fn) => fn(ev));
};
export const onEvent = (fn) => {
  listeners.push(fn);
  return () => (listeners = listeners.filter((f) => f !== fn));
};

// pywebview creates `window.pywebview.api` first and attaches the Python methods a moment later.
// Wait for an actual method, not just the object - otherwise startup can race and silently fail.
const bridgeReady = () => typeof window.pywebview?.api?.get_info === "function";

function waitForBridge(timeoutMs = 4000) {
  return new Promise((resolve) => {
    if (bridgeReady()) return resolve(window.pywebview.api);
    const start = Date.now();
    const poll = setInterval(() => {
      if (bridgeReady()) { clearInterval(poll); resolve(window.pywebview.api); }
      else if (!window.pywebview && Date.now() - start > timeoutMs) { clearInterval(poll); resolve(null); } // plain browser
      else if (Date.now() - start > 4 * timeoutMs) { clearInterval(poll); resolve(null); }
    }, 50);
  });
}

let apiPromise = null;
export function getApi() {
  if (!apiPromise) {
    apiPromise = waitForBridge().then((real) => real || createMock((ev) => window.clenovaEvent(ev)));
  }
  return apiPromise;
}

export const isMock = () => !bridgeReady();
