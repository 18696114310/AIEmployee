const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const api = (url, options) => fetch(url, options).then((r) => r.json());
const post = (url, body) => api(url, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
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
let staffFilter = { q: '', role: 'all', status: 'all' };
let assetKind = 'expert';
let collapsedDepts = new Set();

const DEPT_NAME = { gm: '总经办', general: '综合部', market: '市场部', product: '产品部', rd: '研发部' };
const KIND_NAME = { expert: '专家', skill: '技能', memory: '记忆', sop: 'SOP', tool: 'tool' };
const KIND_ICON = { expert: '◈', skill: '◐', memory: '▤', sop: '≡', tool: '⌘' };
const STATUS_TEXT = { busy: '任务中', idle: '空闲', off: '休息' };
const OPERATOR = 'Owner';

const ICON = { overview: '▦', staff: '♟', flows: '⇄', assets: '◫', investigations: '⌕', tasks: '✓', audit: '⛨' };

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
    ]],
    ['运行', [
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
    investigations: renderInvestigations, tasks: renderTasks, audit: renderAudit,
  };
  await (map[currentTab] || renderOverview)();
}

/* ---------- 概览 ---------- */
async function renderOverview() {
  const p = currentProject;
  const staff = await api(`/api/projects/${encodeURIComponent(projectId)}/staff`);
  const flows = await api(`/api/projects/${encodeURIComponent(projectId)}/flows`).catch(() => []);
  const members = staff.flatMap((d) => [d.minister, ...d.experts].filter(Boolean));
  const totalTokens = members.reduce((s, m) => s + (Number(m.kpi.tokens) || 0), 0);
  const totalCalls = members.reduce((s, m) => s + (Number(m.kpi.calls) || 0), 0);
  const totalDone = members.reduce((s, m) => s + (Number(m.kpi.delivered) || 0), 0);
  const running = flows.filter((f) => f.status === 'in_progress').length;
  const maxTokens = Math.max(...members.map((m) => Number(m.kpi.tokens) || 0), 1);
  const allocation = members.map((m) => `<div class="alloc-row">
    <span>${esc(m.name)} <span class="muted">${m.role === 'minister' ? '部长' : '专家'}</span></span>
    <div class="alloc-bar"><i class="${m.role}" style="width:${Math.round((Number(m.kpi.tokens) || 0) / maxTokens * 100)}%"></i></div>
    <span class="alloc-val">${fmtNum(m.kpi.tokens)}</span></div>`).join('');
  const depts = (p.staffing || []).map((d) => `<div class="row"><span class="grow">${esc(DEPT_NAME[d.dept] || d.dept)}</span><span class="muted">部长 ${esc(d.minister || '未配置')} · 专家 ${(d.experts || []).length}</span></div>`).join('');
  const lanes = flows.map((f) => {
    const st = f.status === 'done' ? 'done' : 'wait';
    const stepCls = f.status === 'done' ? 'done' : 'wait';
    return `<div class="flow-lane">
      <span class="lane-id">${esc(f.run_id)}</span>
      <span class="lane-sop">${esc(f.sop_id || '')}</span>
      <span class="lane-bar"><i class="${st}" style="width:${f.status === 'done' ? 100 : Math.max(12, Number(f.current_step || 1) * 30)}%"></i></span>
      <span class="lane-step">${f.status === 'done' ? '已结案' : `步骤 ${f.current_step || 1}`}</span>
      <span class="lane-owner"><span class="tag ${f.status === 'done' ? 'done' : 'ready'}">${f.status === 'done' ? '完成' : '进行中'}</span></span>
    </div>`;
  }).join('');
  $('tab-body').innerHTML = `
    <div class="stats">
      ${statCard('token 使用量', fmtNum(totalTokens), 'tokens', 'accent-b', '◈')}
      ${statCard('累计调用', totalCalls, '次', 'info-b', '↻')}
      ${statCard('运行中流程', running, '条', 'purple-b', '⇄')}
      ${statCard('在任务', p.summary.busy, '人', 'warn-b', '◷')}
      ${statCard('专家 / 部长', p.summary.staff, '位', '', '♟')}
      ${statCard('累计交付', totalDone, '件', 'success-b', '✓')}
    </div>
    <div class="card"><div class="card-head"><h2>运行中的流程</h2><span class="hint">并发视图 · 点击「流程台」逐条推进</span></div>
      ${lanes || '<p class="empty-line">还没有流程。到「流程台」选一份 SOP 建一条。</p>'}</div>
    <div class="card"><div class="card-head"><h2>token 使用分布</h2><span class="hint">按人</span></div>${allocation || '<p class="empty-line">暂无数据</p>'}</div>
    <div class="card"><div class="card-head"><h2>两级管理职责</h2><span class="hint">编制约束</span></div>${dutyCard()}</div>
    <div class="card"><div class="card-head"><h2>部门编制</h2><span class="hint">共 ${p.summary.departments} 个部门</span></div>${depts || '<p class="empty-line">没有在岗卡</p>'}</div>`;
}

