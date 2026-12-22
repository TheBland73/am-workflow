import { contextBridge, ipcRenderer } from 'electron';
import {
  DESKTOP_APP_INFO_CHANNEL,
  DESKTOP_BRIDGE_KEY,
  DESKTOP_PICK_FOLDER_CHANNEL,
  type DesktopAppInfo,
} from '@shared/desktop-contract';
import { createDesktopBridge } from './bridge';

const bridge = createDesktopBridge({
  invokeAppInfo: () =>
    ipcRenderer.invoke(DESKTOP_APP_INFO_CHANNEL) as Promise<DesktopAppInfo>,
  invokePickFolder: () => ipcRenderer.invoke(DESKTOP_PICK_FOLDER_CHANNEL),
});

contextBridge.exposeInMainWorld(DESKTOP_BRIDGE_KEY, bridge);
