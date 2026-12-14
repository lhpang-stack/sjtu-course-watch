'use strict';

// Portal DOM scanner regression harness.
// The actual reader runs in a Node VM. No browser, school requests, or real timers.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

class FakeClock {
  constructor(now = 1_000_000) {
    this.now = now;
    this.sequence = 0;
    this.timers = new Map();
    const clock = this;
    this.Date = class extends Date {
      constructor(...args) { super(...(args.length ? args : [clock.now])); }
      static now() { return clock.now; }
    };
  }
  schedule(callback, delay, repeat, args) {
    const id = ++this.sequence;
    this.timers.set(id, {id, callback, at: this.now + Math.max(0, Number(delay) || 0), repeat, args});
    return id;
  }
  setTimeout = (callback, delay, ...args) => this.schedule(callback, delay, 0, args);
  setInterval = (callback, delay, ...args) => this.schedule(callback, delay, Math.max(1, Number(delay) || 0), args);
  clearTimeout = id => this.timers.delete(id);
  clearInterval = id => this.timers.delete(id);
  jump(ms) {
    assert.ok(ms >= 0, 'Virtual time must move forward');
    this.now += ms;
  }
  async microtasks(turns = 1000) {
    for (let index = 0; index < turns; index++) await Promise.resolve();
  }
  async flush() {
    await this.microtasks();
    for (let guard = 0; guard < 10_000; guard++) {
      const timer = [...this.timers.values()].filter(item => item.at <= this.now)
        .sort((a, b) => a.at - b.at || a.id - b.id)[0];
      if (!timer) { await this.microtasks(); return; }
      if (timer.repeat) timer.at = this.now + timer.repeat;
      else this.timers.delete(timer.id);
      timer.callback(...timer.args);
      await this.microtasks();
    }
    throw new Error('Virtual timer callback loop exceeded limit');
  }
  async advance(ms) {
    const end = this.now + ms;
    await this.flush();
    for (let guard = 0; guard < 10_000; guard++) {
      const next = Math.min(...[...this.timers.values()].map(item => item.at));
      if (next > end) break;
      this.now = Math.max(this.now, next);
      await this.flush();
    }
    this.now = end;
    await this.flush();
  }
}

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return {promise, resolve, reject};
}

function tracked(promise) {
  const state = {settled: false, value: undefined, error: undefined};
  state.promise = promise.then(value => { state.settled = true; state.value = value; return value; }, error => {
    state.settled = true; state.error = error;
  });
  return state;
}

function classDefinition(index, selection = 20) {
  return {id: index.toString(16).padStart(32, '0').toUpperCase(), selection};
}

