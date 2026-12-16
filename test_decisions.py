import asyncio
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from mcp import Client, StdioServerParameters

import memory
from decisions import DecisionMemory

HERE = Path(__file__).resolve().parent


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.a = self.open("alex")
        self.b = self.open("jamie")

    def open(self, reader):
        return DecisionMemory("pilot", reader, self.root.name)

    def at(self, stamp):
        return mock.patch.object(memory, "now", lambda: stamp)

    def decide(self, who, slug, text="Use React", **kw):
        return who.record_decision(slug, slug, text, "meeting notes", ["The storefront runs React"], **kw)

    def team(self, slug, **kw):
        p = self.decide(self.a, slug, team=True, **kw)
        return self.b.decide_proposal(p["proposal_id"], True)["result"]

    def evidence(self, who, eid="release-218", **kw):
        return who.check_evidence(eid, "release record", "Vue went live", "2026-05-08", **kw)

    def judge(self, who, check, flagged=()):
        return who.record_verdicts(check["evidence"]["id"], [
            dict(decision_id=d["id"], revision=d["revision"], reason="compared",
                 verdict="needs_review" if d["id"] in flagged else "unaffected") for d in check["compare_with"]])


class Checks(Base):
    def test_unrecorded_dependency_is_still_compared(self):
        self.decide(self.a, "scaffold")
        self.decide(self.a, "admin-app")
        check = self.evidence(self.a)
        self.assertEqual({d["id"] for d in check["compare_with"]}, {"me:scaffold", "me:admin-app"})
        self.assertTrue(self.judge(self.a, check, {"me:scaffold"})["complete"])
        state = self.a.open_decisions()
        self.assertEqual(state["needs_review"], 1)
        self.assertEqual([d["id"] for d in state["decisions"] if d["flags"]], ["me:scaffold"])

    def test_unfinished_check_stays_visible(self):
        for i in range(30):
            self.decide(self.a, f"d-{i}")
        check = self.evidence(self.a)
        self.assertEqual((len(check["compare_with"]), check["remaining_after_this_batch"], check["complete"]), (25, 5, False))
        self.assertEqual(self.judge(self.a, check)["remaining"], 5)
        again = self.open("alex")
        self.assertEqual(again.open_decisions()["unfinished_checks"][0]["decisions_left"], 5)
        rest = again.continue_check(check["evidence"]["id"])
        self.assertTrue(self.judge(again, rest)["complete"])
        self.assertEqual(again.open_decisions()["unfinished_checks"], [])

    def test_later_decision_is_not_compared_with_old_evidence(self):
        self.evidence(self.a)
        self.decide(self.a, "new")
        self.assertEqual(self.a.open_decisions()["unfinished_checks"], [])

    def test_retries_and_reused_ids(self):
        self.decide(self.a, "scaffold")
        one, two = self.evidence(self.a), self.evidence(self.a)
        self.assertEqual(one["evidence"]["id"], two["evidence"]["id"])
        self.assertTrue(two["already_recorded"])
        with self.assertRaises(ValueError):
            self.a.check_evidence("release-218", "release record", "Svelte went live", "2026-05-08")
        self.judge(self.a, one, {"me:scaffold"})
        cursor = self.a.what_changed()["cursor"]
        self.judge(self.a, one, {"me:scaffold"})
        self.assertEqual(self.a.what_changed(cursor)["changes"], [])
        with self.assertRaises(ValueError):  # a flag cannot be quietly cleared
            self.judge(self.a, one)

    def test_stale_verdict_and_all_or_nothing(self):
        x = self.decide(self.a, "one")
        self.decide(self.a, "two")
        check = self.evidence(self.a)
        self.decide(self.a, "one", "Use Preact", expected_revision=x["revision"])
        with self.assertRaises(ValueError):
            self.judge(self.a, check)
        self.assertEqual(self.a.open_decisions()["unfinished_checks"][0]["decisions_left"], 2)


