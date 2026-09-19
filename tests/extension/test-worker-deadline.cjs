const APP_VERSION = require('../../src/sjtu_course_watch/resources/extension/manifest.json').version;
'use strict';

// Execute the real worker in a VM with a deterministic clock and Chrome mocks.
// No real timers, browser connections, or school requests are used.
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
  jump(ms) { assert.ok(ms >= 0); this.now += ms; }
  async microtasks(turns = 100) { for (let index = 0; index < turns; index++) await Promise.resolve(); }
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
  const state = {settled: false, error: undefined};
  state.promise = promise.then(value => { state.settled = true; state.value = value; }, error => { state.settled = true; state.error = error; });
  return state;
}

const PAGE = 'https://i.sjtu.edu.cn/xsxk/zzxkyzb_cxZzxkYzbIndex.html?gnmkdm=N253512&layout=default';
const PROBE_OK = {ok: true, version: APP_VERSION, protocol: 'catalog_monitor_v4'};
const SCAN_OK = {ok: true, value: {context: {key:'a'.repeat(64), term:'2026-2027-1', round:'第三轮', accountLabel:'测试账号'}, observations: [], errors: [], scope: {categories: ['公共选修课'], rowsSeen: 0, enrolledExcluded: 0, partial: false}, completionReason: 'complete'}};

