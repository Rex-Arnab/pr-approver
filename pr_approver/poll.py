"""Find open PRs that request my review."""

import re

from .util import gh_json

PR_FIELDS = (
    "number,title,body,url,headRefOid,headRefName,baseRefName,isCrossRepository,isDraft,author,"
    "additions,deletions,changedFiles,files"
)
URL_RX = re.compile(r"github\.com/([^/]+/[^/]+)/pull/(\d+)")


def in_scope(repo, repos):
    """Empty allowlist = every repo."""
    return not repos or repo.lower() in {r.lower() for r in repos}


def search(include_teams=False, repos=()):
    who = "review-requested:@me" if include_teams else "user-review-requested:@me"
    q = f"is:pr is:open archived:false {who}"
    data = gh_json(["api", "-X", "GET", "search/issues", "-f", f"q={q}", "-f", "per_page=100"])
    prs = []
    for item in data.get("items", []):
        repo = item["repository_url"].split("/repos/", 1)[1]
        if in_scope(repo, repos):
            prs.append({"repo": repo, "number": item["number"], "url": item["html_url"]})
    return prs


def me():
    return gh_json(["api", "user"])["login"]


def _all_pages(path):
    pages = gh_json(["api", "--paginate", "--slurp", path])
    return [x for page in pages for x in page]


def human_activity(reviews, review_comments, issue_comments, login, bot_ids=()):
    """Labels for MY reviews/comments on a PR. Reviews this bot posted (bot_ids) do not count."""

    def mine(x):
        return ((x.get("user") or {}).get("login") or "").lower() == login.lower()

    bot_reviews = set(bot_ids)
    found = [f"review:{r.get('state')}" for r in reviews if mine(r) and r["id"] not in bot_reviews]
    found += [
        "inline-comment"
        for c in review_comments
        if mine(c) and c.get("pull_request_review_id") not in bot_reviews
    ]
    found += ["comment" for c in issue_comments if mine(c)]
    return found


def my_activity(repo, number, login, bot_ids=()):
    base = f"repos/{repo}"
    return human_activity(
        _all_pages(f"{base}/pulls/{number}/reviews?per_page=100"),
        _all_pages(f"{base}/pulls/{number}/comments?per_page=100"),
        _all_pages(f"{base}/issues/{number}/comments?per_page=100"),
        login,
        bot_ids,
    )


def details(repo, number):
    return gh_json(["pr", "view", str(number), "-R", repo, "--json", PR_FIELDS])


def head_sha(repo, number):
    return gh_json(["pr", "view", str(number), "-R", repo, "--json", "headRefOid"])["headRefOid"]


def parse_url(url):
    m = URL_RX.search(url)
    if not m:
        raise ValueError(f"not a PR URL: {url}")
    return m.group(1), int(m.group(2))
