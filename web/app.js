const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
// detail 可能是对象（{code,message}）也可能是字符串（405/404 的 "Method Not Allowed"）
const ERR_CN = {
  REQUESTER_UNAUTHORIZED: '调用方未授权',
  EXPERT_NOT_ALLOWED: '该专家不在调用方授权范围内',
  PROJECT_NOT_ALLOWED: '项目不在授权范围内',
  EXPERT_NOT_IN_STAFFING: '该专家不在项目的在岗名册中',
  STAGE_NOT_ALLOWED: '该环节不在授权范围',
  POSITION_REQUIRED: '本次调用缺少岗位',
  POSITION_UNKNOWN: '岗位卡不存在',
  POSITION_EXPERT_MISMATCH: '岗位与专家不匹配',
  POSITION_DEPT_MISMATCH: '岗位与部门不匹配',
  EXPERT_CARD_MISSING: '专家卡不存在',
  QUESTION_REQUIRED: '缺少问题内容',
  RUN_ID_CONFLICT: '编号冲突：该编号已被不同内容占用',
  RUN_ID_MISMATCH: '流程编号格式不合法',
  RUN_ID_UNKNOWN: '流程或请求编号不存在',
  FLOW_CLOSED: '流程已结案',
  STEP_UNKNOWN: '步骤不存在',
  ALREADY_DISPATCHED: '该步骤已派过单',
  STEP_NOT_READY: '该步骤尚未轮到',
  STEP_NOT_DONE: '该步骤尚未完成',
  EXPERT_NO_MODEL: '该专家不接派单',
  DISPATCH_FAILED: '派单失败',
  EXPERT_SERVICE_UNAVAILABLE: '专家服务不可用',
  AUTHORIZATION_REQUIRED: '缺少授权编号',
  REASON_REQUIRED: '请填写原因',
  NOTHING_TO_APPLY: '没有可应用的改动',
  RULES_INVALID: '规则校验未通过',
  LIMITS_INVALID: '阈值校验未通过',
  FINDING_INCOMPLETE: '结论单内容不完整',
  CONFIDENCE_OUT_OF_RANGE: '置信度超出 0 到 1',
  MODEL_ERROR: '模型调用失败',
  GATE_MIN_INTERVAL: '调用间隔过短，已被规则拦截',
  GATE_CALL_RATE: '调用次数超限，已被规则拦截',
  GATE_TOKEN_BUDGET: 'token 预算超限，已被规则拦截',
  GATE_SOFT_TOKEN: 'token 用量进入预警区间',
  GATE_REPEAT: '同一问题重复派单过多，已被规则拦截',
  GATE_BREAKER: '专家处于熔断状态，已被规则拦截',
  GATE_BLOCKED: '已被规则拦截',
  PROJECT_NOT_FOUND: '项目不存在',
  EXPERT_NOT_FOUND: '专家不存在',
  EXPERT_BORROWED: '该专家归属其他项目，不能借用',
  EXPERT_NOT_REGISTERED: '该专家未在注册表登记',
  EXPERT_ID_INVALID: '专家编号不合法',
  EXPERT_ID_REQUIRED: '缺少专家编号',
  DEPT_NOT_FOUND: '部门在岗卡不存在',
  IS_MINISTER: '该人员已是部长，不能作为专家',
  WRITE_FAILED: '写入失败',
  DELETE_FAILED: '删除失败',
  ASSET_EXISTS: '同名资产已存在',
  ASSET_NOT_FOUND: '资产不存在',
  ASSET_IN_USE: '资产仍被引用，不能删除',
  ASSET_ID_REQUIRED: '缺少资产编号',
  VALIDATION_FAILED: '校验未通过',
  CONFIRM_REQUIRED: '缺少确认口令',
  LOCAL_CHANGES: '本地有未提交改动，无法自动更新',
  UPDATE_FAILED: '更新失败',
  DEPT_ID_INVALID: '部门编号不合法',
  PROJECT_ID_INVALID: '项目编号不合法',
  PROJECT_ID_MISMATCH: '项目编号不合法',
  CHANNEL_NOT_REGISTERED: '通道未登记',
  SEAT_CONFLICT: '部长与专家座位冲突',
  EXPERT_SERVICE_ERROR: '专家服务出错',
};
function errText(d) {
  if (!d) return '操作失败';
  if (typeof d === 'string') return ERR_CN[d] || d;
  let cur = d, code = '', msg = '';
  for (let i = 0; i < 6 && cur && typeof cur === 'object'; i++) {
    if (cur.code) code = cur.code;
    if (cur.message && cur.message !== cur.code && typeof cur.message === 'string') msg = cur.message;
    cur = cur.detail;
  }
  if (msg) return code && code !== 'DISPATCH_FAILED' && ERR_CN[code] && msg === code ? ERR_CN[code] : msg;
  if (code) return ERR_CN[code] || code;
  if (d.error) return String(d.error);
  return '操作失败';
}
const VERDICT_TONE = { '通过': 'done', '不通过': 'danger', '需人工复核': 'warn', '依据不足': 'off' };
function splitVerdict(text) {
  const raw = String(text || '');
  const m = raw.match(/^\s*(?:【结论】\s*)?(?:判定\s*[:：]\s*)?(通过|不通过|需人工复核|依据不足)\s*[：:，,。.\-—]?\s*/);
  if (!m) return { verdict: '', body: raw };
  return { verdict: m[1], body: raw.slice(m[0].length) || raw };
}
function evidenceLines(list) {
  return (list || []).map((e) => String(e ?? '').replace(/^\s*\d+[.、)]\s*/, '').trim()).filter(Boolean);
}
const CTX_LABEL = {
  article_id: '文章编号', generation_run_id: '生成版本', script_id: '脚本编号', draft_id: '草稿编号',
  state: '当前状态', upstream: '上游结论', nav: '净值', baseline: '基线', metrics: '效果记录',
  profile: '账号画像', candidates: '候选选题', payload: '任务载荷', gate_checks: '机器闸门结果',
  recent_topics: '最近选题', tuning: '调优配置', window_days: '统计窗口天数',
};
function enrichEvidence(list, context) {
  const ctx = context || {};
  return evidenceLines(list).map((line) => {
    const m = /^context\.([A-Za-z0-9_]+)\s*已提供$/.exec(line);
    if (!m) return line;
    const key = m[1];
    const label = CTX_LABEL[key] || key;
    if (!(key in ctx) || ctx[key] === null || ctx[key] === undefined || ctx[key] === '') {
      return `${label}：上下文中没有记录具体内容`;
    }
    const val = ctx[key];
    const text = (typeof val === 'object') ? JSON.stringify(val) : String(val);
    return `${label}：${text.length > 100 ? text.slice(0, 97) + '…' : text}`;
  });
}
const api = (url, options) => fetch(url, options).then((r) => r.json());
// 只读接口轻量缓存：切 tab 时定义层数据（目录/SOP/资产/模型）不必每次重拉。
// 只缓存纯 GET；任何写操作（post/send/fetch POST）都会整体清掉。
const getCache = new Map();
function cachedApi(url, ttl = 15000) {
  const hit = getCache.get(url);
  if (hit && Date.now() - hit.at < ttl) return Promise.resolve(hit.value);
  return api(url).then((v) => { getCache.set(url, { at: Date.now(), value: v }); return v; });
}
function clearApiCache() { getCache.clear(); }
const post = (url, body) => api(url, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
}).then((v) => { clearApiCache(); return v; });
const send = (url, method, body) => api(url, {
  method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
}).then((v) => { clearApiCache(); return v; });

let projectId = null;
let currentTab = 'overview';
let currentProject = null;
let projectsCache = [];
let catalogCache = null;
function expertCnName(id) {
  const hit = (catalogCache?.experts || []).find((e) => e.id === id);
  return hit && hit.name ? hit.name : id;
}
function sopNameOf(id) {
  const hit = (sopsCache || []).find((s) => s.id === id || (id || '').startsWith(s.id.split('@')[0]));
  return hit ? hit.name : (id || '');
}
function flowDisplayTitle(f) {
  return (f && (f.title || sopNameOf(f.sop_id))) || (f && f.run_id) || '流程';
}
function chosenStepExpert(f, s) {
  return flowExpertPick[`${f.run_id}:${s.step}`] || s.expert;
}
function flowContextSummary(f) {
  const c = (f && f.context) || {};
  const parts = [];
  if (c.article_id) {
    let ver = '';
    const m = /-v(\d+)$/.exec(String(c.generation_run_id || c.script_id || ''));
    if (m) ver = `第 ${m[1]} 版`;
    parts.push(`文章 ${c.article_id}${ver ? ` · ${ver}` : ''}`);
  } else if (c.generation_run_id) {
    const m = /^(.+)-v(\d+)$/.exec(String(c.generation_run_id));
    parts.push(m ? `任务 ${m[1]} · 第 ${m[2]} 版` : `任务 ${c.generation_run_id}`);
  }
  if (c.state) parts.push(String(c.state));
  if (c.nav !== undefined && c.nav !== null && c.nav !== '') parts.push(`净值 ${c.nav}`);
  if (c.baseline !== undefined && c.baseline !== null && c.baseline !== '') parts.push(`基线 ${c.baseline}`);
  if (!parts.length) {
    const keys = Object.keys(c).filter((k) => k !== 'upstream');
    if (keys.length) parts.push(`共 ${keys.length} 项上下文`);
  }
  return parts.join(' · ');
}
let sopsCache = null;
let assetsCache = null;
let activeFlowId = null;
let activeFlow = null;
let flowFilter = 'all';
let flowExpertPick = {};
let staffFilter = { q: '', role: 'all', status: 'all', retired: false };
let staffRows = [];
let staffDeptData = [];
let staffIds = new Set();
let staffDeptById = {};
let staffIdsLoaded = false;
let assetKind = 'expert';
let pendingExpert = null;
let assessmentCache = {};

// 部门清单的真源是 07-assets/registry/departments.yaml，由 /api/catalog 下发。
// 这里只是首屏加载前的占位，applyDeptDefs() 会用服务端那份覆盖它。
// 以前这几个常量各自写死：改一处漏两处，页面上就出现英文 id 和空部门。
let DEPT_NAME = { gm: '总经办', general: '综合部', market: '市场部', product: '产品部', rd: '研发部' };
let DEPT_KEYS = ['gm', 'general', 'market', 'product', 'rd'];
let DEPT_ROLE = {
  gm: '统筹 · 决策支持', general: '行政 · 综合保障', market: '市场 · 客户拓展',
  product: '产品 · 需求定义', rd: '研发 · 技术交付',
};
// 部门浅色底：用现有语义 token，深浅主题自动跟随。未知部门按顺序取色，不至于没底色。
const DEPT_TONES = [
  ['--accent-bg', '--accent'], ['--info-bg', '--info'], ['--warning-bg', '--warning'],
  ['--purple-bg', '--purple'], ['--success-bg', '--success'],
];
const DEPT_TONE = {
  gm: DEPT_TONES[0], general: DEPT_TONES[1], market: DEPT_TONES[2],
  product: DEPT_TONES[3], rd: DEPT_TONES[4],
};
const deptTone = (id, i = 0) => DEPT_TONE[id] || DEPT_TONES[i % DEPT_TONES.length];
// 部门固定部长：读 departments.yaml 的 minister 字段，由 /api/catalog 下发。
// 新建项目默认接入这一位；设置部长时只给这一位，其他专家过滤掉。
let DEPT_FIXED_MINISTER = {};

function applyDeptDefs(defs) {
  if (!Array.isArray(defs) || !defs.length) return;
  const rows = defs.filter((d) => d && d.id).map((d) => ({
    id: String(d.id), name: String(d.name || d.id), role: String(d.role || ''),
    minister: String(d.minister || ''),
  }));
  if (!rows.length) return;
  DEPT_KEYS = rows.map((d) => d.id);
  DEPT_NAME = {};
  DEPT_ROLE = {};
  DEPT_FIXED_MINISTER = {};
  rows.forEach((d) => {
    DEPT_NAME[d.id] = d.name;
    DEPT_ROLE[d.id] = d.role;
    if (d.minister) DEPT_FIXED_MINISTER[d.id] = d.minister;
  });
}
const KIND_NAME = { expert: '专家', skill: '技能', memory: '记忆', sop: 'SOP', tool: 'tool' };
const KIND_ICON = { expert: '◈', skill: '◐', memory: '▤', sop: '≡', tool: '⌘' };
const STATUS_TEXT = { busy: '任务中', idle: '空闲', off: '休息' };
const OPERATOR = 'Owner';

const ICON = { overview: '▦', staff: '♟', flows: '⇄', assets: '◫', models: '◈', gates: '⛭', automation: '◷', investigations: '⌕', tasks: '✓', audit: '⛨', settings: '⚙' };

function fmtNum(n) {
  const v = Number(n) || 0;
  return v >= 10000 ? `${(v / 1000).toFixed(0)}k` : String(v);
}

function statCard(label, value, unit, cls, icon) {
  return `<div class="stat ${cls || ''}"><div class="s-top"><span class="s-label">${esc(label)}</span>${icon ? `<span class="s-ico">${icon}</span>` : ''}</div><b><span class="b-val">${esc(value)}</span>${unit ? `<span class="unit">${esc(unit)}</span>` : ''}</b></div>`;
}

function dutyCard() {
  return `<div class="duty-grid">
    <div class="duty-box minister"><div class="role">部长 · 管人</div><p>排班 · 上岗 · 考核 · 要人</p><p class="limit">不接具体任务</p></div>
    <div class="duty-box expert"><div class="role">专家 · 做事</div><p>交付 · 自检</p><p class="limit">不给自己排班</p></div>
  </div><p class="hint" style="margin-top:10px">同一人不能同时担任部长和专家，一个任务只归一位专家</p>`;
}

function kpiGrid(k) {
  const items = [
    ['交付', k.delivered], ['调用', k.calls], ['今日', k.today_calls], ['token', fmtNum(k.tokens)],
    ['置信度', k.confidence == null ? '未采集' : k.confidence.toFixed(2)],
    ['采纳率', k.adoption == null ? '未采集' : `${k.adoption}%`],
    ['命中率', k.hit_rate == null ? '未采集' : `${k.hit_rate}%`],
  ];
  return `<div class="kpi-grid">${items.map(([label, value]) => `<div class="kpi-item"><span class="k-label">${esc(label)}</span><span class="k-value">${esc(value)}</span></div>`).join('')}</div>`;
}

function navHtml(busyCount, taskCount) {
  const groups = [
    ['工作台', [
      ['overview', '概览', ''],
      ['staff', '在岗专家', currentProject ? String(sumStaff()) : ''],
      ['flows', '流程台', currentFlowRunning() ? String(currentFlowRunning()) : ''],
      ['assets', '资产库', ''],
      ['models', '模型', ''],
    ]],
    ['运行', [
      ['gates', '规则', window.__gateBlocked ? String(window.__gateBlocked) : ''],
      ['automation', '自动化', ''],
      ['investigations', '调研', ''],
      ['tasks', '任务', taskCount ? String(taskCount) : ''],
      ['audit', '例外', busyCount ? String(busyCount) : ''],
    ]],
    ['设置', [
      ['settings', '常规与版本', ''],
    ]],
  ];
  return groups.map(([cap, items]) => `<div class="nav-group"><p class="nav-cap">${cap}</p>${items.map(([id, label, count]) => `
    <button class="nav-item ${id === currentTab ? 'on' : ''}" data-nav="${id}">
      <span class="ni-ico">${ICON[id]}</span><span class="ni-label">${label}</span>
      ${count ? `<span class="ni-count ${id === 'tasks' || id === 'flows' ? 'alert' : ''}">${count}</span>` : ''}
    </button>`).join('')}</div>`).join('');
}

function sumStaff() {
  if (!currentProject) return 0;
  return currentProject.summary.staff;
}
function currentFlowRunning() {
  return window.__flowBusy || 0;
}

function renderNav() {
  const box = $('nav');
  if (!box) return;
  box.innerHTML = navHtml(currentProject ? currentProject.summary.busy : 0, window.__taskPending || 0);
  box.querySelectorAll('[data-nav]').forEach((b) => b.addEventListener('click', () => {
    currentTab = b.dataset.nav;
    try { history.replaceState(null, '', `#${currentTab}`); } catch (e) {}
    renderNav();
    renderProject();
  }));
  renderTabbar();
}

/* ---------- 底部页签（仅窄屏可见） ----------
 * 四个日常入口常驻底部，其余页签走“更多”开抽屉——抽屉里本来就有完整导航，
 * 不重复实现一套。只在 mobile.css 加载时 display 生效，桌面端始终保持隐藏。
 * 计数与侧栏同源（同一批 window 变量），不额外请求。 */
const TABS = [['overview', '概览'], ['staff', '专家'], ['flows', '流程'], ['tasks', '任务']];

function tabbarHtml() {
  const counts = {
    staff: currentProject ? String(sumStaff()) : '',
    flows: currentFlowRunning() ? String(currentFlowRunning()) : '',
    tasks: window.__taskPending ? String(window.__taskPending) : '',
  };
  const items = TABS.map(([id, label]) => {
    const n = counts[id] || '';
    const alert = id === 'tasks' || id === 'flows';
    return `<button class="tab-item ${id === currentTab ? 'on' : ''}" data-tab="${id}" aria-label="${label}">
      <span class="ti-ico">${ICON[id]}${n ? `<i class="ti-count ${alert ? 'alert' : ''}">${n}</i>` : ''}</span>
      <span class="ti-label">${label}</span>
    </button>`;
  }).join('');
  // 当前页签不在底部四格里时，“更多”高亮，避免出现“哪个都没选中”的空状态
  const onMore = !TABS.some(([id]) => id === currentTab);
  const dot = window.__gateBlocked ? '<i class="ti-dot"></i>' : '';
  return `${items}<button class="tab-item more ${onMore ? 'on' : ''}" data-tab-more aria-label="更多页签">
    <span class="ti-ico">⋯${dot}</span><span class="ti-label">更多</span>
  </button>`;
}

function renderTabbar() {
  const bar = $('tabbar');
  if (!bar) return;
  bar.innerHTML = tabbarHtml();
  bar.querySelectorAll('[data-tab]').forEach((b) => b.addEventListener('click', () => {
    const id = b.dataset.tab;
    // 再点当前页签＝回到顶部，省一次上滑
    if (id === currentTab) { window.scrollTo({ top: 0, behavior: 'smooth' }); return; }
    currentTab = id;
    try { history.replaceState(null, '', `#${id}`); } catch (e) {}
    if (window.__aiNav) window.__aiNav.close();
    // 页签是全局入口：在二级页面（专家详情抽屉）里也能直接跳走，先把抽屉收掉，
    // 否则详情内容会停留在新页面上方，看起来像没跳。表单弹窗不算——那里有未提交的输入。
    if ($('drawer') && !$('drawer').hidden) hideStaffDrawer();
    renderNav();
    renderProject();
    window.scrollTo(0, 0);
  }));
  const more = bar.querySelector('[data-tab-more]');
  if (more) more.addEventListener('click', () => { if (window.__aiNav) window.__aiNav.open(); });
}

function renderSwitcher() {
  const p = projectsCache.find((x) => x.id === projectId);
  $('ps-name').textContent = p ? p.name : '选择项目';
  $('ps-sub').textContent = p ? `${p.staff} 位 · ${p.busy} 在任务` : '';
  $('ps-icon').textContent = p ? (p.name || '?').slice(0, 1) : '选';
}

function renderProjectMenu() {
  const menu = $('project-list');
  menu.innerHTML = projectsCache.map((p) => `<button class="pm-item ${p.id === projectId ? 'on' : ''}" data-project="${esc(p.id)}">
    <span class="pm-ico">${esc((p.name || '?').slice(0, 1))}</span>
    <span class="pm-meta"><span class="pm-name">${esc(p.name)}</span><span class="pm-sub">${p.staff} 位 · ${p.busy} 在任务</span></span>
    ${p.id === projectId ? '<span class="pm-check">✓</span>' : ''}
  </button>`).join('');
  menu.querySelectorAll('[data-project]').forEach((b) => b.addEventListener('click', () => {
    projectId = b.dataset.project;
    currentTab = 'overview';
    activeFlowId = null; activeFlow = null;
    menu.hidden = true;
    renderSwitcher();
    renderProject();
  }));
}

async function renderProject() {
  const pid = encodeURIComponent(projectId);
  // 项目基础信息 + 流程 + 任务三项并行；项目定义层用缓存，流程/任务要实时所以直连。
  const [p, flows, tasks] = await Promise.all([
    cachedApi(`/api/projects/${pid}`),
    api(`/api/projects/${pid}/flows`).catch(() => []),
    api(`/api/projects/${pid}/tasks`).catch(() => []),
  ]);
  if (p.detail && p.detail.code) { $('main').innerHTML = '<p class="empty-line">项目不存在</p>'; return; }
  currentProject = p;
  window.__flowBusy = flows.filter((f) => f.status === 'in_progress').length;
  window.__taskPending = tasks.filter((t) => t.status === 'in_progress' || t.status === 'review_pending').length;
  $('crumb-current').textContent = p.name;
  renderNav();

  const titles = {
    overview: ['概览', '项目运行全貌 · 用量、调用、进行中的流程与在岗情况'],
    staff: ['在岗专家', '部长管人、专家做事 · 每人职责、技能与 KPI'],
    flows: ['流程台', '多流程并发 · 人编排，每一步由人派发与推进'],
    assets: ['资产库', '专家 / 技能 / 记忆 / SOP / tool 分层清单'],
    models: ['模型管理', '中文名与关键参数 · 选默认、启停、给专家分配'],
    gates: ['规则', '频率、阈值、熔断与触发条件 · 阈值写进定义层 yaml 即时生效'],
    automation: ['自动化', 'SOP 定时任务 · 按 cron 到点自动新建流程，步骤仍由人在流程台派发与推进'],
    investigations: ['调研', '专家给出过什么结论、依据是什么、能不能用'],
    tasks: ['任务', '队列任务与状态流转、完成后的复核'],
    audit: ['例外', '谁在什么时候改了什么、是否经过授权'],
    settings: ['设置', '常规偏好与版本更新'],
  };
  const [title, desc] = titles[currentTab] || ['', ''];
  $('main').innerHTML = `
    <div class="page-head">
      <div class="page-icon">${ICON[currentTab] || '▦'}</div>
      <div class="ph-body"><h1>${esc(title)}</h1><p class="subtitle">${esc(desc)}</p></div>
    </div>
    <div id="tab-body"><p class="empty-line">加载中</p></div>`;
  await renderTab();
}

async function renderTab() {
  const map = {
    overview: renderOverview, staff: renderStaff, flows: renderFlows, assets: renderAssets,
    models: renderModels, gates: renderGates, automation: renderAutomations,
    investigations: renderInvestigations, tasks: renderTasks, audit: renderAudit,
    settings: renderSettings,
  };
  await (map[currentTab] || renderOverview)();
}

function gotoPage(tab) {
  if (!tab) return;
  currentTab = tab;
  try { history.replaceState(null, '', `#${tab}`); } catch (e) {}
  if ($('drawer') && !$('drawer').hidden) hideStaffDrawer();
  renderNav();
  renderProject();
  window.scrollTo(0, 0);
}

