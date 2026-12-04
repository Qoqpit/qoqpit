# qoqpit

Qoqpit is a minimal kernel for building agent-based applications. It is meant to start agent harnesses in different places, let the agents message each other, define specialised agents by their instructions, and provide the page skeleton, settings and voice, with everything else a plugin. All of that is planned on the [task board](https://github.com/mariusz-sieraczkiewicz/qoqpit/wiki); so far the kernel starts and answers a version request.

## Run it

Qoqpit needs Python 3.12 or newer and [uv](https://docs.astral.sh/uv/). From a checkout:

```sh
uv tool install .
qoqpit serve
```

The kernel listens on `127.0.0.1` only, on port 7800, or the one given by `--port` or `QOQPIT_PORT`. Ctrl+C or SIGTERM stops it.

```sh
curl http://127.0.0.1:7800/version
# {"name":"qoqpit","version":"0.1.0"}
```

Its data lives in `~/.qoqpit`, or in the directory named by `QOQPIT_HOME`.

## Check it

```sh
scripts/check
```

runs formatting, lint, strict type checks and tests, the same as the pull request workflow. While developing, `uv run qoqpit serve` runs the kernel from the checkout without installing it.
