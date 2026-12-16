"""Add the reminder hook to a project and all its git worktrees. Safe to rerun. New worktrees connect themselves.

Writes only .claude/settings.local.json, which is personal and should be gitignored. --remove undoes it.
"""
import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

HOOK = (Path(__file__).resolve().parent / "hook.py").as_posix()


def folders(project):
    run = subprocess.run(["git", "-C", str(project), "worktree", "list", "--porcelain"], capture_output=True, text=True, encoding="utf-8")
    found = [Path(x[9:]) for x in run.stdout.splitlines() if x.startswith("worktree ")]
    return [f for f in found or [project] if f.is_dir()]


def update(folder, command):
    path = folder / ".claude" / "settings.local.json"
    settings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    before = json.dumps(settings)
    groups = settings.get("hooks", {}).get("UserPromptSubmit", [])
    groups = [g for g in groups if not any(HOOK in h.get("command", "") for h in g.get("hooks", []))]
    if command:
        groups.append({"hooks": [{"type": "command", "command": command, "timeout": 15}]})
    hooks = settings.setdefault("hooks", {})
    hooks["UserPromptSubmit"] = groups
    if not groups:
        del hooks["UserPromptSubmit"]
    if not hooks:
        del settings["hooks"]
    if json.dumps(settings) == before:
        return "unchanged"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8", newline="\n")
    return "updated"


MARK = "# session-memory: connect new worktrees"


def automate(project, command, remove):
    """A local git hook, never committed, that connects each new worktree when git creates it."""
    run = subprocess.run(["git", "-C", str(project), "rev-parse", "--path-format=absolute", "--git-path", "hooks"],
                         capture_output=True, text=True, encoding="utf-8")
    if run.returncode:
        return "not a git project, so there are no worktrees to watch"
    path = Path(run.stdout.strip()) / "post-checkout"
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    if old and MARK not in old:
        return f"left alone: {path} already exists. Rerun this script after making a worktree."
    if remove:
        path.unlink(missing_ok=True)
        return "new worktrees are no longer connected automatically"
    path.parent.mkdir(parents=True, exist_ok=True)
    # Git passes an all-zero old commit only for a fresh worktree or clone. Never fail the checkout.
    path.write_text(f"""#!/bin/sh
{MARK}
case "$1" in
  *[!0]*) ;;
  *) {command} >/dev/null 2>&1 || true ;;
esac
exit 0
""", encoding="utf-8", newline="\n")
    path.chmod(0o755)
    return "new worktrees will be connected automatically"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--vault")
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args()
    command = f'"{Path(sys.executable).as_posix()}" "{HOOK}" --workspace {args.workspace}'
    if args.vault:
        command += f' --vault "{Path(args.vault).as_posix()}"'
    for folder in folders(args.project.resolve()):
        print(update(folder, None if args.remove else command), folder)
    again = [Path(sys.executable).as_posix(), Path(__file__).resolve().as_posix(), args.project.resolve().as_posix(),
             "--workspace", args.workspace] + (["--vault", Path(args.vault).as_posix()] if args.vault else [])
    print(automate(args.project.resolve(), shlex.join(again), args.remove))