/* ---------- 概览（v2.1 视觉，数据全部真实；仅 .ov-v2 作用域） ---------- */
async function renderOverview() {
  const pid = encodeURIComponent(projectId);
  const p = currentProject;
  const [staff, flows, tasks, gates, investigations] = await Promise.all([
    cachedApi(`/api/projects/${pid}/staff`).catch(() => []),
    api(`/api/projects/${pid}/flows`).catch(() => []),
    api(`/api/projects/${pid}/tasks`).catch(() => []),
    api(`/api/projects/${pid}/gates`).catch(() => ({ experts: [], events: [], counts: {} })),
    api(`/api/projects/${pid}/investigations`).catch(() => []),
  ]);
  const members = staff.flatMap((d) => [d.minister, ...d.experts].filter(Boolean));
  const num = (v) => Number(v) || 0;
  const pct = (a, b) => b > 0 ? Math.round((a / b) * 100) : 0;
  const totalTokens = members.reduce((s, m) => s + num(m.kpi.tokens), 0);
  const totalCalls = members.reduce((s, m) => s + num(m.kpi.calls), 0);
  const running = flows.filter((f) => f.status === 'in_progress').length;
  const reviewPending = tasks.filter((t) => t.status === 'review_pending').length;
  const blocked = tasks.filter((t) => t.status === 'blocked').length;
  const doneTasks = tasks.filter((t) => t.status === 'completed').length;
  const gc = gates.counts || {};
  const breaker = num(gc.breaker), soft = num(gc.soft), gateBlocked = num(gc.blocked);

  // 焦点区：三类真实例外，从 tasks / gates 聚合；点开后进入对应的二级页面
  const focus = [
    ['待裁决任务', reviewPending ? `有 ${reviewPending} 项任务等待评审裁决` : '暂无待裁决任务', reviewPending, 'fi-rose', 'tasks'],
    ['阻塞任务', blocked ? `有 ${blocked} 项任务被阻塞，需处理后才能继续` : '暂无阻塞任务', blocked, 'fi-amber', 'tasks'],
    ['规则拦截与熔断', `累计拦截 ${gateBlocked} 次，当前 ${breaker} 位专家处于熔断状态`, gateBlocked + breaker, 'fi-violet', 'gates'],
  ].map(([k, d, v, cls, go]) => `<div class="focus-item ${cls}" data-goto="${go}" title="点击查看详情"><span class="fi-body"><span class="fi-k">${k}</span><span class="fi-d">${esc(d)}</span></span><b class="fi-v num">${v}</b></div>`).join('');
  const focusCount = reviewPending + blocked + gateBlocked + breaker;

  // 6 张 KPI：只用真实可算指标；无数据源的显示「—」而非编造
  const kpiData = [
    ['在岗专家', p.summary.staff, '位', '按在岗卡统计', 'c1', '♟', 'staff'],
    ['进行中流程', running, '条', '流程台实时统计', 'c2', '⇄', 'flows'],
    ['模型用量', fmtNum(totalTokens), '', '按专家调用累计', 'c4', '◈', 'staff'],
    ['待处理事项', reviewPending + blocked, '项', '待复核与阻塞合计', 'c7', '⚑', 'tasks'],
    ['待复核任务', reviewPending, '项', '需你裁决', 'c3', '⛭', 'tasks'],
    ['任务达成率', tasks.length ? pct(doneTasks, tasks.length) : '—', tasks.length ? '%' : '', '已完成 / 全部任务', 'c6', '✓', 'tasks'],
  ];
  const kpis = kpiData.map(([lab, val, unit, foot, cls, icon, go]) => `<div class="kpi" data-goto="${go}" title="点击查看详情"><div class="top"><span class="lab">${lab}</span><span class="ki ${cls}">${icon}</span></div>
    <div class="val num">${val}${unit ? `<small>${unit}</small>` : ''}</div><div class="foot">${foot}</div></div>`).join('');

  // 健康度：4 个真实可算维度，综合评分取均值
  const hRow = (name, a, b, color) => `<div class="hrow"><span class="hname">${name}</span><span class="hbar"><i style="width:${pct(a, b)}%;background:${color}"></i></span><span class="hval num">${pct(a, b)}</span></div>`;
  const dims = [
    hRow('任务达成', doneTasks, tasks.length, 'var(--accent)'),
    hRow('规则正常', members.length - breaker - soft, members.length, 'var(--info)'),
    hRow('在岗就绪', members.length - p.summary.busy, members.length, 'var(--purple)'),
    hRow('调用活跃', members.filter((m) => num(m.kpi.calls) > 0).length, members.length, 'var(--success)'),
  ].join('');
  const score = members.length && tasks.length ? Math.round([
    pct(doneTasks, tasks.length), pct(members.length - breaker - soft, members.length),
    pct(members.length - p.summary.busy, members.length), pct(members.filter((m) => num(m.kpi.calls) > 0).length, members.length),
  ].reduce((a, b) => a + b, 0) / 4) : null;
  const gaugeOffset = score == null ? 301.6 : Math.round(301.6 * (1 - score / 100) * 10) / 10;

  // 变数结论：真实调研记录；无则空态
  const findings = investigations.slice(0, 3).map((r) => {
    const ok = r.status === 'ok';
    const conf = r.confidence == null ? null : Math.round(Number(r.confidence) * 100);
    const confCls = conf == null ? '' : conf >= 80 ? 'good' : conf >= 60 ? 'mid' : 'low';
    const evCount = (r.evidence || []).length;
    const action = r.proposed_change && r.proposed_change.action ? String(r.proposed_change.action) : '';
    const at = String(r.created_at || '').slice(5, 16).replace('T', ' ');
    return `<div class="finding" data-goto="investigations" title="请求编号 ${esc(r.run_id)}"><span class="fm" style="background:${ok ? 'var(--success-bg)' : 'var(--warning-bg)'};color:${ok ? 'var(--success)' : 'var(--warning)'}">${ok ? '✓' : '!'}</span><div class="fb">
      <div class="ft">${esc(expertCnName(r.expert) || '未知专家')} <span class="sev ${ok ? 'minor' : 'major'}">${ok ? '正常' : '未成功'}</span></div>
      <p>${esc(r.conclusion || '（无结论）')}</p>
      ${action ? `<div class="meta"><span class="fa">建议动作：${esc(action)}</span></div>` : ''}
      </div>
      <div class="finding-side">
        <span class="fs"><i>置信度</i><b class="${confCls}">${conf == null ? '—' : conf + '%'}</b></span>
        <span class="fs"><i>核查要点</i><b>${evCount} 条</b></span>
        <span class="fs fs-time"><i>时间</i><b>${esc(at)}</b></span>
      </div></div>`;
  }).join('') || '<p class="empty-line">暂无调研结论。业务系统调用专家服务后，结论会显示在这里。</p>';

  // 并发流程：真实 flows
  const lanes = flows.slice(0, 5).map((f) => {
    const done = f.status === 'done';
    const total = num(f.total_steps), finished = num(f.done_steps);
    const width = total ? Math.round((finished / total) * 100) : (done ? 100 : 12);
    const statusText = done
      ? (total && finished === total ? '全部完成' : `已结案 · 完成 ${finished}/${total || '—'} 步`)
      : `已完成 ${finished}/${total || '—'} 步`;
    return `<div class="lane" data-goto="flows" title="流程编号 ${esc(f.run_id)}"><span class="lid">${esc(flowDisplayTitle(f))}</span><div class="lmain"><div class="lt"><b>${esc(flowContextSummary(f) || '点击查看流程')}</b><span class="num">${esc(statusText)}</span></div>
      <div class="track"><i style="width:${width}%;background:${done ? 'var(--success)' : 'var(--warning)'}"></i></div></div><span class="lwho">${esc(f.operator === 'Owner' ? '负责人' : (f.operator || (done ? '已完成' : '进行中')))}</span></div>`;
  }).join('') || '<p class="empty-line">还没有流程。到「流程台」新建一条。</p>';

  // Token 分配：真实 members，Top4 + 其余合并
  const sorted = [...members].sort((a, b) => num(b.kpi.tokens) - num(a.kpi.tokens));
  const top = sorted.slice(0, 4), rest = sorted.slice(4);
  const maxT = Math.max(num(top[0] && top[0].kpi.tokens), 1);
  const colors = ['var(--accent)', 'var(--info)', 'var(--purple)', 'var(--success)'];
  let allocation = top.map((m, i) => `<div class="alloc-row" data-goto="staff"><span class="an">${esc(m.name)}</span><span class="abar"><i style="width:${Math.round(num(m.kpi.tokens) / maxT * 100)}%;background:${colors[i]}"></i></span><span class="av num">${fmtNum(m.kpi.tokens)}</span></div>`).join('');
  if (rest.length) {
    const restSum = rest.reduce((s, m) => s + num(m.kpi.tokens), 0);
    allocation += `<div class="alloc-row" data-goto="staff"><span class="an">其余 ${rest.length} 位</span><span class="abar"><i style="width:${Math.round(restSum / maxT * 100)}%;background:var(--faint-fg)"></i></span><span class="av num">${fmtNum(restSum)}</span></div>`;
  }

  $('tab-body').innerHTML = `
    <div class="ov-v2">
      <div class="focus">
        <div class="focus-hd"><span class="focus-icon">⚑</span><b>需你处理</b><span class="fh-sub">${focusCount} 项 · AI 只在例外处升级给你</span></div>
        <div class="focus-items">${focus}</div>
      </div>
      <div class="kpis">${kpis}</div>
      <div class="grid-a">
        <div class="card"><div class="card-h"><h3>运行健康度</h3><span class="sub">按四项可采集指标计算</span><a class="link" data-goto="gates">查看规则 →</a></div><div class="card-b">
          <div class="health"><div class="gauge"><svg width="118" height="118" viewBox="0 0 118 118">
            <circle cx="59" cy="59" r="48" fill="none" stroke="var(--secondary)" stroke-width="10"/>
            <circle cx="59" cy="59" r="48" fill="none" stroke="var(--info)" stroke-width="10" stroke-linecap="round"
              stroke-dasharray="301.6" stroke-dashoffset="${gaugeOffset}" transform="rotate(-90 59 59)"/></svg>
            <div class="gv"><b>${score == null ? '—' : score}</b><span>综合评分</span></div></div>
            <div class="hlist">${dims}</div></div>
        </div></div>
        <div class="card"><div class="card-h"><h3>最近变数与结论</h3><a class="link" data-goto="investigations">查看全部 →</a></div><div class="card-b">${findings}</div></div>
      </div>
      <div class="grid-b">
        <div class="card"><div class="card-h"><h3>并发流程</h3><span class="sub">${running} 条进行中</span><a class="link" data-goto="flows">进入流程台 →</a></div><div class="card-b">${lanes}</div></div>
        <div class="card"><div class="card-h"><h3>模型用量分布</h3><span class="sub">按专家统计 · 累计 ${fmtNum(totalTokens)}</span><a class="link" data-goto="staff">查看在岗 →</a></div><div class="card-b">${allocation || '<p class="empty-line">暂无数据</p>'}</div></div>
      </div>
    </div>`;

  $('tab-body').querySelectorAll('[data-goto]').forEach((el) => el.addEventListener('click', () => gotoPage(el.dataset.goto)));
}

/* ---------- 规则与触发 ---------- */
const GATE_STATE = {
  ok: ['正常', 'ok'], soft: ['预警', 'warn'], hit: ['命中', 'danger'],
  off: ['停用', 'off'], open: ['未设阈值', 'off'],
};
const VERDICT_TEXT = { soft: '预警放行', hard: '已拦下', breaker: '熔断' };
const VERDICT_NAME = { soft: '预警', hard: '硬拦', breaker: '熔断' };
const GATE_DOT = { ok: 'idle', soft: 'off', hit: 'danger', off: 'off', open: 'off' };

// 规则改版：按“保护什么”分组，每条给人话说明。key 用规则的稳定 id。
const RULE_GROUPS = [
  { title: '调用频率', sub: '防止短时间内被反复调用', ids: ['min_interval', 'call_rate_minute', 'call_rate_hour'] },
  { title: '预算用量', sub: 'token 花超之前先预警、到顶就拦', ids: ['token_hour', 'token_day', 'token_month', 'token_soft'] },
  { title: '异常与熔断', sub: '连续出错时让专家停下来冷静', ids: ['consecutive_errors', 'breaker_cooldown'] },
  { title: '重复派单', sub: '同一问题别反复问同一个人', ids: ['repeat_fingerprint'] },
];
const RULE_NAME = {
  min_interval: '两次派单间隔', call_rate_minute: '每分钟调用次数', call_rate_hour: '每小时调用次数',
  token_hour: '每小时 token', token_day: '每日 token', token_month: '每月 token', token_soft: '预算预警线',
  consecutive_errors: '连续失败熔断', breaker_cooldown: '熔断冷却期', repeat_fingerprint: '重复派单拦截',
};
const RULE_PLAIN = {
  min_interval: (r) => (r.threshold_text === '不限'
    ? '两次派单间隔不设限'
    : `两次派单间隔不足 ${r.threshold_text} 就拦`),
  call_rate_minute: (r) => `1 分钟内超过 ${r.threshold_text} 次就拦下来`,
  call_rate_hour: (r) => `1 小时内超过 ${r.threshold_text} 次就拦下来`,
  token_hour: (r) => `1 小时 token 超过 ${r.threshold_text} 就拦下来`,
  token_day: (r) => `1 天 token 超过 ${r.threshold_text} 就拦下来`,
  token_month: (r, l, c) => {
    const u = (c.usage || {}).month || {};
    const used = u.calls ? ` · 本月已用 ${fmtNum(u.calls)} 次 / ${fmtNum(u.tokens)} token` : '';
    if (!r.threshold_text || r.threshold_text === '不限') return `每月 token 不设上限，只记录用量${used}`;
    return `1 月 token 超过 ${r.threshold_text} 就拦下来${used}`;
  },
  token_soft: (r) => {
    const n = Number(r.threshold_text);
    const pct = Number.isFinite(n) ? `${Math.round(n * 100)}%` : r.threshold_text;
    return `用到硬上限的 ${pct} 先预警，不拦`;
  },
  consecutive_errors: (r) => `连续失败 ${r.threshold_text} 次就熔断该专家`,
  breaker_cooldown: (r, l) => `熔断后 ${l.cooldown_s ?? 300} 秒内一律不放行`,
  repeat_fingerprint: (r) => `1 小时内同问题重复派单超过 ${r.threshold_text} 次就拦`,
};

const LIMIT_FIELDS = [
  ['min_interval_s', '同一专家两次派单最小间隔（秒）'],
  ['max_calls_per_minute', '每分钟调用次数'],
  ['max_calls_per_hour', '每小时调用次数'],
  ['max_tokens_per_hour', '每小时 token 上限'],
  ['max_tokens_per_day', '每日 token 上限'],
  ['max_tokens_per_month', '每月 token 上限'],
  ['max_consecutive_errors', '连续失败几次触发熔断'],
  ['cooldown_s', '熔断冷却时长（秒）'],
  ['max_repeat_fingerprint', '同一问题重复上限'],
  ['soft_ratio', '预警比例（0–1）'],
];

let gateExpert = null;
let gateDraft = null;

// ---------- 规则页：左栏选人、右栏看规则 ----------
// 切专家只拉这一位专家的规则单（约 90ms），gates/triggers 走 10 秒缓存，
// 不再每次点击都把整页重拉一遍（原来 gates 单项就要 ~780ms）。
const GATE_TTL = 10000;
let gateCache = { project: '', at: 0, data: null, trig: null };
let gateQuery = '';
let gateOnlyAlert = false;
let gateReqSeq = 0;

function gateBlockedOf(events) {
  const out = {};
  for (const e of events || []) {
    if (e.verdict === 'hard' || e.verdict === 'breaker') out[e.expert] = (out[e.expert] || 0) + 1;
  }
  return out;
}

// 排序与“异常”判定都看这四档：熔断 → 预警 → 有被拦记录 → 其余。
// 有被拦记录但尚未熔断的，仍然是用户最该先看到的，所以排在正常前面。
function gateScore(e, blockedBy) {
  if (e.state === 'breaker') return 0;
  if (e.state === 'soft') return 1;
  return (blockedBy[e.expert] || 0) > 0 ? 2 : 3;
}

function gateSorted(experts, events) {
  const blockedBy = gateBlockedOf(events);
  return experts.slice().sort((a, b) => gateScore(a, blockedBy) - gateScore(b, blockedBy)
    || String(a.name || a.expert).localeCompare(String(b.name || b.expert), 'zh'));
}

async function loadGatePack(force) {
  const cached = gateCache.data && gateCache.project === projectId
    && Date.now() - gateCache.at < GATE_TTL;
  if (cached && !force) return gateCache;
  const proj = encodeURIComponent(projectId);
  const [data, trig] = await Promise.all([
    api(`/api/projects/${proj}/gates`),
    api('/api/triggers').catch(() => ({ enabled: false, rules: [] })),
  ]);
  gateCache = { project: projectId, at: Date.now(), data, trig };
  return gateCache;
}

const gateRulesCache = new Map();

function fetchGateRules(useCache) {
  const key = `${projectId}|${gateExpert}`;
  const hit = gateRulesCache.get(key);
  if (useCache !== false && hit && Date.now() - hit.at < GATE_TTL) return Promise.resolve(hit.data);
  const proj = encodeURIComponent(projectId);
  const expert = gateExpert;
  return api(`/api/gates/rules?expert=${encodeURIComponent(expert)}&project=${proj}`)
    .then((data) => {
      gateRulesCache.set(key, { at: Date.now(), data });
      return data;
    })
    .catch(() => ({ views: [], enabled: false, limits: { defaults: {} } }));
}

function invalidateGateCaches() {
  gateCache = { project: '', at: 0, data: null, trig: null };
  gateRulesCache.clear();
}

function gateNavListHtml(experts, events) {
  const blockedBy = gateBlockedOf(events);
  const q = (gateQuery || '').trim().toLowerCase();
  const list = gateSorted(experts, events)
    .filter((e) => (!gateOnlyAlert || gateScore(e, blockedBy) < 3)
      && (!q || `${e.name || ''} ${e.expert}`.toLowerCase().includes(q)));

  const rows = list.map((e) => {
    const n = blockedBy[e.expert] || 0;
    return `<button class="gn-row ${e.expert === gateExpert ? 'on' : ''}" data-gate-expert="${esc(e.expert)}" title="${esc(e.expert)}">
      <span class="dot ${GATE_DOT[e.state] || 'idle'}"></span>
      <span class="gn-txt"><span class="gn-name">${esc(e.name || e.expert)}</span><span class="gn-id">${esc(e.expert)}</span></span>
      ${n ? `<span class="gn-n">${n}</span>` : ''}
    </button>`;
  }).join('');

  return `<div class="gn-list">${rows || '<p class="empty-line">没有匹配的专家</p>'}</div>
    <div class="gn-foot"><span>异常置顶</span><span>${list.length} 位</span></div>`;
}

function gateNavHeadHtml(experts, events) {
  const blockedBy = gateBlockedOf(events);
  const alertCount = experts.filter((e) => gateScore(e, blockedBy) < 3).length;
  return `<div class="gn-head">
      <div class="gn-title"><span>在岗专家</span><span class="gn-count">${experts.length}</span></div>
      <input id="gate-search" class="gn-search" placeholder="搜索专家" value="${esc(gateQuery)}" autocomplete="off" />
      <div class="gn-filter">
        <button class="gn-tab ${gateOnlyAlert ? '' : 'on'}" data-gate-filter="all">全部</button>
        <button class="gn-tab ${gateOnlyAlert ? 'on' : ''}" data-gate-filter="alert">只看异常${alertCount ? ' ' + alertCount : ''}</button>
      </div>
    </div>`;
}

function gateRulesHtml(views, current, enabled) {
  const byId = Object.fromEntries(views.map((r) => [r.id, r]));
  const groups = RULE_GROUPS.map((g) => {
    const rows = g.ids.map((id) => {
      const r = byId[id];
      if (!r) return '';
      const [label, cls] = GATE_STATE[r.state] || ['正常', 'ok'];
      const isOff = !r.enabled || r.state === 'off' || r.state === 'open';
      const pct = Math.min(100, Math.round((r.ratio || 0) * 100));
      const barCls = r.state === 'hit' ? 'danger' : (r.state === 'soft' ? 'warn' : '');
      const plain = (RULE_PLAIN[r.id] || (() => r.desc || r.id))(r, current.limits || {}, current);
      const withBar = String(id).startsWith('token_');
      const meter = isOff
        ? `<div class="gr-meter"><span class="gr-val muted">${r.state === 'open' ? '不限' : '已停用'}</span></div>`
        : `<div class="gr-meter">
             ${withBar ? `<div class="gr-bar"><i class="${barCls}" style="width:${pct}%"></i></div>` : ''}
             <span class="gr-val">${esc(r.called)} / ${esc(r.threshold_text)}</span>
           </div>`;
      return `<div class="gr-row ${r.enabled ? '' : 'is-off'}">
        <div class="gr-main">
          <div class="gr-name">${esc(plain)}</div>
          <div class="gr-sub"><span class="rule-id">${esc(r.id)}</span> · 触发后${esc(VERDICT_NAME[r.verdict] || '拦截')}</div>
        </div>
        ${meter}
        <span class="tag ${cls}">${label}</span>
      </div>`;
    }).join('');
    if (!rows) return '';
    return `<div class="gr-group"><div class="gr-cap">${esc(g.title)}</div>${rows}</div>`;
  }).join('');
  return `<div class="card gate-rules">
    <div class="card-head">
      <h2>规则清单</h2>
      <span class="hint">${enabled ? '规则已启用' : '规则已停用'} · 改动先跑模拟再落盘</span>
    </div>
    ${groups || '<p class="empty-line">还没有规则</p>'}
    <div class="rule-foot">
      <button id="gate-edit" class="btn primary">改规则与阈值</button>
      <span class="hint">确认会拦几次后，填 Owner 授权编号落盘</span>
    </div>
  </div>`;
}

function gateMainHtml(pack, rulesData) {
  const experts = pack.data.experts || [];
  const events = pack.data.events || [];
  const counts = pack.data.counts || { blocked: 0, warned: 0, breaker: 0, soft: 0 };
  const views = rulesData.views || [];
  const current = experts.find((e) => e.expert === gateExpert) || experts[0] || {};
  const [stateLabel, stateCls] = GATE_STATE[current.state] || ['正常', 'ok'];
  const cdMin = current.cooldown_remaining_s ? Math.ceil(current.cooldown_remaining_s / 60) : 0;
  const blockedBy = gateBlockedOf(events);
  const mine = blockedBy[current.expert] || 0;
  const enabledCount = views.filter((r) => r.enabled).length;

  const hero = `<div class="card gate-hero">
    <div class="gh-top">
      <span class="gh-name">${esc(current.name || gateExpert)}</span>
      <span class="tag ${stateCls}">${stateLabel}</span>
      <span class="gh-id">${esc(current.expert || gateExpert)}</span>
      <span class="gh-hint">规则 ${enabledCount}/${views.length} 条 · 判定 gates.yaml / 数值 limits.yaml</span>
    </div>
    <div class="gh-facts">
      <span><span class="dot ${GATE_DOT[current.state] || 'idle'}"></span>连续失败 <b>${Number(current.consecutive_errors) || 0}</b> 次</span>
      ${cdMin ? `<span>冷却剩余 <b>${cdMin}</b> 分钟</span>` : ''}
      <span>最近被拦 <b class="${mine ? 'gh-neg' : ''}">${mine}</b> 次</span>
    </div>
    <div class="gh-proj">
      <span class="gh-proj-cap">本项目</span>
      <span>被拦 <b>${counts.blocked || 0}</b></span>
      <span>预警 <b>${counts.warned || 0}</b></span>
      <span>熔断 <b>${counts.breaker || 0}</b></span>
      <span class="gh-proj-hint">全项目 · 不随选人变化</span>
    </div>
  </div>`;

  const mineEvents = events.filter((e) => e.expert === current.expert);
  const topEvent = mineEvents.find((e) => e.verdict === 'hard' || e.verdict === 'breaker') || mineEvents[0];
  let alert = '';
  if (topEvent) {
    const td = topEvent.detail || {};
    const soft = topEvent.verdict === 'soft';
    const wait = td.retry_after_s ? ` · 建议约 ${Math.ceil(td.retry_after_s / 60)} 分钟后重试` : '';
    alert = `<div class="gate-alert ${soft ? 'soft' : ''}">
      <span class="ga-dot"></span>
      <div><b>${soft ? '最近有预警' : `最近被拦 ${mine} 次`}</b><span class="muted"> · ${esc(td.why || topEvent.code || '')}${esc(wait)}</span></div>
    </div>`;
  }

  const eventRows = events.map((e) => {
    const cls = e.verdict === 'soft' ? 'warn' : 'danger';
    const d = e.detail || {};
    const extra = d.retry_after_s ? ` · 建议 ${d.retry_after_s}s 后重试` : (d.used != null ? ` · ${fmtNum(d.used)}/${fmtNum(d.limit)}` : '');
    const rule = d.rule_id ? ` [${d.rule_id}]` : '';
    return `<div class="event-row">
      <span class="tag ${cls}">${VERDICT_TEXT[e.verdict] || esc(e.verdict)}</span>
      <span class="grow">${esc(e.expert)}${esc(rule)} · ${esc(d.why || e.code)}${esc(extra)}</span>
      <span class="faint">${esc(String(e.at || '').slice(5, 16).replace('T', ' '))}</span>
    </div>`;
  }).join('');

  return `${hero}${alert}${gateRulesHtml(views, current, rulesData.enabled)}
    <div class="card"><div class="card-head"><h2>最近被拦与预警</h2><span class="hint">gate_events · 被拦的请求不进幂等账本</span></div>
      ${eventRows || '<p class="empty-line">还没有触发过规则</p>'}</div>`;
}

