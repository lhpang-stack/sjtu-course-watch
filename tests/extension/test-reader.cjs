'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
let rows = [];
const observers = [];
const batches = [];
class Observer {
  constructor(callback) { this.callback = callback; observers.push(this); }
  observe() {}
  disconnect() { this.stopped = true; }
}
function cell(textContent, shown = true) {
  return {textContent, isConnected: true, nodeType: 1, style: {display: shown ? 'table-cell' : 'none', visibility: 'visible'}, getClientRects: () => shown ? [{}] : [], closest: () => null};
}
function row(id, selected, displayed, state = 'numeric') {
  const full = cell('已满', state === 'full');
  const numeric = cell(displayed, state === 'numeric');
  const number = cell(String(selected), state === 'numeric');
  const name = cell('(2026-2027-1)-BUSS1132-01');
  const panel = {querySelector: () => cell('商业模式创新')};
  const result = {id: 'tr_' + id, querySelector: selector => ({'td.full': full, 'td.rsxx': numeric, 'font.jxbrs': number, 'td.jxbmc': name})[selector] || null,
    closest: selector => selector === '.panel' ? panel : null};
  number.closest = selector => selector === 'font.jxbrs' ? number : selector === 'tr.body_tr' ? result : null;
  return result;
}
const document = {documentElement: {}, title: '自主选课', body: {innerText: ''}, querySelector: () => null,
  querySelectorAll: selector => selector === 'tr.body_tr' ? rows : []};
const context = vm.createContext({document, location: {hostname: 'i.sjtu.edu.cn', pathname: '/xsxk/zzxkyzb_cxZzxkYzbIndex.html'},
  TextEncoder, getComputedStyle: element => element.style, MutationObserver: Observer, setTimeout, clearTimeout, setInterval, clearInterval, queueMicrotask,
  chrome: {runtime: {id: 'reader-test', onMessage: {addListener() {}}, sendMessage: async message => { if (message.type === 'watch_batch') batches.push(message); return {ok: true}; }}}});
const source = fs.readFileSync(path.join(__dirname, '../../src/sjtu_course_watch/resources/extension', 'reader.js'), 'utf8').replace('  chrome.runtime.onMessage.addListener',
  '  globalThis.testHooks = {displayState, freshTracker, publishRows};\n  chrome.runtime.onMessage.addListener');
vm.runInContext(source, context);
const {displayState, freshTracker, publishRows} = context.testHooks;
(async () => {
  const idA = '4F942399877DC5C8E065F8163EE1DCCC';
  const idB = '4DE88C78449A2487E065F8163EE1DCCC';
  assert.equal(displayState(row(idA, 35, '35/50', 'full'), 35), 'full');
  assert.equal(displayState(row(idA, 35, '35 / 50'), 35), 'numeric');
  assert.equal(displayState(row(idA, 35, '35/0'), 35), 'unknown');
  assert.equal(displayState(row(idA, 35, '35/50', 'collapsed'), 35), 'unknown');
  assert.equal(displayState(row(idA, 35, '35/35'), 35), 'unknown');
  assert.equal(displayState(row(idA, 35, '34/50'), 35), 'unknown');
  assert.equal(displayState(row(idA, null, '', 'full'), null), 'full');
  const old = row(idA, 35, '35/0', 'collapsed');
  rows = [old];
  const appended = freshTracker(true);
  const newer = row(idB, 99, '99/0', 'collapsed');
  rows.push(newer);
  assert.equal(appended.rows().length, 1);
  assert.equal(appended.rows()[0], newer);
  observers.at(-1).callback([{target: old.querySelector('font.jxbrs')}]);
  assert.equal(appended.rows().length, 1, 'Appending does not refresh timestamps on pre-existing rows');
  appended.stop();
  const refreshed = freshTracker(false);
  rows = [row(idA, 34, '34/50')];
  assert.equal(refreshed.rows().length, 1, 'A later normal query can refresh the original class');
  const tally = {seen: new Set(), categories: new Set(), partial: false, errors: []};
  const scope = () => ({categories: [...tally.categories], rowsSeen: tally.seen.size, enrolledExcluded: 0, partial: true});
  const operation = {id: 'batch-read', cancelled: false};
  await publishRows(operation, refreshed.rows(), {id: 'cat', label: '公共选修课'}, tally, scope);
  assert.equal(batches.length, 1);
  assert.equal(batches[0].observations.length, 1);
  assert.equal(batches[0].observations[0].selection, 34);
  assert.equal(batches[0].observations[0].displayState, 'numeric');
  assert.equal(batches[0].observations[0].capacity, 50, 'Numeric availability carries its visible denominator');
  await publishRows(operation, [row(idA, null, '', 'full')], {id: 'cat', label: '公共选修课'}, tally, scope);
  assert.equal(batches.length, 2);
  assert.equal(batches[1].observations[0].selection, null, 'Visible full without a count is valid state evidence, never count zero');
  assert.equal(batches[1].observations[0].displayState, 'full');
  operation.cancelled = true;
  await assert.rejects(publishRows(operation, rows, {id: 'cat', label: '公共选修课'}, tally, scope), error => error.kind === 'busy');
  assert.equal(batches.length, 2, 'Cancellation cannot publish another batch');
  refreshed.stop();
  console.log('PASS: visible full/numeric states, hidden and zero-placeholder rejection, append freshness, refresh freshness, single batch, cancellation.');
})().catch(error => { console.error(error); process.exitCode = 1; });