async function makeHarness(options = {}) {
  const clock = new FakeClock();
  const listeners = {}, calls = [], sent = [], created = [], updates = [], reloaded = [];
  const tabs = new Map([[100, {id: 100, url: PAGE, status: 'complete', autoDiscardable: false, discarded: false}]]);
  let sendHandler = options.sendHandler, getHandler = options.getHandler;
  let createHandler = options.createHandler, updateHandler = options.updateHandler, reloadHandler = options.reloadHandler, uuid = 0;
  const event = name => ({addListener(callback) { listeners[name] = callback; }, removeListener(callback) { if (listeners[name] === callback) delete listeners[name]; }});
  const chrome = {
    runtime: {id: 'worker-deadline-test', getURL: file => 'chrome-extension://worker-deadline-test/' + file, onMessage: event('message')},
    storage: {local: {get: async () => ({}), set: async () => {}}, session: {get: async () => ({ownedTabs: options.ownedTabs ?? {selection: 100}}), set: async () => {}}},
    tabs: {
      async get(id) {
        calls.push({kind: 'get', id, at: clock.now});
        const fallback = () => { if (!tabs.has(id)) throw new Error('No tab'); return tabs.get(id); };
        return getHandler ? getHandler(id, harness, fallback) : fallback();
      },
      async create(details) {
        calls.push({kind: 'create', details, at: clock.now});
        const fallback = () => ({id: 101 + created.length, status: 'complete', ...details});
        const tab = await (createHandler ? createHandler(details, harness, fallback) : fallback());
        created.push(tab); tabs.set(tab.id, tab); return tab;
      },
      async update(id, changes) {
        updates.push({id, changes, at: clock.now});
        const fallback = () => Object.assign(tabs.get(id), changes);
        return updateHandler ? updateHandler(id, changes, harness, fallback) : fallback();
      },
      async reload(id) { reloaded.push({id, at: clock.now}); const fallback = () => { listeners.updated?.(id, {status:'loading'}); listeners.updated?.(id, {status:'complete'}); }; return reloadHandler ? reloadHandler(id, harness, fallback) : fallback(); },
      onUpdated:event('updated'),
      sendMessage(id, message) {
        calls.push({kind: 'message', id, message, at: clock.now});
        const fallback = () => message.type === 'watch_scan' ? SCAN_OK : message.type === 'watch_probe' ? PROBE_OK : {ok: true};
        try { return Promise.resolve(sendHandler ? sendHandler(message, harness, fallback) : fallback()); }
        catch (error) { return Promise.reject(error); }
      },
      onRemoved: event('removed'),
    },
    action: {setBadgeText() {}, setBadgeBackgroundColor() {}},
    webRequest: {onBeforeRequest: event('before'), onCompleted: event('complete'), onErrorOccurred: event('error'), onBeforeRedirect: event('redirect')},
    alarms: {onAlarm: event('alarm'), create() {}},
  };
  const socket = {readyState: 1, send: raw => sent.push(JSON.parse(raw))};
  const context = vm.createContext({chrome, URL, console, Date: clock.Date,
    setTimeout: clock.setTimeout, clearTimeout: clock.clearTimeout, setInterval: clock.setInterval, clearInterval: clock.clearInterval,
    crypto: {randomUUID: () => 'operation-' + (++uuid)}, mockSocket: socket,
    WebSocket: class {static OPEN = 1; static CONNECTING = 0; constructor() { throw new Error('A real WebSocket must never be opened'); }},
  });
  const evaluate = code => vm.runInContext(code, context);
  const harness = {
    clock, calls, sent, created, updates, reloaded, tabs, evaluate,
    setSendHandler(handler) { sendHandler = handler; },
    setGetHandler(handler) { getHandler = handler; },
    setCreateHandler(handler) { createHandler = handler; },
    setUpdateHandler(handler) { updateHandler = handler; },
    setReloadHandler(handler) { reloadHandler = handler; },
    emitTabUpdated(id, change) { listeners.updated?.(id, change); },
    get observingReload() { return !!listeners.updated; },
    emit(name, details) { return listeners[name](details); },
    run(id = 'sample-test', config = {}) {
      context.runMessage = {id, config: {mode: 'availability', monitorRunId:'synthetic-monitor-run', expectedContextKey: 'a'.repeat(64), targets: {categoryIds: ['cat'], classIds: []}, targetCourses: [], sampleTimeoutSeconds: 180, ...config}};
      return tracked(evaluate('runSample(runMessage, mockSocket)'));
    },
    cancel(id) { context.cancelId = id; return evaluate('cancelActive(cancelId)'); },
    messages(type) { return calls.filter(call => call.kind === 'message' && call.message.type === type); },
    results(id) { return sent.filter(message => message.type === 'sample_result' && (!id || message.id === id)); },
    progress() { return sent.filter(message => message.type === 'sample_progress'); },
    dispatch(message) {
      let reply;
      listeners.message(message, {id: chrome.runtime.id, tab: {id: 100}, url: PAGE}, value => { reply = value; });
      return reply;
    },
    batch(opId, rowsSeen = 2) {
      return {type: 'watch_batch', context: {key:'a'.repeat(64), term:'2026-2027-1', round:'第三轮', accountLabel:'测试账号'}, opId,
        observations: [{id: '4F942399877DC5C8E065F8163EE1DCCC', code: 'TEST1000', className: '(2026-2027-1)-TEST1000-01',
          name: '测试课程', selection: 35, selectionAt: clock.now / 1000, category: '公共选修课', categoryId:'cat', capacity:50, displayState: 'numeric'}],
        scope: {categories: ['公共选修课'], rowsSeen, enrolledExcluded: 0, partial: true}, scanStatus: {category: '公共选修课', step: 'publish'}};
    },
    status(opId) { return {type: 'watch_scan_status', opId, scanStatus: {category: '公共选修课', step: 'more'}}; },
  };
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../../src/sjtu_course_watch/resources/extension', 'worker.js'), 'utf8'), context, {filename: 'worker.js'});
  await evaluate('ready');
  await clock.microtasks();
  evaluate('socket = mockSocket; connected = true');
  return harness;
}

function assertFinished(harness, run, id, kind) {
  assert.equal(run.settled, true, 'The worker operation must settle');
  assert.equal(run.error, undefined);
  const results = harness.results(id);
  assert.equal(results.length, 1, 'Each operation emits exactly one final result');
  assert.equal(results[0].errors[0]?.kind, kind);
  assert.equal(harness.evaluate('busy'), false);
  assert.equal(harness.evaluate('activeSample'), null);
  assert.equal(harness.clock.timers.size, 0, 'Finished work must release all deadline timers');
  return results[0];
}

const tests = [];
function test(name, run) { tests.push({name, run}); }

