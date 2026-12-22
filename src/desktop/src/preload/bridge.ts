import type {
  DesktopAppInfo,
  DesktopBridge,
} from '@shared/desktop-contract';

export interface DesktopBridgeTransport {
  invokeAppInfo(): Promise<DesktopAppInfo>;
  invokePickFolder(): Promise<unknown>;
}

export function createDesktopBridge(
  transport: DesktopBridgeTransport,
): DesktopBridge {
  return Object.freeze({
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
  });
}
