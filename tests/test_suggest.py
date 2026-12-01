import json
import unittest

from pr_approver import suggest
from pr_approver.decide import COMMENT, Decision
from pr_approver.post import build_payload, post, sanitize
from pr_approver.util import CmdError

HEAD = [f"line {n}" for n in range(1, 14)]  # 13-line HEAD file
HEAD[10] = '    cur.execute(f"SELECT * FROM users WHERE id = {uid}")'  # line 11
RIGHT = {10, 11, 12, 13}
FIX = '    cur.execute("SELECT * FROM users WHERE id = %s", (uid,))'


def finding(line=11, start=11, end=11, code=FIX):
    return {
        "severity": "critical",
        "category": "sql",
        "file": "app/db.py",
        "line": line,
        "title": "t",
        "comment": "Bind `uid` as a parameter.",
        "evidence": "e",
        "fix_start_line": start,
        "fix_end_line": end,
        "fix_code": code,
    }


class CheckTests(unittest.TestCase):
    def test_accepts_valid(self):
        self.assertEqual(suggest.check(finding(), RIGHT, HEAD), (11, 11, FIX))

    def test_drops_bad(self):
        cases = {
            "no range": finding(start=0, end=0),
            "end before start": finding(start=12, end=11),
            "too long": finding(line=11, start=1, end=16),
            "past EOF": finding(line=13, start=13, end=14),
            "line outside range": finding(line=13, start=11, end=12),
            "range leaves diff hunk": finding(start=9, end=11),
            "empty code": finding(code="  "),
            "fence in code": finding(code="```\nx\n```"),
            "no-op": finding(code=HEAD[10]),
        }
        for name, f in cases.items():
            self.assertIsNone(suggest.check(f, RIGHT, HEAD), name)

    def test_split_and_apply(self):
        body = "fix it\n" + suggest.block("a\nb")
        self.assertEqual(suggest.split(body), ("fix it", "a\nb"))
        self.assertEqual(suggest.split("plain"), ("plain", None))
        self.assertEqual(suggest.apply(["1", "2", "3"], 2, 2, "x\ny"), ["1", "x", "y", "3"])


class PayloadTests(unittest.TestCase):
    def build(self, *findings):
        r = {"summary": "s", "findings": list(findings)}
        return build_payload(Decision(COMMENT, "x"), r, "sha", {"app/db.py": RIGHT}, {"app/db.py": HEAD})

    def test_single_line_suggestion(self):
        c = self.build(finding())["comments"][0]
        self.assertEqual(c["body"], "Bind `uid` as a parameter.\n```suggestion\n" + FIX + "\n```")
        self.assertEqual(c["line"], 11)
        self.assertNotIn("start_line", c)

    def test_multi_line_suggestion(self):
        c = self.build(finding(start=11, end=12, code=FIX + "\n    return cur.fetchone()"))["comments"][0]
        self.assertEqual((c["start_line"], c["line"], c["start_side"], c["side"]), (11, 12, "RIGHT", "RIGHT"))

    def test_bad_fix_posts_plain_one_liner(self):
        c = self.build(finding(code=HEAD[10]))["comments"][0]
        self.assertEqual(
            c, {"path": "app/db.py", "line": 11, "side": "RIGHT", "body": "Bind `uid` as a parameter."}
        )

    def test_sanitize_never_rewrites_code(self):
        p = self.build(finding(start=11, end=12, code="    forbidden.run()\n    x = 1"))
        p["comments"][0]["body"] = p["comments"][0]["body"].replace("Bind", "Forbidden bind")
        c = sanitize(p, ["forbidden"])["comments"][0]
        self.assertEqual(c["body"], "test setup bind `uid` as a parameter.")
        self.assertNotIn("start_line", c)
        clean = sanitize(self.build(finding()), ["forbidden"])["comments"][0]
        self.assertIn("```suggestion", clean["body"])


class PostFallbackTests(unittest.TestCase):
    def run_post(self, fail_times):
        calls = []

        def runner(cmd, stdin):
            calls.append(json.loads(stdin))
            if len(calls) <= fail_times:
                raise CmdError(cmd, 1, "HTTP 422: Unprocessable Entity")
            return '{"id": 7}'

        r = {"summary": "s", "findings": [finding(start=11, end=12, code=FIX + "\n    y")]}
        p = build_payload(Decision(COMMENT, "x"), r, "sha", {"app/db.py": RIGHT}, {"app/db.py": HEAD})
        self.assertEqual(post("o/r", 1, p, runner=runner)["id"], 7)
        return calls

    def test_422_strips_suggestions_first(self):
        calls = self.run_post(1)
        self.assertEqual(len(calls), 2)
        self.assertEqual(
            calls[1]["comments"],
            [{"path": "app/db.py", "line": 12, "side": "RIGHT", "body": "Bind `uid` as a parameter."}],
        )

    def test_422_twice_flattens(self):
        calls = self.run_post(2)
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[2]["comments"], [])
        self.assertEqual(calls[2]["body"], "`app/db.py:12` Bind `uid` as a parameter.")


if __name__ == "__main__":
    unittest.main()
