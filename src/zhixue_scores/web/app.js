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
  const cookieBtn = $('#cookieLoginBtn');
  pwdBtn.disabled = busy;
  cookieBtn.disabled = busy;
  pwdBtn.textContent = busy && which === 'password' ? '等待浏览器登录完成…' : '登录（会打开浏览器完成验证）';
  cookieBtn.textContent = busy && which === 'cookie' ? '正在验证 Cookie…' : '使用 Cookie 登录';
}

async function doPasswordLogin() {
  const username = $('#loginUsername').value.trim();
  const password = $('#loginPassword').value;
  if (!username || !password) {
    setLoginError('请先填写智学网账号和密码');
    return;
  }
  setLoginError('');
  setLoginBusy(true, 'password');
  setLoginError('已打开浏览器窗口：账号密码已自动填入，请在新窗口中完成人机验证；登录成功后窗口会自动关闭。');
  try {
    const data = await api('/api/login/password', { method: 'POST', body: { username, password } });
    await onLoggedIn(data.user);
  } catch (e) {
    setLoginError(e.message || '登录失败');
  } finally {
    setLoginBusy(false);
  }
}

async function doCookieLogin() {
  const cookie = $('#loginCookie').value.trim();
  if (!cookie) {
    setLoginError('请先粘贴网页端 Cookie');
    return;
  }
  setLoginError('');
  setLoginBusy(true, 'cookie');
  try {
    const data = await api('/api/login/cookie', { method: 'POST', body: { cookie } });
    await onLoggedIn(data.user);
  } catch (e) {
    setLoginError(e.message || '登录失败');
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
  if (state.loggedIn && user) {
    $('#userChip').style.display = 'flex';
    $('#userName').textContent = user.name || '已登录';
    const parts = [user.school, user.gradeName, user.className].filter(Boolean);
    $('#userSchool').textContent = parts.join(' · ') || (user.role !== 'student' ? '非学生账号' : '');
    $('#userAvatar').textContent = (user.name || '学').slice(0, 1);
    $('#refreshBtn').classList.remove('hidden');
    $('#logoutBtn').classList.remove('hidden');
  } else {
    $('#userChip').style.display = 'none';
    $('#refreshBtn').classList.add('hidden');
    $('#logoutBtn').classList.add('hidden');
  }
}

const VIEW_TITLES = { overview: '总览', exams: '考试', homeworks: '作业', trends: '成绩趋势' };

function setView(name) {
  if (!VIEW_TITLES[name]) return;
  state.view = name;
  $$('#nav .nav-item').forEach((b) => b.classList.toggle('active', b.dataset.view === name));
  $$('.view').forEach((v) => v.classList.toggle('active', v.id === 'view-' + name));
  $('#pageTitle').textContent = VIEW_TITLES[name];
  if (name === 'overview') renderOverview();
  if (name === 'trends') ensureTrends().then(() => renderTrends());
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
    grid: { left: 46, right: 18, top: 24, bottom: 30 },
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
      name: unit || '',
      nameTextStyle: { color: '#8a94a6' },
      splitLine: { lineStyle: { color: '#eef1f7' } },
      axisLabel: { color: '#8a94a6', fontSize: 11 },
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
  const exams = (state.exams && state.exams.items) || [];
  $('#examToolbarInfo').textContent = state.exams
    ? `共 ${exams.length} 次考试 · 最近同步 ${fmtTime(state.exams.updatedAt)}`
    : '正在加载…';
  $('#examEmpty').classList.toggle('hidden', exams.length > 0);
  $('#examEmpty').textContent = state.exams ? '还没有考试记录' : '正在加载考试数据…';
  $('#examTableBody').innerHTML = exams.map((e, i) => `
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
  const hws = (state.homeworks && state.homeworks.items) || [];
  const info = $('#hwToolbarInfo');
  if (state.hwError && !state.homeworks) {
    info.textContent = `作业数据获取失败：${state.hwError}`;
  } else if (state.homeworks) {
    info.textContent = `共 ${hws.length} 次作业 · 最近同步 ${fmtTime(state.homeworks.updatedAt)}`;
  } else {
    info.textContent = '正在加载…';
  }
  const empty = $('#hwEmpty');
  empty.classList.toggle('hidden', hws.length > 0);
  empty.textContent = state.hwError && !state.homeworks
    ? `作业数据获取失败：${state.hwError}`
    : (state.homeworks ? '还没有作业记录' : '正在加载作业数据…');
  $('#hwTableBody').innerHTML = hws.map((h, i) => `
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
  state.drawerOwner = exam;
  openDrawer(exam.name, exam.date || '', html);
}

function openHomeworkDrawer(hw) {
  const subjects = hw.subjects || [];
  let html = '';
  if (hw.error) html += `<div class="warn-box">部分数据获取失败：${esc(hw.error)}</div>`;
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
  const metric = state.trendMetric;
  const valid = points
    .map((p) => ({ ...p, value: metric === 'rate' ? p.rate : p.score }))
    .filter((p) => p.value !== null && p.value !== undefined);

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

  // login tabs
  $$('#loginTabs .tab').forEach((tab) => tab.addEventListener('click', () => {
    $$('#loginTabs .tab').forEach((t) => t.classList.toggle('active', t === tab));
    $$('.tab-panel').forEach((p) => p.classList.toggle('active', p.id === 'tab-' + tab.dataset.tab));
    setLoginError('');
  }));
  $('#passwordLoginBtn').addEventListener('click', doPasswordLogin);
  $('#cookieLoginBtn').addEventListener('click', doCookieLogin);
  $('#loginPassword').addEventListener('keydown', (e) => { if (e.key === 'Enter') doPasswordLogin(); });
  $('#copyBookmarkletBtn').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText($('#cookieBookmarklet').textContent);
      toast('已复制', 'success');
    } catch (e) {
      toast('复制失败，请手动选中复制', 'error');
    }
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
    const btn = ev.target.closest('[data-paper-index]');
    if (!btn) return;
    const idx = Number(btn.dataset.paperIndex);
    const owner = state.drawerOwner;
    if (!owner) return;
    const subject = (owner.subjects || [])[idx];
    if (subject && subject.paperId) openPaperModal(owner, subject);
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