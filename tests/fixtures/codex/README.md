# A Codex session file, recorded against a stand-in model

`rollout.jsonl` was written by Codex 0.174.0 itself (`codex --no-daemon` in a terminal), with a home of its own and a model provider of its own: a local stand-in for the Responses API that echoes each message, so no line comes from a real conversation or a real model. Long instruction texts and the folders are shortened (`(shortened for the fixture)`, `/work/fixture`). It holds, in order:

- a message and its answer: a `user` item and an `UserMessage`, then an `AgentMessage`, its `assistant` item and the reply's `token_usage_record`, between `task_started` and `task_complete`;
- a tool call whose command failed, as the sandbox could not start (`exec_command`, an `CommandExecution` item with the status `failed`, then its `function_call_output`), and the answer after it;
- a turn stopped with Esc: `turn_aborted` with the reason `interrupted`, a `<turn_aborted>` note to the model as a `user` item, and no usage, since the reply was cut short;
- a message typed while the agent worked (`steer now`), taken into the same turn as an `UserMessage` of its own, and the one answer to both;
- a turn that ends with a question, `Which one: the first or the second?`;
- a turn the model refused, `task_complete` with an `error` (`model_not_found`) and no `last_agent_message`;
- a paste of three lines, kept whole.

Each turn but the first begins with `thread_settings_applied` and `turn_context`, and two of them with a `token_count` that repeats the count before it.

## Usage, counted by hand

One count per `token_usage_record`, by its `response_id`. Codex's `input_tokens` hold the cache reads (`cached_input_tokens`) and the cache writes (`cache_write_input_tokens`), so the fresh input is what is left of it. The `token_count` events are not counted: there are eight of them for six replies, and adding up their `last_token_usage` gives 28000 input tokens instead of 22000.

| Reply  | Fresh input | Cache writes | Cache reads | Output |
|--------|------------:|-------------:|------------:|-------:|
| resp_1 |        1000 |          100 |         400 |     11 |
| resp_3 |        1200 |          100 |        1200 |     13 |
| resp_4 |        1400 |            0 |        1600 |     14 |
| resp_7 |        1600 |          100 |        2800 |     17 |
| resp_8 |        1800 |            0 |        3200 |     18 |
| resp_9 |        1800 |          100 |        3600 |     19 |
| Total  |        8800 |          400 |       12800 |     92 |

The input as the person sees it is 8800 + 400 + 12800 = 22000, the sum of the records' `input_tokens`.

`models.json` is made by hand in the shape of `codex debug models`, with three models, one of them hidden, and the reasoning levels of the two listed ones.

## Questions, recorded

`question-open.ansi` and `question-kept.ansi` are Codex 0.174.0's own screens, read from its terminal in a test session of its own while its question tool (`request_user_input_async`) asked whether to create an empty file: kept aside under `Queued follow-up inputs` (`? 1 question`, `shift+← to answer`), and brought forward with shift+←, with `Yes`, `No` and `Other`. Only the folder is shortened (`/work/questions`).
