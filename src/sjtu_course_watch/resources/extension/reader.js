(() => {
  'use strict';
  if (globalThis.__sjtuCourseWatchReader) return;
  globalThis.__sjtuCourseWatchReader = true;
  const VERSION = '1.1.0';
  const PROTOCOL = 'catalog_monitor_v4';
  const clean = value => String(value || '').replace(/\s+/g, '').trim();
  const text = element => element?.textContent?.trim() || '';
  const fail = (kind, message) => Object.assign(new Error(message), {kind});
  const wakeups = new Set();
  let activeOperation = null;
  let categoryCursor = 0;
  let lastCategorySwitch = 0;
  let continuation = null;
  let catalogRun = null;
  let monitorPlanKey = null;
  let monitorCompletedTasks = new Set();

  function visible(element) {
    return !!element && element.isConnected && getComputedStyle(element).display !== 'none' &&
      getComputedStyle(element).visibility !== 'hidden' && element.getClientRects().length > 0;
  }
  function inputReady(element) {
    return visible(element) && !element.disabled && !element.readOnly && element.getAttribute('aria-disabled') !== 'true';
  }
  function queryReady(element) {
    return visible(element) && !element.disabled && element.getAttribute('aria-disabled') !== 'true' && clean(element.textContent) === '查询';
  }
  function pageRole() {
    if (location.hostname !== 'i.sjtu.edu.cn') return null;
    if (location.pathname === '/xsxk/zzxkyzb_cxZzxkYzbIndex.html') return 'selection';
    return null;
  }
  function checkPage(operation) {
    checkOperation(operation);
    if (Array.from(document.querySelectorAll('input[type="password"]')).some(visible) ||
        visible(document.querySelector('input[type="password"]'))) {
      throw fail('auth', '监测页面需要重新登录。请完成登录后在控制台继续。');
    }
    const notices = Array.from(document.querySelectorAll('[role="dialog"],.modal,.bootbox,.ui-dialog,.alert,.layui-layer')).filter(visible).map(e => e.innerText ?? text(e)).join(' ');
    const pageText = document.querySelector('tr.body_tr') ? '' : document.body?.innerText || '';
    const loginText = clean([notices, document.title, pageText.length < 1600 ? pageText : ''].join(' '));
    if (/(?:登录|会话|session).{0,12}(?:过期|失效|超时)|请.{0,6}重新登录|未登录|登录已超时/i.test(loginText)) {
      throw fail('auth', '网站提示登录或会话已失效。请重新登录后继续。');
    }
    const captcha = Array.from(document.querySelectorAll('input[placeholder],input[aria-label]')).find(input => /验证码/.test((input.placeholder || '') + (input.getAttribute('aria-label') || '')) && visible(input));
    if (captcha) throw fail('auth', '网站要求验证码，请手动完成验证后继续监测。');
    if (/非法访问|拒绝访问/.test(notices)) throw fail('auth', '教学信息服务网拒绝了本次查询，已停止读取。');
    if (/请勿频繁|操作过于频繁|访问过于频繁|请求过于频繁|toomanyrequests/i.test(loginText)) {
      throw fail('rate_limit', '网站提示查询过于频繁。请在监测页查看提示，程序会降低频率。');
    }
    if (/系统正在维护|系统维护中|系统暂不可用|服务暂不可用/.test(loginText) || /稍后再试/.test(notices)) {
      throw fail('network', '学校系统暂不可用，请稍后重新检查。');
    }
    // A closed window is a normal response, even when identity fields are absent.
    if (pageRole() === 'selection' && /当前不属于选课阶段/.test((notices + pageText).replace(/\s/g, ''))) {
      throw fail('outside_period', '当前不在选课阶段');
    }
    if (!pageRole()) throw fail('auth', '监测页已离开课程页面，请检查登录。');
  }
  function checkOperation(operation) {
    if (operation?.cancelled || operation?.finished || (operation?.managed && activeOperation !== operation)) throw fail('busy', '本轮查询已取消。');
    if (Number.isFinite(operation?.deadlineAt) && Date.now() >= operation.deadlineAt) throw fail('budget', '本轮读取预算已到，将继续下一轮。');
  }
  // Timers can wake late in background tabs. Recheck the absolute deadline on
  // every resolution, and let cancellation interrupt even a stalled message.
  function bounded(operation, action, until = operation.deadlineAt, timeoutError = () => fail('budget', '本轮读取预算已到，将继续下一轮。')) {
    return new Promise((resolve, reject) => {
      let settled = false, timer;
      const finish = (error, value) => {
        if (settled) return;
        settled = true; clearTimeout(timer); wakeups.delete(check);
        if (error) reject(error); else resolve(value);
      };
      const check = () => {
        try { checkOperation(operation); if (Number.isFinite(until) && Date.now() >= until) throw timeoutError(); }
        catch (error) { finish(error); }
      };
      wakeups.add(check);
      check();
      if (settled) return;
      if (Number.isFinite(until)) timer = setTimeout(check, Math.max(0, until - Date.now()));
      Promise.resolve().then(() => {
        check();
        if (settled) return;
        return action();
      }).then(value => { check(); if (!settled) finish(null, value); }, error => { check(); if (!settled) finish(error); });
    });
  }
  async function runtimeRequest(operation, message) {
    try { return await bounded(operation, () => chrome.runtime.sendMessage({...message, opId: operation.id})); }
    catch (error) {
      if (error.kind) throw error;
      throw fail('network', '监测页与浏览器扩展的通信中断，请检查专用监测页。');
    }
  }
  async function setStep(operation, category, step) {
    checkPage(operation);
    operation.scanStatus = {category: category?.label || '', step, ...operation.progress};
    if (operation.compact && (step === 'publish' || step === 'details')) return;
    const answer = await runtimeRequest(operation, {type: 'watch_scan_status', scanStatus: operation.scanStatus});
    if (!answer?.ok) throw fail(answer?.kind || 'network', answer?.message || '无法报告本轮查询状态。');
  }
  function count(value, positive = false) {
    const raw = text(value);
    if (!/^\d{1,6}$/.test(raw)) return null;
    const number = Number(raw);
    if (!Number.isSafeInteger(number) || (positive && number <= 0)) return null;
    return number;
  }
  function setInput(input, value) {
    if (!input || input.tagName !== 'INPUT' || input.type === 'hidden') throw fail('dom', '无法找到可见的课程查询输入框。');
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(input, value);
    input.dispatchEvent(new Event('input', {bubbles: true}));
    input.dispatchEvent(new Event('change', {bubbles: true}));
  }
  function safeClick(element, intent, operation) {
    checkPage(operation);
    const action = {query: '查询', reset: '重置条件', category: '切换类别', more: '加载更多', details: '展开详情'}[intent] || '未知操作';
    const category = operation?.scanStatus?.category;
    const prefix = `${category ? category + '  ' : ''}${action}控件`;
    const reason = !element ? '不存在' : !element.isConnected ? '已脱离当前页面' : !visible(element) ? '当前不可见'
      : element.disabled ? '已被页面禁用' : element.getAttribute('aria-disabled') === 'true' ? '被页面标为不可操作' : null;
    if (reason) throw fail('dom', `${prefix}${reason}，本次未点击。`);
    const label = clean(element.textContent);
    const allowed = intent === 'query' ? element.matches('button[name="query"]') && label === '查询'
      : intent === 'reset' ? element.matches('button[name="reset"]') && label === '重置条件'
      : intent === 'category' ? element.matches('a[role="tab"][id^="tab_kklx_"]') && label.length > 0
      : intent === 'more' ? element.matches('#more a') && label === '点此查看更多'
      : intent === 'details' ? element.matches('.kc_head a.expand_close') && label === '展开关闭' &&
        element.closest('.kc_head')?.getAttribute('onclick')?.replace(/\s+/g, '') === 'loadJxbxxZzxk(this)'
      : false;
    if (!allowed) throw fail('dom', `${prefix}不在允许范围内，本次未点击。`);
    if (operation) operation.uiPending = true;
    element.click();
  }
  const nativePortal = chrome.runtime.id === 'native-desktop';
  // In Qt, observe only the portal's own completed queries. A list refresh
  // cannot acknowledge a detail click. Never retain URLs or request bodies.
  const finishedQueries = new Map();
  const paths = new Map([
    ['/xsxk/zzxkyzb_cxZzxkYzbDisplay.html', 'category'],
    ['/xsxk/zzxkyzb_cxZzxkYzbPartDisplay.html', 'list'],
    ['/xsxk/zzxkyzbjk_cxJxbWithKchZzxkYzb.html', 'details'],
  ]);
  if (nativePortal && typeof PerformanceObserver !== 'undefined') {
    new PerformanceObserver(list => {
      let changed = false;
      for (const entry of list.getEntries()) {
        const url = new URL(entry.name);
        const kind = paths.get(url.pathname);
        if (kind && url.origin === location.origin) {
          finishedQueries.set(kind, Math.max(finishedQueries.get(kind) ?? -1, entry.startTime));
          changed = true;
        }
      }
      // Qt may throttle polling in an inactive tab. Notify pending waits as
      // soon as the resource finishes, even if the DOM mutation arrived first.
      if (changed) for (const wake of [...wakeups]) wake();
    }).observe({entryTypes: ['resource']});
  }
  async function networkMark(operation, duration = 18000) {
    if (nativePortal) {
      if (typeof PerformanceObserver === 'undefined') throw fail('dom', '无法确认教学信息服务网查询进度。');
      const step = operation.scanStatus.step;
      return {kind: step === 'category' || step === 'details' ? step : 'list', at: performance.now()};
    }
    const reply = await waitFor(operation, async () => {
      const answer = await runtimeRequest(operation, {type: 'watch_network_mark'});
      if (!answer?.ok) throw fail(answer?.kind || 'network', answer?.message || '无法确认监测页归属，请从控制台重新开始。');
      return answer.idle ? answer : null;
    }, '上一项页面查询尚未完成，暂不启动新查询。', duration);
    return reply.marker;
  }
  async function networkStatus(operation, marker) {
    if (nativePortal) return {complete: finishedQueries.get(marker.kind) >= marker.at};
    const reply = await runtimeRequest(operation, {type: 'watch_network_status', marker});
    if (!reply?.ok) throw fail(reply?.kind || 'network', reply?.message || '无法确认本次查询请求已完成。');
    return reply;
  }
  function waitFor(operation, getter, message, duration = 18000) {
    const until = Math.min(operation.deadlineAt ?? Infinity, Date.now() + duration);
    const timeoutMessage = () => typeof message === 'function' ? message() : message;
    return new Promise((resolve, reject) => {
      let settled = false, checking = false, rerun = false;
      let timeout, poll;
      const observer = new MutationObserver(() => check());
      function finish(error, value) {
        if (settled) return;
        settled = true; clearTimeout(timeout); clearInterval(poll); observer.disconnect(); wakeups.delete(check);
        if (error) reject(error); else resolve(value);
      }
      async function check() {
        if (settled) return;
        try {
          checkPage(operation);
          if (Date.now() >= until) throw fail('dom', timeoutMessage());
        } catch (error) { finish(error); return; }
        if (checking) { rerun = true; return; }
        checking = true;
        try {
          checkPage(operation);
          const result = await getter();
          checkPage(operation);
          if (Date.now() >= until) throw fail('dom', timeoutMessage());
          if (result) finish(null, result);
        } catch (error) { finish(error); }
        finally {
          checking = false;
          if (rerun && !settled) { rerun = false; queueMicrotask(check); }
        }
      }
      observer.observe(document.documentElement, {childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['class', 'style', 'disabled', 'aria-disabled', 'readonly']});
      wakeups.add(check);
      timeout = setTimeout(check, Math.max(0, until - Date.now()));
      poll = setInterval(check, nativePortal ? 100 : 1000);
      check();
    });
  }
  function classIdentity(className) {
    const match = className.match(/^\(\d{4}-\d{4}-\d\)-([A-Za-z0-9]{2,20})-(.+)$/);
    return match ? match[1] : null;
  }
  function categories(all) {
    return Array.from(document.querySelectorAll('a[role="tab"][id^="tab_kklx_"]')).filter(visible)
      .filter(tab => all || clean(tab.textContent) === '公共选修课')
      .map(tab => ({id: tab.id, label: text(tab)}));
  }
  function activeCategory(id) { return document.getElementById(id)?.parentElement?.classList.contains('active'); }
  function classId(value) {
    if (typeof value !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(value)) return null;
    return /^[A-Fa-f0-9]{32}$/.test(value) ? value.toLowerCase() : value;
  }
  function courseTitle(panel) { return text(panel?.querySelector('.kcmc a')).slice(0, 90) || '当前课程'; }
  function rowId(row) {
    const id = typeof row.id === 'string' && row.id.startsWith('tr_') ? classId(row.id.slice(3)) : null;
    if (!id) throw fail('dom', `课程“${courseTitle(row.closest('.panel'))}”的教学班标识不受支持：应为 1–128 位字母、数字、下划线或连字符，且以字母或数字开头。`);
    return id;
  }
  function rowsIn(container) {
    const rows = Array.from(container.querySelectorAll('tr.body_tr'));
    // Do not silently drop an unfamiliar ID and claim that this course has no classes.
    for (const row of rows) rowId(row);
    return rows;
  }
  function currentRows() { return rowsIn(document); }
  function moreButton() { return Array.from(document.querySelectorAll('#more a')).find(element => visible(element) && clean(element.textContent) === '点此查看更多' && !element.disabled && element.getAttribute('aria-disabled') !== 'true'); }
  function freshTracker(appendOnly) {
    const previous = new Set(currentRows());
    const changed = new Set();
    const observer = new MutationObserver(mutations => {
      for (const mutation of mutations) {
        const element = mutation.target.nodeType === 1 ? mutation.target : mutation.target.parentElement;
        const countElement = element?.closest('font.jxbrs,td.full,td.rsxx');
        const row = countElement?.closest('tr.body_tr');
        if (row) changed.add(row);
      }
    });
    observer.observe(document.documentElement, {childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['class', 'style']});
    return {rows: () => currentRows().filter(row => !previous.has(row) || (!appendOnly && changed.has(row))), stop: () => observer.disconnect()};
  }
  async function waitFreshList(operation, marker, tracker, category, appendOnly) {
    let emptySince = null;
    return waitFor(operation, async () => {
      const network = await networkStatus(operation, marker);
      if (!network.complete || !activeCategory(category.id)) return null;
      const rows = tracker.rows();
      if (rows.length) return rows; // Counts and details may still be placeholders until each card is expanded.
      if (!appendOnly && currentRows().length === 0 && /该类型无可选课程/.test(document.body?.innerText || '')) {
        if (emptySince === null) emptySince = Date.now();
        if (Date.now() - emptySince >= 200) return {empty: true};
      } else if (appendOnly && !moreButton() && rows.length === 0) {
        if (emptySince === null) emptySince = Date.now();
        if (Date.now() - emptySince >= 200) return {empty: true};
      } else emptySince = null;
      return null;
    }, category.label + ' 未获得本次请求的新选课人数。');
  }
  function displayState(row, selection) {
    const full = row.querySelector('td.full');
    if (visible(full) && clean(full.textContent) === '已满') return 'full';
    const numeric = row.querySelector('td.rsxx');
    if (!visible(numeric)) return 'unknown';
    const match = clean(numeric.textContent).match(/^(\d{1,6})\/(\d{1,6})$/);
    if (!match) return 'unknown';
    const shown = Number(match[1]), shownLimit = Number(match[2]);
    return shown === selection && shownLimit > 0 && shown < shownLimit ? 'numeric' : 'unknown';
  }
  function visibleCapacity(row, state) {
    if (state !== 'numeric') return null;
    const match = clean(row.querySelector('td.rsxx')?.textContent).match(/^(\d{1,6})\/(\d{1,6})$/);
    return match ? Number(match[2]) : null;
  }
  function observedRow(row, category) {
    const id = rowId(row);
    const className = text(row.querySelector('td.jxbmc'));
    const code = classIdentity(className);
    const selection = count(row.querySelector('font.jxbrs'));
    const state = displayState(row, selection);
    const capacity = visibleCapacity(row, state) ?? count(row.querySelector('font.jxbrl'), true);
    return {id, code, className, name: text(row.closest('.panel')?.querySelector('.kcmc a')) || code,
      selection, capacity, displayState: state,
      selectionAt: Date.now() / 1000, category: category.label, categoryId: category.id};
  }
  const COURSE_FIELDS = Object.freeze({teachers: ['jsxmzc', '上课教师'], schedule: ['sksj', '上课时间'],
    location: ['jxdd', '教学地点'], department: ['kkxymc', '开课学院'], campus: ['xqumc', '校区'],
    notes: ['xkbz', '选课备注'], courseType: ['kcxz', '课程性质'], teachingLanguage: ['skfsmc', '授课语言']});
  // The initial portal list has no timetable. Read teaching cells plus any already-loaded
  // seat counts, credits, and details without extra requests.
  function timetableRow(row, category) {
    const className = text(row.querySelector('td.jxbmc'));
    const code = classIdentity(className);
    const name = text(row.closest('.panel')?.querySelector('.kcmc a'));
    const cells = ['jsxmzc', 'sksj', 'jxdd'].map(key => row.querySelector('td.' + key));
    const [teachers, schedule, location] = cells.map(cell => String(cell?.innerText ?? cell?.textContent ?? '').trim());
    const selection = count(row.querySelector('font.jxbrs'));
    const state = displayState(row, selection);
    const capacity = count(row.querySelector('font.jxbrl'), true) ?? visibleCapacity(row, state);
    const creditsText = text(row.querySelector('td.jxbxf'));
    const credits = /^\d+(?:\.\d+)?$/.test(creditsText) ? Number(creditsText) : null;
    const extra = {}, detailFields = {};
    for (const [key, [selector, label]] of Object.entries(COURSE_FIELDS)) {
      if (['teachers', 'schedule', 'location'].includes(key)) continue;
      const cell = row.querySelector('td.' + selector);
      const val = String(cell?.innerText ?? cell?.textContent ?? '').trim().slice(0, 4000);
      extra[key] = ['undefined', 'null'].includes(val) ? '' : val;
      if (extra[key]) detailFields[label] = extra[key];
    }
    const observedAt = Date.now() / 1000;
    return {id: rowId(row), code, name, className, teachers, schedule, location,
      ...extra, credits, selection, capacity, displayState: state, detailFields,
      categoryIds: [category.id], categoryLabels: [category.label], observedAt,
      detailsComplete: !!code && !!name && visible(row) && cells.every(Boolean) &&
        ![teachers,schedule,location].some(value => /^(undefined|null)$/.test(value))};
  }
  function courseRow(row, category) {
    const observation = observedRow(row, category);
    const result = {...observation, categoryIds: [category.id], categoryLabels: [category.label],
      observedAt: observation.selectionAt, detailFields: {}};
    for (const [key, [selector, label]] of Object.entries(COURSE_FIELDS)) {
      const cell = row.querySelector('td.' + selector);
      // Text-only course fields are deliberate: never serialize the row or hidden operation tokens.
      result[key] = String(cell?.innerText ?? cell?.textContent ?? '').trim().slice(0, 4000);
      result.detailFields[label] = result[key];
    }
    const credits = text(row.querySelector('td.jxbxf'));
    result.credits = /^\d+(?:\.\d+)?$/.test(credits) ? Number(credits) : null;
    result.capacity = count(row.querySelector('font.jxbrl'), true);
    result.detailsComplete = !!observation.code && visible(row) && !!row.querySelector('td.jsxmzc') &&
      !!row.querySelector('td.sksj') && !['undefined', 'null'].includes(result.teachers) && !['undefined', 'null'].includes(result.schedule);
    result.detailFields['教学班'] = result.className;
    result.detailFields['已选/容量'] = observation.displayState === 'full' ? '已满' : observation.displayState === 'numeric' ? `${observation.selection}/${observation.capacity}` : '未能确认';
    result.detailFields['学分'] = result.credits === null ? '' : String(result.credits);
    // Every documented human-readable field is retained, including explicitly blank optional fields.
    for (const [selector, label] of [['jsxm', '教师姓名'], ['jszc', '教师职称'], ['jxbzb', '教学班补充字段（jxbzb）'], ['zjxbxx', '子教学班信息']]) {
      const value = text(row.querySelector('td.' + selector));
      if (value && !['undefined', 'null'].includes(value)) result.detailFields[label] = value.slice(0, 4000);
    }
    return result;
  }
  async function accountDigest(account) {
    const input = new TextEncoder().encode(JSON.stringify(['sjtu-account',account]));
    const bytes = await crypto.subtle.digest('SHA-256',input);
    return Array.from(new Uint8Array(bytes), b=>b.toString(16).padStart(2,'0')).join('');
  }
  async function closedIdentity() {
    if(pageRole()!=='selection')return null;
    const get=id=>String(document.getElementById(id)?.value||'').trim();
    const student=(document.body?.innerText||'').match(/(?:^|\s)学号\s*[:：]\s*(\d{7,20})(?!\d)/);
    const account=[get('xh_id'),get('xh'),student?.[1]||''].find(v=>/^[a-zA-Z0-9_-]{7,64}$/.test(v)&&!/^(0+|undefined|-+)$/i.test(v));
    if(!account)return null;
    const term=(document.body?.innerText||'').match(/(\d{4}-\d{4})\s*学年\s*([123])\s*学期/);
    return {accountKey:await accountDigest(account),accountLabel:account.slice(0,3)+'*****'+account.slice(-3),
      term:term?term[1]+'-'+term[2]:''};
  }
  async function readContext(operation) {
    checkPage(operation);
    const value = id => String(document.getElementById(id)?.value || '').trim();
    const usable = raw => /^(?:null|undefined|0+|-+|加载中[.…]*)$/i.test(raw) ? '' : raw;
    const account = usable(value('xh_id')) || usable(value('xh'));
    const body = (Array.from(document.querySelectorAll('h5')).map(e=>e.textContent).find(t=>/学年/.test(t)) || document.body?.innerText || '').replace(/\s+/g,' ');
    const termMatch = body.match(/(\d{4}-\d{4})\s*学年\s*([123])\s*学期/);
    const roundMatch = body.match(/学期\s*([^（）\n]{1,40}?)\s*[（(]选课时间[：:]/);
    // Only pass the two official wall-clock values, never the surrounding page text.
    const windowMatch = body.match(/选课时间\s*[：:]\s*(\d{4}-\d\d?-\d\d?\s+\d\d?:\d\d(?::\d\d)?)\s*[-–—至~]\s*(\d{4}-\d\d?-\d\d?\s+\d\d?:\d\d(?::\d\d)?)/);
    const period = windowMatch ? {startsAt:windowMatch[1],endsAt:windowMatch[2]} : {};
    const term = termMatch ? `${termMatch[1]}-${termMatch[2]}` : '';
    const round = usable(roundMatch?.[1]?.trim() || value('xkzgmc'));
    if (!account || !term || !round) throw fail('identity', '学校页面信息尚未就绪：缺少'+[!account?'账号标识':'',!term?'选课学期':'',!round?'选课阶段':''].filter(Boolean).join('、')+'。请点击连接学校，待页面加载后检查连接。');
    async function roundDigest(label) {
      const input = new TextEncoder().encode(JSON.stringify([account, term, label]));
      const hash = await bounded(operation, () => crypto.subtle.digest('SHA-256', input));
      return Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, '0')).join('');
    }
    const key = await roundDigest(round);
    const proof = operation.previousRound && operation.previousRound !== round
      ? {previousRoundKey: await roundDigest(operation.previousRound)} : {};
    return {key, term, round, ...period, ...proof, accountKey: await accountDigest(account), accountLabel: account.length > 6 ? account.slice(0,3) + '*****' + account.slice(-3) : '****'};
  }
  function catalogSignature(choices) {
    const entries = choices.map(({id,label}) => {
      const tab = document.getElementById(id);
      return [id,label,tab?.getAttribute('onclick') || ''];
    });
    return JSON.stringify(entries.sort((a,b)=>a[0].localeCompare(b[0])));
  }
  async function readyContext(operation, requireTabs = false, stabilize = false) {
    let previous = null;
    const until=Math.min(operation.deadlineAt,Date.now()+8000);
    while(true){
      try{
        const context = await readContext(operation);
        if (!requireTabs) return context;
        // The portal may render identity fields before mounting the tabs.
        // Share one deadline and never issue a request while waiting for DOM.
        const choices = categories(true);
        if (!choices.length) throw fail('identity','学校页面尚未显示选课类别，请等待加载后检查连接。');
        if (stabilize) {
          // The portal can mount a visible tab before wiring its query arguments.
          if (choices.some(({id})=>!document.getElementById(id)?.getAttribute('onclick')?.trim()))
            throw fail('identity','学校页面尚未显示选课类别，请等待加载后检查连接。');
          const signature = JSON.stringify([context.key, catalogSignature(choices)]);
          if (signature !== previous) {
            previous = signature;
            if (Date.now() >= until) throw fail('context','更新期间课程类别发生变化，已保留队列。请重新更新课程列表。');
            await bounded(operation,()=>new Promise(resolve=>setTimeout(resolve,300)));
            continue;
          }
        }
        return {context, choices};
      }catch(error){
        previous = null;
        if(error.kind!=='identity'||Date.now()>=until)throw error;
        await bounded(operation,()=>new Promise(resolve=>setTimeout(resolve,300)));
      }
    }
  }
  async function checkSession(operation) {
    const {context, choices}=await readyContext(operation,true,true);
    operation.context=context;
    const signature=catalogSignature(choices);
    const tab=document.getElementById(choices[0].id),base=SJTUQueryContext.snapshot(document),args=SJTUQueryContext.categoryArgs(tab);
    const controller=new AbortController(),wake=()=>{try{checkOperation(operation);}catch{controller.abort();}};
    wakeups.add(wake);
    const timer=setTimeout(()=>controller.abort(),Math.max(0,operation.deadlineAt-Date.now()));
    try{
      const raw=await SJTUQueryTransport.request('category',SJTUQueryContext.display(base,args),{signal:controller.signal});
      const template=document.createElement('template');template.innerHTML=raw;
      SJTUQueryContext.combine(base,args,SJTUQueryContext.snapshot(template.content));
      await assertContext(operation);
      if (catalogSignature(categories(true)) !== signature)
        throw fail('context','检查期间选课类别发生变化，请等待页面稳定后重新检查。');
      return {context:operation.context,observations:[],errors:[],scope:{categories:[],rowsSeen:0,partial:false},completionReason:'complete'};
    }finally{clearTimeout(timer);wakeups.delete(wake);controller.abort();}
  }
  async function assertContext(operation) {
    if (!operation.context) return;
    const current = await readContext(operation);
    if (current.key !== operation.context.key) throw fail('context', '学校账号、学期或轮次已改变，请重新同步个人课程目录。');
  }
  // Snapshot each timetable while its panel is still expanded. Keep the first
  // result immediate, then coalesce fast cards across the local Qt bridge.
  // No extra network requests. Advance the resume cursor only on acknowledgement.
  function timetableBuffer(commit, acknowledge) {
    let cards=[], items=[], last=0;
    async function flush(){
      if(!cards.length)return;
      await commit(items,cards.length);
      for(const card of cards)acknowledge(card);
      cards=[];items=[];last=Date.now();
    }
    async function add(card, records){
      cards.push(card);items.push(...records);
      if(!last || cards.length>=6 || items.length>=16 || Date.now()-last>=650)await flush();
    }
    return {add,flush};
  }
  async function publishRows(operation, rows, category, tally, batchScope, snapshots=false) {
    await setStep(operation, category, 'publish');
    await assertContext(operation);
    const observations = [], courses = [];
    for (const row of rows) {
      if (operation.compact) {
        const item = snapshots ? row : timetableRow(row, category);
        if (!item.detailsComplete) throw fail('dom', '课表信息未就绪。');
        tally.seen.add(item.id);
        courses.push(item);
        continue;
      }
      const observation = observedRow(row, category);
      tally.seen.add(observation.id);
      if (!observation.code) throw fail('dom', '教学班标识缺失，无法确认本分类目录完整。');
      if (operation.mode === 'catalog') {
        const course = courseRow(row, category);
        if (!course.detailsComplete) throw fail('dom', '课程详情尚未完整加载，已暂停本分类读取。');
        courses.push(course);
      } else if (!operation.targetIds || operation.targetIds.has(observation.id)) {
        observations.push(observation);
      }
    }
    tally.categories.add(category.label);
    const catalog = operation.mode === 'catalog' ? {categories: catalogRun.categories, courses: [], completedCategoryIds: [...catalogRun.completed], complete: false} : undefined;
    const data = catalog ? courses : observations;
    const chunks = []; let chunk = [], bytes = 0;
    for (const item of data) {
      const size = new TextEncoder().encode(JSON.stringify(item)).length;
      if (size > 450000) throw fail('dom', '单个课程详情超过安全读取大小。');
      if (chunk.length && (chunk.length >= 20 || bytes + size > 450000)) { chunks.push(chunk); chunk = []; bytes = 0; }
      chunk.push(item); bytes += size;
    }
    if (chunk.length || !chunks.length) chunks.push(chunk);
    for (const part of chunks) {
      const answer = await runtimeRequest(operation, {type: 'watch_batch', observations: catalog ? [] : part, scope: batchScope(), context: operation.context,
        ...(catalog ? {catalog: {...catalog, courses: part}} : {}), scanStatus: operation.scanStatus});
      if (!answer?.ok) throw fail(answer?.kind || 'network', answer?.message || '本机程序未接收本批读数。');
    }
    // A partially published card must be queried again: its remaining DOM counts
    // cannot receive a fresh timestamp in the next sample without a fresh read.
    operation.uiPending = false;
  }
  function currentPanels() {
    return [...new Set(Array.from(document.querySelectorAll('.kc_head')).map(header => header.closest('.panel')).filter(Boolean))];
  }
  function panelRows(panel) { return rowsIn(panel); }
  function panelRoster(panel) {
    return rowsRoster(panelRows(panel));
  }
  function rowsRoster(rows) {
    const names = rows.map(row => text(row.querySelector('td.jxbmc')));
    // Only reuse within this catalog run, and only with a complete, unchanged
    // visible-list roster. Provisional/ambiguous rosters must be expanded again.
    return names.length && names.every(classIdentity) && new Set(names).size === names.length ? JSON.stringify(names.sort()) : null;
  }
  function panelKey(panel) { return panel.querySelector('.kcmc')?.id || ''; }
  function currentPanel(category, key, allowMissing = false) {
    if (!activeCategory(category.id)) throw fail('dom', '读取期间课程分类已改变，本次详情不会采用。');
    if (!key) throw fail('dom', '课程卡片缺少稳定课程标识，无法确认详情归属。');
    const matches = currentPanels().filter(panel => panelKey(panel) === key);
    if (matches.length > 1) throw fail('dom', '同一课程标识对应多张卡片，无法确认详情归属。');
    if (!matches.length && !allowMissing) throw fail('dom', '当前分类中找不到对应课程卡片，需重新查询。');
    return matches[0] || null;
  }
  function detailDiagnostic(category, key, title, originalPanel) {
    const prefix = `${category.label.slice(0, 40)}  课程“${title.slice(0, 60)}”详情未就绪`;
    let panel;
    try { panel = currentPanel(category, key, true); }
    catch (error) { return `${prefix}：${error.message}`; }
    if (!panel) return `${prefix}：${originalPanel.isConnected === false ? '原卡片已被替换，' : ''}当前分类中尚无对应卡片。`;
    const link = panel.querySelector('.kc_head a.expand_close');
    const body = panel.querySelector('.panel-body');
    const marker = link?.classList.contains('close1') ? 'close1（展开）' : link?.classList.contains('expand1') ? 'expand1（折叠）' : '未知';
    const state = `标记 ${marker}；详情容器 ${body ? getComputedStyle(body).display : '不存在'}`;
    const rows = Array.from(panel.querySelectorAll('tr.body_tr'));
    if (!rows.length) return `${prefix}：${state}；当前有 0 个教学班行。`;
    const problems = new Set();
    for (const row of rows) {
      if (!visible(row)) problems.add(row.isConnected === false ? '教学班行已脱离页面' : '教学班行不可见');
      if (!classIdentity(text(row.querySelector('td.jxbmc')))) problems.add('教学班名称格式未识别');
      for (const [selector, label] of [['jsxmzc', '教师'], ['sksj', '时间']]) {
        const cell = row.querySelector('td.' + selector);
        if (!cell) problems.add(`缺少${label}字段`);
        else if (['undefined', 'null'].includes(String(cell.innerText ?? cell.textContent ?? '').trim())) problems.add(`${label}字段未加载`);
      }
    }
    return `${prefix}：${state}；当前有 ${rows.length} 个教学班行；${[...problems].join('、') || '本次查询未在时限内完成确认'}。`;
  }
  async function expandDetails(operation, panel, category) {
    const key = panelKey(panel), title = courseTitle(panel);
    const originalPanel = panel;
    const detailUntil = Math.min(operation.deadlineAt ?? Infinity, Date.now() + 18000);
    const timeoutError = () => fail('dom', detailDiagnostic(category, key, title, originalPanel));
    const remaining = () => {
      checkPage(operation);
      if (Date.now() >= detailUntil) throw timeoutError();
      return detailUntil - Date.now();
    };
    const mark = () => bounded(operation, () => networkMark(operation, remaining()), detailUntil, timeoutError);
    const readyRows = (current, requireCapacity = false) => {
      const rows = panelRows(current);
      return rows.length && rows.every(row => visible(row) && (operation.compact ? timetableRow(row, category) : courseRow(row, category)).detailsComplete &&
        (operation.compact || !requireCapacity || count(row.querySelector('font.jxbrl'), true) !== null)) ? rows : null;
    };
    const collapsed = current => {
      const link = current.querySelector('.kc_head a.expand_close');
      const body = current.querySelector('.panel-body');
      const rows = panelRows(current);
      return !!link && visible(link) && link.classList.contains('expand1') && !link.classList.contains('close1') &&
        !!body && body.isConnected && getComputedStyle(body).display === 'none' && rows.length > 0 && rows.every(row => !visible(row));
    };
    await bounded(operation, () => setStep(operation, category, 'details'), detailUntil, timeoutError);
    remaining();
    panel = currentPanel(category, key);
    let rows = readyRows(panel, true);
    if (rows) return rows;
    let link = panel.querySelector('.kc_head a.expand_close');
    // close1 is the school's expanded marker. Do not collapse an already expanded, incomplete card.
    if (!link?.classList.contains('close1')) {
      const marker = await mark();
      // The first card can auto-expand while the network becomes idle. Recheck
      // the live card and its state after that await; an earlier decision could
      // click a detached link or collapse the newly expanded card.
      panel = currentPanel(category, key);
      rows = readyRows(panel, true);
      if (rows) return rows;
      link = panel.querySelector('.kc_head a.expand_close');
      if (!link?.classList.contains('close1')) {
        remaining();
        safeClick(link, 'details', operation);
        await waitFor(operation, async () => (await networkStatus(operation, marker)).complete,
          () => detailDiagnostic(category, key, title, originalPanel), remaining());
      }
    }
    let collapsedSince = null, reopened = false;
    while (true) {
      const result = await waitFor(operation, () => {
        // This getter only observes. A timed-out asynchronous wait must never
        // leave behind a click that can run after another course has started.
        const current = currentPanel(category, key, true);
        if (!current) { collapsedSince = null; return null; }
        const rows = readyRows(current);
        if (rows) return {rows};
        if (!collapsed(current)) { collapsedSince = null; return null; }
        if (collapsedSince === null) collapsedSince = Date.now();
        return Date.now() - collapsedSince >= 800 ? {collapsed: true} : null;
      }, () => detailDiagnostic(category, key, title, originalPanel), remaining());
      if (result.rows) return result.rows;
      if (reopened) throw fail('dom', detailDiagnostic(category, key, title, originalPanel) + ' 已补展开一次，不再重复点击。');
      await mark();
      remaining();
      panel = currentPanel(category, key);
      rows = readyRows(panel);
      if (rows) return rows;
      if (collapsed(panel)) {
        remaining();
        reopened = true;
        safeClick(panel.querySelector('.kc_head a.expand_close'), 'details', operation);
        // Restoring the visibility of details already queried in this sample
        // may use no new request. It cannot restart the shared 18-second budget.
      }
      collapsedSince = null;
    }
  }
  async function startCategory(operation, category, keyword = '') {
    await setStep(operation, category, 'category');
    if (!activeCategory(category.id)) {
      const readyAt = lastCategorySwitch + 5100;
      if (Date.now() < readyAt) await bounded(operation, () => new Promise(resolve => setTimeout(resolve, Math.max(1, readyAt - Date.now()))));
      const marker = await networkMark(operation);
      if (!activeCategory(category.id)) {
        safeClick(document.getElementById(category.id), 'category', operation);
        lastCategorySwitch = Date.now();
        await waitFor(operation, async () => activeCategory(category.id) && (await networkStatus(operation, marker)).complete, '课程分类未完成切换。');
      }
    }
    await setStep(operation, category, 'reset');
    await networkMark(operation);
    const reset = await waitFor(operation, () => Array.from(document.querySelectorAll('button[name="reset"]')).find(element => inputReady(element)), '重置条件按钮未就绪。');
    safeClick(reset, 'reset', operation);
    const input = await waitFor(operation, () => Array.from(document.querySelectorAll('input[name="searchInput"]')).find(inputReady), '重置后搜索框尚未就绪。');
    checkPage(operation);
    setInput(input, keyword);
    await setStep(operation, category, 'query');
    await waitFor(operation, () => Array.from(document.querySelectorAll('button[name="query"]')).some(queryReady), '查询按钮仍在冷却，暂未恢复可操作状态。');
    const marker = await networkMark(operation);
    await waitFor(operation, () => Array.from(document.querySelectorAll('button[name="query"]')).some(queryReady) &&
      Array.from(document.querySelectorAll('input[name="searchInput"]')).some(inputReady), '查询控件在等待页面请求后仍未恢复可操作状态。');
    const currentInput = Array.from(document.querySelectorAll('input[name="searchInput"]')).find(inputReady);
    if (!currentInput) throw fail('dom', '查询前未找到可操作的课程关键词输入框，本次未点击。');
    if (currentInput.value !== keyword) setInput(currentInput, keyword);
    const queryControls = Array.from(document.querySelectorAll('button[name="query"]'));
    const query = queryControls.find(queryReady) || queryControls.find(visible) || queryControls[0];
    const tracker = freshTracker(false);
    try {
      safeClick(query, 'query', operation);
      const result = await waitFreshList(operation, marker, tracker, category, false);
      return result.empty ? [] : result;
    } finally { tracker.stop(); }
  }
  async function appendCategory(operation, category) {
    await setStep(operation, category, 'more');
    if (!moreButton()) return null;
    const marker = await networkMark(operation);
    const more = moreButton() || Array.from(document.querySelectorAll('#more a')).find(element => clean(element.textContent) === '点此查看更多');
    const tracker = freshTracker(true);
    try {
      safeClick(more, 'more', operation);
      const result = await waitFreshList(operation, marker, tracker, category, true);
      if (operation.compact) operation.uiPending = false;
      return result.empty ? [] : result;
    } finally { tracker.stop(); }
  }
  function buildTasks(config, choices) {
    if (config.mode === 'catalog') return choices.map(category => ({category, keyword: '', targetIds: null, key: category.id}));
    const selectedCategories = new Set(config.targets?.categoryIds || []);
    const selectedClasses = new Set((config.targets?.classIds || []).map(classId));
    const available = new Map(choices.map(category => [category.id, category]));
    if ([...selectedCategories].some(id => !available.has(id))) throw fail('context', '目标课程分类已变化，请重新同步目录。');
    const tasks = choices.filter(category => selectedCategories.has(category.id)).map(category => ({category, keyword: '', targetIds: null, key: category.id}));
    const groups = new Map();
    for (const course of config.targetCourses || []) {
      const id=classId(course.id);
      if (!id || !selectedClasses.has(id) || course.categoryIds.some(c=>selectedCategories.has(c))) continue;
      if (!groups.has(course.code)) groups.set(course.code, []);
      groups.get(course.code).push({...course,id});
    }
    for (const [code, rows] of groups) {
      const remaining=new Map(rows.map(r=>[r.id,r]));
      while(remaining.size) {
        let best=null,members=[];
        for(const category of choices) {
          const covered=[...remaining.values()].filter(r=>r.categoryIds.includes(category.id));
          if(covered.length>members.length){best=category;members=covered;}
        }
        if(!best)throw fail('context','目标教学班所属分类已不可见，请重新同步目录。');
        tasks.push({category:best,keyword:code,targetIds:new Set(members.map(r=>r.id)),key:best.id+':'+code});
        for(const row of members)remaining.delete(row.id);
      }
    }
    if (!tasks.length) throw fail('dom', '请先选择需要监测的课程类别或教学班。');
    return tasks;
  }
  async function scanSelection(operation, config) {
    const budget = Math.min(150000, Math.max(10000, (config.sampleTimeoutSeconds || 180) * 1000 - 30000));
    operation.deadlineAt = Math.min(operation.deadlineAt ?? Infinity, Date.now() + budget);
    operation.mode = config.mode;
    operation.compact = nativePortal && config.mode === 'catalog';
    // Yield between cards while the bridge is still responsive. The next
    // sample keeps the same run, document, category, and acknowledged cursor.
    const yieldAt = Date.now() + Math.min(60000, budget * 0.7);
    const tally = {seen: new Set(), categories: new Set(), partial: false, errors: []};
    const batchScope = () => ({categories: [...tally.categories], rowsSeen: tally.seen.size, enrolledExcluded: 0, partial: true});
    let completionReason = 'complete', exhausted = false, tasks = [];
    try {
      operation.context = await readyContext(operation);
      if (config.expectedContextKey && config.expectedContextKey !== operation.context.key) throw fail('context', '当前学校账号、学期或轮次与课程目录不同，请重新同步。');
      const choices = await waitFor(operation, () => { const list = categories(true); return list.length ? list : null; }, '未找到可访问的课程分类。');
      tasks = buildTasks(config, choices);
      if (config.mode === 'catalog') {
        if (!config.catalogRunId) throw fail('dom', '目录同步缺少本次任务标识。');
        if (!catalogRun || catalogRun.id !== config.catalogRunId || catalogRun.contextKey !== operation.context.key) {
          catalogRun = {id: config.catalogRunId, contextKey: operation.context.key, categories: choices, completed: new Set(), readCards: new Map(), nextTaskKey: null};
          continuation = null; categoryCursor = 0;
        } else if (JSON.stringify(catalogRun.categories) !== JSON.stringify(choices)) {
          throw fail('context', '同步期间课程分类发生变化，请重新读取目录。');
        }
        tasks = tasks.filter(task => !catalogRun.completed.has(task.category.id));
        // Completed categories are removed between samples, so an array index is
        // not a durable cursor. Resume the interrupted/next task by category key.
        categoryCursor = Math.max(0, tasks.findIndex(task => task.key === catalogRun.nextTaskKey));
      } else {
        const key = JSON.stringify([operation.context.key, config.monitorRunId || '', tasks.map(task => [task.key, task.targetIds ? [...task.targetIds] : null])]);
        if (key !== monitorPlanKey) { monitorPlanKey = key; monitorCompletedTasks = new Set(); continuation = null; categoryCursor = 0; }
      }
      if (tasks.length) categoryCursor %= tasks.length;
      const cycleStart = categoryCursor;
      for (let visited = 0; visited < tasks.length; visited++) {
        checkPage(operation);
        const index = (cycleStart + visited) % tasks.length;
        const task = tasks[index], category = task.category;
        if (config.mode === 'catalog') catalogRun.nextTaskKey = task.key;
        if (config.mode === 'catalog' && !catalogRun.readCards.has(task.key)) catalogRun.readCards.set(task.key, new Map());
        const readCards = config.mode === 'catalog' ? catalogRun.readCards.get(task.key) : null;
        operation.targetIds = task.targetIds;
        operation.progress = null;
        try {
          // A fresh list query invalidates continuation. Only our acknowledged
          // detail reads may rebind the anchor after replacing a course card.
          const resume = continuation?.key === task.key && activeCategory(category.id) && currentPanels().includes(continuation.anchor);
          if (!resume) {
            continuation = null;
            await startCategory(operation, category, task.keyword);
            const anchor = currentPanels()[0];
            continuation = {key: task.key, anchor, anchorKey: anchor ? panelKey(anchor) : null, done: new Set()};
          }
          if (operation.compact) {
            operation.uiPending = false;
            // Count the complete category, never use a page size as the total.
            while (moreButton()) {
              if (Date.now() >= yieldAt) throw fail('budget', '继续统计课程。');
              const before = currentPanels().length;
              await appendCategory(operation, category);
              operation.uiPending = false;
              if (moreButton() && currentPanels().length <= before)
                throw fail('dom', '课程分页没有增加，不能确认课程总数。');
            }
            operation.progress = {read: continuation.done.size, total: currentPanels().length};
            await setStep(operation, category, 'query');
          }
          const buffer = operation.compact && timetableBuffer(async (records,count)=>{
            operation.progress.read = continuation.done.size + count;
            await publishRows(operation,records,category,tally,batchScope,true);
          },({key,roster})=>{
            continuation.done.add(key);
            if(roster)readCards.set(key,roster);
          });
          while (true) {
            const panels = currentPanels();
            if (currentRows().some(row => !panels.includes(row.closest('.panel')))) throw fail('dom', '课程列表与详情卡片结构不匹配，不能确认目录完整。');
            const keys = panels.map(panelKey);
            if (new Set(keys).size !== keys.length) throw fail('dom', '课程列表中有重复课程标识，无法确认详情归属。');
            for (const key of keys) {
              if (!key) throw fail('dom', '课程卡片缺少稳定标识，目录完整性无法核验。');
              if (continuation.done.has(key)) continue;
              if (operation.compact && Date.now() >= yieldAt) {
                await buffer.flush();
                throw fail('budget', '继续读取课表。');
              }
              const panel = currentPanel(category, key);
              const roster = readCards ? panelRoster(panel) : null;
              if (roster && readCards.get(key) === roster) {
                continuation.done.add(key);
                if (operation.compact) operation.progress.read = continuation.done.size;
                continue;
              }
              // Point targets may share a course query; expand and publish only cards matching the course code.
              if (task.targetIds) {
                const headerRaw = clean(panel.querySelector('.kcmc')?.textContent).replace(/（/g, '(').replace(/）/g, ')');
                const codeEsc = task.keyword.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
                const headerHit = new RegExp('(^|[^A-Za-z0-9])' + codeEsc + '([^A-Za-z0-9]|$)', 'i').test(headerRaw);
                const rowHit = panelRows(panel).some(row => classIdentity(text(row.querySelector('td.jxbmc'))) === task.keyword);
                if (!rowHit && !headerHit) { continuation.done.add(key); continue; }
              }
              const rows = await expandDetails(operation, panel, category);
              const verifiedRoster = readCards ? rowsRoster(rows) : null;
              if (buffer) {
                const records = rows.map(row=>timetableRow(row,category));
                if(records.some(item=>!item.detailsComplete))throw fail('dom','课表信息未就绪。');
                await buffer.add({key,roster:verifiedRoster},records);
              } else {
                await publishRows(operation, rows, category, tally, batchScope);
                continuation.done.add(key);
                if (verifiedRoster) readCards.set(key, verifiedRoster);
              }
              if (!operation.compact || !continuation.anchor?.isConnected || panelKey(continuation.anchor)!==continuation.anchorKey)
                continuation.anchor = currentPanel(category, continuation.anchorKey);
            }
            if(buffer)await buffer.flush();
            if (!moreButton()) break;
            await appendCategory(operation, category);
          }
          if (config.mode === 'catalog') {
            catalogRun.completed.add(category.id);
            await publishRows(operation, [], category, tally, batchScope);
            catalogRun.nextTaskKey = tasks[(index + 1) % tasks.length].key;
          } else {
            monitorCompletedTasks.add(task.key);
          }
          continuation = null;
          if (config.mode === 'availability' && monitorCompletedTasks.size === tasks.length) {
            // A broad sweep can span many bounded samples. Complete it once
            // every task has succeeded, so identity refresh never starves.
            monitorCompletedTasks.clear();
            exhausted = true;
            categoryCursor = (index + 1) % tasks.length;
            break;
          }
        } catch (error) {
          if (error.kind === 'budget') { completionReason = 'budget'; categoryCursor = index; break; }
          tally.partial = true;
          tally.errors.push({id: category.id, kind: error.kind || 'dom', message: String(error.message).slice(0, 250)});
          continuation = null;
          // A malformed course must not prevent other catalog categories from being read.
          // It stays incomplete and is retried after this sweep; session/network failures stop here.
          categoryCursor = index;
          if (config.mode === 'catalog' && (!error.kind || error.kind === 'dom')) {
            catalogRun.nextTaskKey = tasks[(index + 1) % tasks.length].key;
            continue;
          }
          break;
        }
        if (visited === tasks.length - 1) { exhausted = true; categoryCursor = 0; }
      }
      if (!tasks.length) exhausted = true;
    } catch (error) {
      if (error.kind !== 'budget') throw error;
      completionReason = 'budget';
    }
    // An unfinished UI action has no acknowledged freshness proof; requery that category on resume.
    if (operation.uiPending) continuation = null;
    if (exhausted) operation.scanStatus = {category: operation.scanStatus?.category || '', step: 'finish'};
    const catalog = operation.mode === 'catalog' && catalogRun ? {categories: catalogRun.categories, courses: [],
      completedCategoryIds: [...catalogRun.completed], complete: exhausted && catalogRun.completed.size === catalogRun.categories.length && !tally.errors.length} : undefined;
    return {observations: [], errors: tally.errors, scope: {...batchScope(), partial: tally.partial || !exhausted},
      context: operation.context, ...(catalog ? {catalog} : {}), scanStatus: operation.scanStatus, completionReason};
  }

  let responseRun = null, monitorScope = null;
  let lastReadAt = 0;
  async function scanResponses(operation, config) {
    operation.mode = config.mode;
    const catalog = config.mode === 'catalog';
    const {context,choices} = await readyContext(operation,true,catalog);
    operation.context = context;
    if (config.expectedContextKey && operation.context.key !== config.expectedContextKey) throw fail('context', '学校账号、学期或轮次已改变，请重新读取目录。');
    const tasks = buildTasks(config, choices);
    const selected = tasks.map(t=>({...t.category, taskKey:t.key, keyword:t.keyword}));
    const taskTargets = new Map(tasks.map(task=>[task.key,task.targetIds]));
    const runId = catalog ? config.catalogRunId : config.monitorRunId;
    if (!runId) throw fail('context', '缺少本次读取任务标识。');
    // Keep query arguments inside the reader. Ignore unrelated tabs during monitoring.
    const watched = new Set(selected.map(item=>item.id));
    const signatureFor = tabs => catalogSignature(catalog ? tabs : tabs.filter(tab=>watched.has(tab.id)));
    const signature = signatureFor(choices);
    const changed = () => fail('context', catalog
      ? '更新期间课程类别发生变化，已保留队列。请重新更新课程列表。'
      : '监测期间目标课程类别发生变化，已暂停查询。请重新连接学校并更新课程列表。');
    const assertScope = () => {
      if (signatureFor(categories(true)) !== signature) throw changed();
    };
    if (catalog) {
      if (responseRun?.runId === runId && responseRun.signature !== signature) throw changed();
    } else {
      if (monitorScope?.runId === runId && monitorScope.signature !== signature) throw changed();
      monitorScope = {runId, signature};
    }
    const key = JSON.stringify([operation.context.key, config.mode, runId, config.sweepEpoch, selected, config.targets || null]);
    if (!responseRun || responseRun.key !== key) responseRun = {key, runId, signature, state: SJTUQueryRunner.create(selected), cache: config.cachedContextKey===operation.context.key?{...config.cachedClasses}:{}};
    const state = responseRun.state;
    const seen = new Set(), categoryNames = new Set();
    const scope = () => ({categories:[...categoryNames], rowsSeen:seen.size, enrolledExcluded:0, partial:true});
    const catalogBatch = (courses, completed = [...state.completed], complete = false) => ({categories:choices,courses,completedCategoryIds:completed,complete});
    const controller = new AbortController();
    const wake = () => {try {checkOperation(operation);} catch {controller.abort();}};
    wakeups.add(wake);
    const deadline = setTimeout(()=>controller.abort(), Math.max(0,operation.deadlineAt-Date.now()));
    let gate=Promise.resolve(), halted=null;
    async function reserve(){
      if(halted)throw halted;
      checkPage(operation); await assertContext(operation);
      const wait = Math.max(0, 250-(Date.now()-lastReadAt));
      if (wait) {
        await bounded(operation,()=>new Promise(resolve=>setTimeout(resolve,wait)));
        await assertContext(operation);
      }
      if(halted)throw halted;
      assertScope();
      lastReadAt=Date.now();
    }
    const request = async(kind, params) => {
      gate=gate.then(reserve);
      await gate;
      let result;
      try { result = await SJTUQueryTransport.request(kind,params,{signal:controller.signal}); }
      catch(error) {
        checkOperation(operation);
        if(['auth','rate_limit','network','outside_period'].includes(error.kind)){
          if(!halted)halted=error;
          controller.abort();
          throw halted;
        }
        throw error;
      }
      checkPage(operation); await assertContext(operation);
      assertScope();
      return result;
    };
    const plainText = raw => {
      // A template is inert: no scripts or resource loads, and never inserted into the page.
      const template=document.createElement('template');
      template.innerHTML=String(raw).replace(/<br\s*\/?>/gi,'\n');
      template.content.querySelectorAll('script,style').forEach(e=>e.remove());
      return template.content.textContent.trim();
    };
    const publish = async(category, records, completed) => {
      await assertContext(operation);
      await setStep(operation,category,'publish');
      const targets = taskTargets.get(category.taskKey);
      const observations = catalog ? [] : records.filter(r=>targets===null||targets?.has(r.id)).map(r=>({
        id:r.id,code:r.code,name:r.name,className:r.className,selection:r.selection,
        teachers:r.teachers,schedule:r.schedule,location:r.location,
        capacity:r.capacity>0?r.capacity:null,displayState:r.displayState,selectionAt:r.observedAt,
        category:category.label,categoryId:category.id,
      }));
      for (const row of catalog ? records : observations) seen.add(row.id);
      categoryNames.add(category.label);
      const chunks=[];let chunk=[],bytes=0;
      for(const item of catalog?records:observations) {
        const size=new TextEncoder().encode(JSON.stringify(item)).length;
        if(size>450000)throw fail('dom','单个课程详情超过允许大小。');
        if(chunk.length&&(chunk.length>=(catalog?100:20)||bytes+size>450000)){chunks.push(chunk);chunk=[];bytes=0;}
        chunk.push(item);bytes+=size;
      }
      if(chunk.length||!chunks.length)chunks.push(chunk);
      for(const part of chunks) {
        await assertContext(operation);
        assertScope();
        const answer=await runtimeRequest(operation,{type:'watch_batch',context:operation.context,
          observations:catalog?[]:part,scope:scope(),scanStatus:operation.scanStatus,
          ...(catalog?{catalog:catalogBatch(part,completed)}:{})});
        if(!answer?.ok)throw fail(answer?.kind||'network',answer?.message||'课程批次未被确认接收。');
      }
    };
    const contexts=new Map();
    const currentPages=new WeakSet();
    const courseIdentity=course=>[course.id,course.rows.map(row=>[row.jxb_id,row.kch,row.jxbmc])
      .sort((a,b)=>a[0].localeCompare(b[0]))];
    const pageIdentity=page=>JSON.stringify([page.next,page.terminal,page.courses.map(courseIdentity)]);
    let result, completionReason='complete';
    try {
      result=await SJTUQueryRunner.run(state,{
        batchPublish:catalog,width:catalog?3:1,
        preview:catalog&&config.previewCatalog?async(category,page)=>{
          const rows=page.courses.flatMap(course=>course.rows.filter(r=>!responseRun.cache[r.jxb_id]).map(r=>({
            id:r.jxb_id,code:r.kch,className:plainText(r.jxbmc),name:plainText(r.kcmc),
            categoryIds:[category.id],categoryLabels:[category.label],observedAt:course.observedAt,
            selection:SJTUQueryData.integer(r.yxzrs),capacity:null,credits:null,displayState:'unknown',
            detailsComplete:false,detailFields:{},teachers:'',schedule:'',location:'',department:'',
            campus:'',teachingLanguage:'',courseType:'',notes:''
          })));
          if(rows.length)await publish(category,rows);
        }:null,
        // A resumed monitor must not pair a new capacity with a previous cycle's list count.
        refreshPage:page=>!catalog && (!currentPages.has(page)||Date.now()/1000-page.observedAt>=20),
        samePage:(previous,fresh)=>pageIdentity(previous)===pageIdentity(fresh),
        sameCourse:(previous,fresh)=>JSON.stringify(courseIdentity(previous))===JSON.stringify(courseIdentity(fresh)),
        check:()=>checkPage(operation),
        context:async category=>{
          if(contexts.has(category.id))return contexts.get(category.id);
          await setStep(operation,category,'category');
          const tab=document.getElementById(category.id);
          if(!tab)throw fail('context','课程类别已经变化。');
          const args=SJTUQueryContext.categoryArgs(tab),base=SJTUQueryContext.snapshot(document);
          const raw=await request('category',SJTUQueryContext.display(base,args));
          const template=document.createElement('template');template.innerHTML=raw;
          const values=SJTUQueryContext.combine(base,args,SJTUQueryContext.snapshot(template.content));
          contexts.set(category.id,values);return values;
        },
        list:async(category,context,start)=>{
          await setStep(operation,category,start===1?'query':'more');
          const {params,size}=SJTUQueryContext.list(context,start,category.keyword);
          const page=SJTUQueryData.parseList(await request('list',params),start,size);
          const observedAt=Date.now()/1000;
          page.observedAt=observedAt;
          currentPages.add(page);
          for(const course of page.courses)course.observedAt=observedAt;
          return page;
        },
        details:async(category,context,course)=>{
          // A fuzzy course-code filter can also return another task's selected class.
          const targets=taskTargets.get(category.taskKey);
          if(targets!==null && !course.rows.some(r=>targets?.has(r.jxb_id)))return [];
          const params=SJTUQueryContext.detail(context,course);
          if(catalog) {
            const signatures=await Promise.all(course.rows.map(async row=>{
              const hash=await bounded(operation,()=>crypto.subtle.digest('SHA-256',new TextEncoder().encode(JSON.stringify([row.kch,row.jxbmc]))));
              return [...new Uint8Array(hash)].map(b=>b.toString(16).padStart(2,'0')).join('').slice(0,32);
            }));
            if(course.rows.every((r,i)=>responseRun.cache[r.jxb_id]===signatures[i])) {
              await setStep(operation,category,'reuse');
              return course.rows.map(r=>({reuse:true,id:r.jxb_id,code:r.kch,className:r.jxbmc,name:plainText(r.kcmc),
                categoryIds:[category.id],categoryLabels:[category.label],selection:SJTUQueryData.integer(r.yxzrs),
                observedAt:course.observedAt,queryRefs:{[category.id]:{courseId:course.requestId,cxbj:String(r.cxbj),fxbj:String(r.fxbj)}}}));
            }
          }
          await setStep(operation,category,'details');
          if(category.keyword)params['filter_list[0]']=category.keyword;
          const data=await request('detail',params);
          return SJTUQueryData.mergeDetails(course,data,category,plainText,Date.now()/1000,(row,detail)=>SJTUQueryContext.displayState(context,row,detail));
        },
        publish:async(category,records)=>{
          if(records.length)await publish(category,records);
          if(catalog)for(const row of records) {
            const hash=await bounded(operation,()=>crypto.subtle.digest('SHA-256',new TextEncoder().encode(JSON.stringify([row.code,row.className]))));
            responseRun.cache[row.id]=[...new Uint8Array(hash)].map(b=>b.toString(16).padStart(2,'0')).join('').slice(0,32);
          }
        },
        complete:category=>publish(category,[],[...state.completed,category.id]),
      });
    } catch(error) {
      if(error.kind!=='budget'){
        if(!catalog)responseRun=null;
        throw error;
      }
      completionReason='budget'; result={errors:[],complete:false};
    } finally {clearTimeout(deadline);wakeups.delete(wake);controller.abort();}
    if(result.complete){
      await assertContext(operation);
      assertScope();
    }
    if(!catalog && completionReason!=='budget')responseRun=null; // A failed sweep must also refresh list counts.
    return {observations:[],errors:result.errors,context:operation.context,
      scope:{...scope(),partial:!result.complete},completionReason,
      scanStatus:{category:operation.scanStatus?.category||'',step:result.complete?'finish':operation.scanStatus?.step||'query'},
      ...(catalog?{catalog:catalogBatch([], [...state.completed], result.complete)}:{})};
  }

  chrome.runtime.onMessage.addListener((message, sender, reply) => {
    if (sender.id !== chrome.runtime.id || !message) return;
    if (message.type === 'watch_pulse') {
      if (message.opId && activeOperation?.id !== message.opId) return;
      for (const wake of wakeups) wake(); return;
    }
    if (message.type === 'watch_abort') {
      if (activeOperation?.id === message.opId) { activeOperation.cancelled = true; for (const wake of wakeups) wake(); }
      reply({ok: true}); return;
    }
    if (message.type === 'watch_probe') {
      try { checkPage(); reply({ok: pageRole() === message.role, version: VERSION, protocol: PROTOCOL}); }
      catch (error) { reply({ok: false, kind: error.kind || 'dom', message: error.message}); }
      return;
    }
    if (message.type !== 'watch_scan') return;
    if (activeOperation) { reply({ok: false, kind: 'busy', message: '监测页正在完成上一项查询。'}); return; }
    if (pageRole() !== 'selection' || message.role !== 'selection' || !message.config) {
      reply({ok: false, kind: 'dom', message: '监测页或课程配置不匹配。'}); return;
    }
    const operation = {id: message.opId, cancelled: false, managed: true, deadlineAt: Number.isFinite(message.deadlineAt) ? message.deadlineAt : Date.now()};
    const prior = message.config.previousRound;
    if (typeof prior === 'string' && prior.length <= 160 && ['session','catalog'].includes(message.config.mode))
      operation.previousRound = prior;
    activeOperation = operation;
    const read = message.config.mode === 'session' ? checkSession(operation)
      : nativePortal ? scanSelection(operation, message.config) : scanResponses(operation, message.config);
    read
      .then(value => reply({ok: true, value}), async error => {
        const identity = error.kind==='outside_period' && message.config.mode==='session'
          ? await closedIdentity().catch(()=>null) : null;
        reply({ok:false,kind:error.kind||'dom',message:String(error.message).slice(0,250),
          retryAfterSeconds:error.retryAfterSeconds,...(identity?{identity}:{})});
      })
      .finally(() => { operation.finished = true; if (activeOperation === operation) activeOperation = null; for (const wake of wakeups) wake(); })
      .catch(() => {}); // A page or extension reload may close the reply port.
    return true;
  });
})();