test('Tab provisioning and probe time are included in the shared deadline; timeout preserves received scope', async () => {
  const provision = deferred(), probe = deferred(), scan = deferred();
  let firstGet = true;
  const harness = await makeHarness({
    getHandler(id, current, fallback) { if (firstGet) { firstGet = false; return provision.promise; } return fallback(); },
    sendHandler(message, current, fallback) {
      if (message.type === 'watch_probe') return probe.promise;
      if (message.type === 'watch_scan') return scan.promise;
      return fallback();
    },
  });
  const startedAt = harness.clock.now;
  const run = harness.run('shared-total');
  await harness.clock.advance(20_000);
  assert.equal(harness.messages('watch_probe').length, 0);
  provision.resolve(harness.tabs.get(100));
  await harness.clock.flush();
  await harness.clock.advance(10_000);
  probe.resolve(PROBE_OK);
  await harness.clock.flush();
  assert.equal(harness.messages('watch_scan').length, 1);
  const command = harness.messages('watch_scan')[0];
  assert.equal(command.at, startedAt + 30_000);
  assert.equal(command.message.deadlineAt, startedAt + 150_000, 'Reader deadline starts at runSample, not after setup');
  assert.equal(harness.evaluate('activeSample.deadlineAt'), startedAt + 175_000);
  assert.equal(harness.dispatch(harness.batch(command.message.opId, 17)).ok, true);
  await harness.clock.advance(120_000);
  assert.equal(run.settled, false, 'Worker allows its final-response grace period after reader budget');
  const progressCount = harness.progress().length;
  assert.equal(harness.dispatch(harness.status(command.message.opId)).kind, 'busy', 'Reader progress is rejected at its own absolute deadline');
  assert.equal(harness.dispatch(harness.batch(command.message.opId)).kind, 'busy');
  assert.equal(harness.progress().length, progressCount);
  await harness.clock.advance(24_999);
  assert.equal(run.settled, false);
  await harness.clock.advance(1);
  const result = assertFinished(harness, run, 'shared-total', 'network');
  assert.equal(result.finishedAt * 1000, startedAt + 175_000, 'Setup must not extend total worker time');
  assert.equal(result.scope.rowsSeen, 17);
  assert.equal(result.scope.partial, true);
  assert.equal(result.scanStatus.step, 'publish');
  assert.equal(result.observations.length, 0, 'Already forwarded observations are not duplicated in the final result');
  assert.ok(harness.messages('watch_abort').some(call => call.message.opId === command.message.opId));
  scan.resolve(SCAN_OK);
  await harness.clock.flush();
  assert.equal(harness.results('shared-total').length, 1);
  assert.equal(harness.progress().length, progressCount);
});

test('A stalled provisioning request expires at the worker total deadline', async () => {
  const gate = deferred();
  const harness = await makeHarness({getHandler: () => gate.promise});
  const run = harness.run('stalled-provision');
  await harness.clock.advance(175_000);
  assertFinished(harness, run, 'stalled-provision', 'network');
  assert.equal(harness.messages('watch_probe').length, 0);
  assert.equal(harness.messages('watch_scan').length, 0);
  gate.resolve({...harness.tabs.get(100), autoDiscardable: true, discarded: true});
  await harness.clock.flush();
  assert.equal(harness.updates.length, 0, 'A late tab reply cannot modify a tab after the sample deadline');
  assert.equal(harness.reloaded.length, 0);
  assert.equal(harness.messages('watch_probe').length, 0);
});

test('A probe that never resolves fails after 18 seconds', async () => {
  const gate = deferred();
  const harness = await makeHarness({sendHandler(message, current, fallback) {
    return message.type === 'watch_probe' ? gate.promise : fallback();
  }});
  const run = harness.run('stalled-probe');
  await harness.clock.advance(17_999);
  assert.equal(harness.messages('watch_probe').length, 1);
  assert.equal(run.settled, false);
  await harness.clock.advance(1);
  const result = assertFinished(harness, run, 'stalled-probe', 'network');
  assert.match(result.errors[0].message, /18 秒/);
  assert.equal(harness.messages('watch_scan').length, 0);
  gate.resolve(PROBE_OK);
  await harness.clock.flush();
  assert.equal(harness.messages('watch_scan').length, 0, 'The late ready reply cannot revive a finished sample');
});

