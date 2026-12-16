import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from decisions import DecisionMemory
from project import link, setting, workspace_for


class Workspaces(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "home"

    def folder(self, *parts):
        path = self.base.joinpath(*parts)
        path.mkdir(parents=True)
        return path

    def test_same_folder_name_does_not_share_memory(self):
        one, two = self.folder("a", "My App!"), self.folder("b", "My App!")
        self.assertIsNone(workspace_for(one, self.root, create=False))
        self.assertEqual(workspace_for(one, self.root), "my-app")
        self.assertEqual(workspace_for(two, self.root), "my-app-2")
        self.assertEqual(workspace_for(one, self.root), "my-app")

    def test_existing_memory_is_not_adopted_but_can_be_linked(self):
        DecisionMemory("shop", "alex", self.root)
        shop = self.folder("shop")
        self.assertEqual(workspace_for(shop, self.root), "shop-2")
        link(shop, "shop", self.root)
        self.assertEqual(workspace_for(shop, self.root), "shop")

    def test_worktrees_share_one_workspace(self):
        repo = self.folder("repo")
        def git(*args):
            subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                           check=True, capture_output=True)
        git("init")
        git("commit", "--allow-empty", "-m", "x")
        git("worktree", "add", str(self.base / "elsewhere"))
        self.assertEqual(workspace_for(repo, self.root), "repo")
        self.assertEqual(workspace_for(self.base / "elsewhere", self.root), "repo")

    def test_odd_names(self):
        self.assertEqual(workspace_for(self.folder("2026 日本"), self.root), "project-2026")
        self.assertEqual(workspace_for(self.folder("日本"), self.root), "project")

    def test_unset_options(self):
        for value in ("", "${user_config.vault}"):
            with mock.patch.dict("os.environ", {"SESSION_MEMORY_VAULT": value, "CLAUDE_PLUGIN_OPTION_VAULT": value}):
                self.assertIsNone(setting("VAULT"))


if __name__ == "__main__":
    unittest.main()
