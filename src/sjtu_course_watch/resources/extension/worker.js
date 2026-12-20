'use strict';

const BRIDGE = 'ws://127.0.0.1:17321/bridge';
const VERSION = '1.0.0';
const PROTOCOL = 'catalog_monitor_v4';
const PAGES = Object.freeze({
  selection: 'https://i.sjtu.edu.cn/xsxk/zzxkyzb_cxZzxkYzbIndex.html?gnmkdm=N253512&layout=default'
});
const READ_PATHS = Object.freeze({
  selection: new Set([
    '/xsxk/zzxkyzb_cxZzxkYzbPartDisplay.html',
    '/xsxk/zzxkyzbjk_cxJxbWithKchZzxkYzb.html',
    '/xsxk/zzxkyzb_cxZzxkYzbDisplay.html'
  ])
});
let socket, heartbeat, reconnectTimer, reconnectDelay = 1000;
let pairedToken = '', connected = false, busy = false, lastError = '', lastSampleAt = null;
let activeSample = null;
let ownedTabs = {}, serial = 0;
let identityTaskKey = null, identityRefreshedAt = 0, identitySweepFinished = true;
const requests = new Map();
const receipts = new Map();
const provisioningTabs = new Map();
const creationReservations = new Map();
const discardProtectionAttempted = new Set();
const ready = (async () => {
  const local = await chrome.storage.local.get('pairingToken');
  const session = await chrome.storage.session.get('ownedTabs');
  pairedToken = typeof local.pairingToken === 'string' ? local.pairingToken : '';
  ownedTabs = Number.isInteger(session.ownedTabs?.selection) ? {selection: session.ownedTabs.selection} : {};
})();

