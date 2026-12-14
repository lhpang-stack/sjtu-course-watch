'use strict';
// Product-level read adapter checks use synthetic DOM only. No school or user data.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const {webcrypto} = require('node:crypto');
const account = {value: 'synthetic-account-1234'};
const body = {innerText: '2026-2027 学年 1 学期 第三轮 （选课时间：fixture）'};
const document = {body, title: '自主选课', documentElement: {}, querySelector: () => null, querySelectorAll: () => [], getElementById: id => id === 'xh' ? account : null};
const context = vm.createContext({document, location: {hostname: 'i.sjtu.edu.cn', pathname: '/xsxk/zzxkyzb_cxZzxkYzbIndex.html'},
  crypto: webcrypto, TextEncoder, Uint8Array, setTimeout, clearTimeout, setInterval, clearInterval, queueMicrotask,
  getComputedStyle: e => e.style, MutationObserver: class {observe() {} disconnect() {}},
  chrome: {runtime: {id: 'catalog-test', onMessage: {addListener() {}}, sendMessage: async () => ({ok:true})}}});
const source = fs.readFileSync(path.join(__dirname, '../../src/sjtu_course_watch/resources/extension', 'reader.js'), 'utf8').replace('  chrome.runtime.onMessage.addListener',
  '  globalThis.hooks = {timetableBuffer, readContext, buildTasks, courseRow, observedRow, safeClick};\n  chrome.runtime.onMessage.addListener');
