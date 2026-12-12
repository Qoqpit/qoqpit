# It runs with whatever python3 the session's place has, 3.9 included.
# ruff: noqa: E501, S603, S607, UP017, FURB162, B905, RUF007, PLR2004, PLR0913, PLR0917, T201, PTH123 (a script handed to the agent, not a part of the kernel)
"""Cumulative flow of the tasks of GitHub epics, as HTML for a note.

An epic's tasks are its sub-issues; those closed as not planned are left out. A task's own
pull request comes from a branch holding its number (`task-12-...`, `feat/gh12-...`,
`issue-12-...`). States: merged (own pull request merged, a merged pull request from or
citing it, or the issue closed as completed), review (own or carrying pull request ready
for review), in progress (own draft pull request), later (status Backlog on every project
of the issue), planned (the rest).

--items FILE reads tasks from JSON instead: {"12": [[arrived, started, reviewed, merged,
stopped, later], ...]}, ISO times with their offset, null where a task has not got there.
"""

import argparse
import datetime as dt
import html
import json
import re
import subprocess

PULL = "number createdAt mergedAt closedAt headRefName baseRefName state body isDraft"
EVENTS = (
    "timelineItems(first:20, itemTypes:[READY_FOR_REVIEW_EVENT, CONVERT_TO_DRAFT_EVENT]) "
    "{ nodes { __typename ... on ReadyForReviewEvent { createdAt } } }"
)
SERIES = [
    ("done", "var(--accent, #257de0)"),
    ("review", "#8a5cd6"),
    ("progress", "var(--state-working, #f47230)"),
    ("planned", "var(--state-idle, #00a888)"),
    ("later", "var(--text-muted, #8c8c8c)"),
]
WORDS = {
    "en": {
        "done": "Merged", "review": "Review", "progress": "In progress", "planned": "Planned",
        "later": "Later", "epic": "epic", "tasks": "tasks", "as_of": "As of", "none": "No tasks to show.",
        "24h": "Last 24 hours", "7d": "Last 7 days", "all": "Whole time",
    },
    "pl": {
        "done": "Scalone", "review": "Przegląd", "progress": "W toku", "planned": "Zaplanowane",
        "later": "Odłożone", "epic": "epik", "tasks": "zadań", "as_of": "Stan na", "none": "Brak zadań do pokazania.",
        "24h": "Ostatnie 24 godziny", "7d": "Ostatnie 7 dni", "all": "Całość",
    },
}  # fmt: skip
PERIODS = [("24h", dt.timedelta(hours=24)), ("7d", dt.timedelta(days=7)), ("all", None)]
STYLE = (
    "<style>.flow svg{width:100%;max-width:760px;height:auto}"
    ".flow text{fill:var(--text-muted,#666);font-size:11px}"
    ".flow .key{display:inline-block;width:.8em;height:.8em;margin:0 .35em 0 .9em}</style>"
)


def when(text):
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


def gql(query):
    done = subprocess.run(
        ["gh", "api", "graphql", "-f", f"query={query}"], capture_output=True, text=True, check=True
    )
    return json.loads(done.stdout)["data"]["repository"]


def owns(pull, number):
    return (
        re.match(rf"(?:[^/]+/)*(?:task-|gh-?|issue-)?{number}[-_]", pull["headRefName"]) is not None
    )


def ready(pull):
    events = pull["timelineItems"]["nodes"]
    if events and events[0]["__typename"] == "ReadyForReviewEvent":
        return when(events[0]["createdAt"])
    return when(pull["createdAt"]) if not events and not pull["isDraft"] else None


def load(owner, name, epic, skip):
    """The times of each of the epic's tasks, in the order `--items` takes them."""
    pull = f"{PULL} {EVENTS}"
    issue = gql(
        f'{{ repository(owner:"{owner}", name:"{name}") {{ issue(number:{epic}) {{ subIssues(first:100) {{ '
        "totalCount nodes { number createdAt stateReason closedAt "
        'projectItems(first:10) { nodes { fieldValueByName(name:"Status") { '
        "... on ProjectV2ItemFieldSingleSelectValue { name updatedAt } } } } "
        "timelineItems(first:80, itemTypes:[CROSS_REFERENCED_EVENT, CONNECTED_EVENT]) { nodes { "
        f"... on CrossReferencedEvent {{ source {{ __typename ... on PullRequest {{ {pull} }} }} }} "
        f"... on ConnectedEvent {{ subject {{ __typename ... on PullRequest {{ {pull} }} }} }} "
        "} } } } } } }"
    )["issue"]["subIssues"]
    if issue["totalCount"] > 100:
        raise SystemExit(f"epic {epic}: more than 100 sub-issues")
    items = []
    for node in issue["nodes"]:
        number = node["number"]
        if number in skip or node["stateReason"] == "NOT_PLANNED":
            continue
        pulls = {}
        for event in node["timelineItems"]["nodes"]:
            found = event.get("source") or event.get("subject") or {}
            if found.get("__typename") == "PullRequest":
                pulls[found["number"]] = found
        own = [p for p in pulls.values() if owns(p, number)]
        bases = {p["baseRefName"] for p in own}
        cited = [re.compile(rf"#{p['number']}\b") for p in own]
        carried = [
            p
            for p in pulls.values()
            if p not in own
            and p["mergedAt"]
            and (p["headRefName"] in bases or any(c.search(p["body"] or "") for c in cited))
        ]
        merged = min((when(p["mergedAt"]) for p in own + carried if p["mergedAt"]), default=None)
        if merged is None and node["stateReason"] == "COMPLETED":
            merged = when(node["closedAt"])
        started = min((when(p["createdAt"]) for p in own), default=None)
        reviewed = min(filter(None, (ready(p) for p in own + carried)), default=None)
        stopped = None
        if own and merged is None and all(p["state"] == "CLOSED" for p in own):
            stopped = max(when(p["closedAt"]) for p in own)
        statuses = [i["fieldValueByName"] for i in node["projectItems"]["nodes"]]
        statuses = [s for s in statuses if s and s.get("name")]
        later = None
        if statuses and all(s["name"].lower() == "backlog" for s in statuses):
            later = max(when(s["updatedAt"]) for s in statuses)
        items.append((when(node["createdAt"]), started, reviewed, merged, stopped, later))
    return items


