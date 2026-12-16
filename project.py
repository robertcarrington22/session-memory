"""Which memory belongs to the project we were started in.

Names live in the user's own data folder, never in the project, so a cloned repository cannot point
itself at another project's memory. All worktrees of one repository share a workspace.
"""
import argparse
import os
import re
import sqlite3
import subprocess
from pathlib import Path

from memory import checked, home


def setting(name):
    """A plugin option or environment variable. Hosts may pass an unset option as '' or unexpanded."""
    for key in ("SESSION_MEMORY_" + name, "CLAUDE_PLUGIN_OPTION_" + name):
        value = os.environ.get(key, "").strip()
        if value and not value.startswith("${"):
            return value
    return None


def project_root(folder=None):
    folder = Path(folder or setting("PROJECT") or os.environ.get("CLAUDE_PROJECT_DIR") or Path.cwd()).resolve()
    try:
        run = subprocess.run(["git", "-C", str(folder), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                             capture_output=True, text=True, encoding="utf-8", timeout=5, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return folder
    common = Path(run.stdout.strip()) if run.returncode == 0 and run.stdout.strip() else None
    return common.parent.resolve() if common and common.name == ".git" else folder


def _registry(root):
    base = home(root)
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(base / "projects.sqlite3", timeout=5, isolation_level=None)
    db.execute("CREATE TABLE IF NOT EXISTS projects (folder TEXT PRIMARY KEY, workspace TEXT NOT NULL)")
    return db


def workspace_for(folder=None, root=None, create=True):
    key = os.path.normcase(str(project_root(folder)))
    db = _registry(root)
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT workspace FROM projects WHERE folder=?", (key,)).fetchone()
        if row or not create:
            db.execute("COMMIT")
            return row[0] if row else None
        stem = re.sub(r"[^a-z0-9]+", "-", Path(key).name.lower()).strip("-")[:50]
        stem = stem if re.match(r"[a-z]", stem) else ("project-" + stem).strip("-")
        name, n = stem, 1
        # A name that already has data belongs to someone else until a person links it on purpose.
        while db.execute("SELECT 1 FROM projects WHERE workspace=?", (name,)).fetchone() or \
                (home(root) / "data" / (name + ".sqlite3")).exists():
            n += 1
            name = f"{stem}-{n}"
        db.execute("INSERT INTO projects VALUES (?,?)", (key, checked(name)))
        db.execute("COMMIT")
        return name
    finally:
        db.close()


def link(folder, workspace, root=None):
    key = os.path.normcase(str(project_root(folder)))
    db = _registry(root)
    try:
        db.execute("INSERT INTO projects VALUES (?,?) ON CONFLICT(folder) DO UPDATE SET workspace=excluded.workspace",
                   (key, checked(workspace)))
    finally:
        db.close()
    return key


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Show or choose the workspace a project uses.")
    parser.add_argument("folder", nargs="?", default=".")
    parser.add_argument("--workspace", help="Use this workspace for the project from now on")
    parser.add_argument("--root")
    args = parser.parse_args()
    if args.workspace:
        link(args.folder, args.workspace, args.root)
    print(workspace_for(args.folder, args.root, create=False) or "No workspace yet. One is created on first use.")
