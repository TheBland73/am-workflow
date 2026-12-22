import { contextBridge, ipcRenderer } from 'electron';
import {
  DESKTOP_APP_INFO_CHANNEL,
  DESKTOP_BRIDGE_KEY,
  DESKTOP_PICK_FOLDER_CHANNEL,
  DESKTOP_SAVE_DIAGNOSTICS_CHANNEL,
  type DesktopAppInfo,
  type DesktopSaveDiagnosticsResult,
} from '@shared/desktop-contract';
import type { DiagnosticsBundle } from '@shared/diagnostics-contract';
import { createDesktopBridge } from './bridge';

const bridge = createDesktopBridge({
  invokeAppInfo: () =>
    ipcRenderer.invoke(DESKTOP_APP_INFO_CHANNEL) as Promise<DesktopAppInfo>,
  invokePickFolder: () => ipcRenderer.invoke(DESKTOP_PICK_FOLDER_CHANNEL),
  invokeSaveDiagnostics: (bundle: DiagnosticsBundle) =>
    ipcRenderer.invoke(DESKTOP_SAVE_DIAGNOSTICS_CHANNEL, bundle) as Promise<DesktopSaveDiagnosticsResult>,
});

contextBridge.exposeInMainWorld(DESKTOP_BRIDGE_KEY, bridge);
