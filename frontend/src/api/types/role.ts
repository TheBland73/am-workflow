/** 角色域：角色目录、任务槽、节点角色视图。 */

/** 角色家族：判定 / 执行 / 协作……由后端注册表给出。 */
export interface RoleFamily {
  label: string;
  desc: string;
}

/** 角色声明的任务槽：一个位置允许挂什么任务。 */

/** 角色声明的任务槽：一个位置允许挂什么任务。 */
export interface RoleTaskSlot {
  slot_key: string;
  label: string;
  desc: string;
  required: boolean;
  multiple: boolean;
  /** 空数组 = 兜底槽，不按角色筛选 */
  role_keys: string[];
}

/** 角色定义（目录项与节点角色详情共用）。 */

/** 角色定义（目录项与节点角色详情共用）。 */
export interface RoleSpec {
  role_key: string;
  name: string;
  family: string;
  /** 后端附带的展示名；没有时前端按家族 key 兜底 */
  family_label?: string;
  node_type: string;
  kind: string;
  criteria: string;
  criteria_label?: string;
  mount_policy: string;
  blocking: boolean;
  human: boolean;
  dynamic: boolean;
  idempotent: boolean;
  description: string;
  when: string;
  logic: string;
  stage: string;
  task_slots: RoleTaskSlot[];
  evidence: string[];
  delegates: string;
  aliases: string[];
  legacy_types: string[];
}

/** 目录里的家族分组：后端按数组返回，同时带上该家族的角色。 */

/** 目录里的家族分组：后端按数组返回，同时带上该家族的角色。 */
export interface RoleFamilyEntry extends RoleFamily {
  key: string;
  roles: RoleSpec[];
}

/** 落在某个节点上的任务（角色视角）。 */

/** 落在某个节点上的任务（角色视角）。 */
export interface NodeRoleTask {
  task_uid: string;
  title: string;
  role_key?: string;
  node_key?: string | null;
  slot?: string | null;
}

/** 槽位预览：槽定义 + 实际落进来的任务。
 * 后端有两种序列化形状（槽定义嵌套在 slot 里，或平铺），这里都兼容。 */

/** 槽位预览：槽定义 + 实际落进来的任务。
 * 后端有两种序列化形状（槽定义嵌套在 slot 里，或平铺），这里都兼容。 */
export interface NodeRoleSlot {
  /** 平铺形状 */
  slot_key?: string;
  label?: string;
  desc?: string;
  required?: boolean;
  multiple?: boolean;
  role_keys?: string[];
  /** 嵌套形状 */
  slot?: RoleTaskSlot;
  filled?: boolean;
  tasks: NodeRoleTask[];
}

/** 挂载问题：blocking 决定是否卡住后续流程。 */

/** 挂载问题：blocking 决定是否卡住后续流程。 */
export interface NodeRoleIssue {
  code: string;
  message: string;
  /** 平铺形状的槽位 key，可能是空字符串 */
  slot?: string;
  /** 后端实际字段 */
  slot_key?: string;
  /** 后端实际严重度；blocking=true 才是卡点 */
  severity?: string;
  /** 部分响应直接给布尔值 */
  blocking?: boolean;
  task_uid?: string;
}

/** GET /plans/{plan_id}/roles/{node_uid} */

/** GET /plans/{plan_id}/roles/{node_uid} */
export interface NodeRoleView {
  plan_id: string;
  node_uid: string;
  /** 节点实际生效的角色 key */
  node_role: string;
  role: RoleSpec;
  task_count: number;
  tasks: NodeRoleTask[];
  slots: NodeRoleSlot[];
  unassigned: NodeRoleTask[];
  issues: NodeRoleIssue[];
  blocking: number;
  mount_policy: string;
}

/** GET /roles：家族有数组（当前后端）和 key→对象（旧响应）两种形状。 */

/** GET /roles：家族有数组（当前后端）和 key→对象（旧响应）两种形状。 */
export interface RoleCatalog {
  count: number;
  families: RoleFamilyEntry[] | Record<string, RoleFamily>;
  /** 判据形态字典，面板用不到但保留完整契约 */
  criteria?: Array<{ key: string; label?: string; desc?: string }>;
  roles: RoleSpec[];
}
