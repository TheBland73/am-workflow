import { useRef, useSyncExternalStore } from "react";
import type { RunStore, RunSnapshot, SnapshotSelector } from "./store.ts";

interface SelectionCache<T> {
  store?: RunStore;
  snapshot?: RunSnapshot;
  selector?: SnapshotSelector<T>;
  value?: T;
  hasValue: boolean;
}

/**
 * React 18 external-store binding. The selected value keeps a stable identity
 * across unrelated snapshot changes when the selector is equal / isEqual says
 * so, which prevents useSyncExternalStore render loops for derived objects.
 */
export function useRunStore<T = RunSnapshot>(
  store: RunStore,
  selector?: SnapshotSelector<T>,
  isEqual?: (previous: T, next: T) => boolean,
): T {
  const identity = (snapshot: RunSnapshot): T => snapshot as unknown as T;
  const choose = selector ?? identity;
  const cache = useRef<SelectionCache<T>>({ hasValue: false });
  if (cache.current.store !== store) cache.current = { store, hasValue: false };
  const read = (): T => {
    const entry = cache.current;
    const snapshot = store.getSnapshot();
    if (entry.hasValue && entry.snapshot === snapshot && entry.selector === choose) return entry.value as T;
    const next = choose(snapshot);
    if (entry.hasValue && entry.selector === choose && (isEqual === undefined ? Object.is(entry.value, next) : isEqual(entry.value as T, next))) {
      entry.snapshot = snapshot;
      return entry.value as T;
    }
    entry.snapshot = snapshot;
    entry.selector = choose;
    entry.value = next;
    entry.hasValue = true;
    return next;
  };
  return useSyncExternalStore(store.subscribe, read, read);
}
