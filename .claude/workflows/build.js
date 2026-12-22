export const meta = {
  name: 'build',
  description: '按 BACKLOG.json 推进工单：挑单 → 建分支 → 调研 → 实现 → 门禁 → 审查 → 记账',
  phases: [
    { title: '挑单',   detail: '选出 deps 已满足、状态为 TODO 的工单，最多 3 张' },
    { title: '建分支', detail: '一张工单一个 worktree，分支 feat/<no>-<slug>' },
    { title: '调研',   detail: '定位改动白名单、必读章节与风险' },
    { title: '实现',   detail: '只改白名单内文件' },
    { title: '门禁',   detail: '原样执行 verify；失败最多修复 2 次' },
    { title: '审查',   detail: '四路并行；blocking 自动修→重跑门禁→重审，最多 2 轮' },
    { title: '记账',   detail: 'blocking 进 QUESTIONS；nit 只进 DEVLOG；追加写 PROGRESS' },
  ],
}

// /build · 开发层工单循环（一轮）
// 七个阶段顺序不可调换：挑单 → 建分支 → 调研 → 实现 → 门禁 → 审查 → 记账
// 审查：四路并行；有 blocking 自动修→重跑门禁→重审，最多 2 轮；只剩 nit 记 DONE。
// meta 必须是文件第一条语句（含注释也不能在它前面），故以上说明置于其后。
// 形态：meta 之后是顶层 await 脚本体；运行时注入 agent / parallel / pipeline /
// phase / log / args，并把脚本体包进 async 函数，因此顶层 return 合法。

const MAX_TICKETS = 3
const MAX_FIXES = 2
const MAX_REVIEW_FIXES = 2

const ROOT = ((args && args.root) || 'D:/Project/SE').replace(/\\/g, '/')
const worktrees = ROOT + '/.se/worktrees'

// ---------- schemas ----------

const PICK_SCHEMA = {
  type: 'object',
  required: ['tickets'],
  properties: {
    note: { type: 'string' },
    tickets: {
      type: 'array',
      items: {
        type: 'object',
        required: ['no', 'slug', 'title', 'verify', 'status'],
        properties: {
          no: { type: ['number', 'string'] },
          slug: { type: 'string' },
          title: { type: 'string' },
          verify: { type: 'string' },
          status: { type: 'string' },
        },
      },
    },
  },
}

const BRANCH_SCHEMA = {
  type: 'object',
  required: ['ok', 'paths', 'raw'],
  properties: {
    ok: { type: 'boolean' },
    paths: { type: 'array', items: { type: 'string' } },
    raw: { type: 'string' },
  },
}

const SURVEY_SCHEMA = {
  type: 'object',
  required: ['files', 'docSections', 'risks'],
  properties: {
    files: { type: 'array', items: { type: 'string' } },
    docSections: { type: 'array', items: { type: 'string' } },
    risks: { type: 'array', items: { type: 'string' } },
  },
}

const IMPL_SCHEMA = {
  type: 'object',
  required: ['changed', 'summary'],
  properties: {
    changed: { type: 'array', items: { type: 'string' } },
    summary: { type: 'string' },
  },
}

const GATE_SCHEMA = {
  type: 'object',
  required: ['passed', 'command', 'raw'],
  properties: {
    passed: { type: 'boolean' },
    command: { type: 'string' },
    raw: { type: 'string' },
    commit: { type: 'string' },
  },
}

const FIX_SCHEMA = {
  type: 'object',
  required: ['fixed', 'summary'],
  properties: {
    fixed: { type: 'boolean' },
    summary: { type: 'string' },
  },
}

const ISSUES_SCHEMA = {
  type: 'object',
  required: ['issues'],
  properties: {
    issues: {
      type: 'array',
      items: {
        type: 'object',
        required: ['where', 'what', 'severity'],
        properties: {
          where: { type: 'string' },
          what: { type: 'string' },
          severity: { type: 'string', enum: ['blocking', 'nit'] },
        },
      },
    },
  },
}