test('The remaining total budget bounds a late-starting probe', async () => {
  const provision = deferred(), probe = deferred();
  let firstGet = true;
  const harness = await makeHarness({
    getHandler(id, current, fallback) { if (firstGet) { firstGet = false; return provision.promise; } return fallback(); },
    sendHandler(message, current, fallback) { return message.type === 'watch_probe' ? probe.promise : fallback(); },
  });
  const run = harness.run('late-start-probe');
  await harness.clock.advance(160_000);
  provision.resolve(harness.tabs.get(100));
  await harness.clock.flush();
  assert.equal(harness.messages('watch_probe').length, 1);
  await harness.clock.advance(15_000);
  const result = assertFinished(harness, run, 'late-start-probe', 'network');
  assert.equal(result.finishedAt, 1_175);
  assert.equal(harness.messages('watch_scan').length, 0);
});

for (const jump of [18_001, 175_001]) {
  test('A probe reply arriving at +' + jump + ' ms cannot bypass delayed deadline timers', async () => {
    const gate = deferred();
    const harness = await makeHarness({sendHandler(message, current, fallback) {
      return message.type === 'watch_probe' ? gate.promise : fallback();
    }});
    const run = harness.run('throttled-probe-' + jump);
    await harness.clock.flush();
    assert.equal(harness.messages('watch_probe').length, 1);
    harness.clock.jump(jump);
    gate.resolve(PROBE_OK);
    await harness.clock.microtasks();
    assertFinished(harness, run, 'throttled-probe-' + jump, 'network');
    assert.equal(harness.messages('watch_scan').length, 0);
    await harness.clock.flush();
    assert.equal(harness.messages('watch_scan').length, 0);
  });
}

test('Wrong, cancelled, and completed operation IDs cannot forward status or batch progress', async () => {
  const gates = new Map();
  const harness = await makeHarness({sendHandler(message, current, fallback) {
    if (message.type === 'watch_scan') { const gate = deferred(); gates.set(message.opId, gate); return gate.promise; }
    return fallback();
  }});
  const first = harness.run('first-operation');
  await harness.clock.flush();
  const oldId = harness.messages('watch_scan')[0].message.opId;
  assert.equal(harness.dispatch(harness.status(oldId)).ok, true);
  assert.equal(harness.dispatch(harness.batch(oldId)).ok, true);
  const before = harness.progress().length;
  for (const message of [harness.status('wrong-operation'), harness.batch('wrong-operation')]) {
    assert.equal(harness.dispatch(message).kind, 'busy');
  }
  assert.equal(harness.cancel('first-operation'), true);
  for (const message of [harness.status(oldId), harness.batch(oldId)]) assert.equal(harness.dispatch(message).kind, 'busy');
  await harness.clock.microtasks();
  assertFinished(harness, first, 'first-operation', 'busy');
  assert.equal(harness.progress().length, before);
  const second = harness.run('second-operation');
  await harness.clock.flush();
  const newId = harness.messages('watch_scan')[1].message.opId;
  assert.notEqual(newId, oldId);
  for (const message of [harness.status(oldId), harness.batch(oldId)]) assert.equal(harness.dispatch(message).kind, 'busy');
  gates.get(oldId).resolve(SCAN_OK);
  await harness.clock.flush();
  assert.equal(second.settled, false, 'An old result cannot settle the new operation');
  assert.equal(harness.progress().length, before);
  assert.equal(harness.dispatch(harness.status(newId)).ok, true);
  assert.equal(harness.dispatch(harness.batch(newId)).ok, true);
  gates.get(newId).resolve(SCAN_OK);
  await harness.clock.flush();
  assertFinished(harness, second, 'second-operation', undefined);
  const after = harness.progress().length;
  for (const message of [harness.status(newId), harness.batch(newId)]) assert.equal(harness.dispatch(message).kind, 'busy');
  assert.equal(harness.progress().length, after);
});

test('Cancelling a pending tab lookup prevents late creation and reload', async () => {
  const gate = deferred();
  const harness = await makeHarness({getHandler: () => gate.promise});
  const run = harness.run('cancel-provision');
  await harness.clock.flush();
  harness.cancel('cancel-provision');
  await harness.clock.microtasks();
  assertFinished(harness, run, 'cancel-provision', 'busy');
  gate.reject(new Error('The saved tab no longer exists'));
  await harness.clock.flush();
  assert.equal(harness.created.length, 0);
  assert.equal(harness.updates.length, 0);
  assert.equal(harness.reloaded.length, 0);
  assert.equal(harness.messages('watch_scan').length, 0);
});