def counts(items, t):
    """Tasks in each state at `t`, in the order of SERIES."""
    found = dict.fromkeys((key for key, _ in SERIES), 0)
    for arrived, started, reviewed, merged, stopped, later in items:
        if arrived > t:
            continue
        if merged and merged <= t:
            found["done"] += 1
        elif started and started <= t and not (stopped and stopped <= t):
            found["review" if reviewed and reviewed <= t else "progress"] += 1
        else:
            found["later" if later and later <= t else "planned"] += 1
    return list(found.values())


def label(t):
    return t.astimezone().strftime("%d.%m %H:%M")


def view(items, start, end, words):
    """One period's stepped, stacked areas as SVG."""
    width, height, left, bottom, top = 760, 280, 30, 250, 10
    span = (end - start).total_seconds() or 1
    steps = sorted({start, end} | {t for item in items for t in item if t and start < t <= end})
    high = max(sum(counts(items, t)) for t in steps) or 1

    def x(t):
        return left + (t - start).total_seconds() / span * (width - left - 10)

    def y(value):
        return bottom - value / high * (bottom - top)

    now = ", ".join(f"{words[key]} {value}" for (key, _), value in zip(SERIES, counts(items, end)))
    svg = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(now)}">']
    for k in reversed(range(len(SERIES))):
        points = []
        for t, following in zip(steps, steps[1:]):
            level = y(sum(counts(items, t)[: k + 1]))
            points += [f"{x(t):.1f},{level:.1f}", f"{x(following):.1f},{level:.1f}"]
        points += [f"{x(end):.1f},{bottom}", f"{x(start):.1f},{bottom}"]
        svg.append(f'<polygon points="{" ".join(points)}" style="fill:{SERIES[k][1]}"/>')
    svg.append(f'<text x="2" y="{top + 8}">{high}</text><text x="2" y="{bottom}">0</text>')
    svg.append(f'<text x="{left}" y="{bottom + 18}">{label(start)}</text>')
    svg.append(
        f'<text x="{width - 10}" y="{bottom + 18}" text-anchor="end">{label(end)}</text></svg>'
    )
    return "".join(svg)


def chart(epic, area, items, words, remark, end):
    """The area's heading, its figures now and one foldable chart per period."""
    heading = f"<h3>{html.escape(area)} ({words['epic']} #{epic})</h3>"
    if not items:
        return f'{heading}\n<p class="muted">{words["none"]} {html.escape(remark)}</p>'
    first = min(item[0] for item in items)
    keys = "".join(
        f'<span class="key" style="background:{colour}"></span>{words[key]} {value}'
        for (key, colour), value in zip(SERIES, counts(items, end))
    )
    views = []
    for key, length in PERIODS:
        start = max(first, end - length) if length else first
        opened = " open" if key == "7d" else ""
        views.append(
            f"<details{opened}><summary>{words[key]}</summary>{view(items, start, end, words)}</details>"
        )
    return (
        f'{heading}\n<div class="flow">\n<p class="muted">{words["as_of"]} {label(end)}; '
        f"{len(items)} {words['tasks']}. {html.escape(remark)}</p>\n<p>{keys}</p>\n"
        + "\n".join(views)
        + "\n</div>"
    )


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--repo", help="OWNER/NAME")
    source.add_argument("--items", help="a JSON file of tasks")
    parser.add_argument("--lang", choices=sorted(WORDS), default="en")
    parser.add_argument("--skip", default="", help="issue numbers to leave out, with commas")
    parser.add_argument("--remark", default="")
    parser.add_argument("--block", action="store_true", help="the charts without the shared style")
    parser.add_argument("epics", nargs="+", metavar="EPIC:Area")
    args = parser.parse_args()
    given = None
    if args.items:
        with open(args.items, encoding="utf-8") as file:
            given = json.load(file)
    skip = {int(n) for n in args.skip.split(",") if n}
    end = dt.datetime.now(dt.timezone.utc)
    if not args.block:
        print(STYLE)
    for epic, area in (name.split(":", 1) for name in args.epics):
        if given is None:
            owner, name = args.repo.split("/", 1)
            items = load(owner, name, int(epic), skip)
        else:
            items = [tuple(when(t) for t in [*item, None][:6]) for item in given[epic]]
        print(chart(int(epic), area, items, WORDS[args.lang], args.remark, end))


if __name__ == "__main__":
    main()
