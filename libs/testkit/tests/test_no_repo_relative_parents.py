"""Guard: no Python file reaches OUTSIDE its own top-level folder by counting `Path(__file__).parents[N]`.

Such paths silently break when a folder moves (monorepo plan, Phase 2). Paths to the repository root
or to a sibling folder must be written as `repo_root() / ...` (observa_testkit). Paths that stay inside
the file's own top-level folder (its package, its own fixtures, its own .env) are fine: they move with it.
"""
import re
import subprocess

from observa_testkit import repo_root

PATTERN = re.compile(r"Path\(__file__\)(?:\.resolve\(\))?\.(?:parents\[(\d+)\]|parent\.parent)")
SKIP_TOP_LEVEL = {"dummy-app"}  # own environment and its own phase (Phase 5)


def _tracked_python_files(root):
    listing = subprocess.run(["git", "ls-files", "*.py"], cwd=root, capture_output=True, text=True, check=True)
    return [line for line in listing.stdout.splitlines() if line.split("/")[0] not in SKIP_TOP_LEVEL]


def test_no_file_escapes_its_top_level_folder_by_counting_parents():
    root = repo_root()
    offenders = []
    for rel in _tracked_python_files(root):
        parts = rel.split("/")
        own_top = root / parts[0] if len(parts) > 1 else None  # a root-level file has no folder of its own
        source = (root / rel).read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(source.splitlines(), 1):
            for match in PATTERN.finditer(line):
                levels = int(match.group(1)) + 1 if match.group(1) is not None else 2  # parents[N] = N+1 ups
                target = (root / rel).parents[levels - 1]
                if own_top is None or not target.is_relative_to(own_top):
                    offenders.append(f"{rel}:{number}: {match.group(0)}")
    assert offenders == [], "use observa_testkit.repo_root() instead:\n" + "\n".join(offenders)
