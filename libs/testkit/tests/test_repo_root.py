"""repo_root(): one place that knows where the repository root is, so test paths survive folder moves."""
import tempfile
from pathlib import Path

import pytest

from observa_testkit import repo_root


def test_finds_the_repository_that_contains_this_file():
    root = repo_root()
    assert root.is_absolute()
    assert Path(__file__).resolve().is_relative_to(root)
    assert (root / "compose.yaml").is_file()  # the root compose entry point lives only at the top


def test_a_git_file_marks_a_worktree_root(tmp_path):
    (tmp_path / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
    deep = tmp_path / "services" / "f3-correlation" / "tests"
    deep.mkdir(parents=True)
    assert repo_root(deep) == tmp_path.resolve()


def test_a_git_directory_marks_a_clone_root(tmp_path):
    (tmp_path / ".git").mkdir()
    deep = tmp_path / "libs" / "f7-reports"
    deep.mkdir(parents=True)
    assert repo_root(deep) == tmp_path.resolve()


def test_outside_any_repository_it_says_so():
    with tempfile.TemporaryDirectory() as outside:  # the system temp folder, not inside this repo
        with pytest.raises(RuntimeError, match="OBSERVA_REPO_ROOT"):
            repo_root(Path(outside))


def test_the_environment_variable_overrides_discovery(tmp_path, monkeypatch):
    monkeypatch.setenv("OBSERVA_REPO_ROOT", str(tmp_path))
    assert repo_root() == tmp_path.resolve()


def test_an_environment_variable_naming_a_missing_folder_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv("OBSERVA_REPO_ROOT", str(tmp_path / "missing"))
    with pytest.raises(RuntimeError, match="missing"):
        repo_root()
