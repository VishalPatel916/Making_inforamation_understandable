import type { ReactNode } from "react";

// Renders the small Markdown subset Gemini uses (headings, bullet and numbered
// lists, **bold**) so answers read as clear sections instead of raw symbols.

type Block =
  | { kind: "heading"; level: number; text: string }
  | { kind: "ul"; items: string[] }
  | { kind: "ol"; items: string[] }
  | { kind: "p"; lines: string[] };

function parseBlocks(markdown: string): Block[] {
  const blocks: Block[] = [];

  for (const rawLine of markdown.split("\n")) {
    const line = rawLine.trim();
    const last = blocks[blocks.length - 1];

    if (!line) {
      // A blank line ends a paragraph but lets lists continue.
      if (last?.kind === "p") blocks.push({ kind: "p", lines: [] });
      continue;
    }

    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      blocks.push({ kind: "heading", level: heading[1].length, text: heading[2] });
      continue;
    }

    const bullet = line.match(/^[-*•]\s+(.*)$/);
    if (bullet) {
      if (last?.kind === "ul") last.items.push(bullet[1]);
      else blocks.push({ kind: "ul", items: [bullet[1]] });
      continue;
    }

    const numbered = line.match(/^\d+[.)]\s+(.*)$/);
    if (numbered) {
      if (last?.kind === "ol") last.items.push(numbered[1]);
      else blocks.push({ kind: "ol", items: [numbered[1]] });
      continue;
    }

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
          case "ul":
            return (
              <ul key={i} className="list-disc space-y-1.5 pl-6">
                {block.items.map((item, j) => (
                  <li key={j}>{renderInline(item)}</li>
                ))}
              </ul>
            );
          case "ol":
            return (
              <ol key={i} className="list-decimal space-y-1.5 pl-6">
                {block.items.map((item, j) => (
                  <li key={j}>{renderInline(item)}</li>
                ))}
              </ol>
            );
          case "p":
            return <p key={i}>{renderInline(block.lines.join(" "))}</p>;
        }
      })}
    </div>
  );
}
