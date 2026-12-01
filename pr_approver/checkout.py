"""Bare clone cache + throwaway worktree at the PR head commit."""

import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .util import CACHE_DIR, run


def _bare_path(repo):
    owner, name = repo.split("/", 1)
    return CACHE_DIR / "repos" / owner / f"{name}.git"


@contextmanager
def pr_worktree(repo, number, head_sha, base_ref):
    """Yield (worktree_path, merge_base_sha). Worktree is always removed."""
    bare = _bare_path(repo)
    if not bare.exists():
        bare.parent.mkdir(parents=True, exist_ok=True)
        run(["gh", "repo", "clone", repo, str(bare), "--", "--bare", "--quiet"], timeout=1800)
    run(
        [
            "git",
            "-C",
            str(bare),
            "fetch",
            "--quiet",
            "--no-tags",
            "origin",
            f"+refs/pull/{number}/head:refs/pr/{number}",
            f"+refs/heads/{base_ref}:refs/prbase/{base_ref}",
        ],
        timeout=900,
    )
    merge_base = run(["git", "-C", str(bare), "merge-base", f"refs/prbase/{base_ref}", head_sha]).strip()
    work_root = CACHE_DIR / "work"
    work_root.mkdir(parents=True, exist_ok=True)
    wt = Path(tempfile.mkdtemp(prefix=f"{repo.replace('/', '-')}-{number}-", dir=work_root))
    wt.rmdir()  # git worktree add wants to create it
    try:
        run(
            ["git", "-C", str(bare), "worktree", "add", "--quiet", "--detach", str(wt), head_sha], timeout=900
        )
        yield wt, merge_base
    finally:
        try:
            run(["git", "-C", str(bare), "worktree", "remove", "--force", str(wt)])
        except Exception:
            shutil.rmtree(wt, ignore_errors=True)
            run(["git", "-C", str(bare), "worktree", "prune"])


def diff(worktree, base_sha, head_sha):
    return run(
        ["git", "-C", str(worktree), "diff", "--no-ext-diff", "--no-color", base_sha, head_sha], timeout=300
    )
