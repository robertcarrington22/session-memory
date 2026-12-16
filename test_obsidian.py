import unittest
from pathlib import Path

from obsidian import Vault, parse
from test_decisions import Base


class Sync(Base):
    def setUp(self):
        super().setUp()
        self.vault = Path(self.root.name) / "vault"
        (self.vault / ".obsidian").mkdir(parents=True)

    def sync(self, who=None):
        return Vault(who or self.a, self.vault).sync(settle=0)

    def note(self, name, folder="Decisions"):
        return self.vault / "Pilot" / folder / (name + ".md")

    def edit(self, path, old, new):
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")

    def page(self, slug="scaffold"):
        return self.a.read("me:" + slug)

    def test_project_with_nothing_saved_adds_no_folder(self):
        self.assertEqual(self.sync()["written"], 0)
        self.assertFalse((self.vault / "Pilot").exists())
        self.decide(self.a, "scaffold")
        self.sync()
        self.assertTrue(self.note("scaffold").exists())

    def test_round_trip_is_stable(self):
        self.decide(self.a, "scaffold", "# Use React: \"always\" — no 'maybe' é", next_step="- ship")
        self.a.save("platform", "Platform", "React", "release 7")
        self.assertEqual(self.sync()["written"], 3)
        again = self.sync()
        self.assertEqual((again["written"], again["imported"]), (0, []))
        self.assertEqual(self.page()["revision"], 1)

    def test_edit_and_my_notes(self):
        self.decide(self.a, "scaffold")
        self.sync()
        self.edit(self.note("scaffold"), "Use React", "Use Preact\nfor now")
        self.edit(self.note("scaffold"), "## My notes\n", "## My notes\nsecret thought\n## Decision\nnot this\n")
        self.assertEqual(self.sync()["imported"], ["scaffold"])
        self.assertEqual(self.page()["state"], "Use Preact for now")
        self.assertEqual(self.page()["assumptions"], ["The storefront runs React"])
        self.assertNotIn(b"secret thought", self.a.path.read_bytes())
        self.assertIn("secret thought\n## Decision\nnot this", self.note("scaffold").read_text(encoding="utf-8"))
        self.assertEqual(self.sync()["written"], 0)

    def test_conflict_keeps_both(self):
        d = self.decide(self.a, "scaffold")
        self.sync()
        self.edit(self.note("scaffold"), "Use React", "Use Svelte")
        self.decide(self.a, "scaffold", "Use Vue", expected_revision=d["revision"])
        report = self.sync()
        self.assertEqual(len(report["conflicts"]), 1)
        self.assertEqual(self.page()["state"], "Use Vue")
        self.assertIn("Use Vue", self.note("scaffold").read_text(encoding="utf-8"))
        kept = (self.vault / "Pilot" / "Conflicts" / report["conflicts"][0]).read_text(encoding="utf-8")
        self.assertIn("Use Svelte", kept)
        self.assertEqual(self.sync()["conflicts"], [])

    def test_review_closed_from_obsidian(self):
        for slug in ("keep", "change", "retire"):
            self.decide(self.a, slug)
        self.judge(self.a, self.evidence(self.a), {"me:keep", "me:change", "me:retire"})
        self.sync()
        self.assertIn("Needs review", self.note("keep").read_text(encoding="utf-8"))
        self.edit(self.note("keep"), "outcome: null", "outcome: kept")
        self.edit(self.note("retire"), "outcome: null", "outcome: retired")
        self.edit(self.note("change"), "Use React", "Use Vue")
        self.assertEqual(len(self.sync()["imported"]), 3)
        state = self.a.open_decisions()
        self.assertEqual((state["total"], state["needs_review"]), (2, 0))
        self.assertEqual(self.page("change")["state"], "Use Vue")
        self.assertNotIn("outcome: kept", self.note("keep").read_text(encoding="utf-8"))
        self.assertEqual(self.sync()["imported"], [])

    def test_unreadable_edit_is_left_alone(self):
        self.decide(self.a, "scaffold")
        self.sync()
        self.edit(self.note("scaffold"), "- The storefront runs React\n", "")
        before = self.note("scaffold").read_text(encoding="utf-8")
        self.assertEqual(len(self.sync()["skipped"]), 1)
        self.assertEqual(self.note("scaffold").read_text(encoding="utf-8"), before)
        self.assertEqual(self.page()["assumptions"], ["The storefront runs React"])

    def test_recent_edit_waits(self):
        self.decide(self.a, "scaffold")
        self.sync()
        self.edit(self.note("scaffold"), "Use React", "Use Rea")
        self.assertEqual(Vault(self.a, self.vault).sync(settle=60)["imported"], [])
        self.assertIn("Use Rea\n", self.note("scaffold").read_text(encoding="utf-8"))

    def test_own_fresh_writes_do_not_block_the_next_one(self):
        self.decide(self.a, "scaffold")
        Vault(self.a, self.vault).sync(settle=60)
        self.judge(self.a, self.evidence(self.a), {"me:scaffold"})
        Vault(self.a, self.vault).sync(settle=60)
        self.assertIn("needs_review: true", self.note("scaffold").read_text(encoding="utf-8"))

    def test_moved_note_and_foreign_files(self):
        d = self.decide(self.a, "scaffold")
        self.sync()
        other = self.vault / "Pilot" / "Decisions" / "shopping.md"
        other.write_text("milk", encoding="utf-8")
        moved = self.vault / "Pilot" / "renamed.md"
        self.note("scaffold").rename(moved)
        self.decide(self.a, "scaffold", "Use Vue", expected_revision=d["revision"])
        self.sync()
        self.assertIn("Use Vue", moved.read_text(encoding="utf-8"))
        self.assertFalse(self.note("scaffold").exists())
        self.assertEqual(other.read_text(encoding="utf-8"), "milk")

    def test_forget_removes_note_but_keeps_my_notes(self):
        a, b = self.decide(self.a, "one"), self.decide(self.a, "two")
        self.sync()
        self.edit(self.note("two"), "## My notes\n", "## My notes\nkeep me\n")
        self.a.forget("one", a["revision"])
        self.a.forget("two", b["revision"])
        self.sync()
        self.assertFalse(self.note("one").exists())
        self.assertEqual(self.note("two").read_text(encoding="utf-8"), "keep me\n")

    def test_wrong_database_does_not_delete_notes(self):
        self.decide(self.a, "scaffold")
        self.sync()
        from messages import AgentMemory
        empty = AgentMemory("pilot", "alex", Path(self.root.name) / "elsewhere")
        with self.assertRaises(ValueError):
            self.sync(empty)
        self.assertTrue(self.note("scaffold").exists())

    def test_team_edit_is_only_proposed(self):
        self.team("scaffold")
        self.sync()
        self.edit(self.note("scaffold"), "Use React", "Use Vue")
        self.assertEqual(self.sync()["proposed"], ["scaffold"])
        self.assertEqual(self.a.read("team:scaffold")["state"], "Use React")
        self.assertEqual(self.a.proposals()[0]["change"]["new_decision"], "Use Vue")

    def test_same_titles_and_index(self):
        for slug in ("a", "b"):
            self.a.record_decision(slug, "Same: title?", "x " + slug, "s", ["y"])
        self.sync()
        self.assertEqual(len(list((self.vault / "Pilot" / "Decisions").glob("*.md"))), 2)
        index = (self.vault / "Pilot" / "Pilot index.md").read_text(encoding="utf-8")
        self.assertIn("Open decisions (2)", index)
        self.assertEqual(self.sync()["written"], 0)
        self.assertIsNone(parse("no frontmatter")[0])


if __name__ == "__main__":
    unittest.main()
