import React from "react";

const Section = ({ title, children }) => <div className="guide-sec"><h3>{title}</h3>{children}</div>;

export default function Guide({ version, onSite }) {
  return (
    <div className="guide">
      <div className="view-head"><h2>Guide</h2><span className="muted">How Clenova works, in 2 minutes</span></div>

      <Section title="1 · Scan">
        <p>Click the folder button at the top (or a place like <b>Downloads</b> on the start screen).
          Results arrive in stages - you don't have to wait for everything:</p>
        <ol>
          <li><b>Space, Junk, Installers</b> - right after the scan (seconds).</li>
          <li><b>System</b> - Windows temp files and app caches, a moment later.</li>
          <li><b>Duplicates</b> - group by group while files are compared (can take minutes on big drives).</li>
        </ol>
      </Section>

      <Section title="2 · Pick">
        <ul>
          <li><b>Junk</b>: node_modules, __pycache__, .next, build output, Thumbs.db. Caches start ticked. A project's folders start ticked only if you have not changed the project for 30 days (and node_modules only with a lockfile).</li>
          <li><b>Installers</b>: setup files, .msi, disk images, archives. Only installers sitting directly in Downloads for 90+ days start ticked. A plain .exe is never ticked - it may be a portable app you use.</li>
          <li><b>Duplicates</b>: nothing is ticked. The copy marked <span className="tag tag-keep">KEEP</span> can never be selected.</li>
          <li><b>System</b>: if a browser or app is open, its cache shows ⊘ - close the app and come back to this tab: it is checked again. Caches of apps Clenova found on its own start unticked. Below the list, <b>System cleanup</b> removes update files, Windows temp and crash dumps - it needs your permission (admin) and <b>can't be undone</b>. At the bottom, <b>Space Windows manages</b> shows the Recycle Bin, update files, hibernation file and more - with the safe way to free each.</li>
          <li><b>Space</b>: browse what is big. Double-click any row to show it in Explorer.</li>
        </ul>
      </Section>

      <Section title="3 · Clean">
        <p>Press <b>Clean selected</b>. The dialog shows which tabs the items come from and where each goes:</p>
        <ul>
          <li><b>♻ Recycle Bin</b> - normal items. You can also restore them from Windows.</li>
          <li><b>🔒 Clenova vault</b> - only when the Recycle Bin would be risky or slow: USB/network drives,
            items bigger than 5% of the drive, folders with 5,000+ files. Moving to the vault is instant.</li>
        </ul>
        <p>Before anything moves, every item is checked again. If it changed since the scan, it is skipped.</p>
      </Section>

      <Section title="4 · Undo">
        <p><b>Undo last</b> puts the last clean back - from the Recycle Bin or the vault. Undo never overwrites a new file
          that appeared in the same place.</p>
      </Section>

      <Section title="5 · Free the space">
        <p>Recycle Bin items free space when you empty the Recycle Bin in Windows.
          Vault items free space when you press <b>Free the space now</b> after a clean, or <b>Delete for good</b> in History. That is the only permanent delete, and it always asks.</p>
      </Section>

      <Section title="Never touched">
        <p>Drive roots, Windows, Program Files, your home folder and its Desktop / Documents / Downloads folders themselves,
          and anything on your keep list (<code>%USERPROFILE%\.clenova\config.json</code>).</p>
      </Section>

      <Section title="Prefer the terminal?">
        <p>The same engine ships as <code>clenova.exe</code>: <code>clenova ui D:\Projects</code> for the terminal app,
          or <code>clenova --help</code> for every command. See GUIDE.md.</p>
      </Section>

      <Section title="About">
        <p>Clenova {version} · made by <b>Confuse Coder</b> · <button className="link" style={{ margin: 0, padding: 0 }} onClick={onSite}>www.confuse-coder.site</button></p>
        <p>The link opens in your own browser. Clenova has no account and no upload: your file names never leave this PC.</p>
      </Section>
    </div>
  );
}