test('An action queued before a local timeout cannot start after that timeout', async () => {
  const harness = await makeHarness();
  const run = tracked(harness.evaluate(`
    globalThis.factoryCalls = 0;
    globalThis.localSample = {sourceSocket: socket, cancelled: false, deadlineAt: Date.now() + 175000, cancellation: new Promise(() => {})};
    duringSample(() => { factoryCalls++; return {ok: true}; }, localSample, Date.now() + 10, 'local deadline reached')
  `));
  harness.clock.jump(11);
  await harness.clock.microtasks();
  assert.equal(run.settled, true);
  assert.equal(run.error?.kind, 'network');
  assert.equal(run.error?.message, 'local deadline reached');
  assert.equal(harness.evaluate('factoryCalls'), 0, 'The deferred API factory must recheck its local deadline before invocation');
  assert.equal(harness.clock.timers.size, 0);
});

test('A rejected API reply after a local deadline retains the timeout classification', async () => {
  const harness = await makeHarness();
  const run = tracked(harness.evaluate(`
    globalThis.localSample = {sourceSocket: socket, cancelled: false, deadlineAt: Date.now() + 175000, cancellation: new Promise(() => {})};
    globalThis.lateFailure = new Promise((resolve, reject) => { globalThis.rejectLateFailure = reject; });
    duringSample(() => lateFailure, localSample, Date.now() + 10, 'local deadline reached')
  `));
  await harness.clock.microtasks();
  harness.clock.jump(11);
  harness.evaluate("rejectLateFailure(new Error('late message port failure'))");
  await harness.clock.microtasks();
  assert.equal(run.settled, true);
  assert.equal(run.error?.kind, 'network');
  assert.equal(run.error?.message, 'local deadline reached');
  assert.equal(harness.clock.timers.size, 0);
});

test('A timed-out lookup releases the provisioning cache and the next sample retries', async () => {
  const gate = deferred();
  let firstGet = true;
  const harness = await makeHarness({getHandler(id, current, fallback) {
    if (firstGet) { firstGet = false; return gate.promise; }
    return fallback();
  }});
  const first = harness.run('cached-lookup-timeout');
  await harness.clock.advance(175_000);
  assertFinished(harness, first, 'cached-lookup-timeout', 'network');
  assert.equal(harness.evaluate('provisioningTabs.size'), 0, 'A permanently pending Chrome promise must not poison the next sample');
  const gets = harness.calls.filter(call => call.kind === 'get').length;
  const second = harness.run('lookup-recovered');
  await harness.clock.flush();
  assertFinished(harness, second, 'lookup-recovered', undefined);
  assert.ok(harness.calls.filter(call => call.kind === 'get').length > gets, 'The new sample must issue a new tabs.get');
  assert.equal(harness.evaluate('provisioningTabs.size'), 0);
  assert.equal(harness.messages('watch_scan').length, 1);
  assert.equal(harness.created.length, 0);
});

test('A hung optional tab update releases the cache and is skipped by the next sample', async () => {
  const gate = deferred();
  const harness = await makeHarness({updateHandler: () => gate.promise});
  harness.tabs.get(100).autoDiscardable = true;
  const first = harness.run('cached-update-timeout');
  await harness.clock.advance(175_000);
  assertFinished(harness, first, 'cached-update-timeout', 'network');
  assert.equal(harness.evaluate('provisioningTabs.size'), 0);
  assert.equal(harness.updates.length, 1);
  const second = harness.run('continue-without-update');
  await harness.clock.flush();
  assertFinished(harness, second, 'continue-without-update', undefined);
  assert.equal(harness.updates.length, 1, 'The optional discard hint is attempted only once for this tab');
  assert.equal(harness.messages('watch_scan').length, 1);
  gate.reject(new Error('The old optional update failed late'));
  await harness.clock.flush();
  assert.equal(harness.messages('watch_scan').length, 1);
  assert.equal(harness.results('cached-update-timeout').length, 1);
  assert.equal(harness.evaluate('ownedTabs.selection'), 100);
});

