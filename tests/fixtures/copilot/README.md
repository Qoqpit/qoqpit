# Copilot events fixture

`events.jsonl` uses the event shapes recorded with Copilot CLI 1.0.121 and the
manual loopback provider. It keeps synthetic IDs and prompt text and removes
the system prompt, local paths and unrelated metadata. A copied record repeats
the first reply's event ID. The second record adds a synthetic cache write to
exercise both cache fields.

The two distinct records total 120 input tokens: 40 fresh, 60 cache reads and
20 cache writes. They total 12 output tokens. The duplicate contributes zero.

# Copilot folder-trust fixtures

`folder-trust-*.txt` are the question Copilot CLI 1.0.122 asks in a folder it
does not trust, read from a terminal of the named width and height after a
start with no message, from the top of the question's box to its end, without
colours. The folders were made for the capture under `/tmp/qq165/f`. In 24
rows the question scrolls: at 80 columns it hides `3. No (Esc)`, at 50 the
folder too. `folder-trust-80x24-scrolled-down.txt` is the same question after
Page Down. The two `path` captures show how a long folder wraps: at a space,
and inside a part longer than the row.

`xterm-reports.bin` is what xterm.js 6.0.0, the page's terminal view, answered to
the output of Copilot CLI 1.0.122 starting in an untrusted folder: its focus,
the modes 12 and 1007, and the colours it asks about (`OSC 10`, `OSC 11`, and
`OSC 4` for 0 to 15). Its device attribute queries are left to tmux.

# Copilot skill list fixture

`skill-list.json` is made by hand in the shape the Ona cockpit reads from
`copilot skill list --json` (Copilot CLI 1.0.117): one object per skill with its
`name`, `description`, `source`, `path` and `enabled`. A plugin's skill has the
source `plugin` and a path under `installed-plugins/<marketplace>/<plugin>/`. It
holds a project's skill, a plugin's, one switched off and an entry without a
name. No real Copilot printed it.

# Questions, recorded

`question-form.ansi` is Copilot 1.0.121's own screen, read from its terminal in a
test session of its own while `ask_user` asked whether to create an empty file:
the form between the last two rules, with `Yes`, `No` (the cursor) and
`Other (type your answer)`.