function makeHarness(options = {}) {
  const runtimeId = options.native ? 'native-desktop' : 'deadline-test';
  let observer;
  function resource(path) {
    if (options.native) observer({getEntries: () => [{
      name: 'https://i.sjtu.edu.cn/xsxk/' + path + '.html', startTime: clock.now,
    }]});
  }
  const clock = new FakeClock();
  const calls = [], clicks = [], batches = [], events = [], observers = new Set();
  const pages = options.pages || [[classDefinition(1)], [classDefinition(2)]];
  let rows = [], nextPage = 0, marker = 0, activeId = 'tab_kklx_test', listener;
  const categoryPages = () => options.pagesByCategory?.[activeId] || pages;
  let sendHandler = options.sendHandler;
  class Element {
    constructor(selector, textContent = '') {
      this.selector = selector;
      this.textContent = textContent;
      this.isConnected = true;
      this.nodeType = 1;
      this.style = {display: 'block', visibility: 'visible'};
      this.disabled = false;
      this.readOnly = false;
      this.attributes = {};
    }
    getClientRects() { return this.style.display === 'none' || this.style.visibility === 'hidden' ? [] : [{}]; }
    getAttribute(name) { return this.attributes[name] ?? null; }
    matches(selector) { return selector === this.selector; }
    closest() { return null; }
    dispatchEvent(event) { events.push({type: event.type, at: clock.now}); return true; }
    click() {
      const kind = this === reset ? 'reset' : this === query ? 'query' : this === more ? 'more' : 'category';
      clicks.push({kind, at: clock.now});
      if (kind === 'query' || kind === 'more') resource('zzxkyzb_cxZzxkYzbPartDisplay');
      const applyDefault = () => {
        if (kind === 'category') { activeId = this.id; rows = []; nextPage = 0; }
        if (kind === 'query') { rows = (categoryPages()[0] || []).map(makeRow); nextPage = 1; }
        if (kind === 'more') { rows.push(...(categoryPages()[nextPage] || []).map(makeRow)); nextPage++; }
        if (options.singlePanel && rows.length) {
          const originalPanel = rows[0].closest('.panel');
          const title = originalPanel.querySelector('.kcmc a');
          const header = {closest: () => panel};
          const panel = {querySelector: selector => selector === '.kcmc a' ? title : selector === '.kcmc' ? {id:'fixture-shared-panel'} : originalPanel.querySelector(selector),
            querySelectorAll: () => rows};
          for (const row of rows) { row.header = header; row.closest = selector => selector === '.panel' ? panel : null; }
        }
        notify();
      };
      if (options.onClick) options.onClick(kind, harness, applyDefault);
      else applyDefault();
    }
  }
  class Input extends Element {
    constructor() { super('input[name="searchInput"]'); this.tagName = 'INPUT'; this.type = 'text'; this._value = 'old filter'; }
    get value() { return this._value; }
    set value(value) { this._value = value; }
  }
  class Observer {
    constructor(callback) { this.callback = callback; this.active = false; observers.add(this); }
    observe() { this.active = true; }
    disconnect() { this.active = false; }
  }
  function notify(mutations = []) {
    for (const observer of observers) if (observer.active) observer.callback(mutations);
  }
  function makeRow(definition) {
    const count = new Element('font.jxbrs', String(definition.selection));
    const numeric = new Element('td.rsxx', definition.selection + '/100');
    const full = new Element('td.full', '已满'); full.style.display = 'none';
    const className = new Element('td.jxbmc', '(2026-2027-1)-TEST1000-' + definition.id.slice(-4));
    const title = new Element('.kcmc a', definition.title || '测试课程');
    const capacity = new Element('font.jxbrl', definition.expandedId ? '0' : '100');
    const header = {closest: () => panel, getAttribute: () => 'loadJxbxxZzxk(this)'};
    let expanded = !definition.expandedId;
    const detailBody = new Element('.panel-body');
    detailBody.style.display = expanded ? 'block' : 'none';
    const link = new Element('.kc_head a.expand_close', '展开关闭');
    link.classList = {contains: value => value === 'close1' ? expanded : value === 'expand1' && !expanded};
    link.closest = () => header;
    const panel = {isConnected: true, querySelector: selector => selector === '.kcmc a' ? title : selector === '.kcmc' ? {id: definition.id} : selector === '.kc_head a.expand_close' ? link : selector === '.panel-body' ? detailBody : null,
      querySelectorAll: () => panelContents};
    const row = {
      id: 'tr_' + definition.id, isConnected: true, style: {display: expanded ? 'block' : 'none', visibility: 'visible'}, getClientRects() { return this.style.display === 'none' ? [] : [{}]; }, header,
      querySelector: selector => ({'font.jxbrs': count, 'td.rsxx': numeric, 'td.full': full, 'td.jxbmc': className, 'font.jxbrl': capacity, 'td.jsxmzc': new Element('td.jsxmzc', definition.teachers ?? 'Teacher'), 'td.jxdd': new Element('td.jxdd','Room 1'), 'td.sksj': new Element('td.sksj', definition.schedule ?? 'Monday')})[selector] || null,
      closest: selector => selector === '.panel' ? panel : null,
    };
    let panelContents = [row];
    let expandedRows = panelContents;
    link.click = () => {
      clicks.push({kind: 'details', at: clock.now});
      resource('zzxkyzbjk_cxJxbWithKchZzxkYzb');
      if (expanded) {
        expanded = false;
        detailBody.style.display = 'none';
        for (const existing of expandedRows) existing.style.display = 'none';
        notify();
        return;
      }
      expanded = true;
      detailBody.style.display = 'block';
      if (!row.isConnected) {
        for (const existing of expandedRows) existing.style.display = 'block';
        notify();
        return;
      }
      capacity.textContent = '100';
      // The website replaces its provisional hash row with the actual class ID on expansion.
      const replacement = {...row, id: 'tr_' + definition.expandedId, style: {display: 'block', visibility: 'visible'}};
      row.isConnected = false;
      rows = rows.map(existing => existing === row ? replacement : existing);
      panelContents = [replacement];
      expandedRows = panelContents;
      if (options.replacePanelOnExpand) {
        const freshPanel = {...panel, querySelectorAll: () => [replacement]};
        replacement.closest = selector => selector === '.panel' ? freshPanel : null;
        replacement.header = {closest: () => freshPanel};
        panel.isConnected = false;
        panelContents = [];
      }
      if (options.changeCategoryOnExpand) activeId = 'tab_kklx_test_1';
      notify();
    };
    count.closest = selector => selector === 'font.jxbrs' ? count : selector === 'tr.body_tr' ? row : null;
    return row;
  }
  const tabs = (options.categoryLabels || ['公共选修课']).map((label, index) => {
    const tab = new Element('a[role="tab"][id^="tab_kklx_"]', label);
    tab.id = 'tab_kklx_test' + (index ? '_' + index : '');
    tab.parentElement = {classList: {contains: value => value === 'active' && activeId === tab.id}};
    return tab;
  });
  const tab = tabs[0];
  const reset = new Element('button[name="reset"]', '重置条件');
  let query = new Element('button[name="query"]', '查询');
  let input = new Input();
  let more = new Element('#more a', '点此查看更多');
  const document = {
    documentElement: {}, title: '自主选课', body: {innerText: '2026-2027 学年 1 学期 第三轮 （选课时间：fixture）'},
    querySelector: selector => selector === 'tr.body_tr' ? rows[0] || null : null,
    querySelectorAll: selector => ({
      'a[role="tab"][id^="tab_kklx_"]': tabs,
      'button[name="reset"]': [reset],
      'button[name="query"]': [query],
      'input[name="searchInput"]': [input],
      'input': [input],
      'tr.body_tr': rows, '.kc_head': options.hidePanels ? [] : [...new Set(rows.map(row => row.header))],
      '#more a': nextPage > 0 && nextPage < categoryPages().length ? [more] : [],
    })[selector] || [],
    getElementById: id => tabs.find(tab => tab.id === id) || (id === 'xh' ? {value: 'fixture-account'} : null),
  };
  function defaultSend(message) {
    if (message.type === 'watch_scan_status') return {ok: true};
    if (message.type === 'watch_network_mark') return {ok: true, idle: true, marker: ++marker};
    if (message.type === 'watch_network_status') return {ok: true, complete: true};
    if (message.type === 'watch_batch') { batches.push(message); return {ok: true}; }
    throw new Error('Unexpected runtime request: ' + message.type);
  }
  const harness = {
    clock, calls, clicks, batches, events, observers, document, tab, reset, query, input, more,
    get rows() { return rows; },
    get nextPage() { return nextPage; },
    get activeId() { return activeId; },
    get activeObservers() { return [...observers].filter(observer => observer.active).length; },
    setSendHandler(handler) { sendHandler = handler; },
    replaceControl(kind, id) {
      const index = kind === 'category' ? tabs.findIndex(tab => tab.id === id) : -1;
      const original = kind === 'query' ? query : kind === 'more' ? more : kind === 'input' ? input : tabs[index];
      const replacement = kind === 'input' ? new Input() : new Element(original.selector, original.textContent);
      if (kind === 'category') { replacement.id = original.id; replacement.parentElement = original.parentElement; tabs[index] = replacement; }
      else if (kind === 'query') { query = replacement; this.query = replacement; }
      else if (kind === 'input') { input = replacement; this.input = replacement; }
      else { more = replacement; this.more = replacement; }
      original.isConnected = false;
      return {original, replacement};
    },
    notify,
    dispatch(message) {
      return tracked(new Promise(resolve => listener(message, {id: runtimeId}, resolve)));
    },
    scan(id = 'scan-test', config = {}, deadlineMs = 20_000) {
      return this.dispatch({type: 'watch_scan', role: 'selection', opId: id, deadlineAt: clock.now + deadlineMs,
        config: {mode: 'availability', expectedContextKey: '0'.repeat(64), targets: {categoryIds: ['tab_kklx_test'], classIds: []}, targetCourses: [], sampleTimeoutSeconds: 180, ...config}});
    },
    abort(id = 'scan-test') { return this.dispatch({type: 'watch_abort', opId: id}); },
    clickCount(kind) { return clicks.filter(click => click.kind === kind).length; },
  };
  const context = vm.createContext({
    URL, performance: {now: () => clock.now},
    PerformanceObserver: class {constructor(fn) {observer=fn;} observe() {}},
    document, location: {origin:'https://i.sjtu.edu.cn', hostname: 'i.sjtu.edu.cn', pathname: '/xsxk/zzxkyzb_cxZzxkYzbIndex.html'},
    Date: clock.Date, TextEncoder, Uint8Array, crypto: {subtle: {digest: async () => new Uint8Array(32).buffer}}, getComputedStyle: element => element.style, HTMLInputElement: Input,
    Event: class { constructor(type) { this.type = type; } }, MutationObserver: Observer,
    setTimeout: clock.setTimeout, clearTimeout: clock.clearTimeout,
    setInterval: clock.setInterval, clearInterval: clock.clearInterval, queueMicrotask,
    chrome: {runtime: {id: runtimeId, onMessage: {addListener(callback) { listener = callback; }},
      sendMessage(message) {
        calls.push({message, at: clock.now});
        try { return Promise.resolve(sendHandler ? sendHandler(message, harness, defaultSend) : defaultSend(message)); }
        catch (error) { return Promise.reject(error); }
      },
    }},
  });
  const source = fs.readFileSync(path.join(__dirname, '../../src/sjtu_course_watch/resources/extension', 'reader.js'), 'utf8')
    .replace('scanResponses(operation, message.config)', options.native ? 'unexpectedDirectRequest()' : 'scanSelection(operation, message.config)')
    .replace('  chrome.runtime.onMessage.addListener',
      '  globalThis.testHooks = {scanSelection, waitFor, startCategory, runtimeRequest: typeof runtimeRequest === "function" ? runtimeRequest : null};\n  chrome.runtime.onMessage.addListener');
  vm.runInContext(source, context, {filename: 'reader.js'});
  harness.hooks = context.testHooks;
  return harness;
}

const tests = [];
function test(name, run) { tests.push({name, run}); }

