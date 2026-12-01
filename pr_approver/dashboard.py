"""Local status page + terminal summary, built from the state DB (runs) and reviews.jsonl.

Static HTML written after every cycle. Times and the health banner are recomputed in the
browser, so a stopped bot shows as "not running" even though the file stops changing.
"""

import html
import json
import time
from datetime import datetime

from .util import LOG_DIR

PAGE = LOG_DIR / "dashboard.html"
STALE_MIN = 15  # timer is 5 min; 3 missed cycles = not running
LABEL = {"APPROVE": "Approved", "COMMENT": "Commented", "NEEDS_HUMAN": "Needs you", "ERROR": "Error"}


def load_entries(path=LOG_DIR / "reviews.jsonl"):
    """Live-mode review log entries, newest first."""
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("mode") == "live":
            e["epoch"] = datetime.strptime(e["ts"], "%Y-%m-%dT%H:%M:%S%z").timestamp()
            e["kind"] = "ERROR" if e.get("error") else e.get("event")
            out.append(e)
    return sorted(out, key=lambda e: e["epoch"], reverse=True)


def summarize(entries, now=None, open_prs=None):
    """open_prs = PRs still waiting at the last good run; None = unknown (show all)."""
    now = now or time.time()
    start_today = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    latest = {}
    for e in entries:  # newest first: first seen = current state of that PR
        latest.setdefault((e["repo"], e["number"]), e)
    posted = [e for e in entries if e.get("posted")]
    return {
        "reviewed": len({(e["repo"], e["number"]) for e in posted}),
        "approved": sum(e["kind"] == "APPROVE" for e in posted),
        "commented": sum(e["kind"] == "COMMENT" for e in posted),
        "today": sum(e["epoch"] >= start_today for e in posted),
        "needs_you": [
            e
            for e in latest.values()
            if e["kind"] in ("NEEDS_HUMAN", "ERROR")
            and (open_prs is None or f"{e['repo']}#{e['number']}" in open_prs)
        ],
    }


def pr_url(e):
    return e.get("url") or f"https://github.com/{e['repo']}/pull/{e['number']}"


def _major(e):
    return sum(f.get("severity") in ("critical", "major") for f in e.get("findings") or [])


def _row(e):
    name = f"{e['repo'].split('/', 1)[1]}#{e['number']}"
    title = html.escape(e.get("title") or "")
    review = f'<a href="{html.escape(e["posted"])}">view</a>' if e.get("posted") else "—"
    reason = e.get("reason") or ""
    detail = e.get("error") or (reason if e["kind"] == "NEEDS_HUMAN" or reason.startswith("sync") else "")
    return (
        f'<tr><td class="t" data-ts="{e["epoch"]}"></td>'
        f'<td><a href="{html.escape(pr_url(e))}">{html.escape(name)}</a><div class="sub">{title}</div></td>'
        f'<td><span class="badge {e["kind"].lower()}">{LABEL.get(e["kind"], e["kind"])}</span>'
        f'<div class="sub">{html.escape(detail or "")}</div></td>'
        f'<td class="num">{_major(e)}</td><td>{review}</td></tr>'
    )


def _open_prs(runs):
    return next((r["open_prs"] for r in runs if r.get("open_prs") is not None), None)


