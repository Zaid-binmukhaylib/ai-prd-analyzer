import os
import shutil
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path


os.environ.setdefault("OPENROUTER_API_KEY", "test-key")

from utils.workspace_cleanup import purge_expired


class WorkspaceCleanupTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name)
        self.addCleanup(self._temporary.cleanup)

    def _aged_directory(self, name: str, age_days: float) -> Path:
        path = self.root / name
        path.mkdir()
        (path / "page_1.png").write_bytes(b"x")
        stamp = time.time() - age_days * 86400
        os.utime(path, (stamp, stamp))
        return path

    def _aged_file(self, name: str, age_days: float) -> Path:
        path = self.root / name
        path.write_bytes(b"x")
        stamp = time.time() - age_days * 86400
        os.utime(path, (stamp, stamp))
        return path

    def test_removes_entries_older_than_retention(self):
        stale = self._aged_directory("stale_run", age_days=30)

        removed = purge_expired([self.root], retention_days=7)

        self.assertEqual(removed, 1)
        self.assertFalse(stale.exists())

    def test_keeps_entries_inside_retention(self):
        fresh = self._aged_directory("fresh_run", age_days=1)

        removed = purge_expired([self.root], retention_days=7)

        self.assertEqual(removed, 0)
        self.assertTrue(fresh.exists())

    def test_removes_stale_loose_files(self):
        stale = self._aged_file("old.pdf", age_days=30)
        fresh = self._aged_file("new.pdf", age_days=0)

        purge_expired([self.root], retention_days=7)

        self.assertFalse(stale.exists())
        self.assertTrue(fresh.exists())

    def test_zero_retention_disables_cleanup(self):
        stale = self._aged_directory("stale_run", age_days=365)

        removed = purge_expired([self.root], retention_days=0)

        self.assertEqual(removed, 0)
        self.assertTrue(stale.exists())

    def test_missing_directory_is_ignored(self):
        self.assertEqual(
            purge_expired([self.root / "nope"], retention_days=7),
            0,
        )

    def test_cleanup_survives_undeletable_entry(self):
        stale = self._aged_directory("stale_run", age_days=30)
        other = self._aged_directory("other_run", age_days=30)

        real_rmtree = shutil.rmtree

        def failing_rmtree(path, *args, **kwargs):
            if Path(path) == stale:
                raise OSError("file in use")
            return real_rmtree(path, *args, **kwargs)

        with unittest.mock.patch("shutil.rmtree", side_effect=failing_rmtree):
            removed = purge_expired([self.root], retention_days=7)

        self.assertEqual(removed, 1)
        self.assertTrue(stale.exists())
        self.assertFalse(other.exists())


if __name__ == "__main__":
    unittest.main()
