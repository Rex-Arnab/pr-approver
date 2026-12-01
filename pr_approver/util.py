"""Paths, config loading and a subprocess helper."""

import json
import subprocess
import tomllib
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
PROJECT_DIR = PKG_DIR.parent
CACHE_DIR = Path.home() / ".cache" / "pr-approver"
DATA_DIR = Path.home() / ".local" / "share" / "pr-approver"
LOG_DIR = Path.home() / "Library" / "Logs" / "pr-approver"
MAX_COMMENT_CHARS = 200


def one_line(text, limit=MAX_COMMENT_CHARS):
    """First non-empty line, whitespace collapsed, cut to `limit` chars."""
    first = next((ln for ln in (text or "").splitlines() if ln.strip()), "")
    line = " ".join(first.split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


class CmdError(RuntimeError):
    def __init__(self, cmd, code, stderr):
        super().__init__(f"{cmd[0]} {cmd[1] if len(cmd) > 1 else ''} exited {code}: {stderr[-500:]}")
        self.code = code
        self.stderr = stderr


def run(cmd, cwd=None, stdin=None, timeout=300):
    """Run a command, return stdout. Raise CmdError on non-zero exit."""
    p = subprocess.run(cmd, cwd=cwd, input=stdin, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise CmdError(cmd, p.returncode, p.stderr)
    return p.stdout


def gh_json(args, **kw):
    return json.loads(run(["gh", *args], **kw))


def load_config(path=None):
    path = Path(path) if path else PROJECT_DIR / "config.toml"
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    cfg["rule_files"] = [str(Path(p).expanduser()) for p in cfg.get("rule_files", [])]
    cfg.setdefault("banned_words", {})
    cfg.setdefault("guard_paths", [])
    cfg.setdefault("repos", [])
    return cfg
