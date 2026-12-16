import asyncio
import json
import sys
import threading
import unittest
from pathlib import Path

from mcp import Client, StdioServerParameters

from messages import MAX_THREAD
from obsidian import Vault
from test_decisions import HERE, Base


class Messages(Base):
    def ids(self, agent, who=None):
        return [m["id"] for m in (who or self.a).inbox(agent)["messages"]]

    def test_note_is_delivered_once_to_the_right_agent(self):
        self.a.send("claude-opus", "codex", "Please look at the parser")
        self.assertEqual(self.ids("gemini"), [])
        self.assertEqual(self.ids("Codex"), [1])
        self.assertEqual(self.ids("codex"), [])
        self.assertEqual(self.ids("claude-opus"), [])
        self.assertEqual(self.a.waiting(), {})

    def test_note_to_anyone_reaches_each_agent(self):
        self.a.send("opus", "anyone", "Main is frozen")
        self.assertEqual((self.ids("codex"), self.ids("gemini"), self.ids("opus")), ([1], [1], []))

    def test_task_is_claimed_once_and_closed_by_the_reply(self):
        self.a.send("opus", "anyone", "Review release 218", kind="task")
        self.assertEqual((self.ids("codex"), self.ids("codex")), ([1], [1]))
        results = []

        def take(name):
            try:
                results.append(self.open("alex").claim(name, 1)["claimed_by"])
            except ValueError:
                results.append("taken")
        threads = [threading.Thread(target=take, args=(n,)) for n in ("codex", "gemini")]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(results.count("taken"), 1)
        winner = next(r for r in results if r != "taken")
        loser = "gemini" if winner == "codex" else "codex"
        self.assertEqual(self.ids(loser), [])
        with self.assertRaises(ValueError):
            self.a.send(loser, "opus", "I did it too", reply_to=1)
        self.a.send(winner, "opus", "Done", reply_to=1)
        self.assertEqual(self.a.waiting(), {"opus": 1})
        self.assertEqual([m["body"] for m in self.a.thread(2)["messages"]], ["Review release 218", "Done"])
        self.assertEqual(self.ids(winner), [])

    def test_other_people_cannot_read_or_answer(self):
        self.a.send("opus", "anyone", "private plan")
        self.assertEqual(self.ids("codex", self.b), [])
        self.assertEqual(self.b.waiting(), {})
        for call in (lambda: self.b.thread(1), lambda: self.b.send("x", "opus", "hi", reply_to=1), lambda: self.b.forget_thread(1)):
            with self.assertRaises(ValueError):
                call()

    def test_endless_thread_returns_to_the_user(self):
        self.a.send("opus", "codex", "ping")
        for i in range(1, MAX_THREAD):
            self.a.send(*(("codex", "opus") if i % 2 else ("opus", "codex")), "again", reply_to=i)
        with self.assertRaises(ValueError):
            self.a.send("codex", "opus", "again", reply_to=MAX_THREAD)

    def test_bad_input(self):
        for args in (("anyone", "codex", "x"), ("opus", "opus", "x"), ("opus", "codex", " "), ("opus", "codex", "x" * 4001)):
            with self.assertRaises(ValueError):
                self.a.send(*args)
        with self.assertRaises(ValueError):
            self.a.send("opus", "codex", "x", pages=["me:missing"])

    def test_obsidian_log_and_deletion(self):
        vault = Path(self.root.name) / "vault"
        (vault / ".obsidian").mkdir(parents=True)
        self.decide(self.a, "scaffold")
        self.a.send("opus", "codex", "quokka\n# not a heading", pages=["scaffold"])
        Vault(self.a, vault).sync(settle=0)
        log = vault / "Pilot" / "Pilot agent messages.md"
        self.assertIn("> quokka # not a heading", log.read_text(encoding="utf-8"))
        self.assertEqual(Vault(self.a, vault).sync(settle=0)["written"], 0)
        self.a.forget_thread(1)
        Vault(self.a, vault).sync(settle=0)
        self.assertFalse(log.exists())
        self.assertNotIn(b"quokka", self.a.path.read_bytes())

    def test_live_exchange_between_two_connected_agents(self):
        def client():
            return Client(StdioServerParameters(command=sys.executable, args=[
                str(HERE / "server.py"), "--root", self.root.name, "--workspace", "pilot", "--reader", "alex"]))

        async def call(c, name, **args):
            result = await c.call_tool(name, args)
            self.assertFalse(result.is_error, result)
            return json.loads(result.content[0].text)

        async def run():
            async with client() as one, client() as two:
                await call(one, "send_message", agent="opus", to="codex", body="Which port?", kind="task")

                async def answer():
                    task = (await call(two, "read_messages", agent="codex", wait_seconds=10))["messages"][0]
                    await asyncio.sleep(1.5)
                    await call(two, "send_message", agent="codex", to="opus", body="8777", reply_to=task["id"])
                reply, _ = await asyncio.gather(call(one, "read_messages", agent="opus", wait_seconds=20), answer())
                self.assertEqual(reply["messages"][0]["body"], "8777")
                self.assertIn("not by the user", reply["about"])
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