const LEDGER_SCHEMA = {
  type: 'object',
  required: ['updated'],
  properties: {
    updated: { type: 'array', items: { type: 'string' } },
    note: { type: 'string' },
  },
}

// ---------- pure helpers ----------

function toPosix(p) {
  return String(p == null ? '' : p).replace(/\\/g, '/')
}

function relPath(p, wt) {
  let n = toPosix(p).trim()
  const w = toPosix(wt).replace(/\/+$/, '')
  if (w && n.toLowerCase().startsWith(w.toLowerCase() + '/')) n = n.slice(w.length + 1)
  return n.replace(/^\.\//, '').replace(/^\/+/, '').toLowerCase()
}

function isAllowed(files, p, wt) {
  const n = relPath(p, wt)
  if (!n) return false
  return files.some((f) => {
    const a = relPath(f, wt)
    return a !== '' && (n === a || n.endsWith('/' + a))
  })
}

function nonEmptyLines(text) {
  return String(text == null ? '' : text)
    .split(/\r?\n/)
    .filter((l) => l.trim() !== '')
}

function trimRaw(raw) {
  return nonEmptyLines(raw).slice(-30).join('\n')
}

function lastLine(text) {
  const lines = nonEmptyLines(text)
  return lines.length ? lines[lines.length - 1].trim() : ''
}

function firstLine(text) {
  const lines = nonEmptyLines(text)
  return lines.length ? lines[0].trim() : ''
}

function statusFor(s) {
  if (s.failedAt) return 'BLOCKED'
  if (s.reviewsMissing) return 'BLOCKED'
  if (s.blockingIssues && s.blockingIssues.length) return 'BLOCKED'
  if (s.gate && s.gate.passed && s.gate.commit) return 'DONE'
  return 'DOING'
}

function splitIssues(issues) {
  const blocking = []
  const nit = []
  for (const item of issues || []) {
    if (!item) continue
    if (item.severity === 'nit') nit.push(item)
    else blocking.push(item)
  }
  return { blocking, nit }
}

function evidenceFor(s, status) {
  if (status === 'DONE' && s.gate) {
    return `${s.gate.command} → ${lastLine(s.gate.raw) || '通过'}｜commit ${s.gate.commit}`
  }
  if (s.failedAt) {
    return `${s.failedAt}失败：${firstLine(s.reason) || '无原始输出'}`
  }
  if (s.reviewsMissing) {
    return '审查未完成：有视角返回 null，不判绿'
  }
  if (s.blockingIssues && s.blockingIssues.length) {
    return `审查发现 ${s.blockingIssues.length} 个 blocking 问题，见 QUESTIONS.md`
  }
  if (s.gate && s.gate.passed) {
    return `${s.gate.command} → ${lastLine(s.gate.raw) || '通过'}（无 commit，不计 DONE）`
  }
  return '-'
}

function finalize(s) {
  const status = statusFor(s)
  return { ...s, status, evidence: evidenceFor(s, status) }
}

// ---------- prompts ----------

function pickPrompt() {
  return `你在 ${ROOT} 挑本轮工单。只做挑选，不改任何文件。

读这两个文件：
- ${ROOT}/BACKLOG.json
- ${ROOT}/PROGRESS.md

规则：
1. PROGRESS.md 是追加式历史，同一工单可能有多行；每张工单以最后一行为准。
2. 候选 = deps 全部为 DONE，且自身当前状态为 TODO 或 REOPENED 的工单。某一工单没有任何 PROGRESS 行时，视为 TODO。
3. 排序：REOPENED 优先于 TODO（重开的票说明有已知缺陷，先修它）；同一状态内按 no 升序；最多取 ${MAX_TICKETS} 张。
4. no / slug / title / verify 必须原样照抄 BACKLOG.json，不得改写 verify；no 原样保留字符串（如 "14a"），不得转成小数。
5. status 返回该工单在 PROGRESS.md 中的最后状态（TODO 或 REOPENED）。
6. 若任一文件不存在：tickets 返回空数组，note 写明缺哪个文件。
返回 {tickets, note}。`
}

function branchPrompt(t, wt) {
  return `在 ${ROOT} 为工单 #${t.no} 建独立 worktree。只做这一件事。

目标 worktree：${wt}
目标分支：feat/${t.no}-${t.slug}

先看状态，再动手：
1. git -C ${ROOT} worktree list --porcelain
2. git -C ${ROOT} branch --list "feat/${t.no}-${t.slug}"
3. git -C ${ROOT} status --porcelain

分支处理：
- ${wt} 已存在且已检出该分支 → 直接成功。
- 分支存在、且没有被任何 worktree 检出 → git -C ${ROOT} worktree add "${wt}" "feat/${t.no}-${t.slug}"
- 分支不存在 → git -C ${ROOT} worktree add "${wt}" -b "feat/${t.no}-${t.slug}" main
- 分支已被 ${ROOT} 主工作区检出 → 不要 stash、不要 checkout、不要提交、不要删除分支。返回 ok:false，raw 写明原因并附 git status --porcelain 原文。

禁止：push、合并、删除分支、改动主工作区里未提交的文件。
返回 {ok, paths: [实际存在且可用的路径], raw: 关键命令的原始输出}。`
}

function base(s) {
  return `工作根：${ROOT}
工单：#${s.no} ${s.title}（slug: ${s.slug}）
工作树：${s.wt}

开工前先读 ${ROOT}/CLAUDE.md 并严格遵守。术语只使用 ${ROOT}/docs/glossary.md 已登记的词。
不要 commit 到 main，不要 push。`
}

function surveyPrompt(s) {
  return `${base(s)}

任务：只读调研，不改任何文件，确定本工单的实现白名单。

必读：
- ${ROOT}/docs/glossary.md
- ${ROOT}/docs/spec-infra.md 的 §1.3 与 §2
- ${ROOT}/docs/DECISIONS.md 中与本题相关的条目（至少看 D-003 / D-021 / D-022 / D-080 / D-082）
- ${ROOT}/BACKLOG.json 里本题的 verify（白名单必须覆盖该命令涉及的实现与测试文件）
- 查看 ${s.wt} 现有文件，避免重复创建

约束：
- files 是相对 ${s.wt} 的路径，最多 5 个。超过 5 个说明工单该拆：给出最小可验收集合，并在 risks 里写明"需拆分"。
- files 不许包含 .git/、runs/、.se/、node_modules/ 下的路径。
- docSections 写"文件名 §章节"形式的必读清单。
- risks 写 2-4 条本工单最可能踩的坑。
返回 {files, docSections, risks}。`
}

function implPrompt(s) {
  return `${base(s)}

任务：在工作树 ${s.wt} 内实现工单 #${s.no} ${s.title}。

只许改动以下白名单文件（新增文件也算改动，路径同样必须落在白名单里）：
${s.files.map((f) => '  - ' + f).join('\n')}

必读章节：${s.docSections.join('；') || '（无）'}
风险提示：${s.risks.join('；') || '（无）'}

铁律：
- 需要白名单外的文件 → 不改，在 summary 里说明缺什么。
- 不许改测试断言让它变绿；不许 # type: ignore 让 mypy 闭嘴。
- 没有测试的代码不算写完；测试只 import 包根公开入口，不 import _internal/。
- 公开符号只放包根 __init__.py。
返回 {changed: [相对 ${s.wt} 的路径], summary: 一句话说明做了什么}。`
}

function gatePrompt(s) {
  return `${base(s)}

任务：在 ${s.wt} 原样执行本工单的验收命令：
  ${s.verify}

白名单（只许这些文件发生变化）：
${s.files.map((f) => '  - ' + f).join('\n')}

步骤：
1. 工作目录设为 ${s.wt}。
2. 先看 git -C ${s.wt} status --porcelain；若出现白名单外路径，不要提交，直接返回 passed:false，raw 写明越界文件。
3. 原样跑上面的命令。不许改命令、不许加 -k 跳过、不许改断言、不许加 type: ignore。
4. 若通过且无越界：git -C ${s.wt} add -A；有暂存改动则 git -C ${s.wt} commit -m "feat(${s.no}-${s.slug}): ${s.title}"。
5. commit 字段：git -C ${s.wt} rev-list --count main..HEAD 大于 0 时给 git -C ${s.wt} rev-parse --short HEAD；否则空字符串。
6. raw 始终放命令原始输出的最后 30 行以内（成功也放），不要总结、不要改写。
返回 {passed, command: 实际执行的完整命令, raw, commit}。`
}

function fixPrompt(s, raw, attempt) {
  return `${base(s)}

门禁失败，第 ${attempt} 次修复（最多 ${MAX_FIXES} 次）。验收命令：${s.verify}

原始报错（最后 30 行）：
---8<---
${raw}
---8<---

只许改白名单文件：
${s.files.map((f) => '  - ' + f).join('\n')}

不许改测试断言、不许 # type: ignore、不许修改验收命令、不许跳过失败用例。
若根因在白名单外，不要改；fixed:false 并在 summary 说明。
返回 {fixed, summary}。`
}

function reviewFixPrompt(s, blocking, attempt) {
  return `${base(s)}

审查提出以下 blocking 问题，第 ${attempt} 轮自动修复（最多 ${MAX_REVIEW_FIXES} 轮）：
${blocking.map((i) => `  - [${i.lens}] ${i.where}：${i.what}`).join('\n')}

在 ${s.wt} 修复，只许改白名单文件：
${s.files.map((f) => '  - ' + f).join('\n')}

不许改测试断言、不许 # type: ignore、不许修改验收命令、不许跳过失败用例。
修完不用自己跑命令，门禁会重跑。
若根因在白名单外，不要改；fixed:false 并在 summary 说明。
返回 {fixed, summary}。`
}

const LENSES = [
  {
    key: '隐患',
    title: '三个月后会炸的隐患',
    brief:
      '只找延迟爆发的问题：未处理的错误分支、静默吞异常、Windows/Linux 路径与编码假设、资源泄漏（文件/进程/端口）、缺超时、可变默认参数、依赖隐式顺序、并发竞态。',
  },
  {
    key: '测试',
    title: '测试是否真的存在且只打包根',
    brief:
      '新代码有没有对应测试；测试是否只 import 包根公开入口（不 import _internal/）；断言是否真在验证行为而不是复述实现；验收命令是否真的覆盖了新文件。',
  },
  {
    key: '术语',
    title: '术语与模块边界',
    brief:
      '代码/文档里出现的概念是否都在 docs/glossary.md 登记；有没有自造词；公开符号是否只在包根 __init__.py；目录与模块是否符合 docs/spec-infra.md §2 的树。',
  },
  {
    key: '验收',
    title: 'verify 是否真的覆盖 acceptance',
    brief:
      '你要判断 tools/verify/ticket_<n>.py 是否真的覆盖了 BACKLOG 里这张票的 acceptance。三个必查项：\n(a) 脚本的 import 与调用链是否真的经过 acceptance 描述的那个入口，而不是自己另造一个对象；\n(b) 把被验收的实现临时改坏，脚本会不会失败；\n(c) acceptance 的每一条可观察结果，脚本里哪一行产生它。\n任何一条做不到，输出 BLOCKING，不要通过。',
  },
]

function reviewPrompt(s, lens) {
  return `${base(s)}

任务：只读审查，不许修改任何文件。

先看改动：
  git -C ${s.wt} diff main...HEAD
必要时看 git -C ${s.wt} status 与相关文件全文。

审查视角：${lens.title}
${lens.brief}

只报能落到具体位置的问题，不报空泛建议。每条问题给 where（file:line）与 what（一句话说明会怎样坏），并必须标 severity：
- blocking：会让验收失败、状态/数据出错、违反 spec、Windows 上必炸；本轮必须修。
- nit：命名、注释、可读性、可选改进；不影响验收。
不要把所有问题都标 blocking；拿不准时标 nit 并在 what 里说明。
没有真问题就返回空数组。返回 {issues: [{where, what, severity}]}。`
}

function ledgerPrompt(tickets, aborted) {
  const payload = tickets.map((s) => ({
    no: s.no,
    title: s.title,
    slug: s.slug,
    branch: `feat/${s.no}-${s.slug}`,
    worktree: s.wt,
    status: s.status,
    evidence: s.evidence,
    failedAt: s.failedAt || '',
    reason: s.reason || '',
    gateCommand: s.gate ? s.gate.command : '',
    gateRaw: s.gate ? s.gate.raw : '',
    commit: s.gate ? s.gate.commit : '',
    fixes: s.fixes || 0,
    reviewMissing: !!s.reviewsMissing,
    blockingIssues: s.blockingIssues || [],
    nitIssues: s.nitIssues || [],
    reviewRounds: s.reviewRounds || 0,
    fixedIssues: s.fixedIssues || [],
    risks: s.risks || [],
    summary: s.summary || '',
  }))

  return `你是本轮唯一记账 agent。先读这四个文件再写：
- ${ROOT}/PROGRESS.md
- ${ROOT}/DEVLOG.md
- ${ROOT}/BLOCKED.md
- ${ROOT}/QUESTIONS.md

日期用系统当前日期（跑 date 命令取），不许凭记忆写日期。

写入规则：
1. PROGRESS.md：只追加行，不改历史行。
   - 每张工单追加一行：| no | 状态 | 分支 | 证据 |
   - 状态用下面给的 status，不得改动、不得升级。
   - 证据列原样使用下面给的 evidence；为空时写「-」。
2. DEVLOG.md：每张工单追加一节，≤15 行。必须含：交付 / 验证（门禁原文摘要）/ 范围外。
   - 若有 fixedIssues：写「审查修复 N 轮，处理 M 条 blocking」。
   - 若有 nitIssues：逐条列出（最多 10 条，超出写「另有 N 条」）；nit 只写这里，不写 QUESTIONS.md。
   - 不编造验证输出。
3. BLOCKED.md：status 为 BLOCKED 的工单追加一节：现象 / 三种试法 / 每种原始报错 / 判断的原因。只写 blockingIssues，不写 nit。没有三种试法就写实际做过的，别编。
4. QUESTIONS.md：仅当 blockingIssues 非空或 reviewMissing 为 true 时追加一条：我在哪 / 卡在哪 / 倾向哪个 / 为何不自己定。审查问题要标明视角。只有 nit 的工单不要写 QUESTIONS.md。
5. 不要改 BACKLOG.json、CLAUDE.md、docs/ 下任何文件。

本轮结果：
${JSON.stringify({ aborted, tickets: payload }, null, 2)}

返回 {updated: [实际写过的文件路径], note}。`
}

// ---------- pipeline stages ----------

async function stageBranch(t) {
    const wt = `${worktrees}/${t.no}`
    const r = await agent(branchPrompt(t, wt), {
      label: `#${t.no} 建分支`,
      phase: `#${t.no} 建分支`,
      schema: BRANCH_SCHEMA,
    })
    if (!r) {
      return { ...t, wt, failedAt: '建分支', nullStage: true, reason: '建分支 agent 返回 null' }
    }
    if (!r.ok) {
      return { ...t, wt, failedAt: '建分支', reason: trimRaw(r.raw) || '建分支失败且无输出' }
    }
    return { ...t, wt, branchPaths: r.paths }
  }

  async function stageSurvey(s) {
    if (s.failedAt) return s
    const r = await agent(surveyPrompt(s), {
      label: `#${s.no} 调研`,
      phase: `#${s.no} 调研`,
      schema: SURVEY_SCHEMA,
    })
    if (!r) {
      return { ...s, failedAt: '调研', nullStage: true, reason: '调研 agent 返回 null' }
    }
    if (!r.files || r.files.length === 0) {
      return { ...s, failedAt: '调研', reason: '调研未给出白名单' }
    }
    return { ...s, files: r.files, docSections: r.docSections || [], risks: r.risks || [] }
  }

  async function stageImpl(s) {
    if (s.failedAt) return s
    const r = await agent(implPrompt(s), {
      label: `#${s.no} 实现`,
      phase: `#${s.no} 实现`,
      schema: IMPL_SCHEMA,
    })
    if (!r) {
      return { ...s, failedAt: '实现', nullStage: true, reason: '实现 agent 返回 null' }
    }
    const changed = r.changed || []
    const outside = changed.filter((f) => !isAllowed(s.files, f, s.wt))
    if (outside.length > 0) {
      return { ...s, failedAt: '实现', reason: '改动越出白名单：' + outside.join(', ') }
    }
    return { ...s, changed, summary: r.summary || '' }
  }

  async function runGate(s) {
    return agent(gatePrompt(s), {
      label: `#${s.no} 门禁`,
      phase: `#${s.no} 门禁`,
      schema: GATE_SCHEMA,
    })
  }

  async function runGateWithFixes(s) {
    let gate = await runGate(s)
    if (!gate) {
      return { ...s, failedAt: '门禁', nullStage: true, reason: '门禁 agent 返回 null' }
    }

    let fixes = 0
    while (!gate.passed && fixes < MAX_FIXES) {
      fixes += 1
      const fix = await agent(fixPrompt(s, trimRaw(gate.raw), fixes), {
        label: `#${s.no} 修复${fixes}`,
        phase: `#${s.no} 门禁`,
        schema: FIX_SCHEMA,
      })
      if (!fix) {
        return {
          ...s,
          failedAt: '门禁',
          nullStage: true,
          reason: `第 ${fixes} 次修复 agent 返回 null`,
          fixes: (s.fixes || 0) + fixes,
        }
      }
      gate = await runGate(s)
      if (!gate) {
        return {
          ...s,
          failedAt: '门禁',
          nullStage: true,
          reason: '重跑门禁 agent 返回 null',
          fixes: (s.fixes || 0) + fixes,
        }
      }
    }

    const raw = trimRaw(gate.raw)
    if (!gate.passed) {
      return {
        ...s,
        failedAt: '门禁',
        reason: raw || '验收命令失败且无输出',
        fixes: (s.fixes || 0) + fixes,
      }
    }
    return {
      ...s,
      gate: { ...gate, raw, commit: gate.commit || '' },
      fixes: (s.fixes || 0) + fixes,
    }
  }

  async function stageGate(s) {
    if (s.failedAt) return s
    return runGateWithFixes(s)
  }

  async function runReviewRound(s) {
    const reviews = await parallel(
      LENSES.map((lens) => () =>
        agent(reviewPrompt(s, lens), {
          label: `#${s.no} 审查·${lens.key}`,
          phase: `#${s.no} 审查`,
          schema: ISSUES_SCHEMA,
        })
      )
    )

    const reviewsMissing = reviews.filter(Boolean).length !== LENSES.length
    const issues = []
    reviews.forEach((r, idx) => {
      if (!r) return
      const lens = LENSES[idx]
      ;(r.issues || []).forEach((i) => {
        issues.push({
          lens: lens ? lens.key : '未知',
          where: i.where,
          what: i.what,
          severity: i.severity === 'nit' ? 'nit' : 'blocking',
        })
      })
    })
    return { reviewsMissing, issues }
  }

  async function stageReview(s) {
    if (s.failedAt) return s

    let round = await runReviewRound(s)
    let reviewRounds = 0
    const fixedIssues = []
    let current = s

    if (round.reviewsMissing) {
      return {
        ...current,
        reviewsMissing: true,
        blockingIssues: [],
        nitIssues: [],
        issues: round.issues,
        reviewRounds,
        fixedIssues,
      }
    }

    let parts = splitIssues(round.issues)

    while (parts.blocking.length > 0 && reviewRounds < MAX_REVIEW_FIXES) {
      reviewRounds += 1
      const blocking = parts.blocking
      blocking.forEach((i) => {
        fixedIssues.push({
          round: reviewRounds,
          lens: i.lens,
          where: i.where,
          what: i.what,
        })
      })

      const fix = await agent(reviewFixPrompt(current, blocking, reviewRounds), {
        label: `#${current.no} 审查修复${reviewRounds}`,
        phase: `#${current.no} 审查`,
        schema: FIX_SCHEMA,
      })
      if (!fix) {
        return {
          ...current,
          failedAt: '审查修复',
          nullStage: true,
          reason: `第 ${reviewRounds} 轮审查修复 agent 返回 null`,
          blockingIssues: blocking,
          nitIssues: parts.nit,
          issues: round.issues,
          reviewRounds,
          fixedIssues,
        }
      }

      current = await runGateWithFixes(current)
      if (current.failedAt) {
        return {
          ...current,
          blockingIssues: blocking,
          nitIssues: parts.nit,
          issues: round.issues,
          reviewRounds,
          fixedIssues,
        }
      }

      round = await runReviewRound(current)
      if (round.reviewsMissing) {
        return {
          ...current,
          reviewsMissing: true,
          blockingIssues: [],
          nitIssues: [],
          issues: round.issues,
          reviewRounds,
          fixedIssues,
        }
      }
      parts = splitIssues(round.issues)
    }

    return {
      ...current,
      reviewsMissing: false,
      blockingIssues: parts.blocking,
      nitIssues: parts.nit,
      issues: round.issues,
      reviewRounds,
      fixedIssues,
    }
  }

  phase('挑单')
  log(`工作根：${ROOT}`)

  const picked = await agent(pickPrompt(), { label: '挑单', schema: PICK_SCHEMA })
  if (!picked) {
    log('挑单 agent 返回 null，本轮中止')
    return { aborted: true, note: '挑单返回 null' }
  }

  // REOPENED 优先于 TODO：重开的票带已知缺陷，先修；同状态内按工单号升序。
  const statusRank = (item) =>
    String(item.status || '').toUpperCase() === 'REOPENED' ? 0 : 1
  const tickets = (picked.tickets || [])
    .slice()
    .sort(
      (a, b) =>
        statusRank(a) - statusRank(b) ||
        String(a.no).localeCompare(String(b.no), undefined, { numeric: true })
    )
    .slice(0, MAX_TICKETS)
  if (tickets.length === 0) {
    log(picked.note || '无可做工单')
    return { note: picked.note || '无可做工单', picked: [] }
  }

  log(`本轮工单：${tickets.map((t) => '#' + t.no).join('、')}`)

  const rawResults = await pipeline(
    tickets,
    stageBranch,
    stageSurvey,
    stageImpl,
    stageGate,
    stageReview
  )

  const byNo = new Map()
  for (let i = 0; i < tickets.length; i += 1) {
    const r = rawResults[i]
    if (r && typeof r === 'object' && r.no != null) {
      byNo.set(r.no, r)
    }
  }

  const finalized = tickets.map((t) => {
    const r = byNo.get(t.no)
    if (!r) {
      return finalize({
        ...t,
        wt: `${worktrees}/${t.no}`,
        failedAt: '流水线',
        nullStage: true,
        reason: '该工单的 pipeline 阶段抛错被丢弃',
      })
    }
    return finalize(r)
  })

  const nullCount = finalized.filter((s) => s.nullStage).length
  const aborted = nullCount > 2
  if (aborted) {
    log(`有 ${nullCount} 张工单出现 null 阶段，按契约本轮不再重试`)
  }

  phase('记账')
  const ledger = await agent(ledgerPrompt(finalized, aborted), {
    label: '记账',
    schema: LEDGER_SCHEMA,
  })
  if (!ledger) {
    log('记账 agent 返回 null：PROGRESS / DEVLOG 未更新，下一轮会重复挑单')
  }

  return {
    aborted,
    tickets: finalized.map((s) => ({
      no: s.no,
      status: s.status,
      branch: `feat/${s.no}-${s.slug}`,
      evidence: s.evidence,
      blocking: (s.blockingIssues || []).length,
      nit: (s.nitIssues || []).length,
      reviewRounds: s.reviewRounds || 0,
    })),
    ledger: ledger ? ledger.updated : null,
  }
