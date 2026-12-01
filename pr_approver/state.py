"""SQLite record of reviewed (repo, number, head_sha) so each commit is reviewed once."""

import json
import sqlite3
import time

from .util import DATA_DIR

MAX_ERROR_ATTEMPTS = 3


class State:
    def __init__(self, path=None):
        if path is None:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            path = DATA_DIR / "state.db"
        self.db = sqlite3.connect(path)
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS reviews (
                 repo TEXT NOT NULL, number INTEGER NOT NULL, head_sha TEXT NOT NULL,
                 mode TEXT NOT NULL, verdict TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 1,
                 updated_at REAL NOT NULL,
                 PRIMARY KEY (repo, number, head_sha, mode))"""
        )
        # IDs of reviews this bot posted, so they are not mistaken for my own hand reviews.
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS bot_reviews (
                 repo TEXT NOT NULL, number INTEGER NOT NULL, review_id INTEGER NOT NULL,
                 PRIMARY KEY (repo, number, review_id))"""
        )
        # One row per poll cycle: the dashboard's heartbeat ("is it working?").
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS runs (
                 id INTEGER PRIMARY KEY, started_at REAL NOT NULL, finished_at REAL,
                 mode TEXT NOT NULL, found INTEGER, results TEXT, error TEXT, open_prs TEXT)"""
        )
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(runs)")}
        if "open_prs" not in cols:  # table created by an earlier version
            self.db.execute("ALTER TABLE runs ADD COLUMN open_prs TEXT")
        self.db.commit()

    def start_run(self, mode):
        with self.db:
            cur = self.db.execute("INSERT INTO runs (started_at, mode) VALUES (?, ?)", (time.time(), mode))
        return cur.lastrowid

    def finish_run(self, run_id, found, results, error=None, open_prs=None):
        with self.db:
            self.db.execute(
                "UPDATE runs SET finished_at=?, found=?, results=?, error=?, open_prs=? WHERE id=?",
                (
                    time.time(),
                    found,
                    json.dumps(results),
                    error,
                    None if open_prs is None else json.dumps(open_prs),
                    run_id,
                ),
            )

    def last_runs(self, n=20):
        rows = self.db.execute(
            "SELECT started_at, finished_at, mode, found, results, error, open_prs FROM runs "
            "ORDER BY id DESC LIMIT ?",
            (n,),
        ).fetchall()
        keys = ("started_at", "finished_at", "mode", "found", "results", "error", "open_prs")
        out = []
        for r in rows:
            d = dict(zip(keys, r))
            d["results"] = json.loads(d["results"] or "{}")
            d["open_prs"] = None if d["open_prs"] is None else json.loads(d["open_prs"])
            out.append(d)
        return out

    def add_bot_review(self, repo, number, review_id):
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO bot_reviews (repo, number, review_id) VALUES (?, ?, ?)",
                (repo, number, review_id),
            )

    def bot_review_ids(self, repo, number):
        rows = self.db.execute(
            "SELECT review_id FROM bot_reviews WHERE repo=? AND number=?", (repo, number)
        ).fetchall()
        return {r[0] for r in rows}

    def seen(self, repo, number, head_sha, mode):
        row = self.db.execute(
            "SELECT verdict, attempts FROM reviews WHERE repo=? AND number=? AND head_sha=? AND mode=?",
            (repo, number, head_sha, mode),
        ).fetchone()
        if row is None:
            return False
        verdict, attempts = row
        return verdict != "ERROR" or attempts >= MAX_ERROR_ATTEMPTS

    def record(self, repo, number, head_sha, mode, verdict):
        with self.db:
            self.db.execute(
                """INSERT INTO reviews (repo, number, head_sha, mode, verdict, attempts, updated_at)
                   VALUES (?, ?, ?, ?, ?, 1, ?)
                   ON CONFLICT (repo, number, head_sha, mode) DO UPDATE SET
                     verdict = excluded.verdict, attempts = reviews.attempts + 1,
                     updated_at = excluded.updated_at""",
                (repo, number, head_sha, mode, verdict, time.time()),
            )