function failure(kind, message) { return Object.assign(new Error(message), {kind}); }
function assertActive(sample) {
  if (sample.cancelled || socket !== sample.sourceSocket || !connected) throw failure('busy', '本轮查询已取消。');
  if (Date.now() >= sample.deadlineAt) throw failure('network', '本轮批量查询达到总时限；已接收批次仍保留。');
}
function cancelActive(id) {
  const sample = activeSample;
  if (!sample || (id !== undefined && sample.id !== id)) return false;
  sample.cancelled = true;
  sample.resolveCancellation();
  clearIdlePulse(sample.operation);
  if (sample.operation) chrome.tabs.sendMessage(sample.operation.tabId, {type: 'watch_abort', opId: sample.operation.opId}).catch(() => {});
  return true;
}
function clearIdlePulse(operation) {
  if (!operation) return;
  clearTimeout(operation.idlePulseTimer);
  operation.idlePulseTimer = null;
}
function scheduleIdlePulse(sample, waitMs) {
  const operation = sample.operation;
  if (!operation || operation.idlePulseTimer != null) return;
  operation.idlePulseTimer = setTimeout(() => {
    operation.idlePulseTimer = null;
    if (activeSample !== sample || sample.operation !== operation || sample.cancelled ||
        !connected || socket !== sample.sourceSocket || Date.now() >= operation.deadlineAt || Date.now() >= sample.deadlineAt) return;
    chrome.tabs.sendMessage(operation.tabId, {type: 'watch_pulse', opId: operation.opId}).catch(() => {});
  }, Math.max(1, Math.ceil(waitMs)));
}
async function duringSample(action, sample, until = sample.deadlineAt, timeoutMessage = '本轮批量查询达到总时限；已接收批次仍保留。') {
  assertActive(sample);
  const deadline = Math.min(sample.deadlineAt, until);
  const check = () => {
    assertActive(sample);
    if (Date.now() >= deadline) throw failure('network', timeoutMessage);
  };
  let timer;
  try {
    check();
    const value = await Promise.race([
      Promise.resolve().then(() => { check(); return action(); }),
      sample.cancellation.then(() => { throw failure('busy', '本轮查询已取消。'); }),
      new Promise((_, reject) => { timer = setTimeout(() => reject(failure('network', timeoutMessage)), Math.max(0, deadline - Date.now())); })
    ]);
    check();
    return value;
  } catch (error) {
    check();
    throw error;
  } finally { clearTimeout(timer); }
}
function roleForTab(id) { return Object.keys(PAGES).find(role => ownedTabs[role] === id); }
function validScanStatus(status) {
  return status && typeof status.category === 'string' && status.category.length <= 120 &&
    ['category', 'reset', 'query', 'more', 'details', 'reuse', 'publish', 'finish'].includes(status.step);
}
const ID = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/;
const classId = value => typeof value === 'string' && ID.test(value) ? (/^[A-Fa-f0-9]{32}$/.test(value) ? value.toLowerCase() : value) : null;
const CODE = /^[A-Za-z0-9]{2,20}$/;
const boundedString = (value, max = 4000) => typeof value === 'string' && value.length <= max;
function idList(values, pattern = null, max = 10000) {
  return Array.isArray(values) && values.length <= max && values.every(value => boundedString(value, 250) && value.length > 0 && (!pattern || pattern.test(value))) && new Set(values).size === values.length;
}
function validateConfig(config) {
  if (!config || !['catalog', 'availability', 'session'].includes(config.mode) ||
      (config.selectionUrl && config.selectionUrl !== PAGES.selection)) throw failure('dom', '仅支持个人课程目录和目标课程监测配置。');
  if(config.mode==='session' && (!boundedString(config.sessionRunId,150)||!config.sessionRunId||!['open','check'].includes(config.sessionAction)))throw failure('dom','连接检查配置无效。');
  if (config.expectedContextKey !== undefined && !/^[a-f0-9]{64}$/.test(config.expectedContextKey)) throw failure('context', '课程目录身份标识不正确。');
  if (config.mode === 'catalog' && (!boundedString(config.catalogRunId, 150) || !config.catalogRunId)) throw failure('dom', '目录同步缺少任务标识。');
  if(config.cachedClasses && (typeof config.cachedClasses!=='object'||Array.isArray(config.cachedClasses)||Object.keys(config.cachedClasses).length>10000||Object.entries(config.cachedClasses).some(([id,s])=>!classId(id)||! /^[a-f0-9]{32}$/.test(s))))throw failure('context','目录缓存索引无效。');
  if (config.mode === 'availability') {
    if (!boundedString(config.monitorRunId, 150) || !config.monitorRunId) throw failure('dom', '监测任务缺少本轮标识。');
    if (!idList(config.targets?.categoryIds) || !idList(config.targets?.classIds, ID) ||
        !Array.isArray(config.targetCourses) || config.targetCourses.length > 10000 ||
        !config.targetCourses.every(course => course && classId(course.id) && CODE.test(course.code) && idList(course.categoryIds) && course.categoryIds.length)) throw failure('dom', '监测目标配置不正确。');
    if (!config.expectedContextKey) throw failure('context', '开始监测前需要同步个人课程目录。');
  }
}
function validContext(value) {
  if (!value || typeof value.key !== 'string' || !/^[a-f0-9]{64}$/.test(value.key) ||
      !boundedString(value.term, 80) || !value.term || !boundedString(value.round, 120) || !value.round ||
      !boundedString(value.accountLabel, 150)) throw failure('context', '读取结果缺少可验证的学校账号上下文。');
  return {key: value.key,
    ...(/^[a-f0-9]{64}$/.test(value.previousRoundKey)?{previousRoundKey:value.previousRoundKey}:{}),
    ...(/^[a-f0-9]{64}$/.test(value.accountKey)?{accountKey:value.accountKey}:{}), term: value.term, round: value.round, accountLabel: value.accountLabel};
}
function validObservations(values) {
  if (!Array.isArray(values) || values.length > 5000) throw failure('dom', '批量读数格式不正确。');
  return values.map(row => {
    if (!row || !classId(row.id) || !CODE.test(row.code) || !boundedString(row.className, 150) ||
        !boundedString(row.categoryId, 250) || !row.categoryId || !Number.isFinite(row.selectionAt) ||
        !['full', 'numeric', 'unknown'].includes(row.displayState) ||
        !(row.selection === null || Number.isSafeInteger(row.selection) && row.selection >= 0 && row.selection <= 1000000) ||
        !(row.capacity === null || Number.isSafeInteger(row.capacity) && row.capacity > 0 && row.capacity <= 1000000)) throw failure('dom', '部分批量读数格式不正确。');
    if (row.displayState === 'numeric' && !(Number.isSafeInteger(row.selection) && Number.isSafeInteger(row.capacity) && row.selection < row.capacity)) throw failure('dom', '未满读数缺少有效人数和容量。');
    return {id: classId(row.id), code: row.code, className: row.className, name: String(row.name || row.code).slice(0, 150),
      selection: row.selection, capacity: row.capacity, selectionAt: row.selectionAt, category: String(row.category || '').slice(0, 120),
      categoryId: row.categoryId, displayState: row.displayState};
  });
}
function validQueryRefs(refs = {}) {
  if(!refs || typeof refs!=='object' || Array.isArray(refs) || Object.keys(refs).length>100)throw failure('dom','课程查询索引无效。');
  return Object.fromEntries(Object.entries(refs).map(([category,r])=>{
    if(!boundedString(category,250)||!r||!classId(r.courseId)||!boundedString(r.cxbj,20)||!boundedString(r.fxbj,20))throw failure('dom','课程查询索引字段无效。');
    return [category,{courseId:r.courseId,cxbj:r.cxbj,fxbj:r.fxbj}];
  }));
}
function validCatalog(value) {
  if (!value || !Array.isArray(value.categories) || value.categories.length > 200 ||
      !value.categories.every(category => category && boundedString(category.id, 250) && category.id && boundedString(category.label, 120) && category.label) ||
      !idList(value.completedCategoryIds) || typeof value.complete !== 'boolean' || !Array.isArray(value.courses) || value.courses.length > 5000) throw failure('dom', '课程目录格式不正确。');
  const categoryIds = new Set(value.categories.map(category => category.id));
  if (categoryIds.size !== value.categories.length || value.completedCategoryIds.some(id => !categoryIds.has(id)) ||
      value.complete && value.completedCategoryIds.length !== categoryIds.size) throw failure('dom', '课程目录完整性状态不正确。');
  const courses = value.courses.map(course => {
    if(course?.reuse===true) {
      if(!classId(course.id)||!CODE.test(course.code)||!boundedString(course.className,150)||!boundedString(course.name,300)||
        !idList(course.categoryIds)||!course.categoryIds.length||course.categoryIds.some(id=>!categoryIds.has(id))||
        !Number.isFinite(course.observedAt)||!(course.selection===null||Number.isSafeInteger(course.selection)&&course.selection>=0&&course.selection<=1000000))throw failure('dom','目录复用数据无效。');
      return {reuse:true,id:classId(course.id),code:course.code,className:course.className,name:course.name,
        categoryIds:course.categoryIds,selection:course.selection,observedAt:course.observedAt,queryRefs:validQueryRefs(course.queryRefs)};
    }
    if (!course || !classId(course.id) || !CODE.test(course.code) || !boundedString(course.className, 150) ||
        !idList(course.categoryIds) || !course.categoryIds.length || course.categoryIds.some(id => !categoryIds.has(id)) ||
        !Array.isArray(course.categoryLabels) || course.categoryLabels.length !== course.categoryIds.length ||
        !course.categoryLabels.every(label => boundedString(label, 120)) || !Number.isFinite(course.observedAt) ||
        typeof course.detailsComplete !== 'boolean' || !course.detailFields || typeof course.detailFields !== 'object' || Array.isArray(course.detailFields)) throw failure('dom', '部分课程详情格式不正确。');
    const strings = ['name', 'teachers', 'schedule', 'location', 'campus', 'department', 'teachingLanguage', 'courseType', 'notes'];
    if (strings.some(key => !boundedString(course[key])) || Object.keys(course.detailFields).length > 80 ||
        Object.entries(course.detailFields).some(([key, value]) => !boundedString(key, 120) || !boundedString(value))) throw failure('dom', '课程详情字段超出允许范围。');
    for (const key of ['selection', 'capacity']) if (!(course[key] === null || Number.isSafeInteger(course[key]) && course[key] >= 0 && course[key] <= 1000000)) throw failure('dom', '目录人数格式不正确。');
    if (!(course.credits === null || typeof course.credits === 'number' && Number.isFinite(course.credits) && course.credits >= 0 && course.credits <= 1000) ||
        !['full', 'numeric', 'unknown'].includes(course.displayState)) throw failure('dom', '目录课程状态格式不正确。');
    return {id: classId(course.id), code: course.code, className: course.className, ...Object.fromEntries(strings.map(key => [key, course[key]])),
      categoryIds: [...course.categoryIds], categoryLabels: [...course.categoryLabels], credits: course.credits,
      selection: course.selection, capacity: course.capacity, displayState: course.displayState, detailsComplete: course.detailsComplete,
      detailFields: {...course.detailFields}, observedAt: course.observedAt, queryRefs:validQueryRefs(course.queryRefs)};
  });
  return {categories: value.categories.map(category => ({id: category.id, label: category.label})), courses,
    completedCategoryIds: [...value.completedCategoryIds], complete: value.complete};
}
function matchingOperation(sender, message) {
  const sample = activeSample;
  return sample && !sample.cancelled && connected && socket === sample.sourceSocket &&
    sample.operation?.opId === message.opId && sample.operation?.tabId === sender.tab.id &&
    Date.now() < sample.operation.deadlineAt && Date.now() < sample.deadlineAt ? sample : null;
}
function send(message) { if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message)); }
function publishBadge() {
  chrome.action.setBadgeText({text: busy ? '读' : connected ? '联' : pairedToken ? '!' : ''});
  chrome.action.setBadgeBackgroundColor({color: connected ? '#146653' : '#aa482b'});
}
function scheduleReconnect() {
  clearTimeout(reconnectTimer);
  if (!pairedToken) return;
  reconnectTimer = setTimeout(connect, reconnectDelay);
  reconnectDelay = Math.min(30000, reconnectDelay * 2);
}
async function connect() {
  await ready;
  if (!pairedToken || socket?.readyState === WebSocket.OPEN || socket?.readyState === WebSocket.CONNECTING) return;
  const current = new WebSocket(BRIDGE);
  socket = current;
  current.onopen = () => {
    if (socket !== current) return;
    send({type: 'hello', token: pairedToken, protocol: PROTOCOL, version: VERSION});
    clearInterval(heartbeat);
    heartbeat = setInterval(() => send({type: 'ping'}), 20000);
  };
  current.onmessage = event => {
    if (socket !== current || typeof event.data !== 'string' || event.data.length > 8388608) return;
    let message;
    try { message = JSON.parse(event.data); } catch { return; }
    if (message.type === 'hello_ack' || message.type === 'ready') {
      connected = true; lastError = ''; reconnectDelay = 1000; publishBadge();
    } else if (message.type === 'ping') {
      send({type: 'pong'});
    } else if (message.type === 'sample') {
      connected = true;
      runSample(message, current).catch(error => { lastError = error.message; publishBadge(); });
    } else if (message.type === 'cancel') {
      if (message.id !== undefined) cancelActive(message.id);
    } else if (message.type === 'error') {
      lastError = String(message.message || '本机程序拒绝了连接，请检查配对码。').slice(0, 200);
      publishBadge();
    }
  };
  current.onerror = () => { if (socket === current) lastError = '本机程序尚未启动，或连接已中断。'; };
  current.onclose = (event = {}) => {
    if (socket !== current) return;
    const knownReasons = ['authentication failed', 'invalid bridge message', 'heartbeat timeout'];
    const diagnostic = {at: Date.now(), code: Number.isInteger(event.code) ? event.code : null,
      clean: event.wasClean === true, reason: knownReasons.includes(event.reason) ? event.reason : 'unspecified',
      phase: activeSample ? 'query' : connected ? 'connected' : 'connecting', busy};
    chrome.storage.local.set({lastBridgeDisconnect: diagnostic}).catch(() => {});
    lastError = `浏览器连接已关闭（代码 ${diagnostic.code ?? '未知'}）；请检查本机运行记录。`;
    cancelActive();
    connected = false; socket = null; clearInterval(heartbeat); publishBadge(); scheduleReconnect();
  };
}

