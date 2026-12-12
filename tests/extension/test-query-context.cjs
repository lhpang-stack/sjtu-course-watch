'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict');const c=require('../../src/sjtu_course_watch/resources/extension/query-context.js');
test('category calls parsed without evaluating school code',()=>{
 assert.deepEqual(c.categoryArgs({getAttribute:()=>"queryCourse(this,'11','ROUND','2026','MAJOR','QUAL');"}),{kklxdm:'11',xkkz_id:'ROUND',njdm_id:'2026',zyh_id:'MAJOR',xkkz_xh:'QUAL'});
 assert.throws(()=>c.categoryArgs({getAttribute:()=>"queryCourse(this,'11','R','Y','M','Q');steal()"}));
 assert.throws(()=>c.combine({}, {}, {}));
});
test('school full predicate requires capacity controls, while under-capacity is numeric',()=>{
 const v={xxdm:'10248',xkkzrlsrlmxsfs:'0',rlkz:'1'};
 assert.equal(c.displayState(v,{yxzrs:'30'},{jxbrl:'30'}),'full');
 assert.equal(c.displayState(v,{yxzrs:'29'},{jxbrl:'30'}),'numeric');
 assert.equal(c.displayState({...v,xkkzrlsrlmxsfs:'1'},{yxzrs:'30'},{jxbrl:'30'}),'unknown');
 assert.equal(c.displayState({...v,rlkz:'0'},{yxzrs:'30'},{jxbrl:'30'}),'unknown');
 assert.equal(c.displayState(v,{yxzrs:'?'},{jxbrl:'30'}),'unknown');
});

test('both JSON numbers and decimal strings support full and available readings',()=>{
 const v={xxdm:'10248',xkkzrlsrlmxsfs:'0',rlkz:'1'};
 for(const capacity of [30,'30']){
  for(const n of [0,'0',29,'29'])assert.equal(c.displayState(v,{yxzrs:n},{jxbrl:capacity}),'numeric');
  for(const n of [30,'30',31,'31'])assert.equal(c.displayState(v,{yxzrs:n},{jxbrl:capacity}),'full');
 }
 for(const invalid of [undefined,null,true,false,[],[30],{},'',-1,1.5,'29.0','29/30',NaN,Infinity,1000001]){
  assert.equal(c.displayState(v,{yxzrs:invalid},{jxbrl:30}),'unknown');
  assert.equal(c.displayState(v,{yxzrs:0},{jxbrl:invalid}),'unknown');
 }
});