function websiteToggle(harness) {
  const link = harness.rows[0].closest('.panel').querySelector('.kc_head a.expand_close');
  const before = harness.clicks.length;
  link.click();
  harness.clicks.splice(before); // This is a simulated website action, not a reader click.
}
function lateCollapseHarness(options = {}) {
  const state = {collapsed:false,recoveryMarks:0};
  const harness = makeHarness({pages:[[{...classDefinition(1),expandedId:'2027202801SPORT100101'}]],
    sendHandler(message,current,fallback) {
      const phase = current.calls.filter(call => call.message.type === 'watch_scan_status').at(-1)?.message.scanStatus?.step;
      if (phase === 'details' && message.type === 'watch_network_status' && !state.collapsed) {
        state.collapsed = true;
        websiteToggle(current);
        options.afterCollapse?.(current,state);
      }
      if (phase === 'details' && message.type === 'watch_network_mark' && state.collapsed) {
        state.recoveryMarks++;
        const result = options.onRecoveryMark?.(current,state);
        if (result !== undefined) return result;
      }
      return fallback(message);
    }});
  return {harness,state};
}

test('Virtual clock separates wall-time jumps from timer delivery', async () => {
  const clock = new FakeClock();
  let delivered = false;
  clock.setTimeout(() => { delivered = true; }, 10);
  clock.jump(20);
  await clock.microtasks();
  assert.equal(delivered, false);
  assert.equal(clock.Date.now(), 1_000_020);
  await clock.flush();
  assert.equal(delivered, true);
});

function assertBudget(result, expectedStep) {
  assert.equal(result.settled, true, 'Reader should finish within its shared deadline');
  assert.equal(result.error, undefined);
  assert.equal(result.value.ok, true);
  assert.equal(result.value.value.completionReason, 'budget');
  assert.equal(result.value.value.scope.partial, true);
  assert.equal(result.value.value.errors.length, 0, 'Normal budget completion is not a network/DOM error');
  assert.ok(['category', 'reset', 'query', 'more', 'details', 'publish', 'finish'].includes(result.value.value.scanStatus.step),
    'Budget completion retains the last actual step for diagnostics');
  if (expectedStep) assert.equal(result.value.value.scanStatus.step, expectedStep, 'Diagnostics retain the actual unfinished step');
}

test('Reset, input, and query waits share one absolute deadline', async () => {
  const harness = makeHarness();
  harness.reset.disabled = harness.input.disabled = harness.query.disabled = true;
  harness.clock.setTimeout(() => { harness.reset.disabled = false; harness.notify(); }, 8_000);
  harness.clock.setTimeout(() => { harness.input.disabled = false; harness.notify(); }, 16_000);
  harness.clock.setTimeout(() => { harness.query.disabled = false; harness.notify(); }, 24_000);
  const result = harness.scan();
  await harness.clock.advance(20_000);
  assertBudget(result, 'query');
  assert.equal(harness.clickCount('reset'), 1);
  assert.equal(harness.input.value, '');
  assert.equal(harness.clickCount('query'), 0, 'A ready control after the shared deadline must not be clicked');
  assert.equal(harness.batches.length, 0);
  assert.equal(harness.activeObservers, 0);
  await harness.clock.advance(10_000);
  assert.equal(harness.clickCount('query'), 0);
  assert.equal(harness.batches.length, 0);
});

for (const type of ['watch_scan_status', 'watch_network_mark', 'watch_network_status', 'watch_batch']) {
  test('A stalled ' + type + ' resolves as partial budget completion', async () => {
    const gate = deferred();
    const harness = makeHarness({sendHandler(message, current, fallback) {
      return message.type === type ? gate.promise : fallback(message);
    }});
    const result = harness.scan('stalled-' + type, {}, 10_000);
    await harness.clock.flush();
    assert.ok(harness.calls.some(call => call.message.type === type), 'Expected the selected runtime request to be reached');
    assert.equal(result.settled, false);
    await harness.clock.advance(10_000);
    assertBudget(result, {watch_scan_status: 'category', watch_network_mark: 'reset', watch_network_status: 'query', watch_batch: 'publish'}[type]);
    const clickCount = harness.clicks.length;
    const batchCount = harness.batches.length;
    gate.resolve({ok: true, idle: true, marker: 99, complete: true});
    await harness.clock.flush();
    assert.equal(harness.clicks.length, clickCount, 'Late runtime replies cannot resume expired UI actions');
    assert.equal(harness.batches.length, batchCount, 'Late runtime replies cannot publish another batch');
    assert.equal(harness.activeObservers, 0);
    assert.equal(harness.clock.timers.size, 0, 'A settled scan cleans up its timers');
  });
}

test('A late message reply is rejected even while deadline timers are throttled', async () => {
  const gate = deferred();
  const harness = makeHarness({sendHandler(message, current, fallback) {
    return message.type === 'watch_network_mark' ? gate.promise : fallback(message);
  }});
  const result = harness.scan('throttled-reply');
  await harness.clock.flush();
  assert.equal(result.settled, false);
  assert.ok(harness.calls.some(call => call.message.type === 'watch_network_mark'));
  harness.clock.jump(25_000);
  gate.resolve({ok: true, idle: true, marker: 7});
  await harness.clock.microtasks();
  assertBudget(result, 'reset');
  assert.equal(harness.clicks.length, 0, 'The message continuation must check the wall-clock deadline before clicking');
  assert.equal(harness.batches.length, 0);
  await harness.clock.flush();
  assert.equal(harness.clicks.length, 0);
});

test('A late getter cannot succeed past a per-step timeout with timers still delayed', async () => {
  const harness = makeHarness();
  const gate = deferred();
  const operation = {id: 'slow-getter', cancelled: false, deadlineAt: harness.clock.now + 50_000};
  const result = tracked(harness.hooks.waitFor(operation, () => gate.promise, 'step timeout', 1_000));
  await harness.clock.microtasks();
  harness.clock.jump(1_001);
  gate.resolve({ready: true});
  await harness.clock.microtasks();
  assert.equal(result.settled, true);
  assert.equal(result.error?.kind, 'dom');
  assert.equal(result.error?.message, 'step timeout');
  assert.equal(harness.activeObservers, 0);
  assert.equal(harness.clock.timers.size, 0);
});

test('Cancellation interrupts a stalled message and late replies cannot touch the next scan', async () => {
  const gate = deferred();
  let stall = true;
  const harness = makeHarness({pages: [[classDefinition(1)]], sendHandler(message, current, fallback) {
    return stall && message.type === 'watch_network_mark' ? gate.promise : fallback(message);
  }});
  const cancelled = harness.scan('cancel-me', {}, 150_000);
  await harness.clock.flush();
  assert.ok(harness.calls.some(call => call.message.type === 'watch_network_mark'));
  const before = harness.clock.now;
  const abort = harness.abort('cancel-me');
  await harness.clock.microtasks();
  assert.equal(abort.value.ok, true);
  assert.equal(cancelled.settled, true, 'Abort must settle without waiting for a stalled runtime message');
  const failureKind = cancelled.value.ok ? cancelled.value.value.errors[0]?.kind : cancelled.value.kind;
  assert.equal(failureKind, 'busy');
  assert.equal(harness.clock.now, before, 'Cancellation requires no timer advance');
  assert.equal(harness.clicks.length, 0);
  assert.equal(harness.batches.length, 0);
  stall = false;
  const restarted = harness.scan('next-scan');
  await harness.clock.flush();
  assert.equal(restarted.value?.ok, true, 'Cancelled activeOperation must release the reader for a new scan');
  assert.equal(restarted.value.value.completionReason, 'complete');
  const clicks = harness.clicks.length;
  const batches = harness.batches.length;
  gate.resolve({ok: true, idle: true, marker: 44});
  await harness.clock.flush();
  assert.equal(harness.clicks.length, clicks);
  assert.equal(harness.batches.length, batches);
  assert.ok(harness.batches.every(batch => batch.opId === 'next-scan'));
  assert.equal(harness.activeObservers, 0);
});

