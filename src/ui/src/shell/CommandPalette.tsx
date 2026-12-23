import { useEffect, useMemo, useRef, useState } from "react";
import type { CommandEntry } from "../core/registry";
import { Glyph } from "./icons";

interface CommandPaletteProps {
  readonly commands: readonly CommandEntry[];
  readonly onClose: () => void;
  readonly onExecute: (entry: CommandEntry) => void;
}

function matches(entry: CommandEntry, query: string): boolean {
  const tokens = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
  if (tokens.length === 0) return true;
  const haystack = [entry.title, entry.description ?? "", entry.id, entry.moduleId, ...entry.keywords].join(" ").toLocaleLowerCase();
  return tokens.every((token) => haystack.includes(token));
}

/** Modal command finder over the enabled command list supplied by the shell. */
export function CommandPalette({ commands, onClose, onExecute }: CommandPaletteProps) {
  const [query, setQuery] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  const dialogRef = useRef<HTMLElement>(null);
  const filtered = useMemo(() => commands.filter((entry) => matches(entry, query)), [commands, query]);

  useEffect(() => {
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    inputRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key === "Tab") {
        const dialog = dialogRef.current;
        if (dialog === null) return;
        const focusable = Array.from(dialog.querySelectorAll<HTMLElement>(
          'button:not([disabled]), input:not([disabled]), [href], [tabindex]:not([tabindex="-1"])',
        )).filter((element) => element.tabIndex >= 0 && !element.hasAttribute("hidden"));
        if (focusable.length === 0) {
          event.preventDefault();
          return;
        }
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        const active = document.activeElement;
        if (event.shiftKey && (active === first || active === dialog || !dialog.contains(active))) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && active === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      if (previous?.isConnected === true) previous.focus({ preventScroll: true });
    };
  }, [onClose]);

  return (
    <div className="se-command-layer" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <section ref={dialogRef} className="se-command" role="dialog" aria-modal="true" aria-labelledby="se-command-title">
        <header className="se-command__search">
          <span className="se-command__search-icon"><Glyph name="search" size={20} /></span>
          <label id="se-command-title" htmlFor="se-command-input" className="se-command__label">命令面板</label>
          <input
            ref={inputRef}
            id="se-command-input"
            type="search"
            role="combobox"
            aria-expanded="true"
            aria-controls="se-command-results"
            aria-autocomplete="list"
            aria-label="搜索命令"
            autoComplete="off"
            spellCheck={false}
            placeholder="搜索可用命令…"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
          <kbd className="se-command__esc">ESC</kbd>
        </header>
        <div className="se-command__meta">
          <span>{query.trim() ? `匹配 ${filtered.length} / ${commands.length}` : `${commands.length} 条可用命令`}</span>
          <span>仅显示当前能力上下文可用的命令</span>
        </div>
        <div id="se-command-results" className="se-command__results" role="listbox" aria-label="可用命令">
          {filtered.length === 0 ? (
            <div className="se-command__empty" role="status">
              <span className="se-command__empty-mark"><Glyph name="search" size={22} /></span>
              <strong>没有找到这条命令</strong>
              <span>换一个关键词，或清空搜索查看全部可用命令。</span>
            </div>
          ) : filtered.map((entry) => (
            <button
              key={entry.id}
              type="button"
              className="se-command__item"
              role="option"
              aria-selected="false"
              onClick={() => onExecute(entry)}
            >
              <span className="se-command__item-icon"><Glyph name="command" size={17} /></span>
              <span className="se-command__item-body">
                <span className="se-command__item-title">{entry.title}</span>
                {entry.description ? <span className="se-command__item-description">{entry.description}</span> : null}
                <span className="se-command__item-source">{entry.moduleId} · {entry.id}</span>
              </span>
              <span className="se-command__item-action">执行 <Glyph name="chevronRight" size={14} /></span>
            </button>
          ))}
        </div>
        <footer className="se-command__footer">
          <span><kbd>Ctrl</kbd><kbd>K</kbd> 打开</span>
          <span><kbd>Esc</kbd> 关闭</span>
          <span className="se-command__footer-brand">SE / COMMAND CENTER</span>
        </footer>
      </section>
    </div>
  );
}
