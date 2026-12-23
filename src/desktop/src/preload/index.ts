import { contextBridge, ipcRenderer } from 'electron';
import {
  DESKTOP_APP_INFO_CHANNEL,
  DESKTOP_BRIDGE_KEY,
  DESKTOP_PICK_FOLDER_CHANNEL,
  DESKTOP_SAVE_DIAGNOSTICS_CHANNEL,
  DESKTOP_TITLEBAR_THEME_CHANNEL,
  type DesktopAppInfo,
  type DesktopSaveDiagnosticsResult,
  type TitleBarThemePayload,
} from '@shared/desktop-contract';
import type { DiagnosticsBundle } from '@shared/diagnostics-contract';
import { createDesktopBridge } from './bridge';

const bridge = createDesktopBridge({
  invokeAppInfo: () =>
    ipcRenderer.invoke(DESKTOP_APP_INFO_CHANNEL) as Promise<DesktopAppInfo>,
  invokePickFolder: () => ipcRenderer.invoke(DESKTOP_PICK_FOLDER_CHANNEL),
  invokeSetTitleBarTheme: (payload: TitleBarThemePayload) =>
    ipcRenderer.invoke(DESKTOP_TITLEBAR_THEME_CHANNEL, payload) as Promise<void>,
  invokeSaveDiagnostics: (bundle: DiagnosticsBundle) =>
    ipcRenderer.invoke(DESKTOP_SAVE_DIAGNOSTICS_CHANNEL, bundle) as Promise<DesktopSaveDiagnosticsResult>,
});

contextBridge.exposeInMainWorld(DESKTOP_BRIDGE_KEY, bridge);
