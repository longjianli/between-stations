#!/usr/bin/env node
/* Unit tests for site/assets/md.js (run: node tests/md.test.js). No dependencies. */
'use strict';
var assert = require('assert');
var path = require('path');
var fs = require('fs');
var md = require(path.join(__dirname, '..', 'site', 'assets', 'md.js'));
var katex = require(path.join(__dirname, '..', 'site', 'vendor', 'katex', 'katex.min.js'));

var passed = 0, failed = 0;
function test(name, fn) {
  try { fn(); passed++; }
  catch (e) { failed++; console.error('FAIL ' + name + '\n  ' + (e && e.message || e)); }
}
function maths(src) { return md.extractMath(src).maths.map(function (m) { return (m.display ? 'D:' : 'I:') + m.tex; }); }
function html(src) { return md.toHTML(src); }

// ---------------------------------------------------------------- math tokenization
test('inline math basic', function () { assert.deepStrictEqual(maths('a $x^2+y^2$ b'), ['I:x^2+y^2']); });
test('money is not math: $5 and $10', function () { assert.deepStrictEqual(maths('costs $5 and $10 today'), []); });
test('money is not math: $20,000 and $30,000', function () { assert.deepStrictEqual(maths('$20,000 and $30,000'), []); });
test('closing $ followed by digit is not a closer', function () { assert.deepStrictEqual(maths('from $a$5 on'), []); });
test('opening $ followed by space is literal', function () { assert.deepStrictEqual(maths('pay $ 5 or $x$'), ['I:x']); });
test('closing $ preceded by space fails, later math still parses', function () { assert.deepStrictEqual(maths('$5 then $x$'), ['I:x']); });
test('escaped dollar is literal', function () {
  assert.deepStrictEqual(maths('price \\$5 and \\$10'), []);
  assert.strictEqual(html('price \\$5 and \\$10'), '<p>price $5 and $10</p>');
});
test('escaped dollar next to math', function () { assert.deepStrictEqual(maths('\\$3 and $p$'), ['I:p']); });
test('display math on its own lines', function () {
  assert.deepStrictEqual(maths('before\n\n$$\n\\frac{a}{b}\n$$\n\nafter'), ['D:\\frac{a}{b}']);
});
test('display math single line', function () { assert.deepStrictEqual(maths('$$E=mc^2$$'), ['D:E=mc^2']); });
test('display math cannot span a blank line', function () { assert.deepStrictEqual(maths('$$a\n\nb$$'), []); });
test('\\[ \\] and \\( \\)', function () {
  assert.deepStrictEqual(maths('x \\(a+b\\) y \\[c\\]'), ['I:a+b', 'D:c']);
});
test('inline math cannot contain newline', function () { assert.deepStrictEqual(maths('$a\nb$'), []); });
test('dollar inside inline math via \\$', function () { assert.deepStrictEqual(maths('$\\$x$'), ['I:\\$x']); });
test('adjacent inline maths', function () { assert.deepStrictEqual(maths('$a$$b$'), ['I:a', 'I:b']); });
test('markdown chars inside math untouched', function () {
  var out = html('Let $a_1 * b_2 * c$ and $x_{i}^{*}$.');
  assert.ok(out.indexOf('<em>') === -1, out);
  assert.deepStrictEqual(maths('Let $a_1 * b_2 * c$ and $x_{i}^{*}$.'), ['I:a_1 * b_2 * c', 'I:x_{i}^{*}']);
});
test('CJK text around inline math', function () { assert.deepStrictEqual(maths('设想同时检验 $m$ 个零假设'), ['I:m']); });

