# Conversation text correction

The previous renderer displayed almost all Markdown as plain text and preserved every source newline. It only recognized fenced code. Headings, bold text, links and tables therefore appeared as raw punctuation, and source wrapping could become unintended display breaks.

Assistant responses now use a local Markdown renderer with flowing paragraphs, headings, lists, links, tables and fenced code. User-entered text retains its spacing. Code retains indentation; deliberate Markdown hard breaks remain. Raw HTML is rendered as text.

Verification:
- `node tests/test_markdown.cjs` checks soft versus deliberate line breaks, paragraphs, headings, lists, tables, exact code indentation, links, raw HTML, unsafe URLs and incomplete streaming syntax.
- The existing saved reading-check and twelve-row verification conversations were opened in the running Preview through Chrome.
- Visual and Text views were inspected at normal desktop width and 390×844 phone emulation. Observed headings, bold text, working link markup, tables, normal paragraph whitespace and no page overflow are recorded in `browser-checks.json`.
- Screenshots retain desktop and phone examples. Phone checks were browser emulation, not a physical iPhone.

No model call, bot instruction edit, or extra application process was needed for this correction.
