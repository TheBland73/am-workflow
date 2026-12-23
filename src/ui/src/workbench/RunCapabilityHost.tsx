import { useMemo } from "react";
import type { CapabilityId, ModuleManifest } from "../core/registry";
import { Button, EmptyState } from "../shared/ui";
import type { ThemePreference } from "../shared/ui";
import { useHostCapabilities } from "../shell/use-host-capabilities";
import { RunWorkbench } from "./RunWorkbench";

export interface RunCapabilityHostProps {
  readonly runId: string;
  readonly modules: readonly ModuleManifest[];
  readonly initialTheme?: ThemePreference;
  readonly navigateTo?: (path: string) => void;
}

/**
 * Production run-scoped host. Grants come from the live loopback capability
 * endpoint, never from a build-time list in the renderer.
 */
export function RunCapabilityHost({ runId, modules, initialTheme, navigateTo }: RunCapabilityHostProps) {
  const host = useHostCapabilities();
  const active = useMemo<readonly CapabilityId[]>(
    () => host.facts.filter((item) => item.active).map((item) => item.id),
    [host.facts],
  );

  if (host.status === "loading") {
    return <main className="se-shell-boot" role="status" aria-live="polite"><p>正在读取本机运行能力…</p></main>;
  }
  if (host.status === "error") {
    return (
      <main className="se-shell-boot">
        <EmptyState title="运行工作台暂时没有连上本机服务" description={`${host.error ?? "未能读取本机能力列表。"} 在能力状态明确前不开放运行入口。`}>
          <Button variant="primary" onClick={() => host.refresh(true)}>重新读取</Button>
        </EmptyState>
      </main>
    );
  }
  return (
    <RunWorkbench
      runId={runId}
      modules={modules}
      initialTheme={initialTheme}
      navigateTo={navigateTo}
      activeCapabilities={active}
      capabilityFacts={host.facts}
    />
  );
}
