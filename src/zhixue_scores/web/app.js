'use strict';

/* ------------------------------------------------------------------ helpers */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const state = {
  view: 'overview',
  loggedIn: false,
  user: null,
  exams: null,       // { items: [], updatedAt }
  homeworks: null,   // { items: [], updatedAt }
  hwError: '',
  trends: null,
  loading: false,
  trendSubject: '总分',
  trendMetric: 'rate',
  paperCache: new Map(),
  drawerOwner: null,
  studyExamId: null,
  studyReportType: 'exam',
  studyReport: null,
  studyCache: new Map(),
  studyPaperCache: new Map(),
  hwDetailCache: new Map(),
  compPolishTab: 'suggestion',
  examQuery: '',
  hwQuery: '',
  hwSubject: '',
  aiDiag: null,
  aiDiagSubject: '',
  aiPlan: null,
  aiPlanDetail: null,
  aiPlanWeek: '',
  aiPlanSubject: '',
  community: null,
  communityOpen: new Set(),
  messages: null,
  profileExtra: null,
  phaseReport: null,
  phaseSubject: '',
  photoRecords: null,
  photoSource: '',
  photoSubject: '',
  photoYear: '',
  photoHistory: null,
  vocabulary: null,
};

const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function fmtNum(v) {
  if (v === null || v === undefined || v === '' || Number.isNaN(Number(v))) return '—';
  const n = Number(v);
  return Number.isInteger(n) ? String(n) : String(Math.round(n * 10) / 10);
}
function fmtRate(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
  return Number(v).toFixed(1) + '%';
}
function rateClass(rate) {
  if (rate === null || rate === undefined) return '';
  if (rate >= 85) return 'good';
  if (rate >= 70) return 'mid';
  if (rate >= 60) return 'low';
  return 'bad';
}
function rateCell(rate) {
  if (rate === null || rate === undefined) return '<span class="score-muted">—</span>';
  const cls = rateClass(rate);
  const width = Math.max(0, Math.min(100, Number(rate)));
  return `<div class="rate-cell"><div class="rate-bar ${cls}"><i style="width:${width}%"></i></div><span class="rate-text">${fmtRate(rate)}</span></div>`;
}
function fmtTime(ts) {
  if (!ts) return '—';
  const d = new Date(ts * 1000);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
function shortName(name, max = 12) {
  const s = String(name || '');
  return s.length > max ? s.slice(0, max) + '…' : s;
}

let toastTimer = null;
function toast(msg, type = '', ms = 2800) {
  const el = $('#toast');
  el.textContent = msg;
  el.className = 'toast' + (type ? ' ' + type : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add('hidden'), ms);
}

function sanitizeRich(html) {
  if (!html) return '';
  try {
    const doc = new DOMParser().parseFromString(`<div id="__r">${html}</div>`, 'text/html');
    const root = doc.body.firstElementChild;
    root.querySelectorAll('script,style,iframe,object,embed,link,meta,form').forEach((el) => el.remove());
    root.querySelectorAll('*').forEach((el) => {
      for (const attr of Array.from(el.attributes)) {
        const name = attr.name.toLowerCase();
        const value = (attr.value || '').trim();
        if (name.startsWith('on')) el.removeAttribute(attr.name);
        else if ((name === 'href' || name === 'src') && /^javascript:/i.test(value)) el.removeAttribute(attr.name);
      }
    });
    return root.innerHTML;
  } catch (e) {
    return esc(html);
  }
}

async function api(path, options = {}) {
  const init = { ...options };
  if (init.body && typeof init.body !== 'string') {
    init.body = JSON.stringify(init.body);
    init.headers = { 'Content-Type': 'application/json', ...(init.headers || {}) };
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch (e) {
    throw new Error('无法连接本地服务');
  }
  let body = null;
  try { body = await res.json(); } catch (e) { /* ignore */ }
  if (!body || !body.ok) {
    const err = new Error((body && body.error) || `请求失败（HTTP ${res.status}）`);
    err.auth = !!(body && body.auth);
    err.status = res.status;
    throw err;
  }
  return body.data;
}

/* ------------------------------------------------------------------ login */
function setLoginError(msg) {
  const box = $('#loginError');
  if (msg) { box.textContent = msg; box.classList.remove('hidden'); }
  else { box.classList.add('hidden'); }
}

function showLogin(message = '') {
  state.loggedIn = false;
  $('#loginOverlay').classList.remove('hidden');
  resetLoginCaptcha();
  setLoginError(message);
  setLoginBusy(false);
  $('#userChip').style.display = 'none';
  $('#refreshBtn').classList.add('hidden');
  $('#logoutBtn').classList.add('hidden');
}

function hideLogin() {
  $('#loginOverlay').classList.add('hidden');
  setLoginError('');
}

function setLoginBusy(busy, which = '') {
  const pwdBtn = $('#passwordLoginBtn');
  pwdBtn.disabled = busy;
  pwdBtn.textContent = busy && which === 'password' ? '正在登录…' : '登录';
}

let loginCaptchaId = '';

function resetLoginCaptcha(tip = '点“获取验证码”后显示') {
  loginCaptchaId = '';
  const img = $('#loginCaptchaImg');
  if (img) { img.hidden = true; img.removeAttribute('src'); }
  const placeholder = $('#loginCaptchaPlaceholder');
  if (placeholder) placeholder.style.display = '';
  const input = $('#loginCaptcha');
  if (input) { input.value = ''; input.disabled = true; }
  const tipEl = $('#loginCaptchaTip');
  if (tipEl) tipEl.textContent = tip;
}

async function loadLoginCaptcha() {
  const username = $('#loginUsername').value.trim();
  const password = $('#loginPassword').value;
  if (!username || !password) {
    setLoginError('请先填写智学网账号和密码');
    return false;
  }
  const btn = $('#loginCaptchaBtn');
  btn.disabled = true;
  try {
    const data = await api('/api/login/captcha', { method: 'POST', body: { username, password } });
    loginCaptchaId = data.captchaId || '';
    const img = $('#loginCaptchaImg');
    img.src = data.image || '';
    img.hidden = false;
    const placeholder = $('#loginCaptchaPlaceholder');
    if (placeholder) placeholder.style.display = 'none';
    const input = $('#loginCaptcha');
    input.disabled = false;
    input.value = '';
    $('#loginCaptchaTip').textContent = '看不清？点击图片换一张';
    return !!loginCaptchaId;
  } catch (e) {
    resetLoginCaptcha('获取失败，点击重试');
    setLoginError(e.message || '获取图形验证码失败');
    return false;
  } finally {
    btn.disabled = false;
  }
}

async function refreshLoginCaptcha() {
  setLoginError('');
  const ok = await loadLoginCaptcha();
  if (ok) $('#loginCaptcha').focus();
}

async function doPasswordLogin() {
  const username = $('#loginUsername').value.trim();
  const password = $('#loginPassword').value;
  if (!username || !password) {
    setLoginError('请先填写智学网账号和密码');
    return;
  }
  if (!loginCaptchaId) {
    // First click: fetch the picture captcha and ask for its characters.
    setLoginError('');
    const ok = await loadLoginCaptcha();
    if (ok) {
      setLoginError('');
      $('#loginCaptcha').focus();
      toast('请输入图片中的图形验证码', 'info');
    }
    return;
  }
  const captchaCode = $('#loginCaptcha').value.trim();
  if (!captchaCode) {
    setLoginError('请输入图形验证码');
    $('#loginCaptcha').focus();
    return;
  }
  setLoginError('');
  setLoginBusy(true, 'password');
  try {
    const data = await api('/api/login/password', {
      method: 'POST',
      body: { username, password, captchaId: loginCaptchaId, captchaCode },
    });
    resetLoginCaptcha();
    await onLoggedIn(data.user);
  } catch (e) {
    setLoginError(e.message || '登录失败');
    // Captchas are single-use: fetch a fresh one so the next attempt can proceed.
    const failedMsg = e.message || '登录失败';
    await loadLoginCaptcha();
    setLoginError(failedMsg);
  } finally {
    setLoginBusy(false);
  }
}

async function onLoggedIn(user) {
  state.loggedIn = true;
  state.user = user || {};
  state.exams = null;
  state.homeworks = null;
  state.trends = null;
  state.paperCache.clear();
  state.studyCache.clear();
  state.studyPaperCache.clear();
  state.hwDetailCache.clear();
  state.studyReport = null;
  hideLogin();
  renderHeader();
  toast(`登录成功，你好 ${state.user.name || ''}`, 'success');
  await loadData(true);
}

async function doLogout() {
  try { await api('/api/logout', { method: 'POST', body: {} }); } catch (e) { /* ignore */ }
  state.loggedIn = false;
  state.user = null;
  state.exams = null;
  state.homeworks = null;
  state.trends = null;
  state.paperCache.clear();
  state.studyCache.clear();
  state.studyPaperCache.clear();
  state.hwDetailCache.clear();
  state.studyReport = null;
  state.hwError = '';
  renderAll();
  showLogin();
}

/* ------------------------------------------------------------------ data loading */
function setRefreshing(busy) {
  $('#refreshSpin').classList.toggle('hidden', !busy);
  $('#refreshLabel').textContent = busy ? '正在同步…' : '刷新数据';
  $('#refreshBtn').disabled = busy;
}

function handleLoadError(err, what) {
  if (err && err.auth) {
    showLogin('登录状态已失效，请重新登录');
    return;
  }
  toast(`${what}数据加载失败：${(err && err.message) || '未知错误'}`, 'error', 5000);
}

async function loadData(force = false) {
  if (state.loading) return;
  state.loading = true;
  state.hwError = '';
  setRefreshing(true);
  const q = force ? '?force=1' : '';
  try {
    const [ex, hw] = await Promise.allSettled([api('/api/exams' + q), api('/api/homeworks' + q)]);
    if (ex.status === 'fulfilled') {
      state.exams = ex.value;
    } else {
      handleLoadError(ex.reason, '考试');
    }
    if (hw.status === 'fulfilled') {
      state.homeworks = hw.value;
    } else {
      state.hwError = hw.reason.message || '获取作业失败';
      handleLoadError(hw.reason, '作业');
    }
    state.trends = null;
    renderAll();
    if (state.view === 'trends') {
      await ensureTrends();
      renderTrends();
    }
    if (state.view === 'study') openStudyView();
    if (force && state.loggedIn) toast('已同步最新数据', 'success');
  } finally {
    state.loading = false;
    setRefreshing(false);
  }
}

async function ensureTrends() {
  if (state.trends) return;
  try {
    state.trends = await api('/api/trends');
  } catch (e) {
    if (e.auth) { showLogin('登录状态已失效，请重新登录'); return; }
    state.trends = { exams: [], subjects: {} };
    toast('趋势数据加载失败：' + e.message, 'error');
  }
}

/* ------------------------------------------------------------------ header & navigation */
function renderHeader() {
  const user = state.user;
  const childSelect = $('#childSelect');
  if (state.loggedIn && user) {
    $('#userChip').style.display = 'flex';
    $('#userName').textContent = user.name || '已登录';
    const parts = [user.school, user.gradeName, user.className].filter(Boolean);
    $('#userSchool').textContent = parts.join(' · ') || (user.role !== 'student' ? '非学生账号' : '');
    $('#userAvatar').textContent = (user.name || '学').slice(0, 1);
    const children = Array.isArray(user.children) ? user.children.filter((c) => c && c.id) : [];
    if (childSelect) {
      if (user.role !== 'student' && children.length > 1) {
        childSelect.innerHTML = children.map((c) => `<option value="${esc(c.id)}"${c.id === user.childId ? ' selected' : ''}>${esc(c.name || '孩子')}${c.className ? ' · ' + esc(c.className) : ''}</option>`).join('');
        childSelect.value = user.childId || (children[0] && children[0].id) || '';
        childSelect.classList.remove('hidden');
      } else {
        childSelect.classList.add('hidden');
      }
    }
    $('#refreshBtn').classList.remove('hidden');
    $('#logoutBtn').classList.remove('hidden');
  } else {
    $('#userChip').style.display = 'none';
    if (childSelect) { childSelect.classList.add('hidden'); childSelect.innerHTML = ''; }
    $('#refreshBtn').classList.add('hidden');
    $('#logoutBtn').classList.add('hidden');
  }
}

async function switchChild(childId) {
  if (!childId || !state.user || childId === state.user.childId || state.loading) {
    const sel0 = $('#childSelect');
    if (sel0 && state.user) sel0.value = state.user.childId || '';
    return;
  }
  const sel = $('#childSelect');
  if (sel) sel.disabled = true;
  try {
    const res = await api('/api/child', { method: 'POST', body: { childId } });
    state.user = (res && res.user) || Object.assign({}, state.user, { childId });
    state.exams = null;
    state.homeworks = null;
    state.trends = null;
    state.paperCache.clear();
    state.studyCache.clear();
    state.studyPaperCache.clear();
    state.hwDetailCache.clear();
    state.studyReport = null;
    state.hwError = '';
    state.aiDiag = null;
    state.aiDiagSubject = '';
    state.aiPlan = null;
    state.aiPlanDetail = null;
    state.aiPlanWeek = '';
    state.aiPlanSubject = '';
    state.community = null;
    state.communityOpen.clear();
    state.messages = null;
    state.profileExtra = null;
    state.phaseReport = null;
    state.phaseSubject = '';
    state.photoRecords = null;
    state.photoSource = '';
    state.photoSubject = '';
    state.photoYear = '';
    state.photoHistory = null;
    state.vocabulary = null;
    renderHeader();
    toast(`已切换到 ${state.user.name || '所选孩子'}`, 'success');
    await loadData(true);
    if (state.view === 'aiDiagnosis') ensureAiDiagnosis(true).then(renderAiDiagnosis);
    if (state.view === 'aiPlan') ensureAiPlan(true).then(renderAiPlan);
    if (state.view === 'community') ensureCommunity(true).then(renderCommunity);
    if (state.view === 'messages') ensureMessages(true).then(renderMessages);
    if (state.view === 'profile') ensureProfileExtra(true).then(renderProfile);
    if (state.view === 'phaseReport') ensurePhaseReport(true).then(renderPhaseReport);
    if (state.view === 'photoRecords') ensurePhotoRecords(true).then(renderPhotoRecords);
    if (state.view === 'photoHistory') ensurePhotoHistory(true).then(renderPhotoHistory);
    if (state.view === 'vocabulary') ensureVocabulary(true).then(renderVocabulary);
  } catch (e) {
    if (sel && state.user) sel.value = state.user.childId || '';
    if (e.auth) { showLogin('登录状态已失效，请重新登录'); return; }
    toast('切换孩子失败：' + e.message, 'error', 4500);
  } finally {
    if (sel) sel.disabled = false;
  }
}

const VIEW_TITLES = {
  overview: '总览', exams: '考试', homeworks: '作业', study: '学情报告', trends: '成绩趋势',
  aiDiagnosis: 'AI 诊断', aiPlan: 'AI 规划', community: '互动社区', messages: '消息中心', profile: '我的',
  phaseReport: '阶段报告', photoRecords: '拍批记录', photoHistory: '历史报告', vocabulary: '词汇巩固',
};

function setView(name) {
  if (!VIEW_TITLES[name]) return;
  state.view = name;
  $$('#nav .nav-item').forEach((b) => b.classList.toggle('active', b.dataset.view === name));
  $$('.view').forEach((v) => v.classList.toggle('active', v.id === 'view-' + name));
  $('#pageTitle').textContent = VIEW_TITLES[name];
  if (name === 'overview') renderOverview();
  if (name === 'exams') renderExams();
  if (name === 'homeworks') renderHomeworks();
  if (name === 'study') openStudyView();
  if (name === 'trends') ensureTrends().then(() => renderTrends());
  if (name === 'aiDiagnosis') ensureAiDiagnosis(false).then(renderAiDiagnosis);
  if (name === 'aiPlan') ensureAiPlan(false).then(renderAiPlan);
  if (name === 'community') ensureCommunity(false).then(renderCommunity);
  if (name === 'messages') ensureMessages(false).then(renderMessages);
  if (name === 'profile') ensureProfileExtra(false).then(renderProfile);
  if (name === 'phaseReport') ensurePhaseReport(false).then(renderPhaseReport);
  if (name === 'photoRecords') ensurePhotoRecords(false).then(renderPhotoRecords);
  if (name === 'photoHistory') ensurePhotoHistory(false).then(renderPhotoHistory);
  if (name === 'vocabulary') ensureVocabulary(false).then(renderVocabulary);
}

/* ------------------------------------------------------------------ charts */
function chartAvailable(el) {
  if (!window.echarts) {
    el.innerHTML = '<div class="info-box" style="margin-top:20px">图表组件未加载</div>';
    return false;
  }
  return true;
}

function renderChart(el, option) {
  if (!el || !chartAvailable(el)) return;
  let chart = echarts.getInstanceByDom(el);
  if (!chart) chart = echarts.init(el);
  chart.setOption(option, true);
  chart.resize();
}

function lineOption(points, unit) {
  const labels = points.map((p) => (p.date || '').slice(5, 10) || shortName(p.name, 8));
  return {
    grid: { left: 52, right: 20, top: 22, bottom: 30 },
    tooltip: {
      trigger: 'axis',
      formatter: (params) => {
        const p = points[params[0].dataIndex];
        if (!p) return '';
        const lines = [`<b>${esc(p.name)}</b>`, esc(p.date || '')];
        if (p.score !== null && p.score !== undefined) lines.push(`得分：${fmtNum(p.score)} / ${fmtNum(p.standardScore)}`);
        if (p.rate !== null && p.rate !== undefined) lines.push(`得分率：${fmtRate(p.rate)}`);
        return lines.join('<br>');
      },
    },
    xAxis: {
      type: 'category',
      data: labels,
      boundaryGap: false,
      axisLine: { lineStyle: { color: '#cfd6e6' } },
      axisTick: { show: false },
      axisLabel: { color: '#8a94a6', fontSize: 11 },
    },
    yAxis: {
      type: 'value',
      scale: true,
      splitLine: { lineStyle: { color: '#eef1f7' } },
      axisLabel: { color: '#8a94a6', fontSize: 11, formatter: unit === '%' ? '{value}%' : '{value}' },
    },
    series: [{
      type: 'line',
      data: points.map((p) => p.value),
      smooth: true,
      symbol: 'circle',
      symbolSize: 7,
      lineStyle: { width: 3, color: '#4f6ef7' },
      itemStyle: { color: '#4f6ef7', borderColor: '#fff', borderWidth: 2 },
      areaStyle: {
        color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
          { offset: 0, color: 'rgba(79,110,247,.24)' },
          { offset: 1, color: 'rgba(79,110,247,.02)' },
        ]),
      },
    }],
  };
}

