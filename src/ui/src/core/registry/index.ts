/** Public contract for UI modules. Consumers import only from this directory entry. */
export { createCapabilityContext, capabilityReason } from "./capabilities";
export { validateRegistry } from "./validate";
export { isModuleEnabled, listCommands, listNavigation, missingCapabilities, resolveView } from "./selectors";
export { NAVIGATION_GROUPS } from "./types";
export type {
  CapabilityContext,
  CapabilityFact,
  CapabilityId,
  CommandContribution,
  CommandEntry,
  InspectorContribution,
  ModuleContext,
  ModuleManifest,
  ModuleRegistry,
  ModuleScope,
  ModuleSurfaceProps,
  NavigationContribution,
  NavigationEntry,
  NavigationGroup,
  NavigationLocation,
  NotificationInput,
  NotificationTone,
  RegistryError,
  RegistryErrorCode,
  RegistryInput,
  RegistryValidationResult,
  ShellNotification,
  ViewContribution,
  ViewResolution,
} from "./types";
