"""Build, sanitize and post a GitHub PR review.

Team style: APPROVE has no text. COMMENT has one-line inline comments, plus a ```suggestion
block when a safe local fix exists. No footer or tag: the bot's own reviews are tracked by
review ID in the local state DB.
"""

import json
import re

from . import suggest
from .util import CmdError, one_line, run


def _location(f):
    if not f["file"]:
        return ""
    return f"`{f['file']}:{f['line']}` " if f["line"] > 0 else f"`{f['file']}` "


def build_payload(decision, review, head_sha, commentable, head_files=None):
    """commentable = {path: set(right-side lines)}; head_files = {path: [HEAD file lines]}."""
    base = {"commit_id": head_sha, "event": decision.event, "comments": []}
    if decision.event == "APPROVE":
        return base
    head_files = head_files or {}
    inline, lines, seen = [], [], set()
    for f in review["findings"]:
        if f["line"] > 0:  # one comment per line: same spot under two categories is noise
            if (f["file"], f["line"]) in seen:
                continue
            seen.add((f["file"], f["line"]))
        text = one_line(f["comment"])
        right = commentable.get(f["file"], set())
        if f["line"] > 0 and f["line"] in right:
            c = {"path": f["file"], "line": f["line"], "side": "RIGHT", "body": text}
            fix = suggest.check(f, right, head_files.get(f["file"], []))
            if fix:
                start, end, code = fix
                c["line"] = end
                if start < end:
                    c["start_line"], c["start_side"] = start, "RIGHT"
                c["body"] = f"{text}\n{suggest.block(code)}"
            inline.append(c)
        else:
            lines.append(_location(f) + text)
    payload = {**base, "comments": inline}
    if lines:
        payload["body"] = "\n".join(lines)
    return payload


def strip_suggestions(payload):
    """Plain single-line inline comments (first 422 fallback)."""
    comments = [
        {"path": c["path"], "line": c["line"], "side": "RIGHT", "body": suggest.split(c["body"])[0]}
        for c in payload["comments"]
    ]
    return {**payload, "comments": comments}


def flatten(payload):
    """Move inline comments into the body (last fallback when GitHub rejects a line)."""
    kept = payload["body"].split("\n") if payload.get("body") else []
    extra = [f"`{c['path']}:{c['line']}` {suggest.split(c['body'])[0]}" for c in payload["comments"]]
    return {**payload, "body": "\n".join(kept + extra), "comments": []}


def sanitize(payload, words):
    """Replace banned words in text. Never rewrite code: drop a suggestion that contains one."""
    if not words:
        return payload
    rx = re.compile("|".join(re.escape(w) for w in words), re.I)
    clean = dict(payload)
    if "body" in clean:
        clean["body"] = rx.sub("test setup", clean["body"])
    comments = []
    for c in payload["comments"]:
        text, code = suggest.split(c["body"])
        c = {**c, "body": rx.sub("test setup", text)}
        if code is not None and not rx.search(code):
            c["body"] += "\n" + suggest.block(code)
        elif code is not None:
            c.pop("start_line", None)
            c.pop("start_side", None)
        comments.append(c)
    clean["comments"] = comments
    if rx.search(json.dumps(clean)):
        raise ValueError("banned word still present after sanitize")
    return clean


def _is_422(e):
    return "422" in e.stderr or "Unprocessable" in e.stderr


def post(repo, number, payload, runner=run):
    endpoint = f"repos/{repo}/pulls/{number}/reviews"
    cmd = ["gh", "api", "-X", "POST", endpoint, "--input", "-"]

    def send(p):
        return json.loads(runner(cmd, stdin=json.dumps(p)))

    try:
        return send(payload)
    except CmdError as e:
        if not payload["comments"] or not _is_422(e):
            raise
    plain = strip_suggestions(payload)
    if plain != payload:
        try:
            return send(plain)
        except CmdError as e:
            if not _is_422(e):
                raise
    return send(flatten(plain))