/* ---------- 在岗专家 ---------- */
function memberCard(b) {
  const duty = b.duty || { label: b.role === 'minister' ? '部长' : '专家', limit: '' };
  const now = b.current ? `<div class="now">正在处理：${esc(b.current.title)} · ${esc(b.current.id)}</div>` : '';
  const skills = (b.expertise || []).map((s) => `<span class="skill">${esc(s)}</span>`).join('');
  return `<div class="member">
    <div class="member-line">
      <span class="dot ${b.status}"></span>
      <span class="member-name">${esc(b.name)}</span>
      <span class="tag role-${b.role}">${esc(duty.label)}</span>
      <span class="tag ${b.status}">${STATUS_TEXT[b.status] || b.status}</span>
      <span class="member-id">${esc(b.id)}</span>
      <span class="member-mini">
        <span>交付 <b>${b.kpi.delivered}</b></span>
        <span>调用 <b>${b.kpi.calls}</b></span>
        <span>token <b>${fmtNum(b.kpi.tokens)}</b></span>
      </span>
    </div>
    <p class="member-work"><b>工作内容：</b>${esc(b.dutyText || '暂无工作内容描述')}</p>
    ${skills ? `<div class="skills">${skills}</div>` : ''}
    ${now}
    ${kpiGrid(b.kpi)}
  </div>`;
}

async function renderStaff() {
  const data = await api(`/api/projects/${encodeURIComponent(projectId)}/staff`);
  const draw = () => {
    const { q, role, status } = staffFilter;
    const match = (b) => {
      if (!b) return false;
      if (role !== 'all' && b.role !== role) return false;
      if (status !== 'all' && b.status !== status) return false;
      if (q && `${b.name} ${b.id} ${(b.expertise || []).join(' ')} ${b.dutyText || ''}`.toLowerCase().indexOf(q.toLowerCase()) < 0) return false;
      return true;
    };
    const html = `<div class="staff-tools">
      <input id="sf-q" placeholder="搜索姓名 / id / 技能 / 内容" value="${esc(q)}">
      <select id="sf-role"><option value="all">全部角色</option><option value="minister" ${role === 'minister' ? 'selected' : ''}>部长</option><option value="expert" ${role === 'expert' ? 'selected' : ''}>专家</option></select>
      <select id="sf-status"><option value="all">全部状态</option><option value="busy" ${status === 'busy' ? 'selected' : ''}>任务中</option><option value="idle" ${status === 'idle' ? 'selected' : ''}>空闲</option><option value="off" ${status === 'off' ? 'selected' : ''}>休息</option></select>
    </div>
    ${data.map((d) => {
      const minister = match(d.minister) ? memberCard(d.minister) : '';
      const experts = d.experts.filter(match).map(memberCard).join('');
      if (!minister && !experts) return '';
      const collapsed = collapsedDepts.has(d.dept);
      return `<div class="card dept-card">
        <div class="dept-head ${collapsed ? 'collapsed' : ''}" data-dept="${esc(d.dept)}">
          <h3>${esc(DEPT_NAME[d.dept] || d.dept)}</h3>
          <span class="badge">部长 ${d.minister ? 1 : 0} · 专家 ${d.experts.length}</span>
          <span class="chev">▾</span>
        </div>
        <div class="dept-body" ${collapsed ? 'hidden' : ''}>
          ${minister ? `<div class="group-label">部长 · 管人</div>${minister}` : ''}
          ${experts ? `<div class="group-label">专家 · 做事</div>${experts}` : ''}
        </div>
      </div>`;
    }).join('')}`;
    $('tab-body').innerHTML = html;
    $('sf-q').addEventListener('input', (e) => { staffFilter.q = e.target.value; draw(); });
    $('sf-role').addEventListener('change', (e) => { staffFilter.role = e.target.value; draw(); });
    $('sf-status').addEventListener('change', (e) => { staffFilter.status = e.target.value; draw(); });
    $('tab-body').querySelectorAll('[data-dept]').forEach((el) => el.addEventListener('click', () => {
      const d = el.dataset.dept;
      if (collapsedDepts.has(d)) collapsedDepts.delete(d); else collapsedDepts.add(d);
      draw();
    }));
  };
  draw();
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
    if (res.detail) { b.textContent = '派单失败'; b.disabled = false; return; }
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
    if (res.detail) { $('fc-result').innerHTML = `<p class="danger-text">建流程失败：${esc(res.detail.code || '未知')}</p>`; return; }
    activeFlowId = run_id; hideModal(); await renderFlows();
  });
}

