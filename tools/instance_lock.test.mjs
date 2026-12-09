/**
 * 单实例锁的 Node 内置测试：`node --test tools/instance_lock.test.mjs`。
 * 不进 CI 的七道门，由 backend/tests/test_instance_lock.py 转调。
 */
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import {
  acquireInstanceLock,
  checkInstanceLock,
  instanceLockPath,
  readInstanceLock,
  releaseInstanceLock,
  writeInstanceLock,
} from "./instance_lock.mjs";

function tempDir() {
  return mkdtempSync(path.join(tmpdir(), "am-instance-lock-"));
}

test("acquire 是独占的，第二个拿锁返回持有者", () => {
  const dir = tempDir();
  try {
    const first = acquireInstanceLock(dir, { pid: process.pid, port: 8099 });
    assert.equal(first.ok, true);
    const second = acquireInstanceLock(dir, { pid: process.pid + 1, port: 8100 });
    assert.equal(second.ok, false);
    assert.equal(second.holder.port, 8099);
    assert.equal(readInstanceLock(dir).pid, process.pid);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("陈旧锁（pid 已死）自动接管", () => {
  const dir = tempDir();
  try {
    writeFileSync(
      instanceLockPath(dir),
      JSON.stringify({ pid: 99999999, port: 8099, started_at: new Date().toISOString() }),
      "utf8",
    );
    assert.equal(checkInstanceLock(dir).ok, true);
    const taken = acquireInstanceLock(dir, { pid: process.pid, port: 8123 });
    assert.equal(taken.ok, true);
    assert.equal(readInstanceLock(dir).port, 8123);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("坏锁文件按陈旧处理", () => {
  const dir = tempDir();
  try {
    writeFileSync(instanceLockPath(dir), "{not json", "utf8");
    assert.equal(checkInstanceLock(dir).ok, true);
    assert.equal(readInstanceLock(dir), null);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("release 带 pid 时只删匹配项", () => {
  const dir = tempDir();
  try {
    writeInstanceLock(dir, { pid: process.pid, port: 8099 });
    releaseInstanceLock(dir, process.pid + 1);
    assert.notEqual(readInstanceLock(dir), null);
    releaseInstanceLock(dir, process.pid);
    assert.equal(readInstanceLock(dir), null);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("writeInstanceLock 留下完整 JSON", () => {
  const dir = tempDir();
  try {
    writeInstanceLock(dir, { pid: process.pid, port: 49152 });
    const raw = readFileSync(instanceLockPath(dir), "utf8");
    assert.equal(JSON.parse(raw).port, 49152);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
