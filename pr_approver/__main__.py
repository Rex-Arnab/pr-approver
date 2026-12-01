"""CLI: `run` = one poll cycle; `review <url>` = review one PR now."""

import argparse
import fcntl
import json
import subprocess
import sys
import time
import traceback

from . import checkout, dashboard, poll, prescan
from .decide import APPROVE, COMMENT, NEEDS_HUMAN, Decision, decide, devops_reason, sync_reason, trusted_author_reason
from .diffutil import parse
from .notify import log, notify
from .post import build_payload, post, sanitize
from .review import build_prompt, run_review
from .state import State
from .util import CACHE_DIR, load_config


def read_head_files(worktree, paths):
    """HEAD lines of files with findings (for suggestion checks). Skips missing/binary/outside."""
    out = {}
    root = worktree.resolve()
    for p in paths:
        f = (worktree / p).resolve()
        if not p or not f.is_relative_to(root) or not f.is_file():
            continue
        try:
            out[p] = f.read_text().splitlines()
        except (UnicodeDecodeError, OSError):
            pass
    return out


def process(cfg, state, repo, number, dry, login, ignore_state=False, ignore_activity=False):
    """Review one PR. Return verdict string (or a SKIP_* reason)."""
    mode = "dry" if dry else "live"
    pr = poll.details(repo, number)
    if pr["isDraft"]:
        return "SKIP_DRAFT"
    head = pr["headRefOid"]
    if not ignore_state and state.seen(repo, number, head, mode):
        return "SKIP_SEEN"
    if not ignore_activity:
        mine = poll.my_activity(repo, number, login, state.bot_review_ids(repo, number))
        if mine:  # I already reviewed/commented by hand: do not step on it
            print(f"{repo}#{number} SKIP_ALREADY_REVIEWED ({', '.join(sorted(set(mine)))})")
            return "SKIP_ALREADY_REVIEWED"
    changed = [f["path"] for f in pr.get("files", [])]
    # team rules: sync PRs, trusted authors and devops-team devops changes = approve, no checks
    sync = (
        sync_reason(pr, cfg.get("env_branches", []))
        or trusted_author_reason(pr, cfg.get("trusted_authors", []))
        or devops_reason(pr, changed, cfg.get("devops_authors", []), cfg.get("devops_paths", []))
    )
    too_big = (
        pr["additions"] + pr["deletions"] > cfg["max_changed_lines"]
        or pr["changedFiles"] > cfg["max_changed_files"]
    )

    review, error, commentable, hits, head_files = None, None, {}, [], {}
    if not too_big and not sync:
        try:
            with checkout.pr_worktree(repo, number, head, pr["baseRefName"]) as (wt, base):
                diff = checkout.diff(wt, base, head)
                commentable = {p: info["right"] for p, info in parse(diff).items()}
                hits = prescan.scan(diff)
                prompt = build_prompt(repo, pr, base, head, diff, hits, cfg["rule_files"])
                review = run_review(cfg, wt, prompt)
                head_files = read_head_files(wt, {f["file"] for f in review["findings"]})
        except Exception as e:  # fail closed: never approve on error
            error = f"{type(e).__name__}: {e}"
            traceback.print_exc()

    if sync:
        decision = Decision(APPROVE, sync)
    else:
        decision = decide(
            review,
            changed,
            cfg["guard_paths"],
            error=error,
            too_big=too_big,
            approve_too_big=cfg.get("approve_too_big", False),
        )
    posted, payload = None, None
    if decision.event in (APPROVE, COMMENT):
        payload = build_payload(decision, review, head, commentable, head_files)
        owner = repo.split("/", 1)[0]
        payload = sanitize(payload, cfg["banned_words"].get(owner, []))
        if not dry:
            if poll.head_sha(repo, number) != head:
                return "SKIP_HEAD_MOVED"  # new push; next cycle reviews the new commit
            resp = post(repo, number, payload)
            state.add_bot_review(repo, number, resp["id"])
            posted = resp.get("html_url")

    verdict = "ERROR" if error else decision.event
    state.record(repo, number, head, mode, verdict)
    findings = review["findings"] if review else []
    log(
        {
            "repo": repo,
            "number": number,
            "title": pr["title"],
            "url": pr["url"],
            "head": head,
            "mode": mode,
            "event": decision.event,
            "reason": decision.reason,
            "error": error,
            "posted": posted,
            "prescan": hits,
            "summary": review["summary"] if review else None,
            "findings": findings,
        }
    )
    tag = "[dry] " if dry else ""
    notify(f"{tag}{decision.event}: {repo}#{number}", f"{pr['title']} — {decision.reason}")
    print(f"{tag}{repo}#{number} {decision.event} ({decision.reason}) major={len(findings)}")
    if review and decision.event == NEEDS_HUMAN:
        print(f"  summary: {review['summary']}")
        for f in findings:
            print(f"  - {f['file']}:{f['line']} {f['comment']}")
    if dry and payload:
        print("  would post: " + json.dumps(payload, ensure_ascii=False, indent=2).replace("\n", "\n  "))
    return verdict


def cmd_run(cfg, dry):
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    lock = open(CACHE_DIR / "run.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("previous cycle still running; exit")
        return 0
    state = State()
    run_id = state.start_run("dry" if dry else "live")
    prs, results, error = [], {}, None
    try:
        prs = poll.search(cfg.get("include_team_requests", False), cfg["repos"])
        login = poll.me()
        for p in prs:
            try:
                v = process(cfg, state, p["repo"], p["number"], dry, login)
            except Exception as e:
                traceback.print_exc()
                notify(f"pr-approver error: {p['repo']}#{p['number']}", str(e))
                v = "FAILED"
            results[v] = results.get(v, 0) + 1
    except Exception as e:  # e.g. GitHub unreachable: record it so the dashboard shows red
        traceback.print_exc()
        error = f"{type(e).__name__}: {e}"[:500]
    finally:
        open_prs = None if error else [f"{p['repo']}#{p['number']}" for p in prs]
        state.finish_run(run_id, len(prs), results, error, open_prs)
        try:
            dashboard.write(state, cfg)
        except Exception:
            traceback.print_exc()
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"{stamp} found={len(prs)} " + " ".join(f"{k}={v}" for k, v in sorted(results.items())))
    return 1 if error else 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pr-approver")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="one poll cycle over PRs requesting my review")
    r.add_argument("--dry", action="store_true", help="do not post to GitHub")
    one = sub.add_parser("review", help="review one PR now (ignores state)")
    one.add_argument("url")
    one.add_argument("--dry", action="store_true", help="do not post to GitHub")
    one.add_argument("--force", action="store_true", help="review even if I already reviewed/commented")
    sub.add_parser("status", help="is it working? counts + PRs that need you")
    sub.add_parser("dashboard", help="rebuild the status page and open it in the browser")
    ap.add_argument("--config", help="path to config.toml")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    dry = getattr(args, "dry", False) or cfg.get("mode") != "live"
    if args.cmd == "run":
        return cmd_run(cfg, dry)
    if args.cmd == "status":
        print(dashboard.status_text(State(), cfg))
        return 0
    if args.cmd == "dashboard":
        subprocess.run(["open", str(dashboard.write(State(), cfg))])
        return 0
    repo, number = poll.parse_url(args.url)
    process(cfg, State(), repo, number, dry, poll.me(), ignore_state=True, ignore_activity=args.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())