class Reviews(Base):
    def flagged(self):
        d = self.decide(self.a, "scaffold")
        check = self.evidence(self.a)
        self.judge(self.a, check, {"me:scaffold"})
        return d, check["evidence"]["id"]

    def test_change_keeps_history(self):
        d, eid = self.flagged()
        with self.assertRaises(ValueError):
            self.a.resolve_review("me:scaffold", d["revision"] + 9, "kept", "x")
        out = self.a.resolve_review("me:scaffold", d["revision"], "changed", "Vue is live", new_decision="Use Vue",
                                    new_source="release-218", new_assumptions=["The storefront runs Vue"])
        self.assertEqual(out["closed_evidence"], [eid])
        self.assertEqual(self.a.open_decisions()["needs_review"], 0)
        self.assertEqual(self.a.read("me:scaffold", True)["previous"][0]["state"], "Use React")
        # Withdrawing the evidence that caused the change reopens it.
        self.assertEqual(self.a.withdraw_evidence(eid, "rollback")["reopened_decisions"], ["me:scaffold"])
        self.assertEqual(self.a.open_decisions()["needs_review"], 1)

    def test_retired_decision_returns_if_its_reason_is_withdrawn(self):
        d, eid = self.flagged()
        self.a.resolve_review("me:scaffold", d["revision"], "retired", "Vue is live")
        self.assertEqual(self.a.open_decisions()["total"], 0)
        self.a.withdraw_evidence(eid, "the release never shipped")
        self.assertEqual(self.a.open_decisions()["decisions"][0]["status"], "retired")

    def test_withdrawal_before_review_clears_the_flag(self):
        _, eid = self.flagged()
        self.assertEqual(self.a.withdraw_evidence(eid, "wrong file")["reopened_decisions"], [])
        self.assertEqual(self.a.open_decisions()["needs_review"], 0)

    def test_independent_support_is_shown(self):
        e1 = self.evidence(self.a, "e1")["evidence"]["id"]
        e2 = self.evidence(self.a, "e2")["evidence"]["id"]
        self.decide(self.a, "vue", "Use Vue", based_on=[e1, e2])
        self.a.withdraw_evidence(e1, "duplicate log")
        d = self.a.open_decisions()["decisions"][0]
        self.assertEqual((d["flags"][0]["why"], d["supporting_evidence"]), ("withdrawn_support", [e2]))

    def test_plain_edit_keeps_assumptions(self):
        d = self.decide(self.a, "scaffold")
        self.a.save("scaffold", "scaffold", "Use React 20", "notes", kind="decision", expected_revision=d["revision"])
        self.assertEqual(self.a.read("me:scaffold")["assumptions"], ["The storefront runs React"])
        with self.assertRaises(ValueError):
            self.a.save("scaffold", "x", "x", "x", kind="fact", expected_revision=d["revision"] + 1)

    def test_kept_repins_changed_link(self):
        page = self.a.save("platform", "Platform", "React", "release 7")
        d = self.decide(self.a, "scaffold", depends_on={"me:platform": page["revision"]})
        self.a.save("platform", "Platform", "React 20", "release 8", expected_revision=page["revision"])
        self.assertEqual(self.a.open_decisions()["needs_review"], 1)
        self.a.resolve_review("me:scaffold", d["revision"], "kept", "still React")
        self.assertEqual(self.a.open_decisions()["needs_review"], 0)

    def test_then_versus_now(self):
        with self.at("2026-05-04T09:00:00+00:00"):
            d = self.decide(self.a, "scaffold")
        with self.at("2026-05-10T09:00:00+00:00"):
            self.judge(self.a, self.evidence(self.a), {"me:scaffold"})
            self.a.resolve_review("me:scaffold", d["revision"], "changed", "Vue is live", new_decision="Use Vue", new_source="release-218")
        then = self.a.decision_as_of("me:scaffold", "2026-05-09T12:00:00Z")
        self.assertEqual(then["decision_then"]["state"], "Use React")
        self.assertEqual(then["evidence_known_then"], [])
        self.assertTrue(then["learned_later"][0]["already_true_then"])
        self.assertEqual(self.a.decision_as_of("me:scaffold", "2026-05-12T00:00:00Z")["decision_then"]["state"], "Use Vue")
        self.assertIsNone(self.a.decision_as_of("me:scaffold", "2026-05-01T00:00:00Z")["decision_then"])


