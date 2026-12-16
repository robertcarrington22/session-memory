"""Small local pilot. A trusted launcher fixes the workspace and simulated reader."""
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone, date

NAME = re.compile(r"[a-z][a-z0-9-]{0,59}")
KINDS = {"decision", "preference", "handoff", "procedure", "fact"}

def checked(name):
    if not NAME.fullmatch(name):
        raise ValueError("Use a lowercase slug with letters, digits or hyphens.")
    return name

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def today():
    return now()[:10]

def account():
    """Who is using this computer. Local only: it separates readers, it does not authenticate them."""
    return "local-" + hashlib.sha256(getpass.getuser().encode()).hexdigest()[:12]

def home(root=None):
    # Not LOCALAPPDATA: packaged desktop apps see a private copy of it, so hosts would not share data.
    return Path(root or os.environ.get("SESSION_MEMORY_HOME") or Path.home() / ".session-memory")

class Memory:
    def __init__(self, workspace, reader, root=None):
        self.workspace = checked(workspace)
        self.reader = checked(reader)
        if reader == "team":
            raise ValueError("Reserved reader name")
        base = home(root) / "data"
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = base / (workspace + ".sqlite3")
        with self.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS history (
               rev INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, slug TEXT NOT NULL,
               written TEXT NOT NULL, record TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS by_page ON history(owner,slug,rev);
            CREATE VIEW IF NOT EXISTS current AS SELECT h.* FROM history h JOIN
            (SELECT owner,slug,max(rev) rev FROM history GROUP BY owner,slug) USING(owner,slug,rev);
            """)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.execute("PRAGMA secure_delete=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def _split(self, key):
        scope, _, slug = key.partition(":")
        if scope not in ("me", "team"):
            raise ValueError("Page ID must start with me: or team:")
        return (self.reader if scope == "me" else "team", checked(slug))

    def _key(self, owner, slug):
        return ("team:" if owner == "team" else "me:") + slug

    def _pages(self, db):
        return {self._key(o,s): dict(json.loads(body), revision=rev, recorded_at=stamp, id=self._key(o,s))
                for o,s,rev,stamp,body in db.execute(
                    "SELECT owner,slug,rev,written,record FROM current WHERE owner IN (?,'team') ORDER BY rev DESC",
                    (self.reader,))}

    @staticmethod
    def _reasons(pages, key, trail=()):
        if key in trail or len(trail) >= 32:
            return ["dependency chain needs review"]
        row = pages[key]
        reasons = []
        if row["review_on"] and row["review_on"] <= today():
            reasons.append("review date reached")
        for ref, seen in row["depends_on"].items():
            if ref not in pages:
                reasons.append("missing " + ref)
            elif pages[ref]["revision"] != seen:
                reasons.append("changed " + ref)
            elif Memory._reasons(pages, ref, trail+(key,)):
                reasons.append("check " + ref)
        return reasons

    def save(self, slug, title, state, source, *, kind="fact", next_step="", expected_revision=0,
             depends_on=None, review_on="", team=False, assumptions=None, status=None):
        """Use exact reviewed revisions. A shared record cannot reference a private page."""
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._save(db,slug,title,state,source,kind=kind,next_step=next_step,
                              expected_revision=expected_revision,depends_on=depends_on,review_on=review_on,
                              team=team,assumptions=assumptions,status=status)

    def _save(self, db, slug, title, state, source, *, kind="fact", next_step="", expected_revision=0,
              depends_on=None, review_on="", team=False, assumptions=None, status=None):
        checked(slug)
        if kind not in KINDS:
            raise ValueError("Unknown kind")
        for field, limit in [(title,120),(state,1400),(source,400),(next_step,300)]:
            if len(field)>limit or any(ord(c)<32 for c in field):
                raise ValueError(f"Use one line of at most {limit} characters")
        if not all(s.strip() for s in [title,state,source]):
            raise ValueError("A title, current state and evidence or attribution are required")
        if review_on and date.fromisoformat(review_on).isoformat()!=review_on:
            raise ValueError("Use YYYY-MM-DD")
        deps = depends_on or {}
        if not isinstance(deps,dict) or len(deps)>12:
            raise ValueError("Use at most 12 direct dependencies")
        owner = "team" if team else self.reader
        key = self._key(owner,slug)
        pages = self._pages(db)
        old = pages.get(key)
        record = dict(title=title, state=state, source=source, kind=kind, next_step=next_step,
                      depends_on=deps, review_on=review_on, author=self.reader)
        was_decision = bool(old) and old["kind"]=="decision"
        if was_decision and kind!="decision":
            raise ValueError("This page is a decision. Retire it instead of changing its kind.")
        if kind=="decision":
            # An edit that does not mention assumptions or status must not silently drop them.
            if assumptions is None:
                assumptions = old.get("assumptions",[]) if was_decision else []
            if status is None:
                status = old.get("status","open") if was_decision else "open"
            if status not in ("open","retired"):
                raise ValueError("Unknown decision status")
            if not isinstance(assumptions,list) or len(assumptions)>8 or any(
                    not isinstance(a,str) or not a.strip() or len(a)>300 or any(ord(c)<32 for c in a) for a in assumptions):
                raise ValueError("Use at most 8 assumptions, each one line of at most 300 characters")
            record.update(assumptions=assumptions, status=status)
        elif assumptions or status:
            raise ValueError("Only decisions have assumptions or a status")
        if old and all(old.get(k)==v for k,v in record.items()):
            return dict(id=key,revision=old["revision"],status="unchanged")
        if expected_revision != (old["revision"] if old else 0):
            raise ValueError("Revision conflict. Re-read the page before editing.")
        for ref,rev in deps.items():
            if ref==key or (team and not ref.startswith("team:")):
                raise ValueError("Invalid dependency scope")
            if ref not in pages or pages[ref]["revision"]!=rev or self._reasons(pages,ref):
                raise ValueError("Review the current dependency first: "+ref)
            pending=[ref]
            visited=set()
            while pending:
                item=pending.pop()
                if item==key:
                    raise ValueError("Circular dependency")
                if item not in visited:
                    visited.add(item)
                    pending.extend(pages[item]["depends_on"])
        stamp = now()
        rev = db.execute("INSERT INTO history(owner,slug,written,record) VALUES (?,?,?,?)",
                         (owner,slug,stamp,json.dumps(record,sort_keys=True))).lastrowid
        return dict(id=key, revision=rev, status="saved")

    def forget(self, slug, expected_revision, *, team=False):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._forget(db,slug,expected_revision,team=team)

    def _forget(self, db, slug, expected_revision, *, team=False):
        owner = "team" if team else self.reader
        rev = db.execute("SELECT max(rev) FROM history WHERE owner=? AND slug=?",
                         (owner, checked(slug))).fetchone()[0]
        if not rev or rev!=expected_revision:
            raise ValueError("Missing page or stale revision")
        n = db.execute("DELETE FROM history WHERE owner=? AND slug=?", (owner,slug)).rowcount
        return dict(removed_versions=n, scope="local page history only", id=self._key(owner,slug))

    def read(self, key, history=False):
        owner,slug=self._split(key)
        with self.db() as db:
            pages=self._pages(db)
            if key not in pages:
                raise ValueError("Page unavailable")
            page=dict(pages[key], review=self._reasons(pages,key),
                      relied_on_by=[k for k,p in pages.items() if key in p["depends_on"]])
            if history:
                page["previous"]=[dict(json.loads(body),revision=rev,recorded_at=t) for rev,t,body in
                    db.execute("SELECT rev,written,record FROM history WHERE owner=? AND slug=? AND rev<? ORDER BY rev DESC LIMIT 5",
                               (owner,slug,page["revision"]))]
            return page

    def browse(self, query="", offset=0, limit=8, compact=False):
        if offset<0 or not 1<=limit<=25:
            raise ValueError("Use a nonnegative offset and 1 to 25 results")
        with self.db() as db:
            pages=self._pages(db)
        words=set(re.findall(r"\w+",query.casefold()))
        results=[]
        for key,p in pages.items():
            header=(key+" "+p["title"]).casefold()
            info=" ".join([p["state"],p["source"],p["next_step"],*p.get("assumptions",[])]).casefold()
            score=sum(4 if word in header else 1 if word in info else 0 for word in words)
            if query.strip() and not score:
                continue
            review=self._reasons(pages,key)
            row={k:p[k] for k in ("id","title","revision","kind")}
            row["review"]=review
            if not compact:
                row["summary"]=p["state"][:240]
                row["truncated"]=len(p["state"])>240
                row["source"]=p["source"][:160]
                row["next_step"]="Recheck supporting evidence before reuse." if review else p["next_step"]
            priority=(score,bool(review),p["kind"]=="handoff",bool(p["next_step"]),p["revision"])
            results.append((priority,row))
        results.sort(key=lambda pair:pair[0], reverse=True)
        end=offset+limit
        return dict(workspace=self.workspace, matches=[p for _,p in results[offset:end]],
                    total=len(results),next_offset=end if end<len(results) else None)
