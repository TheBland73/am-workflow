import { useEffect, useRef, useState } from "react";

/** 一条可重放的图改动：label 只用于提示，run 负责把快照写回后端。 */
export type UndoEntry = { label: string; run: () => Promise<void> };

export interface UseUndoOptions {
  /** 只读模式（计划已归档/锁定）：撤销整体失效，与按钮 disabled 对齐。 */
  disabled?: boolean;
  /** run 成功且已弹栈之后调用：提示、失效缓存、刷新都归父层（hook 不碰 api）。 */
  onApplied?: (entry: UndoEntry) => void;
  /** 栈空时按 Ctrl/⌘+Z 的提示。 */
  onEmpty?: () => void;
  /** run 抛错时的提示。 */
  onError?: (error: Error) => void;
}

export interface UndoApi {
  /** 栈里还有几条，给按钮上的「撤销 N」用。 */
  undoCount: number;
  /** 入栈一条；超过上限自动滚掉最旧的。 */
  record: (entry: UndoEntry) => void;
  /** 重放栈顶并弹栈；重入或只读时直接返回。 */
  undoLast: () => Promise<void>;
}

/**
 * 图改动的撤销栈。
 *
 * 只回滚「边 / 节点属性 / 依赖」这三类可重放操作，栈上限 20 条。
 * 删节点不进栈：uid 由后端重建，撤销会得到一个同名不同 id 的新节点，
 * 看着像撤销实际把引用全断了，不如不做（画布和面板都写明了这一点）。
 */
export function useUndo({
  disabled = false,
  onApplied,
  onEmpty,
  onError,
}: UseUndoOptions = {}): UndoApi {
  const undoStack = useRef<UndoEntry[]>([]);
  const [undoCount, setUndoCount] = useState(0);
  const undoing = useRef(false);
  const undoRef = useRef<() => void>(() => {});

  function record(entry: UndoEntry) {
    /* 栈上限 20：保留最近 19 条 + 新入栈的这一条 */
    undoStack.current = [...undoStack.current.slice(-19), entry];
    setUndoCount(undoStack.current.length);
  }

  async function undoLast() {
    if (undoing.current || disabled) return;
    const entry = undoStack.current[undoStack.current.length - 1];
    if (!entry) {
      onEmpty?.();
      return;
    }
    undoing.current = true;
    try {
      await entry.run();
      undoStack.current = undoStack.current.slice(0, -1);
      setUndoCount(undoStack.current.length);
      onApplied?.(entry);
    } catch (error) {
      onError?.(error as Error);
    } finally {
      undoing.current = false;
    }
  }
  /* 渲染期就把最新闭包挂到 ref 上：键盘监听只依赖 []，靠 ref 拿到当次 render 的 undoLast */
  undoRef.current = () => {
    void undoLast();
  };

  /* Ctrl/⌘+Z 撤销最近一次图改动：输入框里不拦（那是文本撤销） */
  useEffect(() => {
    function onUndoKey(event: KeyboardEvent) {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "z") return;
      const target = event.target as HTMLElement | null;
      const tag = target?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target?.isContentEditable) return;
      event.preventDefault();
      undoRef.current();
    }
    window.addEventListener("keydown", onUndoKey);
    return () => window.removeEventListener("keydown", onUndoKey);
  }, []);

  return { undoCount, record, undoLast };
}
