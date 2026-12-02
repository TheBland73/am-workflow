/**
 * 画布右键菜单：边 / 节点 / 空白三种形态。
 *
 * 纯展示 + 回调：菜单位置按画布尺寸夹住（不飞出可视区），具体动作由 PlanCanvas 提供。
 */

import type { CanvasEdge, CanvasNode, EdgeRef, MenuState } from "./types";

export interface CanvasMenuProps {
  menu: NonNullable<MenuState>;
  nodes: CanvasNode[];
  /** 画布可视尺寸：用来把菜单夹在可视区内 */
  size: { w: number; h: number };
  selSet: string[];
  readonly: boolean;
  /** 有 onNodeEdit / onEdgeDelete / onNodesDelete / onAddNode 才允许对应动作 */
  canEdit: boolean;
  canDeleteEdges: boolean;
  canDeleteNodes: boolean;
  canAddNode: boolean;
  onClose: () => void;
  onEdit: (uid: string) => void;
  onOpen: (uid: string) => void;
  onDisconnect: (uid: string) => void;
  onDeleteNode: (uids: string[]) => void;
  onDeleteEdge: (ref: EdgeRef) => void;
  onAddNode: () => void;
  onFit: () => void;
  onSelectAll: () => void;
  onSelect: (uid: string) => void;
}

export function CanvasMenu({
  menu,
  nodes,
  size,
  selSet,
  readonly,
  canEdit,
  canDeleteEdges,
  canDeleteNodes,
  canAddNode,
  onClose,
  onEdit,
  onOpen,
  onDisconnect,
  onDeleteNode,
  onDeleteEdge,
  onAddNode,
  onFit,
  onSelectAll,
  onSelect,
}: CanvasMenuProps) {
  const style = {
    left: Math.max(8, Math.min(menu.x, Math.max(8, size.w - 214))),
    top: Math.max(8, Math.min(menu.y, Math.max(8, size.h - 190))),
  };
  const edge: EdgeRef | null = menu.kind === "edge" ? menu.edge : null;
  const node: CanvasNode | undefined =
    menu.kind === "node" ? nodes.find((item) => item.uid === menu.uid) : undefined;

  return (
    <div className="pc-menu" data-ui style={style} role="menu">
      {menu.kind === "edge" && edge ? (
        <>
          <div className="pc-menu-head">
            {edge.from.replace(/^node:/, "")} → {edge.to.replace(/^node:/, "")}
            <span className="pc-menu-kind">{edge.kind.toUpperCase()}</span>
          </div>
          <button type="button" role="menuitem" className="pc-menu-item is-danger" onClick={() => onDeleteEdge(edge)}>
            删除这条连线
          </button>
          <button
            type="button"
            role="menuitem"
            className="pc-menu-item"
            onClick={() => {
              onClose();
              onSelect(edge.from);
            }}
          >
            选中上游节点
          </button>
          <button
            type="button"
            role="menuitem"
            className="pc-menu-item"
            onClick={() => {
              onClose();
              onSelect(edge.to);
            }}
          >
            选中下游节点
          </button>
        </>
      ) : null}
      {menu.kind === "node" && node ? (
        <>
          <div className="pc-menu-head">
            {node.badge ?? node.uid}
            <span className="pc-menu-kind">{node.typeKey ?? "NODE"}</span>
          </div>
          <button
            type="button"
            role="menuitem"
            className="pc-menu-item"
            disabled={readonly || !canEdit}
            onClick={() => onEdit(node.uid)}
          >
            编辑节点
          </button>
          <button
            type="button"
            role="menuitem"
            className="pc-menu-item"
            onClick={() => {
              onClose();
              onOpen(node.uid);
            }}
          >
            {node.open ? "收起任务" : "展开任务"}
          </button>
          <button
            type="button"
            role="menuitem"
            className="pc-menu-item"
            disabled={readonly || !canDeleteEdges}
            onClick={() => {
              onClose();
              onDisconnect(node.uid);
            }}
          >
            断开相关连线
          </button>
          <button
            type="button"
            role="menuitem"
            className="pc-menu-item is-danger"
            disabled={readonly || !canDeleteNodes}
            onClick={() => onDeleteNode(selSet.includes(node.uid) ? selSet : [node.uid])}
          >
            删除节点
          </button>
        </>
      ) : null}
      {menu.kind === "canvas" ? (
        <>
          <button
            type="button"
            role="menuitem"
            className="pc-menu-item"
            disabled={readonly || !canAddNode}
            onClick={() => {
              onClose();
              onAddNode();
            }}
          >
            新建节点
          </button>
          <button
            type="button"
            role="menuitem"
            className="pc-menu-item"
            onClick={() => {
              onClose();
              onFit();
            }}
          >
            适配视图
          </button>
          <button
            type="button"
            role="menuitem"
            className="pc-menu-item"
            onClick={() => {
              onClose();
              onSelectAll();
            }}
          >
            全选节点
          </button>
        </>
      ) : null}
    </div>
  );
}
