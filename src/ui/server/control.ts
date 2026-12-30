/**
 * Legacy control command adapter (spec-ui §2.2 / §5).
 * Shape validation is defined once in the shared V2-05 contract; this adapter
 * only preserves the legacy page server's `{ command } | { code }` return form.
 */
import {
  isPlainObject,
  parseHumanCommand,
  type HumanCommand,
} from "../../shared/app-contract.ts";

export { isPlainObject as plainObject };

/** 校验并规范化控制命令；不接受时返回 { code }，接受时返回 { command }。 */
export type ValidatedControl =
  | { code: string; command?: undefined }
  | { command: HumanCommand; code?: undefined };

export function validateControl(body: unknown): ValidatedControl {
  const parsed = parseHumanCommand(body);
  return parsed.ok ? { command: parsed.value } : { code: parsed.code };
}
