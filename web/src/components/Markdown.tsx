import type { ReactNode } from "react";

/**
 * A deliberately small Markdown renderer for assistant replies.
 *
 * Why not `react-markdown`: the text being rendered can quote restaurant
 * descriptions, which are attacker-controlled. A library that produces an
 * HTML string needs a sanitiser behind it, and a sanitiser is one
 * misconfiguration away from an injection. This produces **React nodes only**
 * - there is no HTML string anywhere in the pipeline and no
 * `dangerouslySetInnerHTML`, so markup in the source text can never become
 * markup in the DOM. It is also ~2KB instead of ~40KB.
 *
 * Supports exactly what the model actually emits: paragraphs, bullet and
 * numbered lists, `**bold**`, `*italic*` and `` `code` ``. Links and raw HTML
 * are intentionally *not* supported - a model that has just read an injected
 * restaurant description should not be able to render a clickable link.
 */
export function Markdown({ text }: { text: string }) {
  if (!text) return null;
  return <>{renderBlocks(text)}</>;
}

function renderBlocks(text: string): ReactNode[] {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const out: ReactNode[] = [];
  let paragraph: string[] = [];
  let list: { ordered: boolean; items: string[] } | null = null;
  let key = 0;

  const flushParagraph = () => {
    if (!paragraph.length) return;
    out.push(<p key={key++}>{renderInline(paragraph.join("\n"))}</p>);
    paragraph = [];
  };

  const flushList = () => {
    if (!list) return;
    const items = list.items.map((item, i) => (
      <li key={i}>{renderInline(item)}</li>
    ));
    out.push(
      list.ordered ? <ol key={key++}>{items}</ol> : <ul key={key++}>{items}</ul>,
    );
    list = null;
  };

  for (const line of lines) {
    const bullet = /^\s*[-*•]\s+(.*)$/.exec(line);
    const numbered = /^\s*\d+[.)]\s+(.*)$/.exec(line);

    if (bullet) {
      flushParagraph();
      if (!list || list.ordered) {
        flushList();
        list = { ordered: false, items: [] };
      }
      list.items.push(bullet[1]);
      continue;
    }
    if (numbered) {
      flushParagraph();
      if (!list || !list.ordered) {
        flushList();
        list = { ordered: true, items: [] };
      }
      list.items.push(numbered[1]);
      continue;
    }
    if (!line.trim()) {
      flushParagraph();
      flushList();
      continue;
    }
    flushList();
    paragraph.push(line);
  }

  flushParagraph();
  flushList();
  return out;
}

//: Ordered so `**bold**` is matched before `*italic*`.
const INLINE = /(\*\*[^*\n]+\*\*|`[^`\n]+`|(?<![*\w])\*[^*\n]+\*(?!\w)|(?<![_\w])_[^_\n]+_(?!\w))/g;

function renderInline(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let key = 0;

  for (const match of text.matchAll(INLINE)) {
    const index = match.index ?? 0;
    if (index > last) out.push(text.slice(last, index));

    const token = match[0];
    if (token.startsWith("**")) {
      out.push(<strong key={key++}>{token.slice(2, -2)}</strong>);
    } else if (token.startsWith("`")) {
      out.push(<code key={key++}>{token.slice(1, -1)}</code>);
    } else {
      out.push(<em key={key++}>{token.slice(1, -1)}</em>);
    }
    last = index + token.length;
  }

  if (last < text.length) out.push(text.slice(last));
  return out;
}
