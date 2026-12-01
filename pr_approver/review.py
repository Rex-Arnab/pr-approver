"""Run headless Claude Code as the reviewer inside the PR worktree."""

import json
from pathlib import Path

from .util import PKG_DIR, one_line, run

CLAUDE_BIN = str(Path.home() / ".local" / "bin" / "claude")
MAX_DIFF_CHARS = 200_000
ALLOWED = ["Read", "Grep", "Glob", "Bash(git diff:*)", "Bash(git log:*)", "Bash(git show:*)"]
DENIED = ["Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch", "Agent"]
SEVERITIES = {"critical", "major", "minor"}


class ReviewError(RuntimeError):
    pass


def build_prompt(repo, pr, base_sha, head_sha, diff, prescan_hits, rule_files):
    template = (PKG_DIR / "prompts" / "review.md").read_text()
    note = ""
    if len(diff) > MAX_DIFF_CHARS:
        diff = diff[:MAX_DIFF_CHARS]
        note = f" (TRUNCATED — run `git diff {base_sha} {head_sha}` for the rest)"
    files = [f["path"] for f in pr.get("files", [])]
    leads = (
        "\n".join(f"- {h['kind']} at {h['file']}:{h['line']}: {h['text']}" for h in prescan_hits) or "(none)"
    )
    values = {
        "repo": repo,
        "head_sha": head_sha,
        "base_sha": base_sha,
        "rule_files": ", ".join(f"`{p}`" for p in rule_files) or "(none)",
        "prescan": leads,
        "title": pr.get("title", ""),
        "n_files": str(len(files)),
        "files": ", ".join(files),
        "body": (pr.get("body") or "")[:20_000],
        "diff_note": note,
        "diff": diff,
    }
    # Plain replace, not str.format: the diff is full of braces.
    for key, val in values.items():
        template = template.replace("{" + key + "}", val)
    return template


def parse_output(stdout):
    """Pull structured_output from `claude -p --output-format json` (list or single object)."""
    data = json.loads(stdout)
    msgs = data if isinstance(data, list) else [data]
    result = next((m for m in reversed(msgs) if isinstance(m, dict) and m.get("type") == "result"), None)
    if result is None:
        raise ReviewError("no result message in reviewer output")
    if result.get("is_error") or result.get("subtype") != "success":
        raise ReviewError(f"reviewer ended with {result.get('subtype')}: {str(result.get('result'))[:300]}")
    out = result.get("structured_output")
    if out is None:
        raw = result.get("result") or ""
        try:
            out = json.loads(raw)
        except json.JSONDecodeError as e:
            raise ReviewError("reviewer returned no structured output") from e
    validate(out)
    return out


def validate(out):
    if not isinstance(out, dict) or not isinstance(out.get("summary"), str):
        raise ReviewError("missing summary")
    findings = out.get("findings")
    if not isinstance(findings, list):
        raise ReviewError("findings is not a list")
    for f in findings:
        if not isinstance(f, dict) or f.get("severity") not in SEVERITIES:
            raise ReviewError(f"bad finding: {str(f)[:200]}")
        for key in ("file", "title", "comment"):
            if not isinstance(f.get(key), str):
                raise ReviewError(f"finding missing {key}")
        if not isinstance(f.get("line"), int):
            f["line"] = 0
        f["comment"] = one_line(f["comment"])
        for key in ("fix_start_line", "fix_end_line"):
            if not isinstance(f.get(key), int):
                f[key] = 0
        f["fix_code"] = f["fix_code"].rstrip("\n") if isinstance(f.get("fix_code"), str) else ""
    # Team rule: minor issues are never posted, so drop them here.
    out["findings"] = [f for f in findings if f["severity"] != "minor"]


def run_review(cfg, worktree, prompt):
    schema = (PKG_DIR / "schema.json").read_text()
    rule_dirs = sorted({str(Path(p).parent) for p in cfg["rule_files"] if Path(p).exists()})
    cmd = [
        CLAUDE_BIN,
        "-p",
        "--safe-mode",  # no user hooks/plugins/output styles leaking into the review
        "--model",
        cfg["model"],
        "--output-format",
        "json",
        "--json-schema",
        schema,
        "--max-turns",
        str(cfg["max_turns"]),
        "--allowedTools",
        ",".join(ALLOWED),
        "--disallowedTools",
        ",".join(DENIED),
    ]
    for d in rule_dirs:
        cmd += ["--add-dir", d]
    stdout = run(cmd, cwd=worktree, stdin=prompt, timeout=cfg["review_timeout_sec"])
    return parse_output(stdout)
