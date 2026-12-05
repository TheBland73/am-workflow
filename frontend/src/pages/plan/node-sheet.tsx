/** 「节点详情」抽屉：只读。
 *
 * 节点在图上代表一种节点类型，类型只在新建时挑；已经建好的节点改类型会让
 * 编译出的图与已发生的运行对不上，所以这里只报事实：类型、角色、挂载的任务。
 * 任务行点一下就到左侧任务栏（`onPick`），不在抽屉里改东西。
 */
import type { NodeType, PlanNode, PlanTask } from "../../api/types";
import { Btn } from "../../ui/mac/kit";
import { nodeTypeLabel } from "../../ui/mac/node-type-groups";
import { Sheet } from "./sheet";

export interface NodeSheetProps {
  nodeUid: string;
  node: PlanNode | null | undefined;
  types: readonly NodeType[];
  tasks: readonly PlanTask[];
  roleName: string | null;
  onPick: (uid: string) => void;
  onClose: () => void;
}

export function NodeSheet({
  nodeUid,
  node,
  types,
  tasks,
  roleName,
  onPick,
  onClose,
}: NodeSheetProps) {
  const type = types.find((item) => item.type_key === node?.type_key) ?? null;
  const mounted = node ? tasks.filter((task) => node.task_uids.includes(task.task_uid)) : [];

  return (
    <Sheet
      title={node?.name ?? nodeUid}
      sub={titles(nodeUid, node, roleName)}
      side
      onClose={onClose}
      footer={<Btn onClick={onClose}>关闭</Btn>}
    >
      <dl className="mc-node-facts">
        <dt>节点类型</dt>
        <dd>
          {type ? nodeTypeLabel(type) : (node?.type_key ?? "—")}
          {node ? <code className="mc-node-key">{node.type_key}</code> : null}
        </dd>
        <dt>角色</dt>
        <dd>{roleName ?? node?.role_key ?? "跟随类型默认"}</dd>
        <dt>挂载任务</dt>
        <dd>{node ? `${node.task_count} 个` : "—"}</dd>
        {node?.description ? (
          <>
            <dt>说明</dt>
            <dd>{node.description}</dd>
          </>
        ) : null}
      </dl>

      {mounted.length === 0 ? (
        <p className="mc-node-empty">这个节点下还没有任务。</p>
      ) : (
        <ul className="mc-node-tasks">
          {mounted.map((task) => (
            <li key={task.task_uid}>
              <button type="button" className="mc-node-task" onClick={() => onPick(task.task_uid)}>
                <span className="mc-node-task-id">{task.task_uid}</span>
                <span className="mc-node-task-title">{task.title}</span>
                <span className="mc-node-task-meta">{`v${task.version} · ${task.effort}`}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <p className="mc-node-hint">点任务行会跳到左侧任务栏，展开后可以看版本与验收标准。</p>
    </Sheet>
  );
}

function titles(nodeUid: string, node: PlanNode | null | undefined, roleName: string | null) {
  const role = roleName ?? node?.role_key;
  return [nodeUid, role].filter(Boolean).join(" · ");
}



