# Task register

Only when the person asks for a task register, or a list of planned issues or tasks kept in
a note. A list shown in the conversation needs no note. The request covers this register
and updates within its scope, not a separate conversation note. The rules of `notes.md`
about reading before writing apply; the layout is this one.

## Scope and order

- Task titles only: GitHub's exact current title, or the proposed title of an issue not yet
  written, with no invented number.
- One section per epic, headed `<area> (epic #N)`, in the order the work is to be built,
  each a numbered list in implementation order. Work that closes the whole effort goes in a
  last section.
- Cover the agreed scope, with unwritten proposals and backlog items. Verify on GitHub: all
  of an epic's sub-issues, their states and pull requests.

## Rows

State icon, issue number as a bold link, the title as a link, then one `tag` per pull
request (`PR #12`, linked). Under a title only: one sentence with the reason for a blocked
or postponed task, and links to its mockups when it changes a screen. A withdrawn task stays
struck through; a replaced one shows its successor in its place.

```html
<ol>
  <li id="task-12">
    ICON <a href="URL"><strong>#12</strong></a> <a href="URL">Exact title</a>
    <a class="tag work" href="PR-URL">PR #15</a>
  </li>
</ol>
```

## States

| State | Meaning |
| --- | --- |
| done | Merged into its agreed target branch. Approval or green checks are not enough. |
| planned | Not started, waiting its turn. |
| in progress | Implementation under way, a draft pull request included. |
| review | Submitted for review. |
| blocked | A blocker or an explicit pause, a dependency included. Says why. |
| later | Postponed on purpose until a named condition. Says which. |

A blocker or pause overrides a stale board state. Verify a state before marking it; never
change GitHub to match the register. Put a compact legend under the document heading.

The icons, one size, with the state as `aria-label` and `<title>` in the note's language.
Each starts with `<svg width="16" height="16" viewBox="0 0 24 24" role="img" aria-label="STATE"><title>STATE</title>`
and ends with `</svg>`:

- done: `<circle cx="12" cy="12" r="11" fill="#1a7f37"/><path d="m7 12 3.4 3.4 7-7" fill="none" stroke="white" stroke-width="2.6"/>`
- planned: `<circle cx="12" cy="12" r="10" fill="white" stroke="#8c959f" stroke-width="1.8"/><circle cx="12" cy="12" r="2.5" fill="#8c959f"/>`
- in progress: `<circle cx="12" cy="12" r="10" fill="white" stroke="#0969da" stroke-width="1.8"/><path d="m10 7 5 5-5 5" fill="none" stroke="#0969da" stroke-width="2.4"/>`
- review: `<circle cx="12" cy="12" r="10" fill="white" stroke="#1a7f37" stroke-width="1.8"/><path d="m7.5 12 3 3 6-6" fill="none" stroke="#1a7f37" stroke-width="2.4"/>`
- blocked: `<circle cx="12" cy="12" r="10" fill="white" stroke="#cf222e" stroke-width="1.8"/><path d="M9.5 8v8M14.5 8v8" stroke="#cf222e" stroke-width="2.4"/>`
- later: `<circle cx="12" cy="12" r="10" fill="white" stroke="#9a6700" stroke-width="1.8"/><path d="M12 6.5V12l3.8 2.4" fill="none" stroke="#9a6700" stroke-width="2.2"/>`

## Work under way

Only when asked for: a section under the legend, above the lists.

1. Per epic, a flow chart from `flow.py`, never drawn by hand:

   ```sh
   python3 reference/flow.py --repo OWNER/NAME --lang pl 12:Area 40:Other
   ```

   Its output goes under the section's heading as it is. `--skip N,N` leaves issues out,
   `--remark TEXT` adds a sentence, `--block` prints the charts without the shared style,
   `--items FILE` takes work without issues (`--help` gives the format). Refresh it at every
   write of the note.
2. Under each chart, each task under way once: a link to its row, and at most three short
   sentences on where it stands, any blocker and the next step. Replace them at each update.
3. One shared block of questions for the person at the end, each a direct question, or
   "none".

## Keeping it current

Refresh only rows whose evidence changed, preserving the rest. When the person asks for
regular checks, run `"$QOQPIT_MESSAGES/qoqpit-message" wake 0,15,30,45 'Check the task register'`
rather than a loop of your own, write only on a change, and `wake off` when it ends.

A register update starts no work, writes no issue and changes no status.
