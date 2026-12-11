# A Claude Code transcript, made by hand

`transcript.jsonl` is written by hand in the shapes Claude Code 2.1.337 writes, as seen in a test session of its own: no line comes from a real conversation. It holds, in order:

- a person's message typed while the agent was idle, a `user` entry whose content is a string;
- a message typed while the agent worked and taken when its turn ended: a `queue-operation` `enqueue` with the text, a `dequeue` without it, then a `user` entry of its own;
- a reply of two lines with one message id (`msg_01`), a thinking block and then its text, each line with the reply's usage so far;
- a tool call and its result, and a message typed during the tool call: `enqueue` and `remove`, then an `attachment` of type `queued_command`, with no `user` entry for it;
- a side task's reply (`isSidechain`), a reply Claude Code wrote itself (model `<synthetic>`), a meta entry (`isMeta`) and a command typed in the terminal (`<command-name>`), none of them the person's or the agent's words, and only the synthetic reply among the agent's events, without usage;
- a long paste, wrapped in `<pasted_content id="…">` tags, and the person's own text that looks like the tag, which Claude Code escapes as `<\pasted_content`;
- a turn stopped with Esc, a `user` entry whose content is one text block `[Request interrupted by user]`, then the same words typed by the person, as a string.

## Usage, counted by hand

One count per message id, from the newest line of the reply; the side task's reply is left out, and the synthetic reply used no tokens.

| Reply  | Fresh input | Cache writes | Cache reads | Output |
|--------|------------:|-------------:|------------:|-------:|
| msg_01 |        1000 |         5000 |           0 |    120 |
| msg_02 |          20 |          300 |        6000 |     10 |
| msg_03 |           5 |          100 |        6300 |     30 |
| msg_04 |           3 |           50 |        6400 |     15 |
| msg_05 |           7 |            0 |        6450 |      5 |
| msg_06 |           4 |           20 |        6460 |     50 |
| msg_07 |           2 |           10 |        6480 |      3 |
| Total  |        1041 |         5480 |       38090 |    233 |

The input as the person sees it is 1041 + 5480 + 38090 = 44611.

## Questions, recorded

`question-ask.ansi` and `question-permission.ansi` are Claude Code 2.1.339's own screens, read from its terminal in a test session of its own with a neutral request: its question tool asking whether to create an empty file, with `Yes`, `No` and its `Type something else` row, and a permission for `mkdir probe-dir` in manual mode, with two choices that allow more than this one command. Only the folder is shortened (`/work/questions`).

## A fresh input box, recorded

`composer-hint.ansi` is the bottom of Claude Code 2.1.346's own screen right after it starts a new conversation, read from its terminal in a test session of its own before anything was typed: the empty input box with its dimmed hint `Try "…"`, and the status line under it. Only the folder is shortened (`work`).
