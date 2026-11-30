/* Local Markdown rendering: source HTML stays text, and soft line breaks flow as prose. */
const markdownParser = window.markdownit({html:false, breaks:false, linkify:false, typographer:false});
markdownParser.renderer.rules.table_open = () => '<div class="message-table" tabindex="0" role="region" aria-label="Response table"><table>\n';
markdownParser.renderer.rules.table_close = () => '</table></div>\n';
// Code blocks get a header with their language and a Copy button (handled in core.js).
const baseFence = markdownParser.renderer.rules.fence;
markdownParser.renderer.rules.fence = (tokens, idx, options, env, self) => {
  const lang = (tokens[idx].info || '').trim().split(/\s+/)[0];
  const label = lang ? markdownParser.utils.escapeHtml(lang) : 'Code';
  return `<div class="code-block"><div class="code-head"><span>${label}</span><button type="button" class="code-copy" data-copy-code>Copy</button></div>${baseFence(tokens, idx, options, env, self)}</div>`;
};
function renderMarkdown(text) {
  return markdownParser.render(String(text || ''));
}
