// Syntax colors, diff view and math with the bundled highlight.js and KaTeX.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const ctx={window:{markdownit:require('../web/vendor/markdown-it-14.1.0.min.js')}};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync('web/vendor/highlight-11.11.1.min.js','utf8')+'\nwindow.hljs=hljs;',ctx);
vm.runInContext(fs.readFileSync('web/vendor/katex-0.16.22/katex.min.js','utf8'),Object.assign(ctx,{module:undefined,exports:undefined}));
if(!ctx.window.katex&&ctx.katex)ctx.window.katex=ctx.katex;
vm.runInContext(fs.readFileSync('web/markdown.js','utf8'),ctx);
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
console.log('PASS: syntax colors, diff view with counts, inline and display math, prices left alone, HTML still escaped.');
