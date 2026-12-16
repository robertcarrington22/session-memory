"""Two-way sync between the store and a folder in an Obsidian vault.

The database is the record. Notes are a view a person can edit:
  - edit the text, assumptions, next step or review_on: saved as a new version
  - set `outcome` to kept or retired: closes the review
  - anything under "My notes" is yours and is never read into memory or overwritten
  - a note edited after its page also changed elsewhere is copied to Conflicts, never merged silently
Only notes carrying this workspace's marker are touched.
"""
import argparse
import json
import os
import re
import time
from pathlib import Path

import yaml

import memory
from messages import AgentMemory

MARK = "session_memory"
MINE = "My notes"
SETTLE = 5  # seconds a note must be untouched, so half-typed edits are left alone


def flat(text):
    return " ".join(str(text or "").split())


def safe(text):
    """Stored text cannot start a heading, list or frontmatter line in the note."""
    text = flat(text)
    return "\\" + text if text[:1] in ("#", "-", "\\") else text


def unsafe(text):
    text = flat(text)
    return text[1:] if text.startswith("\\") else text


def filename(title):
    return re.sub(r'[\\/:*?"<>|#^\[\]]+', " ", title).strip(" .")[:80].strip() or "Untitled"


def parse(text):
    """Return (properties, sections). Headings inside My notes belong to My notes."""
    match = re.match(r"\A---\r?\n(.*?)\r?\n---\r?\n?(.*)\Z", text, re.S)
    if not match:
        return None, {}
    try:
        props = yaml.safe_load(match[1])
    except yaml.YAMLError:
        return None, {}
    if not isinstance(props, dict):
        return None, {}
    body, _, mine = match[2].replace("\r\n", "\n").partition(f"\n## {MINE}\n")
    sections = {}
    for part in re.split(r"^## ", "\n" + body, flags=re.M)[1:]:
        name, _, content = part.partition("\n")
        sections[name.strip()] = content.strip()
    sections[MINE] = mine.strip("\n")
    return props, sections


