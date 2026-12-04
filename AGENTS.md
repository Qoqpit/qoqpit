# Qoqpit: instructions for agents

Qoqpit is a minimal kernel for building agent-based applications. The task board is the repository's wiki. The Ona cockpit is the model for behaviour and looks: read it as a specification, copy no code from it.

## Layout

- `src/qoqpit/kernel/` is the kernel. Keep it small: what is not needed by every application belongs in a plugin.
- `src/qoqpit/plugins/` holds the built-in plugins. A plugin reaches the kernel and other plugins only through the public API.
- `src/qoqpit/page/` holds the page served to the browser.
- `tests/` holds the tests; `tests/kernel.py` starts the kernel as a separate process the way a person does.
- `scripts/check` runs every check. The `Check` workflow in `.github/workflows/` runs the same command on every pull request.

The kernel keeps all its data in one directory: `$QOQPIT_HOME`, else `~/.qoqpit` (`qoqpit.kernel.data.data_dir`). Nothing is written outside it.

## Rules

- Typed code everywhere. The type checker's strict mode is part of the checks (`[tool.mypy]` in `pyproject.toml`); no per-line opt-outs (`# type: ignore`, `# noqa`) without a reason next to them.
- Code that must run on a machine other than the kernel's uses the standard library only, since a remote machine is assumed to have Python and nothing else. Kernel-side code may use well-maintained packages; each new one is named in its pull request with the reason.
- Asynchronous I/O in the kernel; blocking calls go off the event loop.
- Tests never touch the real data directory, the network, or real agents.

## Checks

Run `scripts/check` before every pull request: formatting and lint (Ruff), strict types (mypy) and tests (pytest). It needs only `uv`.

Look up the current documentation of every tool and package before using it.