function subjectBarOption(items) {
  const colors = items.map((i) => {
    if (i.value >= 85) return '#22b573';
    if (i.value >= 70) return '#5b7cfa';
    if (i.value >= 60) return '#f0a020';
    return '#ee5253';
  });
  return {
    grid: { left: 42, right: 16, top: 24, bottom: 32 },
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      formatter: (params) => {
        const it = items[params[0].dataIndex];
        if (!it) return '';
        return `<b>${esc(it.subject)}</b><br>得分：${fmtNum(it.score)} / ${fmtNum(it.standardScore)}<br>得分率：${fmtRate(it.value)}`;
      },
    },
    xAxis: {
      type: 'category',
      data: items.map((i) => i.subject),
      axisLine: { lineStyle: { color: '#cfd6e6' } },
      axisTick: { show: false },
      axisLabel: { color: '#4a5568', fontSize: 12 },
    },
    yAxis: {
      type: 'value',
      max: 100,
      splitLine: { lineStyle: { color: '#eef1f7' } },
      axisLabel: { formatter: '{value}%', color: '#8a94a6', fontSize: 11 },
    },
    series: [{
      type: 'bar',
      data: items.map((i, idx) => ({ value: i.value, itemStyle: { color: colors[idx], borderRadius: [8, 8, 0, 0] } })),
      barWidth: '44%',
      label: { show: true, position: 'top', formatter: (p) => p.value.toFixed(0) + '%', color: '#4a5568', fontSize: 11 },
    }],
  };
}

/* ------------------------------------------------------------------ overview */
function renderAll() {
  renderHeader();
  renderOverview();
  renderExams();
  renderHomeworks();
  if (state.view === 'trends') renderTrends();
}

function renderOverview() {
  const user = state.user || {};
  const exams = (state.exams && state.exams.items) || [];
  const hws = (state.homeworks && state.homeworks.items) || [];

  $('#helloTitle').textContent = state.loggedIn ? `你好，${user.name || '同学'}` : '你好';
  const subParts = [];
  if (user.school) subParts.push(user.school);
  if (user.gradeName) subParts.push(user.gradeName);
  if (user.className) subParts.push(user.className);
  if (state.loggedIn && (state.exams || state.homeworks)) {
    subParts.push(`已同步 ${exams.length} 次考试 · ${hws.length} 次作业`);
  }
  $('#helloSub').textContent = subParts.join(' · ') || '正在读取你的成绩…';
  $('#helloBadge').textContent = state.exams ? `最近同步 ${fmtTime(state.exams.updatedAt)}` : '尚未同步';

  // Stat cards
  $('#statExamCount').textContent = state.exams ? String(exams.length) : '—';
  $('#statExamFoot').textContent = exams[0] ? `最近：${shortName(exams[0].name, 16)}` : '暂无考试记录';

  const lastExam = exams[0];
  if (lastExam && lastExam.score !== null && lastExam.score !== undefined) {
    $('#statLastExam').innerHTML = `${fmtNum(lastExam.score)}<small>/ ${fmtNum(lastExam.standardScore)}</small>`;
    $('#statLastExamFoot').textContent = `${shortName(lastExam.name, 14)} · ${lastExam.date || ''}`;
  } else {
    $('#statLastExam').textContent = '—';
    $('#statLastExamFoot').textContent = lastExam ? shortName(lastExam.name, 16) : '暂无考试记录';
  }

  const lastHw = hws[0];
  if (state.hwError && !state.homeworks) {
    $('#statLastHw').textContent = '—';
    $('#statLastHwFoot').textContent = '作业数据获取失败';
  } else if (lastHw && lastHw.score !== null && lastHw.score !== undefined) {
    $('#statLastHw').innerHTML = `${fmtNum(lastHw.score)}<small>/ ${fmtNum(lastHw.standardScore)}</small>`;
    $('#statLastHwFoot').textContent = `${shortName(lastHw.name, 14)} · ${lastHw.date || ''}`;
  } else {
    $('#statLastHw').textContent = '—';
    $('#statLastHwFoot').textContent = lastHw ? shortName(lastHw.name, 16) : '暂无作业记录';
  }

  const rated = exams.filter((e) => e.rate !== null && e.rate !== undefined);
  if (rated.length) {
    const avg = rated.reduce((s, e) => s + Number(e.rate), 0) / rated.length;
    $('#statAvgRate').textContent = avg.toFixed(1) + '%';
    $('#statAvgRateFoot').textContent = `共 ${rated.length} 次考试有得分率`;
  } else {
    $('#statAvgRate').textContent = '—';
    $('#statAvgRateFoot').textContent = '暂无数据';
  }

  // Trend chart (rate or raw score)
  const ordered = exams.filter((e) => e.date).slice().sort((a, b) => (a.timestamp || 0) - (b.timestamp || 0)).slice(-12);
  const useRate = ordered.filter((e) => e.rate !== null && e.rate !== undefined).length >= Math.ceil(ordered.length / 2) && ordered.length > 0;
  const points = ordered.map((e) => ({
    name: e.name, date: e.date, score: e.score, standardScore: e.standardScore, rate: e.rate,
    value: useRate ? e.rate : e.score,
  })).filter((p) => p.value !== null && p.value !== undefined);
  const trendEl = $('#overviewTrendChart');
  if (points.length) renderChart(trendEl, lineOption(points, useRate ? '%' : '分'));
  else trendEl.innerHTML = '<div class="info-box" style="margin-top:24px">暂无考试数据，登录并同步后即可看到走势</div>';

  // Subject bars for the latest exam with subject breakdown
  const latestSubjectsExam = exams.find((e) => (e.subjects || []).length) || null;
  const subjEl = $('#overviewSubjectChart');
  $('#overviewExamName').textContent = latestSubjectsExam ? shortName(latestSubjectsExam.name, 20) : '';
  const items = latestSubjectsExam
    ? latestSubjectsExam.subjects
        .filter((s) => s.score !== null && s.score !== undefined)
        .map((s) => ({
          subject: s.subject,
          score: s.score,
          standardScore: s.standardScore,
          value: s.rate !== null && s.rate !== undefined ? s.rate : (s.standardScore ? Math.round((s.score / s.standardScore) * 1000) / 10 : 0),
        }))
    : [];
  if (items.length) renderChart(subjEl, subjectBarOption(items));
  else subjEl.innerHTML = '<div class="info-box" style="margin-top:24px">暂无各科成绩数据</div>';

  // Recent homeworks
  const hwList = $('#overviewHomeworkList');
  if (!hws.length) {
    hwList.innerHTML = `<div class="empty">${state.hwError ? '作业数据获取失败：' + esc(state.hwError) : '暂无作业记录'}</div>`;
  } else {
    hwList.innerHTML = hws.slice(0, 5).map((h) => `
      <div class="mini-item" data-hw-id="${esc(h.id)}">
        <div>
          <div class="mini-title">${esc(h.name)}</div>
          <div class="mini-sub">${esc(h.subject || '')}${h.subject && h.date ? ' · ' : ''}${esc(h.date || '')}</div>
        </div>
        <div class="mini-score">${h.score !== null && h.score !== undefined ? `${fmtNum(h.score)}<small>${h.standardScore ? ' / ' + fmtNum(h.standardScore) : ''}</small>` : '<span class="score-muted">未公布</span>'}</div>
      </div>`).join('');
  }
}

/* ------------------------------------------------------------------ exams table */
function renderExams() {
  const all = (state.exams && state.exams.items) || [];
  const q = state.examQuery.trim().toLowerCase();
  const rows = all.map((e, i) => ({ e, i })).filter(({ e }) => !q || String(e.name || '').toLowerCase().includes(q));
  const exams = rows.map((r) => r.e);
  $('#examToolbarInfo').textContent = state.exams
    ? `共 ${all.length} 次考试${q ? ` · 筛选出 ${exams.length} 条` : ''} · 最近同步 ${fmtTime(state.exams.updatedAt)}`
    : '正在加载…';
  $('#examEmpty').classList.toggle('hidden', exams.length > 0);
  $('#examEmpty').textContent = state.exams ? (q ? '没有匹配的考试' : '还没有考试记录') : '正在加载考试数据…';
  $('#examTableBody').innerHTML = rows.map(({ e, i }) => `
    <tr class="clickable" data-exam-index="${i}">
      <td>
        <div class="cell-title">${esc(e.name)}</div>
        ${e.error ? `<div class="cell-sub" style="color:#d97706">部分数据缺失：${esc(e.error)}</div>` : ''}
      </td>
      <td class="score-muted">${esc(e.date || '—')}</td>
      <td class="num"><span class="score-strong">${fmtNum(e.score)}</span></td>
      <td class="num score-muted">${fmtNum(e.standardScore)}</td>
      <td>${rateCell(e.rate)}</td>
      <td class="num score-muted">${e.subjects ? e.subjects.length : '—'}</td>
      <td><button class="link-btn">查看 →</button></td>
    </tr>`).join('');
}