test('A late old lookup rejection cannot erase a replacement tab owned by a newer sample', async () => {
  const gate = deferred();
  let firstGet = true;
  const harness = await makeHarness({getHandler(id, current, fallback) {
    if (firstGet) { firstGet = false; return gate.promise; }
    return fallback();
  }});
  const first = harness.run('obsolete-lookup');
  await harness.clock.advance(175_000);
  assertFinished(harness, first, 'obsolete-lookup', 'network');
  harness.tabs.delete(100);
  const second = harness.run('replacement-tab');
  await harness.clock.flush();
  assertFinished(harness, second, 'replacement-tab', undefined);
  assert.equal(harness.created.length, 1);
  assert.equal(harness.evaluate('ownedTabs.selection'), 101);
  const updates = harness.updates.length;
  gate.reject(new Error('The original tab lookup failed after replacement'));
  await harness.clock.flush();
  assert.equal(harness.evaluate('ownedTabs.selection'), 101, 'Only a live matching lookup may remove ownership');
  assert.equal(harness.created.length, 1);
  assert.equal(harness.updates.length, updates);
  assert.equal(harness.messages('watch_scan').length, 1);
  assert.equal(harness.evaluate('provisioningTabs.size'), 0);
});

test('Unknown creation results block duplicate creates; a late success only registers ownership', async () => {
  const gate = deferred();
  const harness = await makeHarness({ownedTabs: {}, createHandler: () => gate.promise});
  const first = harness.run('unknown-create');
  await harness.clock.advance(175_000);
  assertFinished(harness, first, 'unknown-create', 'network');
  assert.equal(harness.evaluate('provisioningTabs.size'), 0);
  assert.equal(harness.evaluate('creationReservations.size'), 1);
  assert.equal(harness.calls.filter(call => call.kind === 'create').length, 1);
  const blocked = harness.run('blocked-create');
  await harness.clock.flush();
  const blockResult = assertFinished(harness, blocked, 'blocked-create', 'network');
  assert.match(blockResult.errors[0].message, /创建.*(?:确认|完成|结果)/);
  assert.equal(harness.calls.filter(call => call.kind === 'create').length, 1, 'An unresolved creation must never produce another create request');
  assert.equal(harness.evaluate('provisioningTabs.size'), 0);
  gate.resolve({id: 101, url: PAGE, status: 'complete', autoDiscardable: true, discarded: true});
  await harness.clock.flush();
  assert.equal(harness.evaluate('creationReservations.size'), 0);
  assert.equal(harness.evaluate('ownedTabs.selection'), 101);
  assert.equal(harness.updates.length, 0, 'Late creation records its tab but performs no expired optional update');
  assert.equal(harness.reloaded.length, 0, 'Late creation cannot reload the tab');
  assert.equal(harness.messages('watch_probe').length, 0);
  assert.equal(harness.messages('watch_scan').length, 0);
  const third = harness.run('reuse-late-created-tab');
  await harness.clock.flush();
  assertFinished(harness, third, 'reuse-late-created-tab', undefined);
  assert.equal(harness.calls.filter(call => call.kind === 'create').length, 1);
  assert.equal(harness.messages('watch_scan').length, 1);
  assert.equal(harness.messages('watch_scan')[0].id, 101);
});

test('A late creation failure releases its reservation so a subsequent sample can retry', async () => {
  const gate = deferred();
  const harness = await makeHarness({ownedTabs: {}, createHandler: () => gate.promise});
  const first = harness.run('failed-late-create');
  await harness.clock.advance(175_000);
  assertFinished(harness, first, 'failed-late-create', 'network');
  const blocked = harness.run('wait-for-create-result');
  await harness.clock.flush();
  assertFinished(harness, blocked, 'wait-for-create-result', 'network');
  assert.equal(harness.calls.filter(call => call.kind === 'create').length, 1);
  gate.reject(new Error('Chrome finally reported creation failure'));
  await harness.clock.flush();
  assert.equal(harness.evaluate('creationReservations.size'), 0);
  assert.equal(harness.evaluate('provisioningTabs.size'), 0);
  assert.equal(harness.evaluate('ownedTabs.selection'), undefined);
  harness.setCreateHandler(null);
  const recovered = harness.run('retry-create-after-failure');
  await harness.clock.flush();
  assertFinished(harness, recovered, 'retry-create-after-failure', undefined);
  assert.equal(harness.calls.filter(call => call.kind === 'create').length, 2);
  assert.equal(harness.created.length, 1);
  assert.equal(harness.messages('watch_scan').length, 1);
});

