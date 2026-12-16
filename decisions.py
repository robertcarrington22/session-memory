"""Decision review on top of Memory: new evidence is compared with every open decision.

No dependency has to be recorded in advance. A comparison that nobody finished stays visible as
unfinished, so silence is never reported as "nothing is affected".
"""
import json
from datetime import date, datetime, timezone

import memory
from memory import Memory, checked

# Latest verdict per (evidence, decision) pair decides its state.
#   supports           the decision was made on this evidence
#   unaffected         compared, no impact
#   needs_review       compared, the decision may no longer hold
#   kept/changed/retired   how a review ended
#   withdrawn_support  the evidence was withdrawn after the decision came to rest on it
#   moot               the evidence was withdrawn and nothing rested on it
FLAGGED = ("needs_review", "withdrawn_support")
RESTS_ON = ("supports", "changed", "retired")


def one_line(name, text, limit, required=True):
    if not isinstance(text, str) or len(text) > limit or any(ord(c) < 32 for c in text):
        raise ValueError(f"{name}: use one line of at most {limit} characters")
    if required and not text.strip():
        raise ValueError(f"{name} is required")
    return text


class DecisionMemory(Memory):
    def __init__(self, workspace, reader, root=None):
        super().__init__(workspace, reader, root)
        with self.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS evidence (
               id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, event_id TEXT NOT NULL,
               source TEXT NOT NULL, excerpt TEXT NOT NULL, effective_on TEXT NOT NULL,
               recorded_at TEXT NOT NULL, recorded_by TEXT NOT NULL, after_rev INTEGER NOT NULL,
               withdrawn_at TEXT, withdrawn_reason TEXT, UNIQUE(owner,event_id)
            );
            CREATE TABLE IF NOT EXISTS verdicts (
               id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, evidence_id INTEGER NOT NULL,
               d_owner TEXT NOT NULL, d_slug TEXT NOT NULL, d_rev INTEGER NOT NULL, verdict TEXT NOT NULL,
               reason TEXT NOT NULL, reviewer TEXT NOT NULL, at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS by_pair ON verdicts(evidence_id,d_owner,d_slug,id);
            CREATE TABLE IF NOT EXISTS proposals (
               id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL, payload TEXT NOT NULL,
               proposer TEXT NOT NULL, at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
               decided_by TEXT, decided_at TEXT
            );
            CREATE TABLE IF NOT EXISTS events (
               seq INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, kind TEXT NOT NULL,
               ref TEXT NOT NULL, at TEXT NOT NULL
            );
            CREATE TRIGGER IF NOT EXISTS page_saved AFTER INSERT ON history BEGIN
               INSERT INTO events(owner,kind,ref,at) VALUES
                 (NEW.owner,'page_saved',CASE NEW.owner WHEN 'team' THEN 'team:' ELSE 'me:' END||NEW.slug,NEW.written);
            END;
            """)

    # ---------- helpers ----------
    def _event(self, db, owner, kind, ref):
        db.execute("INSERT INTO events(owner,kind,ref,at) VALUES (?,?,?,?)", (owner, kind, str(ref), memory.now()))

    def _evidence(self, db, evidence_id):
        row = db.execute("SELECT id,owner,event_id,source,excerpt,effective_on,recorded_at,recorded_by,after_rev,"
                         "withdrawn_at,withdrawn_reason FROM evidence WHERE id=? AND owner IN (?,'team')",
                         (evidence_id, self.reader)).fetchone()
        if not row:
            raise ValueError("Evidence unavailable")
        return dict(zip(("id", "owner", "event_id", "source", "excerpt", "effective_on", "recorded_at",
                         "recorded_by", "after_rev", "withdrawn_at", "withdrawn_reason"), row))

    @staticmethod
    def _public(ev):
        out = {k: ev[k] for k in ("id", "event_id", "source", "excerpt", "effective_on", "recorded_at")}
        out["scope"] = "team" if ev["owner"] == "team" else "me"
        if ev["withdrawn_at"]:
            out["withdrawn"] = ev["withdrawn_reason"]
        return out

    def _latest(self, db):
        """Latest visible verdict for each (evidence, decision) pair."""
        rows = db.execute("SELECT id,evidence_id,d_owner,d_slug,d_rev,verdict,reason,reviewer,at FROM verdicts "
                          "WHERE owner IN (?,'team') AND d_owner IN (?,'team') ORDER BY id",
                          (self.reader, self.reader))
        latest = {}
        for _, eid, do, ds, rev, verdict, reason, reviewer, at in rows:
            latest[(eid, self._key(do, ds))] = dict(evidence_id=eid, revision=rev, verdict=verdict,
                                                    reason=reason, reviewer=reviewer, at=at)
        return latest

    def _verdict(self, db, ev, key, rev, verdict, reason, reviewer=None):
        d_owner, d_slug = self._split(key)
        # Private evidence about a team decision stays private, and so does anything about a private decision.
        owner = "team" if ev["owner"] == "team" and d_owner == "team" else self.reader
        db.execute("INSERT INTO verdicts(owner,evidence_id,d_owner,d_slug,d_rev,verdict,reason,reviewer,at) "
                   "VALUES (?,?,?,?,?,?,?,?,?)",
                   (owner, ev["id"], d_owner, d_slug, rev, verdict, reason, reviewer or self.reader, memory.now()))
        self._event(db, owner, "verdict_" + verdict, key)

    @staticmethod
    def _open(page):
        return page["kind"] == "decision" and page.get("status", "open") == "open"

    def _pending(self, db, pages, latest, ev):
        """Open decisions that existed when the evidence arrived and were never compared with it."""
        if ev["withdrawn_at"]:
            return []
        out = []
        for key, page in pages.items():
            if not self._open(page) or (ev["id"], key) in latest:
                continue
            owner, slug = self._split(key)
            first = db.execute("SELECT min(rev) FROM history WHERE owner=? AND slug=?", (owner, slug)).fetchone()[0]
            if first <= ev["after_rev"]:
                out.append(key)
        return out

    def _view(self, pages, latest, key):
        page = pages[key]
        flags = [dict(evidence_id=v["evidence_id"], why=v["verdict"], reason=v["reason"], flagged_by=v["reviewer"])
                 for (_, k), v in latest.items() if k == key and v["verdict"] in FLAGGED]
        support = sorted(e for (e, k), v in latest.items() if k == key and v["verdict"] in RESTS_ON)
        return dict(id=key, revision=page["revision"], title=page["title"], decision=page["state"],
                    assumptions=page.get("assumptions", []), status=page.get("status", "open"),
                    source=page["source"], next_step=page["next_step"], review_on=page["review_on"],
                    linked_pages=self._reasons(pages, key), flags=flags, supporting_evidence=support)

    def _visible_evidence(self, db):
        ids = [r[0] for r in db.execute("SELECT id FROM evidence WHERE owner IN (?,'team') ORDER BY id", (self.reader,))]
        return [self._evidence(db, i) for i in ids]

    def _propose(self, db, action, payload):
        body = json.dumps(payload, sort_keys=True)
        same = db.execute("SELECT id FROM proposals WHERE action=? AND payload=? AND proposer=? AND status='pending'",
                          (action, body, self.reader)).fetchone()
        pid = same[0] if same else db.execute(
            "INSERT INTO proposals(action,payload,proposer,at) VALUES (?,?,?,?)",
            (action, body, self.reader, memory.now())).lastrowid
        if not same:
            self._event(db, "team", "proposal_waiting", pid)
        return dict(status="waiting_for_approval", proposal_id=pid,
                    note="Not in effect. A person must approve this outside the chat.")

    def _write(self, fn, *args):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return fn(db, *args)

    # ---------- decisions ----------
    def record_decision(self, slug, title, decision, source, assumptions, *, next_step="", review_on="",
                        depends_on=None, based_on=None, expected_revision=0, team=False):
        if not assumptions:
            raise ValueError("List at least one assumption: what would have to change for this to be wrong?")
        args = dict(slug=checked(slug), title=title, decision=decision, source=source, assumptions=assumptions,
                    next_step=next_step, review_on=review_on, depends_on=depends_on or {},
                    based_on=sorted(set(based_on or [])), expected_revision=expected_revision)
        return self._write(self._propose if team else self._decide,
                           *(["record_decision", args] if team else [args, False]))

    def _decide(self, db, a, team):
        saved = self._save(db, a["slug"], a["title"], a["decision"], a["source"], kind="decision",
                           next_step=a["next_step"], review_on=a["review_on"], depends_on=a["depends_on"],
                           assumptions=a["assumptions"], expected_revision=a["expected_revision"], team=team)
        latest = self._latest(db)
        for eid in a["based_on"]:
            ev = self._evidence(db, eid)
            if ev["withdrawn_at"] or (team and ev["owner"] != "team"):
                raise ValueError("A decision cannot rest on withdrawn evidence, or a team decision on private evidence")
            if latest.get((eid, saved["id"]), {}).get("verdict") != "supports":
                self._verdict(db, ev, saved["id"], saved["revision"], "supports", "cited when the decision was recorded")
        return saved

    def open_decisions(self, offset=0, limit=25):
        if offset < 0 or not 1 <= limit <= 50:
            raise ValueError("Use a nonnegative offset and 1 to 50 results")
        with self.db() as db:
            pages, latest = self._pages(db), self._latest(db)
            views = [self._view(pages, latest, k) for k, p in pages.items() if p["kind"] == "decision"]
            # A retired decision still matters if what retired it was withdrawn.
            views = [v for v in views if v["status"] == "open" or v["flags"]]
            views.sort(key=lambda v: not (v["flags"] or v["linked_pages"]))
            unfinished = [dict(evidence_id=e["id"], event_id=e["event_id"], decisions_left=len(left))
                          for e in self._visible_evidence(db) if (left := self._pending(db, pages, latest, e))]
            end = offset + limit
            return dict(decisions=views[offset:end], total=len(views), next_offset=end if end < len(views) else None,
                        needs_review=sum(bool(v["flags"] or v["linked_pages"]) for v in views),
                        unfinished_checks=unfinished,
                        proposals_waiting=db.execute("SELECT count(*) FROM proposals WHERE status='pending'").fetchone()[0])

    # ---------- evidence ----------
    def check_evidence(self, event_id, source, excerpt, effective_on, *, limit=25, team=False):
        one_line("event_id", event_id, 120)
        one_line("source", source, 400)
        one_line("excerpt", excerpt, 1400)
        if date.fromisoformat(effective_on).isoformat() != effective_on:
            raise ValueError("effective_on: use YYYY-MM-DD")
        args = dict(event_id=event_id, source=source, excerpt=excerpt, effective_on=effective_on)
        return self._write(self._check, args, limit, team)

    def _check(self, db, a, limit, team):
        if not 1 <= limit <= 50:
            raise ValueError("Use 1 to 50 results")
        owner = "team" if team else self.reader
        found = db.execute("SELECT id FROM evidence WHERE owner=? AND event_id=?", (owner, a["event_id"])).fetchone()
        if found:
            ev = self._evidence(db, found[0])
            if any(ev[k] != a[k] for k in ("source", "excerpt", "effective_on")):
                raise ValueError("This event_id was already used for different evidence. Withdraw that or use a new ID.")
        elif team:
            return self._propose(db, "team_evidence", a)
        else:
            ev = self._add_evidence(db, owner, a)
        return self._comparison(db, ev, limit, duplicate=bool(found))

    def _add_evidence(self, db, owner, a):
        seq = db.execute("SELECT seq FROM sqlite_sequence WHERE name='history'").fetchone()
        eid = db.execute("INSERT INTO evidence(owner,event_id,source,excerpt,effective_on,recorded_at,recorded_by,after_rev)"
                         " VALUES (?,?,?,?,?,?,?,?)",
                         (owner, a["event_id"], a["source"], a["excerpt"], a["effective_on"], memory.now(),
                          self.reader, seq[0] if seq else 0)).lastrowid
        self._event(db, owner, "evidence_recorded", eid)
        return self._evidence(db, eid)

    def _comparison(self, db, ev, limit, duplicate=False):
        pages, latest = self._pages(db), self._latest(db)
        left = self._pending(db, pages, latest, ev)
        batch = [{k: v for k, v in self._view(pages, latest, key).items()
                  if k in ("id", "revision", "title", "decision", "assumptions")} for key in left[:limit]]
        return dict(evidence=self._public(ev), already_recorded=duplicate, compare_with=batch,
                    remaining_after_this_batch=len(left) - len(batch), complete=not left)

    def continue_check(self, evidence_id, limit=25):
        if not 1 <= limit <= 50:
            raise ValueError("Use 1 to 50 results")
        with self.db() as db:
            return self._comparison(db, self._evidence(db, evidence_id), limit, duplicate=True)

    def record_verdicts(self, evidence_id, verdicts):
        if not verdicts or len(verdicts) > 50:
            raise ValueError("Give 1 to 50 verdicts")
        return self._write(self._verdicts, evidence_id, verdicts)

    def _verdicts(self, db, evidence_id, verdicts):
        ev = self._evidence(db, evidence_id)
        if ev["withdrawn_at"]:
            raise ValueError("This evidence was withdrawn")
        pages, latest = self._pages(db), self._latest(db)
        for v in verdicts:
            key = v["decision_id"]
            if v["verdict"] not in ("unaffected", "needs_review"):
                raise ValueError("Verdict must be unaffected or needs_review")
            one_line("reason", v["reason"], 300)
            if key not in pages or not self._open(pages[key]):
                raise ValueError("Not an open decision: " + key)
            if pages[key]["revision"] != v["revision"]:
                raise ValueError("Decision changed since you read it, compare again: " + key)
            old = latest.get((ev["id"], key))
            if old and old["verdict"] == v["verdict"]:
                continue  # a retry adds nothing
            if old and v["verdict"] == "unaffected":
                raise ValueError("Already judged. Close a review with resolve_review: " + key)
            self._verdict(db, ev, key, v["revision"], v["verdict"], v["reason"])
        left = self._pending(db, pages, self._latest(db), ev)
        return dict(evidence_id=ev["id"], remaining=len(left), complete=not left)

    def withdraw_evidence(self, evidence_id, reason):
        one_line("reason", reason, 300)
        return self._write(self._withdraw, evidence_id, reason, False)

    def _withdraw(self, db, evidence_id, reason, approved):
        ev = self._evidence(db, evidence_id)
        if ev["withdrawn_at"]:
            return dict(status="already_withdrawn", evidence_id=evidence_id)
        if ev["owner"] == "team" and not approved:
            return self._propose(db, "withdraw_evidence", dict(evidence_id=evidence_id, reason=reason))
        db.execute("UPDATE evidence SET withdrawn_at=?, withdrawn_reason=? WHERE id=?", (memory.now(), reason, evidence_id))
        self._event(db, ev["owner"], "evidence_withdrawn", evidence_id)
        # Read every reader's verdicts: a private decision resting on team evidence must be flagged for its owner too.
        latest = {}
        for owner, do, ds, rev, verdict in db.execute(
                "SELECT owner,d_owner,d_slug,d_rev,verdict FROM verdicts WHERE evidence_id=? ORDER BY id", (evidence_id,)):
            latest[(owner, do, ds)] = (rev, verdict)
        reopened = []
        for (owner, do, ds), (rev, verdict) in latest.items():
            state = "withdrawn_support" if verdict in RESTS_ON else "moot"
            db.execute("INSERT INTO verdicts(owner,evidence_id,d_owner,d_slug,d_rev,verdict,reason,reviewer,at) "
                       "VALUES (?,?,?,?,?,?,?,?,?)",
                       (owner, evidence_id, do, ds, rev, state, "evidence withdrawn: " + reason, self.reader, memory.now()))
            self._event(db, owner, "verdict_" + state, self._key(do, ds))
            if state == "withdrawn_support" and owner in (self.reader, "team"):
                reopened.append(self._key(do, ds))
        return dict(status="withdrawn", evidence_id=evidence_id, reopened_decisions=sorted(reopened))

    # ---------- closing a review ----------
    def resolve_review(self, decision_id, expected_revision, outcome, reason, *, new_decision="", new_source="",
                       new_assumptions=None, depends_on=None, review_on=None):
        if outcome not in ("kept", "changed", "retired"):
            raise ValueError("Outcome must be kept, changed or retired")
        one_line("reason", reason, 300)
        if (outcome == "changed") != bool(new_decision.strip()):
            raise ValueError("Give new_decision exactly when the outcome is changed")
        if outcome == "changed" and not new_source.strip():
            raise ValueError("A changed decision needs new_source")
        if new_assumptions is not None and not new_assumptions:
            raise ValueError("Keep at least one assumption")
        args = dict(decision_id=decision_id, expected_revision=expected_revision, outcome=outcome, reason=reason,
                    new_decision=new_decision, new_source=new_source, new_assumptions=new_assumptions,
                    depends_on=depends_on, review_on=review_on)
        team = self._split(decision_id)[0] == "team"
        return self._write(self._propose if team else self._resolve, *(["resolve_review", args] if team else [args]))

    def _resolve(self, db, a):
        key = a["decision_id"]
        pages, latest = self._pages(db), self._latest(db)
        if key not in pages or pages[key]["kind"] != "decision":
            raise ValueError("Decision unavailable")
        page = pages[key]
        if page["revision"] != a["expected_revision"]:
            raise ValueError("Revision conflict. Re-read the decision first.")
        owner, slug = self._split(key)
        deps = a["depends_on"]
        if deps is None:
            gone = [r for r in page["depends_on"] if r not in pages]
            if gone:
                raise ValueError("Linked page is gone. Pass depends_on without: " + ", ".join(gone))
            deps = {r: pages[r]["revision"] for r in page["depends_on"]}
        review_on = a["review_on"]
        if review_on is None:
            review_on = "" if page["review_on"] and page["review_on"] <= memory.today() else page["review_on"]
        saved = self._save(db, slug, page["title"], a["new_decision"] or page["state"], a["new_source"] or page["source"],
                           kind="decision", next_step=page["next_step"], review_on=review_on, depends_on=deps,
                           assumptions=a["new_assumptions"], status="retired" if a["outcome"] == "retired" else "open",
                           expected_revision=a["expected_revision"], team=owner == "team")
        closed = []
        for (eid, k), v in latest.items():
            if k == key and v["verdict"] in FLAGGED:
                ev = self._evidence(db, eid)
                if owner == "team" and ev["owner"] != "team":
                    continue  # a team outcome must not be explained by someone's private evidence
                self._verdict(db, ev, key, saved["revision"], a["outcome"], a["reason"])
                closed.append(eid)
        self._event(db, owner, "decision_" + a["outcome"], key)
        return dict(saved, outcome=a["outcome"], closed_evidence=closed)

    def dismiss_private_flag(self, decision_id, evidence_id, reason):
        """Close a flag raised by the reader's own private evidence. The team decision is not touched."""
        one_line("reason", reason, 300)

        def go(db):
            ev = self._evidence(db, evidence_id)
            flag = self._latest(db).get((evidence_id, decision_id))
            if ev["owner"] == "team" or not flag or flag["verdict"] not in FLAGGED:
                raise ValueError("No private flag to close")
            self._verdict(db, ev, decision_id, flag["revision"], "kept", reason)
            return dict(status="closed", id=decision_id, evidence_id=evidence_id)
        return self._write(go)

    # ---------- catching up and looking back ----------
    def what_changed(self, since=0, limit=50):
        if since < 0 or not 1 <= limit <= 200:
            raise ValueError("Use a nonnegative cursor and 1 to 200 results")
        with self.db() as db:
            rows = db.execute("SELECT seq,kind,ref,at FROM events WHERE seq>? AND owner IN (?,'team') ORDER BY seq LIMIT ?",
                              (since, self.reader, limit + 1)).fetchall()
            more, rows = len(rows) > limit, rows[:limit]
            pages, latest = self._pages(db), self._latest(db)
            review = [self._view(pages, latest, k) for k, p in pages.items() if p["kind"] == "decision"]
            return dict(changes=[dict(seq=s, what=k, ref=r, at=t) for s, k, r, t in rows],
                        cursor=rows[-1][0] if rows else since, more=more,
                        decisions_to_review=[v for v in review if v["flags"] or (v["status"] == "open" and v["linked_pages"])])

    def decision_as_of(self, decision_id, known_at):
        """What the system said then, kept apart from what was learned afterwards."""
        moment = datetime.fromisoformat(known_at)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        then = moment.astimezone(timezone.utc).isoformat(timespec="seconds")
        owner, slug = self._split(decision_id)
        with self.db() as db:
            row = db.execute("SELECT rev,written,record FROM history WHERE owner=? AND slug=? AND written<=? "
                             "ORDER BY rev DESC LIMIT 1", (owner, slug, then)).fetchone()
            if not row and decision_id not in self._pages(db):
                raise ValueError("Decision unavailable")
            known, later = [], []
            for (eid, key), v in self._latest(db).items():
                if key != decision_id or v["verdict"] == "unaffected":
                    continue
                ev = self._public(self._evidence(db, eid))
                if ev["recorded_at"] <= then:
                    known.append(ev)
                else:
                    ev["already_true_then"] = ev["effective_on"] <= then[:10] and "withdrawn" not in ev
                    later.append(ev)
            return dict(id=decision_id, known_at=then, evidence_known_then=known, learned_later=later,
                        decision_then=dict(json.loads(row[2]), revision=row[0], recorded_at=row[1]) if row else None)

    # ---------- deletion ----------
    def _forget(self, db, slug, expected_revision, *, team=False):
        out = super()._forget(db, slug, expected_revision, team=team)
        owner = "team" if team else self.reader
        db.execute("DELETE FROM verdicts WHERE d_owner=? AND d_slug=?", (owner, slug))
        # Events about a team page can sit under any reader who compared private evidence with it.
        if team:
            db.execute("DELETE FROM events WHERE ref=?", (out["id"],))
            for pid, body in db.execute("SELECT id,payload FROM proposals").fetchall():
                p = json.loads(body)
                if p.get("slug") == slug or p.get("decision_id") == out["id"]:
                    db.execute("DELETE FROM proposals WHERE id=?", (pid,))
        else:
            db.execute("DELETE FROM events WHERE owner=? AND ref=?", (owner, out["id"]))
        self._event(db, owner, "page_forgotten", "")
        out["scope"] = "page, its versions, verdicts and change log entries in this store"
        return out

    def forget_evidence(self, evidence_id, *, team=False):
        def go(db):
            ev = self._evidence(db, evidence_id)
            if (ev["owner"] == "team") != team:
                raise ValueError("Only a person can delete team evidence, outside the chat" if not team else "Not team evidence")
            touched = sorted({self._key(o, s) for o, s in db.execute(
                "SELECT d_owner,d_slug FROM verdicts WHERE evidence_id=? AND owner IN (?,'team') AND verdict!='unaffected'",
                (evidence_id, self.reader))})
            db.execute("DELETE FROM verdicts WHERE evidence_id=?", (evidence_id,))
            db.execute("DELETE FROM evidence WHERE id=?", (evidence_id,))
            db.execute("DELETE FROM events WHERE kind IN ('evidence_recorded','evidence_withdrawn') AND ref=?", (str(evidence_id),))
            if team:
                for pid, body in db.execute("SELECT id,payload FROM proposals").fetchall():
                    p = json.loads(body)
                    if p.get("evidence_id") == evidence_id or p.get("event_id") == ev["event_id"]:
                        db.execute("DELETE FROM proposals WHERE id=?", (pid,))
            self._event(db, ev["owner"], "evidence_forgotten", "")
            return dict(status="deleted", evidence_id=evidence_id, check_wording_of=touched,
                        note="Text already copied into decisions is not removed.")
        return self._write(go)

    # ---------- approval: called by admin.py, never exposed over MCP ----------
    def proposals(self):
        with self.db() as db:
            return [dict(id=i, action=a, proposer=p, at=t, change=json.loads(b)) for i, a, b, p, t in
                    db.execute("SELECT id,action,payload,proposer,at FROM proposals WHERE status='pending' ORDER BY id")]

    def decide_proposal(self, proposal_id, approve):
        def go(db):
            row = db.execute("SELECT action,payload FROM proposals WHERE id=? AND status='pending'", (proposal_id,)).fetchone()
            if not row:
                raise ValueError("No such pending proposal")
            action, p = row[0], json.loads(row[1])
            result = dict(status="rejected")
            if approve:
                if action == "record_decision":
                    result = self._decide(db, p, True)
                elif action == "resolve_review":
                    result = self._resolve(db, p)
                elif action == "withdraw_evidence":
                    result = self._withdraw(db, p["evidence_id"], p["reason"], True)
                elif action == "team_evidence":
                    if db.execute("SELECT 1 FROM evidence WHERE owner='team' AND event_id=?", (p["event_id"],)).fetchone():
                        raise ValueError("The team already has evidence with this event_id. Reject this proposal.")
                    result = self._public(self._add_evidence(db, "team", p))
                else:
                    raise ValueError("Unknown proposal")
            db.execute("UPDATE proposals SET status=?, decided_by=?, decided_at=? WHERE id=?",
                       ("approved" if approve else "rejected", self.reader, memory.now(), proposal_id))
            self._event(db, "team", "proposal_approved" if approve else "proposal_rejected", proposal_id)
            return dict(proposal_id=proposal_id, result=result)
        return self._write(go)
