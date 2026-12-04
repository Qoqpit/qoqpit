# Libraries kept in the page

The page loads nothing from another site, so the libraries it uses are kept here.

- `marked.js` is marked 18.4.0 (`lib/marked.esm.js` of the npm package, without its
  source map line), under the MIT licence in `marked-LICENSE.md`. `markdown.js` uses it
  and cleans its output before it reaches the page.
- `xterm/` is xterm.js 6.0.0 and its fit add-on 0.11.0, which draw the terminal view; their
  files, source, checksums and MIT licences are listed in `xterm/README.md`.