vm.runInContext(source, context);
const {readContext, buildTasks, courseRow, observedRow, safeClick} = context.hooks;
function cell(textContent, visible = true) {
  return {textContent, isConnected: true, style: {display: visible ? 'block' : 'none', visibility: 'visible'}, getClientRects: () => visible ? [{}] : []};
}
function makeRow({state = 'numeric', count = '12', capacity = '20', teachers = '甲老师', schedule = '星期一第1-2节', shown = true} = {}) {
  const fields = {'td.jxbmc': cell('(2026-2027-1)-TEST1000-01'), 'td.jsxmzc': cell(teachers), 'td.sksj': cell(schedule),
    'td.jxdd': cell('教室'), 'td.kkxymc': cell('学院'), 'td.xqumc': cell('校区'), 'td.xkbz': cell(''),
    'td.kcxz': cell('任选'), 'td.skfsmc': cell('中文'), 'td.jxbxf': cell('2.5'), 'font.jxbrs': cell(count),
    'font.jxbrl': cell(capacity), 'td.full': cell('已满', state === 'full'), 'td.rsxx': cell(`${count}/${capacity}`, state === 'numeric'),
    'td.do_jxb_id': cell('DO_NOT_COPY_OPERATION_TOKEN'), 'td.an': cell('选课')};
  return {...cell('', shown), id: 'tr_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA', querySelector: selector => fields[selector] || null,
    closest: selector => selector === '.panel' ? {querySelector: () => cell('测试课程')} : null};
}
(async () => {
  const published=[], cursor=[];
  let refuse=false;
  const buffer=context.hooks.timetableBuffer(async (rows,count)=>{
    if(refuse)throw Error('interrupted');
    published.push({count,rows:[...rows]});
  },id=>cursor.push(id));
  await buffer.add(1,['a','b']);
  assert.deepEqual(cursor,[1]);
  await buffer.add(2,['c']);
  assert.deepEqual(cursor,[1]);
  refuse=true;
  await assert.rejects(buffer.flush(),/interrupted/);
  assert.deepEqual(cursor,[1]);
  refuse=false;
  await buffer.flush();
  for(let i=3;i<=8;i++)await buffer.add(i,[i]);
  assert.deepEqual(cursor,[1,2,3,4,5,6,7,8]);
  assert.deepEqual(published.map(x=>x.count),[1,1,6]);
  assert.deepEqual(published.flatMap(x=>x.rows),['a','b','c',3,4,5,6,7,8]);
  const operation = {id: 'fixture', deadlineAt: Date.now()+60000};
  for(const placeholder of ['0','---','undefined','NULL','加载中…']){
    account.value=placeholder;
    await assert.rejects(readContext(operation),error=>error.kind==='identity');
  }
  account.value='synthetic-account-1234';
  const first = await readContext(operation);
  assert.match(first.key, /^[a-f0-9]{64}$/);
  assert.equal(first.term, '2026-2027-1');
  assert.equal(first.round, '第三轮');
  assert.equal(first.accountLabel, 'syn*****234');
  assert.equal(JSON.stringify(first).includes(account.value), false, 'Raw student identifier must never cross the bridge');
  const heading=body.innerText;
  body.innerText=heading.replace('fixture','2026-12-14 13:00:00 - 2026-12-16 09:00:00');
  const timed=await readContext(operation);
  assert.equal(timed.startsAt,'2026-12-14 13:00:00');
  assert.equal(timed.endsAt,'2026-12-16 09:00:00');
  assert.equal(timed.key,first.key);
  body.innerText=heading;
  account.value = 'another-synthetic-account-1234';
  assert.notEqual((await readContext(operation)).key, first.key, 'Names/suffixes are not account identity');
  account.value = 'synthetic-account-1234'; body.innerText = '2026-2027 学年 1 学期 第四轮 （选课时间：fixture）';
  assert.notEqual((await readContext(operation)).key, first.key, 'A changed round invalidates old course targets');
  account.value = '';
  body.innerText = '缴费 查询 重置条件 对不起，当前不属于选课阶段，如有需要，请与管理员联系！';
  await assert.rejects(readContext(operation), error => error.kind === 'outside_period');
  const closed = body.innerText;
  for (const [notice,kind] of [['请 重 新 登 录','auth'],['系统正在维护','network'],['请求过于频繁','rate_limit']]) {
    body.innerText = closed + notice;
    await assert.rejects(readContext(operation), error => error.kind === kind);
  }
  const queryAll = document.querySelectorAll;
  document.querySelectorAll = selector => selector.includes('.modal') ? [cell('系统维护中，请稍后再试')] : [];
  body.innerText = closed;
  await assert.rejects(readContext(operation), error => error.kind === 'network');
  document.querySelectorAll = selector => selector.includes('password') ? [cell('',false),cell('')] : [];
  await assert.rejects(readContext(operation), error => error.kind === 'auth');
  document.querySelectorAll = queryAll;
  body.innerText += ' 请重新登录';
  await assert.rejects(readContext(operation), error => error.kind === 'auth');
  body.innerText = '';
  await assert.rejects(readContext(operation), error => error.kind === 'identity');
  account.value = 'fixture'; body.innerText = '登录';
  await assert.rejects(readContext(operation), error => error.kind === 'identity');
  body.innerText = '2026-2027 学年 1 学期 第三轮 （选课时间：fixture）';
  const categories = [{id: 'tab_kklx_06_A', label: '板块甲'}, {id: 'tab_kklx_06_B', label: '板块乙'}, {id: 'tab_kklx_11_C', label: '公选'}];
  const A = 'a'.repeat(32), B = 'b'.repeat(32), C = 'c'.repeat(32);
  const tasks = buildTasks({mode:'availability', targets:{categoryIds:['tab_kklx_11_C'], classIds:[A,B,C]},
    targetCourses:[{id:A,code:'TEST1000',categoryIds:['tab_kklx_06_A']},{id:B,code:'TEST1000',categoryIds:['tab_kklx_06_A']},{id:C,code:'OTHER2000',categoryIds:['tab_kklx_11_C']}]}, categories);
  assert.equal(tasks.length, 2, 'Union selection avoids scanning unrelated categories or re-querying category-covered point classes');
  assert.equal(tasks[0].category.id, 'tab_kklx_11_C');
  assert.equal(tasks[1].keyword, 'TEST1000');
  assert.deepEqual([...tasks[1].targetIds], [A,B], 'Multiple classes of one course share a read-only keyword query');
  assert.equal(tasks.some(task => task.category.id === 'tab_kklx_06_B'), false, 'Same category code does not conflate different board tabs');
  assert.throws(() => buildTasks({mode:'availability', targets:{categoryIds:['missing'],classIds:[]},targetCourses:[]}, categories), error => error.kind === 'context');
  const row = makeRow();
  const course = courseRow(row, categories[0]);
  assert.equal(course.id, A);
  row.id = 'tr_2027202801ED120201';
  assert.equal(courseRow(row, categories[0]).id, '2027202801ED120201');
  for (const bad of ['bad/id', '-invalid', 'x'.repeat(129), '']) {
    row.id = 'tr_' + bad;
    assert.throws(() => courseRow(row, categories[0]), error => error.kind === 'dom' && /测试课程.*标识不受支持/.test(error.message));
  }
  row.id = 'tr_' + A;
  assert.equal(course.detailsComplete, true);
  assert.equal(course.teachers, '甲老师');
  assert.equal(course.schedule, '星期一第1-2节');
  assert.equal(course.credits, 2.5);
  assert.equal(course.notes, '');
  assert.equal(course.capacity, 20);
  assert.equal(JSON.stringify(course).includes('DO_NOT_COPY'), false, 'Never serialize hidden action tokens');
  assert.equal(JSON.stringify(course).includes('选课"'), false, 'Action buttons do not enter course metadata');
  assert.equal(courseRow(makeRow({shown:false}), categories[0]).detailsComplete, false, 'Collapsed placeholders cannot complete the catalog');
  assert.equal(courseRow(makeRow({teachers:'undefined'}), categories[0]).detailsComplete, false);
  assert.equal(observedRow(makeRow({capacity:'0'}), categories[0]).displayState, 'unknown');
  assert.equal(observedRow(makeRow({count:'',capacity:'20'}), categories[0]).selection, null, 'Unknown count stays unknown');
  assert.equal(observedRow(makeRow({state:'full',count:'',capacity:'0'}), categories[0]).displayState, 'full');
  let clicks = 0;
  const control = {...cell('展开关闭'), disabled:false, getAttribute:()=>null,
    matches: selector => selector === '.kc_head a.expand_close',
    closest: () => ({getAttribute:()=> 'loadJxbxxZzxk(this)'}), click:()=>{clicks++;}};
  safeClick(control, 'details', operation);
  assert.equal(clicks, 1);
  control.closest = () => ({getAttribute:()=> 'submitEnrollment(this)'});
  assert.throws(()=>safeClick(control,'details',operation),error=>error.kind==='dom');
  control.textContent='选课';
  assert.throws(()=>safeClick(control,'details',operation),error=>error.kind==='dom');
  assert.equal(clicks, 1, 'Enrollment and unexpected handlers cannot be clicked');
  control.textContent = '展开关闭';
  control.closest = () => ({getAttribute:()=> 'loadJxbxxZzxk(this)'});
  operation.scanStatus = {category:'合成类别',step:'details'};
  const assertClickReason = (element, reason) => assert.throws(() => safeClick(element,'details',operation),
    error => error.kind === 'dom' && error.message.includes('合成类别  展开详情控件') && error.message.includes(reason));
  assertClickReason(null,'不存在');
  control.isConnected = false; assertClickReason(control,'已脱离当前页面'); control.isConnected = true;
  control.style.display = 'none'; assertClickReason(control,'当前不可见'); control.style.display = 'block';
  control.disabled = true; assertClickReason(control,'已被页面禁用'); control.disabled = false;
  control.getAttribute = name => name === 'aria-disabled' ? 'true' : null;
  assertClickReason(control,'被页面标为不可操作');
  assert.equal(clicks,1,'Precise diagnostics never attempt an unavailable control');
  console.log('PASS: account/term/round context, no raw account/token export, category/class union planning, same-code category isolation, details completeness, unknown capacity, strict read-only detail clicks.');
})().catch(error => {console.error(error); process.exitCode=1;});
