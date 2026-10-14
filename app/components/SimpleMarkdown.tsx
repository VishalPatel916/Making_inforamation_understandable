import type { ReactNode } from "react";

// Renders the small Markdown subset Gemini uses (headings, bullet and numbered
// lists — including indented sub-lists — and **bold**) so answers read as clear
// sections instead of raw symbols.

interface ListItem {
  text: string;
  children: ListBlock[];
}

interface ListBlock {
  kind: "list";
  ordered: boolean;
  items: ListItem[];
}

type Block =
  | { kind: "heading"; level: number; text: string }
  | ListBlock
  | { kind: "p"; lines: string[] };

function indentOf(rawLine: string): number {
  return (rawLine.match(/^\s*/)?.[0] ?? "").replace(/\t/g, "    ").length;
}

function parseBlocks(markdown: string): Block[] {
  const blocks: Block[] = [];
  // Open lists from outermost to innermost, with the indent they started at.
  let stack: { indent: number; list: ListBlock }[] = [];

  for (const rawLine of markdown.split("\n")) {
    const line = rawLine.trim();
    const indent = indentOf(rawLine);
    const last = blocks[blocks.length - 1];

    if (!line) {
      // A blank line ends a paragraph but lets lists continue.
      if (last?.kind === "p") blocks.push({ kind: "p", lines: [] });
      continue;
    }

    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      stack = [];
      blocks.push({ kind: "heading", level: heading[1].length, text: heading[2] });
      continue;
    }

    const bullet = line.match(/^[-*•]\s+(.*)$/);
    const numbered = line.match(/^\d+[.)]\s+(.*)$/);
    const listMatch = bullet ?? numbered;

    if (listMatch) {
      const ordered = !bullet;
      const item: ListItem = { text: listMatch[1], children: [] };

      // Close lists that are indented deeper than this item.
      while (stack.length > 0 && stack[stack.length - 1].indent > indent) {
        stack.pop();
      }

      const top = stack[stack.length - 1];

      if (top && top.indent === indent && top.list.ordered === ordered) {
        top.list.items.push(item);
        continue;
      }

      const list: ListBlock = { kind: "list", ordered, items: [item] };

      if (top && top.indent === indent) {
        // Same level but bullet/number style changed: start a sibling list.
        stack.pop();
      }

      const parent = stack[stack.length - 1];
      if (parent && parent.indent < indent) {
        parent.list.items[parent.list.items.length - 1].children.push(list);
      } else {
        stack = [];
        blocks.push(list);
      }

      stack.push({ indent, list });
      continue;
    }

    // An indented plain line under a list item continues that item.
    const top = stack[stack.length - 1];
    if (top && indent > 0) {
      const lastItem = top.list.items[top.list.items.length - 1];
      lastItem.text += ` ${line}`;
      continue;
    }

    stack = [];
    if (last?.kind === "p") last.lines.push(line);
    else blocks.push({ kind: "p", lines: [line] });
  }

  return blocks.filter((block) => block.kind !== "p" || block.lines.length > 0);
}

function renderInline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") && part.length > 4 ? (
      <strong key={i} className="font-semibold text-slate-900">
        {part.slice(2, -2)}
      </strong>
    ) : (
      part
    ),
  );
}

function renderList(list: ListBlock, key: number, depth = 0): ReactNode {
  const items = list.items.map((item, j) => (
    <li key={j}>
      {renderInline(item.text)}
      {item.children.map((child, k) => renderList(child, k, depth + 1))}
    </li>
  ));

  const spacing = depth === 0 ? "space-y-1.5 pl-6" : "mt-1.5 space-y-1 pl-6";

  return list.ordered ? (
    <ol key={key} className={`list-decimal ${spacing}`}>
      {items}
    </ol>
  ) : (
    <ul key={key} className={`${depth === 0 ? "list-disc" : "list-[circle]"} ${spacing}`}>
      {items}
    </ul>
  );
}

export default function SimpleMarkdown({ text }: { text: string }) {
  const blocks = parseBlocks(text);

  return (
    <div className="space-y-4 break-words">
      {blocks.map((block, i) => {
        switch (block.kind) {
          case "heading":
            return block.level <= 2 ? (
              <h3
                key={i}
                className="border-b border-slate-100 pb-1 pt-2 text-lg font-bold text-slate-900"
              >
                {renderInline(block.text)}
              </h3>
            ) : (
              <h4 key={i} className="pt-1 font-semibold text-slate-900">
                {renderInline(block.text)}
              </h4>
            );
          case "list":
            return renderList(block, i);
          case "p":
            return <p key={i}>{renderInline(block.lines.join(" "))}</p>;
        }
      })}
    </div>
  );
}
