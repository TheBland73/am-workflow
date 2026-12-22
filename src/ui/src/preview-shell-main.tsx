import { StrictMode, useCallback, useEffect, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import { createCapabilityContext, validateRegistry } from "./core/registry";
import type { CapabilityId, ModuleRegistry, NavigationLocation } from "./core/registry";
import { AppShell } from "./shell";
import type { NavigationContext } from "./shell";
import { applyTheme } from "./shared/ui";
import type { ThemePreference } from "./shared/ui";
import { previewRegistry } from "./preview-shell/registry";
import { builtInModules } from "./modules";
import "./preview-shell.css";

const CAPABILITIES: readonly { id: CapabilityId; label: string }[] = [
  { id: "run:read", label: "运行" },
  { id: "library:read", label: "资源库" },
  { id: "settings:read", label: "设置" },
  { id: "beta:shell", label: "实验" },
];
const ALL_CAPABILITIES = CAPABILITIES.map((item) => item.id);
const THEMES: readonly { id: ThemePreference; label: string }[] = [
  { id: "light", label: "浅色" },
  { id: "system", label: "系统" },
  { id: "dark", label: "深色" },
];

function previewSettings(): { registry: ModuleRegistry; location: NavigationLocation } {
  const query = new URLSearchParams(window.location.search);
  if (query.get("suite") !== "builtin") {
    return { registry: previewRegistry, location: { moduleId: "run-center", viewId: "overview" } };
  }
  const result = validateRegistry({ modules: builtInModules, capabilities: ALL_CAPABILITIES });
  if (!result.ok) {
    throw new Error(result.errors.map((error) => `${error.path}: ${error.message}`).join("; "));
  }
  return {
    registry: result.registry,
    location: { moduleId: "sample-alpha", viewId: "sample-alpha.home" },
  };
}

const PREVIEW = previewSettings();

function initialTheme(): ThemePreference {
  const query = new URLSearchParams(window.location.search).get("theme");
  return query === "light" || query === "dark" || query === "system" ? query : "light";
}

function CapabilityControls({ active, onToggle }: { active: readonly CapabilityId[]; onToggle: (id: CapabilityId) => void }) {
  return (
    <div className="demo-cap-controls" role="group" aria-label="演示能力开关">
      <span className="demo-cap-controls__caption" aria-hidden="true">CAPS</span>
      {CAPABILITIES.map((capability) => {
        const on = active.includes(capability.id);
        return (
          <button key={capability.id} type="button" className="demo-cap-controls__item" aria-pressed={on} title={`${capability.id}：点击切换`} onClick={() => onToggle(capability.id)}>
            <span aria-hidden="true" />
            {capability.label}
          </button>
        );
      })}
    </div>
  );
}

function ThemeControls({ theme, onChange }: { theme: ThemePreference; onChange: (theme: ThemePreference) => void }) {
  return (
    <div className="demo-theme" role="group" aria-label="预览外观">
      {THEMES.map((option) => (
        <button key={option.id} type="button" aria-pressed={theme === option.id} onClick={() => onChange(option.id)}>{option.label}</button>
      ))}
    </div>
  );
}

function ShellPreview() {
  const [theme, setTheme] = useState<ThemePreference>(initialTheme);
  const [activeCapabilities, setActiveCapabilities] = useState<readonly CapabilityId[]>(ALL_CAPABILITIES);
  const [location, setLocation] = useState<NavigationLocation>(PREVIEW.location);

  useEffect(() => applyTheme(theme), [theme]);
  const navigate = useCallback((next: NavigationLocation) => setLocation(next), []);
  const navigation = useMemo<NavigationContext>(() => ({ location, navigate }), [location, navigate]);
  const capabilities = useMemo(() => createCapabilityContext(activeCapabilities), [activeCapabilities]);
  const toggleCapability = useCallback((id: CapabilityId) => {
    setActiveCapabilities((current) => current.includes(id) ? current.filter((item) => item !== id) : ALL_CAPABILITIES.filter((item) => item === id || current.includes(item)));
  }, []);

  return (
    <AppShell
      registry={PREVIEW.registry}
      navigation={navigation}
      capabilities={capabilities}
      appName="Software Engine"
      subtitle="WORKBENCH · UI SHELL"
      toolbar={{
        leading: <CapabilityControls active={activeCapabilities} onToggle={toggleCapability} />,
        trailing: <ThemeControls theme={theme} onChange={setTheme} />,
      }}
    />
  );
}

const root = document.getElementById("root");
if (!root) throw new Error("Preview root element was not found.");

createRoot(root).render(
  <StrictMode>
    <ShellPreview />
  </StrictMode>,
);