/* ---------- 资产库 ---------- */
async function renderAssets() {
  if (!assetsCache) assetsCache = await api('/api/assets');
  if (!sopsCache) sopsCache = await api('/api/sops');
  const counts = Object.keys(KIND_NAME).map((k) => assetsCache.filter((a) => a.kind === k).length);
  const nav = Object.keys(KIND_NAME).map((k, i) => `<button class="${assetKind === k ? 'on' : ''}" data-kind="${k}"><span>${KIND_ICON[k]} ${KIND_NAME[k]}</span><span class="an-count">${counts[i]}</span></button>`).join('');
  const items = assetsCache.filter((a) => a.kind === assetKind).map((a) => {
    let chain = '';
    if (a.kind === 'sop') {
      const sop = (sopsCache || []).find((s) => s.id === a.id || a.id.startsWith(s.id));
      if (sop) chain = `<div class="sop-chain">${sop.steps.map((s) => `<span class="sc-node">${esc(s.expert)}</span>`).reduce((acc, node, i) => acc + (i ? '<span class="sc-arrow">→</span>' : '') + node, '')}</div>`;
    }
    const used = (a.used_by || []).join('、') || '—';
    return `<div class="asset-item">
      <div class="ai-top"><span class="ai-id">${esc(a.id)}</span><span class="tag ${a.kind === 'sop' ? 'sop' : a.kind === 'expert' ? 'role-expert' : ''}">${KIND_NAME[a.kind] || a.kind}</span><span class="tag ${a.always_on ? 'info' : ''}">${a.always_on ? '常驻' : '按需'}</span></div>
      <div class="ai-path">${esc(a.path || '')}</div>${chain}
      <div class="asset-meta"><span>版本 <b>v${esc(a.version || '—')}</b></span><span>被引用 <b>${esc(used)}</b></span>${a.verified_at ? `<span>核验 <b>${esc(a.verified_at)}</b></span>` : ''}</div>
    </div>`;
  }).join('');
  $('tab-body').innerHTML = `<p class="hint" style="margin-bottom:14px">资产是项目引用的定义，不属于单个项目；新增走 validate → simulate → Owner 回编号 → deploy。</p>
    <div class="asset-layout">
      <div class="asset-nav">${nav}<button data-add-kind="${assetKind}" class="btn" style="margin-top:8px">+ 新增${KIND_NAME[assetKind]}</button></div>
      <div class="asset-list">${items || `<div class="card"><p class="empty-line">暂无${KIND_NAME[assetKind]}类资产</p></div>`}</div>
    </div>`;
  $('tab-body').querySelectorAll('[data-kind]').forEach((b) => b.addEventListener('click', () => { assetKind = b.dataset.kind; renderAssets(); }));
  $('tab-body').querySelector('[data-add-kind]').addEventListener('click', () => openAssetForm(assetKind));
}

