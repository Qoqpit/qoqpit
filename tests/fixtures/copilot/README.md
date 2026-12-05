# Copilot events fixture

`events.jsonl` uses the event shapes recorded with Copilot CLI 1.0.121 and the
manual loopback provider. It keeps synthetic IDs and prompt text and removes
the system prompt, local paths and unrelated metadata. A copied record repeats
the first reply's event ID. The second record adds a synthetic cache write to
exercise both cache fields.

The two distinct records total 120 input tokens: 40 fresh, 60 cache reads and
20 cache writes. They total 12 output tokens. The duplicate contributes zero.
