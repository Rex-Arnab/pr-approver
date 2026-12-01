"""Cheap regex pre-scan of ADDED lines. Hits are leads for the reviewer, not verdicts."""

import re

from .diffutil import parse

SQL_WORDS = re.compile(
    r"\b(select\b.+\bfrom|insert\s+into|update\b.+\bset|delete\s+from|order\s+by|where\b)", re.I
)
INTERPOLATION = re.compile(
    r"""(\bf["']|\$\{|["']\s*%\s*[\w(]|["']\s*\+\s*\w|\w\s*\+\s*["']|\.format\(|Sprintf\(|\#\{)"""
)
SECRETS = [
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("api-key-sk", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
]


def scan(diff):
    hits = []
    for path, info in parse(diff).items():
        for line_no, text in sorted(info["added"].items()):
            if SQL_WORDS.search(text) and INTERPOLATION.search(text):
                hits.append(
                    {"kind": "sql-string-building", "file": path, "line": line_no, "text": text.strip()[:200]}
                )
            for kind, rx in SECRETS:
                if rx.search(text):
                    hits.append({"kind": kind, "file": path, "line": line_no, "text": "[redacted]"})
    return hits
