'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {parseList, mergeDetails} = require('../../src/sjtu_course_watch/resources/extension/query-data.js');
const row = (n, suffix = '') => ({kch_id: `course${n}`, jxb_id: `class${n}${suffix}`, kcrow: String(n), kch: `TEST${n}`, kcmc:'测试课程', jxbmc:'测试班', yxzrs:'12', jxbxf:'2', do_jxb_id:'NEVER-STORE'});
const response = rows => ({flag:'1', tmpList:rows, totalResult:0});
const detail = row => ({jxb_id:row.jxb_id, jsxx:'PRIVATE-ID/老师/教授', sksj:'周一', jxdd:'教室', kkxymc:'学院', xqumc:'校区', kcxzmc:'选修', skfsmc:'中文', jxbrl:'30', do_jxb_id:'NEVER-STORE'});
test('ten courses can contain more than ten classes; short page is based on courses',()=>{
 const rows = Array.from({length:10},(_,i)=>row(i+1)); rows.push(row(1,'b'));
 assert.equal(parseList(response(rows),1).terminal,false);
 assert.equal(parseList(response(rows.slice(0,9)),1).terminal,true);
 assert.equal(parseList(response([]),11).terminal,true);
});
test('reject wrong flag, malformed arrays, duplicate ids, gaps, repeated page and reused rank',()=>{
 for(const data of [{flag:'0',tmpList:[]},{flag:'1',tmpList:null},response([row(1),row(1)]),response([row(2)]),response([row(1),{...row(2),kcrow:'1'}])]) assert.throws(()=>parseList(data,1));
 assert.throws(()=>parseList(response([row(1)]),11));
});
test('detail join is by canonical id, never array order; excludes operation and teacher identifiers',()=>{
 const rows=[row(1),row(1,'b')], course=parseList(response(rows),1).courses[0];
 const merged=mergeDetails(course,rows.map(detail).reverse(),{id:'category',label:'公选'},x=>x,1);
 assert.deepEqual(merged.map(x=>x.id),rows.map(x=>x.jxb_id));
 assert.equal(merged[0].displayState,'unknown');
 assert.equal(merged[0].notes,'');
 assert.ok(!JSON.stringify(merged).includes('PRIVATE-ID'));
 assert.ok(!JSON.stringify(merged).includes('NEVER-STORE'));
});
test('missing, duplicate or foreign details cannot count as complete',()=>{
 const rows=[row(1),row(1,'b')],c=parseList(response(rows),1).courses[0];
 for(const ds of [[],[detail(rows[0]),detail(rows[0])],[detail(rows[0]),detail(row(2))],[detail(rows[0]),{jxb_id:rows[1].jxb_id}]]) assert.throws(()=>mergeDetails(c,ds,{id:'c',label:'c'},x=>x,1));
});
test('list timestamps are retained unless details actually supply a new count',()=>{
 const c=parseList(response([row(1)]),1).courses[0];c.observedAt=10;
 let merged=mergeDetails(c,[detail(row(1))],{id:'c',label:'C'},x=>x,20);
 assert.equal(merged[0].observedAt,10);assert.equal(merged[0].detailsAt,20);
 merged=mergeDetails(c,[{...detail(row(1)),yxzrs:'15',xf:'3'}],{id:'c',label:'C'},x=>x,20,(r)=>r.yxzrs==='15'?'numeric':'unknown');
 assert.equal(merged[0].selection,15);assert.equal(merged[0].observedAt,20);assert.equal(merged[0].credits,3);assert.equal(merged[0].displayState,'numeric');
});

test('an explicit unusable detail count cannot fall back to an available list row',()=>{
 const context=require('../../src/sjtu_course_watch/resources/extension/query-context.js');
 const values={xxdm:'10248',xkkzrlsrlmxsfs:'0',rlkz:'1'};
 const course=parseList(response([{...row(1),yxzrs:12}]),1).courses[0];
 const merge=extra=>mergeDetails(course,[{...detail(row(1)),jxbrl:30,...extra}],{id:'c',label:'C'},x=>x,20,
   (r,d)=>context.displayState(values,r,d))[0];
 assert.equal(merge({}).displayState,'numeric');
 assert.equal(merge({yxzrs:30}).displayState,'full');
 assert.equal(merge({yxzrs:0}).selection,0);
 for(const invalid of [null,false,'',-1,1.2,'?',[]]){
  const result=merge({yxzrs:invalid});
  assert.equal(result.selection,null);
  assert.equal(result.displayState,'unknown');
 }
});
