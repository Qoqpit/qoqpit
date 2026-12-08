# xterm.js, kept in the repository

The terminal view draws a session's terminal with xterm.js; the web links add-on finds the addresses in it. The page loads nothing from another site, so the library is kept here, unchanged except for the names of its files: the kernel serves the page's `.js` files as modules, and `.mjs` is not among the page's file types.

| File | From | Version | Licence |
|---|---|---|---|
| `xterm.js` | `@xterm/xterm`, `lib/xterm.mjs` | 6.0.0 | MIT, `LICENSE-xterm` |
| `xterm.css` | `@xterm/xterm`, `css/xterm.css` | 6.0.0 | MIT, `LICENSE-xterm` |
| `addon-fit.js` | `@xterm/addon-fit`, `lib/addon-fit.mjs` | 0.11.0 | MIT, `LICENSE-addon-fit` |
| `addon-web-links.js` | `@xterm/addon-web-links`, `lib/addon-web-links.mjs` | 0.12.0 | MIT, `LICENSE-addon-web-links` |

The packages are the npm registry's tarballs, checked against their published integrity:

- `https://registry.npmjs.org/@xterm/xterm/-/xterm-6.0.0.tgz`, `sha512-TQwDdQGtwwDt+2cgKDLn0IRaSxYu1tSUjgKarSDkUM0ZNiSRXFpjxEsvc/Zgc5kq5omJ+V0a8/kIM2WD3sMOYg==`
- `https://registry.npmjs.org/@xterm/addon-fit/-/addon-fit-0.11.0.tgz`, `sha512-jYcgT6xtVYhnhgxh3QgYDnnNMYTcf8ElbxxFzX0IZo+vabQqSPAjC3c1wJrKB5E19VwQei89QCiZZP86DCPF7g==`
- `https://registry.npmjs.org/@xterm/addon-web-links/-/addon-web-links-0.12.0.tgz`, `sha512-4Smom3RPyVp7ZMYOYDoC/9eGJJJqYhnPLGGqJ6wOBfB8VxPViJNSKdgRYb8NpaM6YSelEKbA2SStD7lGyqaobw==`

To update, replace the four files from the new tarballs, keep their names, and change this table.
