#!/usr/bin/env node
// Validate TeX snippets with the same vendored KaTeX the site uses.
// stdin: JSON [{"tex": "...", "display": true|false}]  ->  stdout: JSON [{"i", "tex", "error"}] (failures only)
'use strict';
const path = require('path');
const katex = require(path.join(__dirname, '..', 'site', 'vendor', 'katex', 'katex.min.js'));

let buf = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', (d) => { buf += d; });
process.stdin.on('end', () => {
  const items = JSON.parse(buf || '[]');
  const errors = [];
  items.forEach((it, i) => {
    try {
      katex.renderToString(it.tex, { displayMode: !!it.display, throwOnError: true, strict: 'ignore' });
    } catch (e) {
      errors.push({ i, tex: it.tex, error: String((e && e.message) || e).slice(0, 300) });
    }
  });
  process.stdout.write(JSON.stringify(errors));
});
