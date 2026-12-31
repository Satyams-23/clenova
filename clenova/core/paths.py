"""Windows refuses normal paths of 260+ characters (folders: 248+) unless the PC has long paths switched on.
Deep node_modules go over that easily. The \\\\?\\ form has no such limit, so disk calls go through here.
Everywhere else (lists, history) paths stay in their normal, readable form."""
from __future__ import annotations

import os

LIMIT = 240


def long_path(path: str) -> str:
    if os.name != "nt" or len(path) < LIMIT or path.startswith("\\\\?\\"):
        return path
    path = os.path.abspath(path)
    return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path
