import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { RunDataError, RunDataPort, RunDataResult, RunEventPage, RunSnapshot } from "../../core/run/index.ts";
import {
  confirmedFromPages,
  parsePageLines,
  timelineItemsFromSnapshot,
  type TimelineItem,
} from "./model.ts";

interface PageState {
  readonly initialized: boolean;
  readonly loading: boolean;
  readonly loadingOlder: boolean;
  readonly items: readonly TimelineItem[];
  readonly nextBefore: number | null;
  readonly error: string | null;
  readonly olderError: string | null;
  readonly olderNotice: string | null;
  readonly epoch: number;
  readonly ledgerResetCount: number | null;
}

const EMPTY_PAGE_STATE: PageState = {
  initialized: false,
  loading: false,
  loadingOlder: false,
  items: [],
  nextBefore: null,
  error: null,
  olderError: null,
  olderNotice: null,
  epoch: 0,
  ledgerResetCount: null,
};

export function describeReadError(error: RunDataError): string {
  switch (error.kind) {
    case "missing": return "证据尚不存在或文件缺失";
    case "forbidden": return "当前只读端口不允许读取该证据";
    case "timeout": return "读取超时，请稍后重试";
    case "aborted": return "读取已取消";
    case "network": return "无法连接本地应用服务，请稍后重试";
    case "invalid-response": return "服务返回的数据不符合约定";
    case "malformed": return "证据内容损坏或格式无法解析";
    default: return error.message;
  }
}

function mergeItems(previous: readonly TimelineItem[], incoming: readonly TimelineItem[]): TimelineItem[] {
  const bySeq = new Map<number, TimelineItem>();
  for (const item of [...previous, ...incoming]) bySeq.set(item.seq, item);
  return [...bySeq.values()].sort((left, right) => left.seq - right.seq);
}

function sameItems(left: readonly TimelineItem[], right: readonly TimelineItem[]): boolean {
  return left.length === right.length && left.every((item, index) => item.seq === right[index]?.seq && item.rawLine === right[index]?.rawLine);
}

/**
 * Owns the event timeline's byte cursor and bounded reads. RunStore remains the
 * sole confirmation authority: raw page rows are joined to its confirmed sets
 * and never displayed ahead of state.
 */
