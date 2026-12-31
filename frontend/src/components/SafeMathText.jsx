import { useMemo } from 'react';
import { convertLatexToMarkup } from 'mathlive';

/**
 * Safely renders mixed plain text, Unicode Tamil, and LaTeX math expressions
 * ($$...$$, $...$, \[...\], \(...\), or bare \frac{...}{...}, \text{...}, \sqrt{...}, etc.)
 * using MathLive's offline convertLatexToMarkup renderer with a balanced-brace scanner
 * so nested superscripts/braces like \frac{\text{...}}{1/12^{th} ...} render cleanly!
 * Plain text and Tamil segments are rendered directly as React text nodes (never via innerHTML).
 */
const DELIMITED_RE = /(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$(?!\s)[^$\n]+?(?<!\s)\$)/g;
const CMD_START_RE = /\\(text|mathrm|mathbf|frac|dfrac|sqrt|left|right|times|div|pm|cdot|alpha|beta|gamma|theta|lambda|mu|pi|sigma|Delta|Omega|le|ge|ne|approx|rightarrow|Rightarrow|infty|sum|int)\b/g;

function readBalancedGroup(str, startIdx, openCh, closeCh) {
  if (str[startIdx] !== openCh) return -1;
  let depth = 0;
  for (let i = startIdx; i < str.length; i++) {
    if (str[i] === openCh && str[i - 1] !== '\\') depth++;
    else if (str[i] === closeCh && str[i - 1] !== '\\') {
      depth--;
      if (depth === 0) return i + 1;
    }
  }
  return -1;
}

function consumeLatexExpr(str, startIdx) {
  let i = startIdx;
  const n = str.length;
  while (i < n) {
    const ch = str[i];
    if (ch === '\\') {
      const m = str.slice(i).match(/^\\[a-zA-Z]+/);
      if (m) {
        i += m[0].length;
        continue;
      }
      if (i + 1 < n && '{}()[] ,;:!'.includes(str[i + 1])) {
        i += 2;
        continue;
      }
      break;
    }
    if (ch === '{') {
      const end = readBalancedGroup(str, i, '{', '}');
      if (end === -1) return startIdx; // unbalanced -> abort safely
      i = end;
      continue;
    }
    if (ch === '[') {
      const end = readBalancedGroup(str, i, '[', ']');
      if (end === -1) break;
      i = end;
      continue;
    }
    if (ch === ' ') {
      // Continue only if another LaTeX token / operator / brace follows
      const rest = str.slice(i).match(/^\s+(?:\\[a-zA-Z]+|\{|=|\+|\-|\*|\/|\^|_)/);
      if (rest) {
        i += str.slice(i).match(/^\s+/)[0].length;
        continue;
      }
      break;
    }
    if ('^_=+-*/()0123456789.'.includes(ch)) {
      i++;
      continue;
    }
    break;
  }
  return i;
}

function renderLatexPiece(rawLatex, displayMode, key) {
  const cleaned = (rawLatex || '').trim();
  if (!cleaned) return null;
  try {
    const markup = convertLatexToMarkup(cleaned, {
      defaultMode: displayMode ? 'math' : 'inline-math',
    });
    if (!markup || markup.includes('ML__error')) {
      return (
        <span key={key} style={{ fontFamily: 'inherit' }}>
          {cleaned}
        </span>
      );
    }
    return (
      <span
        key={key}
        className={displayMode ? 'safe-math-block' : 'safe-math-inline'}
        dangerouslySetInnerHTML={{ __html: markup }}
      />
    );
  } catch {
    return (
      <span key={key} style={{ fontFamily: 'inherit' }}>
        {cleaned}
      </span>
    );
  }
}

function splitBareLatex(text, prefixKey) {
  if (!text || !text.includes('\\')) return text;
  const nodes = [];
  let cursor = 0;
  let idx = 0;
  CMD_START_RE.lastIndex = 0;
  let match;
  while ((match = CMD_START_RE.exec(text)) !== null) {
    if (match.index < cursor) continue;
    const end = consumeLatexExpr(text, match.index);
    if (end <= match.index) {
      // Unbalanced or invalid -> emit verbatim safely
      continue;
    }
    if (match.index > cursor) {
      nodes.push(text.slice(cursor, match.index));
    }
    let expr = text.slice(match.index, end);
    const trailMatch = expr.match(/([.,;:])+$/);
    const body = trailMatch ? expr.slice(0, -trailMatch[0].length) : expr;
    const trail = trailMatch ? trailMatch[0] : '';
    if (body.trim()) {
      nodes.push(renderLatexPiece(body, false, `${prefixKey}-b-${idx++}`));
    }
    if (trail) nodes.push(trail);
    cursor = end;
    CMD_START_RE.lastIndex = end;
  }
  if (cursor < text.length) {
    nodes.push(text.slice(cursor));
  }
  return nodes.length ? nodes : text;
}

export default function SafeMathText({ text, className = '', style }) {
  const rendered = useMemo(() => {
    if (text == null) return '';
    const str = String(text);
    if (!str.includes('\\') && !str.includes('$')) {
      return str;
    }
    const parts = [];
    let last = 0;
    let match;
    let idx = 0;
    DELIMITED_RE.lastIndex = 0;
    while ((match = DELIMITED_RE.exec(str)) !== null) {
      if (match.index > last) {
        parts.push(splitBareLatex(str.slice(last, match.index), `t-${idx}`));
      }
      const token = match[0];
      if (token.startsWith('$$') && token.endsWith('$$')) {
        parts.push(renderLatexPiece(token.slice(2, -2), true, `d-${idx}`));
      } else if (token.startsWith('\\[') && token.endsWith('\\]')) {
        parts.push(renderLatexPiece(token.slice(2, -2), true, `d-${idx}`));
      } else if (token.startsWith('\\(') && token.endsWith('\\)')) {
        parts.push(renderLatexPiece(token.slice(2, -2), false, `i-${idx}`));
      } else if (token.startsWith('$') && token.endsWith('$')) {
        const inner = token.slice(1, -1);
        if (/^\d+(?:[.,]\d+)?$/.test(inner.trim())) {
          parts.push(token);
        } else {
          parts.push(renderLatexPiece(inner, false, `i-${idx}`));
        }
      }
      last = match.index + token.length;
      idx += 1;
    }
    if (last < str.length) {
      parts.push(splitBareLatex(str.slice(last), `t-${idx}`));
    }
    return parts;
  }, [text]);

  return (
    <span className={className} style={style}>
      {rendered}
    </span>
  );
}