class Teams(Base):
    def test_assistant_can_only_propose(self):
        p = self.decide(self.a, "scaffold", team=True)
        self.assertEqual(self.decide(self.a, "scaffold", team=True)["proposal_id"], p["proposal_id"])
        self.assertEqual(self.b.open_decisions()["total"], 0)
        self.b.decide_proposal(p["proposal_id"], True)
        self.assertEqual(self.b.open_decisions()["decisions"][0]["id"], "team:scaffold")
        with self.assertRaises(ValueError):
            self.b.decide_proposal(p["proposal_id"], True)

    def test_stale_proposal_does_not_overwrite(self):
        d = self.team("scaffold")
        one = self.a.resolve_review("team:scaffold", d["revision"], "retired", "done")
        two = self.b.resolve_review("team:scaffold", d["revision"], "changed", "new", new_decision="Use Vue", new_source="s")
        self.b.decide_proposal(two["proposal_id"], True)
        with self.assertRaises(ValueError):
            self.b.decide_proposal(one["proposal_id"], True)
        self.assertEqual(self.a.read("team:scaffold")["state"], "Use Vue")
        self.assertEqual([p["id"] for p in self.a.proposals()], [one["proposal_id"]])

    def test_private_evidence_never_leaks(self):
        d = self.team("scaffold")
        check = self.a.check_evidence("secret", "private memo", "Acquisition of Zebra planned", "2026-05-08")
        self.judge(self.a, check, {"team:scaffold"})
        self.decide(self.a, "mine", "Buy Zebra")
        self.assertEqual(self.a.open_decisions()["needs_review"], 1)
        seen = json.dumps([self.b.open_decisions(), self.b.what_changed(), self.b.browse(),
                           self.b.decision_as_of("team:scaffold", "2099-01-01T00:00:00Z")])
        for word in ("Zebra", "secret", "memo", "me:mine"):
            self.assertNotIn(word, seen)
        self.assertEqual(self.b.open_decisions()["needs_review"], 0)
        for call in (lambda: self.b.continue_check(check["evidence"]["id"]),
                     lambda: self.b.withdraw_evidence(check["evidence"]["id"], "x"),
                     lambda: self.b.forget_evidence(check["evidence"]["id"])):
            with self.assertRaises(ValueError):
                call()
        self.a.dismiss_private_flag("team:scaffold", check["evidence"]["id"], "not relevant")
        self.assertEqual(self.a.open_decisions()["needs_review"], 0)
        self.assertEqual(self.b.read("team:scaffold")["revision"], d["revision"])

    def test_team_withdrawal_reaches_another_readers_private_decision(self):
        p = self.evidence(self.a, team=True)
        eid = self.b.decide_proposal(p["proposal_id"], True)["result"]["id"]
        self.decide(self.b, "mine", "Use Vue", based_on=[eid])
        w = self.a.withdraw_evidence(eid, "rollback")
        self.assertEqual(w["status"], "waiting_for_approval")
        out = self.a.decide_proposal(w["proposal_id"], True)["result"]
        self.assertEqual(out["reopened_decisions"], [])  # alex is not told that jamie has one
        self.assertEqual(self.b.open_decisions()["needs_review"], 1)

    def test_two_writers(self):
        d = self.decide(self.a, "race")
        results = []

        def go(text):
            try:
                results.append(self.open("alex").resolve_review("me:race", d["revision"], "changed", "r",
                                                                new_decision=text, new_source="s")["status"])
            except ValueError:
                results.append("conflict")
        threads = [threading.Thread(target=go, args=(t,)) for t in ("A", "B")]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(results), ["conflict", "saved"])