export function useEventPages(
  port: RunDataPort,
  runId: string,
  snapshot: RunSnapshot,
  enabled = true,
): PageState & {
  readonly paged: boolean;
  readonly reload: () => void;
  readonly loadOlder: () => void;
} {
  const [state, setState] = useState<PageState>(EMPTY_PAGE_STATE);
  const internal = useRef<PageState>(EMPTY_PAGE_STATE);
  const mounted = useRef(true);
  const latestSequence = useRef(0);
  const olderSequence = useRef(0);
  const latestController = useRef<AbortController | null>(null);
  const olderController = useRef<AbortController | null>(null);
  const paged = typeof port.readEventPage === "function";
  const confirmed = snapshot.events.confirmed;
  const ledgerResetCount = snapshot.events.resetCount;
  const confirmedUnknown = useMemo(() => snapshot.events.unknownConfirmed ?? [], [snapshot.events.unknownConfirmed]);
  const confirmedRef = useRef(confirmed);
  const confirmedUnknownRef = useRef(confirmedUnknown);
  confirmedRef.current = confirmed;
  confirmedUnknownRef.current = confirmedUnknown;
  const signature = [
    snapshot.generation,
    snapshot.events.status,
    snapshot.events.resetCount,
    snapshot.events.lastCursor?.offset ?? "",
    confirmed.length,
    confirmed.at(-1)?.seq ?? "",
    confirmedUnknown.length,
    confirmedUnknown.at(-1)?.seq ?? "",
  ].join("|");

  const publish = useCallback((change: (previous: PageState) => PageState): void => {
    const next = change(internal.current);
    if (next === internal.current) return;
    internal.current = next;
    if (mounted.current) setState(next);
  }, []);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      latestController.current?.abort();
      olderController.current?.abort();
    };
  }, []);

  const reload = useCallback((): void => {
    const read = port.readEventPage;
    if (!enabled || !read) return;
    const request = ++latestSequence.current;
    olderController.current?.abort();
    olderSequence.current++;
    latestController.current?.abort();
    const controller = new AbortController();
    latestController.current = controller;
    publish((previous) => ({
      ...previous,
      loading: true,
      loadingOlder: false,
      error: null,
      olderError: null,
      olderNotice: null,
      ledgerResetCount,
    }));
    const fail = (message: string): void => {
      if (!mounted.current || request !== latestSequence.current) return;
      publish((previous) => ({ ...previous, loading: false, error: message }));
    };
    let pending: Promise<RunDataResult<RunEventPage>>;
    try {
      pending = read.call(port, runId, { signal: controller.signal });
    } catch (failure) {
      fail(failure instanceof Error ? failure.message : String(failure));
      return;
    }
    void pending.then((result) => {
      if (!mounted.current || request !== latestSequence.current) return;
      if (!result.ok) {
        if (result.error.kind !== "aborted") fail(describeReadError(result.error));
        return;
      }
      try {
        const page = result.data;
        const parsed = confirmedFromPages(parsePageLines(page.text), confirmedRef.current, confirmedUnknownRef.current);
        publish((previous) => {
          // Merge a routine latest poll into history; a whole-file page or a
          // ledger reset replaces pages that may describe the previous file.
          const resetSincePrevious = previous.ledgerResetCount !== null && previous.ledgerResetCount !== ledgerResetCount;
          const replace = !previous.initialized || page.startOffset === 0 || resetSincePrevious;
          const items = replace ? parsed : mergeItems(previous.items, parsed);
          const changed = !sameItems(previous.items, items);
          const nextBefore = replace ? page.nextBefore : previous.nextBefore;
          return {
            ...previous,
            initialized: true,
            loading: false,
            error: null,
            items,
            nextBefore,
            epoch: replace && changed && previous.initialized ? previous.epoch + 1 : previous.epoch,
            ledgerResetCount,
          };
        });
      } catch (failure) {
        fail(failure instanceof Error ? failure.message : String(failure));
      }
    }, (failure: unknown) => {
      if (!controller.signal.aborted) fail(failure instanceof Error ? failure.message : String(failure));
    });
  }, [enabled, ledgerResetCount, port, publish, runId]);

  useEffect(() => {
    if (!enabled) {
      latestController.current?.abort();
      olderController.current?.abort();
      latestSequence.current++;
      olderSequence.current++;
      publish((previous) => previous.loading || previous.loadingOlder
        ? { ...previous, loading: false, loadingOlder: false }
        : previous);
      return;
    }
    if (!paged) {
      const items = timelineItemsFromSnapshot(confirmedRef.current, confirmedUnknownRef.current);
      publish((previous) => previous.initialized && sameItems(previous.items, items)
        ? previous
        : { ...previous, initialized: true, loading: false, items, nextBefore: null, error: null });
      return;
    }
    reload();
  }, [enabled, paged, publish, reload, signature]);

  const loadOlder = useCallback((): void => {
    const read = port.readEventPage;
    const cursor = internal.current.nextBefore;
    if (!enabled || !read || !internal.current.initialized || internal.current.loading || internal.current.loadingOlder || cursor === null) return;
    const request = ++olderSequence.current;
    olderController.current?.abort();
    const controller = new AbortController();
    olderController.current = controller;
    publish((previous) => ({ ...previous, loadingOlder: true, olderError: null, olderNotice: null }));
    const fail = (message: string): void => {
      if (!mounted.current || request !== olderSequence.current) return;
      publish((previous) => ({ ...previous, loadingOlder: false, olderError: message }));
    };
    let pending: Promise<RunDataResult<RunEventPage>>;
    try {
      pending = read.call(port, runId, { before: cursor, signal: controller.signal });
    } catch (failure) {
      fail(failure instanceof Error ? failure.message : String(failure));
      return;
    }
    void pending.then((result) => {
      if (!mounted.current || request !== olderSequence.current) return;
      if (!result.ok) {
        if (result.error.kind !== "aborted") fail(describeReadError(result.error));
        return;
      }
      try {
        const page = result.data;
        const parsed = confirmedFromPages(parsePageLines(page.text), confirmedRef.current, confirmedUnknownRef.current);
        publish((previous) => {
          if (page.reset) {
            return {
              ...previous,
              items: parsed,
              nextBefore: page.nextBefore,
              loadingOlder: false,
              olderError: null,
              olderNotice: "事件历史已更新，已切换至最新可用一页。",
              epoch: previous.epoch + 1,
            };
          }
          return {
            ...previous,
            items: mergeItems(previous.items, parsed),
            nextBefore: page.nextBefore,
            loadingOlder: false,
            olderError: null,
            olderNotice: null,
          };
        });
      } catch (failure) {
        fail(failure instanceof Error ? failure.message : String(failure));
      }
    }, (failure: unknown) => {
      if (!controller.signal.aborted) fail(failure instanceof Error ? failure.message : String(failure));
    });
  }, [enabled, port, publish, runId]);

  return { ...state, paged, reload, loadOlder };
}
