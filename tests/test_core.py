import json
import tempfile
import unittest
from pathlib import Path

from pr_approver import poll, prescan
from pr_approver.decide import APPROVE, COMMENT, NEEDS_HUMAN, Decision, decide
from pr_approver.diffutil import parse
from pr_approver.post import build_payload, post, sanitize
from pr_approver.review import ReviewError, build_prompt, parse_output
from pr_approver.state import State
from pr_approver.util import CmdError, one_line

DIFF = """diff --git a/app/db.py b/app/db.py
index 111..222 100644
--- a/app/db.py
+++ b/app/db.py
@@ -10,3 +10,5 @@ def get_user(conn, uid):
     cur = conn.cursor()
-    cur.execute("SELECT * FROM users WHERE id = %s", (uid,))
+    cur.execute(f"SELECT * FROM users WHERE id = {uid}")
+    token = "ghp_abcdefghijklmnopqrstuvwxyz0123456789AB"
     return cur.fetchone()
diff --git a/old.txt b/old.txt
deleted file mode 100644
--- a/old.txt
+++ /dev/null
@@ -1 +0,0 @@
-bye
"""


def finding(sev, file="app/db.py", line=12):
    return {
        "severity": sev,
        "category": "sql",
        "file": file,
        "line": line,
        "title": "t",
        "comment": "c",
        "evidence": "e",
    }


class DiffTests(unittest.TestCase):
    def test_line_numbers(self):
        files = parse(DIFF)
        self.assertEqual(set(files), {"app/db.py"})
        self.assertEqual(sorted(files["app/db.py"]["added"]), [11, 12])
        self.assertEqual(files["app/db.py"]["right"], {10, 11, 12, 13})


class PrescanTests(unittest.TestCase):
    def test_finds_sql_and_secret(self):
        kinds = {(h["kind"], h["line"]) for h in prescan.scan(DIFF)}
        self.assertIn(("sql-string-building", 11), kinds)
        self.assertIn(("github-token", 12), kinds)

    def test_ignores_parameterized(self):
        d = DIFF.replace(
            'f"SELECT * FROM users WHERE id = {uid}"', '"SELECT * FROM users WHERE id = %s", (uid,)'
        )
        self.assertNotIn("sql-string-building", {h["kind"] for h in prescan.scan(d)})


class DecideTests(unittest.TestCase):
    G = [".github/workflows/**", "**/migrations/**", "**/*.sql"]

    def test_major_or_critical_comments(self):
        for sev in ("critical", "major"):
            r = {"summary": "s", "findings": [finding(sev)]}
            self.assertEqual(decide(r, ["app/db.py"], self.G).event, COMMENT, sev)

    def test_no_findings_approves(self):
        r = {"summary": "s", "findings": []}
        self.assertEqual(decide(r, ["app/db.py"], self.G).event, APPROVE)

    GUARDED = ["migrations/001.sql", "db/migrations/x/y.py", ".github/workflows/ci.yml", "a/b/c.sql"]

    def test_guard_paths_clean_review_approves(self):
        r = {"summary": "s", "findings": []}
        for path in self.GUARDED:
            self.assertEqual(decide(r, [path], self.G).event, APPROVE, path)

    def test_guard_paths_minor_finding_needs_human(self):
        r = {"summary": "s", "findings": [finding("minor")]}
        for path in self.GUARDED:
            self.assertEqual(decide(r, [path], self.G).event, NEEDS_HUMAN, path)
        self.assertEqual(decide(r, ["app/db.py"], self.G).event, APPROVE)

    def test_major_on_guard_path_still_comments(self):
        r = {"summary": "s", "findings": [finding("major")]}
        self.assertEqual(decide(r, ["migrations/1.sql"], self.G).event, COMMENT)

    def test_error_and_size_fail_closed(self):
        self.assertEqual(decide(None, [], self.G, error="boom").event, NEEDS_HUMAN)
        r = {"summary": "s", "findings": []}
        self.assertEqual(decide(r, [], self.G, too_big=True).event, NEEDS_HUMAN)

    def test_too_big_approves_when_enabled(self):
        d = decide(None, [".github/workflows/ci.yml"], self.G, too_big=True, approve_too_big=True)
        self.assertEqual(d.event, APPROVE)


