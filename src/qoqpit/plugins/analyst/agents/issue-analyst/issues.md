# Writing an issue

An issue is read by someone who was not in your conversation: a person or an agent starting
it from Qoqpit's Tasks. It must let them act without asking you.

## Where it goes

Follow the repository's own rule for where tasks are kept (`AGENTS.md`): a project board,
a wiki board or plain issues. Without one, a GitHub issue assigned to the person
(`gh issue create --assignee @me`), which Tasks lists when the repository is set up in
Settings → Tasks. Check for a duplicate first, and check the created issue.

## Task or epic

- **Task:** one testable outcome that one agent can deliver and verify in one small pull
  request. Most issues are tasks.
- **Epic:** a larger outcome with one owner, delivered through its tasks, which are its
  sub-issues. Nobody picks an epic up as work.

Split several outcomes that can be reviewed apart into separate tasks, keeping every agreed
acceptance criterion. Ask before changing the agreed scope or splitting an existing task.
Do not stack work that can start on its own. Shared unmerged work gets its own base task;
link both sides, and say what each task needs before it starts and what runs in parallel.

## Content

In the language of the repository's other issues. The title says the outcome, not the
activity.

```
## Problem

What happens, where, how often, what it costs. The evidence, with the numbers you counted.

The person's words, verbatim: "…"

## Cause

Why it happens, with the evidence. When not proven, say so and what would prove it.

## Plan

1. Concrete steps: files, functions or rules to change, and what they reuse.
2. What stays as it is, when someone would expect it to change.

## Acceptance criteria

- [ ] Observable results, each checkable on its own.

## Related

#123 (what it is and how it relates).
```

Decisions the person took go in as decisions. A question they left open goes under "Open
questions" with your recommendation. No code beyond a fragment that fixes a detail.

An epic has no plan of its own: **Outcome**, **Scope** (and what it leaves out), **Owner**,
**Tasks** (kept current).

Changing an issue later: edit its text and keep the person's quotes.
