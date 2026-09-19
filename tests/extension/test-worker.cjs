const APP_VERSION = require('../../src/sjtu_course_watch/resources/extension/manifest.json').version;
'use strict';
// Dependency-free checks for tab ownership, request metadata filtering, and commands.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const listeners = {};
const created = [];
const tabData = new Map();
const event = name => ({addListener: callback => { listeners[name] = callback; }, removeListener: callback => { if (listeners[name] === callback) delete listeners[name]; }});
const chrome = {
  runtime: {id: 'test-extension', getURL: file => 'chrome-extension://test-extension/' + file, onMessage: event('message')},
  storage: {
    local: {get: async () => ({}), set: async () => {}},
    session: {get: async () => ({ownedTabs: {}}), set: async () => {}}
  },
  tabs: {
    create: async options => { const tab = {id: 100 + created.length, status: 'complete', ...options}; created.push(tab); tabData.set(tab.id, tab); return tab; },
    get: async id => { if (!tabData.has(id)) throw Error('No tab'); return tabData.get(id); },
    update: async (id, changes) => Object.assign(tabData.get(id), changes),
    reload: async id => { listeners.updated?.(id, {status:'loading'}); listeners.updated?.(id, {status:'complete'}); }, onUpdated:event('updated'), sendMessage: async () => ({ok: true, version: APP_VERSION, protocol: 'catalog_monitor_v4'}), onRemoved: event('removed')
  },
  action: {setBadgeText: () => {}, setBadgeBackgroundColor: () => {}},
  webRequest: {onBeforeRequest: event('before'), onCompleted: event('complete'), onErrorOccurred: event('error'), onBeforeRedirect: event('redirect')},
  alarms: {onAlarm: event('alarm'), create: () => {}}
};
const context = vm.createContext({chrome, URL, console, setTimeout, clearTimeout, setInterval, clearInterval, crypto: require('node:crypto').webcrypto, WebSocket: class {static OPEN = 1; static CONNECTING = 0; constructor() { throw Error('Unexpected connection before pairing'); }}});
vm.runInContext(fs.readFileSync(path.join(__dirname, '../../src/sjtu_course_watch/resources/extension', 'worker.js'), 'utf8'), context);
const evaluate = code => vm.runInContext(code, context);
(async () => {
  await evaluate('ready');
  assert.equal(evaluate("expectedPage('https://i.sjtu.edu.cn/xsxk/zzxkyzb_cxZzxkYzbIndex.html?gnmkdm=N253512', 'selection')"), true);
  assert.equal(evaluate("expectedPage('https://evil.example/xsxk/zzxkyzb_cxZzxkYzbIndex.html?gnmkdm=N253512', 'selection')"), false);
  assert.equal(evaluate("expectedPage('https://i.sjtu.edu.cn/xsxk/zzxkyzb_cxZzxkYzbIndex.html?gnmkdm=OTHER', 'selection')"), false);
  await evaluate("Promise.all([getOwnedTab('selection'), getOwnedTab('selection')])");
  await evaluate("getOwnedTab('selection')");
  assert.equal(created.length, 1, 'Concurrent setup shares a single dedicated tab');
  assert.equal(new URL(created[0].url).hash, '', 'School pages must use the exact original URL without a fragment');
  assert.equal(created[0].active, false);
  assert.equal(created[0].autoDiscardable, false);
  const updateTab = chrome.tabs.update;
  let optionalUpdates = 0;
  tabData.get(100).autoDiscardable = true;
  evaluate('discardProtectionAttempted.delete(100)');
  chrome.tabs.update = async () => { optionalUpdates++; throw Error('Tabs cannot be edited right now (user may be dragging a tab).'); };
  assert.equal(await evaluate("getOwnedTab('selection')"), 100, 'A rejected optional tab hint cannot fail a read');
  await evaluate("getOwnedTab('selection')");
  assert.equal(optionalUpdates, 1, 'Do not repeatedly edit the tab to set the same optional hint');
  chrome.tabs.update = updateTab;
  evaluate("socket = {readyState:1,send() {}}; connected = true; activeSample = {sourceSocket: socket, deadlineAt: Date.now()+180000, operation: {tabId:100,opId:'metadata-test',deadlineAt:Date.now()+150000}}");
  let reply;
  listeners.message({type: 'watch_network_mark', opId: 'metadata-test'}, {id: chrome.runtime.id, tab: {id: 999}, url: created[0].url}, value => { reply = value; });
  assert.equal(reply, undefined, 'Existing user tabs cannot operate the bridge');
  const url = 'https://i.sjtu.edu.cn/xsxk/zzxkyzb_cxZzxkYzbPartDisplay.html';
  listeners.before({tabId: 999, url, requestId: 'unowned', timeStamp: 1000});
  listeners.before({tabId: 100, url: 'https://i.sjtu.edu.cn/xsxk/zzxkyzbjk_xkBcZyZzxkYzb.html', requestId: 'write', timeStamp: 1000});
  assert.equal(evaluate('requests.size'), 0, 'Only allowlisted read metadata in owned tabs is recorded');
  listeners.before({tabId: 100, url, requestId: 'read', timeStamp: 1000});
  assert.equal(evaluate('requests.size'), 1);
  listeners.complete({tabId: 100, requestId: 'read', statusCode: 200, timeStamp: 1500});
  listeners.message({type: 'watch_network_status', opId: 'metadata-test', marker: 0}, {id: chrome.runtime.id, tab: {id: 100}, url: created[0].url}, value => { reply = value; });
  assert.equal(reply.complete, true);
  assert.equal(reply.at, 1.5);
  listeners.message({type: 'watch_network_status', opId: 'metadata-test', marker: 1}, {id: chrome.runtime.id, tab: {id: 100}, url: created[0].url}, value => { reply = value; });
  assert.equal(reply.complete, false, 'An earlier query cannot satisfy a later sample');
  listeners.before({tabId: 100, url, requestId: 'rate', timeStamp: 2000});
  listeners.complete({tabId: 100, requestId: 'rate', statusCode: 429, timeStamp: 2500});
  listeners.message({type: 'watch_network_status', opId: 'metadata-test', marker: 1}, {id: chrome.runtime.id, tab: {id: 100}, url: created[0].url}, value => { reply = value; });
  assert.equal(reply.kind, 'rate_limit');
  listeners.before({tabId: 100, url, requestId: 'login', timeStamp: 3000});
  listeners.redirect({tabId: 100, requestId: 'login', redirectUrl: 'https://jaccount.sjtu.edu.cn/jaccount/jalogin', timeStamp: 3500});
  listeners.message({type: 'watch_network_status', opId: 'metadata-test', marker: 2}, {id: chrome.runtime.id, tab: {id: 100}, url: created[0].url}, value => { reply = value; });
  assert.equal(reply.kind, 'auth', 'A read request redirected to login pauses monitoring');
  const countBefore = created.length;
  await evaluate("runSample({id:'bad-config',config:{mode:'unsupported'}}, null)");
  assert.equal(created.length, countBefore, 'Malformed commands do not create pages');
  const sent = [];
  const messages = [];
  context.mockSocket = {readyState: 1, send: raw => sent.push(JSON.parse(raw))};
  evaluate('socket = mockSocket; connected = true');
  context.config = {mode: 'availability', monitorRunId:'synthetic-monitor-run', expectedContextKey: 'a'.repeat(64), targets: {categoryIds: ['cat'], classIds: []}, targetCourses: [], sampleTimeoutSeconds: 180};
  context.idObservation = {id:'2027202801ED120201',code:'TEST1000',className:'(2026-2027-1)-TEST1000-01',name:'合成课程',
    selection:12,capacity:20,selectionAt:Date.now()/1000,category:'测试类别',categoryId:'cat',displayState:'numeric'};
  context.idCatalog = {categories:[{id:'cat',label:'测试类别'}],completedCategoryIds:['cat'],complete:true,courses:[{
    ...context.idObservation, categoryIds:['cat'],categoryLabels:['测试类别'],teachers:'测试教师',schedule:'星期一',location:'教室',campus:'校区',department:'学院',
    teachingLanguage:'中文',courseType:'任选',notes:'',credits:2,detailsComplete:true,detailFields:{教师:'测试教师'},observedAt:Date.now()/1000,
  }]};
  for (const id of ['2027202801ED120201', 'legacy_ID-01', 'A'.repeat(32), 'Z'.repeat(128)]) {
    context.idObservation.id = id;
    context.idCatalog.courses[0].id = id;
    const expected = id === 'A'.repeat(32) ? id.toLowerCase() : id;
    assert.equal(evaluate('validObservations([idObservation])[0].id'), expected);
    assert.equal(evaluate('validCatalog(idCatalog).courses[0].id'), expected);
    context.idConfig = {...context.config,targets:{categoryIds:[],classIds:[id]},targetCourses:[{id,code:'TEST1000',categoryIds:['cat']}]};
    assert.doesNotThrow(() => evaluate('validateConfig(idConfig)'));
  }
  for (const id of [undefined,null,12,'','bad/id','-bad','x'.repeat(129)]) {
    context.idObservation.id = id;
    context.idCatalog.courses[0].id = id;
    assert.throws(() => evaluate('validObservations([idObservation])'), error => error.kind === 'dom');
    assert.throws(() => evaluate('validCatalog(idCatalog)'), error => error.kind === 'dom');
  }
  async function waitUntil(check) {
    for (let i = 0; i < 100; i++) { if (check()) return; await new Promise(resolve => setImmediate(resolve)); }
    throw new Error('Condition did not occur');
  }
  chrome.tabs.sendMessage = async (id, message) => {
    messages.push(message);
    if (message.type === 'watch_scan') return new Promise(() => {});
    return {ok: true, version: APP_VERSION, protocol: 'catalog_monitor_v4'};
  };
  const firstRun = evaluate("runSample({id:'first',config}, socket)");
  await waitUntil(() => messages.some(message => message.type === 'watch_scan'));
  const scanCommand = messages.find(message => message.type === 'watch_scan');
  const batch = {type: 'watch_batch', context: {key:'a'.repeat(64), term:'2026-2027-1', round:'第三轮', accountLabel:'测试账号'}, opId: scanCommand.opId,
    observations: [{id: '4F942399877DC5C8E065F8163EE1DCCC', code: 'BUSS1132', className: '(2026-2027-1)-BUSS1132-01', name: '商业模式创新', selection: 35, selectionAt: Date.now() / 1000, category: '公共选修课', categoryId:'cat', capacity:50, displayState:'numeric'}],
    scope: {categories: ['公共选修课'], rowsSeen: 1, enrolledExcluded: 0, partial: true}};
  const ownedSender = {id: chrome.runtime.id, tab: {id: 100}, url: created[0].url};
  const progressBefore = sent.filter(message => message.type === 'sample_progress').length;
  listeners.message(batch, ownedSender, value => { reply = value; });
  assert.equal(reply.ok, true);
  assert.equal(sent.filter(message => message.type === 'sample_progress').length, progressBefore + 1, 'Each accepted fresh batch is forwarded immediately once');
  assert.equal(sent.at(-1).id, 'first');
  assert.equal(sent.at(-1).observations[0].selectionAt, batch.observations[0].selectionAt, 'Forwarding preserves the original read time');
  const acceptedBeforeRejects = sent.length;
  for (const malformed of [
    {...batch, context: {...batch.context, key:'b'.repeat(64)}},
    {...batch, observations:[{...batch.observations[0], categoryId:'other-category'}]},
    {...batch, observations:[{...batch.observations[0], capacity:0}]},
    {...batch, observations:[{...batch.observations[0], capacity:35}]},
    {...batch, context:undefined},
  ]) {
    listeners.message(malformed, ownedSender, value => { reply = value; });
    assert.equal(reply.ok, false, 'Stale account, outside-target, and invalid availability evidence must be refused');
    assert.equal(sent.length, acceptedBeforeRejects);
  }
  const fullBatch = {...batch, observations: [{...batch.observations[0], selection: null, displayState: 'full'}]};
  listeners.message(fullBatch, ownedSender, value => { reply = value; });
  assert.equal(reply.ok, true);
  assert.equal(sent.at(-1).observations[0].selection, null);
  listeners.message({...fullBatch, observations: [{...fullBatch.observations[0], displayState: 'numeric'}]}, ownedSender, value => { reply = value; });
  assert.equal(reply.ok, false, 'Missing count cannot establish numeric availability');
  assert.equal(evaluate("cancelActive('different-id')"), false);
  assert.equal(evaluate('activeSample.cancelled'), false, 'Unrelated cancellation cannot stop an active sample');
  assert.equal(evaluate("cancelActive('first')"), true);
  listeners.message(batch, ownedSender, value => { reply = value; });
  assert.equal(reply.ok, false);
  assert.equal(reply.kind, 'busy');
  assert.equal(sent.filter(message => message.type === 'sample_progress').length, progressBefore + 2, 'Cancelled reads cannot emit more progress');
  await firstRun;
  assert.equal(evaluate('busy'), false);
  assert.equal(evaluate('activeSample'), null);
  assert.equal(messages.filter(message => message.type === 'watch_scan').length, 1, 'Cancellation sends no further batch commands');
  assert.ok(messages.some(message => message.type === 'watch_abort'));
  assert.equal(sent.at(-1).errors[0].kind, 'busy');
  assert.equal(sent.at(-1).observations.length, 0);

  messages.length = 0;
  chrome.tabs.sendMessage = async (id, message) => {
    messages.push(message);
    if (message.type === 'watch_scan') return {ok: true, value: {context: {key:'a'.repeat(64), term:'2026-2027-1', round:'第三轮', accountLabel:'测试账号'}, observations: [], errors: [], scope: {categories: ['公共选修课'], rowsSeen: 20, enrolledExcluded: 0, partial: false}}};
    return {ok: true, version: APP_VERSION, protocol: 'catalog_monitor_v4'};
  };
  await evaluate("runSample({id:'restart',config}, socket)");
  assert.equal(sent.at(-1).scope.rowsSeen, 20, 'A fresh batch succeeds immediately after cancellation');
  assert.equal(sent.at(-1).observations.length, 0, 'Final response does not repeat progress rows');
  assert.equal(messages.filter(message => message.type === 'watch_scan').length, 1);
  assert.equal(created.length, 1, 'Only one selection tab is used');

  for (const id of ['2027202801ED120201','A'.repeat(32)]) {
    context.pointConfig = {...context.config,targets:{categoryIds:[],classIds:[id]},targetCourses:[{id,code:'TEST1000',categoryIds:['cat']}]};
    chrome.tabs.sendMessage = async (tabId, message) => {
      messages.push(message);
      if (message.type === 'watch_scan') return {ok:true,value:{context:batch.context,errors:[],
        observations:[{...context.idObservation,id,selectionAt:Date.now()/1000}],
        scope:{categories:['测试类别'],rowsSeen:1,enrolledExcluded:0,partial:false}}};
      return {ok:true,version:evaluate('VERSION'),protocol:'catalog_monitor_v4'};
    };
    await evaluate("runSample({id:'point-identity',config:pointConfig}, socket)");
    assert.equal(sent.at(-1).errors.length, 0);
    assert.equal(sent.at(-1).observations[0].id, id === 'A'.repeat(32) ? id.toLowerCase() : id,
      'The point-target boundary agrees with normalized observations and preserves opaque-ID case');
  }

  messages.length = 0;
  chrome.tabs.sendMessage = async (id, message) => { messages.push(message); return {ok: true}; };
  await evaluate("runSample({id:'old-reader',config}, socket)");
  assert.equal(sent.at(-1).errors[0].kind, 'version');
  assert.match(sent.at(-1).errors[0].message, /脚本版本较旧/);
  assert.equal(Object.hasOwn(sent.at(-1), 'scope'), false, 'An early failure cannot overwrite earlier coverage with a default empty scope');
  assert.equal(messages.filter(message => message.type === 'watch_scan').length, 0, 'An old content script cannot run a v2 scan');

  messages.length = 0;
  chrome.tabs.sendMessage = async (id, message) => {
    messages.push(message);
    if (message.type === 'watch_probe') return new Promise(() => {});
    return {ok: true, version: APP_VERSION, protocol: 'catalog_monitor_v4'};
  };
  const waitingRun = evaluate("runSample({id:'waiting',config}, socket)");
  await waitUntil(() => messages.some(message => message.type === 'watch_probe'));
  evaluate("cancelActive('waiting')");
  await waitingRun;
  assert.equal(evaluate('busy'), false, 'Cancellation also interrupts readiness waits');
  assert.equal(messages.filter(message => message.type === 'watch_scan').length, 0);

  class MockSocket {
    static OPEN = 1;
    static CONNECTING = 0;
    constructor() { this.readyState = 0; }
    send(raw) { sent.push(JSON.parse(raw)); }
  }
  context.WebSocket = MockSocket;
  evaluate("socket = null; pairedToken = '12345678901234567890123456789012'");
  await evaluate('connect()');
  evaluate("socket.readyState = 1; socket.onopen(); socket.onmessage({data: JSON.stringify({type:'hello_ack'})})");
  const hello = sent.findLast(item => item.type === 'hello');
  assert.equal(hello.protocol, 'catalog_monitor_v4');
  assert.equal(hello.version, APP_VERSION);
  messages.length = 0;
  chrome.tabs.sendMessage = async (id, message) => {
    messages.push(message);
    if (message.type === 'watch_scan') return new Promise(() => {});
    return {ok: true, version: APP_VERSION, protocol: 'catalog_monitor_v4'};
  };
  const disconnectedRun = evaluate("runSample({id:'disconnect',config}, socket)");
  await waitUntil(() => messages.some(message => message.type === 'watch_scan'));
  evaluate("socket.onmessage({data: JSON.stringify({type:'cancel'})})");
  assert.equal(evaluate('activeSample.cancelled'), false, 'A cancel command requires the matching sample id');
  let disconnectMetadata;
  chrome.storage.local.set = async value => { disconnectMetadata = value.lastBridgeDisconnect; };
  evaluate("socket.onclose({code:1006, wasClean:false, reason:'synthetic secret must not persist'}); clearTimeout(reconnectTimer)");
  assert.equal(disconnectMetadata.code, 1006);
  assert.equal(disconnectMetadata.reason, 'unspecified');
  assert.equal(disconnectMetadata.phase, 'query');
  assert.equal(JSON.stringify(disconnectMetadata).includes('synthetic secret'), false);
  await disconnectedRun;
  assert.equal(evaluate('busy'), false, 'Socket close cancels the old operation promptly');
  assert.equal(messages.filter(message => message.type === 'watch_scan').length, 1);

  const invokePopup = message => new Promise(resolve => listeners.message(message, {id: chrome.runtime.id, url: chrome.runtime.getURL('popup.html')}, resolve));
  const owned = JSON.parse(evaluate('JSON.stringify(ownedTabs)'));
  for (const id of Object.values(owned)) tabData.get(id).url = 'https://i.sjtu.edu.cn/xtgl/index_initMenu.html';
  tabData.set(999, {id: 999, url: 'https://i.sjtu.edu.cn/xtgl/index_initMenu.html'});
  evaluate('busy = true');
  assert.equal((await invokePopup({type: 'popup_restore'})).ok, false, 'Cannot restore pages during an active read');
  evaluate('busy = false');
  const createdBeforeRestore = created.length;
  assert.equal((await invokePopup({type: 'popup_restore'})).ok, true);
  assert.equal(created.length, createdBeforeRestore, 'Restore never creates or borrows tabs');
  for (const [role, id] of Object.entries(owned)) assert.equal(evaluate(`expectedPage(${JSON.stringify(tabData.get(id).url)}, ${JSON.stringify(role)})`), true);
  assert.equal(tabData.get(999).url, 'https://i.sjtu.edu.cn/xtgl/index_initMenu.html', 'Restore leaves the user’s existing tab alone');
  assert.equal(evaluate('busy'), false);
  evaluate('socket=mockSocket; connected=true; socket.readyState=1');
  const workId=owned.selection;
  tabData.get(workId).url='https://i.sjtu.edu.cn/xtgl/index_initMenu.html';
  chrome.tabs.sendMessage=async(id,message)=>{
    if(message.type==='watch_probe')return {ok:true,version:APP_VERSION,protocol:'catalog_monitor_v4'};
    if(message.type==='watch_scan')return {ok:true,value:{context:{key:'1'.repeat(64),term:'2026-2027-1',round:'第三轮',accountLabel:'123•••••789'},observations:[],errors:[],scope:{partial:false,categories:[],rowsSeen:0},completionReason:'complete'}};
    return {ok:true};
  };
  await evaluate("runSample({id:'session-check',config:{mode:'session',sessionRunId:'one',sessionAction:'check'}},socket)");
  assert.equal(sent.at(-1).errors.length,0);assert.equal(sent.at(-1).workPage.state,'selection');
  assert.equal(created.length,createdBeforeRestore,'Connection check reuses the owned page');
  assert.equal(tabData.get(999).url,'https://i.sjtu.edu.cn/xtgl/index_initMenu.html');
  tabData.get(workId).url='https://jaccount.sjtu.edu.cn/jaccount/jalogin';
  await evaluate("runSample({id:'session-login',config:{mode:'session',sessionRunId:'two',sessionAction:'open'}},socket)");
  assert.equal(sent.at(-1).errors[0].kind,'auth');assert.equal(tabData.get(workId).url,'https://jaccount.sjtu.edu.cn/jaccount/jalogin','Never reload or replace a login form');
  evaluate('clearInterval(heartbeat); clearTimeout(reconnectTimer)');
  console.log('PASS: dedicated tabs, request freshness, rate/login errors, cancellation identity, cancel/restart, readiness cancellation, disconnect cancellation, owned-page restoration.');
})().catch(error => { console.error(error); process.exitCode = 1; });