async function storeTabs() { await chrome.storage.session.set({ownedTabs}); }
async function getOwnedTab(role, sample) {
  if (provisioningTabs.has(role)) return provisioningTabs.get(role);
  // The cached promise itself must settle on cancellation/deadline. Merely
  // racing its caller leaves every later scan stuck on the same hung API call.
  const provision = sample ? duringSample(() => provisionOwnedTab(role, sample), sample) : provisionOwnedTab(role);
  provisioningTabs.set(role, provision);
  try { return await provision; }
  finally { if (provisioningTabs.get(role) === provision) provisioningTabs.delete(role); }
}
async function createOwnedTab(role, sample) {
  if (creationReservations.has(role)) throw failure('network', 'Chrome 尚未确认上一项专用监测页的创建结果，暂不重复建页；收到结果后会自动继续。');
  if (sample) assertActive(sample);
  const reservation = {};
  creationReservations.set(role, reservation);
  // A timed-out create may still create a tab. Keep one reservation until its
  // browser result is known, and adopt a late result without reviving old work.
  const creation = Promise.resolve().then(() => {
    if (sample) assertActive(sample);
    return chrome.tabs.create({url: PAGES[role], active: false});
  }).then(async tab => {
    if (!Number.isInteger(tab?.id)) throw failure('network', 'Chrome 未返回有效的专用监测页。');
    ownedTabs[role] = tab.id;
    if (creationReservations.get(role) === reservation) creationReservations.delete(role);
    await storeTabs();
    return tab;
  }).finally(() => {
    if (creationReservations.get(role) === reservation) creationReservations.delete(role);
  });
  return creation;
}
async function provisionOwnedTab(role, sample) {
  let tab = null;
  if (ownedTabs[role]) {
    const savedId = ownedTabs[role];
    try { tab = await chrome.tabs.get(savedId); }
    catch (error) {
      if (sample) assertActive(sample);
      if (ownedTabs[role] === savedId) delete ownedTabs[role];
    }
  }
  if (!tab) {
    if (sample) assertActive(sample);
    tab = await createOwnedTab(role, sample);
  }
  if (sample) assertActive(sample);
  // This optional hint can fail while the user drags a tab. It must not fail a
  // read, and repeatedly changing the same tab provides no benefit.
  if (tab.autoDiscardable !== false && !discardProtectionAttempted.has(tab.id)) {
    discardProtectionAttempted.add(tab.id);
    await chrome.tabs.update(tab.id, {autoDiscardable: false}).catch(() => {});
  }
  if (sample) assertActive(sample);
  if (tab.discarded) await chrome.tabs.reload(tab.id);
  return tab.id;
}
function expectedPage(url, role) {
  try {
    const actual = new URL(url), expected = new URL(PAGES[role]);
    return actual.origin === expected.origin && actual.pathname === expected.pathname && actual.searchParams.get('gnmkdm') === expected.searchParams.get('gnmkdm');
  } catch { return false; }
}
async function waitForReader(tabId, role, sample) {
  const until = Date.now() + 18000;
  while (Date.now() < until) {
    assertActive(sample);
    const tab = await duringSample(() => chrome.tabs.get(tabId).catch(() => { throw failure('network', '监测标签页已被关闭。'); }), sample, until, '课程页面未能在 18 秒内就绪，请检查网络与登录状态。');
    const url = tab.url || tab.pendingUrl || '';
    if (tab.status === 'complete' && !expectedPage(url, role)) {
      throw failure(/jaccount|login|auth|cas/i.test(url)?'auth':'identity', '工作页尚未进入选课页面，请点击控制台“连接学校”，完成登录后检查连接。');
    }
    if (tab.status === 'complete' && expectedPage(url, role)) {
      try {
        const answer = await duringSample(() => chrome.tabs.sendMessage(tabId, {type: 'watch_probe', role}), sample, until, '课程页面未能在 18 秒内就绪，请检查网络与登录状态。');
        if (answer?.ok) {
          if (answer.protocol !== PROTOCOL || answer.version !== VERSION) throw failure('version', '监测页脚本版本较旧，请刷新扩展专用监测页后再开始。');
          return;
        }
        if (answer?.kind === 'auth') throw failure('auth', answer.message);
      } catch (error) { if (error.kind) throw error; }
    }
    await duringSample(() => new Promise(resolve => setTimeout(resolve, 400)), sample, until, '课程页面未能在 18 秒内就绪，请检查网络与登录状态。');
  }
  throw failure('network', '课程页面未能在 18 秒内就绪，请检查网络与登录状态。');
}
async function ensureFreshIdentity(tabId, config, sample) {
  const key = config.mode + ':' + (config.mode === 'catalog' ? config.catalogRunId : config.mode==='session'?config.sessionRunId:config.monitorRunId);
  const periodic = config.mode === 'availability' && identitySweepFinished && Date.now() - identityRefreshedAt >= 300000;
  if (identityTaskKey === key && !periodic) return;
  assertActive(sample);
  if (roleForTab(tabId) !== 'selection') throw failure('dom', '只能刷新扩展专用选课页。');
  let loading = false, resolveLoaded;
  const loaded = new Promise(resolve => { resolveLoaded = resolve; });
  const onUpdated = (id, change) => {
    if (id !== tabId) return;
    if (change.status === 'loading') loading = true;
    if (loading && change.status === 'complete') resolveLoaded();
  };
  chrome.tabs.onUpdated.addListener(onUpdated);
  try {
    // A resolved tabs.reload only confirms dispatch. Observe a new loading ->
    // complete transition so a still-live old document cannot satisfy the probe.
    const until = Math.min(sample.deadlineAt, Date.now() + 18000);
    await duringSample(() => chrome.tabs.reload(tabId), sample, until, '学校页面刷新未能在 18 秒内完成，请检查网络与登录。');
    await duringSample(() => loaded, sample, until, '学校页面刷新未能在 18 秒内完成，请检查网络与登录。');
    assertActive(sample);
    identityTaskKey = key;
    identityRefreshedAt = Date.now();
    identitySweepFinished = true;
  } finally { chrome.tabs.onUpdated.removeListener(onUpdated); }
}
async function readBatch(tabId, config, sample) {
  const role = 'selection';
  assertActive(sample);
  await waitForReader(tabId, role, sample);
  assertActive(sample);
  const opId = crypto.randomUUID();
  sample.operation = {tabId, opId, deadlineAt: sample.readerDeadlineAt};
  try {
    const result = await duringSample(() => chrome.tabs.sendMessage(tabId, {type: 'watch_scan', role, config, opId, deadlineAt: sample.readerDeadlineAt}), sample);
    if (!result?.ok) throw Object.assign(failure(result?.kind || 'dom', result?.message || '未获得完整课程读数。'), {retryAfterSeconds: result?.retryAfterSeconds});
    return result.value;
  } catch (error) {
    chrome.tabs.sendMessage(tabId, {type: 'watch_abort', opId}).catch(() => {});
    if (sample.cancelled || socket !== sample.sourceSocket) throw failure('busy', '本轮查询已取消。');
    const tab = Date.now() < sample.deadlineAt ? await duringSample(() => chrome.tabs.get(tabId).catch(() => null), sample) : null;
    if (tab && !expectedPage(tab.url, role)) throw failure('auth', '课程页面已跳转到登录。请重新登录并继续监测。');
    throw error.kind ? error : failure('network', '监测页连接中断，请检查该页是否已重新登录。');
  } finally {
    if (sample.operation?.opId === opId) { clearIdlePulse(sample.operation); sample.operation = null; }
  }
}

