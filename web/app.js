const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
// detail 可能是对象（{code,message}）也可能是字符串（405/404 的 "Method Not Allowed"）
const errText = (d) => typeof d === 'string' ? d : (d?.code || d?.message || '未知');
const api = (url, options) => fetch(url, options).then((r) => r.json());
const post = (url, body) => api(url, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
});
const send = (url, method, body) => api(url, {
  method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
});

let projectId = null;
let currentTab = 'overview';
let currentProject = null;
let projectsCache = [];
let catalogCache = null;
let sopsCache = null;
let assetsCache = null;
let activeFlowId = null;
let activeFlow = null;
let flowFilter = 'all';
let staffFilter = { q: '', role: 'all', status: 'all', retired: false };
let staffRows = [];
let staffDeptData = [];
let staffIds = new Set();
let staffDeptById = {};
let staffIdsLoaded = false;
let assetKind = 'expert';
let pendingExpert = null;
let assessmentCache = {};

const DEPT_NAME = { gm: '总经办', general: '综合部', market: '市场部', product: '产品部', rd: '研发部' };
const DEPT_KEYS = ['gm', 'general', 'market', 'product', 'rd'];
const DEPT_ROLE = {
  gm: '统筹 · 决策支持', general: '行政 · 综合保障', market: '市场 · 客户拓展',
  product: '产品 · 需求定义', rd: '研发 · 技术交付',
};
// 部门浅色底：用现有语义 token，深浅主题自动跟随
const DEPT_TONE = {
  gm: ['--accent-bg', '--accent'], general: ['--info-bg', '--info'],
  market: ['--warning-bg', '--warning'], product: ['--purple-bg', '--purple'],
  rd: ['--success-bg', '--success'],
};
const KIND_NAME = { expert: '专家', skill: '技能', memory: '记忆', sop: 'SOP', tool: 'tool' };
const KIND_ICON = { expert: '◈', skill: '◐', memory: '▤', sop: '≡', tool: '⌘' };
const STATUS_TEXT = { busy: '任务中', idle: '空闲', off: '休息' };
const OPERATOR = 'Owner';

const ICON = { overview: '▦', staff: '♟', flows: '⇄', assets: '◫', models: '◈', gates: '⛭', investigations: '⌕', tasks: '✓', audit: '⛨' };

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
      ['gates', '闸门', window.__gateBlocked ? String(window.__gateBlocked) : ''],
      ['investigations', '调研', ''],
      ['tasks', '任务', taskCount ? String(taskCount) : ''],
      ['audit', '例外', busyCount ? String(busyCount) : ''],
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
  const p = await api(`/api/projects/${encodeURIComponent(projectId)}`);
  if (p.detail && p.detail.code) { $('main').innerHTML = '<p class="empty-line">项目不存在</p>'; return; }
  currentProject = p;
  const flows = await api(`/api/projects/${encodeURIComponent(projectId)}/flows`).catch(() => []);
  window.__flowBusy = flows.filter((f) => f.status === 'in_progress').length;
  const tasks = await api(`/api/projects/${encodeURIComponent(projectId)}/tasks`).catch(() => []);
  window.__taskPending = tasks.filter((t) => t.status === 'in_progress' || t.status === 'review_pending').length;
  $('crumb-current').textContent = p.name;
  renderNav();

  const titles = {
    overview: ['概览', '项目运行全貌 · token、调用、并发流程与在岗情况'],
    staff: ['在岗专家', '部长管人、专家做事 · 每人职责、技能与 KPI'],
    flows: ['流程台', '多流程并发 · 人编排，每一步由人派发与推进'],
    assets: ['资产库', '专家 / 技能 / 记忆 / SOP / tool 分层清单'],
    models: ['模型管理', '中文名与关键参数 · 选默认、启停、给专家分配'],
    gates: ['闸门与触发', '频率、阈值、熔断与触发条件 · 阈值改定义层 yaml 即时生效'],
    investigations: ['调研', 'POST /investigate 产生的结构化结论'],
    tasks: ['任务', '队列任务与状态流转、peer-review 闸门'],
    audit: ['例外', 'append-only 审计与质疑记录'],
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
    models: renderModels, gates: renderGates,
    investigations: renderInvestigations, tasks: renderTasks, audit: renderAudit,
  };
  await (map[currentTab] || renderOverview)();
}

