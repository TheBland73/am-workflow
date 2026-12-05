/**
 * 连线路由引擎的公共契约（只有类型，没有运行时代码）。
 *
 * 为什么单独放一层：A 批（route/**）负责算，B 批（edge-layer / use-interactions）
 * 负责画和交互，两边必须用同一份形状对话。若让 route 反向 import canvas/types，
 * 会把「引擎」和「React 组件」绑死，单测也跑不动；所以这里不 import 任何东西。
 *
 * 坐标一律是画布世界坐标（与 CanvasNode 的 position 同坐标系），单位 px。
 */

/** 节点矩形的四条物理边。端口不预设「左进右出」，方向由连线语义决定。 */
export type PortSide = "left" | "right" | "top" | "bottom";

export interface Point {
  x: number;
  y: number;
}

/** 参与避障的节点矩形；w/h 必须是卡片**实际**尺寸（展开的卡更高，不能再用固定 72）。 */
export interface NodeRect {
  uid: string;
  x: number;
  y: number;
  w: number;
  h: number;
}

/** 端口：side 为所在边，offset 是沿该边的内缩比例（0=左/上端，1=右/下端）。 */
export interface Port {
  side: PortSide;
  offset: number;
  x: number;
  y: number;
}

/**
 * 一对端口。offset 要落进 EdgeRoute，预览线/调试面板才能复现同一落点；
 * 只存 side 会让「同一对边、不同插点」的两条线看起来一样却几何不同。
 */
export interface PortPair {
  from: PortSide;
  to: PortSide;
  fromOffset: number;
  toOffset: number;
}

/** 引擎输入里的一条边；key 由 canvas/edges.edgeKeyOf 生成，跨帧稳定。 */
export interface RouteEdgeInput {
  key: string;
  from: string;
  to: string;
  /** 仅用于稳定排序与调试，不参与几何计算 */
  kind?: string;
  critical?: boolean;
}

/**
 * 路由参数。全部有默认值；PlanCanvasProps.routing 只做局部覆盖。
 * 这些名字替代旧的 LANE_INSET / LANE_STEP / BACK_OFFSET 等常量：
 * 旧常量是「一种布局下试出来的数」，这里是「约束 + 目标函数」。
 */
export interface RouteOptions {
  /** 障碍膨胀：路径与节点实际矩形至少留这么多，避免线贴着脸 */
  obstacleGap: number;
  /** 两条平行连线的最小间距；小于它视为贴线，禁止 */
  edgeGap: number;
  /** 动态泳道的最小/最大步距：clamp(可用空隙/(n+1), laneMinGap, laneMaxGap) */
  laneMinGap: number;
  laneMaxGap: number;
  /** 端口内缩比例的下/上限，避免线从圆角上出发 */
  portMin: number;
  portMax: number;
  /** 端口到膨胀边界的外伸段长度；这段允许穿过本节点自己的膨胀框 */
  portStub: number;
  /** 折角权重 w1：一个 90° 折角等价于多少 px 长度 */
  bendCost: number;
  /**
   * 单次穿越「非端点节点」的代价。0 = 严格避障（走老路，不产生 crossed）；
   * 默认 260：当绕行代价高于它时，允许直线穿过节点，并在 EdgeRoute.crossed 报出来。
   * 这是需求⑤的开关——严格避障会让 .is-traversed 永远不出现。
   */
  crossNodeCost: number;
  /** 端口拥挤权重 w2：同一节点同一条边已被多少条线占用 */
  portCrowdCost: number;
  /** 平行段拥挤的软惩罚（硬约束由 edgeGap 兜底） */
  laneCrowdCost: number;
  /** 出口/入口背对目标时的惩罚，压掉「先绕出去再回来」的丑线 */
  directionPenalty: number;
  /** 绕远惩罚系数：额外长度 × detourFactor */
  detourFactor: number;
  /** 单条边允许的最大折角数；超过的候选直接淘汰 */
  maxBends: number;
  /** 标签至少需要多长的水平段才放，否则 label=null */
  labelMinSpan: number;
  /** 圆角半径；只影响绘制，不影响路由几何 */
  cornerRadius: number;
  /** 自环向外绕出的基准距离（仍会被可用空隙夹紧） */
  selfLoopGap: number;
  /** 每条边最多评估几对端口；按方向优先级确定性截断，防止 16×N 爆炸 */
  maxPortPairs: number;
  /** 复用上一帧路径时，端点/折点允许的坐标误差 */
  reuseEpsilon: number;
}

/**
 * 路由输入。
 * prev + dirty 是增量的关键：拖一个节点时只重算「端点动了 / 被它扫到」的边，
 * 其余直接复用，60 节点 90 边才可能稳定在 6ms 内。
 */
export interface RouteInput {
  nodes: readonly NodeRect[];
  edges: readonly RouteEdgeInput[];
  options?: Partial<RouteOptions>;
  /** 上一帧结果，key 与 edges[].key 对齐 */
  prev?: ReadonlyMap<string, EdgeRoute>;
  /**
   * 本帧位置发生变化的节点。undefined 表示「不知道」，引擎按全量重算处理；
   * 传空集合表示「这一帧没有节点移动」，可以最大化复用。
   */
  dirty?: ReadonlySet<string>;
}

/**
 * 一条边的最终几何。crossed 是「有价穿越」或兜底路径命中的非端点节点：
 * 正常布局里可能为空，也可能是引擎主动选择穿过的卡；UI 据此加 .is-traversed。
 */
export interface EdgeRoute {
  key: string;
  /** 从起点端口到终点端口的正交折线，首尾点就是端口点（不含圆角） */
  points: Point[];
  /** 最长可放标签的水平段中点；没有够长的段则为 null */
  label: Point | null;
  /** 语义上是否回退边（to 在 from 左侧/上方，或自环）；只影响样式 */
  back: boolean;
  /**
   * 被这条线穿过的**非端点**节点 uid，已排序，保证同输入同输出。
   * crossNodeCost=0 时只可能来自兜底；默认 260 时是评分选出来的结果。
   */
  crossed: string[];
  ports: PortPair;
  /** 折线总长（保留两位小数），评分与性能断言都用它 */
  length: number;
}

export interface RouteStats {
  total: number;
  reused: number;
  computed: number;
  /** 本次 routeEdges 的墙钟耗时；性能预算断言读它 */
  ms: number;
}

export interface RouteOutput {
  routes: Map<string, EdgeRoute>;
  stats: RouteStats;
}
