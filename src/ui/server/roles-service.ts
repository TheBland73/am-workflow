import * as fsp from "node:fs/promises";
import { isAbsolute, join, relative, resolve } from "node:path";
import {
  ROLE_DEFINITIONS,
  ROLE_FILES,
  type RoleCode,
  type RoleEntry,
  type RoleFileContent,
  type RolesCatalog,
} from "../shared/roles-contract.ts";

function inside(root: string, target: string): boolean {
  const rel = relative(root, target);
  return rel !== "" && !rel.startsWith("..") && !isAbsolute(rel);
}

async function plainDirectory(path: string): Promise<void> {
  const stat = await fsp.lstat(path);
  if (!stat.isDirectory() || stat.isSymbolicLink()) throw new Error("role directory must be a plain directory");
}

async function plainFile(path: string): Promise<void> {
  const stat = await fsp.lstat(path);
  if (!stat.isFile() || stat.isSymbolicLink()) throw new Error("role config must be a plain file");
}

/** Read the eight fixed role definitions without interpreting their config files. */
export async function readRolesCatalog(projectRoot: string): Promise<RolesCatalog> {
  const rolesRoot = resolve(projectRoot, "roles");
  await plainDirectory(rolesRoot);
  const realRoot = await fsp.realpath(rolesRoot);
  const roles: RoleEntry[] = [];
  for (const definition of ROLE_DEFINITIONS) {
    const roleDir = join(rolesRoot, definition.code);
    await plainDirectory(roleDir);
    const realRoleDir = await fsp.realpath(roleDir);
    if (!inside(realRoot, realRoleDir)) throw new Error("role directory escapes the roles root");
    const files: RoleFileContent[] = [];
    for (const name of ROLE_FILES) {
      const filePath = join(roleDir, name);
      await plainFile(filePath);
      const realFile = await fsp.realpath(filePath);
      if (!inside(realRoot, realFile)) throw new Error("role file escapes the roles root");
      files.push({ name, content: await fsp.readFile(realFile, "utf8") });
    }
    roles.push({ code: definition.code as RoleCode, name: definition.name, files });
  }
  return { roles };
}
