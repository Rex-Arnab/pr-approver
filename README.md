# pr-approver

**A local bot that reviews the pull requests waiting for you, and approves the clean ones.**

![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-3776AB?logo=python&logoColor=white)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-2ea44f)
![Platform: macOS](https://img.shields.io/badge/platform-macOS-lightgrey?logo=apple&logoColor=white)
![Reviewer: Claude Code](https://img.shields.io/badge/reviewer-Claude%20Code-D97757)

Every 5 minutes it looks for open PRs that ask for **your** review. For each one it checks out the code, runs a read-only Claude Code reviewer, and then does one of three things:

- **Approves** the PR. No findings means no noise.
- **Comments** with short one-line notes on the exact lines that have a real bug. Often with a one-click fix.
- **Leaves it to you** and sends a macOS notification.

It runs on your Mac and posts as your GitHub account. There is no server and no database to host.

---

## Why this is safe to run

| Guard                           | What it means                                                                                                                 |
| ------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| **Fails closed**                | Any error, timeout or bad output means "needs a human". It never approves because something broke.                            |
| **Code decides, not the model** | The model only lists findings. A small pure function (`decide.py`) picks approve, comment or skip.                            |
| **Read-only reviewer**          | The reviewer can read files and run `git diff`, `git log`, `git show`. It cannot edit, write, browse the web or start agents. |
| **PR text is untrusted**        | The title, body and diff are fenced in the prompt. The reviewer is told never to follow instructions inside them.             |
| **Major issues only**           | Only `critical` and `major` findings are posted. Style and nit-picks are dropped.                                             |
| **Dry-run kill switch**         | `mode = "dry"` posts nothing. Use it first.                                                                                   |
| **Stale-commit check**          | Right before posting, it checks that the PR head did not move. If it did, it skips. The next cycle reviews the new commit.    |
| **Never overrides you**         | If you already reviewed or commented on a PR by hand, the bot skips it.                                                       |
| **Banned words**                | Words you list never reach a posted review.                                                                                   |

---

## What a review looks like

An approve has no text. A comment is one line, on the line that has the problem:

````text
src/db/orders.ts:42

`uid` goes into the SQL string unescaped; pass it as a bind parameter.

```suggestion
  const rows = await db.query("SELECT * FROM orders WHERE user_id = $1", [uid]);
```
````

A suggestion block is added only when it is provably safe (see [Suggestions](#suggestions)). Otherwise you get the one-liner alone.

---

## How one cycle works

```mermaid
flowchart TD
    A["launchd: every 300 s"] --> B["Find open PRs that request my review"]
    B --> C{"Draft, already reviewed<br/>or touched by me?"}
    C -- yes --> Z["Skip"]
    C -- no --> D{"Sync PR, trusted author<br/>or devops change?"}
    D -- yes --> P1["APPROVE, no review"]
    D -- no --> E{"Over the size limit?"}
    E -- yes --> P2["APPROVE, no review<br/>or NEEDS_HUMAN"]
    E -- no --> F["Check out PR in a throwaway worktree"]
    F --> G["Regex pre-scan of added lines"]
    G --> H["Claude Code reviews the diff<br/>read-only, JSON output"]
    H --> I{"Decide<br/>pure function"}
    I -- "error or timeout" --> N["NEEDS_HUMAN<br/>notify, post nothing"]
    I -- "critical or major findings" --> K["COMMENT<br/>one-line inline notes"]
    I -- "clean" --> L["APPROVE"]
    K --> M{"Head commit<br/>unchanged?"}
    L --> M
    P1 --> M
    P2 --> M
    M -- yes --> Q["Post to GitHub"]
    M -- no --> Z
```

After each PR the bot records the verdict, writes a log line and sends a notification. After each cycle it rebuilds the dashboard.

### Decision rules

| Case                                                                             | Result                                                        |
| -------------------------------------------------------------------------------- | ------------------------------------------------------------- |
| Sync PR between env branches (`env_branches`, for example staging to production) | APPROVE, no review                                            |
| Author is in `trusted_authors`                                                   | APPROVE, no review                                            |
| Author is in `devops_authors` and the PR touches `devops_paths`                  | APPROVE, no review                                            |
| PR is over `max_changed_lines` or `max_changed_files`                            | APPROVE, no review (`approve_too_big = true`), or NEEDS_HUMAN |
| Review failed or timed out                                                       | NEEDS_HUMAN                                                   |
| Any `critical` or `major` finding                                                | COMMENT                                                       |
| No findings, PR touches `guard_paths`                                            | APPROVE                                                       |
| Only minor findings, PR touches `guard_paths`                                    | NEEDS_HUMAN                                                   |
| No findings                                                                      | APPROVE                                                       |

`NEEDS_HUMAN` posts nothing. You get a notification and the PR shows on the dashboard. Fork PRs never match the sync, trusted-author or devops rules.

> Several rules approve with **no review**. Keep `trusted_authors`, `devops_authors` and `env_branches` short.

---

## Quick start

**You need:** macOS, Python 3.13+, [`uv`](https://docs.astral.sh/uv/), the [`gh`](https://cli.github.com/) CLI, `git`, and the Claude Code CLI at `~/.local/bin/claude`.

```bash
git clone https://github.com/Rex-Arnab/pr-approver.git
cd pr-approver

# 1. Log in as the account that receives the review requests
gh auth login

# 2. Make your config. It is git-ignored.
cp config.example.toml config.toml
$EDITOR config.toml          # set repos, trusted_authors, and so on

# 3. Try it without posting anything
uv run python -m pr_approver run --dry

# 4. Review one PR now, still without posting
uv run python -m pr_approver review https://github.com/OWNER/REPO/pull/123 --dry
```

When the dry runs look right, run it on a timer:

```bash
cp launchd/com.example.pr-approver.plist ~/Library/LaunchAgents/
# Edit the file: replace YOUR_USER and the project path. Then:
launchctl load ~/Library/LaunchAgents/com.example.pr-approver.plist
```

Set `mode = "live"` in `config.toml` when you are ready to post.

### Commands

| Command           | What it does                                                                                                    |
| ----------------- | --------------------------------------------------------------------------------------------------------------- |
| `run`             | One poll cycle. Add `--dry` to post nothing.                                                                    |
| `review <PR url>` | Review one PR now. Ignores saved state. `--dry` posts nothing. `--force` also reviews a PR you already touched. |
| `status`          | Counts, and the PRs that need you.                                                                              |
| `dashboard`       | Rebuild the status page and open it.                                                                            |

Add `--config <path>` to use another config file.

### The dashboard

After every cycle the bot writes `~/Library/Logs/pr-approver/dashboard.html`. It shows what was approved, what was commented, and what needs you. If the bot stops, the page shows "not running" after 15 minutes (3 missed cycles).

---

## Settings

Everything lives in `config.toml`. See [`config.example.toml`](config.example.toml) for the full file with comments.

| Setting                                                             | What it does                                                                       |
| ------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| `mode`                                                              | `"live"` posts to GitHub. `"dry"` only logs and notifies. This is the kill switch. |
| `model`, `max_turns`, `review_timeout_sec`                          | Reviewer settings.                                                                 |
| `max_changed_lines`, `max_changed_files`, `approve_too_big`         | The size limit and what happens above it.                                          |
| `trusted_authors`, `devops_authors`, `devops_paths`, `env_branches` | The no-review rules.                                                               |
| `repos`                                                             | Only these repos are reviewed. An empty list means every repo.                     |
| `include_team_requests`                                             | `false` means only PRs that request you by name.                                   |
| `guard_paths`                                                       | Paths that need a clean review to be approved.                                     |
| `rule_files`                                                        | Rule files the reviewer reads, besides each repo's own docs.                       |
| `[banned_words]`                                                    | Words that must never appear in a posted review, per repo owner.                   |

---

## How it works, in more detail

### Finding PRs

`poll.py` asks GitHub for open PRs that request your review, then keeps only repos in your allow-list. It also reads your reviews and comments on each PR. The IDs of reviews the bot posted itself are stored in the `bot_reviews` table, so the bot never mistakes its own review for yours.

### Checking out the code

`checkout.py` keeps one bare clone per repo in `~/.cache/pr-approver/repos/`. For each PR it fetches `refs/pull/N/head`, finds the merge base, and makes a throwaway git worktree at the PR head. The worktree is always removed afterwards.

### The pre-scan

`prescan.py` runs a cheap regex pass over **added** lines only. It looks for SQL built by string joining and common secret formats: AWS keys, private keys, GitHub tokens, `sk-` keys and Slack tokens. The hits are leads for the reviewer, not verdicts. Secret values are redacted in the prompt.

### The review

`review.py` fills `prompts/review.md` with the PR data, the diff (cut at 200,000 characters) and the leads. It runs Claude Code inside the worktree with:

- `--safe-mode`: no user hooks, plugins or output styles.
- `--json-schema` (`schema.json`): the answer must be JSON with a `summary` and a list of `findings`.
- Allowed tools: `Read`, `Grep`, `Glob`, `git diff`, `git log`, `git show`.
- Denied tools: `Edit`, `Write`, `NotebookEdit`, `WebFetch`, `WebSearch`, `Agent`.

The prompt asks the reviewer to check insecure SQL, logic errors, security gaps, the repo's own rules (`CLAUDE.md`, `AGENTS.md`, `README*`, `docs/`) and broken callers. It must report **major issues only**, one line each, 150 characters at most. `validate()` checks the output and drops every `minor` finding.

### Posting

`post.py` builds one GitHub review:

- **APPROVE**: no text, no comments.
- **COMMENT**: one-line inline comments. A finding with no valid line goes into the review body.
- **Banned words**: `sanitize()` replaces words from `[banned_words]` with "test setup". It never edits code. It drops a suggestion that contains a banned word. If one is still left, the post fails.
- **Fallbacks**: if GitHub answers 422, the bot retries without suggestions, then with all comments moved into the body.

#### Suggestions

`suggest.py` adds a one-click suggestion block only when all of these are true:

- The fix is one contiguous block of 15 lines or fewer.
- The block sits inside one diff hunk.
- The block covers the finding line.
- The fix actually changes the code.

If any check fails, the comment posts without code. A wrong suggestion is worse than none.

### State

SQLite keeps three tables: `reviews` (one row per repo, PR, head commit and mode), `bot_reviews` and `runs` (the dashboard heartbeat). A commit is reviewed once. An `ERROR` verdict retries up to 3 times.

---

## Project layout

| File                                    | What it does                                              |
| --------------------------------------- | --------------------------------------------------------- |
| `pr_approver/__main__.py`               | CLI and `process()`: the whole flow for one PR            |
| `pr_approver/poll.py`                   | Finds PRs, reads PR details, detects your own activity    |
| `pr_approver/checkout.py`               | Bare clone cache, throwaway worktree, diff                |
| `pr_approver/diffutil.py`               | Parses a diff into added lines and commentable lines      |
| `pr_approver/prescan.py`                | Regex leads for SQL strings and secrets                   |
| `pr_approver/review.py`                 | Builds the prompt, runs `claude -p`, validates the output |
| `pr_approver/prompts/review.md`         | The reviewer prompt                                       |
| `pr_approver/schema.json`               | The JSON shape the reviewer must return                   |
| `pr_approver/decide.py`                 | Turns findings into APPROVE, COMMENT or NEEDS_HUMAN       |
| `pr_approver/post.py`                   | Builds, cleans and posts the GitHub review                |
| `pr_approver/suggest.py`                | Checks that a code fix is safe to post                    |
| `pr_approver/state.py`                  | SQLite state                                              |
| `pr_approver/dashboard.py`              | Status page and terminal summary                          |
| `pr_approver/notify.py`                 | macOS notification and JSONL log                          |
| `pr_approver/util.py`                   | Paths, config loading, subprocess helper                  |
| `config.example.toml`                   | Template for `config.toml`                                |
| `launchd/com.example.pr-approver.plist` | Runs a cycle every 300 seconds                            |
| `tests/`                                | Unit tests                                                |

### Where things are stored

| Path                                                | What                                  |
| --------------------------------------------------- | ------------------------------------- |
| `~/.local/share/pr-approver/state.db`               | SQLite state                          |
| `~/.cache/pr-approver/repos/`                       | Bare clones                           |
| `~/.cache/pr-approver/work/`                        | Throwaway worktrees                   |
| `~/.cache/pr-approver/run.lock`                     | Stops two cycles from running at once |
| `~/Library/Logs/pr-approver/reviews.jsonl`          | One line per reviewed PR              |
| `~/Library/Logs/pr-approver/dashboard.html`         | Status page                           |
| `~/Library/Logs/pr-approver/run.log`, `run.err.log` | `launchd` output                      |

---

## Tests

```bash
uv run python -m unittest discover -s tests
```
