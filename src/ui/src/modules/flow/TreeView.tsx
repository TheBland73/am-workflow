import { useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent as ReactMouseEvent } from "react";
import type { FlowTreeItem } from "./model.ts";

export interface TreeViewProps {
  readonly tree: readonly FlowTreeItem[];
  readonly selectedCanonical: string | null;
  readonly onSelect: (id: string) => void;
}

interface FlatTreeItem {
  readonly item: FlowTreeItem;
  readonly level: number;
  readonly parentId: string | null;
  readonly expanded: boolean;
}

function flattenTree(tree: readonly FlowTreeItem[], collapsed: ReadonlySet<string>, level = 1, parentId: string | null = null, out: FlatTreeItem[] = []): FlatTreeItem[] {
  for (const item of tree) {
    const branch = item.children.length > 0;
    const expanded = branch && !collapsed.has(item.id);
    out.push({ item, level, parentId, expanded });
    if (expanded) flattenTree(item.children, collapsed, level + 1, item.id, out);
  }
  return out;
}

function selectedPath(tree: readonly FlowTreeItem[], selectedCanonical: string | null, trail: string[] = []): string[] | null {
  if (selectedCanonical === null) return null;
  for (const item of tree) {
    const next = [...trail, item.id];
    if (item.selectId === selectedCanonical) return next;
    const nested = selectedPath(item.children, selectedCanonical, next);
    if (nested !== null) return nested;
  }
  return null;
}