function renderHomeworks() {
  const all = (state.homeworks && state.homeworks.items) || [];
  const subjSel = $('#hwSubjectFilter');
  if (subjSel) {
    const subjects = Array.from(new Set(all.map((h) => h.subject).filter(Boolean))).sort();
    const cur = state.hwSubject;
    subjSel.innerHTML = '<option value="">全部科目</option>' + subjects.map((s) => `<option value="${esc(s)}"${s === cur ? ' selected' : ''}>${esc(s)}</option>`).join('');
    subjSel.value = subjects.includes(cur) ? cur : '';
  }
  const q = state.hwQuery.trim().toLowerCase();
  const subj = state.hwSubject;
  const rows = all.map((h, i) => ({ h, i })).filter(({ h }) => {
    if (subj && h.subject !== subj) return false;
    if (q && !String(h.name || '').toLowerCase().includes(q)) return false;
    return true;
  });
  const hws = rows.map((r) => r.h);
  const info = $('#hwToolbarInfo');
  if (state.hwError && !state.homeworks) {
    info.textContent = `作业数据获取失败：${state.hwError}`;
  } else if (state.homeworks) {
    info.textContent = `共 ${all.length} 次作业${(q || subj) ? ` · 筛选出 ${hws.length} 条` : ''} · 最近同步 ${fmtTime(state.homeworks.updatedAt)}`;
  } else {
    info.textContent = '正在加载…';
  }
  const empty = $('#hwEmpty');
  empty.classList.toggle('hidden', hws.length > 0);
  empty.textContent = state.hwError && !state.homeworks
    ? `作业数据获取失败：${state.hwError}`
    : (state.homeworks ? ((q || subj) ? '没有匹配的作业' : '还没有作业记录') : '正在加载作业数据…');
  $('#hwTableBody').innerHTML = rows.map(({ h, i }) => `
    <tr class="clickable" data-hw-index="${i}">
      <td>
        <div class="cell-title">${esc(h.name)}</div>
        ${h.error ? `<div class="cell-sub" style="color:#d97706">部分数据缺失：${esc(h.error)}</div>` : ''}
      </td>
      <td>${h.subject ? `<span class="tag">${esc(h.subject)}</span>` : '<span class="score-muted">—</span>'}</td>
      <td class="score-muted">${esc(h.date || '—')}</td>
      <td class="num"><span class="score-strong">${fmtNum(h.score)}</span></td>
      <td class="num score-muted">${fmtNum(h.standardScore)}</td>
      <td>${rateCell(h.rate)}</td>
      <td>${h.typeName ? `<span class="tag gray">${esc(h.typeName)}</span>` : '<span class="score-muted">—</span>'}</td>
      <td><button class="link-btn">查看 →</button></td>
    </tr>`).join('');
}

/* ------------------------------------------------------------------ drawer */
function openDrawer(title, sub, html) {
  $('#drawerTitle').textContent = title;
  $('#drawerSub').textContent = sub || '';
  $('#drawerBody').innerHTML = html;
  $('#drawerMask').classList.remove('hidden');
  $('#drawer').classList.add('open');
  $('#drawerBody').scrollTop = 0;
}
function closeDrawer() {
  $('#drawer').classList.remove('open');
  $('#drawerMask').classList.add('hidden');
}

function openExamDrawer(exam) {
  const subjects = exam.subjects || [];
  let html = '';
  if (exam.error) html += `<div class="warn-box">部分数据获取失败：${esc(exam.error)}</div>`;
  html += `
    <div class="detail-hero">
      <div class="detail-metric"><div class="label">总分</div><div class="value">${fmtNum(exam.score)}<small> / ${fmtNum(exam.standardScore)}</small></div></div>
      <div class="detail-metric"><div class="label">得分率</div><div class="value">${fmtRate(exam.rate)}</div></div>
    </div>`;
  if (exam.classRank || exam.gradeRank) {
    html += `<div class="cell-sub">${exam.classRank ? '班级排名：第 ' + exam.classRank + ' 名　' : ''}${exam.gradeRank ? '年级排名：第 ' + exam.gradeRank + ' 名' : ''}</div>`;
  }
  html += '<div class="section-title">各科成绩</div>';
  if (!subjects.length) {
    html += '<div class="info-box">没有获取到各科明细成绩</div>';
  } else {
    html += subjects.map((s, i) => `
      <div class="subj-row">
        <div class="subj-name" title="${esc(s.subject)}">${esc(s.subject)}</div>
        <div class="subj-score"><b>${fmtNum(s.score)}</b> <small>/ ${fmtNum(s.standardScore)}</small></div>
        <div class="subj-rank">${s.classRank ? '班排 ' + s.classRank : (s.gradeRank ? '年排 ' + s.gradeRank : '')}</div>
        ${rateCell(s.rate)}
        <button class="btn small" data-paper-index="${i}" ${s.paperId ? '' : 'disabled'}>答题详情</button>
      </div>`).join('');
  }
  html += '<div class="drawer-actions"><button class="btn primary" data-open-study="1">查看学情报告 →</button></div>';
  state.drawerOwner = exam;
  openDrawer(exam.name, exam.date || '', html);
}

function openHomeworkDrawer(hw) {
  const subjects = hw.subjects || [];
  const isParentReport = hw.source === 'parent_report';
  const isComposition = !!hw.isComposition;
  let html = '';
  if (hw.error) html += `<div class="warn-box">部分数据获取失败：${esc(hw.error)}</div>`;
  if (isParentReport && hw.score == null && !subjects.length) {
    html += `
      <div class="detail-hero">
        <div class="detail-metric"><div class="label">报告类型</div><div class="value" style="font-size:20px">${isComposition ? 'AI 作文报告' : '作业报告'}</div></div>
        <div class="detail-metric"><div class="label">科目</div><div class="value" style="font-size:20px">${esc(hw.subject || '—')}</div></div>
      </div>`;
    const meta = [];
    if (hw.typeName) meta.push('类型：' + hw.typeName);
    if (hw.date) meta.push('日期：' + hw.date);
    if (meta.length) html += `<div class="cell-sub">${esc(meta.join('　'))}</div>`;
    html += '<div class="section-title">作业报告</div>';
    html += isComposition
      ? '<div class="info-box">该作文来自手机端「学情报告 → 作文报告」，点击下方按钮查看得分等级、总评、全文润色、原文点评、全文建议与润色及原卷</div>'
      : '<div class="info-box">该作业来自手机端「学情报告 → 作业报告」，点击下方按钮查看掌握度、知识点与逐题详情</div>';
    html += `<div class="drawer-actions"><button class="btn primary" data-open-study="1">查看${isComposition ? '作文报告' : '作业报告'} →</button></div>`;
    state.drawerOwner = hw;
    openDrawer(hw.name, hw.date || '', html);
    return;
  }
  html += `
    <div class="detail-hero">
      <div class="detail-metric"><div class="label">得分</div><div class="value">${fmtNum(hw.score)}<small> / ${fmtNum(hw.standardScore)}</small></div></div>
      <div class="detail-metric"><div class="label">得分率</div><div class="value">${fmtRate(hw.rate)}</div></div>
    </div>`;
  const meta = [];
  if (hw.subject) meta.push('科目：' + hw.subject);
  if (hw.typeName) meta.push('类型：' + hw.typeName);
  if (meta.length) html += `<div class="cell-sub">${esc(meta.join('　'))}</div>`;
  html += '<div class="section-title">作业详情</div>';
  if (subjects.length) {
    html += subjects.map((s, i) => `
      <div class="subj-row">
        <div class="subj-name" title="${esc(s.subject)}">${esc(s.subject)}</div>
        <div class="subj-score"><b>${fmtNum(s.score)}</b> <small>/ ${fmtNum(s.standardScore)}</small></div>
        <div class="subj-rank"></div>
        ${rateCell(s.rate)}
        <button class="btn small" data-paper-index="${i}" ${s.paperId ? '' : 'disabled'}>答题详情</button>
      </div>`).join('');
  } else {
    html += '<div class="info-box">该作业没有更细的科目明细</div>';
  }
  html += `<div class="drawer-actions"><button class="btn primary" data-open-study="1">查看${isParentReport ? '作业报告' : '学情报告'} →</button></div>`;
  state.drawerOwner = hw;
  openDrawer(hw.name, hw.date || '', html);
}

/* ------------------------------------------------------------------ paper modal */
function openModal(title, html) {
  $('#modalTitle').textContent = title;
  $('#modalBody').innerHTML = html;
  $('#modalMask').classList.remove('hidden');
  $('#modalBody').scrollTop = 0;
}
function showLoadingModal(title, text) {
  openModal(title, `<div class="info-box"><div class="spinner"></div>${esc(text || '正在加载…')}</div>`);
}
function closeModal() {
  $('#modalMask').classList.add('hidden');
  $('#modalBody').innerHTML = '';
}

async function openPaperModal(exam, subject) {
  const title = `${exam.name} · ${subject.subject}`;
  showLoadingModal(title, '正在加载答题详情…');
  const key = `${exam.id}:${subject.paperId}`;
  try {
    let detail = state.paperCache.get(key);
    if (!detail) {
      detail = await api(`/api/paper?examId=${encodeURIComponent(exam.id)}&paperId=${encodeURIComponent(subject.paperId)}`);
      state.paperCache.set(key, detail);
    }
    $('#modalBody').innerHTML = renderPaperHtml(detail, subject);
  } catch (e) {
    if (e.auth) { closeModal(); showLogin('登录状态已失效，请重新登录'); return; }
    $('#modalBody').innerHTML = `<div class="warn-box">加载失败：${esc(e.message)}</div>`;
  }
}

function renderPaperHtml(detail, subject) {
  const score = detail.score !== null && detail.score !== undefined ? detail.score : subject.score;
  const full = detail.standardScore !== null && detail.standardScore !== undefined ? detail.standardScore : subject.standardScore;
  const rate = (score !== null && score !== undefined && full) ? Math.round((score / full) * 1000) / 10 : subject.rate;
  let html = '';
  (detail.warnings || []).forEach((w) => { html += `<div class="warn-box">${esc(w)}</div>`; });
  html += `
    <div class="detail-hero">
      <div class="detail-metric"><div class="label">得分</div><div class="value">${fmtNum(score)}<small> / ${fmtNum(full)}</small></div></div>
      <div class="detail-metric"><div class="label">得分率</div><div class="value">${fmtRate(rate)}</div></div>
    </div>`;
  const topics = detail.topics || [];
  if (topics.length) {
    html += `<div class="section-title">逐题得分（${topics.length} 题）</div>` + renderTopics(topics);
  }
  const errorbook = detail.errorbook || [];
  if (errorbook.length) html += renderErrorBook(errorbook);
  const images = detail.sheetImages || [];
  if (images.length) html += renderGallery(images);
  if (!topics.length && !errorbook.length && !images.length) {
    html += '<div class="info-box">该科目暂未公开逐题得分、错题解析或答题卡</div>';
  }
  return html;
}