test('The worker sends one idle pulse at 250 ms despite repeated network marks', async () => {
  const gate = deferred();
  const harness = await makeHarness({sendHandler(message, current, fallback) {
    return message.type === 'watch_scan' ? gate.promise : fallback();
  }});
  const run = harness.run('idle-settling');
  await harness.clock.flush();
  const opId = harness.messages('watch_scan')[0].message.opId;
  harness.emit('before', {tabId: 100, url: 'https://i.sjtu.edu.cn/xsxk/zzxkyzb_cxZzxkYzbPartDisplay.html', requestId: 'idle-read', timeStamp: harness.clock.now});
  harness.emit('complete', {tabId: 100, requestId: 'idle-read', statusCode: 200, timeStamp: harness.clock.now});
  const pulses = harness.messages('watch_pulse').length;
  const timers = harness.clock.timers.size;
  for (let index = 0; index < 5; index++) {
    const reply = harness.dispatch({type: 'watch_network_mark', opId});
    assert.equal(reply.ok, true);
    assert.equal(reply.idle, false);
    assert.equal(harness.clock.timers.size, timers + 1, 'Repeated marks share one idle-settle timer');
  }
  await harness.clock.advance(249);
  assert.equal(harness.messages('watch_pulse').length, pulses);
  await harness.clock.advance(1);
  assert.equal(harness.messages('watch_pulse').length, pulses + 1);
  assert.equal(harness.messages('watch_pulse').at(-1).message.opId, opId);
  assert.equal(harness.dispatch({type: 'watch_network_mark', opId}).idle, true);
  assert.equal(harness.clock.timers.size, timers);
  harness.cancel('idle-settling');
  await harness.clock.flush();
  assertFinished(harness, run, 'idle-settling', 'busy');
});

test('Cancelling before the idle-settle deadline clears the pulse without leaking timers', async () => {
  const gate = deferred();
  const harness = await makeHarness({sendHandler(message, current, fallback) {
    return message.type === 'watch_scan' ? gate.promise : fallback();
  }});
  const run = harness.run('cancel-idle-pulse');
  await harness.clock.flush();
  const opId = harness.messages('watch_scan')[0].message.opId;
  harness.emit('before', {tabId: 100, url: 'https://i.sjtu.edu.cn/xsxk/zzxkyzb_cxZzxkYzbPartDisplay.html', requestId: 'cancel-idle-read', timeStamp: harness.clock.now});
  harness.emit('complete', {tabId: 100, requestId: 'cancel-idle-read', statusCode: 200, timeStamp: harness.clock.now});
  assert.equal(harness.dispatch({type: 'watch_network_mark', opId}).idle, false);
  const pulses = harness.messages('watch_pulse').length;
  harness.cancel('cancel-idle-pulse');
  await harness.clock.microtasks();
  assertFinished(harness, run, 'cancel-idle-pulse', 'busy');
  await harness.clock.advance(500);
  assert.equal(harness.messages('watch_pulse').length, pulses, 'A cancelled operation cannot deliver a delayed idle wakeup');
  assert.equal(harness.clock.timers.size, 0);
});

test('New monitor runs reload only the owned tab before probing; same run keeps its scan position', async () => {
  const harness = await makeHarness();
  const first = harness.run('monitor-a', {monitorRunId:'run-a'});
  await harness.clock.flush();
  assert.equal(first.settled, true);
  assert.equal(harness.reloaded.length, 1);
  assert.equal(harness.reloaded[0].id, 100);
  const same = harness.run('monitor-a-next', {monitorRunId:'run-a'});
  await harness.clock.flush();
  assert.equal(same.settled, true);
  assert.equal(harness.reloaded.length, 1, 'Normal sampling does not reset the page every cycle');
  const next = harness.run('monitor-b', {monitorRunId:'run-b'});
  await harness.clock.flush();
  assert.equal(next.settled, true);
  assert.equal(harness.reloaded.length, 2, 'A newly started monitor cannot inherit a prior account DOM');
  assert.equal(harness.observingReload, false);
});

