"""Re-investigation checkpoints land in shared run folders that the root-run F3/F4 workers also read."""
import os
import stat

import pytest

from observa_review_service.adapters.f2_reinvestigator import _publish


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes; Windows reports 0o666 for every file")
def test_published_checkpoint_is_readable_by_other_users(tmp_path):
    target = tmp_path / "f6" / "REQ-1" / "f2.json"
    _publish(target, "{}")
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    assert target.read_text(encoding="utf-8") == "{}"
