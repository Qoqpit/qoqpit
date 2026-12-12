# Screens: mockups and design check

## The reference

The project's own design: its design system, patterns and requirements as the repository
states or links them, and the current application. When there is none, say so and use
established user experience practice. Report a deviation with the rule it breaks and the
fix. Check every screen you show or put in a note, in both themes and at phone and desktop
width where the product has them. A genuine product decision goes to the person.

## Mockups

1. From the conversation and the sources, list the states: who acts, what they see, what
   they do, what happens. One frame where the screen materially changes, including empty,
   blocked, confirmation and result. Keep one realistic example record across them. An
   unsettled behaviour stays a question.
2. Build each state as local HTML in a scratch folder, around the real application's shell
   or a screenshot of it, in the product's language.
3. Check each against the reference above.
4. Capture with `capture.py` (needs Python Playwright with Chromium):

   ```sh
   python3 reference/capture.py state.html screen.png --width 1440 --height 900
   python3 reference/capture.py plate.html plate.png --width 2160 --height 1100 --plate
   ```

   `plate.html` is an annotated plate: copy it next to the screenshot, replace its sample
   text and image, set each card's `data-box` (left, top, width, height in percent of the
   screenshot) and `--screen-width`. Look at the result at full size.
5. When the person asked for them in a note: order the plates along the user's path, each a
   `figure` with a stable id, a `data:` image with useful alt text and a caption. Publish
   the images, not the plate's script. A note holds at most 5,000,000 characters: split a
   larger gallery with the person's agreement.
