"""Validate a reviewer's code fix before it becomes a GitHub ```suggestion block.

A wrong suggestion is worse than none: anything doubtful returns None and the one-line comment
posts without code.
"""

FENCE = "```"
MAX_LINES = 15


def check(finding, right_lines, head_lines):
    """Return (start, end, code) for a safe suggestion, else None.

    right_lines = right-side diff line numbers for the file; head_lines = HEAD file lines.
    """
    start = finding.get("fix_start_line") or 0
    end = finding.get("fix_end_line") or 0
    code = (finding.get("fix_code") or "").rstrip("\n")
    if not code.strip() or FENCE in code:
        return None
    if start < 1 or end < start or end - start >= MAX_LINES or end > len(head_lines):
        return None
    if not start <= finding.get("line", 0) <= end:
        return None
    # GitHub only accepts a range inside one diff hunk; contiguous right-side lines = one hunk.
    if any(n not in right_lines for n in range(start, end + 1)):
        return None
    if code == "\n".join(head_lines[start - 1 : end]):
        return None  # no-op
    return start, end, code


def block(code):
    return f"{FENCE}suggestion\n{code}\n{FENCE}"


def split(body):
    """Split a comment body into (text, code or None)."""
    marker = f"\n{FENCE}suggestion\n"
    if marker not in body:
        return body, None
    text, rest = body.split(marker, 1)
    return text, rest.removesuffix(f"\n{FENCE}")


def apply(head_lines, start, end, code):
    """What the file looks like after the author clicks 'Commit suggestion'."""
    return head_lines[: start - 1] + code.split("\n") + head_lines[end:]
