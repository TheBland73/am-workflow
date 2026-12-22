import type { Session, WebContents } from 'electron';
import { isAllowedNavigation, type NavigationPolicy } from './navigation-policy';

function installSessionSecurity(session: Session): void {
  session.setPermissionRequestHandler((_contents, _permission, callback) => {
    callback(false);
  });
  session.setPermissionCheckHandler(() => false);
  session.setDisplayMediaRequestHandler((_request, callback) => {
    callback(null);
  });
}

function clearSessionSecurity(session: Session): void {
  session.setPermissionRequestHandler(null);
  session.setPermissionCheckHandler(null);
  session.setDisplayMediaRequestHandler(null);
}

export function installWindowSecurity(
  contents: WebContents,
  policy: NavigationPolicy,
): () => void {
  const session = contents.session;
  const block = (event: { preventDefault(): void }): void => {
    event.preventDefault();
  };
  const guardNavigation = (event: { preventDefault(): void }, url: string): void => {
    if (!isAllowedNavigation(policy, url)) {
      event.preventDefault();
    }
  };
  const guardFrameNavigation = (details: {
    url: string;
    preventDefault(): void;
  }): void => {
    if (!isAllowedNavigation(policy, details.url)) {
      details.preventDefault();
    }
  };

  contents.on('will-navigate', guardNavigation);
  contents.on('will-redirect', guardNavigation);
  contents.on('will-frame-navigate', guardFrameNavigation);
  contents.on('will-attach-webview', block);
  contents.setWindowOpenHandler(() => ({ action: 'deny' }));

  installSessionSecurity(session);
  let disposed = false;
  return () => {
    if (disposed) {
      return;
    }
    disposed = true;
    if (!contents.isDestroyed()) {
      contents.off('will-navigate', guardNavigation);
      contents.off('will-redirect', guardNavigation);
      contents.off('will-frame-navigate', guardFrameNavigation);
      contents.off('will-attach-webview', block);
      contents.setWindowOpenHandler(() => ({ action: 'deny' }));
    }
    clearSessionSecurity(session);
  };
}
