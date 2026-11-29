"""Test-only helpers shared by every OBSERVA package.

repo_root() is the single place that knows where the repository root is, so test fixtures and paths
are written as `repo_root() / "fixtures" / ...` instead of counting `Path(__file__).parents[N]`,
which breaks whenever a folder moves.
"""
from __future__ import annotations

import os
from pathlib import Path

__all__ = ["repo_root"]

_ENV = "OBSERVA_REPO_ROOT"


def repo_root(start: Path | None = None) -> Path:
    """Return the absolute repository root.

    OBSERVA_REPO_ROOT wins when set (it must name an existing folder). Otherwise walk up from
    `start` (default: this module's own folder) to the first folder holding `.git`, which is a
    directory in a clone and a file in a git worktree. Raise RuntimeError when neither applies.
    """
    override = os.environ.get(_ENV)
    if override:
        root = Path(override).resolve()
        if not root.is_dir():
            raise RuntimeError(f"{_ENV} points to a folder that does not exist: {root}")
        return root
    here = Path(start if start is not None else __file__).resolve()
    for folder in (here, *here.parents):
        if (folder / ".git").exists():
            return folder
    raise RuntimeError(f"No repository root above {here}: run inside a git checkout or set {_ENV}.")