export function TreeView({ tree, selectedCanonical, onSelect }: TreeViewProps) {
  const containerRef = useRef<HTMLUListElement | null>(null);
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(() => new Set());
  const selectedIds = useMemo(() => selectedPath(tree, selectedCanonical), [tree, selectedCanonical]);
  const selectedItemId = selectedIds === null ? null : selectedIds[selectedIds.length - 1] ?? null;
  const selectedKey = selectedIds === null ? "" : selectedIds.join("\u0000");
  const [activeId, setActiveId] = useState<string | null>(selectedItemId);

  useEffect(() => {
    if (selectedIds === null) return;
    const ancestors = selectedIds.slice(0, -1);
    setCollapsed((previous) => {
      if (!ancestors.some((id) => previous.has(id))) return previous;
      const next = new Set(previous);
      for (const id of ancestors) next.delete(id);
      return next;
    });
    if (selectedItemId !== null) setActiveId(selectedItemId);
    const timer = globalThis.setTimeout(() => {
      const target = Array.from(containerRef.current?.querySelectorAll<HTMLElement>('[role="treeitem"]') ?? [])
        .find((element) => element.dataset.treeId === selectedItemId);
      if (target !== undefined && typeof target.scrollIntoView === "function") target.scrollIntoView({ block: "nearest" });
    }, 0);
    return () => globalThis.clearTimeout(timer);
    // selectedKey captures the full ancestor path without depending on a fresh array identity.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedKey]);

  const flat = useMemo(() => flattenTree(tree, collapsed), [tree, collapsed]);
  const visibleActiveId = activeId !== null && flat.some((entry) => entry.item.id === activeId)
    ? activeId
    : selectedItemId !== null && flat.some((entry) => entry.item.id === selectedItemId)
      ? selectedItemId
      : flat[0]?.item.id ?? null;

  const focusItem = (id: string): void => {
    setActiveId(id);
    const target = Array.from(containerRef.current?.querySelectorAll<HTMLElement>('[role="treeitem"]') ?? [])
      .find((element) => element.dataset.treeId === id);
    target?.focus();
  };

  const toggle = (id: string): void => {
    setCollapsed((previous) => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const onKeyDown = (event: ReactKeyboardEvent<HTMLUListElement>): void => {
    const target = (event.target as Element).closest<HTMLElement>('[role="treeitem"]');
    const focusedId = target?.dataset.treeId ?? visibleActiveId;
    if (focusedId === null) return;
    const index = flat.findIndex((entry) => entry.item.id === focusedId);
    const entry = flat[index];
    if (entry === undefined) return;
    const moveTo = (next: FlatTreeItem | undefined): void => {
      if (next === undefined) return;
      event.preventDefault();
      focusItem(next.item.id);
    };
    switch (event.key) {
      case "ArrowDown": moveTo(flat[index + 1]); return;
      case "ArrowUp": moveTo(flat[index - 1]); return;
      case "Home": moveTo(flat[0]); return;
      case "End": moveTo(flat[flat.length - 1]); return;
      case "ArrowRight":
        if (entry.item.children.length === 0) return;
        event.preventDefault();
        if (!entry.expanded) toggle(entry.item.id);
        else moveTo(flat[index + 1]);
        return;
      case "ArrowLeft":
        if (entry.item.children.length > 0 && entry.expanded) {
          event.preventDefault();
          toggle(entry.item.id);
          return;
        }
        if (entry.parentId !== null) moveTo(flat.find((candidate) => candidate.item.id === entry.parentId));
        return;
      case "Enter":
      case " ":
        event.preventDefault();
        if (entry.item.selectId !== undefined) {
          onSelect(entry.item.selectId);
          setActiveId(entry.item.id);
        } else if (entry.item.children.length > 0) {
          toggle(entry.item.id);
        }
        return;
      default:
        return;
    }
  };

  const onClick = (event: ReactMouseEvent<HTMLLIElement>, item: FlowTreeItem): void => {
    if ((event.target as Element).closest('[role="treeitem"]') !== event.currentTarget) return;
    setActiveId(item.id);
    if (item.selectId !== undefined) onSelect(item.selectId);
    else if (item.children.length > 0) toggle(item.id);
  };

  return (
    <ul
      ref={containerRef}
      className="flow-tree-root"
      role="tree"
      aria-label="运行流程结构化树"
      onKeyDown={onKeyDown}
    >
      {tree.map((item) => (
        <TreeBranch
          key={item.id}
          item={item}
          level={1}
          collapsed={collapsed}
          selectedCanonical={selectedCanonical}
          selectedItemId={selectedItemId}
          activeId={visibleActiveId}
          onSelect={onSelect}
          onClick={onClick}
        />
      ))}
    </ul>
  );
}

function TreeBranch({ item, level, collapsed, selectedCanonical, selectedItemId, activeId, onSelect, onClick }: {
  readonly item: FlowTreeItem;
  readonly level: number;
  readonly collapsed: ReadonlySet<string>;
  readonly selectedCanonical: string | null;
  readonly selectedItemId: string | null;
  readonly activeId: string | null;
  readonly onSelect: (id: string) => void;
  readonly onClick: (event: ReactMouseEvent<HTMLLIElement>, item: FlowTreeItem) => void;
}) {
  const branch = item.children.length > 0;
  const expanded = branch && !collapsed.has(item.id);
  const selectable = item.selectId !== undefined;
  const selected = selectable && item.selectId === selectedCanonical;
  const focusId = item.id === activeId ? item.id : selectedItemId === item.id ? item.id : null;
  return (
    <li
      role="treeitem"
      className={`flow-tree-item${branch ? " flow-tree-branch" : " flow-tree-leaf"}${selected ? " is-selected" : ""}`}
      data-tree-id={item.id}
      aria-level={level}
      aria-expanded={branch ? expanded : undefined}
      aria-selected={selectable ? selected : undefined}
      aria-current={selected ? "true" : undefined}
      tabIndex={focusId !== null ? 0 : -1}
      onClick={(event) => onClick(event, item)}
    >
      <span className="flow-tree-row">
        <span className="flow-tree-caret" aria-hidden="true">{branch ? (expanded ? "▾" : "▸") : "·"}</span>
        <span className="flow-tree-label">{item.label}</span>
        {item.detail !== undefined ? <small className="flow-tree-detail">{item.detail}</small> : null}
        {branch ? <small className="flow-tree-count">{item.children.length}</small> : null}
      </span>
      {expanded ? (
        <ul className="flow-tree-group" role="group">
          {item.children.map((child) => (
            <TreeBranch
              key={child.id}
              item={child}
              level={level + 1}
              collapsed={collapsed}
              selectedCanonical={selectedCanonical}
              selectedItemId={selectedItemId}
              activeId={activeId}
              onSelect={onSelect}
              onClick={onClick}
            />
          ))}
        </ul>
      ) : null}
    </li>
  );
}
