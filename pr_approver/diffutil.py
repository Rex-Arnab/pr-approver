"""Parse a unified diff into per-file added lines and commentable (right-side) lines."""

import re

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def parse(diff):
    """Return {path: {"added": {line_no: text}, "right": set(line_no)}}."""
    files = {}
    cur = None
    new_line = 0
    for raw in diff.splitlines():
        if raw.startswith("diff --git "):
            cur = None
            continue
        if raw.startswith("+++ "):
            target = raw[4:].strip()
            if target == "/dev/null":
                cur = None
            else:
                path = target[2:] if target.startswith("b/") else target
                cur = files.setdefault(path, {"added": {}, "right": set()})
            continue
        if raw.startswith("--- "):
            continue
        m = HUNK.match(raw)
        if m:
            new_line = int(m.group(1))
            continue
        if cur is None or not raw:
            continue
        tag = raw[0]
        if tag == "+":
            cur["added"][new_line] = raw[1:]
            cur["right"].add(new_line)
            new_line += 1
        elif tag == " ":
            cur["right"].add(new_line)
            new_line += 1
        # "-" lines and "\ No newline" do not advance the new-file counter
    return files
