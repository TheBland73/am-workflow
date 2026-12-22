import { EventEmitter } from 'node:events';
import type { Session, WebContents } from 'electron';
import { describe, expect, it, vi } from 'vitest';
import { createNavigationPolicy } from '../src/main/navigation-policy';
import { installWindowSecurity } from '../src/main/window-security';

type RequestHandler = (
  contents: unknown,
  permission: string,
  callback: (granted: boolean) => void,
) => void;
type DisplayHandler = (
  request: unknown,
  callback: (streams: null) => void,
) => void;

function fixture() {
  const state: {
    request: RequestHandler | null;
    check: (() => boolean) | null;
    display: DisplayHandler | null;
  } = { request: null, check: null, display: null };
  const sessions = {
    setPermissionRequestHandler(handler: RequestHandler | null) {
      state.request = handler;
    },
    setPermissionCheckHandler(handler: (() => boolean) | null) {
      state.check = handler;
    },
    setDisplayMediaRequestHandler(handler: DisplayHandler | null) {
      state.display = handler;
    },
  };
  let destroyed = false;
  let openHandler: ((details: { url: string }) => { action: string }) | null = null;
  const contents = Object.assign(new EventEmitter(), {
    setWindowOpenHandler(handler: (details: { url: string }) => { action: string }) {
      openHandler = handler;
    },
    isDestroyed() {
      return destroyed;
    },
  });
  Object.defineProperty(contents, 'session', {
    configurable: true,
    enumerable: true,
    get(): Session {
      if (destroyed) {
        throw new TypeError('Object has been destroyed');
      }
      return sessions as unknown as Session;
    },
  });
  return {
    state,
    contents,
    webContents: contents as unknown as WebContents,
    destroy() {
      destroyed = true;
    },
    open(url: string) {
      expect(openHandler).not.toBeNull();
      return openHandler?.({ url });
    },
  };
}

describe('window navigation and permission baseline', () => {
  const policy = createNavigationPolicy(
    'production',
    'file:///D:/Project/SE/src/desktop/out/renderer/index.html',
  );

  it('allows the document URL and blocks every off-policy navigation event', () => {
    const f = fixture();
    const dispose = installWindowSecurity(f.webContents, policy);

    const allowed = { preventDefault: vi.fn() };
    f.contents.emit(
      'will-navigate',
      allowed,
      'file:///D:/Project/SE/src/desktop/out/renderer/index.html',
    );
    expect(allowed.preventDefault).not.toHaveBeenCalled();

    const navigate = { preventDefault: vi.fn() };
    f.contents.emit('will-navigate', navigate, 'https://example.test/');
    expect(navigate.preventDefault).toHaveBeenCalledOnce();

    const redirect = { preventDefault: vi.fn() };
    f.contents.emit('will-redirect', redirect, 'https://example.test/');
    expect(redirect.preventDefault).toHaveBeenCalledOnce();

    const frame = { url: 'file:///D:/Project/SE/other.html', preventDefault: vi.fn() };
    f.contents.emit('will-frame-navigate', frame);
    expect(frame.preventDefault).toHaveBeenCalledOnce();

    const attach = { preventDefault: vi.fn() };
    f.contents.emit('will-attach-webview', attach);
    expect(attach.preventDefault).toHaveBeenCalledOnce();
    dispose();
  });

  it('denies new windows and all permission request/check/media paths', () => {
    const f = fixture();
    const dispose = installWindowSecurity(f.webContents, policy);
    expect(f.open('https://example.test/')).toEqual({ action: 'deny' });

    const decisions: boolean[] = [];
    expect(f.state.request).not.toBeNull();
    f.state.request?.(null, 'notifications', (granted) => decisions.push(granted));
    expect(decisions).toEqual([false]);
    expect(f.state.check?.()).toBe(false);
    const streams: (null | unknown)[] = [];
    f.state.display?.({ video: true }, (value) => streams.push(value));
    expect(streams).toEqual([null]);
    dispose();
  });

  it('removes listeners and handlers on cleanup, idempotently', () => {
    const f = fixture();
    const dispose = installWindowSecurity(f.webContents, policy);
    expect(f.contents.listenerCount('will-navigate')).toBe(1);
    expect(f.contents.listenerCount('will-redirect')).toBe(1);
    expect(f.contents.listenerCount('will-frame-navigate')).toBe(1);
    expect(f.contents.listenerCount('will-attach-webview')).toBe(1);

    dispose();
    dispose();
    expect(f.contents.listenerCount('will-navigate')).toBe(0);
    expect(f.contents.listenerCount('will-redirect')).toBe(0);
    expect(f.contents.listenerCount('will-frame-navigate')).toBe(0);
    expect(f.contents.listenerCount('will-attach-webview')).toBe(0);
    expect(f.state.request).toBeNull();
    expect(f.state.check).toBeNull();
    expect(f.state.display).toBeNull();
    expect(f.open('https://example.test/')).toEqual({ action: 'deny' });
  });

  it('cleans up after the window contents are destroyed without reading them again', () => {
    const f = fixture();
    const dispose = installWindowSecurity(f.webContents, policy);

    f.destroy();

    expect(() => dispose()).not.toThrow();
    expect(f.state.request).toBeNull();
    expect(f.state.check).toBeNull();
    expect(f.state.display).toBeNull();
  });
});