def render(runs, entries, cfg):
    s = summarize(entries, open_prs=_open_prs(runs))
    last = runs[0] if runs else None
    heartbeat = json.dumps(
        {
            "at": (last["finished_at"] or last["started_at"]) if last else None,
            "error": last["error"] if last else None,
            "found": last["found"] if last else None,
            "stale_min": STALE_MIN,
        }
    )
    needs = "".join(
        f'<li><a href="{html.escape(pr_url(e))}">{html.escape(e["repo"].split("/", 1)[1])}#{e["number"]}</a> '
        f'<span class="sub">{html.escape(e.get("error") or e.get("reason") or "")}</span></li>'
        for e in s["needs_you"]
    )
    rows = (
        "".join(_row(e) for e in entries[:50]) or '<tr><td colspan="5" class="sub">No reviews yet.</td></tr>'
    )
    tiles = [
        ("PRs reviewed", s["reviewed"]),
        ("Approved", s["approved"]),
        ("Commented", s["commented"]),
        ("Today", s["today"]),
        ("Needs you", len(s["needs_you"])),
    ]
    tiles_html = "".join(
        f'<div class="tile"><div class="k">{k}</div><div class="v">{v}</div></div>' for k, v in tiles
    )
    repos = ", ".join(r.split("/", 1)[1] for r in cfg.get("repos", [])) or "all repos"
    return TEMPLATE.format(
        heartbeat=heartbeat,
        tiles=tiles_html,
        needs=needs or '<li class="sub">Nothing waiting for you.</li>',
        rows=rows,
        mode=html.escape(cfg.get("mode", "?")),
        repos=html.escape(repos),
        generated=time.time(),
    )


def write(state, cfg):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = PAGE.with_suffix(".tmp")
    tmp.write_text(render(state.last_runs(), load_entries(), cfg))
    tmp.replace(PAGE)  # atomic: the browser never reads a half-written file
    return PAGE


