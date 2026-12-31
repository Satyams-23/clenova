const UNITS = ["B", "KB", "MB", "GB", "TB"];

export function human(n) {
  let size = n;
  for (const u of UNITS) {
    if (size < 1024 || u === "TB") return u === "B" ? `${Math.round(size)} B` : `${size.toFixed(1)} ${u}`;
    size /= 1024;
  }
  return `${n} B`;
}

// size tier -> CSS class (GB shouts, MB speaks, KB whispers)
export function tier(n) {
  if (n >= 1024 ** 3) return "t-gb";
  if (n >= 100 * 1024 ** 2) return "t-big";
  if (n >= 1024 ** 2) return "t-mb";
  if (n >= 1024) return "t-kb";
  return "t-b";
}

export function ago(ts) {
  const s = Date.now() / 1000 - ts;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(ts * 1000).toLocaleDateString();
}

export const sum = (arr, f = (x) => x.size) => arr.reduce((a, x) => a + f(x), 0);
