"""Check that Session Memory can run here. Changes nothing except creating an empty data folder."""
import argparse
import importlib.metadata
import os
import sqlite3
import sys
from pathlib import Path


def checks(root=None, vault=None):
    yield sys.version_info >= (3, 11), f"Python {sys.version.split()[0]} at {sys.executable}", "Use Python 3.11 or newer."
    for package, least in (("mcp", (2, 3)), ("typing_extensions", (4,)), ("PyYAML", (6,))):
        try:
            version = importlib.metadata.version(package)
            parts = tuple(int(x) for x in version.split(".")[:2] if x.isdigit())
            good = parts >= least and (package != "mcp" or parts < (3,))
        except importlib.metadata.PackageNotFoundError:
            version, good = "missing", False
        yield good, f"{package} {version}", f'Run: "{sys.executable}" -m pip install "mcp>=2.3,<3" typing_extensions pyyaml'
    from memory import home
    folder = home(root)
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        good = os.access(folder, os.W_OK)
    except OSError:
        good = False
    yield good, f"Data folder {folder}", "Set SESSION_MEMORY_HOME to a folder you can write to."
    synced = [x for x in ("OneDrive", "Dropbox", "Google Drive", "iCloud", "Mobile Documents") if x.lower() in str(folder).lower()]
    yield not synced, "Data folder is not in a synced folder", "Move it: sync tools can corrupt a live database."
    yield sqlite3.sqlite_version_info >= (3, 24), f"SQLite {sqlite3.sqlite_version}", "Use a newer Python build."
    if vault:
        yield (Path(vault) / ".obsidian").is_dir(), f"Obsidian vault {vault}", "Choose the folder that contains .obsidian."


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault")
    parser.add_argument("--root")
    args = parser.parse_args()
    failed = 0
    for good, what, fix in checks(args.root, args.vault):
        print(("ok    " if good else "FIX   ") + what + ("" if good else "\n      " + fix))
        failed += not good
    print("\nReady." if not failed else f"\n{failed} to fix.")
    raise SystemExit(bool(failed))
