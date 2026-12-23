import type {
  DesktopAppInfo,
  DesktopBridge,
  DesktopSaveDiagnosticsResult,
  TitleBarThemePayload,
} from '@shared/desktop-contract';
import type { DiagnosticsBundle } from '@shared/diagnostics-contract';

export interface DesktopBridgeTransport {
  invokeAppInfo(): Promise<DesktopAppInfo>;
  invokePickFolder(): Promise<unknown>;
  invokeSetTitleBarTheme?(payload: TitleBarThemePayload): Promise<void>;
  invokeSaveDiagnostics?(bundle: DiagnosticsBundle): Promise<unknown>;
}

export function createDesktopBridge(
  transport: DesktopBridgeTransport,
): DesktopBridge {
  const base = {
    async getAppInfo(): Promise<DesktopAppInfo> {
      const info = await transport.invokeAppInfo();
      return Object.freeze({
        name: info.name,
        version: info.version,
        platform: info.platform,
        shellStatus: info.shellStatus,
      });
    },
    async pickFolder(): Promise<string | null> {
      // No renderer-supplied arguments cross this boundary.
      const picked = await transport.invokePickFolder();
      return typeof picked === 'string' && picked.length > 0 ? picked : null;
    },
    async setTitleBarTheme(payload: TitleBarThemePayload): Promise<void> {
      await transport.invokeSetTitleBarTheme?.(payload);
    },
  };
  const save = transport.invokeSaveDiagnostics;
  if (save === undefined) {
    return Object.freeze(base) as DesktopBridge;
  }
  return Object.freeze({
    ...base,
    async saveDiagnosticBundle(bundle: DiagnosticsBundle): Promise<DesktopSaveDiagnosticsResult> {
      const raw: unknown = await save(bundle);
      if (typeof raw !== 'object' || raw === null) {
        return Object.freeze({ status: 'failed' as const, reason: '桌面端返回了无法识别的保存结果。' });
      }
      const record = raw as Record<string, unknown>;
      if (record.status === 'canceled') return Object.freeze({ status: 'canceled' as const });
      if (record.status === 'saved' && typeof record.path === 'string' && record.path.length > 0) {
        return Object.freeze({ status: 'saved' as const, path: record.path });
      }
      if (record.status === 'failed') {
        return Object.freeze({ status: 'failed' as const, reason: typeof record.reason === 'string' && record.reason.length > 0 ? record.reason : '诊断包保存失败。' });
      }
      return Object.freeze({ status: 'failed' as const, reason: '桌面端返回了无法识别的保存结果。' });
    },
  });
}
