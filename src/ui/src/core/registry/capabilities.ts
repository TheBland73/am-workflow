import type { CapabilityContext, CapabilityId } from "./types";

/** Build a read-only capability view. Duplicate markers are collapsed. */
export function createCapabilityContext(active: Iterable<CapabilityId>): CapabilityContext {
  const markers = Object.freeze(Array.from(new Set(active)));
  const present = new Set(markers);
  return Object.freeze({
    active: markers,
    has(capability: CapabilityId): boolean {
      return present.has(capability);
    },
  });
}