function gateTriggerCard(trig) {
  const rows = (trig.rules || []).map((r) => {
    const cond = (r.conditions || []).map((c) => `${c.field} ${c.op} ${c.value}`).join(' · ') || '无条件';
    const when = r.kind === 'schedule' ? `定时 ${r.cron || ''}` : `事件 ${r.event || ''}`;
    return `<div class="event-row">
      <span class="tag ${r.enabled ? 'ok' : 'off'}">${r.enabled ? '启用' : '关闭'}</span>
      <span class="grow"><b>${esc(r.id)}</b> ${esc(r.desc || '')}<br><span class="faint">${esc(when)} · 条件 ${esc(cond)} · 动作 ${esc(r.action)}</span></span>
      <span class="faint">${esc(r.last ? r.last.status : '未运行')}</span>
    </div>`;
  }).join('');
  return `<div class="card"><div class="card-head"><h2>触发规则</h2><span class="hint">${trig.enabled ? '总开关已开' : '总开关关闭 · 改 triggers.yaml 的 enabled'}</span></div>
      ${rows || '<p class="empty-line">还没有规则</p>'}</div>`;
}

function gateSkeleton() {
  const rows = '<div class="sk-row"><span class="sk-dot"></span><span class="sk-lines"><i style="width:64%"></i><i style="width:40%"></i></span></div>'.repeat(6);
  const lines = '<div class="sk-line" style="width:100%;margin-top:12px"></div>'.repeat(4);
  return `<div class="gate-split">
    <aside class="card gate-nav">
      <div class="gn-head">
        <div class="gn-title"><span>在岗专家</span><span class="gn-count">–</span></div>
        <div class="sk-bar" style="margin:9px 0 7px"></div>
        <div class="sk-bar"></div>
      </div>
      <div class="gn-list">${rows}</div>
    </aside>
    <div class="gate-main" id="gate-main">
      <div class="card gate-hero">
        <div class="sk-line" style="width:32%"></div>
        <div class="sk-line" style="width:58%;margin-top:11px"></div>
        <div class="sk-line" style="width:72%;margin-top:11px"></div>
      </div>
      <div class="card">
        <div class="sk-line" style="width:22%"></div>${lines}
      </div>
      <p class="sk-tip">正在读取规则与用量…</p>
    </div>
  </div>`;
}

function refreshGateNavDyn() {
  const dyn = $('gate-nav-dyn');
  if (!dyn) return;
  const experts = (gateCache.data || {}).experts || [];
  const events = (gateCache.data || {}).events || [];
  dyn.innerHTML = gateNavListHtml(experts, events);
  bindGateNav();
}

// 列表项会随搜索/筛选重建，每次只绑新生成的按钮
function bindGateNav() {
  document.querySelectorAll('[data-gate-expert]').forEach((b) => {
    b.addEventListener('click', () => switchGateExpert(b.dataset.gateExpert));
  });
}

// 搜索与筛选在固定头部，只绑一次，避免重复触发
function bindGateHead() {
  const search = $('gate-search');
  if (search) {
    search.addEventListener('input', () => {
      gateQuery = search.value;
      refreshGateNavDyn();
    });
  }
  document.querySelectorAll('[data-gate-filter]').forEach((b) => {
    b.addEventListener('click', () => {
      gateOnlyAlert = b.dataset.gateFilter === 'alert';
      document.querySelectorAll('[data-gate-filter]').forEach((x) => {
        x.classList.toggle('on', x.dataset.gateFilter === (gateOnlyAlert ? 'alert' : 'all'));
      });
      refreshGateNavDyn();
    });
  });
}

function bindGateEdit(rulesData) {
  const edit = $('gate-edit');
  if (edit) edit.addEventListener('click', () => openGateEditor(rulesData));
}

// 切人：只重绘右栏，左栏选中态就地更新，去掉整页重拉
async function switchGateExpert(id) {
  if (id === gateExpert) return;
  gateExpert = id;
  window.__gateExpert = id;
  const seq = ++gateReqSeq;
  document.querySelectorAll('[data-gate-expert]').forEach((b) => {
    b.classList.toggle('on', b.dataset.gateExpert === id);
  });
  const main = $('gate-main');
  // 90ms 左右就回来的话不闪遮罩，超过 150ms 才提示“载入中”
  const timer = setTimeout(() => { if (main) main.classList.add('is-loading'); }, 150);
  try {
    const rulesData = await fetchGateRules();
    if (seq !== gateReqSeq || !gateCache.data) return;
    if (main) {
      main.innerHTML = gateMainHtml(gateCache, rulesData);
      bindGateEdit(rulesData);
    }
  } finally {
    clearTimeout(timer);
    if (main) main.classList.remove('is-loading');
  }
}

async function renderGates(force) {
  const body = $('tab-body');
  if (!body.querySelector('.gate-split') || force) body.innerHTML = gateSkeleton();

  let pack;
  try {
    pack = await loadGatePack(force);
  } catch (e) {
    body.innerHTML = '<div class="card"><p class="empty-line">规则数据读取失败，稍后重试或检查服务是否在运行。</p></div>';
    return;
  }
  const data = pack.data || {};
  if (data.detail && data.detail.code) {
    body.innerHTML = '<div class="card"><p class="empty-line">读取失败</p></div>';
    return;
  }
  const experts = data.experts || [];
  const events = data.events || [];
  const counts = data.counts || { blocked: 0, warned: 0, breaker: 0, soft: 0 };
  window.__gateBlocked = counts.blocked;

  if (!experts.length) {
    body.innerHTML = '<div class="card"><p class="empty-line">这个项目还没有在岗专家，暂无可用规则。</p></div>';
    return;
  }
  if (!gateExpert || !experts.some((e) => e.expert === gateExpert)) {
    // 默认选中最该先看的那位：熔断 > 预警 > 有被拦记录 > 名字靠前
    gateExpert = gateSorted(experts, events)[0].expert;
  }
  window.__gateExpert = gateExpert;

  const rulesData = await fetchGateRules();

  body.innerHTML = `<div class="gate-split">
    <aside class="card gate-nav" id="gate-nav">
      ${gateNavHeadHtml(experts, events)}
      <div id="gate-nav-dyn">${gateNavListHtml(experts, events)}</div>
    </aside>
    <div class="gate-main" id="gate-main">
      ${gateMainHtml(pack, rulesData)}
      ${gateTriggerCard(pack.trig || { enabled: false, rules: [] })}
    </div>
  </div>`;

  bindGateHead();
  bindGateNav();
  bindGateEdit(rulesData);
}

function gateBar(used, limit, soft) {
  if (!limit) return '<span class="alloc-val">未设限</span>';
  const pct = Math.min(100, Math.round((used / limit) * 100));
  const cls = pct >= 100 ? 'danger' : (pct >= soft * 100 ? 'warn' : '');
  return `<div class="alloc-bar"><i class="${cls}" style="width:${pct}%"></i></div><span class="alloc-val">${fmtNum(used)} / ${fmtNum(limit)}</span>`;
}

async function openGateEditor(rulesData) {
  const rules = JSON.parse(JSON.stringify(rulesData.rules || []));
  const limits = JSON.parse(JSON.stringify(rulesData.limits || {}));
  const defaults = limits.defaults || {};
  const scopes = limits.scopes || [];
  gateDraft = { rules, defaults, scopes };

  const ruleRows = rules.map((r, index) => {
    const literal = 'threshold' in r;
    const ref = r.threshold_ref || '';
    const value = literal ? r.threshold : (defaults[ref] ?? 0);
    const input = literal
      ? `<span class="ge-fixed">${esc(String(r.threshold))}</span>`
      : `<input class="ge-input" data-limit="${esc(ref)}" type="number" step="${ref === 'soft_ratio' ? '0.05' : '1'}" value="${esc(String(value))}" />`;
    return `<div class="ge-rule">
      <label class="ge-toggle"><input type="checkbox" data-rule="${index}" ${r.enabled ? 'checked' : ''} /><span></span></label>
      <div class="ge-rule-main">
        <span class="rule-id">${esc(r.id)}</span>
        <span class="rule-desc">${esc(r.desc || '')}</span>
        <span class="ge-expr">${esc(r.metric)}${r.window ? '_' + r.window : ''} ${esc(r.op)} ${literal ? esc(String(r.threshold)) : '<b>' + esc(ref) + '</b>'}</span>
      </div>
      <select class="ge-select" data-verdict="${index}">
        ${['soft', 'hard', 'breaker'].map((v) => `<option value="${v}" ${r.verdict === v ? 'selected' : ''}>${VERDICT_NAME[v]}</option>`).join('')}
      </select>
      ${input}
    </div>`;
  }).join('');

  const limitRows = LIMIT_FIELDS.map(([key, label]) => {
    const value = defaults[key] ?? 0;
    const usedBy = rules.filter((r) => r.threshold_ref === key).map((r) => r.id).join(', ');
    const scoped = scopes.filter((s) => s.limits && key in s.limits).length;
    return `<div class="ge-limit">
      <label>${esc(key)}<span class="ge-limit-desc">${esc(label)}${usedBy ? ' · 被 ' + esc(usedBy) + ' 使用' : ''}${scoped ? ' · ' + scoped + ' 处 scope 覆盖' : ''}</span></label>
      <input class="ge-input" data-default="${esc(key)}" type="number" step="${key === 'soft_ratio' ? '0.05' : '1'}" value="${esc(String(value))}" />
    </div>`;
  }).join('');

  showModal('规则草案', `
    <p class="hint">改开关、级别、阈值都不动判定逻辑；判定逻辑本身写在 gates.yaml 的规则里，只能从枚举里选。</p>
    <div class="ge-section"><div class="ge-cap">规则 · ${rules.length} 条</div>${ruleRows}</div>
    <div class="ge-section"><div class="ge-cap">阈值默认值 · 命中 scope 时取更严</div>${limitRows}</div>
    <div id="ge-sim" class="ge-sim"></div>
    <div class="ge-apply">
      <input id="ge-auth" placeholder="Owner 授权编号" />
      <input id="ge-reason" placeholder="改动原因（必填，进审计）" />
      <div class="modal-actions">
        <button id="ge-run" class="btn">模拟近 24 小时</button>
        <button id="ge-submit" class="btn primary">提交落盘</button>
        <button data-close class="btn">取消</button>
      </div>
    </div>`);

  $('modal-body').querySelectorAll('[data-limit]').forEach((input) => input.addEventListener('input', () => {
    const key = input.dataset.limit;
    const value = Number(input.value);
    gateDraft.defaults[key] = key === 'soft_ratio' ? value : Math.round(value);
    $('modal-body').querySelectorAll(`[data-limit="${key}"]`).forEach((other) => {
      if (other !== input && String(other.value) !== String(input.value)) other.value = input.value;
    });
  }));
  $('modal-body').querySelectorAll('[data-default]').forEach((input) => input.addEventListener('input', () => {
    const key = input.dataset.default;
    const value = Number(input.value);
    gateDraft.defaults[key] = key === 'soft_ratio' ? value : Math.round(value);
    $('modal-body').querySelectorAll(`[data-limit="${key}"]`).forEach((other) => { other.value = input.value; });
  }));
  $('modal-body').querySelectorAll('[data-rule]').forEach((box) => box.addEventListener('change', () => {
    gateDraft.rules[Number(box.dataset.rule)].enabled = box.checked;
  }));
  $('modal-body').querySelectorAll('[data-verdict]').forEach((sel) => sel.addEventListener('change', () => {
    gateDraft.rules[Number(sel.dataset.verdict)].verdict = sel.value;
  }));

  $('ge-run').addEventListener('click', async () => {
    $('ge-sim').innerHTML = '<p class="hint">重放中…</p>';
    const sim = await post('/api/gates/simulate', {
      rules: gateDraft.rules, limits: { defaults: gateDraft.defaults, scopes: gateDraft.scopes }, hours: 24,
    });
    $('ge-sim').innerHTML = simHtml(sim);
  });

  $('ge-submit').addEventListener('click', async () => {
    const authorization = $('ge-auth').value.trim();
    const reason = $('ge-reason').value.trim();
    if (!authorization) { $('ge-sim').innerHTML = '<p class="danger-text">授权编号必填</p>'; return; }
    if (!reason) { $('ge-sim').innerHTML = '<p class="danger-text">改动原因必填</p>'; return; }
    const res = await post('/api/gates/apply', {
      rules: gateDraft.rules,
      limits: { defaults: gateDraft.defaults, scopes: gateDraft.scopes },
      authorization, reason, operator: OPERATOR,
    });
    if (res.status === 'committed') {
      hideModal();
      invalidateGateCaches();
      await renderGates(true);
      return;
    }
    const why = errText(res.detail || res.status);
    $('ge-sim').innerHTML = `<p class="danger-text">${esc(why)}</p>`;
  });
}

function simHtml(sim) {
  if (!sim || sim.detail) return `<p class="danger-text">模拟失败：${esc(JSON.stringify(sim))}</p>`;
  const base = sim.baseline || {};
  const draft = sim.draft || {};
  const delta = sim.delta_blocked || 0;
  const invalid = sim.validation && sim.validation.ok === false;
  const head = invalid
    ? `<p class="danger-text">草案不合法：${esc((sim.validation.errors || []).join('；'))}</p>`
    : '';
  const hits = (draft.hits || []).slice(0, 6).map((h) => `<div class="event-row">
      <span class="tag danger">拦</span>
      <span class="grow">${esc(h.expert)} · ${esc(h.rule_id)} · ${esc(String(h.value))} / ${esc(String(h.threshold))}</span>
      <span class="faint">${esc(h.at)}</span>
    </div>`).join('');
  const cls = delta > 0 ? 'warn' : (delta < 0 ? 'ok' : '');
  return `${head}
    <div class="ge-sim-top">
      <span class="tag ${cls}">${delta === 0 ? '拦截面不变' : (delta > 0 ? '多拦 ' + delta + ' 次' : '少拦 ' + Math.abs(delta) + ' 次')}</span>
      <span class="faint">近 ${sim.window_hours} 小时重放 ${sim.samples} 次派单 · 现状拦 ${base.blocked || 0} · 草案拦 ${draft.blocked || 0}</span>
    </div>
    ${hits}
    <p class="hint">${sim.skipped_rules && sim.skipped_rules.length ? '不参与重放：' + esc(sim.skipped_rules.join('、')) + '（依赖运行期熔断状态）' : ''}</p>`;
}

/* ---------- 在岗专家 ---------- */
const ASSET_KINDS = [['persona', '人格'], ['skill', '技能'], ['memory', '记忆'], ['sop', 'SOP'], ['tool', 'tool']];

function assetCounts(b) {
  const a = b.assets || {};
  const n = {
    persona: b.persona ? 1 : 0,
    skill: (a.skill || []).length,
    memory: (a.memory || []).length,
    sop: (a.sop || []).length,
    tool: (a.tool || []).length,
  };
  n.total = n.persona + n.skill + n.memory + n.sop + n.tool;
  return n;
}

function assetChips(n, compact = false) {
  const items = ASSET_KINDS.filter(([k]) => n[k] > 0).map(([k, label]) =>
    `<span class="asset-chip ac-${k}"><i>${label}</i><b>${n[k]}</b></span>`);
  if (!items.length) return '<span class="muted">未挂资产</span>';
  return `<span class="asset-chips${compact ? ' compact' : ''}">${items.join('')}</span>`;
}

function dutyLabel(b) {
  return (b.duty && b.duty.label) || (b.role === 'minister' ? '部长' : '专家');
}

function ministerRow(b) {
  const n = assetCounts(b);
  const flowDone = (b.flow && b.flow.done) || 0;
  const also = (b.also_dept || []).map((d) => DEPT_NAME[d] || d).join('、');
  return `<button class="minist ${b.retired ? 'retired' : ''}" data-expert="${esc(b.id)}" data-dept="${esc(b.dept)}">
    <div class="minist-who">
      <div class="minist-name"><span class="tag role-minister">部长</span><b>${esc(b.name)}</b>${b.retired ? '<span class="tag off">已停用</span>' : ''}</div>
      <p class="minist-sub">${esc(DEPT_NAME[b.dept] || b.dept)}负责人 · 不接具体调研${also ? ` · 兼管 ${esc(also)}` : ''}</p>
    </div>
    <div class="minist-duty">
      <p><b class="dl">职责</b>${esc(b.dutyText || '暂无工作内容描述')}</p>
      ${b.boundary ? `<p class="lim"><b class="dl">边界</b>${esc(b.boundary)}</p>` : ''}
      <p class="lim"><b class="dl">资产</b>${assetChips(n, true)}${b.model ? ` · 模型 ${esc(b.model)}` : ''}</p>
    </div>
    <div class="minist-kpi">
      <span><i>裁决</i><b>${flowDone}</b></span>
      <span><i>分管</i><b>${b.managed || 0}</b></span>
      <span><i>token</i><b>${fmtNum(b.kpi.tokens)}</b></span>
      <span><i>资产</i><b>${n.total}</b></span>
    </div>
  </button>`;
}

function expertCard(b) {
  const n = assetCounts(b);
  const tags = b.expertise || [];
  const now = b.current ? `<div class="mc-now">正在处理 ${esc(b.current.title)}</div>` : '';
  const stateTag = b.retired
    ? '<span class="tag off">已停用</span>'
    : `<span class="tag ${b.status}">${STATUS_TEXT[b.status] || b.status}</span>`;
  return `<button class="mcard ${b.retired ? 'retired' : ''}" data-expert="${esc(b.id)}" data-dept="${esc(b.dept)}">
    <div class="mc-top"><b>${esc(b.name)}</b>${stateTag}</div>
    <p class="mc-role">${esc(dutyLabel(b))} · ${esc(DEPT_NAME[b.dept] || b.dept)}${b.model ? ` · 模型 ${esc(b.model)}` : ''}</p>
    <div class="mc-tags">${tags.map((s) => `<span class="skill">${esc(s)}</span>`).join('') || '<span class="mc-more">无能力标签</span>'}</div>
    <div class="mc-kpi">
      <span><i>交付</i><b>${b.kpi.delivered}</b></span>
      <span><i>调用</i><b>${b.kpi.calls}</b></span>
      <span><i>token</i><b>${fmtNum(b.kpi.tokens)}</b></span>
      <span><i>考核</i><b class="mc-score">${b.assessment && b.assessment.final != null ? Number(b.assessment.final).toFixed(0) : '—'}</b></span>
    </div>
    ${now}
    <div class="mc-assets">${assetChips(n)}</div>
  </button>`;
}

function assetItem(x) {
  const via = x.via === 'owner' ? '归属' : `参与第 ${x.step} 步`;
  const shared = (x.shared || 0) > 1 ? ` · ${x.shared} 人共用` : '';
  // 只要挂在这位专家名下就给移除入口；点一下直接生效，不再加确认。
  const remove = `<button class="dr-x" data-unbind="${esc(x.id)}" title="从这位专家名下移除">×</button>`;
  const title = x.name || x.id;
  const sub = x.name && x.name !== x.id ? `<span class="dr-subid">${esc(x.id)}</span>` : '';
  return `<li class="dr-item"><span class="dr-id">${esc(title)}</span>${sub}<span class="dr-via">${esc(via + shared)}</span>${remove}</li>`;
}

function assetPicker(kind, attached) {
  const pool = (assetsCache || []).filter((a) => a.kind === kind && !attached.has(a.id));
  // 池子为空时不留空白：给出明确提示，而不是让用户以为"添加按钮丢了"。
  // 保留可定位的占位元素，删除资产后能就地把下拉换回来。
  if (!pool.length) {
    return `<p class="dr-nothing" data-nothing="${kind}">暂无可添加的${esc(KIND_NAME[kind] || kind)} · 该类型资产已全部挂载</p>`;
  }
  return `<select class="dr-pick" data-pick="${kind}">
    <option value="">+ 添加${esc(KIND_NAME[kind] || kind)}</option>
    ${pool.map((a) => `<option value="${esc(a.id)}">${esc(a.name || a.id)}${a.name && a.name !== a.id ? ' · ' + esc(a.id) : ''}</option>`).join('')}
  </select>`;
}

function drSection(title, count, body) {
  if (!body) return '';
  return `<section class="dr-sec"><h4>${esc(title)}<span class="dr-n">${count}</span></h4>${body}</section>`;
}

function staffDetailHtml(b) {
  const a = b.assets || {};
  const k = b.kpi;
  const kpi = [
    ['交付', k.delivered], ['调用', k.calls],
    b.role === 'minister' ? ['分管', b.managed || 0] : ['今日', k.today_calls],
    ['token', fmtNum(k.tokens)],
    ['置信度', k.confidence == null ? '未采集' : k.confidence.toFixed(2)],
  ].map(([label, value]) => `<div><i>${esc(label)}</i><b>${esc(value)}</b></div>`).join('');

  const persona = b.persona
    ? `<p class="dr-text">${esc(b.persona.body)}</p>`
    : '<p class="dr-text muted">未配置 persona.md</p>';
  const personaTitle = b.persona && b.persona.always_on ? '人格 · 常驻' : '人格';

  const attached = (kind) => new Set((a[kind] || []).map((x) => x.id));
  // 始终渲染一个可定位的空列表，挂资产后能就地追加，不用重绘整个抽屉。
  const list = (kind, rows) => `<ul class="dr-list" data-list="${kind}">${rows || (a[kind] || []).map((x) => assetItem(x)).join('')}</ul>`;

  const skills = `<div class="dr-tags">${(b.expertise || []).map((t) => `<span class="tag">${esc(t)}</span>`).join('') || '<span class="muted">无能力标签</span>'}</div>`
    + list('skill') + assetPicker('skill', attached('skill'));

  const mem = (a.memory || []).map((x) => {
    const scope = (x.scope || []).length ? `项目级 ${(x.scope || []).join(' / ')}` : '专家私有';
    const remove = `<button class="dr-x" data-unbind="${esc(x.id)}" title="摘掉这份记忆">×</button>`;
    return `<li class="dr-item"><span class="dr-id">${esc(x.id)}</span><span class="dr-via">${esc(scope)} · ${x.shared || 1} 人共用</span>${remove}</li>`;
  }).join('');

  // 部长走「更换部长」流程、不在专家座位表里，所以只有专家才有「移出本部门」。
  const seatOps = b.role === 'minister' ? '' : `<button class="btn danger" data-remove-seat="${esc(b.dept)}" data-remove-expert="${esc(b.id)}">移出本部门</button>`;
  const ops = `<div class="dr-ops">
      <button class="btn" data-edit="${esc(b.id)}">编辑资料</button>
      ${b.retired
        ? `<button class="btn" data-status="${esc(b.id)}" data-to="active">恢复上岗</button>`
        : `<button class="btn danger" data-status="${esc(b.id)}" data-to="retired">停用</button>`}
      ${seatOps}
    </div>`;

  return `<div class="dr-top">
      <p class="dr-meta">${esc(b.id)} · ${esc(dutyLabel(b))} · ${esc(DEPT_NAME[b.dept] || b.dept)}</p>
      <span class="tag ${b.retired ? 'off' : b.status}">${b.retired ? '已停用' : (STATUS_TEXT[b.status] || b.status)}</span>
    </div>
    ${b.model === 'none' ? `<p class="dr-model">工作模式：<b>不使用模型 · 不接派单</b></p>` : (b.model ? `<p class="dr-model">使用模型：<b>${esc(b.model)}</b></p>` : '')}
    ${ops}
    <div class="dr-kpi">${kpi}</div>
    ${b.role === 'minister'
      ? drSection('考核分', '', '<p class="dr-text muted">部长负责管人，不接具体任务，不参与交付考核。</p>')
      : drSection('考核分', '', '<div data-assessment><p class="dr-text muted">正在读取考核分…</p></div>')}
    ${drSection('工作内容', '', `<p class="dr-text">${esc(b.dutyText || '未填写')}</p>`)}
    ${drSection(personaTitle, b.persona ? 1 : 0, persona)}
    ${drSection('技能', (b.expertise || []).length + (a.skill || []).length, skills)}
    ${drSection('SOP', (a.sop || []).length, list('sop') + assetPicker('sop', attached('sop')))}
    ${drSection('记忆', (a.memory || []).length, list('memory', mem) + assetPicker('memory', attached('memory')))}
    ${drSection('tool', (a.tool || []).length, list('tool') + assetPicker('tool', attached('tool')))}
    ${b.boundary ? `<section class="dr-sec dr-boundary"><h4>边界</h4><p class="dr-text">${esc(b.boundary)}</p></section>` : ''}`;
}

