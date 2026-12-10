# Bundled text renderer

`markdown-it-14.1.0.min.js` comes from the npm `markdown-it` 14.1.0 package (`package/dist/markdown-it.min.js`). The package tarball's SHA-512 matched the npm registry integrity value before extraction. Its MIT license is included here.

The app serves this bundle locally. Raw HTML and automatic URL detection are disabled. The same renderer handles saved and streaming assistant messages. User-entered text and Markdown source editors retain their original whitespace.

## Code and math

`highlight-11.11.1.min.js` is `highlight.min.js` from the npm `@highlightjs/cdn-assets` 11.11.1 package (common languages, BSD-3-Clause, `highlight-LICENSE.txt`). `katex-0.16.22/` holds `katex.min.js`, `katex.min.css` and the WOFF2 fonts from the npm `katex` 0.16.22 package (MIT, `LICENSE.txt`). npm verified each tarball against the registry's integrity value when it was fetched. Colors for highlighted code come from `chat.css`, not a bundled theme.
