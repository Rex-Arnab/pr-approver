"""macOS notification + JSONL log."""

import json
import subprocess
import time

from .util import LOG_DIR


def notify(title, message):
    # Text goes in as argv, never spliced into AppleScript (PR titles are untrusted).
    script = [
        "-e",
        "on run argv",
        "-e",
        "display notification (item 2 of argv) with title (item 1 of argv)",
        "-e",
        "end run",
    ]
    try:
        subprocess.run(["osascript", *script, title, message[:240]], capture_output=True, timeout=10)
    except Exception:
        pass


def log(entry):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **entry}
    with open(LOG_DIR / "reviews.jsonl", "a") as f:
        f.write(json.dumps(entry) + "\n")