async function loadAssessment(expertId, force = false) {
  const key = `${projectId}:${expertId}`;
  if (!force && assessmentCache[key]) return assessmentCache[key];
  const d = await api(`/api/projects/${encodeURIComponent(projectId)}/assessment/${encodeURIComponent(expertId)}`);
  if (!d.detail) assessmentCache[key] = d;
  return d;
}

function ministerOptions() {
  const seen = new Set();
  return staffRows.filter((x) => {
    if (x.role !== 'minister' || seen.has(x.id)) return false;
    seen.add(x.id);
    return true;
  }).map((x) => `<option value="${esc(x.id)}">${esc(x.name)} · ${esc(x.id)}</option>`).join('');
}

function fmtScore(v) { return v == null ? '未采集' : Number(v).toFixed(1); }

function assessmentHtml(a, b) {
  const bars = (a.components || []).map((c) => `
    <div class="as-row">
      <span class="as-label">${esc(c.label)}</span>
      <span class="as-bar"><i style="width:${c.score == null ? 0 : Number(c.score)}%"></i></span>
      <b class="as-num">${fmtScore(c.score)}</b>
      <span class="as-detail">${esc(c.detail)}</span>
    </div>`).join('');
  const ov = a.override
    ? `<p class="as-note">部长 ${esc(a.override.by)} · ${esc(a.override.at)} 覆盖为 <b>${fmtScore(a.override.score)}</b> 分：${esc(a.override.reason)}</p>`
    : '';
  const hist = (a.history || []).length
    ? `<details class="as-history"><summary>覆盖历史 ${a.history.length} 条</summary>${a.history.map((h) => `<p>${esc(h.at)} · ${esc(h.by)} → ${fmtScore(h.score)} · ${esc(h.reason || '')}</p>`).join('')}</details>`
    : '';
  return `<div class="as-box">
    <div class="as-head">
      <div class="as-final"><b>${fmtScore(a.final)}</b><span>分 · ${a.final_source === 'override' ? '部长覆盖' : (a.final_source === 'baseline' ? '自动基线' : '暂无数据')}</span></div>
      <span class="as-base">自动基线 ${fmtScore(a.baseline)}</span>
    </div>
    <div class="as-bars">${bars}</div>
    ${ov}${hist}
    <div class="dr-ops"><button class="btn" data-as-edit>部长覆盖</button>${a.override ? '<button class="btn" data-as-clear>撤销覆盖</button>' : ''}</div>
  </div>`;
}

function syncScoreOnCard(b, fresh) {
  const el = document.querySelector(`.mcard[data-expert="${CSS.escape(b.id)}"][data-dept="${CSS.escape(b.dept)}"] .mc-score`);
  if (el) el.textContent = fresh.final == null ? '—' : Number(fresh.final).toFixed(0);
}

function refreshAssessmentBlock(b, fresh) {
  const host = $('drawer-body').querySelector('[data-assessment]');
  if (!host) return;
  host.innerHTML = assessmentHtml(fresh, b);
  bindAssessment(b, fresh);
}

function bindAssessment(b, a) {
  const box = $('drawer-body').querySelector('.as-box');
  if (!box) return;
  const edit = box.querySelector('[data-as-edit]');
  if (edit) edit.addEventListener('click', () => openAssessmentOverride(b, a));
  const clear = box.querySelector('[data-as-clear]');
  if (clear) clear.addEventListener('click', () => {
    const opts = ministerOptions();
    if (!opts) { $('drawer-error').textContent = '本项目没有在岗部长，无法撤销覆盖'; return; }
    showModal(`撤销覆盖 · ${b.name}`, `
      <p class="hint">撤销后回到自动基线 <b>${esc(fmtScore(a.baseline))}</b> 分，撤销动作也会留痕。</p>
      <label>由哪位部长操作<select id="as-by">${opts}</select></label>
      <div class="modal-actions"><button class="btn" data-close>取消</button><button class="btn danger" id="as-clear-ok">确认撤销</button></div>
    `);
    $('as-clear-ok').addEventListener('click', async () => {
      $('as-clear-ok').disabled = true;
      const res = await send(`/api/projects/${encodeURIComponent(projectId)}/assessment/${encodeURIComponent(b.id)}/override/clear`, 'POST', { by: $('as-by').value });
      $('as-clear-ok').disabled = false;
      if (res.detail) { $('drawer-error').textContent = `撤销失败：${errText(res.detail)}`; return; }
      hideModal();
      b.assessment = { final: res.final, baseline: res.baseline, source: res.final_source };
      refreshAssessmentBlock(b, res);
      syncScoreOnCard(b, res);
    });
  });
}

function openAssessmentOverride(b, a) {
  const opts = ministerOptions();
  if (!opts) { $('drawer-error').textContent = '本项目没有在岗部长，无法覆盖'; return; }
  showModal(`部长覆盖 · ${b.name}`, `
    <p class="hint">自动基线 <b>${esc(fmtScore(a.baseline))}</b> 分。分数、理由、操作人都会写进审计，随时可撤销。</p>
    <label>最终分数（0-100）<input id="as-score" type="number" min="0" max="100" step="0.1" value="${a.final == null ? '' : Number(a.final).toFixed(1)}"></label>
    <label>覆盖理由（必填）<textarea id="as-reason" rows="3" placeholder="例：本月多次顶住催办，判断质量高"></textarea></label>
    <label>由哪位部长操作<select id="as-by">${opts}</select></label>
    <div class="modal-actions"><button class="btn" data-close>取消</button><button class="btn" id="as-ok">确认覆盖</button></div>
  `);
  $('as-ok').addEventListener('click', async () => {
    $('as-ok').disabled = true;
    const res = await post(`/api/projects/${encodeURIComponent(projectId)}/assessment/${encodeURIComponent(b.id)}/override`, {
      score: Number($('as-score').value), reason: $('as-reason').value, by: $('as-by').value,
    });
    $('as-ok').disabled = false;
    if (res.detail) { $('drawer-error').textContent = `覆盖失败：${errText(res.detail)}`; return; }
    hideModal();
    b.assessment = { final: res.final, baseline: res.baseline, source: res.final_source };
    refreshAssessmentBlock(b, res);
    syncScoreOnCard(b, res);
  });
}

function showStaffDrawer(b) {
  $('drawer-title').textContent = b.name;
  $('drawer-body').innerHTML = staffDetailHtml(b);
  $('drawer').hidden = false;
  document.body.classList.add('drawer-open');
  $('drawer-body').scrollTop = 0;
  bindStaffDrawer(b);
  if (b.role !== 'minister') {
    loadAssessment(b.id).then((a) => {
      if ($('drawer').hidden || !a || a.detail) return;
      refreshAssessmentBlock(b, a);
    });
  }
}

function bumpCount(el, delta) {
  const section = el.closest('.dr-sec');
  const n = section && section.querySelector('.dr-n');
  if (n) n.textContent = Math.max(0, (parseInt(n.textContent, 10) || 0) + delta);
}

async function unbindAsset(b, el) {
  el.disabled = true;
  const res = await send(`/api/experts/${encodeURIComponent(b.id)}/assets`, 'POST', { asset_id: el.dataset.unbind, on: false });
  el.disabled = false;
  if (res.detail) { $('drawer-error').textContent = `移除失败：${errText(res.detail)}`; return; }
  // 先按当前还在文档里的按钮定位分区与下拉，再更新计数，最后才移除这一行。
  // 顺序不能反：bumpCount 依赖 el.closest('.dr-sec')，行一旦移除就找不到计数节点。
  const section = el.closest('.dr-sec');
  const assetId = el.dataset.unbind;
  const kind = section?.querySelector('[data-pick]')?.dataset.pick
    || el.dataset.listKind || inferAssetKind(assetId);
  bumpCount(el, -1);
  const row = el.closest('.dr-item');
  if (row) row.remove();
  if (assetsCache) { const a = assetsCache.find((x) => x.id === assetId); if (a) a.used_by = (a.used_by || []).filter((x) => x !== b.id); }
  // 把这份资产放回下拉；若该分区原本没有下拉（池子为空），先把"暂无可添加"提示换成下拉
  let picker = $('drawer-body').querySelector(`[data-pick="${kind}"]`);
  if (!picker) {
    const nothing = $('drawer-body').querySelector(`[data-nothing="${kind}"]`);
    if (nothing) {
      picker = document.createElement('select');
      picker.className = 'dr-pick';
      picker.dataset.pick = kind;
      const head = document.createElement('option');
      head.value = '';
      head.textContent = `+ 添加${KIND_NAME[kind] || kind}`;
      picker.appendChild(head);
      nothing.replaceWith(picker);
    }
  }
  if (picker && !picker.querySelector(`option[value="${CSS.escape(assetId)}"]`)) {
    const asset = (assetsCache || []).find((x) => x.id === assetId);
    const label = asset ? (asset.name || asset.id) + (asset.name && asset.name !== asset.id ? ' · ' + asset.id : '') : assetId;
    const opt = document.createElement('option');
    opt.value = assetId; opt.textContent = label;
    picker.appendChild(opt);
    picker.hidden = false;
    if (!picker.dataset.bound) {
      picker.dataset.bound = '1';
      picker.addEventListener('change', () => onPickAsset(b, picker));
    }
  }
}

function inferAssetKind(assetId) {
  const a = (assetsCache || []).find((x) => x.id === assetId);
  return a ? a.kind : 'skill';
}

function bindStaffDrawer(b) {
  const body = $('drawer-body');
  $('drawer-error').textContent = '';
  body.querySelectorAll('[data-edit]').forEach((el) => el.addEventListener('click', () => openExpertEdit(el.dataset.edit)));
  body.querySelectorAll('[data-status]').forEach((el) => el.addEventListener('click', async () => {
    const to = el.dataset.to;
    if (to === 'retired' && !window.confirm(`停用 ${b.name}？文件与历史都保留，随时可以恢复。`)) return;
    el.disabled = true;
    const res = await send(`/api/experts/${encodeURIComponent(el.dataset.status)}/status`, 'POST', { status: to });
    if (res.detail) { el.disabled = false; return; }
    if (to === 'retired') staffFilter.retired = true;
    await renderStaff();
    const row = staffRows.find((x) => x.id === b.id);
    if (row) showStaffDrawer(row); else hideStaffDrawer();
  }));
  body.querySelectorAll('[data-remove-seat]').forEach((el) => el.addEventListener('click', async () => {
    const dept = el.dataset.removeSeat;
    if (!window.confirm(`把 ${b.name} 从「${DEPT_NAME[dept] || dept}」移除？只是不在本部门上岗，专家档案和资产都保留，之后可再安排。`)) return;
    el.disabled = true;
    const res = await send(
      `/api/projects/${encodeURIComponent(projectId)}/depts/${encodeURIComponent(dept)}/experts/${encodeURIComponent(b.id)}`,
      'DELETE'
    );
    el.disabled = false;
    if (res.detail) { $('drawer-error').textContent = errText(res.detail); return; }
    hideStaffDrawer();
    await renderStaff();
  }));
  body.querySelectorAll('[data-unbind]').forEach((el) => el.addEventListener('click', () => unbindAsset(b, el)));
  body.querySelectorAll('[data-pick]').forEach((el) => el.addEventListener('change', () => onPickAsset(b, el)));
}

/* 在下拉里选了一份资产：挂上去，就地追加一行、计数 +1，抽屉不重绘，可连续挂下一份 */
async function onPickAsset(b, el) {
  const body = $('drawer-body');
  const assetId = el.value;
  if (!assetId) return;
  const kind = el.dataset.pick;
  el.disabled = true;
  const res = await send(`/api/experts/${encodeURIComponent(b.id)}/assets`, 'POST', { asset_id: assetId, on: true });
  el.disabled = false;
  if (res.detail) { $('drawer-error').textContent = `添加失败：${errText(res.detail)}`; el.value = ''; return; }
  const opt = el.querySelector(`option[value="${CSS.escape(assetId)}"]`);
  const name = opt ? opt.textContent.split(' · ')[0] : assetId;
  if (opt) opt.remove();
  el.value = '';
  const ul = body.querySelector(`[data-list="${kind}"]`);
  if (ul) {
    const li = document.createElement('li');
    li.className = 'dr-item';
    const idSpan = document.createElement('span');
    idSpan.className = 'dr-id';
    idSpan.textContent = name;
    const viaSpan = document.createElement('span');
    viaSpan.className = 'dr-via';
    viaSpan.textContent = '归属';
    const del = document.createElement('button');
    del.className = 'dr-x';
    del.dataset.unbind = assetId;
    del.title = '从这位专家名下移除';
    del.textContent = '×';
    del.addEventListener('click', () => unbindAsset(b, del));
    li.append(idSpan, viaSpan, del);
    ul.appendChild(li);
  }
  bumpCount(el, 1);
  // 同步缓存，避免下次重绘时这张卡还是旧的
  if (assetsCache) { const a = assetsCache.find((x) => x.id === assetId); if (a && !a.used_by.includes(b.id)) a.used_by.push(b.id); }
  // 挂完最后一份：把空下拉换成提示，而不是直接删掉元素（删了就没法在移除后恢复）
  if (!el.querySelector('option[value]:not([value=""])')) {
    const nothing = document.createElement('p');
    nothing.className = 'dr-nothing';
    nothing.dataset.nothing = kind;
    nothing.textContent = `暂无可添加的${KIND_NAME[kind] || kind} · 该类型资产已全部挂载`;
    el.replaceWith(nothing);
  }
}

async function openExpertEdit(id) {
  const d = await api(`/api/experts/${encodeURIComponent(id)}`);
  if (d.detail) { showModal('无法编辑', `<p class="danger-text">${esc(errText(d.detail))}</p><div class="modal-actions"><button data-close class="btn">关闭</button></div>`); return; }
  const models = await cachedApi('/api/models');
  const modelOpts = (models.models || []).filter((m) => m.enabled).map((m) =>
    `<option value="${esc(m.id)}" ${d.model === m.id ? 'selected' : ''}>${esc(m.name)} · ${esc(m.id)}</option>`).join('');
  const sec = d.sections || {};
  const persona = d.persona || {};
  showModal(`编辑 · ${d.name}`, `
    <div class="form-grid">
      <label>姓名<input id="ex-name" value="${esc(d.name)}"></label>
      <label>使用模型<select id="ex-model"><option value="" ${d.model ? '' : 'selected'}>系统默认</option>${modelOpts}<option value="none" ${d.model === 'none' ? 'selected' : ''}>不使用模型（不接派单）</option></select></label>
    </div>
    <label class="field-top">能力标签（逗号分隔）<input id="ex-tags" value="${esc((d.expertise || []).join(', '))}"></label>
    <label class="field-top">职责（干什么）<textarea id="ex-duty" rows="3">${esc(sec['职责'] || '')}</textarea></label>
    <label class="field-top">边界（不干什么）<textarea id="ex-bound" rows="3">${esc(sec['边界'] || '')}</textarea></label>
    <label class="field-top">人格（怎么说话、怎么判断）<textarea id="ex-persona" rows="5">${esc(persona.body || '')}</textarea></label>
    <label class="check"><input type="checkbox" id="ex-always" ${persona.always_on ? 'checked' : ''}> 常驻注入（每次调用都带上）</label>
    <p class="hint">保存后立刻影响下一次派单。选「不使用模型」的人不接派单——会从流程台派单下拉里隐藏，派给他也会被后端拒绝。输入/输出两段不在表单里，保持原样。</p>
    <div class="modal-actions"><button id="ex-save" class="btn primary">保存</button><button data-close class="btn">取消</button></div>
    <div id="ex-result"></div>`);
  $('ex-save').addEventListener('click', async () => {
    const payload = {
      name: $('ex-name').value.trim(),
      model: $('ex-model').value,
      expertise: $('ex-tags').value,
      sections: { 职责: $('ex-duty').value, 边界: $('ex-bound').value },
      persona: { body: $('ex-persona').value, always_on: $('ex-always').checked },
    };
    if (!payload.name) { $('ex-result').innerHTML = '<p class="danger-text">姓名必填</p>'; return; }
    $('ex-save').disabled = true;
    const res = await send(`/api/experts/${encodeURIComponent(id)}`, 'PATCH', payload);
    $('ex-save').disabled = false;
    if (res.detail) { $('ex-result').innerHTML = `<p class="danger-text">保存失败：${esc(errText(res.detail))}</p>`; return; }
    hideModal();
    await renderStaff();
    const row = staffRows.find((x) => x.id === id);
    if (row) showStaffDrawer(row);
  });
}

async function openSetMinister(dept) {
  const all = await cachedApi('/api/experts');
  const d = staffDeptData.find((x) => x.dept === dept);
  const taken = new Set([...(d?.experts || []).map((e) => e.id)]);
  const current = d?.minister?.id || '';
  // 本部门固定部长（departments.yaml 的 minister）：下拉里只给这一位，
  // 其他专家一律过滤。固定部长是公司级常设岗，可跨项目任同一部门部长。
  const fixedId = DEPT_FIXED_MINISTER[dept] || '';
  const fixedPerson = fixedId ? (all || []).find((x) => x.id === fixedId) : null;
  // 固定部长卡不在可选列表里（缺卡/停用）时退回原规则，避免弹窗完全没选项。
  const pool = fixedPerson ? [fixedPerson] : (all || []).filter((x) => {
    if (x.id === current) return true;
    if (x.status && x.status !== 'active') return false;
    const usedBy = x.used_by || [];
    return !usedBy.length || usedBy.includes(projectId);
  });
  const opts = pool.map((x) => {
    const isExpert = taken.has(x.id);
    const same = x.id === current;
    const isFixed = x.id === fixedId;
    const tags = [
      same ? '现任' : '',
      isFixed ? '固定部长' : '',
      isExpert ? '本部门专家，将自动卸下专家席' : '',
    ].filter(Boolean);
    return `<option value="${esc(x.id)}" ${same ? 'selected' : ''}>${esc(x.name)}（${esc(x.id)}）${tags.length ? ' · ' + tags.join(' · ') : ''}</option>`;
  }).join('');
  const fixedHint = fixedPerson
    ? `本部门固定部长为 ${esc(fixedPerson.name)}（${esc(fixedPerson.id)}），不另选他人。`
    : '同一人不能既当部长又在本部门当专家。';
  const currentNote = current && fixedId && current !== fixedId
    ? `<p class="hint">当前在岗部长是 ${esc(d.minister.name)}（${esc(current)}），不是固定部长；确认后将换成固定部长。</p>`
    : '';
  showModal(`${current ? '更换部长' : '设置部长'} · ${DEPT_NAME[dept] || dept}`, `
    <p class="hint">部长管人、不接具体任务。${fixedHint}</p>${currentNote}
    <label class="field-top">选择部长
      <select id="sm-expert">${opts || '<option value="">无可选人选</option>'}</select>
    </label>
    <div class="modal-actions"><button id="sm-save" class="btn primary" ${pool.length ? '' : 'disabled'}>确认</button><button data-close class="btn">取消</button></div>
    <div id="sm-result"></div>`);
  $('sm-save').addEventListener('click', async () => {
    const expertId = $('sm-expert').value;
    if (!expertId) return;
    $('sm-save').disabled = true;
    const res = await send(`/api/projects/${encodeURIComponent(projectId)}/depts/${encodeURIComponent(dept)}/minister`, 'POST', { expert_id: expertId });
    $('sm-save').disabled = false;
    if (res.detail) { $('sm-result').innerHTML = `<p class="danger-text">更换失败：${esc(errText(res.detail))}</p>`; return; }
    hideModal();
    await renderStaff();
  });
}

async function openAddExpert(dept) {
  const all = await cachedApi('/api/experts');
  // 本项目已上岗的人不进候选池（含各部门部长）；固定部长（管人的）也不进专家席；
  // 别的项目专属的人也不列，借来的人不在本项目发牌名单里，坐下也调不动。
  const fixedMinisters = new Set(Object.values(DEPT_FIXED_MINISTER).filter(Boolean));
  const onDuty = new Set();
  (staffDeptData || []).forEach((sd) => {
    if (sd.minister) onDuty.add(sd.minister.id);
    (sd.experts || []).forEach((e) => onDuty.add(e.id));
  });
  const pool = (all || []).filter((x) => {
    if (onDuty.has(x.id) || fixedMinisters.has(x.id)) return false;
    if (x.status && x.status !== 'active') return false;
    const usedBy = x.used_by || [];
    return !usedBy.length || usedBy.includes(projectId);
  });
  showModal(`添加专家 · ${DEPT_NAME[dept] || dept}`, `
    <p class="hint">只列尚未上岗的做事专家：部长（含各部门固定部长）与本项目已在岗的人都不在选项里。</p>
    <label class="field-top">选择专家
      <select id="ae-expert">
        ${pool.length ? pool.map((x) => `<option value="${esc(x.id)}">${esc(x.name)}（${esc(x.id)}）</option>`).join('') : '<option value="">无可添加专家</option>'}
      </select>
    </label>
    <label class="check"><input type="checkbox" id="ae-create-new"> 名单里没有？去新建一位</label>
    <div class="modal-actions"><button id="ae-save" class="btn primary" ${pool.length ? '' : 'disabled'}>加入部门</button><button data-close class="btn">取消</button></div>
    <div id="ae-result"></div>`);
  $('ae-create-new').addEventListener('change', (e) => {
    if (e.target.checked) { hideModal(); openNewExpert(); }
  });
  $('ae-save').addEventListener('click', async () => {
    const expertId = $('ae-expert').value;
    if (!expertId) return;
    $('ae-save').disabled = true;
    const res = await send(`/api/projects/${encodeURIComponent(projectId)}/depts/${encodeURIComponent(dept)}/experts`, 'POST', { expert_id: expertId });
    $('ae-save').disabled = false;
    if (res.detail) { $('ae-result').innerHTML = `<p class="danger-text">添加失败：${esc(errText(res.detail))}</p>`; return; }
    hideModal();
    await renderStaff();
  });
}

function openNewExpert() {
  showModal('新建专家', `
    <div class="form-grid">
      <label>专家 ID（小写字母/数字/连字符，落盘后不可改）<input id="nx-id" placeholder="例如 data-auditor"></label>
      <label>姓名<input id="nx-name" placeholder="例如 数据审计"></label>
    </div>
    <label class="field-top">能力标签（逗号分隔）<input id="nx-tags" placeholder="对账, 异常定位"></label>
    <label class="field-top">职责<textarea id="nx-duty" rows="3" placeholder="他负责判断什么"></textarea></label>
    <label class="field-top">边界<textarea id="nx-bound" rows="2" placeholder="他不能做什么"></textarea></label>
    <label class="field-top">人格<textarea id="nx-persona" rows="4" placeholder="怎么说话、看什么当依据"></textarea></label>
    <p class="hint">建好只注册在资产池，不会自动上岗。要进项目，去「接入新项目」或排班配置里加座位。</p>
    <div class="modal-actions"><button id="nx-save" class="btn primary">创建</button><button data-close class="btn">取消</button></div>
    <div id="nx-result"></div>`);
  $('nx-save').addEventListener('click', async () => {
    const payload = {
      id: $('nx-id').value.trim(),
      name: $('nx-name').value.trim(),
      expertise: $('nx-tags').value,
      sections: { 职责: $('nx-duty').value, 边界: $('nx-bound').value },
      persona: { body: $('nx-persona').value },
    };
    $('nx-save').disabled = true;
    const res = await send('/api/experts', 'POST', payload);
    $('nx-save').disabled = false;
    if (res.detail) { $('nx-result').innerHTML = `<p class="danger-text">创建失败：${esc(errText(res.detail))}</p>`; return; }
    assetsCache = null;
    hideModal();
    await renderStaff();
  });
}