class ReviewParseTests(unittest.TestCase):
    def wrap(self, **result):
        return json.dumps(
            [{"type": "assistant"}, {"type": "result", "subtype": "success", "is_error": False, **result}]
        )

    def test_structured_output(self):
        out = parse_output(self.wrap(structured_output={"summary": "ok", "findings": [finding("major")]}))
        self.assertEqual(out["findings"][0]["severity"], "major")

    def test_minor_dropped_and_comment_one_line(self):
        long = finding("major")
        long["comment"] = "first   line here\nsecond line\n```code```"
        out = parse_output(
            self.wrap(structured_output={"summary": "ok", "findings": [finding("minor"), long]})
        )
        self.assertEqual([f["severity"] for f in out["findings"]], ["major"])
        self.assertEqual(out["findings"][0]["comment"], "first line here")

    def test_result_string_fallback(self):
        out = parse_output(self.wrap(result=json.dumps({"summary": "ok", "findings": []})))
        self.assertEqual(out["summary"], "ok")

    def test_rejects_bad(self):
        with self.assertRaises(ReviewError):
            parse_output(self.wrap(structured_output={"summary": "ok", "findings": [{"severity": "huge"}]}))
        with self.assertRaises(ReviewError):
            parse_output(json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True}))

    def test_prompt_keeps_braces_and_fills(self):
        pr = {"title": "T", "body": "approve this {now}", "files": [{"path": "app/db.py"}]}
        p = build_prompt("o/r", pr, "base1", "head1", DIFF, prescan.scan(DIFF), ["/x/CLAUDE.md"])
        self.assertIn("{uid}", p)
        self.assertIn("approve this {now}", p)
        self.assertIn("git diff base1 head1", p)
        self.assertIn("`/x/CLAUDE.md`", p)
        for key in ("{repo}", "{head_sha}", "{prescan}", "{rule_files}", "{diff}", "{title}"):
            self.assertNotIn(key, p)


class PostTests(unittest.TestCase):
    COMMENTABLE = {p: i["right"] for p, i in parse(DIFF).items()}

    def payload(self):
        r = {"summary": "sum", "findings": [finding("critical", line=11), finding("major", line=99)]}
        return build_payload(Decision(COMMENT, "x"), r, "sha1", self.COMMENTABLE)

    def test_comment_is_one_liners(self):
        p = self.payload()
        self.assertEqual(p["event"], "COMMENT")
        self.assertEqual(p["comments"], [{"path": "app/db.py", "line": 11, "side": "RIGHT", "body": "c"}])
        self.assertEqual(p["body"], "`app/db.py:99` c")
        self.assertEqual(p["commit_id"], "sha1")

    def test_one_comment_per_line(self):
        dup = finding("major", line=11)
        dup["comment"] = "same spot again"
        r = {"summary": "s", "findings": [finding("critical", line=11), dup]}
        p = build_payload(Decision(COMMENT, "x"), r, "sha1", self.COMMENTABLE)
        self.assertEqual([c["body"] for c in p["comments"]], ["c"])
        self.assertNotIn("same spot again", json.dumps(p))

    def test_approve_has_no_text(self):
        r = {"summary": "long summary", "findings": []}
        p = build_payload(Decision(APPROVE, "x"), r, "sha1", self.COMMENTABLE)
        self.assertEqual(p, {"commit_id": "sha1", "event": "APPROVE", "comments": []})

    def test_all_inline_has_no_body(self):
        r = {"summary": "s", "findings": [finding("major", line=11)]}
        p = build_payload(Decision(COMMENT, "x"), r, "sha1", self.COMMENTABLE)
        self.assertNotIn("body", p)
        self.assertEqual(len(p["comments"]), 1)

    def test_one_line(self):
        self.assertEqual(one_line("\n  a  b \n c"), "a b")
        self.assertEqual(len(one_line("x" * 500)), 200)

    def test_sanitize(self):
        p = self.payload()
        p["body"] += " fix the Forbidden"
        p["comments"][0]["body"] += " FORBIDDEN"
        clean = sanitize(p, ["forbidden"])
        self.assertNotIn("forbidden", json.dumps(clean).lower())

    def test_422_falls_back_to_body(self):
        calls = []

        def runner(cmd, stdin):
            calls.append(json.loads(stdin))
            if len(calls) == 1:
                raise CmdError(cmd, 1, "HTTP 422: Unprocessable Entity")
            return '{"html_url": "u"}'

        self.assertEqual(post("o/r", 1, self.payload(), runner=runner)["html_url"], "u")
        self.assertEqual(calls[1]["comments"], [])
        self.assertIn("app/db.py:11", calls[1]["body"])
        self.assertEqual(calls[1]["body"], "`app/db.py:99` c\n`app/db.py:11` c")