async function runSample(message, sourceSocket) {
  const startedAt = Date.now() / 1000;
  const response = {type: 'sample_result', id: message.id, startedAt, observations: [], errors: []};
  if (busy) {
    response.errors.push({id: '*', kind: 'busy', message: '上一轮查询尚未完成。'});
    response.finishedAt = Date.now() / 1000;
    send(response); return;
  }
  busy = true; publishBadge();
  const sample = {id: message.id, sourceSocket, cancelled: false, operation: null, deadlineAt: startedAt * 1000 + 175000};
  sample.cancellation = new Promise(resolve => { sample.resolveCancellation = resolve; });
  activeSample = sample;
  try {
    const config = message.config;
    validateConfig(config);
    sample.config = config;
    if (config.sampleTimeoutSeconds !== undefined && (!Number.isFinite(config.sampleTimeoutSeconds) || config.sampleTimeoutSeconds < 30 || config.sampleTimeoutSeconds > 600)) throw failure('dom', '采样超时配置超出范围。');
    const duration = (config.sampleTimeoutSeconds || 180) * 1000;
    sample.deadlineAt = startedAt * 1000 + duration - 5000;
    sample.readerDeadlineAt = startedAt * 1000 + Math.min(150000, Math.max(10000, duration - (config.mode === 'session' ? 10000 : 30000)));
    assertActive(sample);
    const selectionTab = await duringSample(() => getOwnedTab('selection', sample), sample);
    let page = await duringSample(()=>chrome.tabs.get(selectionTab),sample);
    if(config.mode==='session') {
      // Only the extension-owned page may be navigated. Leave a login form intact.
      const url=new URL(page.url||PAGES.selection);
      if(!expectedPage(page.url,'selection') && url.hostname!=='jaccount.sjtu.edu.cn' && !/login|auth|cas/i.test(url.pathname))
        await duringSample(()=>chrome.tabs.update(selectionTab,{url:PAGES.selection}),sample);
      if(config.sessionAction==='open')await duringSample(()=>chrome.tabs.update(selectionTab,{active:true}),sample);
      page=await duringSample(()=>chrome.tabs.get(selectionTab),sample);
    }
    response.workPage={state:expectedPage(page.url,'selection')?'selection':/jaccount|login|auth|cas/i.test(page.url||'')?'login':'other'};
    if(response.workPage.state!=='selection' && page.status==='complete')throw failure('auth','请在工作页完成学校登录，然后点击控制台“检查连接”。');
    await ensureFreshIdentity(selectionTab, config, sample);
    const batch = await readBatch(selectionTab, config, sample);
    assertActive(sample);
    if (!Array.isArray(batch?.observations) || !Array.isArray(batch?.errors) || !batch?.scope) throw failure('dom', '批量读取返回格式不正确。');
    response.observations = validObservations(batch.observations);
    response.errors = batch.errors;
    if (config.mode === 'availability') identitySweepFinished = batch.completionReason !== 'budget' && !batch.scope.partial;
    response.scope = batch.scope;
    response.context = validContext(batch.context);
    if (batch.catalog) response.catalog = validCatalog(batch.catalog);
    if(config.mode==='session' && (batch.catalog||batch.observations.length))throw failure('dom','连接检查不得返回课程读数。');
    if (config.expectedContextKey && response.context.key !== config.expectedContextKey || sample.context && response.context.key !== sample.context.key) throw failure('context', '学校账号、学期或轮次发生变化。');
    if (config.mode === 'catalog' && (!response.catalog || response.observations.length) || config.mode === 'availability' && response.catalog) throw failure('dom', '完成消息类型与当前任务不匹配。');
    if (config.mode === 'availability') {
      const ids = new Set(config.targets.classIds.map(classId)), categories = new Set(config.targets.categoryIds);
      if (response.observations.some(row => !ids.has(row.id) && !categories.has(row.categoryId))) throw failure('dom', '拒绝不属于当前监测范围的完成读数。');
    }
    if (validScanStatus(batch.scanStatus)) response.scanStatus = batch.scanStatus;
    if (['budget', 'complete'].includes(batch.completionReason)) response.completionReason = batch.completionReason;
    if (!sample.cancelled) {
      if (response.observations.length) lastSampleAt = Date.now() / 1000;
      lastError = response.errors[0]?.message || '';
    }
  } catch (error) {
    response.observations = []; delete response.catalog;
    if (sample.config?.mode === 'availability') identitySweepFinished = true;
    if(error.kind==='auth')response.workPage={state:'login'};
    if (!sample.cancelled) lastError = error.message;
    response.errors.push({id: '*', kind: error.kind || 'dom', message: String(error.message).slice(0, 250), retryAfterSeconds: error.retryAfterSeconds});
  } finally {
    response.finishedAt = Date.now() / 1000;
    if (!response.context && sample.context) response.context = sample.context;
    if (!response.scope && sample.scope) response.scope = {...sample.scope, partial: true};
    if (!response.scanStatus && sample.scanStatus) response.scanStatus = sample.scanStatus;
    if (sample.cancelled) { delete response.catalog; delete response.context; response.observations = []; response.errors = [{id: '*', kind: 'busy', message: '本轮查询已取消。'}]; }
    if (socket === sourceSocket) send(response);
    if (activeSample === sample) activeSample = null;
    busy = false; publishBadge();
  }
}

