"""Direct tests for removing finished coding worktrees."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from floydbot import coding
from floydbot.store import Store


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True, check=True)


class WorktreeCleanupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / 'data')
        self.repo = Path(self.tmp.name) / 'repo'
        self.repo.mkdir()
        git(self.repo, 'init')
        (self.repo / 'app.txt').write_text('source')
        git(self.repo, 'add', 'app.txt')
        git(self.repo, '-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-m', 'init')
        self.target = self.store.directory / 'worktrees' / 'r1'
        git(self.repo, 'worktree', 'add', '--detach', str(self.target))
        self.store.put('runs', {'id': 'r1', 'status': 'complete', 'workspace_original': str(self.repo)})

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_cleanup_removes_finished_worktree_and_git_registration(self):
        self.assertEqual([item['run_id'] for item in coding.worktrees(self.store)], ['r1'])
        plan = coding.cleanup_worktrees(self.store)
        self.assertEqual([item['run_id'] for item in plan['worktrees']], ['r1'])
        self.assertTrue(self.target.exists())
        result = coding.cleanup_worktrees(self.store, confirm=True)
        self.assertEqual(result['removed'], ['r1'])
        self.assertFalse(self.target.exists())
        self.assertNotIn(str(self.target), git(self.repo, 'worktree', 'list', '--porcelain').stdout)

    def test_cleanup_keeps_a_worktree_for_an_active_run(self):
        self.store.put('runs', {'id': 'r1', 'status': 'running', 'workspace_original': str(self.repo)})
        result = coding.cleanup_worktrees(self.store, confirm=True)
        self.assertEqual(result['kept_active'], 1)
        self.assertEqual(result['removed'], [])
        self.assertTrue(self.target.exists())


if __name__ == '__main__':
    unittest.main()