test('Budget completion between pages resumes without refreshing old row timestamps', async () => {
  const pages = Array.from({length: 6}, (_, index) => [classDefinition(index + 1, 20 + index)]);
  let cutOff = true;
  const harness = makeHarness({pages, sendHandler(message, current, fallback) {
    if (cutOff && message.type === 'watch_scan_status' && message.scanStatus.step === 'more' && current.batches.length === 3) {
      cutOff = false;
      current.clock.jump(20_000);
    }
    return fallback(message);
  }});
  const first = harness.scan('first-pages');
  await harness.clock.flush();
  assertBudget(first, 'more');
  assert.equal(harness.batches.length, 3);
  assert.equal(harness.clickCount('query'), 1);
  assert.equal(harness.clickCount('more'), 2);
  const firstReadings = harness.batches.flatMap(batch => batch.observations).map(row => ({id: row.id, at: row.selectionAt}));
  assert.equal(firstReadings.length, 3);
  harness.clock.jump(1_000);
  const second = harness.scan('remaining-pages');
  await harness.clock.flush();
  assert.equal(second.value?.ok, true);
  assert.equal(second.value.value.completionReason, 'complete');
  assert.equal(second.value.value.scope.partial, false);
  assert.equal(harness.clickCount('query'), 1, 'Clean continuation must not re-query the already loaded list');
  assert.equal(harness.clickCount('more'), 5);
  const secondReadings = harness.batches.filter(batch => batch.opId === 'remaining-pages').flatMap(batch => batch.observations);
  assert.equal(secondReadings.length, 3);
  assert.equal(new Set(harness.batches.flatMap(batch => batch.observations.map(row => row.id))).size, 6);
  assert.ok(secondReadings.every(row => !firstReadings.some(previous => previous.id === row.id)), 'Append batches contain only new DOM rows');
  assert.ok(secondReadings.every(row => row.selectionAt > firstReadings[0].at));
  assert.equal(harness.activeObservers, 0);
});

test('An older in-flight request prevents all new reset/query clicks until idle', async () => {
  let idle = false;
  const harness = makeHarness({pages: [[classDefinition(1)]], sendHandler(message, current, fallback) {
    if (message.type === 'watch_network_mark' && !idle) return {ok: true, idle: false, marker: 0};
    return fallback(message);
  }});
  const result = harness.scan('await-old-request');
  await harness.clock.advance(5_000);
  assert.equal(result.settled, false);
  assert.equal(harness.clicks.length, 0, 'Even reset must wait for the previous request to settle');
  assert.equal(harness.batches.length, 0);
  idle = true;
  harness.notify();
  await harness.clock.flush();
  assert.equal(result.value?.ok, true);
  assert.equal(result.value.value.completionReason, 'complete');
  assert.equal(harness.clickCount('reset'), 1);
  assert.equal(harness.clickCount('query'), 1);
  assert.ok(harness.clicks.every(click => click.at >= 1_005_000));
});

test('A timed-out append is re-queried only after the old request finishes', async () => {
  let oldPending = false, delayed = false;
  const harness = makeHarness({
    pages: [[classDefinition(1)], [classDefinition(2)]],
    onClick(kind, current, applyDefault) {
      if (kind === 'more' && !delayed) {
        oldPending = delayed = true;
        current.clock.setTimeout(() => { oldPending = false; applyDefault(); }, 15_000);
      } else applyDefault();
    },
    sendHandler(message, current, fallback) {
      if (message.type === 'watch_network_mark' && oldPending) return {ok: true, idle: false, marker: 0};
      if (message.type === 'watch_network_status' && oldPending) return {ok: true, complete: false};
      return fallback(message);
    },
  });
  const first = harness.scan('expired-append', {}, 10_000);
  await harness.clock.advance(10_000);
  assertBudget(first, 'more');
  assert.equal(harness.clickCount('query'), 1);
  assert.equal(harness.clickCount('more'), 1);
  assert.equal(harness.batches.length, 1);
  const second = harness.scan('fresh-after-append');
  await harness.clock.advance(4_000);
  assert.equal(second.settled, false);
  assert.equal(harness.clickCount('reset'), 1);
  assert.equal(harness.clickCount('query'), 1);
  await harness.clock.advance(1_000);
  assert.equal(second.value?.ok, true);
  assert.equal(second.value.value.completionReason, 'complete');
  assert.equal(harness.clickCount('query'), 2, 'An interrupted append invalidates continuation and forces a fresh query');
  const oldReadings = harness.batches.filter(batch => batch.opId === 'expired-append').flatMap(batch => batch.observations);
  const newReadings = harness.batches.filter(batch => batch.opId === 'fresh-after-append').flatMap(batch => batch.observations);
  assert.equal(oldReadings.length, 1, 'The old operation cannot publish its late append');
  assert.equal(newReadings.length, 2, 'The next operation obtains both rows through its own fresh query and append');
  assert.ok(newReadings.every(row => row.selectionAt === 1_015));
  assert.equal(harness.clock.timers.size, 0);
  assert.equal(harness.activeObservers, 0);
});

test('A complete target sweep is recognized across separate budget-limited samples', async () => {
  let cutOff = true;
  const harness = makeHarness({categoryLabels:['类别甲','类别乙'],pages:[[classDefinition(1)]],
    sendHandler(message,current,fallback) {
      if (cutOff && message.type === 'watch_scan_status' && message.scanStatus.category === '类别乙') {
        cutOff = false;current.clock.jump(20000);
      }
      return fallback(message);
    }});
  const config = {targets:{categoryIds:['tab_kklx_test','tab_kklx_test_1'],classIds:[]}};
  const first = harness.scan('sweep-part-a',config);await harness.clock.flush();
  assertBudget(first,'category');
  assert.equal(harness.batches.length,1);
  const second = harness.scan('sweep-part-b',config);await harness.clock.flush();
  assert.equal(second.value.ok,true);
  assert.equal(second.value.value.scope.partial,false, 'A sweep ends when every target task has succeeded across cycles');
  assert.equal(second.value.value.completionReason,'complete');
  assert.equal(harness.clickCount('query'),2, 'The second sample completes the remaining task without revisiting the first');
  assert.deepEqual(harness.batches.map(batch => batch.observations[0].category), ['类别甲','类别乙']);
});

test('An interrupted multi-chunk card forces a fresh query before timestamps can advance', async () => {
  let cutOff = true;
  const harness = makeHarness({singlePanel:true, pages:[Array.from({length:25}, (_, index) => classDefinition(index+1))],
    sendHandler(message, current, fallback) {
      if (cutOff && message.type === 'watch_batch' && current.batches.length === 1) {
        cutOff = false; current.clock.jump(20_000); return {ok:true};
      }
      return fallback(message);
    }});
  const first = harness.scan('partial-card');
  await harness.clock.flush();
  assertBudget(first, 'publish');
  assert.equal(harness.batches.length, 1);
  assert.equal(harness.batches[0].observations.length, 20);
  const second = harness.scan('fresh-card');
  await harness.clock.flush();
  assert.equal(second.value.ok, true);
  assert.equal(second.value.value.scope.partial, false);
  assert.equal(harness.clickCount('query'), 2, 'A card whose last chunk was not acknowledged cannot reuse cached counts');
  const readings = harness.batches.filter(batch => batch.opId === 'fresh-card').flatMap(batch => batch.observations);
  assert.equal(readings.length, 25);
  assert.ok(readings.every(row => row.selectionAt > harness.batches[0].observations[0].selectionAt));
});

