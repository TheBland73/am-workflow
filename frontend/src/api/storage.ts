/** 存储设置：一个根目录，一条 run 一个文件夹。 */
export type StorageInfo = {
  root: string;
  default_root: string;
  base_dir: string;
  exists: boolean;
  writable: boolean;
  reason: string;
  disk_free: number;
  runs: { run_id: string; bytes: number }[];
  /** 四个子目录各自的占用（工件 / 记录 / 工作区 / 日志） */
  dirs: { key: string; label: string; bytes: number; files: number }[];
  layout: string;
};

export type StorageFile = {
  name: string;
  bytes: number;
  updated_at: number | string;
  path: string;
};

export type RecordFile = {
  name: string;
  bytes: number;
  updated_at: string;
  path: string;
};

/** 单条 run 的落盘情况。 */
export type RunStorage = {
  run_id: string;
  root: string;
  dir: string;
  dirs: Record<string, string>;
  records: RecordFile[];
  artifacts: StorageFile[];
  bytes: number;
};
