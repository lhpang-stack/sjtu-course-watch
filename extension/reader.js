(() => {
  'use strict';
  if (globalThis.__sjtuCourseWatchReader) return;
  globalThis.__sjtuCourseWatchReader = true;
  const VERSION = '1.1.3';
  const PROTOCOL = 'selection_drop_v2';
  const clean = value => String(value || '').replace(/\s+/g, '').trim();
  const text = element => element?.textContent?.trim() || '';
  const fail = (kind, message) => Object.assign(new Error(message), {kind});
  const wakeups = new Set();
  let activeOperation = null;
  let categoryCursor = 0;
  let lastCategorySwitch = 0;
  let continuation = null;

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
    if (document.querySelector('input[type="password"]') && visible(document.querySelector('input[type="password"]'))) {
      throw fail('auth', '监测页面需要重新登录。请完成登录后在控制台继续。');
    }
    const notices = Array.from(document.querySelectorAll('[role="dialog"],.modal,.bootbox,.ui-dialog,.alert,.layui-layer')).filter(visible).map(text).join(' ');
    const pageText = document.querySelector('tr.body_tr') ? '' : document.body?.innerText || '';
    const loginText = notices + ' ' + document.title + (pageText.length < 1600 ? ' ' + pageText : '');
    if (/(?:登录|会话|session).{0,12}(?:过期|失效|超时)|请.{0,6}重新登录|未登录|登录已超时/i.test(loginText)) {
      throw fail('auth', '网站提示登录或会话已失效。请重新登录后继续。');
    }
    if (/请勿频繁|操作过于频繁|访问过于频繁|请求过于频繁|稍后再试|too many requests/i.test(notices)) {
      throw fail('rate_limit', '网站提示查询过于频繁。请在监测页查看提示，程序会降低频率。');
    }
    const captcha = Array.from(document.querySelectorAll('input')).find(input => visible(input) && /验证码/.test((input.placeholder || '') + (input.getAttribute('aria-label') || '')));
    if (captcha) throw fail('auth', '网站要求验证码，请手动完成验证后继续监测。');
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
    operation.scanStatus = {category: category?.label || '', step};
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
    if (!element || !visible(element) || element.disabled || element.getAttribute('aria-disabled') === 'true') throw fail('dom', '查询控件尚未恢复可操作状态。');
    const label = clean(element.textContent);
    const allowed = intent === 'query' ? element.matches('button[name="query"]') && label === '查询'
      : intent === 'reset' ? element.matches('button[name="reset"]') && label === '重置条件'
      : intent === 'category' ? element.matches('a[role="tab"][id^="tab_kklx_"]') && label.length > 0
      : intent === 'more' ? element.matches('#more a') && label === '点此查看更多'
      : false;
    if (!allowed) throw fail('dom', '查询控件不在允许范围内。');
    if (operation) operation.uiPending = true;
    element.click();
  }
  async function networkMark(operation) {
    const reply = await waitFor(operation, async () => {
      const answer = await runtimeRequest(operation, {type: 'watch_network_mark'});
      if (!answer?.ok) throw fail(answer?.kind || 'network', answer?.message || '无法确认监测页归属，请从控制台重新开始。');
      return answer.idle ? answer : null;
    }, '上一项页面查询尚未完成，暂不启动新查询。');
    return reply.marker;
  }
  async function networkStatus(operation, marker) {
    const reply = await runtimeRequest(operation, {type: 'watch_network_status', marker});
    if (!reply?.ok) throw fail(reply?.kind || 'network', reply?.message || '无法确认本次查询请求已完成。');
    return reply;
  }
  function waitFor(operation, getter, message, duration = 18000) {
    const until = Math.min(operation.deadlineAt ?? Infinity, Date.now() + duration);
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
          if (Date.now() >= until) throw fail('dom', message);
        } catch (error) { finish(error); return; }
        if (checking) { rerun = true; return; }
        checking = true;
        try {
          checkPage(operation);
          const result = await getter();
          checkPage(operation);
          if (Date.now() >= until) throw fail('dom', message);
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
      poll = setInterval(check, 1000);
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
  function currentRows() { return Array.from(document.querySelectorAll('tr.body_tr')).filter(row => /^tr_[A-Fa-f0-9]{32}$/.test(row.id)); }
  function moreButton() { return Array.from(document.querySelectorAll('#more a')).find(element => visible(element) && clean(element.textContent) === '点此查看更多' && !element.disabled && element.getAttribute('aria-disabled') !== 'true'); }
  function freshTracker(appendOnly) {
    const previous = new Set(currentRows());
    const changed = new Set();
    const observer = new MutationObserver(mutations => {
      for (const mutation of mutations) {
        const element = mutation.target.nodeType === 1 ? mutation.target : mutation.target.parentElement;
        const countElement = element?.closest('font.jxbrs');
        const row = countElement?.closest('tr.body_tr');
        if (row) changed.add(row);
      }
    });
    observer.observe(document.documentElement, {childList: true, subtree: true, characterData: true});
    return {rows: () => currentRows().filter(row => !previous.has(row) || (!appendOnly && changed.has(row))), stop: () => observer.disconnect()};
  }
  async function waitFreshList(operation, marker, tracker, category, appendOnly) {
    let emptySince = null;
    return waitFor(operation, async () => {
      const network = await networkStatus(operation, marker);
      if (!network.complete || !activeCategory(category.id)) return null;
      const rows = tracker.rows();
      if (rows.length && rows.every(row => count(row.querySelector('font.jxbrs')) !== null || displayState(row, null) === 'full')) return rows;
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
  async function publishRows(operation, rows, category, tally, batchScope) {
    await setStep(operation, category, 'publish');
    const at = Date.now() / 1000;
    const byId = new Map();
    let invalid = 0;
    for (const row of rows) {
      const id = row.id.replace(/^tr_/, '');
      const className = text(row.querySelector('td.jxbmc'));
      const code = classIdentity(className);
      const selection = count(row.querySelector('font.jxbrs'));
      const state = displayState(row, selection);
      tally.seen.add(id);
      if (!code || (selection === null && state !== 'full')) { invalid++; continue; }
      const title = row.closest('.panel')?.querySelector('.kcmc a');
      byId.set(id, {id, code, className, name: text(title) || code, selection, selectionAt: at, category: category.label, displayState: state});
    }
    if (invalid) { tally.partial = true; tally.errors.push({id: category.id, kind: 'dom', message: category.label + ' 有 ' + invalid + ' 行缺少有效教学班或人数，已跳过。'}); }
    tally.categories.add(category.label);
    const scope = batchScope();
    checkPage(operation);
    const answer = await runtimeRequest(operation, {type: 'watch_batch', observations: [...byId.values()], scope, scanStatus: operation.scanStatus});
    if (!answer?.ok) throw fail(answer?.kind || 'network', answer?.message || '本机程序未接收本批读数。');
    operation.uiPending = false;
  }
  async function startCategory(operation, category) {
    await setStep(operation, category, 'category');
    let tab = document.getElementById(category.id);
    if (!activeCategory(category.id)) {
      const readyAt = lastCategorySwitch + 5100;
      if (Date.now() < readyAt) await waitFor(operation, () => Date.now() >= readyAt, '正在等待课程分类切换冷却。', 6500);
      const marker = await networkMark(operation);
      safeClick(tab, 'category', operation);
      lastCategorySwitch = Date.now();
      await waitFor(operation, async () => activeCategory(category.id) && (await networkStatus(operation, marker)).complete, '课程分类未完成切换。');
    }
    await setStep(operation, category, 'reset');
    await networkMark(operation);
    const reset = await waitFor(operation, () => Array.from(document.querySelectorAll('button[name="reset"]')).find(element => inputReady(element)), '重置条件按钮未就绪。');
    safeClick(reset, 'reset', operation);
    const input = await waitFor(operation, () => Array.from(document.querySelectorAll('input[name="searchInput"]')).find(inputReady), '重置后搜索框尚未就绪。');
    checkPage(operation);
    setInput(input, '');
    await setStep(operation, category, 'query');
    const query = await waitFor(operation, () => Array.from(document.querySelectorAll('button[name="query"]')).find(queryReady), '查询按钮仍在冷却，暂未恢复可操作状态。');
    const marker = await networkMark(operation);
    const tracker = freshTracker(false);
    try {
      safeClick(query, 'query', operation);
      const result = await waitFreshList(operation, marker, tracker, category, false);
      return result.empty ? [] : result;
    } finally { tracker.stop(); }
  }
  async function appendCategory(operation, category) {
    await setStep(operation, category, 'more');
    const more = moreButton();
    if (!more) return null;
    const marker = await networkMark(operation);
    const tracker = freshTracker(true);
    try {
      safeClick(more, 'more', operation);
      const result = await waitFreshList(operation, marker, tracker, category, true);
      return result.empty ? [] : result;
    } finally { tracker.stop(); }
  }
  async function scanSelection(operation, config) {
    const budget = Math.min(150000, Math.max(10000, (config.sampleTimeoutSeconds || 180) * 1000 - 30000));
    operation.deadlineAt = Math.min(operation.deadlineAt ?? Infinity, Date.now() + budget);
    const tally = {seen: new Set(), categories: new Set(), partial: false, errors: []};
    let exhausted = true, completionReason = 'complete';
    const batchScope = () => ({categories: [...tally.categories], rowsSeen: tally.seen.size, enrolledExcluded: 0, partial: true});
    const retainPosition = category => {
      continuation = moreButton() ? {id: category.id, anchor: currentRows()[0]} : null;
    };
    try {
      const choices = await waitFor(operation, () => { const list = categories(config.categoriesAll !== false); return list.length ? list : null; }, '未找到可访问的课程分类。');
      categoryCursor %= choices.length;
      for (let visited = 0; visited < choices.length; visited++) {
        checkPage(operation);
        const index = categoryCursor;
        const category = choices[index];
        try {
          const resume = continuation?.id === category.id && activeCategory(category.id) && currentRows().some(row => row === continuation.anchor);
          if (!resume) {
            continuation = null;
            const rows = await startCategory(operation, category);
            await publishRows(operation, rows, category, tally, batchScope);
            retainPosition(category);
          }
          let pages = 0;
          while (moreButton() && pages < 20) {
            checkPage(operation);
            const rows = await appendCategory(operation, category);
            if (rows === null) break;
            await publishRows(operation, rows, category, tally, batchScope);
            retainPosition(category);
            pages++;
          }
          if (moreButton()) {
            exhausted = false; completionReason = 'budget';
            break;
          }
          continuation = null;
          categoryCursor = (index + 1) % choices.length;
        } catch (error) {
          if (error.kind === 'budget') {
            if (operation.uiPending) continuation = null;
            exhausted = false; completionReason = 'budget';
            break;
          }
          tally.partial = true;
          tally.errors.push({id: category.id, kind: error.kind || 'dom', message: String(error.message).slice(0, 250)});
          continuation = null;
          categoryCursor = (index + 1) % choices.length;
          if (['auth', 'network', 'rate_limit', 'busy'].includes(error.kind)) { exhausted = false; break; }
        }
      }
    } catch (error) {
      if (error.kind !== 'budget') throw error;
      if (operation.uiPending) continuation = null;
      exhausted = false; completionReason = 'budget';
    }
    if (completionReason === 'complete') operation.scanStatus = {category: operation.scanStatus?.category || '', step: 'finish'};
    return {observations: [], errors: tally.errors, scope: {...batchScope(), partial: tally.partial || !exhausted}, scanStatus: operation.scanStatus, completionReason};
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
    activeOperation = operation;
    scanSelection(operation, message.config)
      .then(value => reply({ok: true, value}), error => reply({ok: false, kind: error.kind || 'dom', message: String(error.message).slice(0, 250)}))
      .finally(() => { operation.finished = true; if (activeOperation === operation) activeOperation = null; for (const wake of wakeups) wake(); })
      .catch(() => {}); // A page or extension reload may close the reply port.
    return true;
  });
})();
