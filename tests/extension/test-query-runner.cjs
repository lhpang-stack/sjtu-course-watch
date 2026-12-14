'use strict';
const {test}=require('node:test');const assert=require('node:assert/strict');const {create,run}=require('../../src/sjtu_course_watch/resources/extension/query-runner.js');
function setup() {
 const categories=[{id:'a',label:'A'},{id:'b',label:'B'}], state=create(categories), reads=[],saved=[];
 const hooks={check(){},context:async()=>({}),list:async(c,ctx,start)=>({courses:c.id==='a'?[{id:'1'},{id:'2'}]:[],next:start+10,terminal:true}),
 details:async(c,ctx,course)=>{reads.push(course.id);return [course];},publish:async(c,rows)=>saved.push(rows[0].id),complete:async()=>{}};
 return {state,hooks,reads,saved};
}
test('budget resumes an unfinished page without requery or repeating acknowledged details',async()=>{
 const {state,hooks,reads,saved}=setup();let listCalls=0;const list=hooks.list;hooks.list=async(...args)=>{listCalls++;return list(...args);};
 const details=hooks.details;hooks.details=async(...args)=>{if(args[2].id==='2')throw Object.assign(Error('budget'),{kind:'budget'});return details(...args);};
 await assert.rejects(run(state,hooks));assert.deepEqual(saved,['1']);
 hooks.details=details;assert.equal((await run(state,hooks)).complete,true);assert.deepEqual(reads,['1','2']);assert.equal(listCalls,2);
});
test('failed detail does not block other courses or categories; retry is bounded',async()=>{
 const {state,hooks,saved}=setup();let failures=0;hooks.details=async(c,ctx,course)=>{if(course.id==='1'){failures++;throw Error('bad detail');}return [course];};
 for(let i=0;i<5;i++)assert.equal((await run(state,hooks)).complete,false);
 assert.equal(failures,3);assert.deepEqual(saved,['2']);assert.ok(state.completed.has('b'));assert.ok(!state.completed.has('a'));
});
test('unacknowledged publish is retried and never marked done',async()=>{
 const {state,hooks,saved}=setup();hooks.publish=async()=>{throw Object.assign(Error('offline'),{kind:'network'});};
 await assert.rejects(run(state,hooks));assert.equal(state.states.get('a').done.size,0);assert.equal(saved.length,0);
});
test('repeated pages fail closed',async()=>{
 const {state,hooks}=setup();hooks.list=async()=>({courses:[{id:'same'}],next:11,terminal:false});
 const result=await run(state,hooks);assert.equal(result.complete,false);assert.match(result.errors[0].message,/重复/);
});
test('one broken detail does not prevent later pages from being discovered',async()=>{
 const {state,hooks,saved}=setup();hooks.list=async(c,ctx,start)=>({courses:c.id==='b'?[]:[{id:String(start)}],next:start+10,terminal:c.id==='b'||start>1});
 hooks.details=async(c,ctx,course)=>{if(course.id==='1')throw Error('broken');return [course];};
 const result=await run(state,hooks);assert.equal(result.complete,false);assert.deepEqual(saved,['11']);assert.ok(state.states.get('a').exhausted);
});
test('failed completion acknowledgement does not cause an extra page request',async()=>{
 const {state,hooks}=setup();let calls=0;const list=hooks.list;hooks.list=async(...a)=>{calls++;return list(...a);};
 hooks.complete=async()=>{throw Object.assign(Error('network'),{kind:'network'});};await assert.rejects(run(state,hooks));
 hooks.complete=async()=>{};assert.equal((await run(state,hooks)).complete,true);assert.equal(calls,2);
});
test('catalog page batches one durable publication and resumes buffered details after budget',async()=>{
 const {state,hooks,reads}=setup(),saved=[];hooks.batchPublish=true;
 hooks.publish=async(c,rows)=>saved.push(rows.map(r=>r.id));
 const detail=hooks.details;hooks.details=async(...a)=>{if(a[2].id==='2')throw Object.assign(Error('budget'),{kind:'budget'});return detail(...a);};
 await assert.rejects(run(state,hooks));assert.deepEqual(saved,[]);
 assert.equal(state.states.get('a').next,1,'Unpublished page must not advance');
 hooks.details=detail;assert.equal((await run(state,hooks)).complete,true);
 assert.deepEqual(reads,['1','2']);assert.deepEqual(saved,[['1','2']]);
});
test('catalog failed page publication preserves buffer and retries without refetching details',async()=>{
 const {state,hooks,reads}=setup();hooks.batchPublish=true;
 hooks.publish=async()=>{throw Object.assign(Error('network'),{kind:'network'});};
 await assert.rejects(run(state,hooks));assert.equal(state.states.get('a').next,1);
 const saved=[];hooks.publish=async(c,rows)=>saved.push(rows.map(r=>r.id));
 assert.equal((await run(state,hooks)).complete,true);assert.deepEqual(reads,['1','2']);assert.deepEqual(saved,[['1','2']]);
});

test('retry after a later page pause reloads the original page and rejects a changed class',async()=>{
 for(const replaced of [true,false]){
  const {state,hooks,saved}=setup();
  let resumed=false;
  const starts=[];
  hooks.list=async(c,ctx,start)=>{
   if(c.id==='b')return {courses:[],terminal:true,next:11};
   starts.push(start);
   return {loadedAfterPause:resumed,courses:[{id:String(start),classId:resumed&&replaced?'changed':'old',count:resumed?30:12}],terminal:start>1,next:start+10};
  };
  hooks.details=async(c,ctx,course)=>{
   if(!resumed&&course.id==='1')throw Error('missing');
   if(!resumed)throw Object.assign(Error('pause'),{kind:'budget'});
   return [course];
  };
  hooks.sameCourse=(a,b)=>a.classId===b.classId;
  hooks.samePage=()=>true;
  hooks.refreshPage=p=>p.loadedAfterPause!==resumed;
  hooks.publish=async(c,rows)=>saved.push(rows[0].count);
  await assert.rejects(run(state,hooks),/pause/);
  resumed=true;
  const result=await run(state,hooks);
  assert.deepEqual(starts,[1,11,11,1]);
  assert.deepEqual(saved,replaced?[30]:[30,30]);
  assert.equal(result.complete,!replaced);
 }
});

test('bounded catalog reads commit the first group early and resume without repeating work',async()=>{
 const {state,hooks}=setup();
 hooks.width=3;hooks.batchPublish=true;
 const courses=Array.from({length:9},(_,i)=>({id:String(i)}));
 hooks.list=async c=>({courses:c.id==='a'?courses:[],terminal:true,next:11});
 const calls=[],saved=[];
 let peak=0,active=0,once=true;
 hooks.details=async(c,ctx,course)=>{
  calls.push(course.id);peak=Math.max(peak,++active);
  await new Promise(resolve=>setTimeout(resolve,5));active--;
  if(once&&course.id==='4'){once=false;throw Object.assign(Error('budget'),{kind:'budget'});}
  return [course];
 };
 hooks.publish=async(c,rows)=>saved.push(...rows.map(r=>r.id));
 await assert.rejects(run(state,hooks),e=>e.kind==='budget');
 assert.equal(peak,3);assert.deepEqual(saved,['0','1','2']);
 assert.equal((await run(state,hooks)).complete,true);
 assert.deepEqual(saved.sort(),courses.map(c=>c.id));
 assert.equal(calls.length,10);
});