async function openAssetForm(kind) {
  if (!catalogCache) catalogCache = await api('/api/catalog');
  const scopeHint = kind === 'memory' ? `<label>作用域（项目 id，逗号分隔）<input id="af-scope" placeholder="${esc(projectId)}"></label>` : '';
  showModal(`新增${KIND_NAME[kind]}`, `
    <label>名称<input id="af-name" placeholder="例如 new-check"></label>${scopeHint}
    <div class="modal-actions"><button id="af-preview" class="btn primary">校验并预览</button><button data-close class="btn">取消</button></div>
    <div id="af-result"></div>`);
  $('af-preview').addEventListener('click', async () => {
    const name = $('af-name').value.trim();
    if (!name) { $('af-result').innerHTML = '<p class="danger-text">请填名称</p>'; return; }
    const scope = $('af-scope') ? $('af-scope').value.split(',').map((s) => s.trim()).filter(Boolean) : [];
    const result = await post('/api/assets/validate', { kind, name, scope });
    if (result.status !== 'PASS') { $('af-result').innerHTML = `<p class="danger-text">校验失败：${esc(result.code || result.message || '未知')}</p>`; return; }
    const impact = await post('/api/assets/simulate', { id: result.id });
    const lines = impact.status === 'PASS'
      ? `受影响专家：${esc((impact.affected_experts || []).join('、') || '无')}<br>受影响项目：${esc((impact.affected_projects || []).join('、') || '无')}`
      : esc(impact.code || '影响面未知');
    $('af-result').innerHTML = `
      <div class="preview-box"><b>草稿</b><br>编号：${esc(result.id)}<br>落点：${esc(result.plan.target)}<br>${lines}</div>
      <label>授权编号（Owner 确认后填写）<input id="af-auth" placeholder="例如 A-2026-001"></label>
      <div class="modal-actions"><button id="af-deploy" class="btn primary">确认部署</button></div>`;
    $('af-deploy').addEventListener('click', async () => {
      const authorization = $('af-auth').value.trim();
      if (!authorization) { $('af-result').innerHTML += '<p class="danger-text">授权编号必填</p>'; return; }
      const done = await post('/api/assets/deploy', { plan: result.plan, authorization });
      if (done.status === 'deployed') { assetsCache = null; hideModal(); await renderProject(); }
      else $('af-result').innerHTML += `<p class="danger-text">部署失败：${esc(done.status)}</p>`;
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
    if (result.status !== 'DRAFT') { $('np-result').innerHTML = `<p class="danger-text">校验失败：${esc(result.code || result.message || '未知')}</p>`; return; }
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
      else $('np-result').innerHTML += `<p class="danger-text">落盘失败：${esc(done.detail?.code || done.status || '未知')}</p>`;
    });
  });
}

function showModal(title, body) {
  $('modal-title').textContent = title;
  $('modal-body').innerHTML = body;
  $('modal').classList.add('show');
  $('modal').querySelectorAll('[data-close]').forEach((b) => b.addEventListener('click', hideModal));
}
function hideModal() { $('modal').classList.remove('show'); }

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
  renderSwitcher();
  renderProjectMenu();
  $('project-switch').addEventListener('click', () => { const m = $('project-list'); m.hidden = !m.hidden; });
  document.addEventListener('click', (e) => {
    const m = $('project-list');
    if (m && !m.hidden && !e.target.closest('.project-switch-wrap')) m.hidden = true;
  });
  $('new-project').addEventListener('click', openNewProjectForm);
  $('modal').addEventListener('click', (e) => { if (e.target === $('modal')) hideModal(); });
  await renderProject();
}

init();