test('Catalog keeps partial detail batches and only completes after every remaining page', async () => {
  let cutOff = true;
  const harness = makeHarness({pages: [[classDefinition(1)], [classDefinition(2)], [classDefinition(3)]], sendHandler(message, current, fallback) {
    if (cutOff && message.type === 'watch_scan_status' && message.scanStatus.step === 'more' && current.batches.length === 1) {
      cutOff = false; current.clock.jump(20_000);
    }
    return fallback(message);
  }});
  const config = {mode:'catalog', catalogRunId:'catalog-run-fixture'};
  const first = harness.scan('catalog-1', config);
  await harness.clock.flush();
  assertBudget(first, 'more');
  assert.equal(first.value.value.catalog.complete, false);
  assert.equal(first.value.value.catalog.completedCategoryIds.length, 0);
  assert.equal(harness.batches[0].catalog.courses.length, 1);
  assert.equal(harness.batches[0].catalog.courses[0].detailsComplete, true);
  assert.equal(harness.batches[0].observations.length, 0, 'Catalog discovery cannot trigger availability alerts');
  const second = harness.scan('catalog-2', config);
  await harness.clock.flush();
  assert.equal(second.value.ok, true);
  assert.equal(second.value.value.catalog.complete, true);
  assert.deepEqual([...second.value.value.catalog.completedCategoryIds], ['tab_kklx_test']);
  assert.equal(harness.clickCount('query'), 1, 'Catalog continuation retains already acknowledged detail rows');
  const courses = harness.batches.flatMap(batch => batch.catalog.courses);
  assert.equal(courses.length, 3);
  assert.equal(new Set(courses.map(course => course.id)).size, 3);
  assert.ok(harness.batches.every(batch => batch.context.key === '0'.repeat(64)));
  assert.ok(harness.batches.every(batch => batch.catalog.complete === false), 'Only the final acknowledged completion declares the whole catalog complete');
});

test('Unrecognized course-card structure cannot turn real rows into a complete empty catalog', async () => {
  const harness = makeHarness({hidePanels:true, pages:[[classDefinition(1)]]});
  const result = harness.scan('changed-card-structure', {mode:'catalog', catalogRunId:'run-unknown-layout'});
  await harness.clock.flush();
  assert.equal(result.value.ok, true);
  assert.equal(result.value.value.catalog.complete, false);
  assert.equal(result.value.value.catalog.completedCategoryIds.length, 0);
  assert.equal(result.value.value.errors[0].kind, 'dom');
  assert.equal(harness.batches.length, 0);
});

test('A new catalog run refreshes the list instead of borrowing an earlier completed run', async () => {
  const harness = makeHarness({pages:[[classDefinition(1)]]});
  const first = harness.scan('catalog-first', {mode:'catalog', catalogRunId:'run-a'});
  await harness.clock.flush();
  assert.equal(first.value.value.catalog.complete, true);
  const second = harness.scan('catalog-second', {mode:'catalog', catalogRunId:'run-b'});
  await harness.clock.flush();
  assert.equal(second.value.value.catalog.complete, true);
  assert.equal(harness.clickCount('query'), 2);
});

test('Desktop reads multiple portal pages without direct requests or extension network messages', async () => {
  const h = makeHarness({native:true, pages:[[classDefinition(1)], [classDefinition(2)]]});
  const result = h.scan('desktop', {mode:'catalog', catalogRunId:'desktop'});
  await h.clock.flush();
  assert.equal(result.value.value.catalog.complete, true);
  assert.equal(h.batches.flatMap(batch => batch.catalog.courses).length, 2);
  assert.equal(h.clickCount('more'), 1);
  const rows=h.batches.flatMap(batch=>batch.catalog.courses);
  assert.ok(rows.every(row=>row.location==='Room 1' && row.teachers==='Teacher' && !('selection' in row) && !('detailFields' in row)));
  assert.deepEqual(h.batches.filter(batch=>batch.catalog.courses.length).map(batch=>[batch.scanStatus.read,batch.scanStatus.total]),[[1,2],[2,2]]);
  assert.ok(!h.calls.some(({message}) => message.type.startsWith('watch_network')));
});

test('Catalog accepts an opaque class ID replacing its provisional hash after expansion', async () => {
  const actualId = '2027202801ED120201';
  const harness = makeHarness({pages: [[{...classDefinition(1), expandedId: actualId, title: '交叉类别合成课程'}]]});
  const result = harness.scan('opaque-catalog', {mode:'catalog', catalogRunId:'opaque-catalog-run'});
  await harness.clock.flush();
  assert.equal(result.value.ok, true);
  assert.equal(result.value.value.catalog.complete, true);
  assert.equal(harness.clickCount('details'), 1);
  const courses = harness.batches.flatMap(batch => batch.catalog.courses);
  assert.deepEqual(courses.map(course => course.id), [actualId], 'Only the expanded actual ID is stored, preserving uppercase letters');
  assert.equal(courses[0].detailsComplete, true);
  const monitor = harness.scan('opaque-monitor', {targets:{categoryIds:[],classIds:[actualId]},
    targetCourses:[{id:actualId,code:'TEST1000',categoryIds:['tab_kklx_test']}]});
  await harness.clock.flush();
  assert.equal(monitor.value.ok, true);
  assert.equal(monitor.value.value.scope.partial, false);
  const readings = harness.batches.filter(batch => batch.opId === 'opaque-monitor').flatMap(batch => batch.observations);
  assert.deepEqual(readings.map(row => row.id), [actualId], 'Point targets match the same opaque identity after a fresh expansion');
});

test('Budget continuation survives replacement of the first placeholder row without republishing cached counts', async () => {
  let cutOff = true;
  const harness = makeHarness({pages: [[{...classDefinition(1),expandedId:'2027202801ED120201'}], [classDefinition(2)]],
    sendHandler(message, current, fallback) {
      if (cutOff && message.type === 'watch_scan_status' && message.scanStatus.step === 'more' && current.batches.length === 1) {
        cutOff = false;
        current.clock.jump(20_000);
      }
      return fallback(message);
    }});
  const config = {mode:'catalog',catalogRunId:'replaced-row-continuation'};
  const first = harness.scan('before-budget', config);
  await harness.clock.flush();
  assertBudget(first, 'more');
  const firstCourse = harness.batches[0].catalog.courses[0];
  assert.equal(firstCourse.id, '2027202801ED120201');
  const second = harness.scan('after-budget', config);
  await harness.clock.flush();
  assert.equal(second.value.value.catalog.complete, true);
  assert.equal(harness.clickCount('query'), 1, 'Stable course-card anchor allows continuation after its table row was replaced');
  const resumedCourses = harness.batches.filter(batch => batch.opId === 'after-budget').flatMap(batch => batch.catalog.courses);
  assert.equal(resumedCourses.length, 1);
  assert.notEqual(resumedCourses[0].id, firstCourse.id, 'Acknowledged cached rows cannot receive a new observation timestamp');
});

test('Whole-card replacement is resolved by stable identity and resumes after budget without duplicate publication', async () => {
  let cutOff = true;
  const harness = makeHarness({replacePanelOnExpand:true,
    pages:[[{...classDefinition(1),expandedId:'2027202801ED120201'}],[classDefinition(2)]],
    sendHandler(message, current, fallback) {
      if (cutOff && message.type === 'watch_scan_status' && message.scanStatus.step === 'more' && current.batches.length === 1) {
        cutOff = false;
        current.clock.jump(20_000);
      }
      return fallback(message);
    }});
  const config = {mode:'catalog',catalogRunId:'whole-card-run'};
  const first = harness.scan('whole-card-before-budget', config);
  await harness.clock.flush();
  assertBudget(first, 'more');
  assert.equal(harness.batches[0].catalog.courses[0].id, '2027202801ED120201');
  const second = harness.scan('whole-card-after-budget', config);
  await harness.clock.flush();
  assert.equal(second.value.value.catalog.complete, true);
  assert.equal(harness.clickCount('query'), 1);
  const courses = harness.batches.flatMap(batch => batch.catalog.courses);
  assert.equal(courses.length, 2);
  assert.equal(new Set(courses.map(course => course.id)).size, 2, 'Old acknowledged cards are not published with fresh timestamps after replacement');
});

