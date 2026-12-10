/**
 * 单实例锁（03 R11）。
 *
 * 锁文件 `<runs>/instance.lock` 写 `{pid, port, started_at}`：
 *   - 用 `openSync(..., "wx")`（O_CREAT|O_EXCL）做原子抢锁，Windows / POSIX 同语义；
 *   - 文件常驻——启动器 `am start` 退出后服务还在跑，所以锁不能靠进程 fd 存活；
 *   - 锁里的 pid 已不存在视为陈旧锁，自动接管；
 *   - 删除只由 `am stop`（或陈旧接管）做。
 *
 * 刻意不用 `msvcrt.locking` / `fcntl.flock`：那两把锁随持有进程退出而释放，
 * 与「服务比启动器活得久」冲突，会让第二个 `am start` 在启动器退出后立刻穿透。
 */
import { closeSync, mkdirSync, openSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";

/** pid 还活着吗。Windows 上已退出的进程抛 ESRCH；没权限访问抛 EPERM —— 也算活着。 */
export function pidAlive(pid) {
  if (!pid) return false;
  try {
    process.kill(Number(pid), 0);
    return true;
  } catch (e) {
    return e?.code === "EPERM";
  }
}

export function instanceLockPath(dir) {
  return path.join(dir, "instance.lock");
}

export function readInstanceLock(dir) {
  try {
    const doc = JSON.parse(readFileSync(instanceLockPath(dir), "utf8"));
    return doc && typeof doc === "object" ? doc : null;
  } catch {
    return null;
  }
}

/**
 * 只看不写：返回 `{ok:true}` 或 `{ok:false, holder}`。
 * 陈旧锁（pid 已死 / 文件坏了）顺手清掉，让下一次 acquire 能成功。
 */
export function checkInstanceLock(dir) {
  const held = readInstanceLock(dir);
  if (!held) return { ok: true };
  if (held.pid && pidAlive(held.pid)) return { ok: false, holder: held };
  rmSync(instanceLockPath(dir), { force: true });
  return { ok: true, stale: held };
}

/** 原子抢锁：拿不到返回持有者；锁内 pid 已死则接管。 */
export function acquireInstanceLock(dir, { pid, port }) {
  mkdirSync(dir, { recursive: true });
  const file = instanceLockPath(dir);
  const doc = { pid: Number(pid) || 0, port: Number(port) || 0, started_at: new Date().toISOString() };
  for (let i = 0; i < 2; i += 1) {
    try {
      const fd = openSync(file, "wx");
      writeFileSync(fd, JSON.stringify(doc, null, 2), "utf8");
      closeSync(fd);
      return { ok: true, doc };
    } catch (e) {
      if (e?.code !== "EEXIST") throw e;
      const held = readInstanceLock(dir);
      if (held?.pid && pidAlive(held.pid)) return { ok: false, holder: held };
      rmSync(file, { force: true });
    }
  }
  return { ok: false, holder: readInstanceLock(dir) };
}

/** 启动器拿到网关 pid 后再写锁；先写临时文件再改名，避免读到半截 JSON。 */
export function writeInstanceLock(dir, { pid, port }) {
  mkdirSync(dir, { recursive: true });
  const file = instanceLockPath(dir);
  const doc = { pid: Number(pid) || 0, port: Number(port) || 0, started_at: new Date().toISOString() };
  const tmp = `${file}.${process.pid}.tmp`;
  writeFileSync(tmp, JSON.stringify(doc, null, 2), "utf8");
  rmSync(file, { force: true });
  renameSync(tmp, file);
  return doc;
}

/** 不带 pid 时无条件删（`am stop` 的权威路径）；带 pid 时只删匹配项。 */
export function releaseInstanceLock(dir, pid) {
  const held = readInstanceLock(dir);
  if (!pid || !held || Number(held.pid) === Number(pid)) {
    rmSync(instanceLockPath(dir), { force: true });
  }
}