def ago(epoch, now=None):
    mins = int(((now or time.time()) - epoch) // 60)
    return "just now" if mins < 1 else f"{mins} min ago" if mins < 120 else f"{mins // 60} h ago"


def status_text(state, cfg):
    runs, entries = state.last_runs(), load_entries()
    s = summarize(entries, open_prs=_open_prs(runs))
    lines = []
    if not runs:
        lines.append("Health: NO RUNS YET")
    else:
        r = runs[0]
        at = r["finished_at"] or r["started_at"]
        stale = time.time() - at > STALE_MIN * 60
        health = "FAILED" if r["error"] else "NOT RUNNING" if stale else "WORKING"
        lines.append(f"Health: {health} — last check {ago(at)}, found {r['found']} PR(s)")
        if r["error"]:
            lines.append(f"  error: {r['error']}")
    lines.append(
        f"Reviewed: {s['reviewed']} PRs | approved {s['approved']} | commented {s['commented']} "
        f"| today {s['today']} | mode {cfg.get('mode')}"
    )
    if s["needs_you"]:
        lines.append("Needs you:")
        lines += [f"  - {pr_url(e)}  ({e.get('error') or e.get('reason')})" for e in s["needs_you"]]
    lines.append("Last 5:")
    lines += [
        f"  {ago(e['epoch']):>12}  {LABEL.get(e['kind'], e['kind']):<10} {pr_url(e)}" for e in entries[:5]
    ]
    lines.append(f"Page: {PAGE}")
    return "\n".join(lines)


TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="60">
<title>PR Approver</title>
<style>
:root {{ --bg:#f6f7f9; --card:#ffffff; --text:#1d2330; --muted:#667085; --line:#e4e7ec;
  --ok:#157f3c; --ok-bg:#e3f5e9; --warn:#a15c00; --warn-bg:#fdf1dc; --bad:#b42318; --bad-bg:#fde7e5;
  --info:#1f5fbf; --info-bg:#e5eefc; --link:#1f5fbf; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#0f1218; --card:#171b23; --text:#e6e8ec; --muted:#98a2b3;
  --line:#272d38; --ok:#5fd28a; --ok-bg:#12301e; --warn:#f2b45c; --warn-bg:#33260f; --bad:#ff8a80;
  --bad-bg:#3a1714; --info:#8db4ff; --info-bg:#16233d; --link:#8db4ff; }} }}
* {{ box-sizing:border-box; }}
body {{ margin:0; background:var(--bg); color:var(--text); font:14px/1.45 -apple-system,system-ui,sans-serif; }}
main {{ max-width:1100px; margin:0 auto; padding:24px 16px 48px; }}
h1 {{ font-size:20px; margin:0 0 4px; }} h2 {{ font-size:15px; margin:28px 0 10px; }}
a {{ color:var(--link); text-decoration:none; }} a:hover {{ text-decoration:underline; }}
.sub {{ color:var(--muted); font-size:12px; }}
.health {{ display:flex; gap:10px; align-items:center; padding:14px 16px; border-radius:10px; margin:16px 0;
  font-weight:600; border:1px solid var(--line); }}
.health.ok {{ background:var(--ok-bg); color:var(--ok); }} .health.warn {{ background:var(--warn-bg); color:var(--warn); }}
.health.bad {{ background:var(--bad-bg); color:var(--bad); }}
.dot {{ width:10px; height:10px; border-radius:50%; background:currentColor; flex:none; }}
.health .sub {{ font-weight:400; }}
.tiles {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:12px; }}
.tile {{ background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px 16px; }}
.tile .k {{ color:var(--muted); font-size:12px; }} .tile .v {{ font-size:28px; font-weight:650; margin-top:2px; }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:10px; padding:4px 16px; overflow-x:auto; }}
ul.needs {{ margin:0; padding:10px 0 10px 18px; }} ul.needs li {{ margin:4px 0; }}
table {{ width:100%; border-collapse:collapse; }}
th, td {{ text-align:left; padding:10px 8px; border-bottom:1px solid var(--line); vertical-align:top; }}
th {{ color:var(--muted); font-size:12px; font-weight:500; }} tr:last-child td {{ border-bottom:0; }}
td.num {{ text-align:right; }} td.t {{ white-space:nowrap; color:var(--muted); }}
.badge {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:12px; font-weight:600; }}
.badge.approve {{ background:var(--ok-bg); color:var(--ok); }} .badge.comment {{ background:var(--info-bg); color:var(--info); }}
.badge.needs_human {{ background:var(--warn-bg); color:var(--warn); }} .badge.error {{ background:var(--bad-bg); color:var(--bad); }}
</style></head>
<body><main>
<h1>PR Approver</h1>
<div class="sub">Mode: <b>{mode}</b> · Repos: {repos} · Page updates every cycle, reloads every 60 s</div>
<div id="health" class="health warn"><span class="dot"></span><span id="health-text">Checking…</span></div>
<div class="tiles">{tiles}</div>
<h2>Needs you</h2><div class="card"><ul class="needs">{needs}</ul></div>
<h2>Recent reviews</h2>
<div class="card"><table>
<thead><tr><th>When</th><th>PR</th><th>Result</th><th class="num">Major issues</th><th>Review</th></tr></thead>
<tbody>{rows}</tbody></table></div>
</main>
<script>
const hb = {heartbeat};
function ago(s) {{ const m = Math.floor((Date.now()/1000 - s)/60);
  return m < 1 ? "just now" : m < 120 ? m + " min ago" : Math.floor(m/60) + " h ago"; }}
document.querySelectorAll("td.t").forEach(td => {{ const s = +td.dataset.ts;
  td.textContent = ago(s); td.title = new Date(s*1000).toLocaleString(); }});
const box = document.getElementById("health"), txt = document.getElementById("health-text");
if (!hb.at) {{ box.className = "health warn"; txt.textContent = "No runs yet"; }}
else {{
  const mins = (Date.now()/1000 - hb.at)/60;
  if (hb.error) {{ box.className = "health bad"; txt.textContent = "Last run failed (" + ago(hb.at) + ")"; }}
  else if (mins > hb.stale_min) {{ box.className = "health warn";
    txt.textContent = "Not running — last check " + ago(hb.at) + ". Mac asleep or timer off?"; }}
  else {{ box.className = "health ok"; txt.textContent = "Working — last check " + ago(hb.at) +
    ", " + hb.found + " open review request(s)"; }}
  if (hb.error) {{ const e = document.createElement("span"); e.className = "sub"; e.textContent = hb.error; box.appendChild(e); }}
}}
</script>
</body></html>
"""
