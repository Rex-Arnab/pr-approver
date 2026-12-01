"""Turn reviewer findings into a GitHub action. Pure function: code decides, not the LLM.

Team rule: any major issue -> COMMENT (one-liners). No major issue -> APPROVE.
"""

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

APPROVE = "APPROVE"
COMMENT = "COMMENT"
NEEDS_HUMAN = "NEEDS_HUMAN"
POSTED_SEVERITIES = ("critical", "major")


@dataclass
class Decision:
    event: str
    reason: str


def sync_reason(pr, env_branches):
    """Why this is a branch-sync PR (approved with no checks), or None.

    Sync = one env branch merged into another (staging -> production), or a PR where one side is an
    env branch and the title names an env-to-env sync ("Production to Future Sync",
    "Sync production into staging"). Forks never count.
    """
    if pr.get("isCrossRepository") or not env_branches:
        return None
    envs = {b.lower() for b in env_branches}
    head, base = (pr.get("headRefName") or "").lower(), (pr.get("baseRefName") or "").lower()
    if head in envs and base in envs and head != base:
        return f"sync PR ({head} -> {base})"
    if head not in envs and base not in envs:
        return None
    title = pr.get("title") or ""
    alt = "|".join(re.escape(b) for b in sorted(envs))
    arrow = re.search(rf"\b({alt})\s*(to|->|→)\s*({alt})\b", title, re.I)
    named = {m.lower() for m in re.findall(rf"\b({alt})\b", title, re.I)}
    if arrow or (re.search(r"\bsync", title, re.I) and len(named) >= 2):
        return f"sync PR ({head} -> {base}, title)"
    return None


def trusted_author_reason(pr, trusted_authors):
    """Team rule: PRs by these GitHub logins are approved with no checks. Forks never count."""
    if pr.get("isCrossRepository") or not trusted_authors:
        return None
    login = ((pr.get("author") or {}).get("login") or "").lower()
    if login and login in {a.lower() for a in trusted_authors}:
        return f"trusted author ({login})"
    return None


def devops_reason(pr, changed_files, devops_authors, devops_paths):
    """Team rule: a devops-team PR that touches devops files is approved with no checks."""
    if pr.get("isCrossRepository") or not devops_authors or not devops_paths:
        return None
    login = ((pr.get("author") or {}).get("login") or "").lower()
    if not login or login not in {a.lower() for a in devops_authors}:
        return None
    hits = guard_hits(changed_files, devops_paths)
    if hits:
        return f"devops change by devops team ({login}): " + ", ".join(hits[:3])
    return None


def guard_hits(changed_files, guard_paths):
    hits = []
    for f in changed_files:
        p = PurePosixPath(f)
        if any(p.full_match(g) for g in guard_paths):
            hits.append(f)
    return hits


def decide(review, changed_files, guard_paths, error=None, too_big=False, approve_too_big=False):
    if too_big:
        if approve_too_big:  # team rule: too big to review -> approve, no checks
            return Decision(APPROVE, "PR is larger than the auto-review limit (approved, not reviewed)")
        return Decision(NEEDS_HUMAN, "PR is larger than the auto-review limit")
    if error or review is None:
        return Decision(NEEDS_HUMAN, f"review failed: {error or 'no output'}")
    major = [f for f in review["findings"] if f["severity"] in POSTED_SEVERITIES]
    if major:
        return Decision(COMMENT, f"{len(major)} major issue(s)")
    guarded = guard_hits(changed_files, guard_paths)
    if guarded:
        # Guarded paths need a clean review: any finding (even minor) -> a human looks.
        if review["findings"]:
            return Decision(
                NEEDS_HUMAN,
                f"touches guarded paths with {len(review['findings'])} minor finding(s): "
                + ", ".join(guarded[:5]),
            )
        return Decision(APPROVE, "guarded paths reviewed, no findings: " + ", ".join(guarded[:5]))
    return Decision(APPROVE, "no major issues")
