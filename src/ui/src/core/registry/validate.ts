import { NAVIGATION_GROUPS } from "./types";
import type {
  CapabilityId,
  ModuleManifest,
  ModuleRegistry,
  RegistryError,
  RegistryErrorCode,
  RegistryInput,
  RegistryValidationResult,
} from "./types";

const SCOPES = new Set(["app", "run"]);
const GROUPS = new Set<string>(NAVIGATION_GROUPS);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isText(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

/**
 * Validate a registry without invoking contributions or mutating the input.
 * Invalid input is reported as located, structured errors; it never throws.
 * A successful registry is deterministically ordered by module order, then id.
 */
export function validateRegistry(input: RegistryInput): RegistryValidationResult {
  const rawInput: unknown = input;
  if (!isRecord(rawInput)) {
    return fail([error("invalid-registry", "registry", "Registry input must be an object.")]);
  }

  const errors: RegistryError[] = [];
  const add = (code: RegistryErrorCode, path: string, message: string): void => {
    errors.push(error(code, path, message));
  };

  const declared = new Set<CapabilityId>();
  if (!Array.isArray(rawInput.capabilities)) {
    add("invalid-registry", "capabilities", "Capabilities must be a declared list of markers.");
  } else {
    rawInput.capabilities.forEach((marker, index) => {
      const path = `capabilities[${index}]`;
      if (!isText(marker)) {
        add("empty-id", path, "A capability marker must be a non-empty string.");
      } else if (declared.has(marker)) {
        add("duplicate-capability", path, `Capability "${marker}" is declared more than once.`);
      } else {
        declared.add(marker);
      }
    });
  }

  const rawModules: unknown[] = Array.isArray(rawInput.modules) ? rawInput.modules : [];
  if (!Array.isArray(rawInput.modules)) {
    add("invalid-registry", "modules", "Modules must be a list of manifests.");
  }

  const moduleIds = new Set<string>();
  const viewIds = new Set<string>();
  const commandIds = new Set<string>();
  const inspectorIds = new Set<string>();
  const accepted: ModuleManifest[] = [];

  rawModules.forEach((rawModule, moduleIndex) => {
    const base = `modules[${moduleIndex}]`;
    if (!isRecord(rawModule)) {
      add("invalid-contribution", base, "A module manifest must be an object.");
      return;
    }

    let valid = true;
    const id = rawModule.id;
    if (!isText(id)) {
      add("empty-id", `${base}.id`, "Module id must be a non-empty string.");
      valid = false;
    } else if (moduleIds.has(id)) {
      add("duplicate-module-id", `${base}.id`, `Module id "${id}" is declared more than once.`);
      valid = false;
    } else {
      moduleIds.add(id);
    }

    if (!isText(rawModule.title)) {
      add("empty-title", `${base}.title`, "Module title must be a non-empty string.");
      valid = false;
    }
    if (typeof rawModule.scope !== "string" || !SCOPES.has(rawModule.scope)) {
      add("invalid-scope", `${base}.scope`, 'Module scope must be "app" or "run".');
      valid = false;
    }
    if (typeof rawModule.order !== "number" || !Number.isFinite(rawModule.order)) {
      add("invalid-order", `${base}.order`, "Module order must be a finite number.");
      valid = false;
    }

    if (!Array.isArray(rawModule.requires)) {
      add("invalid-contribution", `${base}.requires`, "requires must be a list of capability markers.");
      valid = false;
    } else {
      rawModule.requires.forEach((marker, index) => {
        const path = `${base}.requires[${index}]`;
        if (!isText(marker)) {
          add("empty-id", path, "A required capability marker must be a non-empty string.");
          valid = false;
        } else if (!declared.has(marker)) {
          add("unknown-capability", path, `Capability "${marker}" is referenced but not declared.`);
          valid = false;
        }
      });
    }

    const ownViewIds = new Set<string>();
    if (!Array.isArray(rawModule.views)) {
      add("invalid-contribution", `${base}.views`, "views must be a list of contributions.");
      valid = false;
    } else {
      rawModule.views.forEach((rawView, index) => {
        const path = `${base}.views[${index}]`;
        if (!isRecord(rawView)) {
          add("invalid-contribution", path, "A view contribution must be an object.");
          valid = false;
          return;
        }
        if (!isText(rawView.id)) {
          add("empty-id", `${path}.id`, "View id must be a non-empty string.");
          valid = false;
        } else if (viewIds.has(rawView.id)) {
          add("duplicate-view-id", `${path}.id`, `View id "${rawView.id}" is declared more than once.`);
          valid = false;
        } else {
          viewIds.add(rawView.id);
          ownViewIds.add(rawView.id);
        }
        if (!isText(rawView.title)) {
          add("empty-title", `${path}.title`, "View title must be a non-empty string.");
          valid = false;
        }
        if (rawView.component == null) {
          add("invalid-contribution", `${path}.component`, "View component is required.");
          valid = false;
        }
      });
    }

    const validateNav = (rawNav: unknown, path: string): void => {
      if (!isRecord(rawNav)) {
        add("invalid-contribution", path, "A navigation contribution must be an object.");
        valid = false;
        return;
      }
      if (typeof rawNav.group !== "string" || !GROUPS.has(rawNav.group)) {
        add("invalid-navigation-group", `${path}.group`, "Navigation group must be run, library or settings.");
        valid = false;
      }
      if (!isText(rawNav.viewId)) {
        add("empty-id", `${path}.viewId`, "Navigation viewId must be a non-empty string.");
        valid = false;
      } else if (!ownViewIds.has(rawNav.viewId)) {
        add("unknown-view", `${path}.viewId`, `Navigation references unknown view "${rawNav.viewId}".`);
        valid = false;
      }
    };
    if (rawModule.nav !== undefined && rawModule.nav !== null) {
      validateNav(rawModule.nav, `${base}.nav`);
    }
    if (rawModule.navs !== undefined && rawModule.navs !== null) {
      if (!Array.isArray(rawModule.navs)) {
        add("invalid-contribution", `${base}.navs`, "navs must be a list of contributions.");
        valid = false;
      } else {
        rawModule.navs.forEach((nav, index) => validateNav(nav, `${base}.navs[${index}]`));
      }
    }

    const rawInspector = rawModule.inspector;
    if (rawInspector !== undefined && rawInspector !== null) {
      const path = `${base}.inspector`;
      if (!isRecord(rawInspector)) {
        add("invalid-contribution", path, "An inspector contribution must be an object.");
        valid = false;
      } else {
        if (!isText(rawInspector.id)) {
          add("empty-id", `${path}.id`, "Inspector id must be a non-empty string.");
          valid = false;
        } else if (inspectorIds.has(rawInspector.id)) {
          add("duplicate-inspector-id", `${path}.id`, `Inspector id "${rawInspector.id}" is declared more than once.`);
          valid = false;
        } else {
          inspectorIds.add(rawInspector.id);
        }
        if (!isText(rawInspector.title)) {
          add("empty-title", `${path}.title`, "Inspector title must be a non-empty string.");
          valid = false;
        }
        if (rawInspector.component == null) {
          add("invalid-contribution", `${path}.component`, "Inspector component is required.");
          valid = false;
        }
      }
    }

    if (rawModule.commands !== undefined) {
      if (!Array.isArray(rawModule.commands)) {
        add("invalid-contribution", `${base}.commands`, "commands must be a list of contributions.");
        valid = false;
      } else {
        rawModule.commands.forEach((rawCommand, index) => {
          const path = `${base}.commands[${index}]`;
          if (!isRecord(rawCommand)) {
            add("invalid-contribution", path, "A command contribution must be an object.");
            valid = false;
            return;
          }
          if (!isText(rawCommand.id)) {
            add("empty-id", `${path}.id`, "Command id must be a non-empty string.");
            valid = false;
          } else if (commandIds.has(rawCommand.id)) {
            add("duplicate-command-id", `${path}.id`, `Command id "${rawCommand.id}" is declared more than once.`);
            valid = false;
          } else {
            commandIds.add(rawCommand.id);
          }
          if (!isText(rawCommand.title)) {
            add("empty-title", `${path}.title`, "Command title must be a non-empty string.");
            valid = false;
          }
          if (typeof rawCommand.run !== "function") {
            add("invalid-contribution", `${path}.run`, "A command must provide a run function.");
            valid = false;
          }
        });
      }
    }

    if (valid) accepted.push(rawModule as unknown as ModuleManifest);
  });

  if (errors.length > 0) return fail(errors);

  const modules = Object.freeze(
    [...accepted].sort((left, right) => left.order - right.order || left.id.localeCompare(right.id)),
  );
  const capabilities = Object.freeze([...declared].sort((left, right) => left.localeCompare(right)));
  const registry: ModuleRegistry = Object.freeze({ modules, capabilities });
  return Object.freeze({ ok: true as const, registry });
}

function error(code: RegistryErrorCode, path: string, message: string): RegistryError {
  return Object.freeze({ code, path, message });
}

function fail(errors: readonly RegistryError[]): RegistryValidationResult {
  return Object.freeze({ ok: false as const, errors: Object.freeze([...errors]) });
}
