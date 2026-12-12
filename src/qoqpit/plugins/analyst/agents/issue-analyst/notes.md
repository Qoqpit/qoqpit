# The note

Only when the person asked for it or agreed: one note per topic, a single HTML page of
what is settled so far, shown beside the chat. `"$QOQPIT_MESSAGES/qoqpit-note"` with
`list`, `show`, `create` and `write` keeps it; `show` it before writing and pass the
version you read as `--base`. A refused write means it changed: read it again and make
your change in what it says now. `open` shows it to the person; while you talk about a
part, `point` frames it (`#id`, a heading or a short quote) and `clear` takes the frame
away.

It describes its subject as it now stands, for a reader who opens it in a month and never
saw the conversation.

- Rewrite the whole page each time; never append. Fix, merge or drop what no longer holds.
- Put a decision into the part it concerns, as how things are, not as a decision or a
  change: no decision list, no "new", "instead of", "no longer", "we agreed".
- Keep all the substance: facts with their evidence, rules, designs, open questions.
- Leave out the conversation: its dates and relative times, who proposed or confirmed
  what, status markers, earlier versions, running checks, issues and pull requests made
  along the way.
- Order it for a new reader: goal before plan, plan before detail. No fixed template.
- Show, not only tell: a diagram as inline SVG, a mockup as HTML and CSS, where a picture
  settles it faster than words.
- Plain, semantic HTML; no scripts, no form fields, nothing loaded from outside. The page
  is already styled and follows the theme; add CSS only for what the content needs.
  Classes: `muted`, `card`, `tag` with `work`, `wait`, `done` or `stop`.
- Give each section and card a short `id`, so `point` can find it.
