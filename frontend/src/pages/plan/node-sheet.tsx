/** 「节点详情」侧栏：节点类型选择 + 角色槽位面板。 */
import type { NodeType, PlanNode } from "../../api/types";
import { Btn } from "../../ui/mac/kit";
import { RolePanel } from "../../ui/mac/role-panel";
import { NodeTypePicker } from "../../ui/mac/node-type-picker";
import { Sheet } from "./sheet";

export interface NodeSheetProps {
  planId: string;
  nodeUid: string;
  node: PlanNode | null | undefined;
  types: readonly NodeType[];
  typesLoading: boolean;
  typesError: string | null;
  switching: boolean;
  locked: boolean;
  onSwitchType: (typeKey: string) => void;
  onClose: () => void;
}

export function NodeSheet({
  planId, nodeUid, node, types, typesLoading, typesError, switching, locked,
  onSwitchType, onClose,
}: NodeSheetProps) {
  return (
    <Sheet
      title={node?.name ?? nodeUid}
      sub={[nodeUid, node?.role_key].filter(Boolean).join(" · ")}
      side
      onClose={onClose}
      footer={<Btn onClick={onClose}>关闭</Btn>}
    >
      <NodeTypePicker
        types={types}
        value={node?.type_key ?? ""}
        onChange={onSwitchType}
        disabled={locked || switching}
        loading={typesLoading}
        error={typesError}
        hint="换类型会跟着换默认角色；手动指定过角色的节点保持原角色。"
      />
      <RolePanel
        planId={planId}
        nodeUid={nodeUid}
        roleKey={node?.role_key}
        roleExplicit={node?.role_explicit}
        readOnly={locked}
      />
    </Sheet>
  );
}
