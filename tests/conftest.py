import os

import pytest


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Every test gets its own Clenova home, never the real ~/.clenova."""
    home = tmp_path / "_clenova_home"
    monkeypatch.setenv("CLENOVA_HOME", str(home))
    return home


class FakeBin:
    """Stands in for the Windows Recycle Bin so tests never touch the real one."""

    def __init__(self, root):
        self.root = root
        self.entries = {}  # original -> (data_path, info_path)
        os.makedirs(root, exist_ok=True)

    def recycle(self, path):
        from clenova.core.recyclebin import BinEntry
        n = len(os.listdir(self.root))
        data = os.path.join(self.root, f"$R{n:04d}")
        info = os.path.join(self.root, f"$I{n:04d}")
        os.rename(path, data)
        open(info, "w").write(path)
        self.entries[os.path.abspath(path)] = (data, info)
        return BinEntry(path, data, info, 0)

    def recycle_many(self, paths):
        out = {}
        for p in paths:
            try:
                out[p] = self.recycle(p)
            except OSError as e:
                out[p] = e
        return out

    def find(self, original, not_before=0):
        from clenova.core.recyclebin import BinEntry
        hit = self.entries.get(os.path.abspath(original))
        return BinEntry(original, *hit, 0) if hit and os.path.exists(hit[0]) else None


@pytest.fixture(autouse=True)
def fake_bin(tmp_path, monkeypatch, request):
    if "real_bin" in request.keywords:
        return None
    fb = FakeBin(str(tmp_path / "_fake_bin"))
    monkeypatch.setattr("clenova.core.recyclebin.recycle", fb.recycle)
    monkeypatch.setattr("clenova.core.recyclebin.recycle_many", fb.recycle_many)
    monkeypatch.setattr("clenova.core.recyclebin.find", fb.find)
    monkeypatch.setattr("clenova.core.recyclebin.supported", lambda: True)
    monkeypatch.setattr("clenova.core.recyclebin.drive_kind", lambda p: "fixed")
    return fb


def write(path, data: bytes | str = b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    with open(path, mode) as f:
        f.write(data)
    return str(path)


@pytest.fixture
def tree(tmp_path):
    """A small fake disk:
    root/
      photos/a.jpg (100 KB, random-ish)   photos/copy/a.jpg (same bytes)
      photos/b.jpg (100 KB, same size, different END bytes)
      app/package.json  app/node_modules/lib/index.js  app/node_modules/x/node_modules/y.js
      app/src/build/keep.txt   (no project marker next to this build -> not junk)
      py/pyproject.toml  py/__pycache__/m.pyc  py/build/out.bin
      Thumbs.db
    """
    root = tmp_path / "root"
    body = os.urandom(100 * 1024)
    write(root / "photos" / "a.jpg", body)
    write(root / "photos" / "copy" / "a.jpg", body)
    write(root / "photos" / "b.jpg", body[:-10] + b"0123456789")
    write(root / "app" / "package.json", "{}")
    write(root / "app" / "node_modules" / "lib" / "index.js", b"j" * 5000)
    write(root / "app" / "node_modules" / "x" / "node_modules" / "y.js", b"y" * 3000)
    write(root / "app" / "src" / "build" / "keep.txt", "my real work")
    write(root / "py" / "pyproject.toml", "")
    write(root / "py" / "__pycache__" / "m.pyc", b"c" * 2000)
    write(root / "py" / "build" / "out.bin", b"b" * 4000)
    write(root / "Thumbs.db", b"t" * 100)
    return str(root)
