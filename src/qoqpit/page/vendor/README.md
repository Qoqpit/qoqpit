# Libraries kept in the page

The page loads nothing from another site, so the libraries it uses are kept here.

- `marked.js` is marked 18.4.0 (`lib/marked.esm.js` of the npm package, without its
  source map line), under the MIT licence in `marked-LICENSE.md`. `markdown.js` uses it
  and cleans its output before it reaches the page.
- `xterm/` is xterm.js 6.0.0, its fit add-on 0.11.0 and its web links add-on 0.12.0, which
  draw the terminal view and find the addresses in it; their
  files, source, checksums and MIT licences are listed in `xterm/README.md`.
- `highlight/` is highlight.js 11.12.0, which gives the Files panel's text and the chat's
  blocks of code their language's colours: `core.js` is `es/core.min.js` of the npm
  package `@highlightjs/cdn-assets`, and
  `languages/<name>.js` its `es/languages/<name>.min.js` for bash, c, cpp, css, diff,
  dockerfile, go, ini, java, javascript, json, makefile, markdown, python, ruby, rust, sql,
  typescript, xml and yaml, unchanged but for the names of the files. It is under the
  BSD 3-Clause licence in `highlight/LICENSE`. The package is the registry's tarball
  `https://registry.npmjs.org/@highlightjs/cdn-assets/-/cdn-assets-11.12.0.tgz`, checked
  against its published integrity
  `sha512-KvOKXODaiFmId9xaq3xc5xCL66wVLUuOngDbO9B/kewbFTqdGbn2nJxNhN3H5R1cgDTVj6R8vH0zgiNDEGjpDw==`.
  `code-colours.js` loads the core and a grammar the first time a file or a block of code
  needs them, and `code-colour-worker.js` loads them again in a worker for a long block;
  to add a language, copy its file from the same tarball and name it in `files-model.js`.
