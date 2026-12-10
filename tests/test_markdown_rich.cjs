// Syntax colors, diff view and math with the bundled highlight.js and KaTeX.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const ctx={window:{markdownit:require('../platform/web/vendor/markdown-it-14.1.0.min.js')}};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync('platform/web/vendor/highlight-11.11.1.min.js','utf8')+'\nwindow.hljs=hljs;',ctx);
vm.runInContext(fs.readFileSync('platform/web/vendor/katex-0.16.22/katex.min.js','utf8'),Object.assign(ctx,{module:undefined,exports:undefined}));
if(!ctx.window.katex&&ctx.katex)ctx.window.katex=ctx.katex;
vm.runInContext(fs.readFileSync('platform/web/markdown.js','utf8'),ctx);
const render=ctx.renderMarkdown;

const py=render('```python\ndef ready():\n    return True\n```');
assert.match(py,/class="language-python hljs"/,'python fence is highlighted');
assert.match(py,/<span class="hljs-keyword">def<\/span>/,'keywords get token spans');
assert.match(py,/data-copy-code/,'code block keeps its Copy button');

const diff=render('```diff\n--- a/app.js\n+++ b/app.js\n@@ -1,2 +1,2 @@\n-const a = 1;\n+const a = 2;\n unchanged\n```');
assert.match(diff,/class="code-block diff-block"/,'diff fence renders as a diff view');
assert.match(diff,/diff-line diff-add/,'added lines are marked');
assert.match(diff,/diff-line diff-del/,'removed lines are marked');
assert.match(diff,/diff-plus">\+1<\/i> <i class="diff-minus">−1</,'header counts additions and removals');
assert.match(diff,/<template class="code-source">[^<]*\n-const a = 1;\n\+const a = 2;/,'the original patch text rides along for Copy');
const bare=render('```\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-x\n+y\n```');
assert.match(bare,/diff-block/,'an unlabeled unified diff is detected');

const inline=render('Energy is $E = mc^2$ here.');
assert.match(inline,/class="katex"/,'inline math renders with KaTeX');
const block=render('$$\n\\int_0^1 x\\,dx = \\tfrac12\n$$');
assert.match(block,/class="math-block"[\s\S]*katex-display/,'display math renders as a block');
const paren=render('Energy is \\(E=mc^2\\) here.');
assert.match(paren,/class="katex"/,'backslash-paren inline math renders');
assert.ok(!paren.includes('(E=mc^2)'),'its delimiters are not left as plain text');
assert.ok(render('A literal \\$5 stays.').includes('$5'),'an escaped dollar is still plain text');
const money=render('It costs $5 and $10 today.');
assert.ok(!money.includes('katex'),'prices are not mistaken for math');
assert.ok(!render('<script>alert(1)</script> $x$').includes('<script>'),'raw HTML stays text');
// Display math never swallows the text after it.
const runaway=render('$$E=mc^2$$ where E is energy.\n\nSome text.\n\n```js\nlet a=1;\n```\n\n$$\nb\n$$');
assert.ok(runaway.includes('Some text.'),'a paragraph after inline $$…$$ stays a paragraph');
assert.match(runaway,/<code class="language-js/,'a later code block still renders as code');
assert.ok(!runaway.includes('katex-error'),'no KaTeX error from swallowed text');
assert.equal((runaway.match(/class="math-block"/g)||[]).length,1,'the closing display block renders once');
const refs=render('\\[1\\] Smith, J. 2020.\n\nNext paragraph.');
assert.ok(!refs.includes('katex'),'a reference marker like \\[1\\] is not math');
assert.ok(refs.includes('Next paragraph.'),'text after a reference marker is kept');
const unclosed=render('$$\nx^2\n\nAfter a blank line.');
assert.ok(unclosed.includes('After a blank line.')&&!unclosed.includes('math-block'),'an unclosed $$ stops at a blank line');
// Inline $ does not cross code spans or touch words.
const jq=render('Call $(\'#id\') then `$.ajax(url)` to load.');
assert.ok(!jq.includes('katex')&&jq.includes('<code>$.ajax(url)</code>'),'jQuery and code spans are left alone');
const cost=render('Price is $5 (see `cost$`) ok');
assert.ok(!cost.includes('katex')&&cost.includes('<code>cost$</code>'),'a dollar inside a code span never closes math');
assert.ok(!render('Use df$age and df$income in R.').includes('katex'),'R column access is not math');
assert.ok(!render('Set $HOME/$PROJECT first.').includes('katex'),'shell variables are not math');
const dd=render('The formula $$x^2$$ is short.');
assert.match(dd,/katex-display/,'inline $$…$$ renders as display math');
assert.ok(!dd.includes('$'),'no stray dollar signs around it');
assert.match(render('So $x$ and $y$.'),/class="katex"[\s\S]*class="katex"/,'ordinary inline math still works');
// Size caps: model output cannot draw a huge box over the page.
const big=render('$\\rule{500em}{500em}$');
assert.ok(!/500em/.test(big.replace(/<annotation[\s\S]*?<\/annotation>/,''))&&/10em/.test(big),'rule size is capped at 10em');
// Diffs: a removed SQL comment counts as a removal, real file headers stay headers.
const sql=render('```diff\n--- a/q.sql\n+++ b/q.sql\n@@ -1,2 +1,1 @@\n--- note\n select 1;\n```');
assert.match(sql,/diff-minus">−1</,'a removed "-- note" line is counted');
assert.equal((sql.match(/diff-line diff-meta/g)||[]).length,2,'only the real file headers are meta');
// Highlighting is skipped while streaming and for huge blocks, and applied on the final render.
ctx.markdownStreaming=true; vm.runInContext('markdownStreaming=true',ctx);
assert.ok(!render('```python\ndef go():\n    pass\n```').includes('hljs-keyword'),'no syntax colors while streaming');
vm.runInContext('markdownStreaming=false',ctx);
assert.ok(render('```python\ndef go():\n    pass\n```').includes('hljs-keyword'),'colors return on the final render');
assert.ok(!render('```python\n'+'x = 1\n'.repeat(20000)+'```').includes('hljs'),'very large blocks stay plain');
console.log('PASS: syntax colors, diff view with counts, inline and display math, prices left alone, HTML still escaped, math edge cases, size caps, streaming without colors.');