function hideStaffDrawer() {
  $('drawer').hidden = true;
  document.body.classList.remove('drawer-open');
}

async function renderStaff() {
  const data = await cachedApi(`/api/projects/${encodeURIComponent(projectId)}/staff`);
  if (!assetsCache) assetsCache = await cachedApi('/api/assets').catch(() => []);
  const flat = [];
  data.forEach((d) => {
    if (d.minister) flat.push(d.minister);
    d.experts.forEach((e) => flat.push(e));
  });
  staffRows = flat;
  // 部门骨架固定展示：没建在岗卡、没有在岗员工也要看得到部门，才能继续安排人。
  const deptList = DEPT_KEYS.map((key) => data.find((x) => x.dept === key) || {
    dept: key, status: '', minister: null, experts: [],
  }).concat(data.filter((x) => !DEPT_KEYS.includes(x.dept)));
  staffDeptData = deptList;

  $('tab-body').innerHTML = `<div class="staff-tools">
      <input id="sf-q" placeholder="搜索姓名 / id / 能力 / 资产" value="${esc(staffFilter.q)}">
      <select id="sf-role"><option value="all">全部角色</option><option value="minister" ${staffFilter.role === 'minister' ? 'selected' : ''}>部长</option><option value="expert" ${staffFilter.role === 'expert' ? 'selected' : ''}>专家</option></select>
      <select id="sf-status"><option value="all">全部状态</option><option value="busy" ${staffFilter.status === 'busy' ? 'selected' : ''}>任务中</option><option value="idle" ${staffFilter.status === 'idle' ? 'selected' : ''}>空闲</option><option value="off" ${staffFilter.status === 'off' ? 'selected' : ''}>休息</option></select>
      <label class="check"><input type="checkbox" id="sf-retired" ${staffFilter.retired ? 'checked' : ''}> 含已停用</label>
      <span class="st-count" id="sf-count"></span>
    </div>
    <div id="staff-list"></div>`;

  const match = (b) => {
    if (!b) return false;
    const { q, role, status } = staffFilter;
    if (!staffFilter.retired && b.retired) return false;
    if (role !== 'all' && b.role !== role) return false;
    if (status !== 'all' && b.status !== status) return false;
    if (q) {
      const hay = `${b.name} ${b.id} ${(b.expertise || []).join(' ')} ${b.dutyText || ''} ${b.boundary || ''}`.toLowerCase();
      if (hay.indexOf(q.toLowerCase()) < 0) return false;
    }
    return true;
  };

  const draw = () => {
    const shown = flat.filter(match);
    $('sf-count').textContent = `显示 ${shown.length} / 共 ${flat.length}`;

    const map = deptList.map((d, key_i) => {
      const key = d.dept;
      const mins = d.minister ? 1 : 0;
      const exps = d.experts.filter((e) => !e.retired);
      const on = mins + exps.length;
      const tone = deptTone(key, key_i);
      return `<button type="button" class="sm-card ${on ? '' : 'dim'}" data-dept-jump="${esc(key)}" title="点击跳到${esc(DEPT_NAME[key] || key)}" style="--dept-bg:var(${tone[0]});--dept-fg:var(${tone[1]})">
        <span class="sm-ico">${esc((DEPT_NAME[key] || key).slice(0, 1))}</span>
        <span class="sm-body"><b>${esc(DEPT_NAME[key] || key)}</b><small>${on ? esc(DEPT_ROLE[key] || '') : '待配置'}</small></span>
        <span class="sm-num"><b>${on}</b><small>在岗</small></span>
      </button>`;
    }).join('');

    const configured = deptList.filter((d) => d.minister || d.experts.some((e) => !e.retired)).length;
    const blocks = deptList.map((d, di) => {
      const minister = d.minister && match(d.minister) ? ministerRow(d.minister) : '';
      const experts = d.experts.filter(match);
      // 没有在岗人员也渲染部门：保留部门名与「设置部长」入口，否则空部门直接消失。
      const active = d.experts.filter((e) => !e.retired).length;
      const assets = (d.minister ? assetCounts(d.minister).total : 0)
        + d.experts.reduce((sum, e) => sum + assetCounts(e).total, 0);
      const scores = [d.minister, ...d.experts]
        .filter((x) => x && !x.retired && x.assessment && x.assessment.final != null)
        .map((x) => Number(x.assessment.final));
      const avg = scores.length ? Math.round(scores.reduce((a, b) => a + b, 0) / scores.length) : null;
      // 部门职能标签：由本部门专家真实能力聚合，不编造
      const funcs = [...new Set(d.experts.flatMap((e) => e.expertise || []))].slice(0, 5);
      const idx = String(di + 1).padStart(2, '0');
      const tone = deptTone(d.dept, di);
      const toneStyle = tone ? `style="--dept-bg:var(${tone[0]});--dept-fg:var(${tone[1]})"` : '';
      const addBar = d.minister
        ? `<div class="dept-add"><button class="btn tiny" data-set-minister="${esc(d.dept)}">更换部长</button><button class="btn tiny" data-add-expert="${esc(d.dept)}">+ 添加专家</button><span class="dept-add-hint">由 ${esc(d.minister.name)} 管理</span></div>`
        : `<div class="dept-add"><button class="btn tiny" data-set-minister="${esc(d.dept)}">+ 设置部长</button><button class="btn tiny" data-add-expert="${esc(d.dept)}">+ 添加专家</button><span class="dept-add-hint">本部门尚未设部长</span></div>`;
      return `<div class="dept-block" data-dept-block="${esc(d.dept)}" ${toneStyle}>
          <div class="dept-head">
            <span class="dept-no">${idx}</span>
            <span class="dept-ico">${esc((DEPT_NAME[d.dept] || d.dept).slice(0, 1))}</span>
            <span class="dept-title"><b>${esc(DEPT_NAME[d.dept] || d.dept)}</b><small>${esc(DEPT_ROLE[d.dept] || '')}</small></span>
            <span class="dept-stats">
              <span><i>部长</i> <b>${d.minister ? 1 : 0}</b></span>
              <span><i>专家</i> <b>${active}</b></span>
              <span><i>在岗</i> <b>${(d.minister ? 1 : 0) + active}</b></span>
              <span><i>资产</i> <b>${assets}</b></span>
              ${avg != null ? `<span><i>均分</i> <b>${avg}</b></span>` : ''}
            </span>
          </div>
          <div class="dept-body">
            ${funcs.length ? `<div class="dept-funcs"><span class="df-l">部门职能</span>${funcs.map((t) => `<span class="df-chip">${esc(t)}</span>`).join('')}</div>` : ''}
            ${minister}
            ${addBar}
            ${experts.length ? `<div class="mcards">${experts.map(expertCard).join('')}</div>` : ''}
          </div>
        </div>`;
    }).join('');

    $('staff-list').innerHTML = `<div class="staff-board">
      <div class="staff-map">
        <div class="sm-hd"><b>部门版图</b><span>${deptList.length} 个部门 · ${configured} 个已配置在岗 · 下方按部门分区平铺全部明细</span></div>
        <div class="sm-grid">${map}</div>
      </div>
      ${blocks}
    </div>`;

    $('staff-list').querySelectorAll('[data-expert]').forEach((el) => el.addEventListener('click', () => {
      const b = flat.find((x) => x.id === el.dataset.expert && x.dept === el.dataset.dept);
      if (b) showStaffDrawer(b);
    }));

    $('staff-list').querySelectorAll('[data-add-expert]').forEach((el) => el.addEventListener('click', () => openAddExpert(el.dataset.addExpert)));
    $('staff-list').querySelectorAll('[data-set-minister]').forEach((el) => el.addEventListener('click', () => openSetMinister(el.dataset.setMinister)));
    $('staff-list').querySelectorAll('[data-dept-jump]').forEach((el) => el.addEventListener('click', () => {
      const target = $('staff-list').querySelector(`[data-dept-block="${CSS.escape(el.dataset.deptJump)}"]`);
      if (!target) return;
      const mapEl = $('staff-list').querySelector('.staff-map');
      const topH = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--top-h')) || 56;
      const offset = topH + (mapEl ? mapEl.getBoundingClientRect().height : 0) + 14;
      const y = target.getBoundingClientRect().top + window.scrollY - offset;
      window.scrollTo({ top: Math.max(0, y), behavior: 'smooth' });
    }));
  };

  $('sf-q').addEventListener('input', (e) => {
    staffFilter.q = e.target.value;
    window.clearTimeout(renderStaff._t);
    renderStaff._t = window.setTimeout(draw, 280);
  });
  $('sf-role').addEventListener('change', (e) => { staffFilter.role = e.target.value; draw(); });
  $('sf-status').addEventListener('change', (e) => { staffFilter.status = e.target.value; draw(); });
  $('sf-retired').addEventListener('change', (e) => { staffFilter.retired = e.target.checked; draw(); });
  if (!renderStaff._drawerBound) {
    $('drawer').querySelectorAll('[data-close-drawer]').forEach((el) => el.addEventListener('click', hideStaffDrawer));
    renderStaff._drawerBound = true;
  }
  draw();
  if (pendingExpert) {
    const target = flat.find((x) => x.id === pendingExpert);
    if (target) showStaffDrawer(target);
    pendingExpert = null;
  }
}

/* ---------- 流程台 ---------- */
async function renderFlows() {
  if (!sopsCache) sopsCache = await cachedApi('/api/sops');
  if (!catalogCache) catalogCache = await cachedApi('/api/catalog');
  const flows = await api(`/api/projects/${encodeURIComponent(projectId)}/flows`);
  if (!activeFlowId || !flows.find((f) => f.run_id === activeFlowId)) activeFlowId = flows.length ? flows[0].run_id : null;
  if (activeFlowId) activeFlow = await api(`/api/flows/${encodeURIComponent(activeFlowId)}`).catch(() => null);
  else activeFlow = null;

  const shown = flows.filter((f) => flowFilter === 'all' || (flowFilter === 'running' ? f.status === 'in_progress' : f.status === 'done'));
  const list = shown.map((f) => {
    const total = Number(f.total_steps || 0);
    const finished = Number(f.done_steps || 0);
    const skipped = Number(f.skipped_steps || 0);
    const settled = finished + skipped;
    // 进度按实际处理过的步骤算：提前结案不该显示成 100%。
    const pct = total ? Math.round(settled / total * 100) : 0;
    const meta = f.status === 'done'
      ? (settled === total ? (skipped ? `全部完成（跳过 ${skipped} 步）` : '全部完成') : `已结案 · 完成 ${finished}/${total} 步`)
      : `步骤 ${f.current_step || 1}/${total || '—'}`;
    const sub = [flowContextSummary(f), meta].filter(Boolean).join(' · ');
    return `<button class="flow-pick ${f.run_id === activeFlowId ? 'on' : ''}" data-flow="${esc(f.run_id)}" title="流程编号 ${esc(f.run_id)}">
      <span class="fp-top"><span class="fp-id">${esc(flowDisplayTitle(f))}</span><span class="tag ${f.status === 'done' ? 'done' : 'ready'}">${f.status === 'done' ? '已结案' : '进行中'}</span></span>
      <span class="fp-meta">${esc(sub)}</span>
      <span class="fp-bar"><i style="width:${pct}%" class="${f.status === 'done' && settled < total ? 'stopped' : ''}"></i></span>
    </button>`;
  }).join('');
  const tabs = [['all', '全部', flows.length], ['running', '进行中', flows.filter((f) => f.status === 'in_progress').length], ['done', '已结案', flows.filter((f) => f.status === 'done').length]];
  $('tab-body').innerHTML = `
    <div class="card">
      <div class="card-head"><h2>人工编排</h2><button id="flow-new" class="btn primary">+ 新建流程</button></div>
      <p class="card-sub">SOP 只是给人看的菜单。每一步由人决定派给谁、看完结论才推进；系统不自动往下跑。每次点击都记 operator 与时间。</p>
    </div>
    <div class="tabs">${tabs.map(([id, label, n]) => `<button data-ff="${id}" class="${flowFilter === id ? 'on' : ''}">${label} ${n}</button>`).join('')}</div>
    <div class="flow-board">
      <div class="flow-list">${shown.length ? list : '<p class="empty-line">这个筛选下没有流程。</p>'}</div>
      <div class="flow-detail" id="flow-detail">${activeFlow ? renderFlowDetail(activeFlow) : '<div class="card"><p class="empty-line">还没有流程。点「新建流程」选一份 SOP 开始。</p></div>'}</div>
    </div>`;
  $('flow-new').addEventListener('click', openFlowForm);
  $('tab-body').querySelectorAll('[data-ff]').forEach((b) => b.addEventListener('click', () => { flowFilter = b.dataset.ff; renderFlows(); }));
  $('tab-body').querySelectorAll('[data-flow]').forEach((b) => b.addEventListener('click', async () => {
    activeFlowId = b.dataset.flow;
    await renderFlows();
  }));
  bindFlowActions();
}

function renderFlowDetail(f) {
  const expertOpts = (sopsCache || []).flatMap((s) => s.steps).map((s) => s.expert);
  // 标了「不使用模型」的人不接派单：从派单下拉里隐藏，别让人选中后被后端拒。
  const noModelIds = new Set((catalogCache ? catalogCache.experts : []).filter((e) => e.model === 'none').map((e) => e.id));
  const allExperts = [...new Set([...expertOpts, ...(catalogCache ? catalogCache.experts.map((e) => e.id) : [])])].filter((id) => !noModelIds.has(id));
  const closed = f.status === 'done';
  const lastStep = f.steps.length ? Math.max(...f.steps.map((s) => s.step)) : 0;
  const closeEv = (f.events || []).find((e) => e.kind === 'close');
  const unfinished = f.steps.filter((s) => s.status !== 'done' && s.status !== 'skipped').length;
  const skippedCount = f.steps.filter((s) => s.status === 'skipped').length;
  const steps = f.steps.map((s) => {
    // 结案后没做完的步骤显示「已终止」，已跳过保持「已跳过」，不再给按钮。
    const skipped = s.status === 'skipped';
    const stopped = closed && s.status !== 'done' && !skipped;
    const markCls = s.status === 'done' ? 'done' : (skipped ? 'skipped' : (stopped ? 'stopped' : (s.status === 'ready' ? 'ready' : '')));
    const tagCls = s.status === 'done' ? 'done' : (skipped ? 'stopped' : (stopped ? 'stopped' : (s.status === 'ready' ? 'ready' : 'waiting')));
    const statusTag = skipped ? '已跳过' : (stopped ? '已终止' : ({ done: '已完成', ready: '待派', waiting: '未开始' }[s.status] || s.status));
    const markText = s.status === 'done' ? '✓' : (skipped ? '—' : (stopped ? '×' : s.step));
    let upstream = '';
    if (s.input_from) {
      const prev = f.steps.find((x) => x.step === s.input_from);
      const text = prev && prev.finding ? `${prev.finding.conclusion || ''}（${prev.finding.confidence ?? '—'}）`
        : (prev && prev.status === 'skipped' ? '上游步骤已跳过' : (stopped ? '流程已结束' : '等待上游结论'));
      upstream = `<div class="upstream-box"><div class="ub-title">上游输入 ← 步骤 ${s.input_from} 结论</div>${esc(text)}</div>`;
    }
    let finding = '';
    if (s.finding) {
      const fv = splitVerdict(s.finding.conclusion);
      const evs = enrichEvidence(s.finding.evidence, f.context);
      const ev = evs.map((e) => `<li>${esc(e)}</li>`).join('');
      const ch = s.finding.proposed_change || {};
      const action = ch.action
        ? `<div class="fb-section"><div class="fb-label">建议动作</div><div class="fb-action">${esc(String(ch.action))}${ch.executed ? ' <span class="tag danger">已执行</span>' : ''}</div></div>`
        : '';
      finding = `<div class="finding-box">
        <div class="fb-title">结论单 · 请求编号 ${esc(s.finding.run_id || s.run_id || `${f.run_id}-s${s.step}`)}</div>
        <div class="fb-conclusion">${fv.verdict ? `<span class="tag ${VERDICT_TONE[fv.verdict] || ''} fb-verdict">${esc(fv.verdict)}</span>` : ''}<span class="fb-text">${esc(fv.body || '（无结论）')}</span></div>
        ${ev ? `<div class="fb-section"><div class="fb-label">核查要点</div><ol class="evidence">${ev}</ol></div>` : ''}
        ${action}
        <div class="fb-meta">置信度 ${esc(s.finding.confidence ?? '—')}（依据充分度） · 派给 ${esc(expertCnName(s.expert))}${s.definition_hash ? ` · 口径指纹 ${esc(s.definition_hash)}` : ''}${s.operator ? ` · ${esc(s.operator)}` : ''}</div>
      </div>`;
    }
    const chosen = s.status === 'ready' ? chosenStepExpert(f, s) : s.expert;
    let actions = '';
    if (!closed && s.status === 'ready') {
      actions = `<div class="flow-actions">
        <button class="flow-btn primary" data-dispatch="${s.step}">派发给 ${esc(expertCnName(chosen))}</button>
        <button class="flow-btn" data-skip="${s.step}">跳过</button>
      </div>`;
    } else if (!closed && s.status === 'done') {
      // 按钮写明点下去会发生什么，最后一步直接说「完成并结案」。
      const tail = s.step === lastStep ? '完成并结案' : '看完结论 · 推进';
      actions = `<div class="flow-actions">
        <button class="flow-btn" data-advance="${s.step}">${tail}</button>
        <button class="flow-btn" data-retry="${s.step}">重试</button>
        <button class="flow-btn" data-rollback="${s.step}">回退</button>
      </div>`;
    } else if (!closed && s.status === 'skipped') {
      actions = `<div class="flow-actions">
        <button class="flow-btn" data-retry="${s.step}">重试</button>
        <button class="flow-btn" data-rollback="${s.step}">回退</button>
      </div>`;
    }
    return `<div class="flow-step ${stopped ? 'is-stopped' : ''}${skipped ? ' is-skipped' : ''}">
      <div class="step-mark ${markCls}">${esc(markText)}</div>
      <div class="flow-step-body">
        <div class="flow-step-top">
          <span class="flow-step-title">步骤 ${s.step} · ${esc(expertCnName(chosen))}${chosen !== s.expert ? ' <span class="muted">（已更换）</span>' : ''}</span>
          <span class="flow-step-side">
            ${!closed && s.status === 'ready' ? `<button class="flow-expert-switch" data-switch-expert="${s.step}" title="更换这一步的派单专家">更换专家</button>` : ''}
            <span class="tag ${tagCls}">${statusTag}</span>
          </span>
        </div>
        <p class="flow-q">${s.question ? esc(s.question) : '<span class="muted">派单时按专家卡口径（职责、输入、输出、边界）自动生成问题，修改专家后下一步即生效。</span>'}</p>${upstream}${finding}${actions}
      </div>
    </div>`;
  }).join('');
  const closeBanner = closed ? `<div class="flow-closed">
    <b>${closeEv ? '提前结案' : '流程已完成'}</b>
    <span>${closeEv ? `由 ${esc(closeEv.operator || f.operator)} 于 ${esc(closeEv.at)} 结束` : `全部 ${f.steps.length} 步已处理${skippedCount ? `（跳过 ${skippedCount} 步）` : ''}`}${unfinished ? ` · 剩余 ${unfinished} 步未执行` : ''}</span>
  </div>` : '';
  const events = (f.events || []).map((e) => `<div class="event-row">
    <span class="ev-at">${esc(e.at)}</span><span class="ev-kind ev-${esc(e.kind)}">${esc(e.label || e.kind)}</span>
    <span class="muted">${esc(e.operator || '')}${e.step ? ` · 步骤 ${e.step}` : ''}${e.expert ? ` · 派给 ${esc(expertCnName(e.expert))}` : ''}</span>
  </div>`).join('');
  return `<div class="card">
    <div class="card-head"><h2>${esc(flowDisplayTitle(f))}</h2><span class="tag ${closed ? 'done' : 'ready'}">${closed ? '已结案' : '进行中'}</span></div>
    <p class="card-sub">${esc([flowContextSummary(f), `模板 ${sopNameOf(f.sop_id)}`, `建流程 ${f.operator || '—'}`].filter(Boolean).join(' · '))}</p>${closeBanner}${steps}
    ${closed
      ? `<div class="flow-actions flow-foot"><button class="flow-btn" data-reopen-flow="1">重新打开流程</button><span class="hint">重新打开后可回退或重试步骤</span></div>`
      : `<div class="flow-actions flow-foot"><button class="flow-btn danger-outline" data-close-flow="1">提前结案</button><span class="hint">结束后剩余步骤不再执行</span></div>`}
  </div>
  <div class="card"><div class="card-head"><h2>操作留痕</h2><span class="hint">append-only</span></div>${events || '<p class="empty-line">暂无留痕</p>'}</div>`;
}

function openExpertSwitch(step) {
  const f = activeFlow;
  if (!f) return;
  const s = (f.steps || []).find((x) => x.step === step);
  if (!s) return;
  const noModelIds = new Set((catalogCache?.experts || []).filter((e) => e.model === 'none').map((e) => e.id));
  const all = [...new Set([s.expert, ...((catalogCache?.experts || []).map((e) => e.id))])].filter((id) => !noModelIds.has(id));
  const current = chosenStepExpert(f, s);
  const opts = all.map((e) => `<option value="${esc(e)}" ${e === current ? 'selected' : ''}>${esc(expertCnName(e))}</option>`).join('');
  showModal(`更换专家 · 步骤 ${step}`, `
    <p class="hint">默认专家为「${esc(expertCnName(s.expert))}」，与当前任务对应；只在需要时更换。</p>
    <label>派单专家<select id="es-expert">${opts}</select></label>
    <div class="modal-actions">
      <button id="es-ok" class="btn primary">确定</button>
      <button id="es-reset" class="btn">恢复默认</button>
      <button data-close class="btn">取消</button>
    </div>`);
  $('es-ok').addEventListener('click', async () => {
    const val = $('es-expert').value;
    if (val && val !== s.expert) flowExpertPick[`${f.run_id}:${step}`] = val;
    else delete flowExpertPick[`${f.run_id}:${step}`];
    hideModal();
    await renderFlows();
  });
  $('es-reset').addEventListener('click', async () => {
    delete flowExpertPick[`${f.run_id}:${step}`];
    hideModal();
    await renderFlows();
  });
}

function flowConfirm({ title, body, okText, onOk }) {
  showModal(title, `
    <p>${body}</p>
    <div class="modal-actions">
      <button id="fm-cancel" class="btn">取消</button>
      <button id="fm-ok" class="btn primary">${esc(okText)}</button>
    </div>
    <p id="fm-err" class="danger-text" style="margin-top:8px"></p>`);
  $('fm-cancel').addEventListener('click', hideModal);
  $('fm-ok').addEventListener('click', async () => {
    const btn = $('fm-ok');
    btn.disabled = true; btn.textContent = '处理中…';
    const showErr = (msg) => {
      $('fm-err').textContent = msg;
      btn.disabled = false; btn.textContent = okText;
    };
    try {
      await onOk(showErr);
    } catch (e) {
      showErr('操作失败，请稍后重试');
    }
  });
}

