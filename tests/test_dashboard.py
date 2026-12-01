import tempfile
import time
import unittest
from pathlib import Path

from pr_approver import dashboard
from pr_approver.state import State

NOW = time.time()


def entry(number, kind, posted=True, age_h=0.0, error=None):
    return {
        "repo": "o/r",
        "number": number,
        "kind": kind,
        "event": kind,
        "epoch": NOW - age_h * 3600,
        "posted": "https://x/review" if posted else None,
        "error": error,
        "reason": "why",
        "title": "<b>T</b>",
        "findings": [],
    }


class SummaryTests(unittest.TestCase):
    def test_counts(self):
        entries = [  # newest first
            entry(1, "COMMENT"),
            entry(2, "NEEDS_HUMAN", posted=False),
            entry(1, "APPROVE", age_h=50),
            entry(3, "APPROVE", age_h=50),
        ]
        s = dashboard.summarize(entries, now=NOW)
        self.assertEqual((s["reviewed"], s["approved"], s["commented"]), (2, 2, 1))
        self.assertEqual([e["number"] for e in s["needs_you"]], [2])

    def test_needs_you_clears_when_later_posted(self):
        s = dashboard.summarize(
            [entry(2, "APPROVE"), entry(2, "NEEDS_HUMAN", posted=False, age_h=1)], now=NOW
        )
        self.assertEqual(s["needs_you"], [])

    def test_needs_you_drops_closed_prs(self):
        entries = [entry(2, "NEEDS_HUMAN", posted=False), entry(5, "NEEDS_HUMAN", posted=False)]
        s = dashboard.summarize(entries, now=NOW, open_prs=["o/r#5"])
        self.assertEqual([e["number"] for e in s["needs_you"]], [5])

    def test_render_escapes_titles(self):
        page = dashboard.render([], [entry(1, "APPROVE")], {"mode": "live", "repos": ["o/r"]})
        self.assertIn("&lt;b&gt;T&lt;/b&gt;", page)
        self.assertNotIn("<b>T</b>", page)
        self.assertIn('"at": null', page)


class RunsTests(unittest.TestCase):
    def test_start_finish(self):
        with tempfile.TemporaryDirectory() as d:
            s = State(Path(d) / "s.db")
            rid = s.start_run("live")
            self.assertIsNone(s.last_runs(1)[0]["finished_at"])
            s.finish_run(rid, 3, {"APPROVE": 2, "SKIP_SEEN": 1})
            r = s.last_runs(1)[0]
            self.assertEqual(
                (r["found"], r["results"], r["error"]), (3, {"APPROVE": 2, "SKIP_SEEN": 1}, None)
            )


if __name__ == "__main__":
    unittest.main()
