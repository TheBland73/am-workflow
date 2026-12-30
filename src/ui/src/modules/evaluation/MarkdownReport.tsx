/** Safe, read-only Markdown blocks. Raw HTML stays visible text; nothing is injected or executed. */
import type { ReactNode } from "react";

type Block =
  | { readonly kind: "heading"; readonly level: number; readonly text: string }
  | { readonly kind: "paragraph"; readonly text: string }
  | { readonly kind: "list"; readonly ordered: boolean; readonly items: readonly string[] }
  | { readonly kind: "quote"; readonly lines: readonly string[] }
  | { readonly kind: "code"; readonly language: string; readonly lines: readonly string[] }
  | { readonly kind: "table"; readonly header: readonly string[]; readonly rows: readonly (readonly string[])[] }
  | { readonly kind: "rule" };

const HEADING = /^(#{1,4})\s+(.+?)\s*$/;
const UNORDERED = /^\s*[-*]\s+(.+)$/;
const ORDERED = /^\s*\d+[.)]\s+(.+)$/;
const TABLE_SEPARATOR = /^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$/;

function splitRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split(/(?<!\\)\|/).map((cell) => cell.trim().replace(/\\\|/g, "|"));
}

function isTableStart(lines: readonly string[], index: number): boolean {
  return lines[index]?.includes("|") === true && index + 1 < lines.length && TABLE_SEPARATOR.test(lines[index + 1] ?? "");
}

function isBlockStart(lines: readonly string[], index: number): boolean {
  const line = lines[index] ?? "";
  return line.trim() === "" || line.trimStart().startsWith("```") || HEADING.test(line) || UNORDERED.test(line)
    || ORDERED.test(line) || line.trimStart().startsWith(">") || isTableStart(lines, index);
}

export function markdownBlocks(source: string): Block[] {
  const lines = source.replace(/\r\n/g, "\n").replace(/\r/g, "\n").split("\n");
  const blocks: Block[] = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index] ?? "";
    if (line.trim() === "") { index += 1; continue; }
    const fence = /^\s*```(.*)$/.exec(line);
    if (fence) {
      const language = fence[1]!.trim();
      const codeLines: string[] = [];
      index += 1;
      while (index < lines.length && !/^\s*```\s*$/.test(lines[index] ?? "")) {
        codeLines.push(lines[index] ?? "");
        index += 1;
      }
      if (index < lines.length) index += 1;
      blocks.push({ kind: "code", language, lines: codeLines });
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading) {
      blocks.push({ kind: "heading", level: heading[1]!.length, text: heading[2]! });
      index += 1;
      continue;
    }
    if (/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
      blocks.push({ kind: "rule" });
      index += 1;
      continue;
    }
    if (isTableStart(lines, index)) {
      const header = splitRow(line);
      index += 2;
      const rows: string[][] = [];
      while (index < lines.length && (lines[index] ?? "").includes("|") && (lines[index] ?? "").trim() !== "") {
        rows.push(splitRow(lines[index] ?? ""));
        index += 1;
      }
      blocks.push({ kind: "table", header, rows });
      continue;
    }
    if (UNORDERED.test(line) || ORDERED.test(line)) {
      const ordered = ORDERED.test(line);
      const pattern = ordered ? ORDERED : UNORDERED;
      const items: string[] = [];
      while (index < lines.length) {
        const match = pattern.exec(lines[index] ?? "");
        if (!match) break;
        items.push(match[1]!);
        index += 1;
      }
      blocks.push({ kind: "list", ordered, items });
      continue;
    }
    if (line.trimStart().startsWith(">")) {
      const quoteLines: string[] = [];
      while (index < lines.length && (lines[index] ?? "").trimStart().startsWith(">")) {
        quoteLines.push((lines[index] ?? "").replace(/^\s*>\s?/, ""));
        index += 1;
      }
      blocks.push({ kind: "quote", lines: quoteLines });
      continue;
    }
    const paragraphLines: string[] = [line.trim()];
    index += 1;
    while (index < lines.length && !isBlockStart(lines, index)) {
      paragraphLines.push((lines[index] ?? "").trim());
      index += 1;
    }
    blocks.push({ kind: "paragraph", text: paragraphLines.join(" ") });
  }
  return blocks;
}

function inline(source: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern = /\*\*([^*]+)\*\*|`([^`]+)`/g;
  let cursor = 0;
  let key = 0;
  for (const match of source.matchAll(pattern)) {
    const start = match.index ?? 0;
    if (start > cursor) nodes.push(source.slice(cursor, start));
    if (match[1] !== undefined) nodes.push(<strong key={`i-${key++}`}>{match[1]}</strong>);
    else nodes.push(<code key={`i-${key++}`}>{match[2]}</code>);
    cursor = start + match[0].length;
  }
  if (cursor < source.length) nodes.push(source.slice(cursor));
  return nodes;
}

export function MarkdownReport({ text }: { readonly text: string }) {
  const blocks = markdownBlocks(text);
  return (
    <div className="ev-md">
      {blocks.map((block, index) => {
        if (block.kind === "heading") {
          const Tag = `h${Math.min(6, block.level + 1)}` as "h2" | "h3" | "h4" | "h5";
          return <Tag key={`b-${index}`}>{inline(block.text)}</Tag>;
        }
        if (block.kind === "paragraph") return <p key={`b-${index}`}>{inline(block.text)}</p>;
        if (block.kind === "rule") return <hr key={`b-${index}`} />;
        if (block.kind === "code") return (
          <pre key={`b-${index}`} data-language={block.language || undefined}><code>{block.lines.join("\n")}</code></pre>
        );
        if (block.kind === "quote") return (
          <blockquote key={`b-${index}`}>{block.lines.map((line, lineIndex) => <p key={lineIndex}>{inline(line)}</p>)}</blockquote>
        );
        if (block.kind === "list") {
          const List = block.ordered ? "ol" : "ul";
          return <List key={`b-${index}`}>{block.items.map((item, itemIndex) => <li key={itemIndex}>{inline(item)}</li>)}</List>;
        }
        return (
          <div className="ev-md__table-wrap" key={`b-${index}`}>
            <table>
              <thead><tr>{block.header.map((cell, cellIndex) => <th scope="col" key={cellIndex}>{inline(cell)}</th>)}</tr></thead>
              <tbody>{block.rows.map((row, rowIndex) => (
                <tr key={rowIndex}>{row.map((cell, cellIndex) => <td key={cellIndex}>{inline(cell)}</td>)}</tr>
              ))}</tbody>
            </table>
          </div>
        );
      })}
    </div>
  );
}
