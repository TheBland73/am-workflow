import type { CapabilityContext, CapabilityFact, CapabilityId } from "./types";

const MAX_ID = 160;
const MAX_REASON = 320;

function bounded(value: string, limit: number): string {
  // Control characters have no place in a single-line capability explanation.
  const clean = value.replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();
  return clean.length > limit ? `${clean.slice(0, limit - 1)}…` : clean;
}

/** Build a read-only capability view. Duplicate markers are collapsed. */
export function createCapabilityContext(
  active: Iterable<CapabilityId>,
  facts: readonly CapabilityFact[] = [],
): CapabilityContext {
  const markers = Object.freeze(Array.from(new Set(active)));
  const present = new Set(markers);
  const byId = new Map<CapabilityId, CapabilityFact>();
  for (const fact of facts) {
    if (typeof fact.id !== "string" || fact.id.trim() === "" || byId.has(fact.id)) continue;
    const id = bounded(fact.id, MAX_ID);
    const detail = typeof fact.detail === "string" && fact.detail.trim() !== "" ? bounded(fact.detail, MAX_REASON) : undefined;
    const label = typeof fact.label === "string" && fact.label.trim() !== "" ? bounded(fact.label, MAX_ID) : undefined;
    byId.set(fact.id, Object.freeze({
      id,
      active: fact.active === true,
      ...(label !== undefined ? { label } : {}),
      ...(detail !== undefined ? { detail } : {}),
    }));
  }
  const frozenFacts = Object.freeze(Array.from(byId.values()));
  return Object.freeze({
    active: markers,
    has(capability: CapabilityId): boolean {
      return present.has(capability);
    },
    describe(capability: CapabilityId): string {
      const fact = byId.get(capability);
      if (present.has(capability)) return fact?.detail ?? "当前宿主已授予此项能力。";
      if (fact !== undefined) {
        const subject = fact.label === undefined ? capability : `${fact.label}（${capability}）`;
        return fact.detail === undefined ? `${subject} 当前未开启。` : `${subject}：${fact.detail}`;
      }
      return `宿主未声明能力 ${capability}，不能把它当作已开启。`;
    },
    facts: frozenFacts,
  });
}

/** Resolve a human-readable reason, including for lightweight test contexts. */
export function capabilityReason(capabilities: CapabilityContext, capability: CapabilityId): string {
  const described = capabilities.describe?.(capability);
  if (described !== undefined && described.trim() !== "") return described;
  return `当前宿主没有授予能力 ${capability}，请检查宿主状态或完成所需检查后重试。`;
}
