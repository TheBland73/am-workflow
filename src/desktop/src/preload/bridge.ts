import type {
  DesktopAppInfo,
  DesktopBridge,
} from '@shared/desktop-contract';

export interface DesktopBridgeTransport {
  invokeAppInfo(): Promise<DesktopAppInfo>;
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
  });
}
