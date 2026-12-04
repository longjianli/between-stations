/*
 * Between Stations — tiny, safe Markdown + math renderer.
 *
 * - Math is tokenized FIRST so Markdown never touches TeX:
 *     $$…$$ and \[…\]  -> display math (may span lines, never a blank line)
 *     \(…\) and $…$    -> inline math (Pandoc rules: the opening $ is not followed by
 *                         whitespace; the closing $ is not preceded by whitespace and not
 *                         followed by a digit; no newline inside). "\$" is a literal dollar,
 *                         so "$5 and $10" stays plain text.
 * - Supported Markdown: ## / ### headings (# is demoted to ##), paragraphs, **bold**, *italic*,
 *   `code`, > blockquote, - / 1. lists (nested by indentation), --- rules, ``` fences.
 * - Raw HTML is never interpreted: known tags are dropped, everything else is text.
 *   Links and images render as their plain text only.
 * - Output is built with DOM APIs (render) or as escaped HTML (toHTML, used by tests).
 *   Math goes through katex.render(tex, element, {throwOnError:false}); without KaTeX the
 *   TeX source is shown in a code-styled span.
 *
 * Written in ES5 so it runs on old iOS Safari. UMD: window.BSMarkdown / module.exports.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) { module.exports = factory(); }
  else { root.BSMarkdown = factory(); }
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var MO = '', MC = '';                 // math placeholder delimiters
  var PUNCT = '!"#$%&\'()*+,-./:;<=>?@[\\]^_`{|}~';
  var HTML_TAGS = /^(a|abbr|b|big|blockquote|body|br|center|cite|code|col|colgroup|dd|del|details|dfn|div|dl|dt|em|embed|figcaption|figure|font|footer|form|h[1-6]|head|header|hr|html|i|iframe|img|input|ins|kbd|label|li|link|main|mark|meta|nav|object|ol|p|picture|pre|q|s|samp|script|section|small|source|span|strike|strong|style|sub|summary|sup|svg|table|tbody|td|tfoot|th|thead|title|tr|tt|u|ul|var|video|wbr)$/i;

  function isWS(c) { return c === ' ' || c === '\t' || c === '\n' || c === '\r' || c === '\f' || c === '\v' || c === ' ' || c === '　'; }
  function isDigit(c) { return c >= '0' && c <= '9'; }
  function isAlnum(c) { return !!c && /[A-Za-z0-9]/.test(c); }
  function isCJK(c) { return !!c && /[⺀-⿟　-〿぀-ヿ㄀-ㄯ㐀-䶿一-鿿豈-﫿＀-￯]/.test(c); }
  function isBlankLine(s) { return /^[ \t]*$/.test(s); }

  // ------------------------------------------------------------------ 1. math first

  function findDisplayClose(s, from) {
    for (var j = from; j < s.length - 1; j++) {
      var ch = s.charAt(j);
      if (ch === '\\') { j++; continue; }
      if (ch === '$' && s.charAt(j + 1) === '$') { return j; }
    }
    return -1;
  }

  function findInlineClose(s, from) {
    for (var j = from; j < s.length; j++) {
      var ch = s.charAt(j);
      if (ch === '\\') { j++; continue; }
      if (ch === '\n') { return -1; }
      if (ch === '$') {
        if (j === from || isWS(s.charAt(j - 1)) || isDigit(s.charAt(j + 1))) { return -1; }
        return j;
      }
    }
    return -1;
  }

  function extractMath(src) {
    var out = '', maths = [], i = 0, n = src.length;
    function push(tex, display, raw) {
      maths.push({ tex: tex, display: display, raw: raw });
      out += MO + (maths.length - 1) + MC;
    }
    while (i < n) {
      var c = src.charAt(i);
      if (c === '\\') {
        var d = src.charAt(i + 1);
        if (d === '[' || d === '(') {
          var close = d === '[' ? '\\]' : '\\)';
          var j = src.indexOf(close, i + 2);
          if (j !== -1) {
            var body = src.slice(i + 2, j);
            if (body.replace(/\s+/g, '') && !/\n[ \t]*\n/.test(body) && (d === '[' || body.indexOf('\n') === -1)) {
              push(body.replace(/^\s+|\s+$/g, ''), d === '[', src.slice(i, j + 2));
              i = j + 2;
              continue;
            }
          }
        }
        // Keep every other escape (including \$) for the inline parser.
        out += c + d;
        i += 2;
        continue;
      }
      if (c === '$') {
        if (src.charAt(i + 1) === '$') {
          var k = findDisplayClose(src, i + 2);
          if (k !== -1) {
            var body2 = src.slice(i + 2, k);
            if (body2.replace(/\s+/g, '') && !/\n[ \t]*\n/.test(body2)) {
              push(body2.replace(/^\s+|\s+$/g, ''), true, src.slice(i, k + 2));
              i = k + 2;
              continue;
            }
          }
          out += '$$';
          i += 2;
          continue;
        }
        var nx = src.charAt(i + 1);
        if (nx && !isWS(nx)) {
          var m = findInlineClose(src, i + 1);
          if (m !== -1) {
            push(src.slice(i + 1, m), false, src.slice(i, m + 1));
            i = m + 1;
            continue;
          }
        }
        out += '$';
        i += 1;
        continue;
      }
      out += c;
      i += 1;
    }
    return { text: out, maths: maths };
  }

  function restoreRaw(s, maths) {
    return s.replace(/(\d+)/g, function (_, k) { return maths[+k] ? maths[+k].raw : ''; });
  }

  // ------------------------------------------------------------------ 2. blocks

  var RE_FENCE = /^ {0,3}(`{3,}|~{3,})/;
  var RE_HEAD = /^ {0,3}(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*$/;
  var RE_HEAD_EMPTY = /^ {0,3}(#{1,6})[ \t]*$/;
  var RE_HR = /^ {0,3}([-*_])([ \t]*\1){2,}[ \t]*$/;
  var RE_QUOTE = /^ {0,3}>/;
  var RE_UL = /^( {0,3})([-*+])[ \t]+(.*)$/;
  var RE_OL = /^( {0,3})(\d{1,9})([.)])[ \t]+(.*)$/;
  var RE_DISPLAY_ONLY = /^[ \t]*(\d+)[ \t]*$/;

  function lead(l) { var m = /^[ \t]*/.exec(l); return m ? m[0].replace(/\t/g, '    ').length : 0; }

  function parseLines(lines, maths) {
    var blocks = [], i = 0, n = lines.length, m;

    function displayOnly(line) {
      var d = RE_DISPLAY_ONLY.exec(line);
      return d && maths[+d[1]] && maths[+d[1]].display ? +d[1] : -1;
    }
    function startsBlock(line) {
      return RE_FENCE.test(line) || RE_HEAD.test(line) || RE_HR.test(line) || RE_QUOTE.test(line) ||
        RE_UL.test(line) || RE_OL.test(line) || displayOnly(line) !== -1;
    }

    while (i < n) {
      var line = lines[i];
      if (isBlankLine(line)) { i++; continue; }

      if ((m = RE_FENCE.exec(line))) {
        var fence = m[1], buf = [];
        i++;
        while (i < n && lines[i].replace(/^ {0,3}/, '').indexOf(fence) !== 0) { buf.push(lines[i]); i++; }
        i++;
        blocks.push({ type: 'code', text: restoreRaw(buf.join('\n'), maths) });
        continue;
      }
      if ((m = RE_HEAD.exec(line)) || (m = RE_HEAD_EMPTY.exec(line))) {
        var lvl = m[1].length;
        if (m[2]) { blocks.push({ type: 'heading', level: lvl <= 2 ? 2 : (lvl === 3 ? 3 : 4), text: m[2] }); }
        i++;
        continue;
      }
      if (RE_HR.test(line)) { blocks.push({ type: 'hr' }); i++; continue; }
      if (RE_QUOTE.test(line)) {
        var q = [];
        while (i < n && !isBlankLine(lines[i]) && (RE_QUOTE.test(lines[i]) || (q.length && !startsBlock(lines[i])))) {
          q.push(lines[i].replace(/^ {0,3}> ?/, ''));
          i++;
        }
        blocks.push({ type: 'quote', children: parseLines(q, maths) });
        continue;
      }
      var ul = RE_UL.exec(line), ol = !ul && RE_OL.exec(line);
      if (ul || ol) {
        var res = parseList(lines, i, !!ol, maths, startsBlock);
        blocks.push(res.block);
        i = res.next;
        continue;
      }
      var di = displayOnly(line);
      if (di !== -1) { blocks.push({ type: 'math', math: maths[di] }); i++; continue; }

      var para = [line];
      i++;
      while (i < n && !isBlankLine(lines[i]) && !startsBlock(lines[i])) { para.push(lines[i]); i++; }
      blocks.push({ type: 'para', text: para.join('\n') });
    }
    return blocks;
  }

  function parseList(lines, i, ordered, maths, startsBlock) {
    var re = ordered ? RE_OL : RE_UL;
    var items = [], start = null, n = lines.length, baseIndent = -1;
    while (i < n) {
      var m = re.exec(lines[i]);
      if (!m) { break; }
      var indent = m[1].length;
      if (baseIndent === -1) { baseIndent = indent; }
      if (indent > baseIndent + 1) { break; }
      if (ordered && start === null) { start = parseInt(m[2], 10); }
      var itemLines = [ordered ? m[4] : m[3]];
      i++;
      while (i < n) {
        var l = lines[i];
        if (isBlankLine(l)) {
          var k = i + 1;
          while (k < n && isBlankLine(lines[k])) { k++; }
          if (k < n && lead(lines[k]) >= baseIndent + 2 && !(re.test(lines[k]) && lead(lines[k]) <= baseIndent + 1)) {
            itemLines.push('');
            i++;
            continue;
          }
          break;
        }
        if (re.test(l) && lead(l) <= baseIndent + 1) { break; }
        if (lead(l) >= baseIndent + 2) { itemLines.push(l.replace(/^(?: {1,4}|\t)/, '')); i++; continue; }
        if (startsBlock(l)) { break; }
        itemLines.push(l);
        i++;
      }
      items.push(parseLines(itemLines, maths));
      // a blank line followed by a sibling marker keeps the list going
      if (i < n && isBlankLine(lines[i])) {
        var k2 = i;
        while (k2 < n && isBlankLine(lines[k2])) { k2++; }
        if (k2 < n && re.test(lines[k2]) && lead(lines[k2]) <= baseIndent + 1) { i = k2; }
      }
    }
    return { block: { type: ordered ? 'ol' : 'ul', start: start, items: items }, next: i };
  }

  // ------------------------------------------------------------------ 3. inlines

  function countRun(s, i, ch) { var k = i; while (s.charAt(k) === ch) { k++; } return k - i; }

  function findCodeClose(s, from, run) {
    var j = from;
    while (j < s.length) {
      var k = s.indexOf('`', j);
      if (k === -1) { return -1; }
      var r = countRun(s, k, '`');
      if (r === run) { return k; }
      j = k + r;
    }
    return -1;
  }

  function findDelim(s, from, ch, len) {
    for (var j = from; j < s.length; j++) {
      var c = s.charAt(j);
      if (c === '\\') { j++; continue; }
      if (c === '`') {
        var r = countRun(s, j, '`'), cl = findCodeClose(s, j + r, r);
        if (cl !== -1) { j = cl + r - 1; }
        continue;
      }
      if (c !== ch) { continue; }
      var run = countRun(s, j, ch);
      if (run >= len && !isWS(s.charAt(j - 1))) {
        if (ch === '_' && isAlnum(s.charAt(j + run))) { j += run - 1; continue; }
        if (len === 1 && run !== 1) { j += run - 1; continue; }
        return j;   // the first `len` delimiters of the closing run close the span
      }
      j += run - 1;
    }
    return -1;
  }

  function tryEmphasis(s, i, ch, run, maths) {
    var after = s.charAt(i + run);
    if (!after || isWS(after)) { return null; }
    if (ch === '_' && isAlnum(s.charAt(i - 1))) { return null; }
    var len = run >= 3 ? 3 : run, close = -1;
    while (len > 0) {
      close = findDelim(s, i + run, ch, len);
      if (close > i + run) { break; }
      len--;
    }
    if (len <= 0) { return null; }
    var inner = parseInline(s.slice(i + run, close), maths);
    var node;
    if (len === 3) { node = { t: 'strong', c: [{ t: 'em', c: inner }] }; }
    else if (len === 2) { node = { t: 'strong', c: inner }; }
    else { node = { t: 'em', c: inner }; }
    // surplus opening delimiters (run - len) stay literal before the span
    return { node: node, next: close + len, extra: run - len };
  }

  function findBracketClose(s, i) {
    var depth = 0;
    for (var j = i; j < s.length; j++) {
      var c = s.charAt(j);
      if (c === '\\') { j++; continue; }
      if (c === '[') { depth++; }
      else if (c === ']') { depth--; if (depth === 0) { return j; } }
      else if (c === '\n' && s.charAt(j + 1) === '\n') { return -1; }
    }
    return -1;
  }

  function parseInline(s, maths) {
    var out = [], buf = '', i = 0, n = s.length, m;
    function flush() { if (buf) { out.push({ t: 'text', v: buf }); buf = ''; } }
    while (i < n) {
      var c = s.charAt(i);
      if (c === '\\') {
        var d = s.charAt(i + 1);
        if (d === '\n') { flush(); out.push({ t: 'br' }); i += 2; continue; }
        if (d && PUNCT.indexOf(d) !== -1) { buf += d; i += 2; continue; }
        buf += c;
        i++;
        continue;
      }
      if (c === MO) {
        var e = s.indexOf(MC, i + 1);
        var mm = e === -1 ? null : maths[+s.slice(i + 1, e)];
        if (mm) { flush(); out.push({ t: 'math', m: mm }); i = e + 1; continue; }
        i++;
        continue;
      }
      if (c === '`') {
        var run = countRun(s, i, '`'), cl = findCodeClose(s, i + run, run);
        if (cl !== -1) {
          flush();
          var code = restoreRaw(s.slice(i + run, cl), maths).replace(/\n/g, ' ');
          if (/^ .* $/.test(code) && code.replace(/ /g, '')) { code = code.slice(1, -1); }
          out.push({ t: 'code', v: code });
          i = cl + run;
          continue;
        }
        buf += s.substr(i, run);
        i += run;
        continue;
      }
      if (c === '*' || c === '_') {
        var r = countRun(s, i, c), em = tryEmphasis(s, i, c, r, maths);
        if (em) {
          if (em.extra > 0) { buf += s.substr(i, em.extra); }
          flush();
          out.push(em.node);
          i = em.next;
          continue;
        }
        buf += s.substr(i, r);
        i += r;
        continue;
      }
      if ((c === '!' && s.charAt(i + 1) === '[') || c === '[') {
        var open = c === '!' ? i + 1 : i, bc = findBracketClose(s, open);
        if (bc !== -1 && s.charAt(bc + 1) === '(') {
          var pc = s.indexOf(')', bc + 2);
          if (pc !== -1 && s.slice(bc + 2, pc).indexOf('\n\n') === -1) {
            flush();
            var label = parseInline(s.slice(open + 1, bc), maths);
            for (var li = 0; li < label.length; li++) { out.push(label[li]); }
            i = pc + 1;
            continue;
          }
        }
      }
      if (c === '<') {
        var rest = s.slice(i, i + 2000);
        if ((m = /^<(https?:\/\/[^\s<>]+)>/i.exec(rest))) { buf += m[1]; i += m[0].length; continue; }
        if ((m = /^<!--[\s\S]*?-->/.exec(rest))) { i += m[0].length; continue; }
        if ((m = /^<\/?([A-Za-z][A-Za-z0-9-]*)(?:\s[^<>]*)?\/?>/.exec(rest)) && HTML_TAGS.test(m[1])) {
          var tag = m[1].toLowerCase();
          i += m[0].length;
          if ((tag === 'script' || tag === 'style') && m[0].charAt(1) !== '/') {
            var endTag = s.toLowerCase().indexOf('</' + tag, i);
            if (endTag !== -1) { var gt = s.indexOf('>', endTag); i = gt === -1 ? n : gt + 1; }
          }
          continue;
        }
      }
      if (c === '\n') {
        if (/ {2,}$/.test(buf)) {
          buf = buf.replace(/ +$/, '');
          flush();
          out.push({ t: 'br' });
        } else {
          buf = buf.replace(/[ \t]+$/, '');
          var prev = buf.charAt(buf.length - 1);
          var j2 = i + 1;
          while (s.charAt(j2) === ' ' || s.charAt(j2) === '\t') { j2++; }
          if (!(isCJK(prev) && isCJK(s.charAt(j2)))) { buf += ' '; }
        }
        i++;
        while (s.charAt(i) === ' ' || s.charAt(i) === '\t') { i++; }
        continue;
      }
      buf += c;
      i++;
    }
    flush();
    return out;
  }

  // ------------------------------------------------------------------ 4. parse API

  function parse(src) {
    var ex = extractMath(String(src == null ? '' : src).replace(/\r\n?/g, '\n'));
    var blocks = parseLines(ex.text.split('\n'), ex.maths);
    return { blocks: blocks, maths: ex.maths };
  }

  function inlineOf(block, maths) {
    if (!block._inline) { block._inline = parseInline(block.text, maths); }
    return block._inline;
  }

  function soleDisplayMath(nodes) {
    var found = null;
    for (var i = 0; i < nodes.length; i++) {
      var nd = nodes[i];
      if (nd.t === 'text' && !nd.v.replace(/\s+/g, '')) { continue; }
      if (nd.t === 'math' && nd.m.display && !found) { found = nd.m; continue; }
      return null;
    }
    return found;
  }

  // ------------------------------------------------------------------ 5. DOM rendering

  function renderMath(m, el, katex) {
    if (katex && typeof katex.render === 'function') {
      try {
        katex.render(m.tex, el, { displayMode: !!m.display, throwOnError: false, strict: 'ignore', trust: false, maxExpand: 500 });
        return;
      } catch (e) { /* fall back to source */ }
    }
    el.className += ' math-fallback';
    el.textContent = m.tex;
  }

  function render(src, container, opts) {
    opts = opts || {};
    var doc = container.ownerDocument || document;
    var katex = opts.katex !== undefined ? opts.katex : (typeof window !== 'undefined' ? window.katex : null);
    var parsed = parse(src);

    function el(tag, cls) { var e = doc.createElement(tag); if (cls) { e.className = cls; } return e; }

    function inlines(nodes, parent) {
      for (var i = 0; i < nodes.length; i++) {
        var nd = nodes[i], e;
        if (nd.t === 'text') { parent.appendChild(doc.createTextNode(nd.v)); }
        else if (nd.t === 'strong' || nd.t === 'em') { e = el(nd.t); inlines(nd.c, e); parent.appendChild(e); }
        else if (nd.t === 'code') { e = el('code'); e.textContent = nd.v; parent.appendChild(e); }
        else if (nd.t === 'br') { parent.appendChild(el('br')); }
        else if (nd.t === 'math') {
          e = el('span', nd.m.display ? 'math math-display' : 'math math-inline');
          renderMath(nd.m, e, katex);
          parent.appendChild(e);
        }
      }
    }

    function blocks(list, parent) {
      for (var i = 0; i < list.length; i++) {
        var b = list[i], e;
        if (b.type === 'heading') { e = el('h' + b.level); inlines(inlineOf(b, parsed.maths), e); }
        else if (b.type === 'para') {
          var nodes = inlineOf(b, parsed.maths), solo = soleDisplayMath(nodes);
          if (solo) { e = el('div', 'math-block'); renderMath(solo, e, katex); }
          else { e = el('p'); inlines(nodes, e); }
        }
        else if (b.type === 'math') { e = el('div', 'math-block'); renderMath(b.math, e, katex); }
        else if (b.type === 'quote') { e = el('blockquote'); blocks(b.children, e); }
        else if (b.type === 'ul' || b.type === 'ol') {
          e = el(b.type);
          if (b.type === 'ol' && b.start != null && b.start !== 1) { e.setAttribute('start', String(b.start)); }
          for (var k = 0; k < b.items.length; k++) {
            var li = el('li'), item = b.items[k];
            if (item.length === 1 && item[0].type === 'para') { inlines(inlineOf(item[0], parsed.maths), li); }
            else { blocks(item, li); }
            e.appendChild(li);
          }
        }
        else if (b.type === 'hr') { e = el('hr'); }
        else if (b.type === 'code') { e = el('pre'); var c = el('code'); c.textContent = b.text; e.appendChild(c); }
        if (e) { parent.appendChild(e); }
      }
    }

    var frag = doc.createDocumentFragment();
    blocks(parsed.blocks, frag);
    container.appendChild(frag);
    return container;
  }

  // ------------------------------------------------------------------ 6. HTML string output (tests / no-DOM)

  function esc(s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function toHTML(src, opts) {
    opts = opts || {};
    var katex = opts.katex || null;
    var parsed = parse(src);

    function math(m) {
      var cls = m.display ? 'math math-display' : 'math math-inline';
      if (katex && typeof katex.renderToString === 'function') {
        try { return '<span class="' + cls + '">' + katex.renderToString(m.tex, { displayMode: !!m.display, throwOnError: false, strict: 'ignore' }) + '</span>'; }
        catch (e) { /* fall through */ }
      }
      return '<span class="' + cls + ' math-fallback">' + esc(m.tex) + '</span>';
    }
    function inl(nodes) {
      var o = '';
      for (var i = 0; i < nodes.length; i++) {
        var nd = nodes[i];
        if (nd.t === 'text') { o += esc(nd.v); }
        else if (nd.t === 'strong' || nd.t === 'em') { o += '<' + nd.t + '>' + inl(nd.c) + '</' + nd.t + '>'; }
        else if (nd.t === 'code') { o += '<code>' + esc(nd.v) + '</code>'; }
        else if (nd.t === 'br') { o += '<br>'; }
        else if (nd.t === 'math') { o += math(nd.m); }
      }
      return o;
    }
    function blk(list) {
      var o = '';
      for (var i = 0; i < list.length; i++) {
        var b = list[i];
        if (b.type === 'heading') { o += '<h' + b.level + '>' + inl(inlineOf(b, parsed.maths)) + '</h' + b.level + '>'; }
        else if (b.type === 'para') {
          var nodes = inlineOf(b, parsed.maths), solo = soleDisplayMath(nodes);
          o += solo ? '<div class="math-block">' + math(solo) + '</div>' : '<p>' + inl(nodes) + '</p>';
        }
        else if (b.type === 'math') { o += '<div class="math-block">' + math(b.math) + '</div>'; }
        else if (b.type === 'quote') { o += '<blockquote>' + blk(b.children) + '</blockquote>'; }
        else if (b.type === 'ul' || b.type === 'ol') {
          o += '<' + b.type + (b.type === 'ol' && b.start != null && b.start !== 1 ? ' start="' + b.start + '"' : '') + '>';
          for (var k = 0; k < b.items.length; k++) {
            var item = b.items[k];
            o += '<li>' + (item.length === 1 && item[0].type === 'para' ? inl(inlineOf(item[0], parsed.maths)) : blk(item)) + '</li>';
          }
          o += '</' + b.type + '>';
        }
        else if (b.type === 'hr') { o += '<hr>'; }
        else if (b.type === 'code') { o += '<pre><code>' + esc(b.text) + '</code></pre>'; }
      }
      return o;
    }
    return blk(parsed.blocks);
  }

  // ------------------------------------------------------------------ 7. plain text (reading time)

  function plainText(src) {
    var parsed = parse(src), out = [];
    function inl(nodes) {
      for (var i = 0; i < nodes.length; i++) {
        var nd = nodes[i];
        if (nd.t === 'text' || nd.t === 'code') { out.push(nd.v); }
        else if (nd.t === 'strong' || nd.t === 'em') { inl(nd.c); }
        else if (nd.t === 'math') { out.push(' '); }
      }
    }
    function blk(list) {
      for (var i = 0; i < list.length; i++) {
        var b = list[i];
        if (b.type === 'heading' || b.type === 'para') { inl(inlineOf(b, parsed.maths)); out.push('\n'); }
        else if (b.type === 'quote') { blk(b.children); }
        else if (b.type === 'ul' || b.type === 'ol') { for (var k = 0; k < b.items.length; k++) { blk(b.items[k]); } }
        else if (b.type === 'code') { out.push(b.text + '\n'); }
      }
    }
    blk(parsed.blocks);
    return out.join('');
  }

  return { parse: parse, extractMath: extractMath, render: render, toHTML: toHTML, plainText: plainText, version: 1 };
}));