function bindFlowActions() {
  $('tab-body').querySelectorAll('[data-switch-expert]').forEach((b) => b.addEventListener('click', () => openExpertSwitch(Number(b.dataset.switchExpert))));
  $('tab-body').querySelectorAll('[data-dispatch]').forEach((b) => b.addEventListener('click', async () => {
    const step = Number(b.dataset.dispatch);
    const row = (activeFlow?.steps || []).find((x) => x.step === step);
    const expert = (row && chosenStepExpert(activeFlow, row)) || '';
    b.textContent = '执行中…'; b.disabled = true;
    const res = await post(`/api/flows/${encodeURIComponent(activeFlowId)}/dispatch`, { step, expert, operator: OPERATOR });
    if (res.detail) {
      const d = res.detail;
      const msg = errText(d);
      const retry = d.retry_after_s || (d.detail && d.detail.retry_after_s) || 0;
      const wait = retry ? ` · ${retry} 秒后可试` : '';
      b.textContent = `派单失败：${msg}${wait}`;
      b.title = msg;
      b.disabled = false;
      b.classList.add('blocked-flash');
      return;
    }
    activeFlow = res; await renderFlows();
  }));
  $('tab-body').querySelectorAll('[data-advance]').forEach((b) => b.addEventListener('click', async () => {
    const step = Number(b.dataset.advance);
    const original = b.textContent;
    b.textContent = '处理中…'; b.disabled = true;
    const res = await post(`/api/flows/${encodeURIComponent(activeFlowId)}/advance`, { step, operator: OPERATOR });
    if (res.detail) {
      b.textContent = '推进失败'; b.classList.add('blocked-flash');
      b.title = errText(res.detail); b.disabled = false;
      return;
    }
    await renderFlows();
    if (res.status === 'done') flowToast('流程已完成并结案');
  }));
  $('tab-body').querySelectorAll('[data-retry]').forEach((b) => b.addEventListener('click', () => {
    const step = Number(b.dataset.retry);
    const row = (activeFlow?.steps || []).find((x) => x.step === step);
    if (!row) return;
    const expert = row.expert || chosenStepExpert(activeFlow, row) || '';
    flowConfirm({
      title: `重试步骤 ${step} · ${expertCnName(expert)}`,
      body: '将清除本步骤及后续步骤已有结论，并以新的请求编号重新调用模型。',
      okText: '确认重试',
      onOk: async (showErr) => {
        const reset = await post(`/api/flows/${encodeURIComponent(activeFlowId)}/rollback`, { step, operator: OPERATOR, action: 'retry' });
        if (reset.detail) { showErr(`重试失败：${errText(reset.detail)}`); return; }
        const res = await post(`/api/flows/${encodeURIComponent(activeFlowId)}/dispatch`, { step, expert, operator: OPERATOR });
        if (res.detail) {
          hideModal();
          await renderFlows();
          flowToast(`重试派单失败：${errText(res.detail)}`, true);
          return;
        }
        hideModal();
        activeFlow = res;
        await renderFlows();
        flowToast(`步骤 ${step} 已重试`);
      },
    });
  }));
  $('tab-body').querySelectorAll('[data-rollback]').forEach((b) => b.addEventListener('click', () => {
    const step = Number(b.dataset.rollback);
    const row = (activeFlow?.steps || []).find((x) => x.step === step);
    if (!row) return;
    flowConfirm({
      title: `回退步骤 ${step} · ${expertCnName(row.expert)}`,
      body: '将清除本步骤及后续步骤的结论，本步骤退回「待派」；已结案流程会自动重新打开。',
      okText: '确认回退',
      onOk: async (showErr) => {
        const res = await post(`/api/flows/${encodeURIComponent(activeFlowId)}/rollback`, { step, operator: OPERATOR, action: 'rollback' });
        if (res.detail) { showErr(`回退失败：${errText(res.detail)}`); return; }
        hideModal();
        activeFlow = res;
        await renderFlows();
        flowToast(`已回退到步骤 ${step}`);
      },
    });
  }));
  $('tab-body').querySelectorAll('[data-skip]').forEach((b) => b.addEventListener('click', () => {
    const step = Number(b.dataset.skip);
    flowConfirm({
      title: `跳过步骤 ${step}`,
      body: '不调用模型，直接把本步骤标记为「已跳过」并解锁下一步。',
      okText: '确认跳过',
      onOk: async (showErr) => {
        const res = await post(`/api/flows/${encodeURIComponent(activeFlowId)}/skip`, { step, operator: OPERATOR });
        if (res.detail) { showErr(`跳过失败：${errText(res.detail)}`); return; }
        hideModal();
        activeFlow = res;
        await renderFlows();
        flowToast(`已跳过步骤 ${step}`);
      },
    });
  }));
  const reopenBtn = $('tab-body').querySelector('[data-reopen-flow]');
  if (reopenBtn) reopenBtn.addEventListener('click', async () => {
    reopenBtn.disabled = true; reopenBtn.textContent = '打开中…';
    const res = await post(`/api/flows/${encodeURIComponent(activeFlowId)}/reopen`, { operator: OPERATOR });
    if (res.detail) {
      flowToast(`重新打开失败：${errText(res.detail)}`, true);
      reopenBtn.disabled = false; reopenBtn.textContent = '重新打开流程';
      return;
    }
    activeFlow = res;
    await renderFlows();
    flowToast('流程已重新打开');
  });
  const closeBtn = $('tab-body').querySelector('[data-close-flow]');
  if (closeBtn) closeBtn.addEventListener('click', () => {
    const running = (activeFlow?.steps || []).filter((s) => s.status !== 'done' && s.status !== 'skipped').length;
    showModal('提前结案', `
      <p>这条流程还有 <b>${running}</b> 步没做完。结案后步骤会标记为「已终止」，不能再派单或推进，操作会记入留痕。</p>
      <div class="modal-actions"><button id="cf-cancel" class="btn">取消</button><button id="cf-ok" class="btn danger">确认结案</button></div>
      <p id="cf-err" class="danger-text" style="margin-top:8px"></p>`);
    $('cf-cancel').addEventListener('click', hideModal);
    $('cf-ok').addEventListener('click', async () => {
      const ok = $('cf-ok');
      ok.disabled = true; ok.textContent = '结案中…';
      const res = await post(`/api/flows/${encodeURIComponent(activeFlowId)}/close`, { operator: OPERATOR });
      hideModal();
      if (res.detail) { flowToast(`结案失败：${errText(res.detail)}`, true); return; }
      await renderFlows();
      flowToast('流程已结案');
    });
  });
}

async function openFlowForm() {
  if (!sopsCache) sopsCache = await cachedApi('/api/sops');
  if (!catalogCache) catalogCache = await cachedApi('/api/catalog');
  if (!projectsCache.length) projectsCache = await cachedApi('/api/projects');
  const sops = sopsForCurrentProject(sopsCache || []);
  if (!sops.length) {
    showModal('新建流程', `<p class="empty-line">当前项目还没有可用的 SOP。先在「资产库」里为项目添加或归属一份 SOP。</p><div class="modal-actions"><button data-close class="btn">关闭</button></div>`);
    return;
  }
  const ctxFor = (sopId) => {
    const sop = sops.find((s) => s.id === sopId);
    if (!sop) return [];
    return [...new Set(sop.steps.flatMap((s) => Array.from(s.question.matchAll(/\{(\w+)\}/g)).map((m) => m[1])))];
  };
  const ctxHtml = (keys) => keys.length
    ? keys.map((k) => `<label>${esc(k)}<input id="fc-${esc(k)}" placeholder="例如 ${k === 'nav' ? '1.05' : '值'}"></label>`).join('')
    : '<p class="empty-line">这份 SOP 不需要额外参数</p>';
  const sopOpts = sops.map((s) => `<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('');
  const firstId = sops[0].id;
  const autoRunId = (sopId) => {
    const base = String(sopId).split('@')[0].toLowerCase().replace(/[^a-z0-9-]+/g, '-');
    const d = new Date();
    const stamp = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}${String(d.getDate()).padStart(2, '0')}${String(d.getHours()).padStart(2, '0')}${String(d.getMinutes()).padStart(2, '0')}${String(d.getSeconds()).padStart(2, '0')}`;
    return `flow-${base}-${stamp}`;
  };
  showModal('新建流程', `
    <label class="field-top">任务标题<input id="fc-title" placeholder="例如：需求修改成题材名词" required></label>
    <label class="field-top">SOP 菜单<select id="fc-sop">${sopOpts}</select></label>
    <div class="form-section">初始 context（仅填充该 SOP 问题里的变量）</div>
    <div id="fc-ctx">${ctxHtml(ctxFor(firstId))}</div>
    <div class="modal-actions"><button id="fc-create" class="btn primary">建流程</button><button data-close class="btn">取消</button></div>
    <div id="fc-result"></div>`);
  $('fc-sop').addEventListener('change', (e) => { $('fc-ctx').innerHTML = ctxHtml(ctxFor(e.target.value)); });
  $('fc-create').addEventListener('click', async () => {
    const sop_id = $('fc-sop').value;
    const title = $('fc-title').value.trim();
    if (!title) {
      $('fc-result').innerHTML = '<p class="danger-text">请填写任务标题</p>';
      return;
    }
    const run_id = autoRunId(sop_id);
    const context = {};
    ctxFor(sop_id).forEach((k) => { const el = $(`fc-${k}`); if (el && el.value.trim()) context[k] = el.value.trim(); });
    const res = await post('/api/flows', { run_id, project: projectId, sop_id, title, context, operator: OPERATOR });
    if (res.detail) { $('fc-result').innerHTML = `<p class="danger-text">建流程失败：${esc(errText(res.detail))}</p>`; return; }
    activeFlowId = run_id; hideModal(); await renderFlows();
  });
}

function sopsForCurrentProject(allSops) {
  const projectIds = new Set((projectsCache || []).map((p) => p.id));
  if (projectId) projectIds.add(projectId);
  const expertProjects = {};
  (catalogCache?.experts || []).forEach((e) => {
    expertProjects[e.id] = new Set((e.used_by || []).filter((x) => projectIds.has(x)));
  });
  return (allSops || []).filter((s) => {
    const owned = new Set();
    (s.used_by || []).forEach((x) => {
      if (projectIds.has(x)) owned.add(x);
      else if (expertProjects[x]) expertProjects[x].forEach((p) => owned.add(p));
    });
    return owned.has(projectId);
  });
}

async function renderAutomations() {
  const pid = encodeURIComponent(projectId);
  const [list, sops] = await Promise.all([
    api(`/api/projects/${pid}/automations`).catch(() => []),
    cachedApi('/api/sops'),
  ]);
  sopsCache = sops || [];
  const rows = (list || []).map((a) => {
    const last = a.last_run;
    const lastText = last
      ? `${last.status === 'created' ? '已建流程' : '执行失败'} · ${String(last.at || '').replace('T', ' ').slice(0, 16)}${last.run_id ? ` · ${last.run_id}` : ''}`
      : '尚未运行';
    const ctxKeys = Object.keys(a.context || {});
    const sop = (sopsCache || []).find((s) => s.id === a.sop_id);
    return `<div class="card">
      <div class="card-head">
        <h2>${esc(a.name)}</h2>
        <span class="tag ${a.enabled ? 'done' : 'off'}">${a.enabled ? '启用' : '停用'}</span>
      </div>
      <p class="card-sub">SOP：${esc(sop ? sop.name : a.sop_id)} · <code>${esc(a.cron)}</code>（北京时间）</p>
      <p class="hint">上次：${esc(lastText)}${ctxKeys.length ? ` · 预设 context 键：${esc(ctxKeys.join('、'))}` : ' · 无预设 context'}</p>
      <div class="flow-actions">
        <button class="flow-btn" data-auto-toggle="${esc(a.id)}" data-on="${a.enabled ? '0' : '1'}">${a.enabled ? '停用' : '启用'}</button>
        <button class="flow-btn" data-auto-edit="${esc(a.id)}">编辑</button>
        <button class="flow-btn primary" data-auto-run="${esc(a.id)}">立即建流程</button>
        <button class="flow-btn danger-outline" data-auto-del="${esc(a.id)}">删除</button>
      </div>
    </div>`;
  }).join('');
  $('tab-body').innerHTML = `<div class="card">
    <div class="card-head"><h2>SOP 自动化</h2><button id="auto-new" class="btn primary">+ 新建自动化</button></div>
    <p class="card-sub">第一版只作用于 SOP：按 cron 到点自动新建流程，不自动调用模型、不自动推进步骤；生成的流程仍在「流程台」由人派发与推进。规则保存在数据卷，不修改仓库定义。</p>
  </div>
  <div class="auto-list">${rows || '<div class="card"><p class="empty-line">还没有自动化任务。点「新建自动化」为一份 SOP 设置定时任务。</p></div>'}</div>`;
  $('auto-new').addEventListener('click', () => openAutomationForm(null));
  $('tab-body').querySelectorAll('[data-auto-toggle]').forEach((b) => b.addEventListener('click', async () => {
    const res = await post(`/api/automations/${encodeURIComponent(b.dataset.autoToggle)}/toggle`, { enabled: b.dataset.on === '1', operator: OPERATOR });
    if (res.detail) { flowToast(`切换失败：${errText(res.detail)}`, true); return; }
    await renderAutomations();
  }));
  $('tab-body').querySelectorAll('[data-auto-edit]').forEach((b) => b.addEventListener('click', () => {
    const item = (list || []).find((x) => x.id === b.dataset.autoEdit);
    if (item) openAutomationForm(item);
  }));
  $('tab-body').querySelectorAll('[data-auto-run]').forEach((b) => b.addEventListener('click', async () => {
    const old = b.textContent;
    b.disabled = true; b.textContent = '创建中…';
    const res = await post(`/api/automations/${encodeURIComponent(b.dataset.autoRun)}/run`, { operator: OPERATOR });
    if (res.detail) { b.disabled = false; b.textContent = old; flowToast(`创建失败：${errText(res.detail)}`, true); return; }
    if (res.status === 'failed') { b.disabled = false; b.textContent = old; flowToast(`创建失败：${res.message || res.code || '未知原因'}`, true); return; }
    flowToast(`已创建流程：${res.title || res.run_id}`);
    await renderAutomations();
  }));
  $('tab-body').querySelectorAll('[data-auto-del]').forEach((b) => b.addEventListener('click', () => {
    const item = (list || []).find((x) => x.id === b.dataset.autoDel);
    const name = item ? item.name : b.dataset.autoDel;
    flowConfirm({
      title: '删除自动化',
      body: `确认删除自动化「${esc(name)}」？已创建的流程不受影响。`,
      okText: '确认删除',
      onOk: async (showErr) => {
        const res = await send(`/api/automations/${encodeURIComponent(b.dataset.autoDel)}`, 'DELETE', {});
        if (res.detail) { showErr(`删除失败：${errText(res.detail)}`); return; }
        hideModal();
        await renderAutomations();
        flowToast('自动化已删除');
      },
    });
  }));
}

function nextMinuteCron() {
  // 默认给“下一分钟执行 1 次”的表达式：限定月、日、时、分，周为 *（按北京时间 UTC+8）。
  const d = new Date(Date.now() + 60000 + 8 * 3600 * 1000);
  return `${d.getUTCMinutes()} ${d.getUTCHours()} ${d.getUTCDate()} ${d.getUTCMonth() + 1} *`;
}

async function loadAutomationTemplate(sopId) {
  try {
    const res = await api(`/api/automations/context-template?project=${encodeURIComponent(projectId)}&sop_id=${encodeURIComponent(sopId)}`);
    const ctx = res && res.context && typeof res.context === 'object' && !Array.isArray(res.context) ? res.context : {};
    return { name: (res && res.name) || '', context: ctx };
  } catch (e) {
    return { name: '', context: {} };
  }
}

async function openAutomationForm(item) {
  const sops = sopsForCurrentProject(sopsCache || []);
  if (!sops.length) {
    showModal('新建自动化', '<p class="empty-line">当前项目还没有可用的 SOP。</p><div class="modal-actions"><button data-close class="btn">关闭</button></div>');
    return;
  }
  const editing = !!item;
  let templateName = '';
  let initialContext = item && item.context ? item.context : {};
  if (!editing) {
    const tpl = await loadAutomationTemplate(sops[0].id);
    templateName = tpl.name;
    if (Object.keys(tpl.context).length) initialContext = tpl.context;
  }
  const contextText = initialContext && Object.keys(initialContext).length ? JSON.stringify(initialContext, null, 2) : '';
  const defaultCron = item ? item.cron : nextMinuteCron();
  const tplHint = !editing
    ? (templateName ? `已默认带入数据卷中的 context 模板：${templateName}，可直接修改。` : '该 SOP 暂无默认 context 模板，可留空或自行填写。')
    : '编辑已有自动化时保留原 context；不会自动覆盖。';
  const opts = sops.map((s) => `<option value="${esc(s.id)}" ${item && item.sop_id === s.id ? 'selected' : ''}>${esc(s.name || s.id)}</option>`).join('');
  showModal(editing ? `编辑自动化 · ${item.name}` : '新建自动化', `
    <label class="field-top">自动化名称<input id="au-name" value="${esc(item ? item.name : '')}" placeholder="例如：每日漫画监控" required></label>
    <label class="field-top">SOP 菜单<select id="au-sop">${opts}</select></label>
    <label class="field-top">cron 表达式<input id="au-cron" value="${esc(defaultCron)}" placeholder="0 8 * * 1-5" required></label>
    <p class="hint">五段：分 时 日 月 周；默认已填入下一分钟执行 1 次的一次性表达式，可改成周期表达式（例如 0 8 * * 1-5 表示工作日 8:00）。按北京时间（UTC+8）执行。</p>
    <label class="field-top">初始 context（JSON 对象，可留空）<textarea id="au-context" rows="10" placeholder='{"key": "value"}'>${esc(contextText)}</textarea></label>
    <p class="hint" id="au-tpl-hint">${esc(tplHint)}</p>
    <p class="hint">context 是运行时数据，随新建的流程保存在数据卷，不会写入 SOP、专家卡或代码仓库；SOP 问题里的 {变量} 可在这里直接提供。</p>
    <label class="check"><input type="checkbox" id="au-enabled" ${!item || item.enabled ? 'checked' : ''}> 启用这个定时任务</label>
    <div class="modal-actions"><button id="au-save" class="btn primary">保存</button><button data-close class="btn">取消</button></div>
    <p id="au-err" class="danger-text" style="margin-top:8px"></p>`);
  if (!editing) {
    $('au-sop').addEventListener('change', async (e) => {
      const tpl = await loadAutomationTemplate(e.target.value);
      const ctx = tpl.context || {};
      $('au-context').value = Object.keys(ctx).length ? JSON.stringify(ctx, null, 2) : '';
      $('au-tpl-hint').textContent = tpl.name ? `已默认带入数据卷中的 context 模板：${tpl.name}，可直接修改。` : '该 SOP 暂无默认 context 模板，可留空或自行填写。';
    });
  }
  $('au-save').addEventListener('click', async () => {
    const name = $('au-name').value.trim();
    const cron = $('au-cron').value.trim();
    if (!name) { $('au-err').textContent = '请填写自动化名称'; return; }
    if (!cron) { $('au-err').textContent = '请填写 cron 表达式'; return; }
    let context = {};
    const rawCtx = $('au-context').value.trim();
    if (rawCtx) {
      try {
        context = JSON.parse(rawCtx);
      } catch (e) {
        $('au-err').textContent = 'context 不是合法 JSON';
        return;
      }
      if (!context || typeof context !== 'object' || Array.isArray(context)) {
        $('au-err').textContent = 'context 必须是 JSON 对象';
        return;
      }
    }
    const payload = { name, sop_id: $('au-sop').value, cron, context, enabled: $('au-enabled').checked, operator: OPERATOR };
    const btn = $('au-save');
    btn.disabled = true; btn.textContent = '保存中…';
    const res = editing
      ? await send(`/api/automations/${encodeURIComponent(item.id)}`, 'PATCH', payload)
      : await post('/api/automations', { project: projectId, ...payload });
    if (res.detail) {
      $('au-err').textContent = `保存失败：${errText(res.detail)}`;
      btn.disabled = false; btn.textContent = '保存';
      return;
    }
    hideModal();
    await renderAutomations();
    flowToast(editing ? '自动化已更新' : '自动化已创建');
  });
}

/* ---------- 资产库 ---------- */
async function renderAssets() {
  if (!assetsCache) assetsCache = await cachedApi('/api/assets');
  if (!sopsCache) sopsCache = await cachedApi('/api/sops');
  if (!projectsCache.length) projectsCache = await cachedApi('/api/projects');
  const projectIds = new Set((projectsCache || []).map((p) => p.id));
  if (projectId) projectIds.add(projectId);
  const expertProjects = {};
  (assetsCache || []).forEach((a) => {
    if (a.kind === 'expert') expertProjects[a.id] = new Set((a.used_by || []).filter((x) => projectIds.has(x)));
  });
  const ownerProjects = (a) => {
    const owned = new Set();
    if (a.kind === 'expert') {
      (a.used_by || []).forEach((x) => { if (projectIds.has(x)) owned.add(x); });
      return owned;
    }
    (a.used_by || []).forEach((x) => {
      if (projectIds.has(x)) owned.add(x);
      else if (expertProjects[x]) expertProjects[x].forEach((p) => owned.add(p));
    });
    if (a.kind === 'memory') {
      (a.scope || []).forEach((x) => { if (projectIds.has(x)) owned.add(x); });
    }
    return owned;
  };
  const visibleAssets = (assetsCache || []).filter((a) => {
    const owned = ownerProjects(a);
    return owned.size === 0 || owned.has(projectId);
  });
  if (!staffIdsLoaded && projectId) {
    const staff = await api(`/api/projects/${encodeURIComponent(projectId)}/staff`);
    staffIds = new Set(staff.flatMap((d) => [d.minister, ...d.experts].filter(Boolean).map((x) => x.id)));
    staffDeptById = {};
    staff.forEach((d) => {
      [d.minister, ...(d.experts || [])].filter(Boolean).forEach((x) => {
        (staffDeptById[x.id] = staffDeptById[x.id] || []).push(DEPT_NAME[d.dept] || d.dept);
      });
    });
    staffIdsLoaded = true;
  }
  const nameById = {};
  (assetsCache || []).forEach((a) => { if (a.name) nameById[a.id] = a.name; });
  const refName = (id) => esc(nameById[id] || id);
  const counts = Object.keys(KIND_NAME).map((k) => visibleAssets.filter((a) => a.kind === k).length);
  const nav = Object.keys(KIND_NAME).map((k, i) => `<button class="${assetKind === k ? 'on' : ''}" data-kind="${k}"><span>${KIND_ICON[k]} ${KIND_NAME[k]}</span><span class="an-count">${counts[i]}</span></button>`).join('');
  const items = visibleAssets.filter((a) => a.kind === assetKind).map((a) => {
    let chain = '';
    if (a.kind === 'sop') {
      const sop = (sopsCache || []).find((s) => s.id === a.id || a.id.startsWith(s.id));
      if (sop) chain = `<div class="sop-chain">${sop.steps.map((s) => `<span class="sc-node">${esc(expertCnName(s.expert))}</span>`).reduce((acc, node, i) => acc + (i ? '<span class="sc-arrow">→</span>' : '') + node, '')}</div>`;
    }
    const refs = (a.used_by || []).map(refName).join('、') || '—';
    const isExpert = a.kind === 'expert';
    const title = a.name || a.id;
    const subId = a.name && a.name !== a.id ? `<span class="ai-subid">${esc(a.id)}</span>` : '';
    const unreg = isExpert && a.registered === false ? '<span class="tag warn">未登记</span>' : '';
    const staffed = isExpert && staffIds.has(a.id);
    const staffTag = isExpert ? `<span class="tag ${staffed ? 'done' : 'muted-tag'}">${staffed ? '在岗' : '未排班'}</span>` : '';
    const editBtn = isExpert ? `<button class="btn tiny" data-edit-asset="${esc(a.id)}">编辑</button>` : `<button class="btn tiny" data-usedby="${esc(a.id)}">改归属</button>`;
    const deleteBtn = `<button class="btn tiny danger" data-del-asset="${esc(a.id)}">删除</button>`;
    // 类型专属字段：不同资产各有各的关键信息，显示出来才知道它干什么、归谁用
    let extra = '';
    if (isExpert) {
      const dept = (staffDeptById[a.id] || []).join('、');
      extra = `<div class="ai-extra"><span>在岗部门 <b>${esc(dept || '未排班')}</b></span></div>`;
    } else if (a.kind === 'memory' && (a.scope || []).length) {
      extra = `<div class="ai-extra"><span>作用域 <b>${esc(a.scope.map(refName).join('、'))}</b></span></div>`;
    } else if (a.kind === 'position') {
      extra = `<div class="ai-extra"><span>环节 <b>${esc(a.stage || '—')}</b></span><span>项目 <b>${esc(refName(a.project || '—'))}</b></span></div>`;
    }
    return `<div class="asset-item">
      <div class="ai-top"><span class="ai-id">${esc(title)}</span>${subId}<span class="tag ${a.kind === 'sop' ? 'sop' : isExpert ? 'role-expert' : ''}">${KIND_NAME[a.kind] || a.kind}</span>${staffTag}${unreg}<span class="tag ${a.always_on ? 'info' : ''}">${a.always_on ? '常驻' : '按需'}</span>${editBtn}${deleteBtn}</div>
      <div class="ai-path">${esc(a.path || '')}</div>${chain}${extra}
      <div class="asset-meta"><span>版本 <b>v${esc(a.version || '—')}</b></span><span>被引用 <b>${esc(refs)}</b></span>${a.verified_at ? `<span>核验 <b>${esc(a.verified_at)}</b></span>` : ''}</div>
    </div>`;
  }).join('');
  $('tab-body').innerHTML = `<p class="hint" style="margin-bottom:14px">资产是项目引用的定义，不属于单个项目；当前只显示本项目与未归属项目的资产。新增走 validate → simulate → Owner 回编号 → deploy。</p>
    <div class="asset-layout">
      <div class="asset-nav">${nav}<button data-add-kind="${assetKind}" class="btn" style="margin-top:8px">+ 添加${KIND_NAME[assetKind]}</button></div>
      <div class="asset-list">${items || `<div class="card"><p class="empty-line">暂无${KIND_NAME[assetKind]}类资产</p></div>`}</div>
    </div>`;
  $('tab-body').querySelectorAll('[data-kind]').forEach((b) => b.addEventListener('click', () => { assetKind = b.dataset.kind; renderAssets(); }));
  $('tab-body').querySelector('[data-add-kind]').addEventListener('click', () => openAssetForm(assetKind));
  $('tab-body').querySelectorAll('[data-usedby]').forEach((b) => b.addEventListener('click', () => {
    const asset = assetsCache.find((x) => x.id === b.dataset.usedby);
    if (asset) openUsedBy(asset);
  }));
  $('tab-body').querySelectorAll('[data-edit-asset]').forEach((b) => b.addEventListener('click', () => openExpertEdit(b.dataset.editAsset)));
  $('tab-body').querySelectorAll('[data-del-asset]').forEach((b) => b.addEventListener('click', () => {
    const asset = assetsCache.find((x) => x.id === b.dataset.delAsset);
    if (asset) openAssetDelete(asset);
  }));
}

