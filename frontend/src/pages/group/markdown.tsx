import { useMemo } from "react";
import type { ReactNode } from "react";

/* ---------- 极简 Markdown：标题 / 列表 / 代码块 / 引用 + 行内 code、粗体 ----------
 * 只服务方案与需求这两块长文，刻意不引第三方渲染器（少一个 sanitize 依赖）。 */

function inline(text: string, keyPrefix: string): ReactNode[] {
  const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g).filter((part) => part !== "");
  return parts.map((part, index) => {
    const key = `${keyPrefix}-${index}`;
    if (part.length > 1 && part.startsWith("`") && part.endsWith("`")) {
      return (
        <code key={key} className="gp-code-inline">
          {part.slice(1, -1)}
        </code>
      );
    }
    if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) {
      return <b key={key}>{part.slice(2, -2)}</b>;
    }
    return <span key={key}>{part}</span>;
  });
}

export function Markdown({ text }: { text: string }) {
  const blocks = useMemo(() => {
    const out: ReactNode[] = [];
    const lines = (text ?? "").replace(/\r\n/g, "\n").split("\n");
    let paragraph: string[] = [];
    let list: { ordered: boolean; items: string[] } | null = null;

    const flushParagraph = () => {
      if (!paragraph.length) return;
      const body = paragraph.join(" ");
      out.push(
        <p key={`p-${out.length}`} className="gp-p">
          {inline(body, `p${out.length}`)}
        </p>,
      );
      paragraph = [];
    };
    const flushList = () => {
      if (!list) return;
      const Tag = list.ordered ? "ol" : "ul";
      out.push(
        <Tag key={`l-${out.length}`} className={list.ordered ? "gp-ol" : "gp-ul"}>
          {list.items.map((item, index) => (
            <li key={index}>{inline(item, `li${out.length}-${index}`)}</li>
          ))}
        </Tag>,
      );
      list = null;
    };
    const flushAll = () => {
      flushParagraph();
      flushList();
    };

    for (let index = 0; index < lines.length; index += 1) {
      const line = lines[index];
      const trimmed = line.trim();

      if (trimmed.startsWith("```")) {
        flushAll();
        const body: string[] = [];
        index += 1;
        while (index < lines.length && !lines[index].trim().startsWith("```")) {
          body.push(lines[index]);
          index += 1;
        }
        out.push(
          <pre key={`pre-${out.length}`} className="gp-pre">
            {body.join("\n")}
          </pre>,
        );
        continue;
      }

      if (!trimmed) {
        flushAll();
        continue;
      }

      const heading = /^(#{1,4})\s+(.*)$/.exec(trimmed);
      if (heading) {
        flushAll();
        out.push(
          <div key={`h-${out.length}`} className="gp-h">
            {inline(heading[2], `h${out.length}`)}
          </div>,
        );
        continue;
      }

      if (trimmed.startsWith("> ")) {
        flushAll();
        out.push(
          <div key={`q-${out.length}`} className="gp-quote">
            {inline(trimmed.slice(2), `q${out.length}`)}
          </div>,
        );
        continue;
      }

      /* 需求规格里的表格是正文的一部分，摊成管道符就没法看了 */
      if (trimmed.startsWith("|") && trimmed.endsWith("|") && trimmed.split("|").length > 3) {
        flushAll();
        const rows: string[][] = [];
        let cursor = index;
        while (cursor < lines.length) {
          const raw = lines[cursor].trim();
          if (!raw.startsWith("|") || !raw.endsWith("|")) break;
          const cells = raw.slice(1, -1).split("|").map((cell) => cell.trim());
          if (!cells.every((cell) => /^:?-{2,}:?$/.test(cell))) rows.push(cells);
          cursor += 1;
        }
        index = cursor - 1;
        const head = rows[0] ?? [];
        const bodyRows = rows.slice(1);
        out.push(
          <table key={`t-${out.length}`} className="gp-table">
            {head.length ? (
              <thead>
                <tr>
                  {head.map((cell, cellIndex) => (
                    <th key={cellIndex}>{inline(cell, `th${out.length}-${cellIndex}`)}</th>
                  ))}
                </tr>
              </thead>
            ) : null}
            <tbody>
              {bodyRows.map((row, rowIndex) => (
                <tr key={rowIndex}>
                  {row.map((cell, cellIndex) => (
                    <td key={cellIndex}>{inline(cell, `td${out.length}-${rowIndex}-${cellIndex}`)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>,
        );
        continue;
      }

      const bullet = /^[-*+]\s+(.*)$/.exec(trimmed);
      if (bullet) {
        flushParagraph();
        if (!list || list.ordered) {
          flushList();
          list = { ordered: false, items: [] };
        }
        list.items.push(bullet[1]);
        continue;
      }

      const ordered = /^\d+[.)]\s+(.*)$/.exec(trimmed);
      if (ordered) {
        flushParagraph();
        if (!list || !list.ordered) {
          flushList();
          list = { ordered: true, items: [] };
        }
        list.items.push(ordered[1]);
        continue;
      }

      flushList();
      paragraph.push(trimmed);
    }

    flushAll();
    return out;
  }, [text]);

  return <div className="gp-md">{blocks}</div>;
}
