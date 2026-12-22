import {
  toDesktopPlatform,
  type DesktopAppInfo,
} from '@shared/desktop-contract';

export interface AppMetadata {
  readonly name: string;
  readonly version: string;
  readonly platform: string;
}

export function createDesktopAppInfo(metadata: AppMetadata): DesktopAppInfo {
  return Object.freeze({
    name: metadata.name,
    version: metadata.version,
    platform: toDesktopPlatform(metadata.platform),
    shellStatus: 'ready' as const,
  });
}