// ---------------------------------------------------------------- blocks
test('headings demote h1, keep h2/h3', function () {
  assert.strictEqual(html('# T\n\n## A\n\n### B'), '<h2>T</h2><h2>A</h2><h3>B</h3>');
});
test('paragraphs and soft breaks', function () {
  assert.strictEqual(html('one\ntwo\n\nthree'), '<p>one two</p><p>three</p>');
  assert.strictEqual(html('中文\n接着'), '<p>中文接着</p>');
});
test('hard break with two spaces', function () { assert.strictEqual(html('a  \nb'), '<p>a<br>b</p>'); });
test('bold / italic / code', function () {
  assert.strictEqual(html('**b** and *i* and `c*d`'), '<p><strong>b</strong> and <em>i</em> and <code>c*d</code></p>');
  assert.strictEqual(html('这是**重点**内容'), '<p>这是<strong>重点</strong>内容</p>');
  assert.strictEqual(html('**“引号”**后'), '<p><strong>“引号”</strong>后</p>');
  assert.strictEqual(html('***both***'), '<p><strong><em>both</em></strong></p>');
  assert.strictEqual(html('snake_case_name stays'), '<p>snake_case_name stays</p>');
  assert.strictEqual(html('2 * 3 * 4'), '<p>2 * 3 * 4</p>');
  assert.strictEqual(html('**a *b* c**'), '<p><strong>a <em>b</em> c</strong></p>');
});
test('blockquote', function () { assert.strictEqual(html('> quoted\n> more'), '<blockquote><p>quoted more</p></blockquote>'); });
test('unordered list', function () { assert.strictEqual(html('- a\n- b'), '<ul><li>a</li><li>b</li></ul>'); });
test('ordered list with start', function () { assert.strictEqual(html('3. a\n4. b'), '<ol start="3"><li>a</li><li>b</li></ol>'); });
test('list then paragraph', function () { assert.strictEqual(html('- a\n- b\n\npara'), '<ul><li>a</li><li>b</li></ul><p>para</p>'); });
test('nested list', function () {
  assert.strictEqual(html('- a\n  - a1\n- b'), '<ul><li><p>a</p><ul><li>a1</li></ul></li><li>b</li></ul>');
});
test('loose list items separated by blank lines', function () { assert.strictEqual(html('1. a\n\n2. b'), '<ol><li>a</li><li>b</li></ol>'); });
test('hr', function () { assert.strictEqual(html('a\n\n---\n\nb'), '<p>a</p><hr><p>b</p>'); });
test('fenced code is escaped', function () { assert.strictEqual(html('```\n<b>x</b> $y$\n```'), '<pre><code>&lt;b&gt;x&lt;/b&gt; $y$</code></pre>'); });
test('display math block becomes div', function () {
  assert.strictEqual(html('$$x$$'), '<div class="math-block"><span class="math math-display math-fallback">x</span></div>');
});
test('display math between paragraph lines splits the paragraph', function () {
  assert.strictEqual(html('Text\n$$x$$\nmore'),
    '<p>Text</p><div class="math-block"><span class="math math-display math-fallback">x</span></div><p>more</p>');
});

// ---------------------------------------------------------------- safety
test('raw HTML tags dropped, script content removed', function () {
  assert.strictEqual(html('a <b>bold</b> <script>alert(1)</script> c'), '<p>a bold  c</p>');
  assert.strictEqual(html('<img src=x onerror=alert(1)>hi'), '<p>hi</p>');
});
test('non-tag angle brackets are escaped text', function () {
  assert.strictEqual(html('x < y > z and a<b'), '<p>x &lt; y &gt; z and a&lt;b</p>');
});
test('links and images render as text only', function () {
  assert.strictEqual(html('see [the paper](https://x.org/a) and ![fig](f.png)'), '<p>see the paper and fig</p>');
  assert.strictEqual(html('<https://example.com/a>'), '<p>https://example.com/a</p>');
});
test('javascript: links never become links', function () {
  var out = html('[click](javascript:alert(1))');
  assert.ok(out.indexOf('href') === -1 && out.indexOf('javascript') === -1, out);
});
test('attribute-ish text is escaped', function () { assert.strictEqual(html('"quotes" & \'apos\''), '<p>&quot;quotes&quot; &amp; &#39;apos&#39;</p>'); });

// ---------------------------------------------------------------- KaTeX integration
test('KaTeX renders math via renderToString without errors', function () {
  var out = md.toHTML('Inline $\\mathbb{E}[X]$ and\n\n$$\\Pr(V\\ge 1)=\\frac{a}{b}$$', { katex: katex });
  assert.ok(out.indexOf('class="katex"') !== -1, 'katex output present');
  assert.ok(out.indexOf('katex-error') === -1, 'no katex-error');
  assert.ok(out.indexOf('katex-display') !== -1, 'display math present');
});

test('every sample article renders with KaTeX: no errors, no leftover $ delimiters', function () {
  var dataPath = path.join(__dirname, '..', 'site', 'data', 'articles.json');
  var idx = JSON.parse(fs.readFileSync(dataPath, 'utf8'));
  var problems = [];
  idx.articles.forEach(function (a) {
    ['zh', 'en'].forEach(function (lang) {
      ['accessible', 'detailed'].forEach(function (depth) {
        var src = a[lang][depth];
        var out = md.toHTML(src, { katex: katex });
        if (out.indexOf('katex-error') !== -1) { problems.push(a.id + ' ' + lang + '.' + depth + ': katex-error'); }
        // strip KaTeX output, then look for stray math delimiters in the remaining text
        var text = out.replace(/<span class="math[^"]*">[\s\S]*?<\/span><\/span><\/span>/g, ' ').replace(/<[^>]+>/g, '');
        if (/\$\$/.test(text)) { problems.push(a.id + ' ' + lang + '.' + depth + ': stray $$'); }
        var parsed = md.parse(src);
        var expectMath = depth === 'detailed';
        if (expectMath && parsed.maths.length === 0) { problems.push(a.id + ' ' + lang + '.' + depth + ': no math found'); }
      });
    });
  });
  assert.deepStrictEqual(problems, []);
});

test('plainText strips math and markup', function () {
  assert.strictEqual(md.plainText('## H\n\n**a** $x$ b'), 'H\na   b\n');
});

console.log((failed ? 'FAILED' : 'OK') + ': ' + passed + ' passed, ' + failed + ' failed');
process.exit(failed ? 1 : 0);
