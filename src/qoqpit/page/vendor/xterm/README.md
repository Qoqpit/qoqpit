# xterm.js, kept in the repository

The terminal view draws a session's terminal with xterm.js. The page loads nothing from another site, so the library is kept here, unchanged except for the names of its files: the kernel serves the page's `.js` files as modules, and `.mjs` is not among the page's file types.

| File | From | Version | Licence |
|---|---|---|---|
| `xterm.js` | `@xterm/xterm`, `lib/xterm.mjs` | 6.0.0 | MIT, `LICENSE-xterm` |
| `xterm.css` | `@xterm/xterm`, `css/xterm.css` | 6.0.0 | MIT, `LICENSE-xterm` |
| `addon-fit.js` | `@xterm/addon-fit`, `lib/addon-fit.mjs` | 0.11.0 | MIT, `LICENSE-addon-fit` |

The packages are the npm registry's tarballs, checked against their published integrity:

- `https://registry.npmjs.org/@xterm/xterm/-/xterm-6.0.0.tgz`, `sha512-TQwDdQGtwwDt+2cgKDLn0IRaSxYu1tSUjgKarSDkUM0ZNiSRXFpjxEsvc/Zgc5kq5omJ+V0a8/kIM2WD3sMOYg==`
- `https://registry.npmjs.org/@xterm/addon-fit/-/addon-fit-0.11.0.tgz`, `sha512-jYcgT6xtVYhnhgxh3QgYDnnNMYTcf8ElbxxFzX0IZo+vabQqSPAjC3c1wJrKB5E19VwQei89QCiZZP86DCPF7g==`

To update, replace the three files from the new tarballs, keep their names, and change this table.