for (const replacePanelOnExpand of [false,true]) {
  test(`Automatic expansion during network wait cannot be clicked again (card replaced: ${replacePanelOnExpand})`, async () => {
    let automatic = false;
    const harness = makeHarness({replacePanelOnExpand,pages:[[{...classDefinition(1),expandedId:'2027202801ED120201'}]],
      sendHandler(message,current,fallback) {
        const phase = current.calls.filter(call => call.message.type === 'watch_scan_status').at(-1)?.message.scanStatus?.step;
        if (!automatic && message.type === 'watch_network_mark' && phase === 'details') {
          automatic = true;
          const oldLink = current.rows[0].closest('.panel').querySelector('.kc_head a.expand_close');
          oldLink.click(); // Simulate the website's own first-card expansion while the reader is waiting.
          if (replacePanelOnExpand) oldLink.isConnected = false;
        }
        return fallback(message);
      }});
    const result = harness.scan('auto-expanded-card', {mode:'catalog',catalogRunId:'auto-expanded-card-run'});
    await harness.clock.flush();
    assert.equal(result.value.value.catalog.complete, true);
    assert.equal(harness.clickCount('details'), 1, 'Only the simulated website expansion occurs; the reader does not collapse it');
    assert.equal(harness.batches[0].catalog.courses[0].id, '2027202801ED120201');
  });
}

test('An automatically opened card with unfinished fields is awaited without closing it', async () => {
  let automatic = false;
  const definition = {...classDefinition(1),expandedId:'2027202801ED120201',teachers:'undefined'};
  const harness = makeHarness({pages:[[definition]],sendHandler(message,current,fallback) {
    const phase = current.calls.filter(call => call.message.type === 'watch_scan_status').at(-1)?.message.scanStatus?.step;
    if (!automatic && message.type === 'watch_network_mark' && phase === 'details') {
      automatic = true;
      current.rows[0].closest('.panel').querySelector('.kc_head a.expand_close').click();
      current.clock.setTimeout(() => { definition.teachers = 'Teacher'; current.notify(); },1000);
    }
    return fallback(message);
  }});
  const result = harness.scan('auto-expanded-partial', {mode:'catalog',catalogRunId:'auto-expanded-partial-run'});
  await harness.clock.advance(1000);
  assert.equal(result.value.value.catalog.complete, true);
  assert.equal(harness.clickCount('details'), 1);
});

test('A whole card that closes late is reopened once after a stable collapsed state', async () => {
  const {harness,state} = lateCollapseHarness();
  const result = harness.scan('late-collapse-recover',{mode:'catalog',catalogRunId:'late-collapse-run'},60000);
  await harness.clock.advance(799);
  assert.equal(harness.clickCount('details'),1,'No immediate toggle during a transient collapsed state');
  await harness.clock.advance(201);
  assert.equal(result.value.value.catalog.complete,true);
  assert.equal(harness.clickCount('details'),2,'One initial expansion plus at most one recovery');
  assert.equal(state.recoveryMarks,1);
  assert.equal(harness.clickCount('query'),1);
});

test('An individually hidden class in an expanded card remains incomplete and is never filtered out', async () => {
  const harness = makeHarness({singlePanel:true,pages:[[classDefinition(1),classDefinition(2)]],
    sendHandler(message,current,fallback) {
      if (message.type === 'watch_scan_status' && message.scanStatus.step === 'details') current.rows[1].style.display='none';
      return fallback(message);
    }});
  const result = harness.scan('hidden-individual',{mode:'catalog',catalogRunId:'hidden-individual-run'},60000);
  await harness.clock.advance(18000);
  assert.equal(result.value.value.catalog.complete,false);
  assert.equal(harness.clickCount('details'),0);
  assert.equal(harness.batches.length,0);
  assert.match(result.value.value.errors[0].message,/公共选修课.*close1.*block.*2 个教学班行.*不可见/);
});

test('A transient closure shorter than 800 ms does not trigger a recovery click', async () => {
  const {harness,state} = lateCollapseHarness({afterCollapse(current) {
    current.clock.setTimeout(() => websiteToggle(current),500);
  }});
  const result = harness.scan('transient-close',{mode:'catalog',catalogRunId:'transient-close-run'},60000);
  await harness.clock.advance(500);
  assert.equal(result.value.value.catalog.complete,true);
  assert.equal(harness.clickCount('details'),1);
  assert.equal(state.recoveryMarks,0);
});

test('Slide animation in an expanded display-block body is awaited without a recovery click', async () => {
  let animated = false;
  const definition = {...classDefinition(1),expandedId:'2027202801SPORT100101',teachers:'undefined'};
  const harness = makeHarness({pages:[[definition]],sendHandler(message,current,fallback) {
    const phase = current.calls.filter(call => call.message.type === 'watch_scan_status').at(-1)?.message.scanStatus?.step;
    if (!animated && phase === 'details' && message.type === 'watch_network_status') {
      animated = true;
      const body = current.rows[0].closest('.panel').querySelector('.panel-body');
      body.style.overflow='hidden'; body.style.height='1px';
      current.rows[0].style.display='none';
      current.clock.setTimeout(() => {
        definition.teachers='Teacher'; body.style.height=''; body.style.overflow='';
        current.rows[0].style.display='block'; current.notify();
      },1000);
    }
    return fallback(message);
  }});
  const result = harness.scan('slide-animation',{mode:'catalog',catalogRunId:'slide-animation-run'},60000);
  await harness.clock.advance(1000);
  assert.equal(result.value.value.catalog.complete,true);
  assert.equal(harness.clickCount('details'),1);
});

test('Cancellation during the recovery network wait prevents its late reply from clicking', async () => {
  const gate=deferred();
  const {harness,state}=lateCollapseHarness({onRecoveryMark:()=>gate.promise});
  const result=harness.scan('cancel-recovery',{mode:'catalog',catalogRunId:'cancel-recovery-run'},60000);
  await harness.clock.advance(1000);
  assert.equal(state.recoveryMarks,1);
  harness.abort('cancel-recovery');
  await harness.clock.flush();
  assert.equal(result.settled,true);
  gate.resolve({ok:true,idle:true,marker:999});
  await harness.clock.flush();
  assert.equal(harness.clickCount('details'),1);
  assert.equal(harness.batches.length,0);
});

test('Recovery cannot outlive the original 18-second detail deadline or click on a late reply', async () => {
  const gate=deferred();
  const {harness,state}=lateCollapseHarness({onRecoveryMark:()=>gate.promise});
  const started=harness.clock.now;
  const result=harness.scan('detail-limit-recovery',{mode:'catalog',catalogRunId:'detail-limit-run'},60000);
  await harness.clock.advance(18000);
  assert.equal(state.recoveryMarks,1);
  assert.equal(result.settled,true);
  assert.equal(result.value.value.catalog.complete,false);
  assert.equal(harness.clock.now-started,18000);
  assert.match(result.value.value.errors[0].message,/公共选修课.*expand1.*none/);
  gate.resolve({ok:true,idle:true,marker:999});
  await harness.clock.flush();
  assert.equal(harness.clickCount('details'),1);
});

