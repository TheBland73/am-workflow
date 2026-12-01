/** 计划页的错误文案：把 ApiError / Error / 未知值统一成一句人话。 */

export function errorText(error: unknown): string {
  if (!error) return "";
  const text = error instanceof Error ? error.message : String(error);
  return text || "未知错误";
}
