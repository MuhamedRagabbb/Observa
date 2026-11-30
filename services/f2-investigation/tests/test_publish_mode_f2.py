"""Follow-up evidence files are shared: the review service reads run folders as another user (uid 10001)."""
import os
import stat
import tempfile
import unittest
from pathlib import Path

from observa_investigation.agents.live_evidence import _publish_once


@unittest.skipIf(os.name == "nt", "POSIX file modes; Windows reports 0o666 for every file")
class PublishModeTests(unittest.TestCase):
    def test_follow_up_evidence_is_readable_by_other_users(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "live-abc.json"
            _publish_once(target, b"{}")
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)
            self.assertEqual(target.read_bytes(), b"{}")

    def test_existing_evidence_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "live-abc.json"
            target.write_bytes(b"first")
            _publish_once(target, b"second")
            self.assertEqual(target.read_bytes(), b"first")
