import { contextBridge, ipcRenderer } from 'electron';
import {
  DESKTOP_APP_INFO_CHANNEL,
  DESKTOP_BRIDGE_KEY,
  type DesktopAppInfo,
} from '@shared/desktop-contract';
import { createDesktopBridge } from './bridge';

const bridge = createDesktopBridge({
  invokeAppInfo: () =>
    ipcRenderer.invoke(DESKTOP_APP_INFO_CHANNEL) as Promise<DesktopAppInfo>,
});

contextBridge.exposeInMainWorld(DESKTOP_BRIDGE_KEY, bridge);