/* ---------- 概览（v2.1 视觉，数据全部真实；仅 .ov-v2 作用域） ---------- */
async function renderOverview() {
  const pid = encodeURIComponent(projectId);
  const p = currentProject;
  const [staff, flows, tasks, gates, investigations] = await Promise.all([
    api(`/api/projects/${pid}/staff`).catch(() => []),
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

  // 焦点区：三类真实例外，从 tasks / gates 聚合
  const focus = [
    ['待裁决任务 · major', `${reviewPending} 项 peer-review 等你裁决`, reviewPending, 'fi-rose'],
    ['阻塞任务 · critical', `${blocked} 项任务被阻塞待处理`, blocked, 'fi-amber'],
    ['闸门拦截 / 熔断', `累计 ${gateBlocked} 次拦截 · ${breaker} 位熔断`, gateBlocked + breaker, 'fi-violet'],
  ].map(([k, d, v, cls]) => `<div class="focus-item ${cls}"><span class="fi-body"><span class="fi-k">${k}</span><span class="fi-d">${esc(d)}</span></span><b class="fi-v num">${v}</b></div>`).join('');
  const focusCount = reviewPending + blocked + gateBlocked + breaker;

  // 6 张 KPI：只用真实可算指标；无数据源的显示「—」而非编造
  const kpiData = [
    ['在岗专家', p.summary.staff, '位', '按在岗卡统计', 'c1', '♟'],
    ['运行中任务', running, '个', 'flows 实时', 'c2', '⇄'],
    ['Token 消耗', fmtNum(totalTokens), '', 'KPI 聚合', 'c4', '◈'],
    ['待处理变数', reviewPending + blocked, '项', 'review + blocked', 'c7', '⚑'],
    ['待审闸门', reviewPending, '项', '需你裁决', 'c3', '⛭'],
    ['任务达成率', tasks.length ? pct(doneTasks, tasks.length) : '—', tasks.length ? '%' : '', '已完成 / 总任务', 'c6', '✓'],
  ];
  const kpis = kpiData.map(([lab, val, unit, foot, cls, icon], i) => `<div class="kpi"><div class="top"><span class="lab">${lab}</span><span class="ki ${cls}">${icon}</span></div>
    <div class="val num">${val}${unit ? `<small>${unit}</small>` : ''}</div><div class="foot">${foot}</div></div>`).join('');

  // 健康度：4 个真实可算维度，综合评分取均值
  const hRow = (name, a, b, color) => `<div class="hrow"><span class="hname">${name}</span><span class="hbar"><i style="width:${pct(a, b)}%;background:${color}"></i></span><span class="hval num">${pct(a, b)}</span></div>`;
  const dims = [
    hRow('任务达成', doneTasks, tasks.length, 'var(--accent)'),
    hRow('闸门正常', members.length - breaker - soft, members.length, 'var(--info)'),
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
    return `<div class="finding"><span class="fm" style="background:${ok ? 'var(--success-bg)' : 'var(--warning-bg)'};color:${ok ? 'var(--success)' : 'var(--warning)'}">${ok ? '✓' : '!'}</span><div class="fb">
      <div class="ft">${esc(r.expert || r.run_id)} <span class="sev ${ok ? 'minor' : 'major'}">${esc(r.status || '—')}</span></div>
      <p>${esc(r.conclusion || '（无结论）')}</p>
      <div class="meta"><span>${esc(r.run_id)}</span><span>置信度 ${r.confidence == null ? '—' : Number(r.confidence).toFixed(2)}</span><span>${esc(String(r.created_at || '').slice(5, 16).replace('T', ' '))}</span></div></div></div>`;
  }).join('') || '<p class="empty-line">暂无调研结论。自动化系统通过 POST /investigate 调用后会出现在这里。</p>';

  // 并发流程：真实 flows
  const lanes = flows.slice(0, 5).map((f) => {
    const done = f.status === 'done';
    const step = num(f.current_step);
    return `<div class="lane"><span class="lid">${esc(f.run_id)}</span><div class="lmain"><div class="lt"><b>${esc(f.title || f.sop_id || f.run_id)}</b><span class="num">${done ? '已结案' : `步骤 ${step}`}</span></div>
      <div class="track"><i style="width:${done ? 100 : Math.max(12, step * 30)}%;background:${done ? 'var(--success)' : 'var(--warning)'}"></i></div></div><span class="lwho">${esc(f.operator || (done ? '完成' : '进行中'))}</span></div>`;
  }).join('') || '<p class="empty-line">还没有流程。到「流程台」建一条。</p>';

  // Token 分配：真实 members，Top4 + 其余合并
  const sorted = [...members].sort((a, b) => num(b.kpi.tokens) - num(a.kpi.tokens));
  const top = sorted.slice(0, 4), rest = sorted.slice(4);
  const maxT = Math.max(num(top[0] && top[0].kpi.tokens), 1);
  const colors = ['var(--accent)', 'var(--info)', 'var(--purple)', 'var(--success)'];
  let allocation = top.map((m, i) => `<div class="alloc-row"><span class="an">${esc(m.name)}</span><span class="abar"><i style="width:${Math.round(num(m.kpi.tokens) / maxT * 100)}%;background:${colors[i]}"></i></span><span class="av num">${fmtNum(m.kpi.tokens)}</span></div>`).join('');
  if (rest.length) {
    const restSum = rest.reduce((s, m) => s + num(m.kpi.tokens), 0);
    allocation += `<div class="alloc-row"><span class="an">其余 ${rest.length} 位</span><span class="abar"><i style="width:${Math.round(restSum / maxT * 100)}%;background:var(--faint-fg)"></i></span><span class="av num">${fmtNum(restSum)}</span></div>`;
  }

  $('tab-body').innerHTML = `
    <div class="ov-v2">
      <div class="focus">
        <div class="focus-hd"><span class="focus-icon">⚑</span><b>需你处理</b><span class="fh-sub">${focusCount} 项 · AI 只在例外处升级给你</span></div>
        <div class="focus-items">${focus}</div>
      </div>
      <div class="kpis">${kpis}</div>
      <div class="grid-a">
        <div class="card"><div class="card-h"><h3>运行健康度</h3><span class="sub">4 项真实指标</span></div><div class="card-b">
          <div class="health"><div class="gauge"><svg width="118" height="118" viewBox="0 0 118 118">
            <circle cx="59" cy="59" r="48" fill="none" stroke="var(--secondary)" stroke-width="10"/>
            <circle cx="59" cy="59" r="48" fill="none" stroke="var(--info)" stroke-width="10" stroke-linecap="round"
              stroke-dasharray="301.6" stroke-dashoffset="${gaugeOffset}" transform="rotate(-90 59 59)"/></svg>
            <div class="gv"><b>${score == null ? '—' : score}</b><span>综合评分</span></div></div>
            <div class="hlist">${dims}</div></div>
        </div></div>
        <div class="card"><div class="card-h"><h3>最近变数与结论</h3><a class="link">查看全部 →</a></div><div class="card-b">${findings}</div></div>
      </div>
      <div class="grid-b">
        <div class="card"><div class="card-h"><h3>并发流程</h3><span class="sub">${running} 条在途</span></div><div class="card-b">${lanes}</div></div>
        <div class="card"><div class="card-h"><h3>Token 分配</h3><span class="sub">按专家 · 累计 ${fmtNum(totalTokens)}</span></div><div class="card-b">${allocation || '<p class="empty-line">暂无数据</p>'}</div></div>
      </div>
    </div>`;
}

/* ---------- 闸门与触发 ---------- */
const GATE_STATE = {
  ok: ['正常', 'ok'], soft: ['预警', 'warn'], hit: ['命中', 'danger'],
  off: ['停用', 'off'], open: ['未设阈值', 'off'],
};
const VERDICT_TEXT = { soft: '预警放行', hard: '已拦下', breaker: '熔断' };
const VERDICT_NAME = { soft: '预警', hard: '硬拦', breaker: '熔断' };
const GATE_DOT = { ok: 'idle', soft: 'off', hit: 'danger', off: 'off', open: 'off' };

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

async function renderGates() {
  const proj = encodeURIComponent(projectId);
  const data = await api(`/api/projects/${proj}/gates`);
  if (data.detail && data.detail.code) { $('tab-body').innerHTML = '<p class="empty-line">读取失败</p>'; return; }
  const trig = await api('/api/triggers').catch(() => ({ enabled: false, rules: [] }));
  const experts = data.experts || [];
  const events = data.events || [];
  const counts = data.counts || { blocked: 0, warned: 0, breaker: 0, soft: 0 };
  window.__gateBlocked = counts.blocked;

  if (!experts.length) {
    $('tab-body').innerHTML = '<div class="card"><p class="empty-line">这个项目还没有在岗专家，闸门暂不适用。</p></div>';
    return;
  }
  if (!gateExpert || !experts.some((e) => e.expert === gateExpert)) gateExpert = experts[0].expert;

  const rulesData = await api(`/api/gates/rules?expert=${encodeURIComponent(gateExpert)}&project=${proj}`)
    .catch(() => ({ views: [], enabled: false, limits: { defaults: {} } }));
  const views = rulesData.views || [];
  const current = experts.find((e) => e.expert === gateExpert) || {};

  const [stateLabel, stateCls] = GATE_STATE[current.state] || ['正常', 'ok'];
  const cd = current.cooldown_remaining_s ? ` · 剩 ${current.cooldown_remaining_s}s` : '';
  const l = current.limits || {};
  const u = current.usage || {};
  const soft = Number(current.soft_ratio || 0.8);

  const expertTabs = experts.map((e) => `<button class="etab ${e.expert === gateExpert ? 'on' : ''}" data-gate-expert="${esc(e.expert)}">
    ${esc(e.name || e.expert)}${e.state === 'breaker' ? ' <span class="tag danger">熔断</span>' : ''}</button>`).join('');

  const ruleRows = views.map((r) => {
    const [label, cls] = GATE_STATE[r.state] || ['正常', 'ok'];
    const pct = Math.min(100, Math.round((r.ratio || 0) * 100));
    const barCls = r.state === 'hit' ? 'danger' : (r.state === 'soft' ? 'warn' : '');
    const meter = (r.state === 'off' || r.state === 'open')
      ? `<span class="rule-val muted">${r.state === 'open' ? '不限' : '已停用'}</span>`
      : `<div class="rule-bar"><i class="${barCls}" style="width:${pct}%"></i></div>
         <span class="rule-val">${esc(r.called)} / ${esc(r.threshold_text)}</span>`;
    return `<div class="rule-row ${r.enabled ? '' : 'is-off'}">
      <span class="dot ${GATE_DOT[r.state] || 'idle'}"></span>
      <div class="rule-main"><span class="rule-id">${esc(r.id)}</span><span class="rule-desc">${esc(r.desc)}</span></div>
      <span class="rule-expr">${esc(r.expr)}</span>
      <span class="rule-meter">${meter}</span>
      <span class="tag ${cls}">${label}</span>
      <span class="rule-verdict">${esc(VERDICT_NAME[r.verdict] || r.verdict)}</span>
    </div>`;
  }).join('');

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

  const ruleRowsTrig = (trig.rules || []).map((r) => {
    const cond = (r.conditions || []).map((c) => `${c.field} ${c.op} ${c.value}`).join(' · ') || '无条件';
    const when = r.kind === 'schedule' ? `定时 ${r.cron || ''}` : `事件 ${r.event || ''}`;
    return `<div class="event-row">
      <span class="tag ${r.enabled ? 'ok' : 'off'}">${r.enabled ? '启用' : '关闭'}</span>
      <span class="grow"><b>${esc(r.id)}</b> ${esc(r.desc || '')}<br><span class="faint">${esc(when)} · 条件 ${esc(cond)} · 动作 ${esc(r.action)}</span></span>
      <span class="faint">${esc(r.last ? r.last.status : '未运行')}</span>
    </div>`;
  }).join('');

  const usageBars = [
    ['今日 token', (u.day || {}).tokens || 0, l.max_tokens_per_day],
    ['本月 token', (u.month || {}).tokens || 0, l.max_tokens_per_month],
    ['本小时 token', (u.hour || {}).tokens || 0, l.max_tokens_per_hour],
  ].map(([label, used, limit]) => `<div class="alloc-row"><span>${label}</span>${gateBar(used, limit, soft)}</div>`).join('');

  $('tab-body').innerHTML = `
    <div class="stats">
      ${statCard('被拦次数', counts.blocked, '次', 'warn-b', '⛔')}
      ${statCard('预警次数', counts.warned, '次', 'info-b', '◔')}
      ${statCard('熔断中', counts.breaker, '人', 'accent-b', '◷')}
      ${statCard('规则', views.filter((r) => r.enabled).length, `/ ${views.length}`, '', '⛭')}
    </div>
    <div class="card gate-card">
      <div class="card-head">
        <h2>闸门规则</h2>
        <span class="hint">${rulesData.enabled ? '总闸启用' : '总闸已关'} · 判定住 gates.yaml，数值住 limits.yaml，改完即时生效</span>
      </div>
      <div class="expert-tabs">${expertTabs}</div>
      <div class="gate-brief">
        <span class="tag ${stateCls}">${stateLabel}${cd}</span>
        <span class="faint">${esc(current.name || gateExpert)} · 连续失败 ${current.consecutive_errors || 0}</span>
      </div>
      ${usageBars}
      <div class="rule-head"><span></span><span>规则</span><span>判定式</span><span>当前 / 阈值</span><span>状态</span><span>级别</span></div>
      ${ruleRows || '<p class="empty-line">还没有规则</p>'}
      <div class="rule-foot">
        <button id="gate-edit" class="btn primary">改规则与阈值</button>
        <span class="hint">改动先跑模拟，确认会拦几次，再填 Owner 授权编号落盘</span>
      </div>
    </div>
    <div class="card"><div class="card-head"><h2>最近被拦与预警</h2><span class="hint">gate_events · 被拦的请求不进幂等账本</span></div>
      ${eventRows || '<p class="empty-line">还没有触发过闸门</p>'}</div>
    <div class="card"><div class="card-head"><h2>触发规则</h2><span class="hint">${trig.enabled ? '总开关已开' : '总开关关闭 · 改 triggers.yaml 的 enabled'}</span></div>
      ${ruleRowsTrig || '<p class="empty-line">还没有规则</p>'}</div>`;

  $('tab-body').querySelectorAll('[data-gate-expert]').forEach((b) => b.addEventListener('click', () => {
    gateExpert = b.dataset.gateExpert;
    renderGates();
  }));
  const edit = $('gate-edit');
  if (edit) edit.addEventListener('click', () => openGateEditor(rulesData));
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

  showModal('闸门规则草案', `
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
      await renderGates();
      return;
    }
    const why = (res.detail && (res.detail.code || res.detail.errors)) || res.status || '提交失败';
    $('ge-sim').innerHTML = `<p class="danger-text">${esc(JSON.stringify(why))}</p>`;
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

function assetLine(n) {
  return ASSET_KINDS.filter(([k]) => n[k] > 0).map(([k, label]) => `${label}${n[k]}`).join(' ');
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
      <p class="lim"><b class="dl">资产</b>${esc(assetLine(n) || '未挂资产')}${b.model ? ` · 模型 ${esc(b.model)}` : ''}</p>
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
    <div class="mc-assets">${assetLine(n) || '未挂资产'}</div>
  </button>`;
}

function assetItem(x) {
  const via = x.via === 'owner' ? '归属' : `参与第 ${x.step} 步`;
  const shared = (x.shared || 0) > 1 ? ` · ${x.shared} 人共用` : '';
  const remove = x.via === 'owner'
    ? `<button class="dr-x" data-unbind="${esc(x.id)}" title="从这位专家名下移除">×</button>`
    : '';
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
    const remove = x.via === 'owner' ? `<button class="dr-x" data-unbind="${esc(x.id)}" title="摘掉这份记忆">×</button>` : '';
    return `<li class="dr-item"><span class="dr-id">${esc(x.id)}</span><span class="dr-via">${esc(scope)} · ${x.shared || 1} 人共用</span>${remove}</li>`;
  }).join('');

  const ops = `<div class="dr-ops">
      <button class="btn" data-edit="${esc(b.id)}">编辑资料</button>
      ${b.retired
        ? `<button class="btn" data-status="${esc(b.id)}" data-to="active">恢复上岗</button>`
        : `<button class="btn danger" data-status="${esc(b.id)}" data-to="retired">停用</button>`}
    </div>`;

  return `<div class="dr-top">
      <p class="dr-meta">${esc(b.id)} · ${esc(dutyLabel(b))} · ${esc(DEPT_NAME[b.dept] || b.dept)}</p>
      <span class="tag ${b.retired ? 'off' : b.status}">${b.retired ? '已停用' : (STATUS_TEXT[b.status] || b.status)}</span>
    </div>
    ${b.model ? `<p class="dr-model">使用模型：<b>${esc(b.model)}</b></p>` : ''}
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
  const models = await api('/api/models');
  const modelOpts = (models.models || []).filter((m) => m.enabled).map((m) =>
    `<option value="${esc(m.id)}" ${d.model === m.id ? 'selected' : ''}>${esc(m.name)} · ${esc(m.id)}</option>`).join('');
  const sec = d.sections || {};
  const persona = d.persona || {};
  showModal(`编辑 · ${d.name}`, `
    <div class="form-grid">
      <label>姓名<input id="ex-name" value="${esc(d.name)}"></label>
      <label>使用模型<select id="ex-model"><option value="" ${d.model ? '' : 'selected'}>系统默认</option>${modelOpts}</select></label>
    </div>
    <label class="field-top">能力标签（逗号分隔）<input id="ex-tags" value="${esc((d.expertise || []).join(', '))}"></label>
    </div>
    <label class="field-top">职责（干什么）<textarea id="ex-duty" rows="3">${esc(sec['职责'] || '')}</textarea></label>
    <label class="field-top">边界（不干什么）<textarea id="ex-bound" rows="3">${esc(sec['边界'] || '')}</textarea></label>
    <label class="field-top">人格（怎么说话、怎么判断）<textarea id="ex-persona" rows="5">${esc(persona.body || '')}</textarea></label>
    <label class="check"><input type="checkbox" id="ex-always" ${persona.always_on ? 'checked' : ''}> 常驻注入（每次调用都带上）</label>
    <p class="hint">保存后立刻影响下一次派单。输入/输出两段不在表单里，保持原样。</p>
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
  const all = await api('/api/experts');
  const d = staffDeptData.find((x) => x.dept === dept);
  const taken = new Set([...(d?.experts || []).map((e) => e.id)]);
  const current = d?.minister?.id || '';
  const pool = (all || []).filter((x) => x.id !== current);
  const opts = pool.map((x) => {
    const isExpert = taken.has(x.id);
    return `<option value="${esc(x.id)}">${esc(x.name)}（${esc(x.id)}）${isExpert ? ' · 本部门专家，将自动卸下专家席' : ''}</option>`;
  }).join('');
  showModal(`更换部长 · ${DEPT_NAME[dept] || dept}`, `
    <p class="hint">部长管人、不接具体任务。同一人不能既当部长又在本部门当专家；选中在岗专家会自动从专家列摘掉。</p>
    <label class="field-top">选择部长
      <select id="sm-expert">${opts || '<option value="">无可更换人选</option>'}</select>
    </label>
    <div class="modal-actions"><button id="sm-save" class="btn primary" ${pool.length ? '' : 'disabled'}>确认更换</button><button data-close class="btn">取消</button></div>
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
  const all = await api('/api/experts');
  const d = staffDeptData.find((x) => x.dept === dept);
  const taken = new Set([...(d?.minister ? [d.minister.id] : []), ...(d?.experts || []).map((e) => e.id)]);
  const pool = (all || []).filter((x) => !taken.has(x.id));
  showModal(`添加专家 · ${DEPT_NAME[dept] || dept}`, `
    <p class="hint">从已登记的专家里选一位加入本部门，上岗后归部长管理。</p>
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
  const data = await api(`/api/projects/${encodeURIComponent(projectId)}/staff`);
  if (!assetsCache) assetsCache = await api('/api/assets').catch(() => []);
  const flat = [];
  data.forEach((d) => {
    if (d.minister) flat.push(d.minister);
    d.experts.forEach((e) => flat.push(e));
  });
  staffRows = flat;
  staffDeptData = data;

  $('tab-body').innerHTML = `<div class="staff-tools">
      <input id="sf-q" placeholder="搜索姓名 / id / 能力 / 资产" value="${esc(staffFilter.q)}">
      <select id="sf-role"><option value="all">全部角色</option><option value="minister" ${staffFilter.role === 'minister' ? 'selected' : ''}>部长</option><option value="expert" ${staffFilter.role === 'expert' ? 'selected' : ''}>专家</option></select>
      <select id="sf-status"><option value="all">全部状态</option><option value="busy" ${staffFilter.status === 'busy' ? 'selected' : ''}>任务中</option><option value="idle" ${staffFilter.status === 'idle' ? 'selected' : ''}>空闲</option><option value="off" ${staffFilter.status === 'off' ? 'selected' : ''}>休息</option></select>
      <label class="check"><input type="checkbox" id="sf-retired" ${staffFilter.retired ? 'checked' : ''}> 含已停用</label>
      <span class="st-count" id="sf-count"></span>
      <button id="sf-new" class="btn">+ 新建专家</button>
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

    if (!shown.length) {
      const active = [
        staffFilter.q ? `关键词「${esc(staffFilter.q)}」` : '',
        staffFilter.role !== 'all' ? `角色「${staffFilter.role === 'minister' ? '部长' : '专家'}」` : '',
        staffFilter.status !== 'all' ? `状态「${esc(STATUS_TEXT[staffFilter.status] || staffFilter.status)}」` : '',
      ].filter(Boolean).join(' + ');
      $('staff-list').innerHTML = `<div class="empty-state"><p>没有符合条件的人</p><span>当前筛选：${active || '无'}</span><button id="sf-clear" class="btn">清除筛选</button></div>`;
      $('sf-clear').addEventListener('click', () => {
        staffFilter = { q: '', role: 'all', status: 'all', retired: false };
        $('sf-q').value = '';
        $('sf-role').value = 'all';
        $('sf-status').value = 'all';
        $('sf-retired').checked = false;
        draw();
      });
      return;
    }

    const map = DEPT_KEYS.map((key, i) => {
      const d = data.find((x) => x.dept === key);
      const mins = d && d.minister ? 1 : 0;
      const exps = d ? d.experts.filter((e) => !e.retired) : [];
      const on = mins + exps.length;
      const tone = DEPT_TONE[key];
      return `<div class="sm-card ${on ? '' : 'dim'}" style="--dept-bg:var(${tone[0]});--dept-fg:var(${tone[1]})">
        <span class="sm-ico">${esc(DEPT_NAME[key].slice(0, 1))}</span>
        <span class="sm-body"><b>${esc(DEPT_NAME[key])}</b><small>${on ? esc(DEPT_ROLE[key]) : '待配置'}</small></span>
        <span class="sm-num"><b>${on}</b><small>在岗</small></span>
      </div>`;
    }).join('');

    $('staff-list').innerHTML = `<div class="staff-map">
        <div class="sm-hd"><b>部门版图</b><span>${DEPT_KEYS.length} 个部门 · ${data.filter((d) => d.minister || d.experts.some((e) => !e.retired)).length} 个已配置在岗 · 下方按部门分区平铺全部明细</span></div>
        <div class="sm-grid">${map}</div>
      </div>` + data.map((d) => {
      const minister = d.minister && match(d.minister) ? ministerRow(d.minister) : '';
      const experts = d.experts.filter(match);
      if (!minister && !experts.length) return '';
      const active = d.experts.filter((e) => !e.retired).length;
      const assets = (d.minister ? assetCounts(d.minister).total : 0)
        + d.experts.reduce((sum, e) => sum + assetCounts(e).total, 0);
      const scores = [d.minister, ...d.experts]
        .filter((x) => x && !x.retired && x.assessment && x.assessment.final != null)
        .map((x) => Number(x.assessment.final));
      const avg = scores.length ? Math.round(scores.reduce((a, b) => a + b, 0) / scores.length) : null;
      // 部门职能标签：由本部门专家真实能力聚合，不编造
      const funcs = [...new Set(d.experts.flatMap((e) => e.expertise || []))].slice(0, 5);
      const idx = String(DEPT_KEYS.indexOf(d.dept) + 1).padStart(2, '0');
      const tone = DEPT_TONE[d.dept];
      const toneStyle = tone ? `style="--dept-bg:var(${tone[0]});--dept-fg:var(${tone[1]})"` : '';
      return `<div class="dept-block" ${toneStyle}>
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
            ${d.minister ? `<div class="dept-add"><button class="btn tiny" data-set-minister="${esc(d.dept)}">更换部长</button><button class="btn tiny" data-add-expert="${esc(d.dept)}">+ 添加专家</button><span class="dept-add-hint">由 ${esc(d.minister.name)} 管理</span></div>` : `<div class="dept-add"><button class="btn tiny" data-set-minister="${esc(d.dept)}">+ 设置部长</button><span class="dept-add-hint">本部门尚未设部长</span></div>`}
            ${experts.length ? `<div class="mcards">${experts.map(expertCard).join('')}</div>` : ''}
          </div>
        </div>`;
    }).join('');

    $('staff-list').querySelectorAll('[data-expert]').forEach((el) => el.addEventListener('click', () => {
      const b = flat.find((x) => x.id === el.dataset.expert && x.dept === el.dataset.dept);
      if (b) showStaffDrawer(b);
    }));

    $('staff-list').querySelectorAll('[data-add-expert]').forEach((el) => el.addEventListener('click', () => openAddExpert(el.dataset.addExpert)));
    $('staff-list').querySelectorAll('[data-set-minister]').forEach((el) => el.addEventListener('click', () => openSetMinister(el.dataset.setMinister)));
  };

  $('sf-q').addEventListener('input', (e) => {
    staffFilter.q = e.target.value;
    window.clearTimeout(renderStaff._t);
    renderStaff._t = window.setTimeout(draw, 280);
  });
  $('sf-role').addEventListener('change', (e) => { staffFilter.role = e.target.value; draw(); });
  $('sf-status').addEventListener('change', (e) => { staffFilter.status = e.target.value; draw(); });
  $('sf-retired').addEventListener('change', (e) => { staffFilter.retired = e.target.checked; draw(); });
  $('sf-new').addEventListener('click', openNewExpert);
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
  if (!sopsCache) sopsCache = await api('/api/sops');
  const flows = await api(`/api/projects/${encodeURIComponent(projectId)}/flows`);
  if (!activeFlowId || !flows.find((f) => f.run_id === activeFlowId)) activeFlowId = flows.length ? flows[0].run_id : null;
  if (activeFlowId) activeFlow = await api(`/api/flows/${encodeURIComponent(activeFlowId)}`).catch(() => null);
  else activeFlow = null;

  const shown = flows.filter((f) => flowFilter === 'all' || (flowFilter === 'running' ? f.status === 'in_progress' : f.status === 'done'));
  const list = shown.map((f) => {
    const pct = f.status === 'done' ? 100 : Math.max(12, Number(f.current_step || 1) * 30);
    return `<button class="flow-pick ${f.run_id === activeFlowId ? 'on' : ''}" data-flow="${esc(f.run_id)}">
      <span class="fp-top"><span class="fp-id">${esc(f.run_id)}</span><span class="tag ${f.status === 'done' ? 'done' : 'ready'}">${f.status === 'done' ? '已结案' : '进行中'}</span></span>
      <span class="fp-meta">${esc(f.sop_id || '')} · ${f.status === 'done' ? '完成' : `步骤 ${f.current_step || 1}`}</span>
      <span class="fp-bar"><i style="width:${pct}%"></i></span>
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
  const allExperts = [...new Set([...expertOpts, ...(catalogCache ? catalogCache.experts.map((e) => e.id) : [])])];
  const steps = f.steps.map((s) => {
    const markCls = s.status === 'done' ? 'done' : (s.status === 'ready' ? 'ready' : '');
    const statusTag = { done: '已完成', ready: '待派', waiting: '未开始' }[s.status] || s.status;
    const markText = s.status === 'done' ? '✓' : s.step;
    let upstream = '';
    if (s.input_from) {
      const prev = f.steps.find((x) => x.step === s.input_from);
      const text = prev && prev.finding ? `${prev.finding.conclusion || ''}（${prev.finding.confidence ?? '—'}）` : '等待上游结论';
      upstream = `<div class="upstream-box"><div class="ub-title">上游输入 ← 步骤 ${s.input_from} 结论</div>${esc(text)}</div>`;
    }
    let finding = '';
    if (s.finding) {
      const ev = (s.finding.evidence || []).map((e) => `<li>${esc(e)}</li>`).join('');
      finding = `<div class="finding-box">
        <div class="fb-title">结论单 · run_id ${esc(s.run_id || `${f.run_id}-s${s.step}`)}</div>
        结论：${esc(s.finding.conclusion || '')}<br>置信度：${esc(s.finding.confidence ?? '—')}
        ${ev ? `<ul class="evidence">${ev}</ul>` : ''}
        <div class="fb-meta">派给 ${esc(s.expert)} · ${esc(s.operator || '')} · ${esc(s.at || '')}</div>
      </div>`;
    }
    let actions = '';
    if (s.status === 'ready') {
      const opts = allExperts.map((e) => `<option value="${esc(e)}" ${e === s.expert ? 'selected' : ''}>${esc(e)}</option>`).join('');
      actions = `<div class="flow-actions">
        <select class="flow-select" data-expert-step="${s.step}">${opts}</select>
        <button class="flow-btn primary" data-dispatch="${s.step}">派发给 ${esc(s.expert)}</button>
      </div>`;
    } else if (s.status === 'done') {
      actions = `<div class="flow-actions"><button class="flow-btn" data-advance="${s.step}">看完结论 · 推进</button></div>`;
    }
    return `<div class="flow-step">
      <div class="step-mark ${markCls}">${esc(markText)}</div>
      <div class="flow-step-body">
        <div class="flow-step-top"><span class="flow-step-title">步骤 ${s.step} · ${esc(s.expert)}</span><span class="tag ${s.status === 'done' ? 'done' : s.status === 'ready' ? 'ready' : 'waiting'}">${statusTag}</span></div>
        <p class="flow-q">${esc(s.question)}</p>${upstream}${finding}${actions}
      </div>
    </div>`;
  }).join('');
  const events = (f.events || []).map((e) => `<div class="event-row">
    <span class="ev-at">${esc(e.at)}</span><span class="ev-kind">${esc(e.kind)}</span>
    <span class="muted">${esc(e.operator || '')}${e.expert ? ` · 派给 ${esc(e.expert)}` : ''}</span>
  </div>`).join('');
  return `<div class="card">
    <div class="card-head"><h2>${esc(f.title || f.sop_id || f.run_id)}</h2><span class="tag ${f.status === 'done' ? 'done' : 'ready'}">${f.status === 'done' ? '已结案' : '进行中'}</span></div>
    <p class="card-sub">${esc(f.run_id)} · ${esc(f.sop_id)} · 建流程 ${esc(f.operator)}</p>${steps}
    ${f.status === 'in_progress' ? `<div class="flow-actions" style="margin-top:14px"><button class="flow-btn" data-close-flow="1">提前结案</button></div>` : ''}
  </div>
  <div class="card"><div class="card-head"><h2>操作留痕</h2><span class="hint">append-only</span></div>${events || '<p class="empty-line">暂无留痕</p>'}</div>`;
}

function bindFlowActions() {
  $('tab-body').querySelectorAll('[data-dispatch]').forEach((b) => b.addEventListener('click', async () => {
    const step = Number(b.dataset.dispatch);
    const sel = $('tab-body').querySelector(`[data-expert-step="${step}"]`);
    const expert = sel ? sel.value : '';
    b.textContent = '执行中…'; b.disabled = true;
    const res = await post(`/api/flows/${encodeURIComponent(activeFlowId)}/dispatch`, { step, expert, operator: OPERATOR });
    if (res.detail) {
      const d = res.detail;
      const wait = d.retry_after_s ? ` · ${d.retry_after_s}s 后可试` : '';
      b.textContent = `${d.code || '派单失败'}${wait}`;
      b.title = d.message || '';
      b.disabled = false;
      b.classList.add('blocked-flash');
      return;
    }
    activeFlow = res; await renderFlows();
  }));
  $('tab-body').querySelectorAll('[data-advance]').forEach((b) => b.addEventListener('click', async () => {
    const step = Number(b.dataset.advance);
    await post(`/api/flows/${encodeURIComponent(activeFlowId)}/advance`, { step, operator: OPERATOR });
    await renderFlows();
  }));
  const closeBtn = $('tab-body').querySelector('[data-close-flow]');
  if (closeBtn) closeBtn.addEventListener('click', async () => {
    await post(`/api/flows/${encodeURIComponent(activeFlowId)}/close`, { operator: OPERATOR });
    await renderFlows();
  });
}

function openFlowForm() {
  const sops = sopsCache || [];
  const sopOpts = sops.map((s) => `<option value="${esc(s.id)}">${esc(s.name)}（${esc(s.id)}）</option>`).join('');
  const first = sops[0];
  const ctxInputs = first ? first.steps.flatMap((s) => Array.from(s.question.matchAll(/\{(\w+)\}/g)).map((m) => m[1])) : [];
  const ctxHtml = [...new Set(ctxInputs)].map((k) => `<label>${esc(k)}<input id="fc-${esc(k)}" placeholder="例如 ${k === 'nav' ? '1.05' : '值'}"></label>`).join('');
  showModal('新建流程', `
    <div class="form-grid"><label>流程 run_id<input id="fc-run" placeholder="例如 flow-a1"></label><label>SOP 菜单<select id="fc-sop">${sopOpts}</select></label></div>
    <div class="form-section">初始 context（填问题模板里的变量）</div>
    ${ctxHtml || '<p class="empty-line">这份 SOP 没有变量</p>'}
    <div class="modal-actions"><button id="fc-create" class="btn primary">建流程</button><button data-close class="btn">取消</button></div>
    <div id="fc-result"></div>`);
  $('fc-create').addEventListener('click', async () => {
    const run_id = $('fc-run').value.trim();
    const sop_id = $('fc-sop').value;
    if (!run_id) { $('fc-result').innerHTML = '<p class="danger-text">请填流程 run_id</p>'; return; }
    const context = {};
    [...new Set(ctxInputs)].forEach((k) => { const el = $(`fc-${k}`); if (el && el.value.trim()) context[k] = el.value.trim(); });
    const res = await post('/api/flows', { run_id, project: projectId, sop_id, context, operator: OPERATOR });
    if (res.detail) { $('fc-result').innerHTML = `<p class="danger-text">建流程失败：${esc(errText(res.detail))}</p>`; return; }
    activeFlowId = run_id; hideModal(); await renderFlows();
  });
}

/* ---------- 资产库 ---------- */
async function renderAssets() {
  if (!assetsCache) assetsCache = await api('/api/assets');
  if (!sopsCache) sopsCache = await api('/api/sops');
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
  const counts = Object.keys(KIND_NAME).map((k) => assetsCache.filter((a) => a.kind === k).length);
  const nav = Object.keys(KIND_NAME).map((k, i) => `<button class="${assetKind === k ? 'on' : ''}" data-kind="${k}"><span>${KIND_ICON[k]} ${KIND_NAME[k]}</span><span class="an-count">${counts[i]}</span></button>`).join('');
  const items = assetsCache.filter((a) => a.kind === assetKind).map((a) => {
    let chain = '';
    if (a.kind === 'sop') {
      const sop = (sopsCache || []).find((s) => s.id === a.id || a.id.startsWith(s.id));
      if (sop) chain = `<div class="sop-chain">${sop.steps.map((s) => `<span class="sc-node">${esc(s.expert)}</span>`).reduce((acc, node, i) => acc + (i ? '<span class="sc-arrow">→</span>' : '') + node, '')}</div>`;
    }
    const refs = (a.used_by || []).map(refName).join('、') || '—';
    const isExpert = a.kind === 'expert';
    const title = a.name || a.id;
    const subId = a.name && a.name !== a.id ? `<span class="ai-subid">${esc(a.id)}</span>` : '';
    const unreg = isExpert && a.registered === false ? '<span class="tag warn">未登记</span>' : '';
    const staffed = isExpert && staffIds.has(a.id);
    const staffTag = isExpert ? `<span class="tag ${staffed ? 'done' : 'muted-tag'}">${staffed ? '在岗' : '未排班'}</span>` : '';
    const editBtn = isExpert ? `<button class="btn tiny" data-edit-asset="${esc(a.id)}">编辑</button>` : `<button class="btn tiny" data-usedby="${esc(a.id)}">改归属</button>`;
    // 类型专属字段：不同资产各有各的关键信息，显示出来才知道它干什么、归谁用
    let extra = '';
    if (isExpert) {
      const dept = (staffDeptById[a.id] || []).join('、');
      extra = `<div class="ai-extra"><span>在岗部门 <b>${esc(dept || '未排班')}</b></span></div>`;
    } else if (a.kind === 'skill' && (a.tags || []).length) {
      extra = `<div class="ai-extra"><span>命中词 <b>${esc(a.tags.join('、'))}</b></span></div>`;
    } else if (a.kind === 'memory' && (a.scope || []).length) {
      extra = `<div class="ai-extra"><span>作用域 <b>${esc(a.scope.map(refName).join('、'))}</b></span></div>`;
    } else if (a.kind === 'position') {
      extra = `<div class="ai-extra"><span>环节 <b>${esc(a.stage || '—')}</b></span><span>项目 <b>${esc(refName(a.project || '—'))}</b></span></div>`;
    }
    return `<div class="asset-item">
      <div class="ai-top"><span class="ai-id">${esc(title)}</span>${subId}<span class="tag ${a.kind === 'sop' ? 'sop' : isExpert ? 'role-expert' : ''}">${KIND_NAME[a.kind] || a.kind}</span>${staffTag}${unreg}<span class="tag ${a.always_on ? 'info' : ''}">${a.always_on ? '常驻' : '按需'}</span>${editBtn}</div>
      <div class="ai-path">${esc(a.path || '')}</div>${chain}${extra}
      <div class="asset-meta"><span>版本 <b>v${esc(a.version || '—')}</b></span><span>被引用 <b>${esc(refs)}</b></span>${a.verified_at ? `<span>核验 <b>${esc(a.verified_at)}</b></span>` : ''}</div>
    </div>`;
  }).join('');
  $('tab-body').innerHTML = `<p class="hint" style="margin-bottom:14px">资产是项目引用的定义，不属于单个项目；新增走 validate → simulate → Owner 回编号 → deploy。</p>
    <div class="asset-layout">
      <div class="asset-nav">${nav}<button data-add-kind="${assetKind}" class="btn" style="margin-top:8px">+ 新增${KIND_NAME[assetKind]}</button></div>
      <div class="asset-list">${items || `<div class="card"><p class="empty-line">暂无${KIND_NAME[assetKind]}类资产</p></div>`}</div>
    </div>`;
  $('tab-body').querySelectorAll('[data-kind]').forEach((b) => b.addEventListener('click', () => { assetKind = b.dataset.kind; renderAssets(); }));
  $('tab-body').querySelector('[data-add-kind]').addEventListener('click', () => openAssetForm(assetKind));
  $('tab-body').querySelectorAll('[data-usedby]').forEach((b) => b.addEventListener('click', () => {
    const asset = assetsCache.find((x) => x.id === b.dataset.usedby);
    if (asset) openUsedBy(asset);
  }));
  $('tab-body').querySelectorAll('[data-edit-asset]').forEach((b) => b.addEventListener('click', () => openExpertEdit(b.dataset.editAsset)));
}

async function renderModels() {
  const data = await api('/api/models');
  const cards = (data.models || []).map((m) => {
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
  $('tab-body').innerHTML = `<p class="hint" style="margin-bottom:14px">模型只登记配置与选型参数，凭证（base_url / api_key）只从环境变量读，不落盘、不回显。给专家分配在「在岗专家 → 编辑资料」里选。</p>
    <div class="model-list">${cards}</div>`;
  $('tab-body').querySelectorAll('[data-mdefault]').forEach((b) => b.addEventListener('click', async () => {
    const res = await send('/api/models/default', 'POST', { model_id: b.dataset.mdefault });
    if (res.detail) { alert(res.detail.message || '设置失败'); return; }
    await renderModels();
  }));
  $('tab-body').querySelectorAll('[data-mtoggle]').forEach((b) => b.addEventListener('click', async () => {
    const res = await send(`/api/models/${encodeURIComponent(b.dataset.mtoggle)}/toggle`, 'POST', { enabled: b.dataset.on === '1' });
    if (res.detail) { alert(res.detail.message || '操作失败'); return; }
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
  const all = await api('/api/experts');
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

async function openAssetForm(kind) {
  if (!catalogCache) catalogCache = await api('/api/catalog');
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
  const expertOptions = (selected) => cats.experts.map((e) => `<option value="${esc(e.id)}" ${selected === e.id ? 'selected' : ''}>${esc(e.name)}（${esc(e.id)}）</option>`).join('');
  const channelChecks = cats.channels.map((c) => `<label class="check"><input type="checkbox" value="${esc(c)}" ${c === 'web' ? 'checked' : ''}> ${esc(c)}</label>`).join('');
  const deptRows = cats.departments.map((d) => `<div class="dept-form">
    <div class="dept-form-title">${esc(DEPT_NAME[d] || d)} <span class="muted">${esc(d)}</span></div>
    <label>部长（管人）<select data-minister="${d}"><option value="">—</option>${expertOptions('')}</select></label>
    <label>专家（做事，逗号分隔 id）<input data-experts="${d}" placeholder="例如 redteam,senior-dev"></label>
  </div>`).join('');
  showModal('接入新项目', `
    <div class="form-grid"><label>项目 ID<input id="np-id" placeholder="my-project"></label><label>项目名称<input id="np-name" placeholder="我的项目"></label></div>
    <div class="form-section">通道</div><div class="check-row">${channelChecks}</div>
    <div class="form-section">部门编制（部长与专家不能同一人）</div>${deptRows}
    <div class="modal-actions"><button id="np-preview" class="btn primary">预览草稿</button><button data-close class="btn">取消</button></div>
    <div id="np-result"></div>`);
  $('np-preview').addEventListener('click', async () => {
    const project = $('np-id').value.trim();
    const name = $('np-name').value.trim();
    if (!project || !name) { $('np-result').innerHTML = '<p class="danger-text">项目 ID 与名称必填</p>'; return; }
    const departments = cats.departments.map((d) => ({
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
  const rows = data.map((r) => `<div class="inv-card">
    <div class="ic-top"><span class="ic-run">${esc(r.run_id)}</span><span class="tag ${r.status === 'ok' ? 'done' : 'warn'}">${esc(r.status)}</span></div>
    <div class="row"><span class="muted">专家 ${esc(r.expert)} · ${esc(r.created_at)}</span><span class="muted">置信度 ${r.confidence == null ? '—' : Number(r.confidence).toFixed(2)}</span></div>
    <p>${esc(r.conclusion || '（无结论）')}</p>
  </div>`).join('');
  $('tab-body').innerHTML = rows || '<div class="card"><p class="empty-line">这个项目还没有调研记录。自动化系统通过 <code>POST /investigate</code> 调用后会出现在这里。</p></div>';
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
  const cls = { committed: 'done', pending: 'warn', failed: 'danger', authorization: 'ready' };
  const rows = data.map((r) => `<div class="row"><span class="muted">${esc(r.at)}</span>
    <span class="grow">${esc(r.target || r.authorization || '')}</span>
    <span class="tag ${cls[r.status] || ''}">${esc(r.status || r.kind)}</span></div>`).join('');
  $('tab-body').innerHTML = `<div class="card"><div class="card-head"><h2>审计与质疑</h2><span class="hint">append-only</span></div>${rows || '<p class="empty-line">这个项目还没有审计记录。</p>'}</div>`;
}

function initTheme() {
  const btn = $('theme-toggle');
  btn.addEventListener('click', () => {
    const cur = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', cur);
    try { localStorage.setItem('aiemployee-theme', cur); } catch (e) {}
  });
}

async function init() {
  initTheme();
  catalogCache = await api('/api/catalog');
  projectsCache = await api('/api/projects');
  if (!projectsCache.length) { $('main').innerHTML = '<p class="empty-line">还没有项目卡。点左侧「接入项目」新增。</p>'; return; }
  projectId = projectsCache[0].id;
  const rawHash = (location.hash || '').replace('#', '');
  const [hashTab, hashExpert] = rawHash.split('/');
  if (['overview', 'staff', 'flows', 'assets', 'models', 'gates', 'investigations', 'tasks', 'audit'].includes(hashTab)) currentTab = hashTab;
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
