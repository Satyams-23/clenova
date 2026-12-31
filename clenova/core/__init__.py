"""Clenova core engine. No printing, no prompts - UI layers (CLI, desktop app) sit on top."""

from clenova.core.models import FileInfo, ScanResult, Target
from clenova.core.scanner import scan
from clenova.core.duplicates import auto_min_size, find_duplicates, no_dupe_zones, DuplicateGroup, DupeStats
from clenova.core.junk import find_junk, JunkItem
from clenova.core.installers import find_installers, InstallerItem
from clenova.core.systemjunk import find_system_junk, SystemItem
from clenova.core.vault import Vault, Operation
from clenova.core.sizes import human, parse_size

__all__ = [
    "FileInfo", "ScanResult", "Target", "scan",
    "auto_min_size", "find_duplicates", "no_dupe_zones", "DuplicateGroup", "DupeStats",
    "find_junk", "JunkItem", "find_installers", "InstallerItem",
    "find_system_junk", "SystemItem",
    "Vault", "Operation", "human", "parse_size",
]
