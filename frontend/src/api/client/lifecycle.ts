/**
 * 页面生命周期 → 网关信令。
 *
 * 网关靠这两类信令判断「还有没有人在看」：
 * - 页面开着时定期 ping：打开着但暂时没操作，不能被当成「没人」；
 * - pagehide（关闭标签页 / 刷新 / 离开）时 sendBeacon `/__gw/bye`：
 *   网关在宽限期后自动 `am stop`，端口和后台进程一起释放。
 *
 * 心跳间隔要小于网关宽限期（15s 对 30s），这样多标签页里关掉一个时，
 * 另一个的心跳能在宽限期内把「自动停止」取消掉。
 */

const PING_MS = 15_000;
const PING_PATH = "/__gw/ping";
const BYE_PATH = "/__gw/bye";

export function installPageLifecycle(): () => void {
  const ping = () => {
    // 服务不在（或页面被直接挂在 Vite 上）失败也无所谓，不打扰用户
    void fetch(PING_PATH, { cache: "no-store" }).catch(() => undefined);
  };
  const bye = () => {
    try {
      // 关页/刷新时用 beacon：普通 fetch 在页面卸载后可能发不出去
      navigator.sendBeacon?.(BYE_PATH);
    } catch {
      /* 浏览器不支持或被拦截：网关还有空闲兜底 */
    }
  };

  const timer = setInterval(ping, PING_MS);
  window.addEventListener("pagehide", bye);
  return () => {
    clearInterval(timer);
    window.removeEventListener("pagehide", bye);
  };
}
