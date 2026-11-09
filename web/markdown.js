/* Local Markdown rendering: source HTML stays text, and soft line breaks flow as prose. */
const markdownParser = window.markdownit({html:false, breaks:false, linkify:false, typographer:false});
markdownParser.renderer.rules.table_open = () => '<div class="message-table" tabindex="0" role="region" aria-label="Response table"><table>\n';
markdownParser.renderer.rules.table_close = () => '</table></div>\n';
function renderMarkdown(text) {
  return markdownParser.render(String(text || ''));
}
