/* Local Markdown rendering: source HTML stays text, and soft line breaks flow as prose.
   Code is colored by highlight.js, unified diffs get a line-by-line diff view, and $…$ / $$…$$ math renders with KaTeX.
   Every library is bundled under /vendor; nothing is fetched from the internet. */
const markdownParser = window.markdownit({html:false, breaks:false, linkify:false, typographer:false});
const escapeCode = s => markdownParser.utils.escapeHtml(s);
markdownParser.renderer.rules.table_open = () => '<div class="message-table" tabindex="0" role="region" aria-label="Response table"><table>\n';
markdownParser.renderer.rules.table_close = () => '</table></div>\n';

/* ---- Diffs ---- */
function looksLikeDiff(code) {
  const lines = code.split('\n');
  return lines.some(l => l.startsWith('@@ ')) && lines.some(l => /^(\+\+\+|---) /.test(l));
}
function renderDiff(code) {
  let added = 0, removed = 0;
  const rows = code.replace(/\n$/, '').split('\n').map(line => {
    let kind = 'ctx';
    if (/^(\+\+\+|---) /.test(line) || /^(diff |index |new file|deleted file|similarity|rename )/.test(line)) kind = 'meta';
    else if (line.startsWith('@@')) kind = 'hunk';
    else if (line.startsWith('+')) { kind = 'add'; added++; }
    else if (line.startsWith('-')) { kind = 'del'; removed++; }
    const sign = kind === 'add' ? '+' : kind === 'del' ? '−' : '';
    const text = (kind === 'add' || kind === 'del') ? line.slice(1) : line;
    return `<span class="diff-line diff-${kind}"><span class="diff-sign" aria-hidden="true">${sign}</span><span class="diff-text">${escapeCode(text) || ' '}</span></span>`;
  }).join('');
  return {html:`<pre class="diff-view"><code class="language-diff">${rows}</code></pre>`, added, removed};
}

/* ---- Code blocks: language header, Copy, syntax colors ----
   The exact source rides along in an inert <template>, so Copy returns what the model wrote
   (a diff keeps its "-" lines) rather than the display markup. */
function codeSource(code) { return `<template class="code-source">${escapeCode(code)}</template>`; }
function codeBlockText(block) {
  const source = block?.querySelector(':scope > template.code-source');
  if (source) return source.content ? source.content.textContent : source.textContent;
  const pre = block?.querySelector('pre code, pre');
  return pre ? (pre.innerText ?? pre.textContent ?? '') : '';
}
markdownParser.renderer.rules.fence = (tokens, idx) => {
  const token = tokens[idx];
  const lang = (token.info || '').trim().split(/\s+/)[0].toLowerCase();
  const code = token.content;
  if (lang === 'diff' || lang === 'patch' || (!lang && looksLikeDiff(code))) {
    const diff = renderDiff(code);
    return `<div class="code-block diff-block"><div class="code-head"><span>Diff <b class="diff-stat"><i class="diff-plus">+${diff.added}</i> <i class="diff-minus">−${diff.removed}</i></b></span><button type="button" class="code-copy" data-copy-code>Copy</button></div>${diff.html}${codeSource(code)}</div>`;
  }
  let body = escapeCode(code), highlighted = false;
  const hl = typeof window.hljs !== 'undefined' ? window.hljs : null;
  if (hl && lang && hl.getLanguage(lang)) {
    try { body = hl.highlight(code, {language:lang, ignoreIllegals:true}).value; highlighted = true; } catch {}
  }
  const label = lang ? escapeCode(lang) : 'Code';
  const cls = lang ? ` class="language-${escapeCode(lang)}${highlighted ? ' hljs' : ''}"` : '';
  return `<div class="code-block"><div class="code-head"><span>${label}</span><button type="button" class="code-copy" data-copy-code>Copy</button></div><pre><code${cls}>${body}</code></pre>${codeSource(code)}</div>`;
};

/* ---- Math: $$display$$, \[display\], $inline$, \(inline\) ---- */
function renderMath(tex, display) {
  const k = typeof window.katex !== 'undefined' ? window.katex : null;
  if (!k) return `<code class="math-source">${escapeCode(tex)}</code>`;
  try { return k.renderToString(tex, {displayMode:display, throwOnError:false, output:'htmlAndMathml', trust:false, strict:'ignore'}); }
  catch { return `<code class="math-source">${escapeCode(tex)}</code>`; }
}
markdownParser.block.ruler.before('fence', 'math_block', (state, startLine, endLine, silent) => {
  const start = state.bMarks[startLine] + state.tShift[startLine];
  const first = state.src.slice(start, state.eMarks[startLine]).trim();
  const open = first.startsWith('$$') ? '$$' : first.startsWith('\\[') ? '\\[' : '';
  if (!open) return false;
  const close = open === '$$' ? '$$' : '\\]';
  let content = first.slice(2), line = startLine, found = false;
  if (content.trim().endsWith(close) && content.trim().length >= 2) { content = content.trim().slice(0, -2); found = true; }
  while (!found && ++line < endLine) {
    const text = state.src.slice(state.bMarks[line] + state.tShift[line], state.eMarks[line]);
    if (text.trim().endsWith(close)) { content += '\n' + text.trim().slice(0, -2); found = true; break; }
    content += '\n' + text;
  }
  if (!found) return false;
  if (silent) return true;
  const token = state.push('math_block', 'div', 0);
  token.content = content.trim(); token.map = [startLine, line + 1];
  state.line = line + 1;
  return true;
}, {alt:['paragraph', 'reference', 'blockquote', 'list']});
markdownParser.inline.ruler.before('escape', 'math_inline', (state, silent) => {
  const src = state.src, pos = state.pos;
  let open, close;
  if (src.startsWith('\\(', pos)) { open = '\\('; close = '\\)'; }
  else if (src[pos] === '$' && src[pos + 1] !== '$') { open = '$'; close = '$'; }
  else return false;
  const begin = pos + open.length;
  if (open === '$' && (/\s/.test(src[begin] || ' ') || /\d/.test(src[pos - 1] || ''))) return false;
  let end = src.indexOf(close, begin);
  while (end !== -1 && src[end - 1] === '\\') end = src.indexOf(close, end + 1);
  if (end === -1 || end === begin) return false;
  if (open === '$' && (/\s/.test(src[end - 1]) || /\d/.test(src[end + 1] || ''))) return false;
  if (!silent) { const token = state.push('math_inline', 'span', 0); token.content = src.slice(begin, end); }
  state.pos = end + close.length;
  return true;
});
markdownParser.renderer.rules.math_block = (tokens, idx) => `<div class="math-block">${renderMath(tokens[idx].content, true)}</div>\n`;
markdownParser.renderer.rules.math_inline = (tokens, idx) => renderMath(tokens[idx].content, false);

function renderMarkdown(text) {
  return markdownParser.render(String(text || ''));
}
