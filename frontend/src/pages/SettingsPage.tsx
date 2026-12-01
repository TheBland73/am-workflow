import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import type { StorageInfo } from "../api/storage";
import { Shell } from "../ui/mac/Shell";
import { Btn, Chip, IconButton, PageHeader } from "../ui/mac/kit";
import { Icon } from "../ui/mac/icons";
import "../ui/mac/storage.css";

/** 把字节数写成好读的尺寸。 */
function size(bytes: number): string {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value >= 100 || unit === 0 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`;
}

/** 占比：给条子一个最小可见宽度，0 就真的是 0。 */
function share(bytes: number, total: number): number {
  if (!bytes || !total) return 0;
  return Math.max(1.5, (bytes / total) * 100);
}

/**
 * 存储设置：组会记录和编排产物放哪儿。
 *
 * 一个根目录、一条 run 一个文件夹；老 run 不受影响，改完只影响之后的读写。
 */
export function SettingsPage() {
  const [info, setInfo] = useState<StorageInfo | null>(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState<"save" | "reset" | "open" | "migrate" | null>(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");

  const load = useCallback(async () => {
    try {
      const next = await api.getStorage();
      setInfo(next);
      setDraft((current) => (current ? current : next.root));
      setError("");
    } catch (exc) {
      setError((exc as Error).message || "读取存储设置失败");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const dirty = useMemo(() => Boolean(info && draft.trim() && draft.trim() !== info.root), [draft, info]);

  /** 可视化用的几个总量：路径分段、各段占用、最大那条 run（画比例条用）。 */
  const viz = useMemo(() => {
    if (!info) return null;
    const parts = info.root.split(/[\\/]+/).filter(Boolean);
    const runsTotal = info.runs.reduce((sum, item) => sum + item.bytes, 0);
    const maxRun = info.runs.reduce((max, item) => Math.max(max, item.bytes), 0);
    const dirsTotal = (info.dirs ?? []).reduce((sum, item) => sum + item.bytes, 0);
    return { parts, runsTotal, maxRun, dirsTotal };
  }, [info]);

  const save = async (migrate: boolean) => {
    if (!info) return;
    const root = draft.trim();
    if (!root) {
      setError("先把目录填上");
      return;
    }
    setBusy(migrate ? "migrate" : "save");
    setNote("");
    try {
      const next = await api.putStorage(root, migrate);
      setInfo(next);
      setDraft(next.root);
      setError("");
      setNote(migrate ? "已切换目录，并把已有 run 搬过去了" : "已切换目录，新 run 从它下面开始落盘");
    } catch (exc) {
      setError((exc as Error).message || "保存失败");
    } finally {
      setBusy(null);
    }
  };

  const reset = async () => {
    setBusy("reset");
    setNote("");
    try {
      const next = await api.resetStorage();
      setInfo(next);
      setDraft(next.root);
      setError("");
      setNote("已恢复默认目录");
    } catch (exc) {
      setError((exc as Error).message || "恢复失败");
    } finally {
      setBusy(null);
    }
  };

  const open = async () => {
    setBusy("open");
    try {
      await api.revealPath();
    } catch (exc) {
      setError((exc as Error).message || "打不开目录");
    } finally {
      setBusy(null);
    }
  };

  return (
    <Shell>
      <PageHeader
        eyebrow="STORAGE"
        title="存储目录"
        sub="组会记录和编排产物都写进这一个根目录：一条 run 一个文件夹，拷走就能归档。目录随便改，改完只影响之后的读写，老 run 留在原处（也可以顺手搬过去）。"
        right={
          <div className="st-tools">
            <IconButton icon="refresh" label="重新读取" onClick={() => void load()} />
            <Btn onClick={() => void open()} disabled={busy !== null}>
              <Icon name="open" size={13} />
              打开目录
            </Btn>
          </div>
        }
      />

      <div className="mc-pad st-page">
        {info ? (
          <>
            <section className="st-card">
              <div className="st-cardhead">
                <b>存储根目录</b>
                <Chip tone={info.writable ? "ok" : "bad"}>{info.writable ? "可写" : "不可写"}</Chip>
                {info.root === info.default_root ? <Chip>默认位置</Chip> : <Chip tone="on">自定义</Chip>}
                {!info.exists ? <Chip tone="warn">目录还没建</Chip> : null}
              </div>

              {/* 路径画像：一层一层拆开，一眼看出落在哪个盘、哪一级 */}
              <div className="st-pathviz" title={info.root}>
                {viz?.parts.map((part, index) => (
                  <span key={`${part}-${index}`} className="st-crumb">
                    <code>{part}</code>
                    {index < viz.parts.length - 1 ? <i>›</i> : null}
                  </span>
                ))}
              </div>

              {/* 占用构成：四个子目录按体积堆成一条，看不到总数时就靠这个判断钱花在哪 */}
              <div className="st-bars">
                <div className="st-bar is-stack">
                  {(info.dirs ?? []).map((dir) => (
                    <span
                      key={dir.key}
                      className={`st-seg is-${dir.key}`}
                      style={{ width: `${share(dir.bytes, viz?.dirsTotal ?? 0)}%` }}
                      title={`${dir.label} ${size(dir.bytes)}`}
                    />
                  ))}
                </div>
                <div className="st-bar-legend">
                  <span>
                    run 共占 <b>{size(viz?.runsTotal ?? 0)}</b>（{info.runs.length} 条）
                  </span>
                  <span>磁盘剩余 {size(info.disk_free)}</span>
                </div>
              </div>

              {/* 四个子目录摊开：工件 / 记录 / 工作区 / 日志 */}
              {info.dirs?.length ? (
                <div className="st-dirs">
                  {info.dirs.map((dir) => (
                    <div key={dir.key} className="st-dir">
                      <div className="st-dir-head">
                        <span className="st-dir-name">
                          <i className={`st-dir-dot is-${dir.key}`} />
                          {dir.label}
                        </span>
                        <code className="st-dir-key">{dir.key}</code>
                      </div>
                      <div className="st-dir-size">{size(dir.bytes)}</div>
                      <div className="st-dir-mini">
                        <span style={{ width: `${share(dir.bytes, viz?.dirsTotal ?? 0)}%` }} />
                      </div>
                      <div className="st-dir-foot">{dir.files} 个文件</div>
                    </div>
                  ))}
                </div>
              ) : null}

              <div className="st-fields">
                <label className="st-field">
                  <span>目录</span>
                  <input
                    className="st-input"
                    value={draft}
                    spellCheck={false}
                    placeholder="例如 D:\am-store 或 ..\am-store"
                    onChange={(event) => {
                      setDraft(event.target.value);
                      setNote("");
                    }}
                  />
                </label>
                <div className="st-actions">
                  <Btn primary onClick={() => void save(false)} disabled={busy !== null || !dirty}>
                    {busy === "save" ? "保存中…" : "保存"}
                  </Btn>
                  <Btn onClick={() => setDraft(info.default_root)} disabled={busy !== null}>
                    填默认值
                  </Btn>
                  <Btn onClick={() => void reset()} disabled={busy !== null || info.root === info.default_root}>
                    恢复默认
                  </Btn>
                </div>
              </div>
              <div className="st-hints">
                <span>
                  默认 <code>{info.default_root}</code>
                </span>
                <span>
                  相对路径按仓库根解析：<code>{info.base_dir}</code>
                </span>
                <span>剩余空间 {size(info.disk_free)}</span>
              </div>
              <div className="st-layout">
                目录结构 <code>{info.layout}</code>
              </div>
              <div className="st-hints">
                <span>
                  <b>artifacts</b> 工件（方案/需求/设计/任务/交付）
                </span>
                <span>
                  <b>records</b> 组会记录（发言全文 + 门账本）
                </span>
                <span>
                  <b>workspace</b> 隔离工作区
                </span>
                <span>
                  <b>logs</b> 附加日志
                </span>
              </div>
              {dirty ? (
                <div className="st-migrate">
                  <span>已有 {info.runs.length} 条 run 还在老目录。要不要顺手搬过去？</span>
                  <Btn onClick={() => void save(true)} disabled={busy !== null}>
                    {busy === "migrate" ? "搬迁中…" : "保存并搬迁已有 run"}
                  </Btn>
                </div>
              ) : null}
              {note ? <div className="st-note">{note}</div> : null}
              {error ? <div className="st-error">{error}</div> : null}
            </section>

            <section className="st-card">
              <div className="st-cardhead">
                <b>当前目录下的 run</b>
                <Chip>{info.runs.length} 个</Chip>
                <Chip>{size(info.runs.reduce((sum, item) => sum + item.bytes, 0))}</Chip>
              </div>
              {info.runs.length ? (
                <div className="st-tablewrap">
                  <table className="st-table">
                    <thead>
                      <tr>
                        <th>run</th>
                        <th>占用</th>
                        <th>大小</th>
                        <th />
                      </tr>
                    </thead>
                    <tbody>
                      {info.runs.map((item) => (
                        <tr key={item.run_id}>
                          <td>
                            <code>{item.run_id}</code>
                          </td>
                          <td>
                            <div className="st-rowbar">
                              <span
                                className="st-rowbar-fill"
                                style={{ width: `${share(item.bytes, viz?.maxRun ?? 0)}%` }}
                              />
                            </div>
                          </td>
                          <td className="st-num">{size(item.bytes)}</td>
                          <td>
                            <button
                              type="button"
                              className="st-link"
                              onClick={() =>
                                void api.revealPath(`${info.root}\\${item.run_id}`).catch(() => undefined)
                              }
                            >
                              打开
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="st-empty">这个目录里还没有 run。</div>
              )}
            </section>
          </>
        ) : error ? (
          <div className="st-error">{error}</div>
        ) : (
          <div className="st-empty">读取中…</div>
        )}
      </div>
    </Shell>
  );
}
