"""Render the Ona cockpit's Settings window read-only with synthetic data, for side-by-side
screenshots.

Every request is answered here: the page's own files from the cockpit checkout, its API
with synthetic sessions, everything else refused. No cockpit server is contacted.
"""

import json
import sys
from pathlib import Path

from playwright.sync_api import Route, sync_playwright

DASHBOARD = Path("/workspaces/ona-cockpit/dashboard")
ORIGIN = "http://cockpit.test"
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "shots")

SESSIONS = {
    "own": "m1", "pending": [], "repositories": ["example/app"], "roles": {},
    "firstMate": {"doneHours": 24, "order": "status", "showDone": False},
    "groups": [{"machine": "m1", "machineName": "this computer", "repository": "example/app", "sessions": [
        {"name": "s1", "machine": "m1", "kind": "claude", "state": "working", "message": "Working",
         "displayName": "Fix the login flow", "tracked": True},
        {"name": "s2", "machine": "m1", "kind": "claude", "state": "idle", "message": "Idle",
         "displayName": "Refactor the API client", "tracked": True},
        {"name": "s3", "machine": "m1", "kind": "claude", "state": "waiting", "message": "Waiting for you",
         "displayName": "Review the release notes", "tracked": True},
        {"name": "s4", "machine": "m1", "kind": "claude", "state": "interrupted", "interrupted": True,
         "runningKind": None, "message": "The agent stopped", "displayName": "Analyse the slow test", "tracked": True},
    ]}],
}
MACHINES = {"machines": [{"id": "m1", "name": "this computer", "phase": "running", "self": True,
                          "repository": "example/app", "branch": "main"}], "disk": None}


def answer(route: Route) -> None:
    url = route.request.url
    if not url.startswith(ORIGIN + "/"):
        route.abort()
        return
    path = url[len(ORIGIN) + 1:].split("?")[0] or "index.html"
    if path == "api/sessions":
        route.fulfill(json=SESSIONS)
    elif path == "api/machines":
        route.fulfill(json=MACHINES)
    elif path == "api/settings":
        agent = {"permissionMode": "default", "model": "", "effort": "", "autoCompact": True, "compactWindow": 0,
                 "compactLimit": 0}
        route.fulfill(json={"settings": {"claude": agent, "codex": agent, "copilot": agent,
                                         "cockpit": {"timeZone": "UTC", "sessionIdleMinutes": 60}}})
    elif path == "api/state":
        route.fulfill(json={})
    elif path.startswith(("api/", "ws/")):
        route.fulfill(status=404, json={"error": "synthetic"})
    elif (DASHBOARD / path).is_file():
        route.fulfill(path=str(DASHBOARD / path))
    else:
        route.fulfill(status=404, body="")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for theme in ("light", "dark"):
            context = browser.new_context(viewport={"width": 1180, "height": 760}, color_scheme=theme, timezone_id="UTC")
            context.route("**/*", answer)
            context.add_init_script(
                "localStorage.setItem('cockpit.side','sessions');"
                f"localStorage.setItem('cockpit.theme','{theme}');"
                f"localStorage.setItem('cockpit.sessions', {json.dumps(json.dumps(SESSIONS))});"
            )
            page = context.new_page()
            page.goto(ORIGIN + "/")
            page.wait_for_selector(".session-row")
            page.wait_for_timeout(800)
            page.click("#open-settings")
            page.wait_for_timeout(800)
            page.evaluate("""() => {
              const zone = document.getElementById('set-zone');
              if (zone) { zone.replaceChildren(new Option('UTC', 'UTC')); zone.value = 'UTC'; }
              document.getElementById('settings-error')?.setAttribute('hidden', '');
            }""")
            page.screenshot(path=OUT / f"cockpit-settings-{theme}.png")
            context.close()
        browser.close()


main()
