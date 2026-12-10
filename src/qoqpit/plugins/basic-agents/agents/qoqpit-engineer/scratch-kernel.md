# A scratch kernel

Test a change in a kernel of its own, started from your worktree: a free port on
127.0.0.1, its own home and data folder, and an environment with no credentials in it.

## Start it

From your worktree:

```sh
uv sync --locked
SCRATCH=$(mktemp -d)
mkdir "$SCRATCH/home" "$SCRATCH/data"
PORT=$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
env -i PATH="$PATH" LANG=C.UTF-8 HOME="$SCRATCH/home" TMPDIR="$SCRATCH" TMUX_TMPDIR="$SCRATCH" \
  QOQPIT_HOME="$SCRATCH/data" .venv/bin/qoqpit serve --host 127.0.0.1 --port "$PORT" \
  > "$SCRATCH/kernel.log" 2>&1 &
echo $! > "$SCRATCH/pid"; echo "$SCRATCH $PORT"
```

Note `SCRATCH` and `PORT`, since a later command runs in a new shell. The process in
`$SCRATCH/pid` is the only one you stop. Check that you reached the scratch kernel and
not the running one: `kernel.whereabouts` at `http://127.0.0.1:$PORT/api/v1` gives your
`SCRATCH` data folder, your worktree and the process in `$SCRATCH/pid`.

`env -i` passes no token or login, and the empty home holds no harness's sign-in, so the
real agents show as not signed in. Never copy a login into it. For a change in how sessions
behave, test it the repository's way: its tests serve the page with the fake harness and
place (`tests/page.py`) and play the agents with stand-ins (`tests/claude_stand_in.py`,
`tests/copilot_stand_in.py`, the driver in `tests/codex.py`). A real agent only when correctness depends
on its behaviour, as the repository's `AGENTS.md` says.

## Look at the page

Use the repository's Playwright (`uv run --locked python`), in both themes, on a wide
window and a telephone's, and read the console:

```python
import os
from playwright.sync_api import sync_playwright

port, scratch = os.environ["PORT"], os.environ["SCRATCH"]
with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    for theme in ("light", "dark"):
        for width, height in ((1440, 900), (390, 844)):
            page = browser.new_page(
                color_scheme=theme, viewport={"width": width, "height": height}
            )
            page.on("console", lambda message: print(message.type, message.text))
            page.goto(f"http://127.0.0.1:{port}/")
            page.wait_for_load_state("networkidle")
            page.screenshot(path=f"{scratch}/{theme}-{width}.png")
    browser.close()
```

Run it with `PORT` and `SCRATCH` exported, open each screenshot and look at it yourself.

## Stop it

```sh
PID=$(cat "$SCRATCH/pid"); kill "$PID"
while kill -0 "$PID" 2>/dev/null; do sleep 0.2; done
rm -rf "$SCRATCH"
```

The kernel ends cleanly on SIGTERM. Never stop a process found by its name or pattern.