class Vault:
    def __init__(self, store, vault, folder=None):
        self.store = store
        self.vault = Path(vault)
        if not (self.vault / ".obsidian").is_dir():
            raise ValueError("Not an Obsidian vault: " + str(vault))
        self.name = filename(folder or store.workspace.replace("-", " ").title())
        self.base = self.vault / self.name
        self.report = dict(imported=[], conflicts=[], proposed=[], skipped=[], written=0, removed=0)

    # ---------- reading ----------
    def _notes(self):
        notes = {}
        for path in sorted(self.base.rglob("*.md")):
            if "Conflicts" in path.relative_to(self.base).parts:
                continue
            props, sections = parse(path.read_text(encoding="utf-8"))
            if props and props.get(MARK) == self.store.workspace and props.get("id"):
                if props["id"] in notes:
                    self.report["skipped"].append(f"{path.name}: copy of another note")
                    continue
                notes[str(props["id"])] = (path, props, sections)
        return notes

    @staticmethod
    def _edited(props, sections, page):
        main = "Decision" if page["kind"] == "decision" else "Current state"
        new = dict(state=unsafe(sections.get(main)), next_step=unsafe(sections.get("Next step")),
                   review_on=flat(props.get("review_on")))
        old = dict(state=flat(page["state"]), next_step=flat(page["next_step"]), review_on=page["review_on"])
        if page["kind"] == "decision":
            lines = re.findall(r"^[-*] +(.*)$", sections.get("Assumptions", ""), re.M)
            new["assumptions"] = [unsafe(x) for x in lines if x.strip()]
            old["assumptions"] = [flat(x) for x in page.get("assumptions", [])]
        return new if new != old else None

    def _import(self, db, key, path, props, sections, pages):
        store, page = self.store, pages[key]
        rev = props.get("revision")
        owner, slug = store._split(key)
        seen = db.execute("SELECT record FROM history WHERE owner=? AND slug=? AND rev=?", (owner, slug, rev)).fetchone()
        new = self._edited(props, sections, json.loads(seen[0]) if seen else page)
        outcome = flat(props.get("outcome")).lower()
        if not new and not outcome:
            return
        if page["revision"] != rev:
            spot = self.base / "Conflicts"
            spot.mkdir(parents=True, exist_ok=True)
            copy = spot / f"{path.stem} (yours, {memory.now()[:19].replace(':', '')}).md"
            # Renaming the marker makes the copy an ordinary note.
            copy.write_text(path.read_text(encoding="utf-8").replace(f"{MARK}:", "conflict_from:", 1), encoding="utf-8", newline="\n")
            self.report["conflicts"].append(copy.name)
            return
        if outcome and (page["kind"] != "decision" or outcome not in ("kept", "retired")):
            raise ValueError("outcome must be kept or retired")
        if outcome and new:
            raise ValueError("set outcome or edit the text, not both")
        fields = new or {}
        if not outcome and not fields["state"]:
            raise ValueError("the main text is empty")
        if "assumptions" in fields and not fields["assumptions"] and page.get("assumptions"):
            raise ValueError("keep at least one assumption, written as a - list")
        if fields.get("review_on"):
            memory.date.fromisoformat(fields["review_on"])
        flagged = page["kind"] == "decision" and bool(store._view(pages, store._latest(db), key)["flags"])
        text_changed = bool(new) and (fields["state"] != flat(page["state"]) or
                                      fields.get("assumptions") != [flat(a) for a in page.get("assumptions", [])])
        if outcome or (page["kind"] == "decision" and text_changed and (flagged or owner == "team")):
            args = dict(decision_id=key, expected_revision=rev, outcome=outcome or "changed",
                        reason="Chosen in Obsidian", new_decision="" if outcome else fields["state"],
                        new_source="" if outcome else "Edited in Obsidian", new_assumptions=fields.get("assumptions"),
                        depends_on=None, review_on=None)
            if owner == "team":
                store._propose(db, "resolve_review", args)
                self.report["proposed"].append(path.stem)
                return
            rev = store._resolve(db, args)["revision"]
        elif owner == "team":
            raise ValueError("only the text and outcome of a team page can be proposed from here")
        if new:
            now_page = store._pages(db)[key]
            store._save(db, slug, now_page["title"], fields["state"],
                        "Edited in Obsidian" if text_changed else now_page["source"], kind=now_page["kind"],
                        next_step=fields["next_step"], review_on=fields["review_on"], depends_on=now_page["depends_on"],
                        assumptions=fields.get("assumptions"), expected_revision=rev)
        self.report["imported"].append(path.stem)

    # ---------- writing ----------
    def _write(self, path, text):
        old = path.read_text(encoding="utf-8") if path.exists() else None
        if old == text:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(text, encoding="utf-8", newline="\n")
        os.replace(temp, path)
        self.report["written"] += 1

    @staticmethod
    def _front(props):
        return "---\n" + yaml.safe_dump(props, allow_unicode=True, sort_keys=False, width=10_000) + "---\n"

    def _place(self, key, title, folder, notes, taken):
        if key in notes:
            return notes[key][0]  # wherever the person moved or renamed it
        path = self.base / folder / (filename(title) + ".md")
        if path in taken or path.exists():
            path = path.with_name(f"{path.stem} ({key.replace(':', ' ')}).md")
        taken.add(path)
        return path

    def _link(self, path, label=None):
        target = path.relative_to(self.vault).with_suffix("").as_posix()
        return f"[[{target}|{label or path.stem}]]"

    def sync(self, settle=SETTLE):
        store = self.store
        held = set()
        notes = self._notes() if self.base.exists() else {}
        with store.db() as db:
            for key, (path, props, sections) in notes.items():
                if key.startswith("evidence:") or time.time() - path.stat().st_mtime >= settle:
                    continue
                # Our own recent writes are not edits, so only a note that differs from its version waits.
                owner, slug = store._split(key)
                seen = db.execute("SELECT record FROM history WHERE owner=? AND slug=? AND rev=?",
                                  (owner, slug, props.get("revision"))).fetchone()
                if seen and (props.get("outcome") or self._edited(props, sections, json.loads(seen[0]))):
                    held.add(key)
        for key, (path, props, sections) in notes.items():
            if key in held or key.startswith("evidence:"):
                continue
            try:
                with store.db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    pages = store._pages(db)
                    if key in pages:
                        self._import(db, key, path, props, sections, pages)
            except (ValueError, TypeError) as error:
                held.add(key)  # leave the person's text in place until it can be read
                self.report["skipped"].append(f"{path.name}: {error}")
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._export(db, notes, held)
        return self.report

    def _export(self, db, notes, held):
        store = self.store
        pages, latest = store._pages(db), store._latest(db)
        evidence = {f"evidence:{e['id']}": e for e in store._visible_evidence(db)}
        if not (pages or evidence or self.base.exists() or store._messages(db)):
            return  # nothing saved yet, so a project that was only opened adds no folder
        seq = db.execute("SELECT seq FROM sqlite_sequence WHERE name='history'").fetchone()
        newest = max([0] + [n[1]["revision"] for n in notes.values() if isinstance(n[1].get("revision"), int)])
        if newest > (seq[0] if seq else 0):
            raise ValueError("These notes are newer than this database. Check --root before syncing.")
        taken, paths = set(), {}
        for key, page in pages.items():
            paths[key] = self._place(key, page["title"], "Decisions" if page["kind"] == "decision" else "Pages", notes, taken)
        for key, ev in evidence.items():
            paths[key] = self._place(key, f"E{ev['id']} {ev['event_id']}", "Evidence", notes, taken)
        for key, (path, _, sections) in notes.items():
            if key not in pages and key not in evidence and key not in held:
                if sections.get(MINE, "").strip():
                    self._write(path, sections[MINE].strip() + "\n")
                else:
                    path.unlink()
                self.report["removed"] += 1

        def mine(key):
            text = notes[key][2].get(MINE, "") if key in notes else ""
            return f"\n## {MINE}\n{text}\n" if text else f"\n## {MINE}\n"

        views = {k: store._view(pages, latest, k) for k, p in pages.items() if p["kind"] == "decision"}
        for key, page in pages.items():
            if key in held:
                continue
            view = views.get(key)
            props = {MARK: store.workspace, "id": key, "revision": page["revision"], "kind": page["kind"]}
            if view:
                props.update(status=view["status"], needs_review=bool(view["flags"] or view["linked_pages"]), outcome=None)
            props["review_on"] = page["review_on"] or None
            out = [self._front(props)]
            if view:
                if props["needs_review"]:
                    out.append("> [!warning] Needs review\n" + "".join(
                        f"> - {safe(f['reason'])} ({self._link(paths['evidence:%d' % f['evidence_id']])})\n"
                        for f in view["flags"]) + "".join(f"> - {r}\n" for r in view["linked_pages"]) +
                        "> \n> Set `outcome` to kept or retired, or edit the decision below.\n\n")
                out.append(f"## Decision\n{safe(page['state'])}\n\n## Assumptions\n" +
                           "".join(f"- {safe(a)}\n" for a in page.get("assumptions", [])))
            else:
                out.append(f"## Current state\n{safe(page['state'])}\n")
            out.append(f"\n## Next step\n{safe(page['next_step'])}\n\n## Source\n{safe(page['source'])}\n")
            links = [self._link(paths[r]) for r in page["depends_on"] if r in paths]
            if view:
                links += [self._link(paths[f"evidence:{e}"]) for e in view["supporting_evidence"]]
            if links:
                out.append("\n## Rests on\n" + "".join(f"- {x}\n" for x in links))
            self._write(paths[key], "".join(out) + mine(key))

        for key, ev in evidence.items():
            if key in held:
                continue
            judged = [(k, v) for (e, k), v in latest.items() if e == ev["id"] and k in paths and v["verdict"] != "unaffected"]
            left = len(store._pending(db, pages, latest, ev))
            self._write(paths[key], self._front({MARK: store.workspace, "id": key, "effective_on": ev["effective_on"],
                                                 "recorded_at": ev["recorded_at"], "withdrawn": bool(ev["withdrawn_at"])}) +
                        f"## Evidence\n{safe(ev['excerpt'])}\n\n## Source\n{safe(ev['source'])}\n\n## Decisions\n" +
                        "".join(f"- {self._link(paths[k])}: {v['verdict'].replace('_', ' ')}. {safe(v['reason'])}\n" for k, v in judged) +
                        (f"- {left} decisions not compared yet\n" if left else "") + mine(key))

        def row(key):
            return f"- {self._link(paths[key], pages[key]['title'])}: {flat(pages[key]['state'])[:140]}\n"
        review = [k for k, v in views.items() if v["flags"] or (v["status"] == "open" and v["linked_pages"])]
        groups = [("Needs review", review),
                  ("Open decisions", sorted((k for k, v in views.items() if v["status"] == "open" and k not in review),
                                            key=lambda k: pages[k]["title"].casefold())),
                  ("Other pages", [k for k in pages if k not in views]),
                  ("Retired", [k for k, v in views.items() if v["status"] == "retired" and k not in review])]
        index = self.base / f"{self.name} index.md"
        if index.exists():
            props, _ = parse(index.read_text(encoding="utf-8"))
            if not props or props.get(MARK) != store.workspace:
                raise ValueError(f"{index.name} already exists and is not ours. Use another --folder.")
        self._write(index, self._front({MARK: store.workspace}) + "Rebuilt on every sync. Edit the linked notes, not this page.\n" +
                    "".join(f"\n## {name} ({len(keys)})\n" + "".join(map(row, keys)) for name, keys in groups if keys))

        log = self.base / f"{self.name} agent messages.md"
        messages = store._messages(db)[-200:]
        if messages:
            text = self._front({MARK: store.workspace}) + "What your agents told each other. Rebuilt on every sync, newest first.\n"
            for m in reversed(messages):
                state = "" if m["kind"] == "note" else ", done" if m["done_at"] else \
                    f", claimed by {m['claimed_by']}" if m["claimed_by"] else ", open"
                text += (f"\n**{m['sender']} to {m['recipient']}** ({m['kind']}{state}, {m['at'][:16].replace('T', ' ')} UTC"
                         + (f", reply to #{m['reply_to']}" if m["reply_to"] else "") + f") #{m['id']}\n> {flat(m['body'])}\n")
                text += "".join(f"> {self._link(paths[p])}\n" for p in m["pages"] if p in paths)
            self._write(log, text)
        elif log.exists() and (parse(log.read_text(encoding="utf-8"))[0] or {}).get(MARK) == store.workspace:
            log.unlink()


if __name__ == "__main__":
    from memory import account
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--vault", required=True)
    parser.add_argument("--folder")
    parser.add_argument("--root")
    args = parser.parse_args()
    try:
        done = Vault(AgentMemory(args.workspace, account(), args.root), args.vault, args.folder).sync(settle=0)
    except ValueError as error:
        raise SystemExit(f"Not done: {error}")
    print(json.dumps(done, indent=2, ensure_ascii=True))