test('A card that collapses again after recovery is not reopened a second time', async () => {
  const {harness,state}=lateCollapseHarness({onRecoveryMark(current) {
    const link=current.rows[0].closest('.panel').querySelector('.kc_head a.expand_close');
    const original=link.click;
    link.click=()=>{
      original();
      const before=current.clicks.length;
      original(); // A second website-side collapse immediately follows the recovery.
      current.clicks.splice(before);
    };
  }});
  const result=harness.scan('recovery-limit',{mode:'catalog',catalogRunId:'recovery-limit-run'},60000);
  await harness.clock.advance(2000);
  assert.equal(result.value.value.catalog.complete,false);
  assert.equal(harness.clickCount('details'),2);
  assert.equal(state.recoveryMarks,1);
  assert.match(result.value.value.errors[0].message,/已补展开一次/);
});

test('A card reopened by the website during the recovery mark is rechecked without an extra click', async () => {
  const {harness}=lateCollapseHarness({onRecoveryMark(current) {websiteToggle(current);}});
  const result=harness.scan('recovered-before-mark',{mode:'catalog',catalogRunId:'recovered-before-mark-run'},60000);
  await harness.clock.advance(1000);
  assert.equal(result.value.value.catalog.complete,true);
  assert.equal(harness.clickCount('details'),1);
});

for (const intent of ['category','query','more']) {
  test(`A ${intent} control replaced during network wait is resolved again before its single click`, async () => {
    let replaced = false;
    const harness = makeHarness({categoryLabels:intent === 'category' ? ['类别甲','类别乙'] : ['类别甲'],
      pages:intent === 'more' ? [[classDefinition(1)],[classDefinition(2)]] : [[classDefinition(1)]],
      sendHandler(message,current,fallback) {
        const phase = current.calls.filter(call => call.message.type === 'watch_scan_status').at(-1)?.message.scanStatus?.step;
        if (!replaced && message.type === 'watch_network_mark' && phase === intent) {
          replaced = true;
          current.replaceControl(intent,'tab_kklx_test_1');
        }
        return fallback(message);
      }});
    const result = harness.scan('replaced-'+intent,{mode:'catalog',catalogRunId:'replacement-'+intent});
    await harness.clock.flush();
    assert.equal(replaced,true);
    assert.equal(result.value.value.catalog.complete,true);
    assert.equal(harness.clickCount(intent),1, 'No stale click or replayed read action is permitted');
  });
}

test('A fresh query button still cooling after the network wait is awaited without replay', async () => {
  let replaced = false;
  const harness = makeHarness({pages:[[classDefinition(1)]],sendHandler(message,current,fallback) {
    const phase = current.calls.filter(call => call.message.type === 'watch_scan_status').at(-1)?.message.scanStatus?.step;
    if (!replaced && message.type === 'watch_network_mark' && phase === 'query') {
      replaced = true;
      const {replacement} = current.replaceControl('query');
      replacement.disabled = true;
      current.clock.setTimeout(() => { replacement.disabled = false; current.notify(); },1000);
    }
    return fallback(message);
  }});
  const result = harness.scan('new-query-cooldown',{mode:'catalog',catalogRunId:'new-query-cooldown-run'});
  await harness.clock.advance(1000);
  assert.equal(result.value.value.catalog.complete,true);
  assert.equal(harness.clickCount('query'),1);
});

test('A replaced keyword input is restored immediately before the point-target query', async () => {
  let replaced = false;
  const harness = makeHarness({pages:[[classDefinition(1)]],sendHandler(message,current,fallback) {
    const phase = current.calls.filter(call => call.message.type === 'watch_scan_status').at(-1)?.message.scanStatus?.step;
    if (!replaced && message.type === 'watch_network_mark' && phase === 'query') { replaced = true; current.replaceControl('input'); }
    return fallback(message);
  }});
  const id = classDefinition(1).id;
  const result = harness.scan('point-input-replaced',{targets:{categoryIds:[],classIds:[id]},
    targetCourses:[{id,code:'TEST1000',categoryIds:['tab_kklx_test']}]});
  await harness.clock.flush();
  assert.equal(result.value.value.scope.partial,false);
  assert.equal(harness.input.value,'TEST1000');
  assert.equal(harness.clickCount('query'),1);
});

test('A category change during expansion rejects the otherwise complete replacement card', async () => {
  const harness = makeHarness({replacePanelOnExpand:true,changeCategoryOnExpand:true,categoryLabels:['类别甲','类别乙'],
    pages:[[{...classDefinition(1),expandedId:'2027202801ED120201'}]]});
  const result = harness.scan('category-changed-details');
  await harness.clock.flush();
  assert.equal(result.value.value.scope.partial, true);
  assert.match(result.value.value.errors[0].message, /课程分类已改变/);
  assert.equal(harness.batches.length, 0, 'A complete-looking card in the wrong category cannot enter a target reading');
});

test('Duplicate course-card identities fail closed before details or publication', async () => {
  const harness = makeHarness({pages:[[classDefinition(1),classDefinition(1)]]});
  const result = harness.scan('ambiguous-card', {mode:'catalog',catalogRunId:'ambiguous-card-run'});
  await harness.clock.flush();
  assert.equal(result.value.value.catalog.complete, false);
  assert.match(result.value.value.errors[0].message, /重复课程标识/);
  assert.equal(harness.batches.length, 0);
});

test('An unfinished detail timeout identifies the missing field and actual row count', async () => {
  const harness = makeHarness({pages:[[{...classDefinition(1),title:'教师缺项合成课程',teachers:'undefined'}]]});
  const result = harness.scan('detail-diagnostic', {mode:'catalog',catalogRunId:'detail-diagnostic-run'});
  await harness.clock.advance(18000);
  assert.equal(result.value.value.catalog.complete, false);
  assert.match(result.value.value.errors[0].message, /教师缺项合成课程.*1 个教学班行.*教师字段未加载/);
});

test('Catalog failures cannot starve later categories across budgets after completed tasks are removed', async () => {
  const labels = Array.from({length:11}, (_, index) => '合成类别'+index);
  const harness = makeHarness({categoryLabels:labels,pages:[[classDefinition(1)]],
    sendHandler(message, current, fallback) {
      if (message.type === 'watch_scan_status' && message.scanStatus.step === 'details' &&
          !['合成类别0','合成类别10'].includes(message.scanStatus.category)) {
        current.clock.jump(18000);
        return {ok:false,kind:'dom',message:'合成详情等待失败'};
      }
      return fallback(message);
    }});
  const config = {mode:'catalog',catalogRunId:'fair-catalog-run'};
  const first = harness.scan('fair-catalog-first',config,150000);
  await harness.clock.flush();
  assert.equal(first.value.value.completionReason, 'budget');
  assert.deepEqual([...first.value.value.catalog.completedCategoryIds], ['tab_kklx_test']);
  assert.equal(harness.calls.some(call => call.message.scanStatus?.category === '合成类别10'), false);
  const second = harness.scan('fair-catalog-next',config,150000);
  await harness.clock.flush();
  harness.clock.jump(6000); // Deliver the category-switch cooldown after the later successful category.
  await harness.clock.flush();
  assert.ok(second.value.value.catalog.completedCategoryIds.includes('tab_kklx_test_10'), 'The remaining task key survives filtering out earlier completed categories');
  assert.equal(second.value.value.catalog.complete, false, 'Previously failed categories remain incomplete');
  assert.ok(harness.batches.flatMap(batch => batch.catalog.courses).some(course => course.categoryLabels.includes('合成类别10')));
});