function renderTopics(topics) {
  const rows = topics.map((t) => {
    const rate = (t.score !== null && t.score !== undefined && t.standardScore) ? Math.round((t.score / t.standardScore) * 1000) / 10 : null;
    const lost = (t.score !== null && t.score !== undefined && t.standardScore !== null && t.standardScore !== undefined && t.score < t.standardScore);
    let row = `<tr>
      <td>${esc(t.title || '—')}</td>
      <td class="num ${lost ? 'lost' : 'ok-score'}">${fmtNum(t.score)}</td>
      <td class="num">${fmtNum(t.standardScore)}</td>
      <td>${rate === null ? '<span class="score-muted">—</span>' : rateCell(rate)}</td>
    </tr>`;
    (t.subtopics || []).forEach((st, i) => {
      if ((st.score === null || st.score === undefined) && (st.standardScore === null || st.standardScore === undefined)) return;
      row += `<tr class="topic-sub"><td>　└ 第 ${i + 1} 问</td><td class="num">${fmtNum(st.score)}</td><td class="num">${fmtNum(st.standardScore)}</td><td></td></tr>`;
    });
    return row;
  }).join('');
  return `<table class="topic-table"><thead><tr><th>题号</th><th class="num">得分</th><th class="num">满分</th><th>得分率</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function renderErrorBook(items) {
  return `<div class="section-title">错题解析（${items.length}）</div>` + items.map((it) => {
    const hasImages = Array.isArray(it.imageAnswer) && it.imageAnswer.length;
    return `
    <div class="eb-card">
      <div class="eb-head"><span>${esc(it.title || '错题')}</span><span class="${it.beCorrect ? 'ok-score' : 'lost'}">${fmtNum(it.score)} / ${fmtNum(it.standardScore)}</span></div>
      ${it.contentHtml ? `<div class="eb-label">题目</div><div class="rich">${sanitizeRich(it.contentHtml)}</div>` : ''}
      ${it.answerHtml ? `<div class="eb-label">我的答案</div><div class="rich">${sanitizeRich(it.answerHtml)}</div>` : ''}
      ${hasImages ? `<div class="eb-label">我的答案图片</div><div class="gallery">${it.imageAnswer.map((u) => `<img src="${esc(u)}" data-zoom="${esc(u)}" alt="答案">`).join('')}</div>` : ''}
      ${it.standardAnswer ? `<div class="eb-label">正确答案</div><div class="rich">${esc(it.standardAnswer)}</div>` : ''}
      ${it.analysisHtml ? `<div class="eb-label">解析</div><div class="rich">${sanitizeRich(it.analysisHtml)}</div>` : ''}
    </div>`;
  }).join('');
}

function renderGallery(urls) {
  return `<div class="section-title">答题卡（${urls.length} 页，点击查看大图）</div>
    <div class="gallery">${urls.map((u) => `<img src="${esc(u)}" loading="lazy" data-zoom="${esc(u)}" alt="答题卡">`).join('')}</div>`;
}

function openLightbox(src) {
  const box = document.createElement('div');
  box.className = 'lightbox';
  const img = document.createElement('img');
  img.src = src;
  box.appendChild(img);
  box.addEventListener('click', () => box.remove());
  document.body.appendChild(box);
}

/* ------------------------------------------------------------------ trends */
function renderTrends() {
  const trends = state.trends;
  const subjectSel = $('#trendSubject');
  const subjects = trends ? Object.keys(trends.subjects || {}) : [];
  const options = ['总分', ...subjects];
  if (!options.includes(state.trendSubject)) state.trendSubject = '总分';
  subjectSel.innerHTML = options.map((o) => `<option value="${esc(o)}" ${o === state.trendSubject ? 'selected' : ''}>${esc(o)}</option>`).join('');
  $('#trendMetric').value = state.trendMetric;

  const chartEl = $('#trendChart');
  const statsEl = $('#trendStats');
  if (!trends) { chartEl.innerHTML = '<div class="info-box"><div class="spinner"></div>正在加载趋势数据…</div>'; statsEl.innerHTML = ''; return; }

  let points = [];
  if (state.trendSubject === '总分') {
    points = (trends.exams || []).map((e) => ({ name: e.name, date: e.date, score: e.score, standardScore: e.standardScore, rate: e.rate }));
  } else {
    points = (trends.subjects[state.trendSubject] || []).map((e) => ({ name: e.name, date: e.date, score: e.score, standardScore: e.standardScore, rate: e.rate }));
  }
  let metric = state.trendMetric;
  const pick = (m) => points
    .map((p) => ({ ...p, value: m === 'rate' ? p.rate : p.score }))
    .filter((p) => p.value !== null && p.value !== undefined);
  let valid = pick(metric);
  if (!valid.length && metric === 'rate') {
    // Some subject entries only carry a raw score (no full score published); fall back to it.
    metric = 'score';
    valid = pick(metric);
  }

  const metricLabel = metric === 'rate' ? '得分率' : '原始分数';
  $('#trendTitle').textContent = `${state.trendSubject} · ${metricLabel}走势`;
  $('#trendNote').textContent = valid.length ? `共 ${valid.length} 次记录` : '';

  if (!valid.length) {
    chartEl.innerHTML = '<div class="info-box" style="margin-top:40px">暂无可绘制的数据</div>';
    statsEl.innerHTML = '';
    return;
  }
  renderChart(chartEl, lineOption(valid, metric === 'rate' ? '%' : '分'));

  const values = valid.map((p) => Number(p.value));
  const max = Math.max(...values);
  const min = Math.min(...values);
  const avg = values.reduce((s, v) => s + v, 0) / values.length;
  const fmtV = (v) => (metric === 'rate' ? v.toFixed(1) + '%' : fmtNum(v));
  statsEl.innerHTML = `
    <div class="stat-card"><div class="stat-label">最高</div><div class="stat-value">${fmtV(max)}</div><div class="stat-foot">${esc(valid[values.indexOf(max)].name)}</div></div>
    <div class="stat-card"><div class="stat-label">最低</div><div class="stat-value">${fmtV(min)}</div><div class="stat-foot">${esc(valid[values.indexOf(min)].name)}</div></div>
    <div class="stat-card"><div class="stat-label">平均</div><div class="stat-value">${fmtV(avg)}</div><div class="stat-foot">共 ${values.length} 次记录</div></div>
    <div class="stat-card"><div class="stat-label">最近一次</div><div class="stat-value">${fmtV(values[values.length - 1])}</div><div class="stat-foot">${esc(valid[valid.length - 1].name)}</div></div>`;
}

/* ------------------------------------------------------------------ study report */
function studyOptions() {
  const exams = ((state.exams && state.exams.items) || []).map((e) => ({ value: 'exam:' + e.id, label: e.name, kind: 'exam', item: e }));
  const hws = ((state.homeworks && state.homeworks.items) || []).map((h) => ({ value: 'homework:' + h.id, label: h.name, kind: 'homework', item: h }));
  return [...exams, ...hws];
}

function currentStudyValue() {
  return `${state.studyReportType === 'homework' ? 'homework' : 'exam'}:${state.studyExamId || ''}`;
}

function openStudyView() {
  const opts = studyOptions();
  const sel = $('#studySelect');
  if (!opts.length) {
    state.studyReport = null;
    sel.innerHTML = '<option value="">暂无考试或作业</option>';
    $('#studyHint').textContent = '';
    $('#studyContent').innerHTML = `<div class="card"><div class="empty">${state.exams ? '还没有可查看的学情报告' : '正在加载成绩数据…'}</div></div>`;
    return;
  }
  const wanted = currentStudyValue();
  if (!opts.some((o) => o.value === wanted)) {
    const first = opts.find((o) => o.kind === 'exam') || opts[0];
    state.studyExamId = first.item.id;
    state.studyReportType = first.kind;
  }
  sel.innerHTML = opts.map((o) => `<option value="${esc(o.value)}" ${o.value === currentStudyValue() ? 'selected' : ''}>${o.kind === 'homework' ? '【作业】' : '【考试】'}${esc(o.label)}</option>`).join('');
  ensureStudyReport(false);
}

async function ensureStudyReport(force) {
  const examId = state.studyExamId;
  const reportType = state.studyReportType;
  if (!examId) return;
  const key = `${reportType}:${examId}`;
  const cached = state.studyCache.get(key);
  if (!force && cached) {
    state.studyReport = cached;
    renderStudy();
    return;
  }
  state.studyReport = null;
  $('#studyHint').textContent = '';
  $('#studyContent').innerHTML = '<div class="card"><div class="info-box"><div class="spinner"></div>正在生成学情报告…</div></div>';
  try {
    const report = await api(`/api/study-report?examId=${encodeURIComponent(examId)}&reportType=${encodeURIComponent(reportType)}${force ? '&force=1' : ''}`);
    state.studyCache.set(key, report);
    if (state.studyExamId === examId && state.studyReportType === reportType) {
      state.studyReport = report;
      renderStudy();
    }
  } catch (e) {
    if (e.auth) { showLogin('登录状态已失效，请重新登录'); return; }
    $('#studyContent').innerHTML = `<div class="card"><div class="warn-box">学情报告加载失败：${esc(e.message)}</div></div>`;
  }
}

function renderStudy() {
  const report = state.studyReport;
  const box = $('#studyContent');
  if (!report) return;
  if (report.reportType === 'homework' && Array.isArray(report.groups)) {
    renderHomeworkStudy(report);
    return;
  }
  $('#studyHint').textContent = report.examType ? `考试类型：${report.examType}` : '';
  const total = report.total || {};
  const subjects = report.subjects || [];
  const warnings = report.warnings || [];
  let html = '';

  html += `
    <div class="study-hero">
      <div>
        <div class="study-hero-kicker">${esc(report.title || '学情报告')}</div>
        <div class="study-hero-title">${esc(report.examName || '')}</div>
        <div class="study-hero-sub">${report.reportType === 'homework' ? '作业学情报告' : '考试学情报告'}</div>
      </div>
      <div class="study-hero-score">
        <div class="study-total">${fmtNum(total.score)}<small> / ${fmtNum(total.standardScore)}</small></div>
        <div class="study-rate">得分率 ${fmtRate(total.rate)}</div>
      </div>
    </div>`;

  warnings.forEach((w) => { html += `<div class="warn-box">${esc(w)}</div>`; });

  html += `<div class="study-subject-grid">` + subjects.map((sub, i) => `
    <div class="study-subject-card">
      <div class="study-subject-top">
        <span class="study-subject-name">${esc(sub.subject)}</span>
      </div>
      <div class="study-subject-score">${fmtNum(sub.score)}<small> / ${fmtNum(sub.standardScore)}</small></div>
      ${rateCell(sub.rate)}
      <div class="cell-sub study-subject-meta">${sub.topicCount ? `${sub.topicCount} 题` : ''}${sub.topicCount && sub.lostCount ? ' · ' : ''}${sub.lostCount ? `失分 ${sub.lostCount} 题` : ''}</div>
      <button class="btn small study-subject-btn" data-study-paper="${i}" ${sub.paperId ? '' : 'disabled'}>${sub.paperId ? '学科报告 →' : '暂无单科报告'}</button>
    </div>`).join('') + `</div>`;

  const hasGap = subjects.some((s) => s.avgScore !== null && s.avgScore !== undefined);
  html += `<div class="card">
    <div class="card-head"><h3>各科成绩与班级对比</h3><span class="card-note">点击「学科报告」查看知识点、逐题答案与得分率走势</span></div>
    <table class="table study-table">
      <thead><tr><th>科目</th><th class="num">得分</th><th class="num">满分</th><th>得分率</th><th class="num">班级平均</th><th class="num">班级最高</th><th class="num">与平均差</th><th></th></tr></thead>
      <tbody>` + subjects.map((sub, i) => `
        <tr>
          <td><b>${esc(sub.subject)}</b></td>
          <td class="num"><span class="score-strong">${fmtNum(sub.score)}</span></td>
          <td class="num score-muted">${fmtNum(sub.standardScore)}</td>
          <td>${rateCell(sub.rate)}</td>
          <td class="num">${hasGap ? fmtNum(sub.avgScore) : '<span class="score-muted">—</span>'}</td>
          <td class="num">${hasGap ? fmtNum(sub.highScore) : '<span class="score-muted">—</span>'}</td>
          <td class="num">${gapCell(sub.differAvgScore)}</td>
          <td><button class="link-btn" data-study-paper="${i}" ${sub.paperId ? '' : 'disabled'}>学科报告 →</button></td>
        </tr>`).join('') + `</tbody>
    </table>
  </div>`;

  box.innerHTML = html;
}

function gapCell(value) {
  if (value === null || value === undefined) return '<span class="score-muted">—</span>';
  const n = Number(value);
  const cls = n > 0 ? 'ok-score' : (n < 0 ? 'lost' : 'score-muted');
  const text = (n > 0 ? '+' : '') + fmtNum(n);
  return `<span class="${cls}">${text}</span>`;
}

function fmtDuration(sec) {
  if (sec === null || sec === undefined || Number.isNaN(Number(sec))) return '—';
  const total = Math.max(0, Math.round(Number(sec)));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return m > 0 ? `${m}′${String(s).padStart(2, '0')}″` : `${s}″`;
}

function compNoteClass(label) {
  const l = String(label || '');
  if (['离题', '病句', '未满足要求', '负向标题', '负向段评', '负向选材'].some((k) => l.includes(k))) return 'warn';
  if (['佳句', '好词', '满足要求', '正向标题', '正向段评', '正向选材'].some((k) => l.includes(k))) return 'good';
  return 'gray';
}

function renderCompSuggestions(sections) {
  if (!sections || !sections.length) return '<div class="info-box">暂无全文建议</div>';
  return sections.map((sec) => {
    const pairs = sec.pairs || [];
    const lines = [];
    if (sec.subTitle) {
      lines.push(`<div class="comp-sugg-line"><b class="comp-sugg-subtitle">${esc(sec.subTitle)}：</b>${esc(sec.comment || '')}</div>`);
    } else if (sec.comment) {
      lines.push(`<div class="comp-sugg-line"><span class="comp-lbl">点评：</span>${esc(sec.comment)}</div>`);
    }
    if (pairs.length) {
      pairs.forEach((p) => {
        if (p.suggestion) lines.push(`<div class="comp-sugg-line"><span class="comp-lbl">建议：</span>${esc(p.suggestion)}</div>`);
        if (p.instance) lines.push(`<div class="comp-sugg-line"><span class="comp-lbl">示例：</span>${esc(p.instance)}</div>`);
      });
    } else {
      if (sec.suggestion) lines.push(`<div class="comp-sugg-line"><span class="comp-lbl">建议：</span>${esc(sec.suggestion)}</div>`);
      if (sec.examples && sec.examples.length) lines.push(`<div class="comp-sugg-line"><span class="comp-lbl">示例：</span>${sec.examples.map(esc).join('　')}</div>`);
    }
    return `
      <div class="comp-sugg-card">
        <div class="comp-sugg-left"><span class="tag ${sec.key === 'center' ? 'good' : 'gray'}">${esc(sec.title || '')}</span></div>
        <div class="comp-sugg-right">${lines.join('') || '<span class="score-muted">—</span>'}</div>
      </div>`;
  }).join('');
}

function renderCompPolish(paragraphs) {
  const items = (paragraphs || []).filter((p) => (p.original || p.polished));
  if (!items.length) return '<div class="info-box">暂无全文润色内容</div>';
  return items.map((p, i) => {
    const changes = p.changes || [];
    const changeText = changes.length
      ? `<div class="comp-changes">${changes.map((c) => `<span class="comp-change">${esc(c.from || '∅')} → ${esc(c.to || '∅')}</span>`).join('')}</div>`
      : '';
    if (p.changed) {
      return `
        <div class="comp-polish-card">
          <div class="comp-polish-head">第 ${i + 1} 段 <span class="tag good">润色后</span></div>
          <div class="comp-polish-cols">
            <div><div class="comp-lbl">原文</div><div class="comp-text">${esc(p.original)}</div></div>
            <div><div class="comp-lbl">润色后</div><div class="comp-text polished">${esc(p.polished)}</div></div>
          </div>
          ${changeText}
        </div>`;
    }
    return `
      <div class="comp-polish-card">
        <div class="comp-polish-head">第 ${i + 1} 段 ${changes.length ? '<span class="tag gray">字词修改</span>' : ''}</div>
        <div class="comp-text">${esc(p.original)}</div>
        ${changeText}
      </div>`;
  }).join('');
}

function renderCompAnnotations(comp) {
  const annotations = comp.annotations || [];
  let html = '';
  if (!annotations.length) {
    html += '<div class="info-box">暂无原文点评</div>';
  } else {
    html += annotations.map((a) => {
      const notes = (a.notes || []).map((n) => `
        <div class="comp-note">
          ${a.special ? '' : `<div class="comp-note-head"><span class="tag ${compNoteClass(n.label)}">${esc(n.label || '点评')}</span></div>`}
          <div class="comp-note-text">${esc(n.comment || n.fullComment || '')}</div>
          ${n.suggestion ? `<div class="comp-note-sugg"><span class="comp-lbl">建议：</span>${esc(n.suggestion)}</div>` : ''}
        </div>`).join('');
      if (a.special) {
        return `<div class="comp-anno-card is-special"><div class="comp-anno-label">${esc(a.label || '点评')}</div>${notes}</div>`;
      }
      return `<div class="comp-anno-card"><blockquote class="comp-anno-quote">${esc(a.fragment || '')}</blockquote>${notes}</div>`;
    }).join('');
  }
  const corrections = comp.corrections || [];
  if (corrections.length) {
    html += `
      <div class="card comp-section">
        <div class="card-head"><h3>字词修改</h3><span class="card-note">共 ${corrections.length} 处</span></div>
        <div class="comp-changes">${corrections.map((c) => `<span class="comp-change">${esc(c.from || '∅')} → ${esc(c.to || '∅')}</span>`).join('')}</div>
      </div>`;
  }
  return html;
}

/* AI 作文报告（手机端 作文 - 报告详情，家长端 htmHwReport findStuReport） */
function renderCompositionStudy(report, comp) {
  const box = $('#studyContent');
  $('#studyHint').textContent = [report.subject || '语文', 'AI 作文报告'].filter(Boolean).join(' · ');
  const hasScore = comp.showScore !== false && comp.score !== null && comp.score !== undefined;
  let html = `
    <div class="study-hero comp-hero">
      <div>
        <div class="study-hero-kicker">作文 · 报告详情</div>
        <div class="study-hero-title">${esc(comp.title || report.title || '')}</div>
        <div class="study-hero-sub">${esc([comp.studentName, comp.className, report.date].filter(Boolean).join(' · '))}</div>
      </div>
      <div class="study-hero-score comp-score-wrap">
        ${comp.level ? `<div class="comp-level">${esc(comp.level)}</div>` : ''}
        ${hasScore
          ? `<div class="study-total">${fmtNum(comp.score)}<small> / ${fmtNum(comp.standardScore)}分</small></div>
             <div class="study-rate">得分率 ${fmtRate(comp.rate)}</div>`
          : `<div class="study-total">${esc(comp.level || '—')}</div>`}
      </div>
    </div>
    <div class="comp-tabs">
      <button class="comp-tab active" data-comp-scroll="compSummary">总评</button>
      <button class="comp-tab" data-comp-scroll="compPolish">全文润色</button>
      <button class="comp-tab" data-comp-scroll="compOrigin">原文点评</button>
    </div>`;

  html += `
    <div class="card comp-section" id="compSummary">
      <div class="card-head"><h3>总评</h3>${comp.level ? `<span class="card-note">${esc(comp.level)} · ${fmtNum(comp.score)}/${fmtNum(comp.standardScore)}分</span>` : ''}</div>
      ${comp.totalComment ? `<div class="comp-total-comment">${esc(comp.totalComment)}</div>` : '<div class="info-box">暂无总评</div>'}
      ${(comp.dimensions || []).length ? `<div class="comp-dim-list">${comp.dimensions.map((d) => `
        <details class="comp-dim">
          <summary><span>${esc(d.name)}</span><b>${fmtNum(d.score)} 分</b></summary>
          <div class="comp-dim-text">${esc(d.comment || '')}</div>
        </details>`).join('')}</div>` : ''}
      ${comp.totalSuggestion ? `<div class="study-tips comp-teacher-tips"><b>寄语：</b>${esc(comp.totalSuggestion)}</div>` : ''}
    </div>`;

  html += `
    <div class="card comp-section" id="compPolish">
      <div class="card-head">
        <h3>全文建议与润色</h3>
        <div class="comp-toggle">
          <button class="comp-toggle-btn ${state.compPolishTab !== 'polish' ? 'active' : ''}" data-comp-polish="suggestion">建议</button>
          <button class="comp-toggle-btn ${state.compPolishTab === 'polish' ? 'active' : ''}" data-comp-polish="polish">润色</button>
        </div>
      </div>
      ${state.compPolishTab === 'polish' ? renderCompPolish(comp.polishParagraphs) : renderCompSuggestions(comp.suggestionSections)}
    </div>`;

  html += `
    <div class="card comp-section" id="compOrigin">
      <div class="card-head"><h3>原文点评</h3><span class="card-note">共 ${(comp.annotations || []).length} 处点评</span></div>
      ${renderCompAnnotations(comp)}
    </div>`;

  const images = comp.originalImages || [];
  html += `
    <div class="comp-footer">
      <button class="btn primary comp-origin-btn" data-comp-origin="1" ${images.length ? '' : 'disabled'}>查看原卷${images.length ? `（${images.length} 页）` : ''}</button>
    </div>`;
  box.innerHTML = html;
}

/* 作业学情报告：数据来自手机端 hwreport/student/studentReport */
function renderHomeworkStudy(report) {
  const box = $('#studyContent');
  if (report.compositionReport) {
    renderCompositionStudy(report, report.compositionReport);
    return;
  }
  const total = report.total || {};
  const stats = report.stats || {};
  const groups = report.groups || [];
  $('#studyHint').textContent = [report.subject, report.typeName].filter(Boolean).join(' · ');
  const hasScore = total.score !== null && total.score !== undefined;
  const masteryRate = report.masteryRate !== null && report.masteryRate !== undefined ? report.masteryRate : total.rate;

  let html = `
    <div class="study-hero">
      <div>
        <div class="study-hero-kicker">${esc(report.title || '作业报告')}</div>
        <div class="study-hero-title">${esc(report.hwTitle || report.examName || '')}</div>
        <div class="study-hero-sub">作业报告${report.studentName ? ' · ' + esc(report.studentName) : ''}${report.date ? ' · ' + esc(report.date) : ''}</div>
      </div>
      <div class="study-hero-score">
        ${hasScore
          ? `<div class="study-total">${fmtNum(total.score)}<small> / ${fmtNum(total.standardScore)}</small></div>
             <div class="study-rate">得分率 ${fmtRate(total.rate)}</div>`
          : `<div class="study-total">${fmtRate(masteryRate)}</div>
             <div class="study-rate">掌握度</div>`}
      </div>
    </div>`;

  const cards = [];
  if (hasScore && masteryRate !== null && masteryRate !== undefined) cards.push(['掌握度', fmtRate(masteryRate)]);
  if (stats.avgScore !== null && stats.avgScore !== undefined) cards.push(['班级平均分', fmtNum(stats.avgScore)]);
  if (stats.maxScore !== null && stats.maxScore !== undefined) cards.push(['班级最高分', fmtNum(stats.maxScore)]);
  if (stats.submittedTime) cards.push(['提交时间', stats.submittedTime]);
  if (stats.avgMasterRate !== null && stats.avgMasterRate !== undefined) cards.push(['班级平均掌握度', fmtRate(stats.avgMasterRate)]);
  if (stats.maxMasterRate !== null && stats.maxMasterRate !== undefined) cards.push(['班级最高掌握度', fmtRate(stats.maxMasterRate)]);
  if (stats.costTime !== null && stats.costTime !== undefined) cards.push(['我的用时', fmtDuration(stats.costTime)]);
  if (stats.avgTime !== null && stats.avgTime !== undefined) cards.push(['班级平均用时', fmtDuration(stats.avgTime)]);
  if (stats.timeLimitMinutes) cards.push(['限时', stats.timeLimitMinutes + ' 分钟']);
  if (stats.correctUserName && stats.correctUserName !== '--') cards.push(['批改人', stats.correctUserName]);
  if (cards.length) {
    html += '<div class="stat-grid hw-stat-grid">' + cards.map(([k, v]) => `
      <div class="stat-card"><div class="stat-label">${esc(k)}</div><div class="stat-value hw-stat-value">${esc(v)}</div></div>`).join('') + '</div>';
  }
  if (report.description) html += `<div class="study-tips">${esc(report.description)}</div>`;

  const knowledgePoints = report.knowledgePoints || [];
  if (knowledgePoints.length) {
    html += `
      <div class="card">
        <div class="card-head"><h3>知识点掌握度</h3><span class="card-note">共 ${knowledgePoints.length} 个知识点</span></div>
        ${knowledgePoints.map((kp) => `
          <div class="subj-row">
            <div class="subj-name" style="width:auto;flex:0 0 44%" title="${esc(kp.name)}">${esc(kp.name)}</div>
            ${rateCell(kp.rate)}
          </div>`).join('')}
      </div>`;
  }

  const counts = report.questionCount
    ? `共 ${report.questionCount} 题：正确 ${report.correctCount} · 半对 ${report.halfCount} · 错误 ${report.wrongCount} · 未批 ${report.ungradedCount}`
    : '';
  html += `
    <div class="card">
      <div class="card-head"><h3>答题情况</h3><span class="card-note">${esc(counts)}</span></div>
      <div class="study-legend hw-legend">
        <span class="dot right"></span>正确
        <span class="dot half-right"></span>半对
        <span class="dot wrong"></span>错误
        <span class="dot not-view"></span>未批
      </div>`;
  if (!report.isPubAnswerResult) html += '<div class="info-box">老师尚未发布该作业的答案与逐题批改结果</div>';
  if (report.correctVideoTitles && report.correctVideoTitles.length) {
    html += `<div class="study-tips">第 ${esc(report.correctVideoTitles.join('、'))} 题老师给你发送了微课视频，可以认真看看哦～</div>`;
  }
  if (groups.length) {
    html += groups.map((g) => `
      <div class="hw-group">
        <div class="hw-group-title">${esc(g.categoryName || '题目')}</div>
        <div class="hw-q-grid">
          ${(g.questions || []).map((q) => `
            <div class="hw-q-chip r-${Number(q.resultType) || 0}" title="第${esc(q.title)}题 · ${esc(q.resultName || '')}">
              <span class="hw-q-no">${esc(q.title)}</span>
              ${q.good ? '<span class="hw-q-badge">优</span>' : ''}
              ${q.hasComment ? '<span class="hw-q-badge cmt">评</span>' : ''}
            </div>`).join('')}
        </div>
      </div>`).join('');
  } else {
    html += '<div class="info-box">该作业暂无逐题答题情况</div>';
  }
  html += `
      <div class="drawer-actions"><button class="btn primary" data-hw-detail="1">查看逐题详情 →</button></div>
    </div>`;
  box.innerHTML = html;
}

function hwResultClass(resultType) {
  return ({ 1: 'warn', 2: 'good', 3: 'half', 4: 'gray', 5: 'gray' })[Number(resultType)] || 'gray';
}

function renderHomeworkDetailHtml(detail) {
  const topics = detail.topics || [];
  let html = '';
  (detail.warnings || []).forEach((w) => { html += `<div class="warn-box">${esc(w)}</div>`; });
  if (detail.description) html += `<div class="study-tips">${esc(detail.description)}</div>`;
  if (!topics.length) return html + '<div class="info-box">该作业暂未提供逐题详情</div>';
  html += `<div class="section-title">逐题详情（${topics.length} 题）</div>`;
  html += `<table class="table study-table topic-study-table"><thead><tr><th>题号</th><th>我的答案</th><th>批改结果</th><th class="num">得分</th><th>评语</th></tr></thead><tbody>`;
  topics.forEach((t) => {
    const imgs = (t.answerImages || []).map((u) => `<img class="ans-img" src="${esc(u)}" loading="lazy" data-zoom="${esc(u)}" alt="作答图片">`).join('');
    const text = t.studentAnswer ? `<span class="ans-text">${esc(t.studentAnswer)}</span>` : '';
    const answer = (text || imgs) ? `${text}${imgs}` : '<span class="score-muted">未作答</span>';
    const comments = (t.comments || []).map((c) => (c.type === 'text'
      ? `<div class="rich">${esc(c.text)}</div>`
      : `<a class="link-btn" href="${esc(c.text)}" target="_blank" rel="noopener">语音评语</a>`)).join('');
    html += `
      <tr class="topic-study-row">
        <td><b>${esc(t.title || '—')}</b>${t.group ? `<div class="cell-sub">${esc(t.group)}</div>` : ''}</td>
        <td>${answer}</td>
        <td><span class="tag ${hwResultClass(t.resultType)}">${esc(t.resultName || '—')}</span></td>
        <td class="num">${fmtNum(t.score)}</td>
        <td>${comments || '<span class="score-muted">—</span>'}</td>
      </tr>`;
    const extra = [t.answerHtml, t.analysisHtml].map((x) => (x || '').trim()).filter(Boolean).join('');
    if (extra) html += `<tr class="topic-analysis-row"><td colspan="5"><div class="rich">${sanitizeRich(extra)}</div></td></tr>`;
  });
  html += `</tbody></table>`;
  return html;
}

async function openHomeworkDetailModal() {
  const report = state.studyReport;
  if (!report || !report.examId) return;
  const title = `${report.hwTitle || report.title || '作业'} · 逐题详情`;
  showLoadingModal(title, '正在加载逐题详情…');
  try {
    let detail = state.hwDetailCache.get(report.examId);
    if (!detail) {
      detail = await api(`/api/homework-detail?examId=${encodeURIComponent(report.examId)}`);
      state.hwDetailCache.set(report.examId, detail);
    }
    $('#modalBody').innerHTML = renderHomeworkDetailHtml(detail);
  } catch (e) {
    if (e.auth) { closeModal(); showLogin('登录状态已失效，请重新登录'); return; }
    $('#modalBody').innerHTML = `<div class="warn-box">加载失败：${esc(e.message)}</div>`;
  }
}

function answerValueHtml(value) {
  const v = String(value ?? '').trim();
  if (!v) return '<span class="score-muted">—</span>';
  if (/^https?:\/\//i.test(v)) return `<img class="ans-img" src="${esc(v)}" loading="lazy" data-zoom="${esc(v)}" alt="答案图片">`;
  if (v.length > 120) return `<span class="score-muted">（图片答案）</span>`;
  return `<span class="ans-text">${esc(v)}</span>`;
}

async function openStudyPaperModal(subject) {
  const examId = state.studyExamId;
  if (!examId || !subject.paperId) return;
  const title = `${subject.subject} · 学科报告`;
  showLoadingModal(title, '正在加载学科报告…');
  const key = `${examId}:${subject.paperId}`;
  try {
    let detail = state.studyPaperCache.get(key);
    if (!detail) {
      detail = await api(`/api/study-paper?examId=${encodeURIComponent(examId)}&paperId=${encodeURIComponent(subject.paperId)}`);
      state.studyPaperCache.set(key, detail);
    }
    $('#modalBody').innerHTML = renderStudyPaperHtml(detail, subject);
  } catch (e) {
    if (e.auth) { closeModal(); showLogin('登录状态已失效，请重新登录'); return; }
    $('#modalBody').innerHTML = `<div class="warn-box">加载失败：${esc(e.message)}</div>`;
  }
}

function renderStudyPaperHtml(detail, subject) {
  const score = detail.score !== null && detail.score !== undefined ? detail.score : subject.score;
  const full = detail.standardScore !== null && detail.standardScore !== undefined ? detail.standardScore : subject.standardScore;
  const rate = (score !== null && score !== undefined && full) ? Math.round((score / full) * 1000) / 10 : subject.rate;
  let html = '';
  (detail.warnings || []).forEach((w) => { html += `<div class="warn-box">${esc(w)}</div>`; });
  html += `
    <div class="detail-hero">
      <div class="detail-metric"><div class="label">得分</div><div class="value">${fmtNum(score)}<small> / ${fmtNum(full)}</small></div></div>
      <div class="detail-metric"><div class="label">得分率</div><div class="value">${fmtRate(rate)}</div></div>
      <div class="detail-metric"><div class="label">班级平均</div><div class="value">${fmtNum(subject.avgScore)}</div></div>
      <div class="detail-metric"><div class="label">班级最高</div><div class="value">${fmtNum(subject.highScore)}</div></div>
    </div>`;

  const points = detail.points || { items: [] };
  const pointItems = points.items || [];
  if (points.tip) html += `<div class="study-tips">${esc(points.tip)}</div>`;
  if (pointItems.length) {
    html += `<div class="section-title">${esc(points.title || '知识点掌握')}（${pointItems.length} 个）</div>`;
    html += `<table class="table study-table"><thead><tr><th>${esc((points.columns && points.columns.name) || '知识点')}</th><th class="num">${esc((points.columns && points.columns.weight) || '题目占比')}</th><th>${esc((points.columns && points.columns.mastery) || '我的得分率')}</th></tr></thead><tbody>` +
      pointItems.map((it) => `
        <tr>
          <td>${esc(it.name)}</td>
          <td class="num">${it.weight === null || it.weight === undefined ? '—' : (Math.round(Number(it.weight) * 1000) / 10) + '%'}</td>
          <td>${rateCell(it.mastery)}</td>
        </tr>`).join('') + `</tbody></table>`;
  }

  const trend = detail.trend || { name: '', points: [] };
  const trendPoints = (trend.points || [])
    .map((p) => ({ name: p.name, date: p.date, score: p.score, standardScore: p.standardScore, rate: p.rate, value: p.rate }))
    .filter((p) => p.value !== null && p.value !== undefined);
  if (trendPoints.length) {
    html += `<div class="section-title">${esc(trend.name || '本科')}得分率走势（历次考试）</div><div class="chart study-paper-trend" id="studyPaperTrendChart"></div>`;
  }

  const topics = detail.topics || [];
  if (topics.length) {
    html += `<div class="section-title">逐题得分与答案（${topics.length} 题）</div>`;
    html += `<table class="table study-table topic-study-table"><thead><tr><th>题号</th><th>我的答案</th><th>正确答案</th><th class="num">得分</th><th>结果</th><th>知识点</th></tr></thead><tbody>`;
    topics.forEach((t) => {
      const ok = t.isCorrect === true;
      const bad = t.isCorrect === false;
      const lost = t.score !== null && t.standardScore !== null && t.score < t.standardScore;
      const resultChip = ok ? '<span class="tag good">正确</span>' : (bad ? '<span class="tag warn">错误</span>' : (lost ? '<span class="tag warn">扣分</span>' : '<span class="tag">—</span>'));
      const analysis = (t.analysisHtml || '').trim();
      const showAnalysis = analysis && !/没有制作解析/.test(analysis);
      html += `
        <tr class="topic-study-row">
          <td><b>${esc(t.title || '—')}</b>${t.group ? `<div class="cell-sub">${esc(t.group)}</div>` : ''}</td>
          <td>${answerValueHtml(t.userAnswer)}</td>
          <td>${answerValueHtml(t.standardAnswer)}</td>
          <td class="num ${lost ? 'lost' : 'ok-score'}">${fmtNum(t.score)}<span class="score-muted"> / ${fmtNum(t.standardScore)}</span></td>
          <td>${resultChip}</td>
          <td>${(t.knowledge || []).map((k) => `<span class="tag gray">${esc(k)}</span>`).join(' ') || '<span class="score-muted">—</span>'}</td>
        </tr>`;
      if (showAnalysis) {
        html += `<tr class="topic-analysis-row"><td colspan="6"><div class="rich">${sanitizeRich(analysis)}</div></td></tr>`;
      }
    });
    html += `</tbody></table>`;
  }

  const images = detail.sheetImages || [];
  if (images.length) html += renderGallery(images);
  if (!pointItems.length && !topics.length && !images.length) {
    html += '<div class="info-box">该科目暂未公开知识点、逐题得分或答题卡</div>';
  }
  setTimeout(() => {
    const el = $('#studyPaperTrendChart');
    if (el) renderChart(el, lineOption(trendPoints, '%'));
  }, 0);
  return html;
}

/* ------------------------------------------------------------------ export */
async function doExport(kind, format) {
  try {
    toast('正在生成导出文件…');
    const data = await api('/api/export', { method: 'POST', body: { kind, format } });
    openModal('导出成功', `
      <div class="info-box" style="text-align:left;background:#eef7f1;color:#166534">文件已保存到：<br><code style="word-break:break-all">${esc(data.path)}</code></div>
      <div style="margin-top:16px;display:flex;gap:10px;justify-content:flex-end">
        <button class="btn" id="revealBtn">打开所在文件夹</button>
        <button class="btn primary" id="closeExportModal">知道了</button>
      </div>`);
    $('#revealBtn').onclick = async () => {
      try { await api('/api/reveal', { method: 'POST', body: { path: data.path } }); }
      catch (e) { toast(e.message, 'error'); }
    };
    $('#closeExportModal').onclick = closeModal;
  } catch (e) {
    if (e.auth) { showLogin('登录状态已失效，请重新登录'); return; }
    toast('导出失败：' + e.message, 'error', 4500);
  }
}

/* ------------------------------------------------------------------ mobile modules */
function fmtDateMs(ms) {
  if (!ms) return '—';
  const n = Number(ms);
  const d = new Date(n > 1e12 ? n : n * 1000);
  if (Number.isNaN(d.getTime())) return '—';
  const p = (x) => String(x).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function moduleError(text) {
  return `<div class="card"><div class="empty">${esc(text)}</div></div>`;
}

async function ensureAiDiagnosis(force = false) {
  if (state.aiDiag && !force && !state.aiDiag.error) return state.aiDiag;
  const q = new URLSearchParams();
  if (state.aiDiagSubject) q.set('subjectCode', state.aiDiagSubject);
  if (force) q.set('force', '1');
  try {
    const data = await api('/api/ai-diagnosis?' + q.toString());
    state.aiDiag = data;
    state.aiDiagSubject = data.subjectCode || state.aiDiagSubject;
    return data;
  } catch (e) {
    if (e.auth) { showLogin('登录状态已失效，请重新登录'); return null; }
    state.aiDiag = { error: e.message || 'AI 诊断加载失败' };
    return state.aiDiag;
  }
}

function weakPointsHtml(points) {
  if (!points || !points.length) return '<span class="score-muted">暂无薄弱知识点</span>';
  return points.map((p) => {
    const val = p.value === null || p.value === undefined ? '' : ` · 掌握 ${Math.round(Number(p.value) * 100)}%`;
    return `<span class="weak-chip">${esc(p.name)}${val}</span>`;
  }).join('');
}

function errorBarsHtml(counts, unit = '道') {
  if (!counts || !counts.length) return '<div class="score-muted">暂无趋势数据</div>';
  const max = Math.max(1, ...counts.map((c) => Number(c.count) || 0));
  return counts.map((c) => {
    const w = Math.max(2, Math.round((Number(c.count) || 0) / max * 100));
    return `<div class="diag-bar-row">
      <span class="diag-bar-label">${esc(c.period)}</span>
      <div class="diag-bar"><i style="width:${w}%"></i></div>
      <b>${c.count}${unit}</b>
      <em>平均 ${c.avgCount}${unit}</em>
    </div>`;
  }).join('');
}

function renderAiDiagnosis() {
  const box = $('#aiDiagContent');
  const d = state.aiDiag;
  if (!d) return;
  if (d.error) { box.innerHTML = moduleError('AI 诊断加载失败：' + d.error); return; }
  const sel = $('#aiDiagSubject');
  if (sel && Array.isArray(d.subjects)) {
    sel.innerHTML = d.subjects.map((s) => `<option value="${esc(s.code)}">${esc(s.name)}</option>`).join('');
    sel.value = d.subjectCode || '';
  }
  const ov = d.overview || {};
  const sem = d.semester || {};
  const trend = sem.trend || {};
  const months = d.months || [];
  const recent = ov.recentExams || [];
  const hint = $('#aiDiagHint');
  if (hint) hint.textContent = `${d.subjectName || ''} · ${ov.term || ''} · ${ov.region || ''} · 更新时间 ${ov.timeStamp || '—'}`;
  const overviewCards = `
    <div class="stat-grid diag-stats">
      <div class="stat-card"><div class="stat-label">近期作业</div><div class="stat-value">${ov.hwNum ?? 0}<small> 次</small></div><div class="stat-foot">已参与统计的作业</div></div>
      <div class="stat-card"><div class="stat-label">近期考试</div><div class="stat-value">${ov.examNum ?? 0}<small> 次</small></div><div class="stat-foot">已参与统计的考试</div></div>
      <div class="stat-card accent"><div class="stat-label">本学期错题</div><div class="stat-value">${trend.total ?? 0}<small> 道</small></div><div class="stat-foot">共作答 ${trend.topicTotal ?? 0} 题 · 等级 ${esc(trend.levelLabel || '—')}</div></div>
      <div class="stat-card"><div class="stat-label">待巩固考点</div><div class="stat-value">${ov.examPointNum ?? 0}<small> 个</small></div><div class="stat-foot">近一周新增错题 ${ov.incErrorTopicNum ?? 0} 道</div></div>
    </div>`;
  const semHtml = `
    <div class="card">
      <div class="card-head"><h3>${esc(sem.semester || '本学期')}错题概览</h3><span class="card-note">${esc(sem.studentName || '')}</span></div>
      <div class="diag-sem-head">
        <span class="level-badge level-${esc(trend.levelCode || 'none')}">${esc(trend.levelLabel || '暂无等级')}</span>
        <span class="score-muted">错题 ${trend.total ?? 0} / 作答 ${trend.topicTotal ?? 0}</span>
      </div>
      <div class="diag-bars">${errorBarsHtml(trend.counts || [])}</div>
      <div class="weak-list">${weakPointsHtml(trend.weakPoints || [])}</div>
    </div>`;
  const monthsHtml = months.length ? months.map((m) => {
    const t = m.trend || {};
    return `<div class="card month-card">
      <div class="card-head"><h3>${esc(m.month || '')} 月度诊断</h3><span class="level-badge level-${esc(t.levelCode || 'none')}">${esc(t.levelLabel || '')}</span></div>
      <div class="month-meta"><b>${t.total ?? 0}</b> 道错题 / 共作答 ${t.topicTotal ?? 0} 题</div>
      <div class="diag-bars">${errorBarsHtml(t.counts || [])}</div>
      <div class="weak-list">${weakPointsHtml(t.weakPoints || [])}</div>
    </div>`;
  }).join('') : '<div class="card"><div class="empty">暂无月度诊断数据</div></div>';
  const recentHtml = recent.length ? `
    <div class="card table-card">
      <div class="card-head"><h3>近期考试 / 作业</h3><span class="card-note">共 ${recent.length} 条</span></div>
      <table class="table">
        <thead><tr><th>名称</th><th>类型</th><th>时间</th></tr></thead>
        <tbody>${recent.map((r) => `<tr><td>${esc(r.name)}</td><td><span class="tag ${r.type === 'exam' ? '' : 'gray'}">${esc(r.typeName)}</span></td><td class="score-muted">${esc(r.time || '—')}</td></tr>`).join('')}</tbody>
      </table>
    </div>` : '<div class="card"><div class="empty">该科目暂无近期考试或作业</div></div>';
  const strong = ov.hfExamPointList && ov.hfExamPointList.length
    ? `<div class="card"><div class="card-head"><h3>优势考点</h3><span class="card-note">近期掌握较好</span></div><div class="weak-list">${ov.hfExamPointList.map((x) => `<span class="weak-chip good-chip">${esc(x)}</span>`).join('')}</div></div>`
    : '';
  box.innerHTML = overviewCards + semHtml + strong + `<div class="grid-2">${monthsHtml}</div>` + recentHtml;
}

async function ensureAiPlan(force = false) {
  try {
    if (!state.aiPlan || force) {
      const data = await api('/api/ai-plan' + (force ? '?force=1' : ''));
      state.aiPlan = data;
      if (!state.aiPlanWeek) state.aiPlanWeek = data.defaultWeek || '';
      const subjects = data.subjects || [];
      if (!state.aiPlanSubject || !subjects.some((s) => s.code === state.aiPlanSubject)) {
        state.aiPlanSubject = subjects.some((s) => s.code === '02') ? '02' : ((subjects[0] && subjects[0].code) || '');
      }
    }
    const week = state.aiPlanWeek || state.aiPlan.defaultWeek || '';
    const subj = state.aiPlanSubject || '';
    const stale = !state.aiPlanDetail || state.aiPlanDetail.week !== week || state.aiPlanDetail.subjectCode !== subj;
    if (force || stale) {
      const q = new URLSearchParams({ subjectCode: subj, week });
      if (force) q.set('force', '1');
      state.aiPlanDetail = await api('/api/ai-plan/detail?' + q.toString());
    }
    return state.aiPlan;
  } catch (e) {
    if (e.auth) { showLogin('登录状态已失效，请重新登录'); return null; }
    state.aiPlan = { error: e.message || 'AI 规划加载失败' };
    return state.aiPlan;
  }
}

function renderAiPlan() {
  const box = $('#aiPlanContent');
  const plan = state.aiPlan;
  if (!plan) return;
  if (plan.error) { box.innerHTML = moduleError('AI 规划加载失败：' + plan.error); return; }
  const weekSel = $('#aiPlanWeek');
  const subjSel = $('#aiPlanSubject');
  if (weekSel) {
    weekSel.innerHTML = (plan.weeks || []).map((w) => `<option value="${esc(w.weekStart)}">${esc(w.label || '')}（${esc(w.weekStart)} ~ ${esc(w.weekEnd)}）</option>`).join('');
    weekSel.value = state.aiPlanWeek || plan.defaultWeek || '';
  }
  if (subjSel) {
    subjSel.innerHTML = (plan.subjects || []).map((s) => `<option value="${esc(s.code)}">${esc(s.name)}</option>`).join('');
    subjSel.value = state.aiPlanSubject || '';
  }
  const d = state.aiPlanDetail;
  if (!d) { box.innerHTML = '<div class="card"><div class="empty">正在加载本周规划…</div></div>'; return; }
  const statusMap = { noStudyStatus: '未开始', studying: '学习中', finished: '已完成' };
  const status = statusMap[d.state && d.state.currentStudyStatus] || (d.state && d.state.studyStatus ? '已开始' : '未开始');
  const head = `<div class="card">
    <div class="card-head"><h3>${esc(d.subjectName || '')} · ${esc(d.weekLabel || d.week || '')}</h3><span class="tag ${d.state && d.state.studyStatus ? '' : 'gray'}">${esc(status)}</span></div>
    <div class="score-muted">学期范围：${esc(plan.beginTime || '')} ~ ${esc(plan.endTime || '')}</div>
  </div>`;
  const chapters = d.chapters || [];
  let body;
  if (!chapters.length) {
    body = `<div class="card"><div class="empty">${esc(d.notice || '该周暂未生成 AI 学习规划')}</div></div>`;
  } else {
    body = chapters.map((ch) => {
      const pts = (ch.points || []).map((p) => `<div class="plan-point">
          <div><b>${esc(p.knowledgeName || '未命名考点')}</b>${p.hasResource ? '<span class="tag gray">有学习资源</span>' : ''}</div>
          <span class="score-muted">${esc(p.studyStatus === '2' ? '已学完' : (p.studyStatus === '1' ? '学习中' : '未开始'))}${p.recommendTime ? ' · 推荐 ' + esc(p.recommendTime) : ''}</span>
        </div>`).join('');
      return `<div class="card plan-card">
        <div class="card-head"><h3>${esc(ch.resourceName || '学习章节')}</h3><span class="card-note">${ch.duration ? '预计 ' + esc(ch.duration) : ''}</span></div>
        <div class="plan-points">${pts || '<span class="score-muted">暂无考点</span>'}</div>
      </div>`;
    }).join('');
  }
  box.innerHTML = head + body;
}

async function ensureCommunity(force = false) {
  if (state.community && !force && !state.community.error) return state.community;
  try {
    state.community = await api('/api/community?page=1&pageSize=10' + (force ? '&force=1' : ''));
    return state.community;
  } catch (e) {
    if (e.auth) { showLogin('登录状态已失效，请重新登录'); return null; }
    state.community = { error: e.message || '社区加载失败' };
    return state.community;
  }
}

function renderCommunity() {
  const box = $('#communityList');
  const d = state.community;
  if (!d) return;
  if (d.error) { box.innerHTML = moduleError('社区加载失败：' + d.error); return; }
  const items = d.items || [];
  const hint = $('#communityHint');
  if (hint) hint.textContent = `智学网互动社区 · 共 ${items.length} 条推荐内容 · 最近同步 ${fmtTime(d.updatedAt)}`;
  if (!items.length) { box.innerHTML = moduleError('社区暂无内容'); return; }
  box.innerHTML = items.map((p) => {
    const open = state.communityOpen.has(p.id);
    const imgs = (p.images || []).slice(0, 3).map((u) => `<img class="post-img" src="${esc(u)}" data-zoom="${esc(u)}" alt="帖子图片" loading="lazy">`).join('');
    return `<article class="card post-card">
      <div class="post-head">
        <span class="tag">${esc(p.boardName || '推荐')}</span>
        <span class="score-muted">${esc(p.author || '智学网')} · ${fmtDateMs(p.createTime)}</span>
      </div>
      <h3 class="post-title">${esc(p.title || '无标题')}</h3>
      ${open ? `<div class="post-body">${esc(p.body || p.summary || '')}</div>` : `<div class="post-summary">${esc(p.summary || '')}</div>`}
      ${imgs ? `<div class="post-images">${imgs}</div>` : ''}
      <div class="post-foot">
        <span>赞 ${p.likeCount} · 评论 ${p.commentCount} · 浏览 ${p.viewCount}</span>
        <button class="link-btn" data-post-toggle="${esc(p.id)}">${open ? '收起' : '展开全文'}</button>
      </div>
    </article>`;
  }).join('');
}

async function ensureMessages(force = false) {
  if (state.messages && !force && !state.messages.error) return state.messages;
  try {
    state.messages = await api('/api/messages' + (force ? '?force=1' : ''));
    return state.messages;
  } catch (e) {
    if (e.auth) { showLogin('登录状态已失效，请重新登录'); return null; }
    state.messages = { error: e.message || '消息加载失败' };
    return state.messages;
  }
}

function messageRowsHtml(rows) {
  if (!rows || !rows.length) return '<div class="empty">暂无消息</div>';
  return rows.map((m) => `<div class="msg-item ${m.read ? 'read' : ''}">
    <div class="msg-dot"></div>
    <div class="msg-main"><div class="msg-title">${esc(m.title || '消息通知')}</div>${m.content ? `<div class="msg-body">${esc(m.content)}</div>` : ''}</div>
    <div class="msg-time score-muted">${m.time ? fmtDateMs(m.time) : esc(m.timeText || '')}</div>
  </div>`).join('');
}

function renderMessages() {
  const box = $('#messagesContent');
  const d = state.messages;
  if (!d) return;
  if (d.error) { box.innerHTML = moduleError('消息加载失败：' + d.error); return; }
  const summary = d.summary || {};
  const hint = $('#messagesHint');
  if (hint) hint.textContent = `消息中心 · 最近同步 ${fmtTime(d.updatedAt)}`;
  const pill = (label, key) => `<span class="msg-pill ${summary[key] ? 'has-new' : ''}">${label}${summary[key] ? ' · 有新消息' : ''}</span>`;
  box.innerHTML = `
    <div class="msg-pills">${pill('系统通知', 'noticeMessage')}${pill('活动消息', 'activityMessage')}${pill('互动消息', 'message')}</div>
    <div class="grid-2 msg-grid">
      <div class="card"><div class="card-head"><h3>系统通知</h3><span class="card-note">${(d.notice || []).length} 条</span></div>${messageRowsHtml(d.notice || [])}</div>
      <div class="card"><div class="card-head"><h3>活动消息</h3><span class="card-note">${(d.activity || []).length} 条</span></div>${messageRowsHtml(d.activity || [])}</div>
      <div class="card"><div class="card-head"><h3>互动消息</h3><span class="card-note">${(d.sns || []).length} 条</span></div>${messageRowsHtml(d.sns || [])}</div>
    </div>`;
}

async function ensureProfileExtra(force = false) {
  if (state.profileExtra && !force && !state.profileExtra.error) return state.profileExtra;
  try {
    state.profileExtra = await api('/api/profile-extra' + (force ? '?force=1' : ''));
    return state.profileExtra;
  } catch (e) {
    if (e.auth) { showLogin('登录状态已失效，请重新登录'); return null; }
    state.profileExtra = { error: e.message || '个人信息加载失败' };
    return state.profileExtra;
  }
}

function renderProfile() {
  const box = $('#profileContent');
  const d = state.profileExtra;
  if (!d) return;
  if (d.error) { box.innerHTML = moduleError('个人信息加载失败：' + d.error); return; }
  const acc = d.account || {};
  const vip = d.vip || {};
  const children = d.children || [];
  const roleLabel = acc.role === 'parent' ? '家长账号' : '学生账号';
  const childHtml = children.map((c) => `<div class="child-card ${c.current ? 'current' : ''}">
      <div class="avatar">${esc((c.name || '学').slice(0, 1))}</div>
      <div class="child-info">
        <div class="child-name">${esc(c.name || '孩子')}${c.current ? '<span class="tag">当前</span>' : ''}</div>
        <div class="score-muted">${esc([c.school, c.gradeName, c.className].filter(Boolean).join(' · ') || '未绑定学校信息')}</div>
      </div>
      ${c.current ? '' : `<button class="btn" data-profile-child="${esc(c.id)}">切换</button>`}
    </div>`).join('');
  box.innerHTML = `
    <div class="grid-2">
      <div class="card">
        <div class="card-head"><h3>账号信息</h3><span class="tag">${esc(roleLabel)}</span></div>
        <div class="profile-row"><span>账号名称</span><b>${esc(acc.name || '—')}</b></div>
        <div class="profile-row"><span>当前孩子</span><b>${esc(children.find((c) => c.current)?.name || '—')}</b></div>
        <div class="profile-row"><span>学校</span><b>${esc(acc.school || '—')}</b></div>
        <div class="profile-row"><span>年级班级</span><b>${esc([acc.gradeName, acc.className].filter(Boolean).join(' ') || '—')}</b></div>
      </div>
      <div class="card">
        <div class="card-head"><h3>优学计划</h3><span class="tag ${vip.active ? '' : 'gray'}">${vip.active ? '已开通' : '未开通'}</span></div>
        <div class="profile-row"><span>套餐</span><b>${esc(vip.pkgName || '暂无')}</b></div>
        <div class="profile-row"><span>剩余天数</span><b>${vip.remainingDay === null || vip.remainingDay === undefined ? '—' : esc(vip.remainingDay) + ' 天'}</b></div>
        <div class="profile-row"><span>到期时间</span><b>${esc(vip.endTime || '—')}</b></div>
        <div class="score-muted" style="margin-top:10px">优学计划、订单与支付相关操作请在手机端完成；电脑端可查看当前状态。</div>
      </div>
    </div>
    <div class="card">
      <div class="card-head"><h3>已绑定孩子</h3><span class="card-note">${children.length} 个账号</span></div>
      <div class="child-list">${childHtml || '<div class="empty">暂未绑定孩子</div>'}</div>
    </div>`;
}

/* ------------------------------------------------------------------ extended mobile modules */
async function ensurePhaseReport(force = false) {
  const q = new URLSearchParams();
  if (state.phaseSubject) q.set('subjectCode', state.phaseSubject);
  if (force) q.set('force', '1');
  try {
    const data = await api('/api/phase-report' + (q.toString() ? '?' + q.toString() : ''));
    state.phaseReport = data;
    state.phaseSubject = data.subjectCode || state.phaseSubject;
    return data;
  } catch (e) {
    if (e.auth) { showLogin('登录状态已失效，请重新登录'); return null; }
    state.phaseReport = { error: e.message || '阶段报告加载失败' };
    return state.phaseReport;
  }
}

function pointChips(title, points, cls = '') {
  if (!points || !points.length) return '';
  return `<div class="card"><div class="card-head"><h3>${esc(title)}</h3><span class="card-note">${points.length} 个</span></div>
    <div class="weak-list">${points.map((p) => `<span class="weak-chip ${cls}">${esc(p)}</span>`).join('')}</div></div>`;
}

function renderPhaseReport() {
  const box = $('#phaseContent');
  const d = state.phaseReport;
  if (!d) return;
  if (d.error) { box.innerHTML = moduleError('阶段报告加载失败：' + d.error); return; }
  const sel = $('#phaseSubject');
  if (sel && Array.isArray(d.subjects)) {
    sel.innerHTML = d.subjects.map((s) => `<option value="${esc(s.code)}">${esc(s.name)}</option>`).join('');
    sel.value = d.subjectCode || '';
  }
  const hint = $('#phaseHint');
  if (hint) hint.textContent = `${d.subjectName || ''} · 阶段成效报告 · 最近同步 ${fmtTime(d.updatedAt)}`;
  const stats = `
    <div class="stat-grid diag-stats">
      <div class="stat-card"><div class="stat-label">作业</div><div class="stat-value">${d.homeworkCount}<small> 次</small></div><div class="stat-foot">阶段内已布置作业</div></div>
      <div class="stat-card"><div class="stat-label">考试</div><div class="stat-value">${d.examCount}<small> 次</small></div><div class="stat-foot">阶段内已参加考试</div></div>
      <div class="stat-card accent"><div class="stat-label">个性化练习</div><div class="stat-value">${d.practiceCount}<small> 次</small></div><div class="stat-foot">班级练习 ${d.classPracticeCount} 次</div></div>
      <div class="stat-card"><div class="stat-label">薄弱知识点</div><div class="stat-value">${d.weakPointCount}<small> 个</small></div><div class="stat-foot">已掌握 ${d.masteredPointCount} · 待攻克 ${d.remainingPointCount}</div></div>
      <div class="stat-card"><div class="stat-label">建议练习</div><div class="stat-value">${d.suggestedPracticeCount}<small> 次</small></div><div class="stat-foot">${d.purchased ? '优学计划已开通' : '优学计划未开通'}</div></div>
    </div>`;
  const emptyNote = d.hasReportData ? '' : '<div class="card"><div class="empty">该科目暂无阶段报告数据，完成作业、考试或个性化练习后会自动生成</div></div>';
  box.innerHTML = stats + emptyNote
    + pointChips('薄弱知识点', d.weakPoints)
    + pointChips('已掌握知识点', d.masteredPoints, 'good-chip')
    + pointChips('预期提升知识点', d.expectedPoints);
}

async function ensurePhotoRecords(force = false) {
  const q = new URLSearchParams();
  if (state.photoSource) q.set('sourceType', state.photoSource);
  if (state.photoSubject) q.set('subjectCode', state.photoSubject);
  if (state.photoYear) q.set('yearCode', state.photoYear);
  if (force) q.set('force', '1');
  try {
    const data = await api('/api/photo-records' + (q.toString() ? '?' + q.toString() : ''));
    state.photoRecords = data;
    state.photoSource = data.sourceType || state.photoSource;
    state.photoSubject = data.subjectCode || state.photoSubject;
    state.photoYear = data.yearCode || state.photoYear;
    return data;
  } catch (e) {
    if (e.auth) { showLogin('登录状态已失效，请重新登录'); return null; }
    state.photoRecords = { error: e.message || '拍批记录加载失败' };
    return state.photoRecords;
  }
}

function renderPhotoRecords() {
  const box = $('#photoContent');
  const d = state.photoRecords;
  if (!d) return;
  if (d.error) { box.innerHTML = moduleError('拍批记录加载失败：' + d.error); return; }
  const fill = (sel, rows, valueKey, labelKey, current) => {
    const el = $(sel);
    if (!el || !Array.isArray(rows)) return;
    el.innerHTML = rows.map((r) => `<option value="${esc(r[valueKey])}">${esc(r[labelKey])}</option>`).join('');
    el.value = current || '';
  };
  fill('#photoSource', d.sources, 'id', 'title', d.sourceType);
  fill('#photoSubject', d.subjects, 'code', 'name', d.subjectCode);
  fill('#photoYear', d.years, 'code', 'name', d.yearCode);
  const hint = $('#photoHint');
  const sourceName = (d.sources || []).find((x) => x.id === d.sourceType)?.title || d.sourceType;
  if (hint) hint.textContent = `${sourceName} · 共 ${d.total ?? (d.items || []).length} 条批改记录 · 最近同步 ${fmtTime(d.updatedAt)}`;
  const items = d.items || [];
  if (!items.length) {
    box.innerHTML = `<div class="card"><div class="empty">暂无拍批记录${d.sourceType === 'PHOTO_GRADING_ERROR_BOOK' ? '（AI 错题本）' : '（任意作业）'}</div></div>`;
    return;
  }
  box.innerHTML = `<div class="card table-card"><table class="table">
    <thead><tr><th>名称</th><th>科目</th><th>时间</th><th>错题数</th><th>状态</th></tr></thead>
    <tbody>${items.map((it) => `<tr>
      <td>${esc(it.title)}</td><td>${esc(it.subject || it.subjectCode || '—')}</td>
      <td class="score-muted">${esc(it.time || '—')}</td><td>${it.wrongCount}</td>
      <td><span class="tag gray">${esc(it.status || '已完成')}</span></td></tr>`).join('')}
    </tbody></table></div>`;
}

async function ensurePhotoHistory(force = false) {
  try {
    const data = await api('/api/photo-history' + (force ? '?force=1' : ''));
    state.photoHistory = data;
    return data;
  } catch (e) {
    if (e.auth) { showLogin('登录状态已失效，请重新登录'); return null; }
    state.photoHistory = { error: e.message || '历史报告加载失败' };
    return state.photoHistory;
  }
}

function renderPhotoHistory() {
  const box = $('#photoHistoryContent');
  const d = state.photoHistory;
  if (!d) return;
  if (d.error) { box.innerHTML = moduleError('历史报告加载失败：' + d.error); return; }
  const hint = $('#photoHistoryHint');
  if (hint) hint.textContent = `历史报告 · 共 ${(d.items || []).length} 条 · 最近同步 ${fmtTime(d.updatedAt)}`;
  const items = d.items || [];
  if (!items.length) { box.innerHTML = '<div class="card"><div class="empty">暂无历史报告</div></div>'; return; }
  box.innerHTML = items.map((it) => {
    const total = (it.rightCount || 0) + (it.wrongCount || 0);
    const acc = total ? Math.round((it.rightCount || 0) / total * 100) : 0;
    return `<div class="card post-card">
      <div class="post-head"><span class="tag">历史报告</span><span class="score-muted">${esc(it.time || '—')}</span></div>
      <h3 class="post-title">${esc(it.title)}</h3>
      <div class="score-muted">正确 ${it.rightCount} 题 · 错误 ${it.wrongCount} 题 · 正确率 ${acc}%</div>
    </div>`;
  }).join('');
}

async function ensureVocabulary(force = false) {
  try {
    const data = await api('/api/vocabulary' + (force ? '?force=1' : ''));
    state.vocabulary = data;
    return data;
  } catch (e) {
    if (e.auth) { showLogin('登录状态已失效，请重新登录'); return null; }
    state.vocabulary = { error: e.message || '词汇报告加载失败' };
    return state.vocabulary;
  }
}

function renderVocabulary() {
  const box = $('#vocabContent');
  const d = state.vocabulary;
  if (!d) return;
  if (d.error) { box.innerHTML = moduleError('词汇报告加载失败：' + d.error); return; }
  const hint = $('#vocabHint');
  if (hint) hint.textContent = `词汇巩固 · 未提交作业 ${d.unSubmittedCount} 次 · 最近同步 ${fmtTime(d.updatedAt)}`;
  const months = d.months || [];
  if (!months.length) {
    box.innerHTML = `<div class="card"><div class="empty">暂无英语词汇精准练记录${d.unSubmittedCount ? `，有 ${d.unSubmittedCount} 次未提交` : ''}</div></div>`;
    return;
  }
  box.innerHTML = months.map((m) => {
    const title = m.month || m.name || m.monthName || '月度词汇练习';
    const rows = Array.isArray(m.list) ? m.list : (Array.isArray(m.items) ? m.items : []);
    const body = rows.length ? rows.map((r) => {
      const name = r.homeworkName || r.name || r.title || '词汇练习';
      const score = r.score ?? r.scoreRate ?? r.rate ?? '—';
      const time = r.submitTime || r.createdAt || r.time || '';
      return `<div class="plan-point"><div><b>${esc(name)}</b></div><span class="score-muted">${esc(time)} · ${esc(score)}</span></div>`;
    }).join('') : '<span class="score-muted">本月暂无练习明细</span>';
    return `<div class="card plan-card"><div class="card-head"><h3>${esc(title)}</h3><span class="card-note">${rows.length} 条</span></div><div class="plan-points">${body}</div></div>`;
  }).join('');
}

/* ------------------------------------------------------------------ events */
function bindEvents() {
  $$('#nav .nav-item').forEach((btn) => btn.addEventListener('click', () => setView(btn.dataset.view)));

  document.addEventListener('click', (ev) => {
    const gotoBtn = ev.target.closest('[data-goto]');
    if (gotoBtn) setView(gotoBtn.dataset.goto);
    const zoomImg = ev.target.closest('[data-zoom]');
    if (zoomImg) openLightbox(zoomImg.dataset.zoom);
  });

  $('#refreshBtn').addEventListener('click', () => loadData(true));
  $('#logoutBtn').addEventListener('click', doLogout);
  $('#childSelect').addEventListener('change', (ev) => switchChild(ev.target.value));

  $('#passwordLoginBtn').addEventListener('click', doPasswordLogin);
  $('#loginPassword').addEventListener('keydown', (e) => { if (e.key === 'Enter') doPasswordLogin(); });
  $('#loginUsername').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('#loginPassword').focus(); });
  $('#loginCaptcha').addEventListener('keydown', (e) => { if (e.key === 'Enter') doPasswordLogin(); });
  $('#loginCaptchaBtn').addEventListener('click', refreshLoginCaptcha);
  ['loginUsername', 'loginPassword'].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener('input', () => { if (loginCaptchaId) resetLoginCaptcha(); });
  });

  // tables
  $('#examTableBody').addEventListener('click', (ev) => {
    const tr = ev.target.closest('tr[data-exam-index]');
    if (!tr) return;
    const exams = (state.exams && state.exams.items) || [];
    const exam = exams[Number(tr.dataset.examIndex)];
    if (exam) openExamDrawer(exam);
  });
  $('#hwTableBody').addEventListener('click', (ev) => {
    const tr = ev.target.closest('tr[data-hw-index]');
    if (!tr) return;
    const hws = (state.homeworks && state.homeworks.items) || [];
    const hw = hws[Number(tr.dataset.hwIndex)];
    if (hw) openHomeworkDrawer(hw);
  });
  $('#overviewHomeworkList').addEventListener('click', (ev) => {
    const item = ev.target.closest('[data-hw-id]');
    if (!item) return;
    const id = item.dataset.hwId;
    if (state.homeworks) {
      const hw = (state.homeworks.items || []).find((h) => String(h.id) === id);
      if (hw) openHomeworkDrawer(hw);
      else setView('homeworks');
    } else setView('homeworks');
  });

  // drawer
  $('#drawerClose').addEventListener('click', closeDrawer);
  $('#drawerMask').addEventListener('click', closeDrawer);
  $('#drawerBody').addEventListener('click', (ev) => {
    const studyBtn = ev.target.closest('[data-open-study]');
    if (studyBtn) {
      const owner = state.drawerOwner;
      if (!owner) return;
      state.studyExamId = owner.id;
      state.studyReportType = owner.kind === 'homework' ? 'homework' : 'exam';
      closeDrawer();
      setView('study');
      return;
    }
    const btn = ev.target.closest('[data-paper-index]');
    if (!btn) return;
    const idx = Number(btn.dataset.paperIndex);
    const owner = state.drawerOwner;
    if (!owner) return;
    const subject = (owner.subjects || [])[idx];
    if (subject && subject.paperId) openPaperModal(owner, subject);
  });

  // study report
  $('#studySelect').addEventListener('change', (e) => {
    const val = e.target.value || '';
    const sep = val.indexOf(':');
    if (sep < 0) return;
    state.studyReportType = val.slice(0, sep) === 'homework' ? 'homework' : 'exam';
    state.studyExamId = val.slice(sep + 1);
    state.studyReport = null;
    ensureStudyReport(false);
  });
  $('#studyRefreshBtn').addEventListener('click', () => ensureStudyReport(true));
  $('#studyContent').addEventListener('click', (ev) => {
    const compScroll = ev.target.closest('[data-comp-scroll]');
    if (compScroll) {
      const target = document.getElementById(compScroll.dataset.compScroll);
      if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
      $$('.comp-tab').forEach((b) => b.classList.toggle('active', b === compScroll));
      return;
    }
    const compPolish = ev.target.closest('[data-comp-polish]');
    if (compPolish) {
      state.compPolishTab = compPolish.dataset.compPolish === 'polish' ? 'polish' : 'suggestion';
      renderStudy();
      const target = document.getElementById('compPolish');
      if (target) target.scrollIntoView({ block: 'start' });
      return;
    }
    const compOrigin = ev.target.closest('[data-comp-origin]');
    if (compOrigin) {
      const rep = state.studyReport;
      const comp = rep && rep.compositionReport;
      const images = (comp && comp.originalImages) || [];
      if (images.length) openModal('作文原卷', renderGallery(images));
      else toast('暂无原卷图片', 'error');
      return;
    }
    const hwDetailBtn = ev.target.closest('[data-hw-detail]');
    if (hwDetailBtn) { openHomeworkDetailModal(); return; }
    const btn = ev.target.closest('[data-study-paper]');
    if (!btn || btn.disabled) return;
    const report = state.studyReport;
    if (!report) return;
    const subject = (report.subjects || [])[Number(btn.dataset.studyPaper)];
    if (subject) openStudyPaperModal(subject);
  });

  // modal
  $('#modalClose').addEventListener('click', closeModal);
  $('#modalMask').addEventListener('click', (ev) => { if (ev.target === $('#modalMask')) closeModal(); });
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') {
      if (!$('#modalMask').classList.contains('hidden')) closeModal();
      else closeDrawer();
    }
  });

  // trends
  $('#trendSubject').addEventListener('change', (e) => { state.trendSubject = e.target.value; renderTrends(); });
  $('#trendMetric').addEventListener('change', (e) => { state.trendMetric = e.target.value; renderTrends(); });

  // exports
  $('#exportExamXlsx').addEventListener('click', () => doExport('exams', 'xlsx'));
  $('#exportExamCsv').addEventListener('click', () => doExport('exams', 'csv'));
  $('#exportHwXlsx').addEventListener('click', () => doExport('homeworks', 'xlsx'));
  $('#exportHwCsv').addEventListener('click', () => doExport('homeworks', 'csv'));

  // search / filters
  $('#examSearch').addEventListener('input', (e) => { state.examQuery = e.target.value || ''; renderExams(); });
  $('#hwSearch').addEventListener('input', (e) => { state.hwQuery = e.target.value || ''; renderHomeworks(); });
  $('#hwSubjectFilter').addEventListener('change', (e) => { state.hwSubject = e.target.value || ''; renderHomeworks(); });

  // mobile modules
  $('#aiDiagSubject').addEventListener('change', (e) => {
    state.aiDiagSubject = e.target.value || '';
    state.aiDiag = null;
    ensureAiDiagnosis(true).then(renderAiDiagnosis);
  });
  $('#aiDiagRefresh').addEventListener('click', () => ensureAiDiagnosis(true).then(renderAiDiagnosis));
  $('#aiPlanWeek').addEventListener('change', (e) => {
    state.aiPlanWeek = e.target.value || '';
    ensureAiPlan(false).then(renderAiPlan);
  });
  $('#aiPlanSubject').addEventListener('change', (e) => {
    state.aiPlanSubject = e.target.value || '';
    ensureAiPlan(false).then(renderAiPlan);
  });
  $('#aiPlanRefresh').addEventListener('click', () => ensureAiPlan(true).then(renderAiPlan));
  $('#communityRefresh').addEventListener('click', () => ensureCommunity(true).then(renderCommunity));
  $('#messagesRefresh').addEventListener('click', () => ensureMessages(true).then(renderMessages));
  $('#profileRefresh').addEventListener('click', () => ensureProfileExtra(true).then(renderProfile));
  $('#phaseSubject').addEventListener('change', (e) => {
    state.phaseSubject = e.target.value || '';
    ensurePhaseReport(true).then(renderPhaseReport);
  });
  $('#phaseRefresh').addEventListener('click', () => ensurePhaseReport(true).then(renderPhaseReport));
  $('#photoSource').addEventListener('change', (e) => {
    state.photoSource = e.target.value || '';
    ensurePhotoRecords(true).then(renderPhotoRecords);
  });
  $('#photoSubject').addEventListener('change', (e) => {
    state.photoSubject = e.target.value || '';
    ensurePhotoRecords(true).then(renderPhotoRecords);
  });
  $('#photoYear').addEventListener('change', (e) => {
    state.photoYear = e.target.value || '';
    ensurePhotoRecords(true).then(renderPhotoRecords);
  });
  $('#photoRefresh').addEventListener('click', () => ensurePhotoRecords(true).then(renderPhotoRecords));
  $('#photoHistoryRefresh').addEventListener('click', () => ensurePhotoHistory(true).then(renderPhotoHistory));
  $('#vocabRefresh').addEventListener('click', () => ensureVocabulary(true).then(renderVocabulary));

  document.addEventListener('click', (ev) => {
    const toggle = ev.target.closest('[data-post-toggle]');
    if (toggle) {
      const id = toggle.dataset.postToggle;
      if (state.communityOpen.has(id)) state.communityOpen.delete(id);
      else state.communityOpen.add(id);
      renderCommunity();
      return;
    }
    const childBtn = ev.target.closest('[data-profile-child]');
    if (childBtn) switchChild(childBtn.dataset.profileChild);
  });

  window.addEventListener('resize', () => {
    if (!window.echarts) return;
    $$('.chart').forEach((el) => { const c = echarts.getInstanceByDom(el); if (c) c.resize(); });
  });
}

/* ------------------------------------------------------------------ boot */
async function init() {
  bindEvents();
  try {
    const status = await api('/api/status');
    if (status.loggedIn && status.user) {
      state.loggedIn = true;
      state.user = status.user;
      hideLogin();
      renderHeader();
      await loadData(false);
    } else {
      showLogin();
    }
  } catch (e) {
    showLogin('无法连接本地服务：' + e.message);
  }
}

document.addEventListener('DOMContentLoaded', init);