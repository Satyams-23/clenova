"""The faster scan must find the same things, and stop when asked."""
import os
import threading
import time

import pytest

from clenova.core import find_duplicates, find_junk, no_dupe_zones, scan
from conftest import write


def test_threads_give_the_same_result(tree):
    one, many = scan(tree, workers=1), scan(tree, workers=8)
    assert set(one.files) == set(many.files)
    assert one.dir_sizes == many.dir_sizes and one.dir_counts == many.dir_counts
    assert many.dir_sizes[tree] == sum(f.size for f in many.files)


def test_cancel_stops_the_scan_and_its_threads(tmp_path, monkeypatch):
    for n in range(40):
        write(tmp_path / str(n) / "f.bin", b"x")
    from clenova.core import scanner
    real = scanner._read_folder
    monkeypatch.setattr(scanner, "_read_folder", lambda *a: (time.sleep(0.05), real(*a))[1])
    before = threading.active_count()

    def stop(files, size):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        scan(str(tmp_path), on_progress=stop, workers=4)
    end = time.time() + 5
    while threading.active_count() > before and time.time() < end:
        time.sleep(0.02)
    assert threading.active_count() <= before


def test_no_duplicates_from_junk_folders(tmp_path):
    body = os.urandom(5000)
    write(tmp_path / "app" / "package.json", "{}")
    write(tmp_path / "app" / "node_modules" / "a" / "logo.png", body)
    write(tmp_path / "pics" / "logo.png", body)
    write(tmp_path / "pics" / "logo copy.png", body)
    r = scan(str(tmp_path))
    groups, _ = find_duplicates(r.files, skip=no_dupe_zones(find_junk(r)))
    assert [sorted(os.path.basename(f.path) for f in g.files) for g in groups] == [["logo copy.png", "logo.png"]]


def test_biggest_duplicates_come_first(tmp_path):
    for size in (2000, 90_000, 9000):
        body = os.urandom(size)
        write(tmp_path / f"{size}-a", body)
        write(tmp_path / f"{size}-b", body)
    order = []
    find_duplicates(scan(str(tmp_path)).files, on_group=lambda g: order.append(g.size))
    assert order == [90_000, 9000, 2000]
