"""Published run files are shared: the review service reads them as another user (uid 10001)."""
import os
import stat
import tempfile
import unittest
from pathlib import Path

from recommendation_agent.docker.watch import publish


@unittest.skipIf(os.name == "nt", "POSIX file modes; Windows reports 0o666 for every file")
class PublishModeTests(unittest.TestCase):
    def test_published_file_is_readable_by_other_users(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "f4" / "output.json"
            publish(target, "{}")
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)
            self.assertEqual(target.read_text(encoding="utf-8"), "{}")