let modelFilter = 'on';

async function renderModels() {
  const data = await cachedApi('/api/models');
  const all = data.models || [];
  const enabled = all.filter((m) => m.enabled);
  const disabled = all.filter((m) => !m.enabled);
  const shown = modelFilter === 'on' ? enabled : disabled;
  const cards = shown.map((m) => {
    const p = m.params || {};
    const on = m.enabled;
    const isDefault = data.default === m.id;
    const params = [
      ['上下文', p.context_window ? `${fmtNum(p.context_window)} tokens` : '—'],
      ['最大输出', p.max_output ? `${fmtNum(p.max_output)} tokens` : '—'],
      ['工具调用', p.tool_call ? '支持' : '不支持'],
      ['成本', p.cost || '—'],
      ['擅长', p.strength || '—'],
      ['短板', p.weakness || '—'],
    ].map(([k, v]) => `<div><i>${esc(k)}</i><b>${esc(v)}</b></div>`).join('');
    return `<div class="model-card ${on ? '' : 'off'} ${isDefault ? 'default' : ''}">
      <div class="mc-head">
        <div><b>${esc(m.name)}</b>${isDefault ? '<span class="tag done">默认</span>' : ''}<span class="tag ${on ? 'done' : 'off'}">${on ? '启用' : '停用'}</span></div>
        <span class="model-id">${esc(m.id)} · ${esc(m.backend)}</span>
      </div>
      <p class="model-desc">${esc(m.description || '—')}</p>
      <div class="model-params">${params}</div>
      <div class="model-actions">
        ${isDefault ? '' : `<button class="btn tiny" data-mdefault="${esc(m.id)}" ${on ? '' : 'disabled'}>设为默认</button>`}
        <button class="btn tiny" data-mtoggle="${esc(m.id)}" data-on="${on ? '0' : '1'}">${on ? '停用' : '启用'}</button>
        <button class="btn tiny" data-medit="${esc(m.id)}">改中文名/参数</button>
      </div>
    </div>`;
  }).join('');
  const tabs = `<div class="tabs model-tabs">
    <button data-mf="on" class="${modelFilter === 'on' ? 'on' : ''}">启用 ${enabled.length}</button>
    <button data-mf="off" class="${modelFilter === 'off' ? 'on' : ''}">未启用 ${disabled.length}</button>
  </div>`;
  $('tab-body').innerHTML = `<p class="hint" style="margin-bottom:14px">模型只登记配置与选型参数，凭证（base_url / api_key）只从环境变量读，不落盘、不回显。给专家分配在「在岗专家 → 编辑资料」里选。</p>
    ${tabs}
    <div class="model-list">${cards || `<p class="empty-line">${modelFilter === 'on' ? '还没有启用的模型' : '还没有停用的模型'}</p>`}</div>`;
  $('tab-body').querySelectorAll('[data-mf]').forEach((b) => b.addEventListener('click', async () => {
    modelFilter = b.dataset.mf;
    await renderModels();
  }));
  $('tab-body').querySelectorAll('[data-mdefault]').forEach((b) => b.addEventListener('click', async () => {
    const res = await send('/api/models/default', 'POST', { model_id: b.dataset.mdefault });
    if (res.detail) { alert(errText(res.detail)); return; }
    await renderModels();
  }));
  $('tab-body').querySelectorAll('[data-mtoggle]').forEach((b) => b.addEventListener('click', async () => {
    const res = await send(`/api/models/${encodeURIComponent(b.dataset.mtoggle)}/toggle`, 'POST', { enabled: b.dataset.on === '1' });
    if (res.detail) { alert(errText(res.detail)); return; }
    await renderModels();
  }));
  $('tab-body').querySelectorAll('[data-medit]').forEach((b) => b.addEventListener('click', () => {
    const m = data.models.find((x) => x.id === b.dataset.medit);
    if (m) openModelEdit(m);
  }));
}

function openModelEdit(m) {
  const p = m.params || {};
  showModal(`编辑模型 · ${m.name}`, `
    <label class="field-top">中文名<input id="mo-name" value="${esc(m.name)}"></label>
    <label class="field-top">说明<textarea id="mo-desc" rows="2">${esc(m.description || '')}</textarea></label>
    <div class="form-grid">
      <label>上下文 tokens<input id="mo-ctx" type="number" value="${esc(p.context_window || 0)}"></label>
      <label>最大输出 tokens<input id="mo-max" type="number" value="${esc(p.max_output || 0)}"></label>
    </div>
    <label class="check"><input type="checkbox" id="mo-tool" ${p.tool_call ? 'checked' : ''}> 支持工具调用</label>
    <div class="form-grid">
      <label>成本<input id="mo-cost" value="${esc(p.cost || '')}"></label>
      <label>擅长<input id="mo-str" value="${esc(p.strength || '')}"></label>
    </div>
    <label class="field-top">短板<input id="mo-weak" value="${esc(p.weakness || '')}"></label>
    <p class="hint">后端路由与凭证不在网页改，避免写坏系统配置。</p>
    <div class="modal-actions"><button id="mo-save" class="btn primary">保存</button><button data-close class="btn">取消</button></div>
    <div id="mo-result"></div>`);
  $('mo-save').addEventListener('click', async () => {
    const payload = {
      name: $('mo-name').value.trim(),
      description: $('mo-desc').value,
      params: {
        context_window: Number($('mo-ctx').value) || 0,
        max_output: Number($('mo-max').value) || 0,
        tool_call: $('mo-tool').checked,
        cost: $('mo-cost').value.trim(),
        strength: $('mo-str').value.trim(),
        weakness: $('mo-weak').value.trim(),
      },
    };
    const res = await send(`/api/models/${encodeURIComponent(m.id)}`, 'PATCH', payload);
    if (res.detail) { $('mo-result').innerHTML = `<p class="danger-text">保存失败：${esc(errText(res.detail))}</p>`; return; }
    hideModal();
    await renderModels();
  });
}

async function openUsedBy(asset) {
  const all = await cachedApi('/api/experts');
  const current = asset.used_by || [];
  const rows = all.map((e) => `<label class="check"><input type="checkbox" value="${esc(e.id)}" ${current.includes(e.id) ? 'checked' : ''}> ${esc(e.name)} <span class="muted">${esc(e.id)}${e.status === 'retired' ? ' · 已停用' : ''}</span></label>`).join('');
  showModal(`改归属 · ${asset.id}`, `
    <p class="hint">勾选表示挂到这位专家名下。改的是注册表 used_by，和专家抽屉里看到的是同一份。</p>
    <div class="check-col">${rows || '<p class="empty-line">还没有专家</p>'}</div>
    <div class="modal-actions"><button id="ub-save" class="btn primary">保存</button><button data-close class="btn">取消</button></div>
    <div id="ub-result"></div>`);
  $('ub-save').addEventListener('click', async () => {
    const picked = Array.from(document.querySelectorAll('.check-col input:checked')).map((i) => i.value);
    $('ub-save').disabled = true;
    const res = await post(`/api/assets/${encodeURIComponent(asset.id)}/used_by`, { used_by: picked });
    $('ub-save').disabled = false;
    if (res.detail) { $('ub-result').innerHTML = `<p class="danger-text">保存失败：${esc(errText(res.detail))}</p>`; return; }
    assetsCache = null;
    hideModal();
    await renderAssets();
  });
}

function openAssetDelete(asset) {
  const kindLabel = KIND_NAME[asset.kind] || asset.kind;
  showModal(`删除${kindLabel}`, `
    <p>确认删除${kindLabel} <b>${esc(asset.name || asset.id)}</b>（${esc(asset.id)}）？</p>
    <p class="hint">删除会移除该资产的文件与注册表条目；仍被在岗卡或其他资产引用的不能删除。操作会写入审计。</p>
    <label>授权编号（Owner 确认后填写）<input id="ad-auth" placeholder="例如 A-2026-001"></label>
    <div class="modal-actions"><button id="ad-ok" class="btn danger">确认删除</button><button data-close class="btn">取消</button></div>
    <p id="ad-err" class="danger-text"></p>`);
  $('ad-ok').addEventListener('click', async () => {
    const authorization = $('ad-auth').value.trim();
    if (!authorization) { $('ad-err').textContent = '请填写授权编号'; return; }
    const okBtn = $('ad-ok');
    okBtn.disabled = true;
    const res = await post('/api/assets/delete', { id: asset.id, authorization });
    if (res.detail) {
      $('ad-err').textContent = errText(res.detail);
      okBtn.disabled = false;
      return;
    }
    assetsCache = null;
    sopsCache = null;
    hideModal();
    await renderProject();
    flowToast(`已删除${kindLabel}：${asset.name || asset.id}`);
  });
}

async function openAssetForm(kind) {
  if (!catalogCache) catalogCache = await cachedApi('/api/catalog');
  const scopeHint = kind === 'memory' ? `<label>作用域（项目 id，逗号分隔）<input id="af-scope" placeholder="${esc(projectId)}"></label>` : '';
  const idHint = (kind === 'expert' || kind === 'position')
    ? `<label>英文 id（按名称自动生成，可改）<input id="af-id" placeholder="中文名会自动转拼音，例如 yan-fa-bu"></label>` : '';
  showModal(`新增${KIND_NAME[kind]}`, `
    <label>名称<input id="af-name" placeholder="例如 new-check"></label>${idHint}${scopeHint}
    <div class="modal-actions"><button id="af-preview" class="btn primary">校验并预览</button><button data-close class="btn">取消</button></div>
    <div id="af-result"></div>`);
  if ($('af-id')) {
    let suggestTimer = null;
    $('af-name').addEventListener('input', () => {
      clearTimeout(suggestTimer);
      suggestTimer = setTimeout(async () => {
        const name = $('af-name').value.trim();
        if (!name) { $('af-id').value = ''; return; }
        const s = await post('/api/assets/suggest-id', { name });
        $('af-id').value = s.id || '';
        if (s.unknown && s.unknown.length) {
          $('af-result').innerHTML = `<p class="danger-text">“${esc(s.unknown.join(''))}”没有收录拼音，请手动填英文 id</p>`;
        }
      }, 200);
    });
  }
  $('af-preview').addEventListener('click', async () => {
    const name = $('af-name').value.trim();
    const assetId = $('af-id') ? $('af-id').value.trim() : '';
    if (!name) { $('af-result').innerHTML = '<p class="danger-text">请填名称</p>'; return; }
    const scope = $('af-scope') ? $('af-scope').value.split(',').map((s) => s.trim()).filter(Boolean) : [];
    const result = await post('/api/assets/validate', { kind, name, scope, asset_id: assetId });
    if (result.status !== 'PASS') { $('af-result').innerHTML = `<p class="danger-text">校验失败：${esc(errText(result))}</p>`; return; }
    const impact = await post('/api/assets/simulate', { id: result.id });
    const lines = impact.status === 'PASS'
      ? `受影响专家：${esc((impact.affected_experts || []).join('、') || '无')}<br>受影响项目：${esc((impact.affected_projects || []).join('、') || '无')}`
      : esc(impact.code || '影响面未知');
    const files = result.plan.files || [result.plan.target];
    const fileList = files.map((f) => `<div class="row"><span class="grow">${esc(f)}</span></div>`).join('');
    $('af-result').innerHTML = `
      <div class="preview-box"><b>将写入 ${files.length} 个文件</b>${fileList}<br>编号：${esc(result.id)}<br>${lines}</div>
      <label>授权编号（Owner 确认后填写）<input id="af-auth" placeholder="例如 A-2026-001"></label>
      <div class="modal-actions"><button id="af-deploy" class="btn primary">确认部署</button></div>`;
    $('af-deploy').addEventListener('click', async () => {
      const authorization = $('af-auth').value.trim();
      if (!authorization) { $('af-result').innerHTML += '<p class="danger-text">授权编号必填</p>'; return; }
      const done = await post('/api/assets/deploy', { plan: result.plan, authorization });
      if (done.status === 'deployed') { assetsCache = null; hideModal(); await renderProject(); }
      else {
        const partial = (done.written || []).length
          ? `<br>已写入 ${done.written.length} 个文件：${esc(done.written.join('、'))}` : '';
        $('af-result').innerHTML += `<p class="danger-text">部署失败：${esc(done.status || done.detail)}${partial}</p>`;
      }
    });
  });
}

function openNewProjectForm() {
  const cats = catalogCache;
  const channelChecks = cats.channels.map((c) => `<label class="check"><input type="checkbox" value="${esc(c)}" ${c === 'web' ? 'checked' : ''}> ${esc(c)}</label>`).join('');
  const deptIds = (cats.departments || [])
    .map((d) => (typeof d === 'string' ? d : d && d.id)).filter(Boolean);
  // 新项目还没有自己的人，所以部长只能从「未归属」的专家里挑，或者留空建完再安排。
  // 归属写着别的项目的人不列出来：他不在本项目的发牌名单里，接入也调不动。
  const free = (cats.experts || []).filter(
    (e) => !(e.used_by || []).length && (!e.status || e.status === 'active'),
  );
  const freeOpts = free.length
    ? free.map((e) => `<option value="${esc(e.id)}">${esc(e.name)}（${esc(e.id)}）</option>`).join('')
    : '<option value="">没有未归属的专家，建完项目再新建一位</option>';
  const deptRows = deptIds.map((d) => {
    const def = (cats.department_defs || []).find((x) => x.id === d) || {};
    const label = def.name || DEPT_NAME[d] || d;
    // 部长随部门默认接入固定人选（departments.yaml 的 minister）：直接带出，
    // 不用手挑；该固定部长卡缺失时退回下拉，留空也能建。
    const mid = String(def.minister || '');
    const person = mid ? (cats.experts || []).find((e) => e.id === mid) : null;
    const ministerCell = mid && person
      ? `<span class="dept-fixed-minister">${esc(person.name)}（${esc(mid)}）</span><input type="hidden" data-minister="${esc(d)}" value="${esc(mid)}">`
      : `<select data-minister="${esc(d)}"><option value="">— 暂不设部长 —</option>${freeOpts}</select>`;
    return `<div class="dept-form">
      <div class="dept-form-title">${esc(label)} <span class="muted">${esc(d)}</span></div>
      <label>部长（管人）${ministerCell}</label>
      <label>专家（做事，逗号分隔 id，须尚未归属别的项目）<input data-experts="${d}" placeholder="例如 data-auditor"></label>
    </div>`;
  }).join('');
  showModal('接入新项目', `
    <div class="form-grid"><label>项目 ID<input id="np-id" placeholder="my-project"></label><label>项目名称<input id="np-name" placeholder="我的项目"></label></div>
    <div class="form-section">通道</div><div class="check-row">${channelChecks}</div>
    <div class="form-section">部门编制（部长随部门默认接入，专家按需填写且不能与部长同一人）</div>${deptRows}
    <div class="modal-actions"><button id="np-preview" class="btn primary">预览草稿</button><button data-close class="btn">取消</button></div>
    <div id="np-result"></div>`);
  $('np-preview').addEventListener('click', async () => {
    const project = $('np-id').value.trim();
    const name = $('np-name').value.trim();
    if (!project || !name) { $('np-result').innerHTML = '<p class="danger-text">项目 ID 与名称必填</p>'; return; }
    const departments = deptIds.map((d) => ({
      id: d,
      minister: document.querySelector(`[data-minister="${d}"]`).value,
      experts: document.querySelector(`[data-experts="${d}"]`).value.split(',').map((s) => s.trim()).filter(Boolean),
    })).filter((d) => d.minister || d.experts.length);
    const channels = Array.from(document.querySelectorAll('.check input:checked')).map((i) => i.value);
    const spec = { project, name, departments, channels };
    const result = await post('/api/projects/draft', spec);
    if (result.status !== 'DRAFT') { $('np-result').innerHTML = `<p class="danger-text">校验失败：${esc(errText(result))}</p>`; return; }
    const drafts = result.plan.drafts.map((d) => `<div class="row"><span class="grow">${esc(d.target)}</span></div>`).join('');
    $('np-result').innerHTML = `
      <div class="preview-box"><b>将写入 ${result.plan.drafts.length} 个文件</b>${drafts}</div>
      <label>授权编号（Owner 确认后填写）<input id="np-auth" placeholder="例如 A-2026-001"></label>
      <div class="modal-actions"><button id="np-apply" class="btn primary">确认落盘</button></div>`;
    $('np-apply').addEventListener('click', async () => {
      const authorization = $('np-auth').value.trim();
      if (!authorization) { $('np-result').innerHTML += '<p class="danger-text">授权编号必填</p>'; return; }
      const done = await post('/api/projects/apply', { spec, authorization });
      if (done.status === 'applied') { hideModal(); location.reload(); }
      else $('np-result').innerHTML += `<p class="danger-text">落盘失败：${esc(errText(done.detail || done.status))}</p>`;
    });
  });
}

let flowToastTimer = null;
function flowToast(text, danger = false) {
  let box = $('flow-toast');
  if (!box) {
    box = document.createElement('div');
    box.id = 'flow-toast';
    document.body.appendChild(box);
  }
  box.className = `flow-toast${danger ? ' danger' : ''}`;
  box.textContent = text;
  box.classList.add('show');
  clearTimeout(flowToastTimer);
  flowToastTimer = setTimeout(() => box.classList.remove('show'), 2600);
}

let modalReturnFocus = null;
function showModal(title, body) {
  modalReturnFocus = document.activeElement;
  $('modal-title').textContent = title;
  $('modal-body').innerHTML = body;
  $('modal').classList.add('show');
  document.body.classList.add('modal-open');
  $('modal').querySelectorAll('[data-close]').forEach((b) => b.addEventListener('click', hideModal));
  const first = $('modal').querySelector('input:not([type=checkbox]), textarea, select');
  if (first) first.focus();
}
function hideModal() {
  $('modal').classList.remove('show');
  document.body.classList.remove('modal-open');
  if (modalReturnFocus && document.contains(modalReturnFocus)) modalReturnFocus.focus();
  modalReturnFocus = null;
}

async function renderInvestigations() {
  const data = await api(`/api/projects/${encodeURIComponent(projectId)}/investigations`);
  const expertName = (id) => (catalogCache?.experts || []).find((e) => e.id === id)?.name || id;
  // 置信度翻成人话：数字留给愿意看的人，主标签直接说能不能信。
  const conf = (v) => {
    if (v == null) return ['未评估', 'off', '这次没给出置信度，别当成可靠结论。'];
    const n = Number(v);
    if (n >= 0.8) return [`较高 ${n.toFixed(2)}`, 'done', '证据比较充分，可作为决策参考。'];
    if (n >= 0.6) return [`中等 ${n.toFixed(2)}`, 'warn', '可以参考，但关键处建议再核一次。'];
    return [`偏低 ${n.toFixed(2)}`, 'danger', '证据不足，先别据此下判断。'];
  };
  const rows = data.map((r) => {
    const [ct, cc, cnote] = conf(r.confidence);
    const fv = splitVerdict(r.conclusion);
    const ev = evidenceLines(r.evidence).map((x) => `<li>${esc(x)}</li>`).join('');
    const ch = r.proposed_change || {};
    const suggest = ch.action ? `<div class="inv-suggest"><b>建议动作</b>${esc(ch.action)}${ch.executed ? '<span class="tag done">已执行</span>' : '<span class="tag off">未执行</span>'}</div>` : '';
    const failed = r.status !== 'ok';
    return `<div class="inv-card">
      <div class="ic-top">
        <b>${esc(expertName(r.expert))}</b>
        <span class="tag ${failed ? 'danger' : cc}">${failed ? '未成功' : '有结论'}</span>
      </div>
      <p class="inv-conclusion">${fv.verdict ? `<span class="tag ${VERDICT_TONE[fv.verdict] || ''} fb-verdict">${esc(fv.verdict)}</span>` : ''}${esc(fv.body || (failed ? '这次调用没有产出结论。' : '（无结论）'))}</p>
      <div class="inv-evidence"><b>核查要点</b>${ev ? `<ol>${ev}</ol>` : '<span class="muted">没有列出依据</span>'}</div>
      ${suggest}
      <div class="inv-note">${esc(cnote)}</div>
      <div class="ic-meta"><span>置信度 ${ct}</span><span>${esc(String(r.created_at).replace('T', ' ').slice(0, 16))}</span><span class="ic-run" title="调用编号">${esc(r.run_id)}</span></div>
    </div>`;
  }).join('');
  $('tab-body').innerHTML = `<div class="card">
    <div class="card-head"><h2>调研记录</h2><span class="hint">按时间从新到旧 · 只看本项目在岗专家的结论</span></div>
    <p class="card-sub">每条回答四个问题：谁给的结论、结论是什么、依据是什么、能不能信。编号与原始状态放在卡片底部，便于回查。</p>
  </div>${rows || '<div class="card"><p class="empty-line">这个项目还没有调研记录。自动化系统通过 <code>POST /investigate</code> 调用后会出现在这里。</p></div>'}`;
}

