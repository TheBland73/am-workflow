/**
 * API 客户端：按域拆在 client/*.ts，这里合并成一个 `api` 对象。
 *
 * 外部只用 `import { api, subscribeRun, subscribePlan } from "@/api/client"`；
 * 成员顺序按旧文件顺序保留（spread 后者覆盖前者，故顺序即优先级）。
 */

import { runsApi } from "./runs";
import { providersApi } from "./providers";
import { analyticsApi } from "./analytics";
import { plansApi } from "./plans";
import { teamApi } from "./team";
import { meetingsApi } from "./meetings";
import { groupsApi } from "./groups";
import { storageApi } from "./storage";
import { nodeTypesApi } from "./node-types";

const api = {
  ...runsApi,
  ...providersApi,
  ...analyticsApi,
  ...plansApi,
  ...teamApi,
  ...meetingsApi,
  ...groupsApi,
  ...storageApi,
  ...nodeTypesApi,
};

export { api };
export { ApiError } from "./core";
export { subscribePlan, subscribeRun } from "./streams";