class Deletion(Base):
    def test_deleted_content_is_gone_from_the_file(self):
        d = self.decide(self.a, "quokka-plan", "Quokka launch")
        check = self.a.check_evidence("quokka-event", "memo", "Quokka delayed", "2026-05-08")
        self.judge(self.a, check, {"me:quokka-plan"})
        self.assertEqual(self.a.forget_evidence(check["evidence"]["id"])["check_wording_of"], ["me:quokka-plan"])
        self.a.forget("quokka-plan", d["revision"])
        self.assertNotIn("quokka", json.dumps([self.a.what_changed(), self.a.open_decisions()]).lower())
        self.assertNotIn(b"quokka", self.a.path.read_bytes().lower())

    def test_team_page_deletion_removes_proposals(self):
        d = self.team("quokka")
        self.a.resolve_review("team:quokka", d["revision"], "retired", "quokka done")
        self.b.forget("quokka", d["revision"], team=True)
        self.assertNotIn(b"quokka", self.a.path.read_bytes().lower())


class OverMCP(Base):
    def client(self, reader):
        return Client(StdioServerParameters(command=sys.executable, args=[
            str(HERE / "server.py"), "--root", self.root.name, "--workspace", "pilot", "--reader", reader]))

    def test_second_assistant_picks_up_the_review(self):
        async def call(c, name, **args):
            result = await c.call_tool(name, args)
            self.assertFalse(result.is_error, result)
            return json.loads(result.content[0].text)

        async def run():
            async with self.client("alex") as c:
                names = {t.name for t in (await c.list_tools()).tools}
                self.assertFalse({n for n in names if "approve" in n or "proposal" in n})
                for slug in ("scaffold", "admin-app"):
                    await call(c, "record_decision", slug=slug, title=slug, decision="Use React", source="notes",
                               assumptions=["React stays"])
                cursor = (await call(c, "what_changed"))["cursor"]
                check = await call(c, "check_evidence", event_id="release-218", source="release", excerpt="Vue is live",
                                   effective_on="2026-05-08")
                await call(c, "record_verdicts", evidence_id=check["evidence"]["id"], verdicts=[
                    dict(decision_id=d["id"], revision=d["revision"], reason="storefront only",
                         verdict="needs_review" if d["id"] == "me:scaffold" else "unaffected") for d in check["compare_with"]])
            async with self.client("alex") as c:
                view = await call(c, "get_context")
                self.assertEqual([d["id"] for d in view["decisions"]["needs_review"]], ["me:scaffold"])
                changed = await call(c, "what_changed", since=cursor)
                self.assertEqual([d["id"] for d in changed["decisions_to_review"]], ["me:scaffold"])
                self.assertIn("scaffold", (await c.read_resource("memory://decisions/open")).contents[0].text)
                bad = await c.call_tool("record_verdicts", dict(evidence_id=1, verdicts=[dict(
                    decision_id="me:scaffold", revision=1, verdict="approved", reason="x")]))
                self.assertTrue(bad.is_error)
        asyncio.run(run())

    def test_admin_command(self):
        self.decide(self.a, "scaffold", team=True)
        def admin(*args):
            return subprocess.run([sys.executable, str(HERE / "admin.py"), "--workspace", "pilot", "--root", self.root.name, *args],
                                  capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(json.loads(admin("list").stdout)[0]["change"]["slug"], "scaffold")
        self.assertEqual(admin("approve", "1").returncode, 0)
        self.assertIn("Not done", admin("approve", "1").stderr)
        self.assertEqual(self.b.open_decisions()["total"], 1)


if __name__ == "__main__":
    unittest.main()