test('Catalog retries skip previously published cards but still read later cards and changed rosters', async () => {
  const pages = [[{...classDefinition(1),expandedId:'2026202701TEST100001'}, {...classDefinition(2), teachers:'undefined'}, classDefinition(3)]];
  const harness = makeHarness({pages});
  const config = {mode:'catalog',catalogRunId:'card-checkpoints'};
  const first = harness.scan('checkpoint-first',config,60000);
  await harness.clock.advance(18000);
  assert.equal(first.value.value.catalog.complete,false);
  assert.equal(harness.batches.flatMap(b=>b.catalog.courses).length,1);
  assert.equal(harness.clickCount('details'),1);
  const second = harness.scan('checkpoint-retry',config,60000);
  await harness.clock.advance(18000);
  assert.equal(second.value.value.catalog.complete,false);
  assert.equal(harness.batches.flatMap(b=>b.catalog.courses).length,1,'Successful earlier card is not republished on retry');
  assert.equal(harness.clickCount('details'),1,'Successful card is not expanded again after the fresh retry query');
  pages[0][1] = classDefinition(2);
  const third = harness.scan('checkpoint-finish',config,60000);
  await harness.clock.flush();
  assert.equal(third.value.value.catalog.complete,true);
  assert.equal(harness.batches.flatMap(b=>b.catalog.courses).length,3);
  const fresh = harness.scan('checkpoint-new-run',{mode:'catalog',catalogRunId:'new-card-checkpoints'},60000);
  await harness.clock.flush();
  assert.equal(fresh.value.value.catalog.complete,true);
  assert.equal(harness.batches.flatMap(b=>b.catalog.courses).length,6,'New run cannot borrow old directory checkpoints');
  assert.equal(harness.clickCount('details'),2);
});

test('Catalog card checkpoints never cross category boundaries', async () => {
  const harness = makeHarness({categoryLabels:['类别甲','类别乙'],pages:[[{...classDefinition(1),expandedId:'2026202701TEST100001'}]]});
  const result = harness.scan('separate-category-checkpoints',{mode:'catalog',catalogRunId:'separate-categories'},60000);
  await harness.clock.advance(6000);
  assert.equal(result.value.value.catalog.complete,true);
  assert.equal(harness.clickCount('details'),2);
  assert.deepEqual(harness.batches.flatMap(b=>b.catalog.courses).map(c=>c.categoryLabels[0]),['类别甲','类别乙']);
});

test('A changed teaching-class roster invalidates a catalog card checkpoint', async () => {
  const pages = [[classDefinition(1), {...classDefinition(2), teachers:'undefined'}]];
  const harness = makeHarness({pages,onClick(kind,current,apply) {
    apply();
    if (kind === 'query' && current.clickCount('query') > 1) {
      current.rows[0].querySelector('td.jxbmc').textContent = '(2026-2027-1)-TEST1000-NEW';
    }
  }});
  const config = {mode:'catalog',catalogRunId:'changed-roster'};
  const first = harness.scan('roster-first',config,60000);
  await harness.clock.advance(18000);
  assert.equal(first.value.value.catalog.complete,false);
  pages[0][1] = classDefinition(2);
  const second = harness.scan('roster-second',config,60000);
  await harness.clock.flush();
  assert.equal(second.value.value.catalog.complete,true);
  assert.equal(harness.batches.flatMap(b=>b.catalog.courses).length,3,'Changed roster must publish the card again');
});

test('A rejected catalog card batch cannot create a reusable checkpoint', async () => {
  let reject = true;
  const harness = makeHarness({pages:[[classDefinition(1)]],sendHandler(message,current,fallback) {
    if (reject && message.type === 'watch_batch') { reject = false; return {ok:false,kind:'dom',message:'Synthetic rejected batch'}; }
    return fallback(message);
  }});
  const config = {mode:'catalog',catalogRunId:'rejected-checkpoint'};
  const first = harness.scan('reject-first',config);
  await harness.clock.flush();
  assert.equal(first.value.value.catalog.complete,false);
  const second = harness.scan('reject-retry',config);
  await harness.clock.flush();
  assert.equal(second.value.value.catalog.complete,true);
  assert.equal(harness.batches.flatMap(b=>b.catalog.courses).length,1);
});

test('A malformed catalog category stays incomplete while later categories finish, then only it is retried', async () => {
  const pagesByCategory = {
    tab_kklx_test: [[classDefinition(1)]],
    tab_kklx_test_1: [[{...classDefinition(2), expandedId:'not/a/class', title:'故障详情合成课程'}]],
    tab_kklx_test_2: [[classDefinition(3)]],
  };
  const harness = makeHarness({categoryLabels:['主修课程','交叉课程','任选课程'], pagesByCategory});
  const config = {mode:'catalog', catalogRunId:'recoverable-category-run'};
  const first = harness.scan('catalog-with-bad-category', config, 60_000);
  await harness.clock.advance(6000);
  assert.equal(first.value.ok, true);
  assert.equal(first.value.value.catalog.complete, false);
  assert.equal(first.value.value.scope.partial, true);
  assert.deepEqual([...first.value.value.catalog.completedCategoryIds], ['tab_kklx_test','tab_kklx_test_2']);
  assert.equal(first.value.value.errors.length, 1);
  assert.match(first.value.value.errors[0].message, /故障详情合成课程.*标识不受支持/);
  assert.equal(first.value.value.errors[0].message.includes('not/a/class'), false, 'Untrusted raw identifiers are not echoed into diagnostics');
  assert.deepEqual(harness.batches.flatMap(batch => batch.catalog.courses).map(course => course.categoryLabels[0]), ['主修课程','任选课程']);
  pagesByCategory.tab_kklx_test_1 = [[{...classDefinition(2), expandedId:'2027202801ED120201'}]];
  const queriesBefore = harness.clickCount('query');
  const second = harness.scan('catalog-retry-only-missing', config, 60_000);
  await harness.clock.advance(6000);
  assert.equal(second.value.value.catalog.complete, true);
  assert.equal(second.value.value.errors.length, 0);
  assert.equal(harness.clickCount('query') - queriesBefore, 1);
  assert.equal(second.value.value.catalog.completedCategoryIds.length, 3);
});

for (const kind of ['auth','network','rate_limit','busy']) {
  test(`Catalog ${kind} failures stop the sweep before later categories`, async () => {
    const harness = makeHarness({categoryLabels:['交叉课程','任选课程'], pages:[[classDefinition(1)]],
      sendHandler(message, current, fallback) {
        if (message.type === 'watch_scan_status' && message.scanStatus.step === 'details') return {ok:false,kind,message:'Synthetic stop'};
        return fallback(message);
      }});
    const result = harness.scan('stop-'+kind, {mode:'catalog',catalogRunId:'stop-run-'+kind});
    await harness.clock.flush();
    assert.equal(result.value.ok, true);
    assert.equal(result.value.value.catalog.complete, false);
    assert.equal(result.value.value.errors[0].kind, kind);
    assert.equal(result.value.value.catalog.completedCategoryIds.length, 0);
    assert.equal(harness.clickCount('category'), 0, 'A session/transport failure cannot be bypassed by changing category');
  });
}

(async () => {
  let passed = 0;
  for (const {name, run} of tests) {
    await run();
    passed++;
    console.log('PASS:', name);
  }
  console.log(JSON.stringify({tests: tests.length, passed, failed: tests.length - passed, realTimers: false, browserRequests: false}));
})().catch(error => { console.error(error); process.exitCode = 1; });