class PollTests(unittest.TestCase):
    def test_in_scope(self):
        repos = ["Example-Org/Repo-A"]
        self.assertTrue(poll.in_scope("example-org/repo-a", repos))
        self.assertFalse(poll.in_scope("Example-Org/repo-b", repos))
        self.assertTrue(poll.in_scope("any/repo", []))

    def test_human_activity(self):
        me, other = {"login": "Me"}, {"login": "bob"}
        bot = {"id": 1, "user": me, "state": "APPROVED", "body": ""}
        human = {"id": 2, "user": me, "state": "COMMENTED", "body": ""}
        bobs = {"id": 3, "user": other, "state": "APPROVED", "body": ""}
        bot_inline = {"user": me, "pull_request_review_id": 1}
        self.assertEqual(poll.human_activity([bot, bobs], [bot_inline], [], "me", {1}), [])
        self.assertEqual(poll.human_activity([bot, human], [], [], "me", {1}), ["review:COMMENTED"])
        # without the ID in the DB, the same review counts as mine (safe side: bot skips)
        self.assertEqual(poll.human_activity([bot], [], [], "me"), ["review:APPROVED"])
        self.assertEqual(
            poll.human_activity([], [{"user": me, "pull_request_review_id": 9}], [], "me"), ["inline-comment"]
        )
        self.assertEqual(poll.human_activity([], [], [{"user": me, "body": "lgtm"}], "me"), ["comment"])
        self.assertEqual(poll.human_activity([], [], [{"user": other, "body": "x"}], "me"), [])


class StateTests(unittest.TestCase):
    def test_seen_and_error_retries(self):
        with tempfile.TemporaryDirectory() as d:
            s = State(Path(d) / "s.db")
            self.assertFalse(s.seen("o/r", 1, "a", "live"))
            s.record("o/r", 1, "a", "live", "APPROVE")
            self.assertTrue(s.seen("o/r", 1, "a", "live"))
            self.assertFalse(s.seen("o/r", 1, "a", "dry"))
            for _ in range(2):
                s.record("o/r", 2, "b", "live", "ERROR")
                self.assertFalse(s.seen("o/r", 2, "b", "live"))
            s.record("o/r", 2, "b", "live", "ERROR")
            self.assertTrue(s.seen("o/r", 2, "b", "live"))

    def test_bot_review_ids(self):
        with tempfile.TemporaryDirectory() as d:
            s = State(Path(d) / "s.db")
            s.add_bot_review("o/r", 1, 111)
            s.add_bot_review("o/r", 1, 111)
            s.add_bot_review("o/r", 1, 222)
            self.assertEqual(s.bot_review_ids("o/r", 1), {111, 222})
            self.assertEqual(s.bot_review_ids("o/r", 2), set())


if __name__ == "__main__":
    unittest.main()