// Only completion metadata for allowlisted read requests in our own tabs is kept.
chrome.webRequest.onBeforeRequest.addListener(details => {
  const role = roleForTab(details.tabId);
  if (!role) return;
  const path = new URL(details.url).pathname;
  if (!READ_PATHS[role].has(path)) return;
  requests.set(details.requestId, {serial: ++serial, tabId: details.tabId, role, path, startedAt: details.timeStamp});
}, {urls: ['https://i.sjtu.edu.cn/*'], types: ['xmlhttprequest']});
function finishRequest(details, error) {
  const request = requests.get(details.requestId);
  if (!request) return;
  requests.delete(details.requestId);
  const entries = receipts.get(details.tabId) || [];
  entries.push({...request, status: details.statusCode || 0, error: error || null, completedAt: details.timeStamp / 1000});
  receipts.set(details.tabId, entries.slice(-60));
  chrome.tabs.sendMessage(details.tabId, {type: 'watch_pulse'}).catch(() => {});
}
chrome.webRequest.onCompleted.addListener(details => finishRequest(details, null), {urls: ['https://i.sjtu.edu.cn/*'], types: ['xmlhttprequest']});
chrome.webRequest.onErrorOccurred.addListener(details => finishRequest(details, '请求未完成'), {urls: ['https://i.sjtu.edu.cn/*'], types: ['xmlhttprequest']});
chrome.webRequest.onBeforeRedirect.addListener(details => {
  const request = requests.get(details.requestId);
  if (!request) return;
  let redirected;
  try { redirected = new URL(details.redirectUrl); } catch { return; }
  if (redirected.hostname === 'jaccount.sjtu.edu.cn' || /\/(?:login|cas|auth)(?:[\/_\.]|$)/i.test(redirected.pathname)) {
    requests.delete(details.requestId);
    const entries = receipts.get(details.tabId) || [];
    entries.push({...request, status: 401, error: '查询被重定向到登录', completedAt: details.timeStamp / 1000});
    receipts.set(details.tabId, entries.slice(-60));
    chrome.tabs.sendMessage(details.tabId, {type: 'watch_pulse'}).catch(() => {});
  }
}, {urls: ['https://i.sjtu.edu.cn/*'], types: ['xmlhttprequest']});
chrome.tabs.onRemoved.addListener(tabId => {
  const role = roleForTab(tabId);
  if (role) {
    delete ownedTabs[role]; receipts.delete(tabId); discardProtectionAttempted.delete(tabId);
    for (const [id, request] of requests) if (request.tabId === tabId) requests.delete(id);
    storeTabs();
  }
});

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || !message || typeof message.type !== 'string') return;
  if (sender.tab) {
    const role = roleForTab(sender.tab.id);
    if (!role || !expectedPage(sender.url, role)) return;
    const sample = matchingOperation(sender, message);
    if (['watch_network_mark', 'watch_network_status', 'watch_batch', 'watch_scan_status'].includes(message.type) && !sample) {
      reply({ok: false, kind: 'busy', message: '这项读取所属采样已结束。'}); return;
    }
    if (message.type === 'watch_network_mark') {
      const latest = (receipts.get(sender.tab.id) || []).at(-1)?.completedAt || 0;
      const inflight = Array.from(requests.values()).some(request => request.tabId === sender.tab.id);
      const quietRemaining = latest * 1000 + 250 - Date.now();
      const idle = !inflight && quietRemaining <= 0;
      if (!inflight && quietRemaining > 0) scheduleIdlePulse(sample, quietRemaining);
      reply({ok: true, idle, marker: serial}); return;
    }
    if (message.type === 'watch_scan_status') {
      if (!validScanStatus(message.scanStatus)) { reply({ok: false, kind: 'dom', message: '查询步骤格式不正确。'}); return; }
      sample.scanStatus = {...message.scanStatus};
      send({type: 'sample_progress', id: sample.id, observations: [], scanStatus: sample.scanStatus});
      reply({ok: true}); return;
    }
    if (message.type === 'watch_batch') {
      try {
        if (!message.scope || typeof message.scope !== 'object') throw failure('dom', '批量数据格式不正确。');
        const context = validContext(message.context);
        if (sample.config.expectedContextKey && sample.config.expectedContextKey !== context.key || sample.context && sample.context.key !== context.key) throw failure('context', '学校账号、学期或轮次发生变化。');
        const observations = validObservations(message.observations);
        const catalog = message.catalog ? validCatalog(message.catalog) : undefined;
        if (sample.config.mode === 'catalog' && (!catalog || observations.length) || sample.config.mode === 'availability' && catalog) throw failure('dom', '读取结果类型与当前任务不匹配。');
        if (sample.config.mode === 'availability') {
          const ids = new Set(sample.config.targets.classIds.map(classId)), categories = new Set(sample.config.targets.categoryIds);
          if (observations.some(row => !ids.has(row.id) && !categories.has(row.categoryId))) throw failure('dom', '拒绝不属于当前监测范围的读数。');
        }
        sample.context = context;
        sample.scope = {...message.scope};
        if (validScanStatus(message.scanStatus)) sample.scanStatus = {...message.scanStatus};
        send({type: 'sample_progress', id: sample.id, observations, context, ...(catalog ? {catalog} : {}), scope: sample.scope,
          ...(sample.scanStatus ? {scanStatus: sample.scanStatus} : {})});
        if (observations.length || catalog?.courses.length) lastSampleAt = Date.now() / 1000;
        reply({ok: true});
      } catch (error) { reply({ok: false, kind: error.kind || 'dom', message: error.message}); }
      return;
    }
    if (message.type === 'watch_network_status' && Number.isInteger(message.marker)) {
      const entries = (receipts.get(sender.tab.id) || []).filter(entry => entry.serial > message.marker);
      const bad = entries.find(entry => entry.status === 429 || entry.status === 401 || entry.status === 403 || entry.status >= 500 || entry.error);
      if (bad) reply({ok: false, kind: bad.status === 429 ? 'rate_limit' : [401, 403].includes(bad.status) ? 'auth' : 'network', message: bad.status === 429 ? '网站限制查询频率，已停止本轮。' : '课程查询请求失败，请检查网络与登录。'});
      else reply({ok: true, complete: entries.some(entry => entry.status >= 200 && entry.status < 300) &&
        !Array.from(requests.values()).some(request => request.tabId === sender.tab.id && request.serial > message.marker), at: entries.at(-1)?.completedAt});
      return;
    }
    return;
  }
  if (sender.url !== chrome.runtime.getURL('popup.html')) return;
  (async () => {
    await ready;
    if (message.type === 'popup_status') return {ok: true, status: {connected, busy, paired: !!pairedToken, lastError, lastSampleAt, tabs: ownedTabs, version: VERSION, protocol: PROTOCOL}};
    if (message.type === 'popup_pair') {
      if (typeof message.token !== 'string' || !/^[A-Za-z0-9_\-]{20,256}$/.test(message.token)) throw new Error('请粘贴控制台显示的完整配对码。');
      pairedToken = message.token;
      await chrome.storage.local.set({pairingToken: pairedToken});
      cancelActive();
      const previous = socket; socket = null; connected = false; previous?.close();
      clearInterval(heartbeat); clearTimeout(reconnectTimer); reconnectDelay = 1000;
      await connect(); return {ok: true};
    }
    if (message.type === 'popup_restore') {
      if (busy) throw new Error('请先在控制台暂停监测，等待当前查询结束后再恢复页面。');
      busy = true; publishBadge();
      try {
        let restored = 0;
        for (const role of Object.keys(PAGES)) {
          const tabId = ownedTabs[role];
          if (!tabId) continue;
          const tab = await chrome.tabs.get(tabId).catch(() => null);
          if (!tab) { delete ownedTabs[role]; continue; }
          await chrome.tabs.update(tabId, {url: PAGES[role], active: false});
          restored++;
        }
        await storeTabs();
        if (!restored) throw new Error('没有可恢复的监测页，请直接在控制台开始；程序将新建专用页面。');
        return {ok: true};
      } finally {
        busy = false; publishBadge();
      }
    }
    if (message.type === 'popup_show' && Object.hasOwn(PAGES, message.role)) {
      const tabId = ownedTabs[message.role];
      if (!tabId) throw new Error('启动监测后将创建专用标签页。');
      const tab = await chrome.tabs.update(tabId, {active: true});
      if (tab.windowId) await chrome.windows.update(tab.windowId, {focused: true});
      return {ok: true};
    }
    throw new Error('不支持的操作。');
  })().then(reply, error => reply({ok: false, message: error.message}));
  return true;
});
chrome.alarms.onAlarm.addListener(alarm => { if (alarm.name === 'watch-reconnect') connect(); });
chrome.alarms.create('watch-reconnect', {periodInMinutes: 1});
ready.then(connect);