test('Catalog only reloads on a new catalogRunId and keeps bounded-cycle continuation', async () => {
  const harness = await makeHarness({sendHandler(message, current, fallback) {
    if (message.type === 'watch_scan') return {ok:true, value:{...SCAN_OK.value, scope:{...SCAN_OK.value.scope,partial:true},completionReason:'budget',
      catalog:{categories:[{id:'cat',label:'测试'}],courses:[],completedCategoryIds:[],complete:false}}};
    return fallback();
  }});
  const config = {mode:'catalog',catalogRunId:'catalog-a'};
  harness.run('catalog-first', config); await harness.clock.flush();
  assert.equal(harness.reloaded.length, 1);
  await harness.clock.advance(360000);
  harness.run('catalog-later', config); await harness.clock.flush();
  assert.equal(harness.reloaded.length, 1, 'Long catalogs must not lose pagination progress every five minutes');
  harness.run('catalog-new',{...config,catalogRunId:'catalog-b'}); await harness.clock.flush();
  assert.equal(harness.reloaded.length, 2);
});

test('Periodic identity refresh waits for the entire target sweep to finish', async () => {
  let partial = true;
  const harness = await makeHarness({sendHandler(message, current, fallback) {
    if (message.type === 'watch_scan' && partial) return {ok:true,value:{...SCAN_OK.value,scope:{...SCAN_OK.value.scope,partial:true},completionReason:'budget'}};
    return fallback();
  }});
  harness.run('partial-sweep'); await harness.clock.flush();
  await harness.clock.advance(300000);
  partial = false;
  harness.run('remaining-sweep'); await harness.clock.flush();
  assert.equal(harness.reloaded.length, 1, 'A large target range must reach its later categories before a page refresh');
  harness.run('next-sweep'); await harness.clock.flush();
  assert.equal(harness.reloaded.length, 2, 'Refresh current account before the next full sweep');
});

test('Reload completion alone cannot probe an old page without a new loading transition', async () => {
  const harness = await makeHarness({reloadHandler(id, current) { current.emitTabUpdated(id,{status:'complete'}); }});
  const result = harness.run('navigation-barrier'); await harness.clock.flush();
  assert.equal(result.settled, false);
  assert.equal(harness.messages('watch_probe').length, 0);
  harness.emitTabUpdated(999,{status:'loading'}); harness.emitTabUpdated(999,{status:'complete'});
  await harness.clock.flush();
  assert.equal(harness.messages('watch_probe').length, 0, 'Unowned tabs cannot satisfy identity refresh');
  harness.emitTabUpdated(100,{status:'loading'}); harness.emitTabUpdated(100,{status:'complete'});
  await harness.clock.flush();
  assert.equal(result.settled, true);
  assert.equal(harness.messages('watch_scan').length, 1);
  assert.equal(harness.observingReload, false);
});

test('Identity refresh timeout and cancellation remove navigation listeners and block old page reads', async () => {
  const harness = await makeHarness({reloadHandler() {}});
  const expired = harness.run('refresh-timeout'); await harness.clock.advance(18000);
  assert.equal(expired.settled, true);
  assert.equal(harness.results('refresh-timeout')[0].errors[0].kind, 'network');
  assert.equal(harness.messages('watch_probe').length, 0);
  assert.equal(harness.observingReload, false);
  const cancelled = harness.run('refresh-cancel'); await harness.clock.flush();
  harness.cancel('refresh-cancel'); await harness.clock.flush();
  assert.equal(cancelled.settled, true);
  assert.equal(harness.observingReload, false);
  harness.emitTabUpdated(100,{status:'loading'}); harness.emitTabUpdated(100,{status:'complete'});
  await harness.clock.flush();
  assert.equal(harness.messages('watch_probe').length, 0);
});

(async () => {
  let passed = 0;
  for (const {name, run} of tests) { await run(); passed++; console.log('PASS:', name); }
  console.log(JSON.stringify({tests: tests.length, passed, failed: tests.length - passed, realTimers: false, browserRequests: false}));
})().catch(error => { console.error(error); process.exitCode = 1; });