async function renderTasks() {
  const data = await api(`/api/projects/${encodeURIComponent(projectId)}/tasks`);
  const draw = async () => {
    const rows = data.map((t) => {
      const cls = { completed: 'done', review_pending: 'warn', blocked: 'danger', in_progress: 'ready' }[t.status] || '';
      let actions = '';
      if (t.status === 'in_progress') actions = `<div class="action"><button data-complete="${esc(t.id)}">complete</button></div>`;
      if (t.status === 'review_pending') actions = `<div class="action">
        <button class="approve" data-review="${esc(t.id)}" data-decision="approve">approve</button>
        <button class="revise" data-review="${esc(t.id)}" data-decision="revise">revise</button>
        <button class="block" data-review="${esc(t.id)}" data-decision="block">block</button></div>`;
      return `<div class="card"><div class="row"><span class="grow">${esc(t.id)} · ${esc(t.title)}</span><span class="tag ${cls}">${esc(t.status)}</span></div>
        <div class="row"><span class="muted">${esc(t.severity)} · ${esc(t.worker || '未分配')} · ${esc(t.updated_at)}</span></div>${actions}</div>`;
    }).join('');
    $('tab-body').innerHTML = rows || '<div class="card"><p class="empty-line">这个项目还没有任务。</p></div>';
    $('tab-body').querySelectorAll('[data-complete]').forEach((b) => b.addEventListener('click', async () => {
      const artifact = prompt('工件引用（路径或链接）：', 'doc/result.md');
      if (!artifact) return;
      await fetch(`/api/tasks/${encodeURIComponent(b.dataset.complete)}/complete`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ artifact }) });
      await renderProject();
    }));
    $('tab-body').querySelectorAll('[data-review]').forEach((b) => b.addEventListener('click', async () => {
      const decision = b.dataset.decision;
      const comment = decision === 'revise' ? prompt('打回意见（必填）：', '') : '';
      if (decision === 'revise' && !comment) return;
      await fetch(`/api/tasks/${encodeURIComponent(b.dataset.review)}/review`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ decision, comment }) });
      await renderProject();
    }));
  };
  await draw();
}

async function renderAudit() {
  const data = await api(`/api/projects/${encodeURIComponent(projectId)}/audit`);
  // pending / committed 是同一次写入的两半，合成一条给人看：做了什么、结果如何。
  const byOp = new Map();
  const authorizations = [];
  for (const r of data) {
    if (r.kind === 'authorization') { authorizations.push(r); continue; }
    const key = r.op_id || `${r.at}|${r.target}`;
    const prev = byOp.get(key) || {};
    byOp.set(key, { ...prev, ...r, pending: prev.pending || r.status === 'pending', done: prev.done || r.status === 'committed', failed: prev.failed || r.status === 'failed' });
  }
  const shortPath = (p) => String(p || '').split(/[\\/]/).slice(-2).join('/');
  const actionName = {
    'expert.save': '保存专家', 'expert.create': '新建专家',
    'staffing.add_expert': '加入在岗专家', 'staffing.remove_expert': '移出在岗专家',
    'staffing.set_minister': '更换部长', 'asset.save': '保存资产',
    'asset.deploy': '部署资产', 'flow.close': '流程结案', 'gate.rules': '修改规则',
  };
  const riskName = { high: '高', medium: '中', low: '低' };
  const events = [...byOp.values()].sort((a, b) => String(b.at).localeCompare(String(a.at)));
  const rows = events.map((r) => {
    const ok = r.done && !r.failed;
    const tag = r.failed ? ['danger', '失败'] : ok ? ['done', '已写入'] : r.pending ? ['warn', '待完成'] : ['off', '记录'];
    const what = actionName[r.action] || r.action || '一次写入';
    const who = r.requester && r.requester !== 'test' ? r.requester : '系统';
    const auth = r.authorization ? `凭授权「${esc(r.authorization)}」` : '无需授权编号';
    return `<div class="audit-event">
      <span class="tag ${tag[0]}">${tag[1]}</span>
      <div class="ae-body">
        <div class="ae-title">${esc(what)} · ${esc(r.subject || shortPath(r.target))}</div>
        <div class="ae-meta">${esc(who)} · ${esc(String(r.at).replace('T', ' ').slice(0, 16))} · 风险 ${esc(riskName[r.risk] || r.risk || '—')} · ${auth}</div>
      </div>
    </div>`;
  }).join('');
  const authRows = authorizations.slice(-8).reverse().map((r) => `<div class="row">
    <span class="tag ready">已授权</span><span class="grow">${esc(r.authorization || '')} → ${esc(shortPath(r.target_pattern))}</span>
    <span class="muted">${esc(String(r.at).replace('T', ' ').slice(0, 16))}</span></div>`).join('');
  $('tab-body').innerHTML = `<div class="card">
    <div class="card-head"><h2>写入记录</h2><span class="hint">谁、在什么时间、改了什么、有没有授权</span></div>
    <p class="card-sub">同一件事的"申请"和"写入"已合并为一条。记录只追加，不能删改。</p>
    ${rows || '<p class="empty-line">这个项目还没有写入记录。</p>'}
  </div>
  <div class="card"><div class="card-head"><h2>授权编号</h2><span class="hint">最近 8 次 · Owner 确认后才生效</span></div>
    ${authRows || '<p class="empty-line">还没有发过授权编号。</p>'}</div>`;
}

const SETTINGS_KEY = 'aiemployee-settings';
function loadSettings() {
  try { return JSON.parse(localStorage.getItem(SETTINGS_KEY) || '{}') || {}; } catch (e) { return {}; }
}
function saveSettings(patch) {
  const next = { ...loadSettings(), ...patch };
  try { localStorage.setItem(SETTINGS_KEY, JSON.stringify(next)); } catch (e) {}
  return next;
}

/* 时间一律按访问者时区显示。镜像里的构建时间是 CI 写的 UTC，
 * 直接照着念会跟本机时钟差一个时区，看着像镜像还是几个小时前的旧货。 */
function localTime(iso, fallback = '') {
  const t = iso ? new Date(iso) : null;
  if (!t || Number.isNaN(t.getTime())) return fallback ? `${fallback}（UTC）` : '';
  const sameDay = t.toDateString() === new Date().toDateString();
  const hm = t.toLocaleTimeString('zh-CN', { hour12: false, hour: '2-digit', minute: '2-digit' });
  return sameDay ? hm : `${t.getMonth() + 1}/${t.getDate()} ${hm}`;
}

/* 版本对照：当前容器这份 vs 仓库里 latest 那份。
 * 只列 commit 是不够的——同一个提交重新构建，commit 一模一样，只有构建时间能看出差别。 */
function versionDiff(v) {
  const row = (label, ver, commit, date) => `<div class="set-row"><span>${label}</span><b>${
    esc(ver || '未知版本')}${commit ? ` · ${esc(commit)}` : ''}${date ? ` · ${esc(date)}` : ''}</b></div>`;
  const remoteOk = v.remote_state === 'ok';
  return `${row('当前运行', v.version, v.commit, localTime(v.date_iso, v.date))}${
    remoteOk
      ? row('仓库 latest', v.remote_version, v.remote_commit, localTime(v.remote_date_iso, v.remote_date))
      : row('仓库 latest', '无法检查', '', '')
  }${remoteOk ? '' : `<div class="set-warn">${esc(v.remote_error || '连不上镜像仓库，先确认网络与 APP_REGISTRY_TOKEN')}</div>`}`;
}

let settingsLoadSeq = 0;

async function renderSettings() {
  const seq = ++settingsLoadSeq;
  const s = loadSettings();
  const theme = s.theme || document.documentElement.getAttribute('data-theme') || 'light';
  let mockState = { enabled: false, source: 'env' };
  try { mockState = await api('/api/settings/mock'); } catch (e) {}
  if (seq !== settingsLoadSeq || currentTab !== 'settings') return;
  // 模型调用模式和常规偏好是本地数据，先完整画出来；版本检查较慢，单独显示刷新中。
  paintSettingsBody({ loading: true }, mockState, s, theme);
  let v;
  try { v = await cachedApi('/api/system/version', 20000); } catch (e) {
    v = { mode: 'source', version: '—', commit: 'unknown', note: '读取失败：连不上服务', has_update: false, remote_state: 'error' };
  }
  if (seq !== settingsLoadSeq || currentTab !== 'settings') return;
  const freshPrefs = loadSettings();
  paintSettingsBody(
    v,
    mockState,
    freshPrefs,
    freshPrefs.theme || document.documentElement.getAttribute('data-theme') || 'light',
  );
}

function paintSettingsBody(v, mockState, s, theme) {
  const loading = !v || !!v.loading;
  if (loading) {
    v = { mode: 'source', version: '—', commit: 'unknown', note: '',
          has_update: false, remote_state: 'unknown', deploy: {} };
  }
  const isImage = v.mode === 'image';
  const deploy = v.deploy || {};

  const rows = isImage
    ? [
        ['程序版本', v.version || '—'],
        ['镜像', v.remote || '未配置 APP_IMAGE'],
        ['当前构建', `${v.commit || 'unknown'}${v.date || v.date_iso ? ` · ${localTime(v.date_iso, v.date)}` : ''}`],
        // 这一行是点「检查更新」唯一会变的地方：它说的是仓库里那份，不是容器里这份
        ['仓库最新', v.remote_state !== 'ok'
          ? `无法检查${v.remote_error ? `（${v.remote_error}）` : ''}`
          : `${v.remote_version || '无版本标签'}${v.remote_commit ? ` · ${v.remote_commit}` : ''}${v.remote_date || v.remote_date_iso ? ` · ${localTime(v.remote_date_iso, v.remote_date)}` : ''}`],
        ['当前通道', v.branch || '—'],
      ]
    : [
        ['控制台版本', v.version || '—'],
        ['代码版本', `${v.commit || 'unknown'}${v.date ? ` · ${v.date}` : ''}`],
        ['分支', v.branch || '—'],
        ['最近提交', v.subject || '—'],
        ['远端地址', v.remote || '未配置'],
      ];
  const verRows = rows
    .map(([k, val]) => `<div class="set-row"><span>${k}</span><b>${esc(val)}</b></div>`)
    .join('');

  // 问不到远端时不能说「最新」，那是猜的
  const stateTag = v.remote_state !== 'ok'
    ? '<span class="tag stopped">无法检查</span>'
    : v.has_update ? '<span class="tag warn">有更新</span>' : '<span class="tag done">最新</span>';

  // 检查结果本身不会变，得让人看见「刚才确实问过仓库」——否则点了跟没点一样
  const checkedText = v.checked_at
    ? ` <span class="muted">（${localTime(v.checked_at)} 查询）</span>`
    : '';

  const dirtyHint = v.dirty
    ? `<div class="set-warn">本地有 <b>${esc(v.dirty)}</b> 处未提交改动，更新会先停在提交这一步，不会覆盖你的修改。${(v.dirty_files || []).length ? `<br><span class="muted">${v.dirty_files.map((f) => esc(f)).join('<br>')}</span>` : ''}</div>`
    : '';

  // 镜像模式下有没有人能替容器换镜像：sidecar 是随 compose 起的更新进程
  const sidecar = isImage && v.update_mode === 'sidecar';
  const updaterDown = sidecar && deploy.sidecar_alive === false;

  const updateBtn = isImage
    ? (v.self_update ? `<button id="set-update" class="btn primary" ${updaterDown ? 'disabled' : ''}>立即更新</button>` : '')
    : `<button id="set-update" class="btn primary" ${v.updatable ? '' : 'disabled'}>拉取并更新</button>`;

  const downHint = updaterDown
    ? '<div class="set-warn">更新进程 <b>updater</b> 没在跑，现在点也不会有反应。先看 <b>docker compose ps</b>，再看 <b>docker logs aiemployee-updater</b>。</div>'
    : '';

  // 没有更新进程时，容器换不掉自己的镜像，能做的只是把宿主机那两行递到手上。
  const cmdBlock = (isImage && !v.self_update)
    ? `<div class="set-cmd">
        <div class="set-cmd-head"><span>在宿主机执行</span><button id="set-copy" class="btn tiny">复制</button></div>
        <pre id="set-cmd-text">${esc((deploy.commands || []).join('\n'))}</pre>
      </div>`
    : '';

  const foot = isImage
    ? (deploy.auto_update
        ? '这台机器开了自动更新，每 10 分钟自己拉一次新镜像，不必手动执行。'
        : v.self_update
          ? '点「立即更新」由更新进程拉取并重建容器，期间页面会断开十几秒，之后自动刷新。'
          : '容器换不掉自己的镜像：把上面两行在宿主机执行。')
    : '更新只做快进合并；确认后才会拉取。更新完需要重启服务，新代码才会生效。';

  $('tab-body').innerHTML = `
    <div class="card">
      <div class="card-head"><h2>版本</h2>${loading ? '<span class="tag off">刷新中…</span>' : stateTag}</div>
      ${loading ? `<p class="card-sub">正在读取当前版本与更新信息，请稍候；结果返回后会自动填入本页。</p>
        <div class="set-row"><span>程序版本</span><b>—</b></div>
        <div class="set-row"><span>仓库最新</span><b>检查中…</b></div>
        <div class="set-actions"><button class="btn" disabled>检查更新</button></div>
        <p class="set-foot">检查更新需要访问镜像仓库，网络较慢时可能需要几秒钟。</p>`
      : `<p class="card-sub">${esc(v.note || '')}${checkedText}</p>
        ${verRows}
        ${dirtyHint}
        ${downHint}
        <div class="set-actions">
          <button id="set-check" class="btn">检查更新</button>
          ${updateBtn}
        </div>
        ${cmdBlock}
        <p class="set-foot">${foot}</p>
        <p id="set-msg" class="hint" style="margin-top:8px"></p>`}
    </div>
    <div class="card">
      <div class="card-head"><h2>模型调用模式</h2><span class="tag ${mockState.enabled ? 'warn' : 'done'}">${mockState.enabled ? '模拟模式：开启' : '模拟模式：关闭'}</span></div>
      <p class="card-sub"><b>开启</b>：全部 AI 员工只返回模拟结论，不调用真实模型，用于功能联调与自动化测试。<br><b>关闭</b>：调用真实模型，需先配置模型地址与密钥，未配置时会报错。<br>切换后立即生效；选择保存在数据卷中，服务重启后保持。</p>
      <div class="set-row"><span>当前生效来源</span><b>${mockState.source === 'setting' ? '设置页开关' : '环境变量 MODEL_BACKEND'}</b></div>
      <div class="set-actions">
        <button id="set-mock-toggle" class="btn ${mockState.enabled ? 'primary' : ''}">${mockState.enabled ? '关闭模拟模式（改用真实模型）' : '开启模拟模式'}</button>
      </div>
      <p id="set-mock-msg" class="hint" style="margin-top:8px"></p>
    </div>
    <div class="card">
      <div class="card-head"><h2>常规</h2><span class="hint">只存在这台浏览器</span></div>
      <p class="card-sub">这些是界面偏好，不影响项目数据，也不会写进定义层。</p>
      <div class="set-form">
        <label>界面主题<select id="set-theme">
          <option value="light" ${theme === 'light' ? 'selected' : ''}>浅色</option>
          <option value="dark" ${theme === 'dark' ? 'selected' : ''}>深色</option>
        </select></label>
        <label>默认项目<select id="set-project"><option value="">跟随上次（无需记忆）</option></select></label>
      </div>
      <div class="set-actions"><button id="set-save" class="btn primary">保存偏好</button></div>
      <p class="set-foot">默认项目保存后，下次打开控制台会先进入该项目。</p>
    </div>`;

  const projSel = $('set-project');
  (projectsCache || []).forEach((p) => {
    const opt = document.createElement('option');
    opt.value = p.id; opt.textContent = p.name;
    if (s.project === p.id) opt.selected = true;
    projSel.appendChild(opt);
  });

  const checkBtn = $('set-check');
  if (checkBtn) checkBtn.addEventListener('click', async () => {
    const btn = $('set-check');
    btn.disabled = true; btn.textContent = isImage ? '问仓库中…' : '检查中…';
    let fresh = null;
    try { fresh = await post('/api/system/version/refresh', {}); } catch (e) {}
    await renderSettings();
    const msg = $('set-msg');
    if (msg) msg.textContent = isImage ? '已向镜像仓库确认。' : '已重新检查远端。';
    if (!fresh || !fresh.mode) { flowToast('检查没成功，重试一次或看版本卡片里的说明', true); return; }

    // 检查完把「仓库里是什么」摊开讲：版本、提交、构建时间，别只丢一个提示条
    const state = fresh.remote_state !== 'ok'
      ? '<span class="tag stopped">无法检查</span>'
      : fresh.has_update ? '<span class="tag warn">有更新</span>' : '<span class="tag done">已是最新</span>';
    const canUpdate = isImage && fresh.has_update && fresh.self_update;
    showModal(isImage ? '镜像仓库检查结果' : '远端检查结果', `
      <p class="card-sub" style="margin-top:0">${state} ${esc(fresh.note || '')}</p>
      ${isImage
        ? versionDiff(fresh)
        : `<div class="set-row"><span>当前提交</span><b>${esc(fresh.commit || '—')}${fresh.date ? ` · ${esc(fresh.date)}` : ''}</b></div>
           <div class="set-row"><span>远端提交</span><b>${esc(fresh.remote_commit || '—')}</b></div>`}
      <p class="set-foot">检查只读标签，不拉镜像；这里说的是仓库里的 latest，容器要换过去得点更新。</p>
      <div class="modal-actions">
        <button data-close class="btn">关闭</button>
        ${canUpdate ? '<button id="sc-update" class="btn primary">立即更新</button>' : ''}
      </div>`);
    const go = $('sc-update');
    if (go) go.addEventListener('click', () => { hideModal(); confirmUpdate(fresh); });
  });

  const copyBtn = $('set-copy');
  if (copyBtn) copyBtn.addEventListener('click', async () => {
    const text = $('set-cmd-text').textContent || '';
    try {
      await navigator.clipboard.writeText(text);
      copyBtn.textContent = '已复制';
      setTimeout(() => { copyBtn.textContent = '复制'; }, 1600);
    } catch (e) {
      flowToast('浏览器不许直接复制，请手动选中那两行', true);
    }
  });

  // 确认与派单抽成函数：「检查更新」的结果弹窗里也能直接点更新
  function confirmUpdate(info) {
    const body = isImage
      ? `<p>会由更新进程拉取最新镜像并重建容器，正在跑的流程会断开，页面稍后自动刷新。</p>
         ${versionDiff(info)}`
      : `<p>会把远端的 ${esc(info.commit || '当前版本')} 之后的新提交快进合并到本地。更新后需要重启服务。</p>`;
    showModal('确认更新', `${body}
      <div class="modal-actions"><button data-close class="btn">取消</button><button id="su-ok" class="btn primary">确认${isImage ? '更新' : '拉取'}</button></div>`);
    $('su-ok').addEventListener('click', async () => {
      $('su-ok').disabled = true; $('su-ok').textContent = '执行中…';
      const res = await post('/api/system/update', { confirm: 'UPDATE' });
      hideModal();
      const msg = $('set-msg');
      if (res.detail) { if (msg) msg.textContent = `更新失败：${errText(res.detail)}`; return; }
      // 派单成功（或上一单还在跑）就别等回话了：重建时会话要断，进度靠轮询
      if (res.status === 'dispatched' || res.status === 'busy') { await followUpdate(); return; }
      if (msg) msg.textContent = res.message || (res.restart_required ? '更新完成，容器重建后生效。' : '已提交更新。');
      renderSettings();
    });
  }

  const up = $('set-update');
  if (up) up.addEventListener('click', () => confirmUpdate(v));

  const mockBtn = $('set-mock-toggle');
  if (mockBtn) mockBtn.addEventListener('click', async () => {
    const next = !mockState.enabled;
    mockBtn.disabled = true;
    const res = await post('/api/settings/mock', { enabled: next });
    if (res.detail) {
      const box = $('set-mock-msg');
      if (box) box.textContent = `切换失败：${errText(res.detail)}`;
      mockBtn.disabled = false;
      return;
    }
    flowToast(next ? '已开启模拟模式：全部模型调用返回模拟结论' : '已关闭模拟模式：将按模型配置调用真实模型');
    await renderSettings();
  });

  $('set-save').addEventListener('click', () => {
    const patch = { theme: $('set-theme').value, project: projSel.value };
    saveSettings(patch);
    document.documentElement.setAttribute('data-theme', patch.theme);
    flowToast('偏好已保存');
  });
}

/* 更新是异步的：updater 拉完镜像会重建 web 容器，这次请求注定断在半路，
 * 所以不看返回值，只看状态文件。连不上不等于失败——能连上恰恰说明新容器起来了。 */
async function followUpdate(deadline = Date.now() + 180000) {
  const say = (text) => { const el = $('set-msg'); if (el) el.textContent = text; };
  say('已交给更新进程，正在拉取镜像…');
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 2000));
    let st = null;
    try {
      st = await api('/api/system/update/status');
    } catch (e) {
      say('容器正在重建，这期间连不上是正常的…');
      continue;
    }
    if (!st) continue;
    if (st.message) say(st.message);
    if (st.phase === 'done' || st.phase === 'current') {
      flowToast(st.phase === 'done' ? '已更新，正在刷新页面' : '仓库里没有新镜像，未重建容器');
      say(st.message || '更新完成');
      setTimeout(() => location.reload(), 1200);
      return;
    }
    if (st.phase === 'failed') {
      flowToast('更新失败', true);
      say(`更新失败：${st.message || '未知原因'}${st.rolled_back ? '（已回滚到更新前的镜像）' : ''}`);
      if (currentTab === 'settings') renderSettings();
      return;
    }
  }
  say('等了 3 分钟还没有结果。刷新页面看版本，或 docker logs aiemployee-updater 看卡在哪。');
}

function initTheme() {
  const btn = $('theme-toggle');
  btn.addEventListener('click', () => {
    const cur = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', cur);
    try { localStorage.setItem('aiemployee-theme', cur); } catch (e) {}
    saveSettings({ theme: cur });
  });
}

async function init() {
  initTheme();
  catalogCache = await cachedApi('/api/catalog');
  applyDeptDefs(catalogCache.department_defs);
  projectsCache = await cachedApi('/api/projects');
  if (!projectsCache.length) { $('main').innerHTML = '<p class="empty-line">还没有项目卡。点左侧「接入项目」新增。</p>'; return; }
  const preferred = loadSettings().project;
  projectId = projectsCache.find((p) => p.id === preferred)?.id || projectsCache[0].id;
  const rawHash = (location.hash || '').replace('#', '');
  const [hashTab, hashExpert] = rawHash.split('/');
  if (['overview', 'staff', 'flows', 'assets', 'models', 'gates', 'automation', 'investigations', 'tasks', 'audit', 'settings'].includes(hashTab)) currentTab = hashTab;
  pendingExpert = hashExpert || null;
  renderSwitcher();
  renderProjectMenu();
  $('project-switch').addEventListener('click', () => { const m = $('project-list'); m.hidden = !m.hidden; });
  document.addEventListener('click', (e) => {
    const m = $('project-list');
    if (m && !m.hidden && !e.target.closest('.project-switch-wrap')) m.hidden = true;
  });
  $('new-project').addEventListener('click', openNewProjectForm);
  $('modal').addEventListener('click', (e) => { if (e.target === $('modal')) hideModal(); });
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    if ($('modal').classList.contains('show')) { hideModal(); return; }
    if ($('drawer') && !$('drawer').hidden) { hideStaffDrawer(); return; }
  });
  await renderProject();
}

init();

/* 移动端抽屉导航（≤820px）。
 * 只在窄屏有意义：宽屏时按钮为 display:none，移动样式表也不加载，
 * 这里仅绑定监听，不参与桌面渲染，桌面行为不变。 */
(function () {
  const btn = document.getElementById('nav-toggle');
  if (!btn) return;
  const mask = document.getElementById('nav-mask');
  const nav = document.getElementById('nav');
  const isOpen = () => document.body.classList.contains('nav-open');
  const close = () => {
    document.body.classList.remove('nav-open');
    btn.setAttribute('aria-expanded', 'false');
  };
  const open = () => {
    document.body.classList.add('nav-open');
    btn.setAttribute('aria-expanded', 'true');
  };
  btn.addEventListener('click', () => (isOpen() ? close() : open()));
  if (mask) mask.addEventListener('click', close);
  // 给底部页签的“更多”用：复用同一套开合逻辑，不另写一份
  window.__aiNav = { open, close };
  // 点页签后收起，页签容器在 renderNav 时整体重绘，故监听挂在容器上
  if (nav) nav.addEventListener('click', (e) => { if (e.target.closest('[data-nav]')) close(); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && isOpen()) close(); });
  window.addEventListener('resize', () => { if (window.innerWidth > 820 && isOpen()) close(); });
})();

