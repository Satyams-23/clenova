import re

_UNITS = ["B", "KB", "MB", "GB", "TB"]
_FACTOR = {"B": 1, "K": 1024, "KB": 1024, "M": 1024**2, "MB": 1024**2,
           "G": 1024**3, "GB": 1024**3, "T": 1024**4, "TB": 1024**4}


def human(n: int) -> str:
    size = float(n)
    for unit in _UNITS:
        if size < 1024 or unit == _UNITS[-1]:
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


def parse_size(text: str) -> int:
    """'1MB' -> 1048576, '500k' -> 512000, '42' -> 42."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([a-zA-Z]*)\s*", text)
    if not m:
        raise ValueError(f"bad size: {text!r}")
    unit = m.group(2).upper() or "B"
    if unit not in _FACTOR:
        raise ValueError(f"bad unit in size: {text!r}")
    return int(float(m.group(1)) * _FACTOR[unit])
