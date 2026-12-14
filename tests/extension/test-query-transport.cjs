'use strict';
const {test}=require('node:test');const assert=require('node:assert/strict');
const {request}=require('../../src/sjtu_course_watch/resources/extension/query-transport.js');
const reply=(status,text)=>async()=>({status,ok:status>=200&&status<300,text:async()=>text});
test('only fixed reads, no credentials in parameters and no request on cancellation',async()=>{
 let calls=0;const fetcher=async(url,opt)=>{calls++;assert.match(url,/PartDisplay/);assert.equal(opt.redirect,'manual');assert.equal(opt.credentials,'same-origin');return {status:200,ok:true,text:async()=>'{}'};};
 await request('list',{kspage:'1'},{fetcher});
 await assert.rejects(request('enrol',{}, {fetcher}));
 await assert.rejects(request('list',{do_jxb_id:'secret'}, {fetcher}));
 const ac=new AbortController();ac.abort();await assert.rejects(request('list',{}, {fetcher,signal:ac.signal}));assert.equal(calls,1);
});
test('classify HTTP, session and malformed JSON without exposing body',async()=>{
 for(const [status,body,kind] of [[200,'对不起，当前不属于选课阶段，如有需要，请与管理员联系！','outside_period'],[401,'secret','auth'],[429,'secret','rate_limit'],[503,'secret','network'],[200,'请重新登录','auth'],[200,'<html>secret</html>','dom']]) await assert.rejects(request('list',{}, {fetcher:reply(status,body)}),e=>e.kind===kind&&!e.message.includes('secret'));
});
test('abort interrupts response body read and transport errors remain sanitized',async()=>{
 const ac=new AbortController();
 const fetcher=async(url,options)=>({status:200,ok:true,text:()=>new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>reject(Error('private-response'))))});
 const pending=request('list',{}, {fetcher,signal:ac.signal});setTimeout(()=>ac.abort(),5);
 await assert.rejects(pending,e=>e.kind==='busy'&&!e.message.includes('private-response'));
 await assert.rejects(request('list',{}, {fetcher,timeoutMs:5}),e=>e.kind==='network');
});

test('course data cannot be mistaken for session notices',async()=>{
 const rows=[{kcmc:'课程',note:'当前不属于选课阶段 请重新登录 系统维护中'}];
 for(const data of [rows,{tmpList:rows}])assert.deepEqual(await request('list',{}, {fetcher:reply(200,JSON.stringify(data))}),data);
 const html='<script>const message="当前不属于选课阶段"</script><p>课程</p>';
 assert.equal(await request('category',{}, {fetcher:reply(200,html)}),html);
 for(const [body,kind] of [['当前不属于<b>选课</b>&nbsp;阶段','outside_period'],['系统维护中 当前不属于选课阶段','network'],
   ['<input type=password>当前不属于选课阶段','auth'],['{"msg":"请重新登录"}','auth'],['{"message":"请求过于频繁"}','rate_limit']]){
  await assert.rejects(request('list',{}, {fetcher:reply(200,body)}),e=>e.kind===kind);
 }
});

test('manual redirects pause for sign-in checks without following or reading the destination',async()=>{
 for(const response of [{type:'opaqueredirect',status:0},...[301,302,303,307,308].map(status=>({status}))]){
  let calls=0;
  const fetcher=async(url,opts)=>{
   calls++;
   assert.equal(opts.redirect,'manual');
   return {...response,get headers(){assert.fail('read redirect target');},text(){assert.fail('read redirect body');}};
  };
  await assert.rejects(request('list',{}, {fetcher}),e=>e.kind==='auth'&&e.message.includes('跳转'));
  assert.equal(calls,1);
 }
});

test('school retries accept delta seconds and HTTP dates without returning header text',async()=>{
 for(const status of [429,503]){
  for(const [value,expected] of [[' 600 ',600],['-1',undefined],['private',undefined],[new Date(Date.now()+120000).toUTCString(),120]]){
   const fetcher=async()=>({status,headers:{get:key=>key==='Retry-After'?value:null}});
   await assert.rejects(request('list',{}, {fetcher}),e=>e.kind===(status===429?'rate_limit':'network')&&
    (expected===120?[119,120].includes(e.retryAfterSeconds):e.retryAfterSeconds===expected)&&!e.message.includes('private'));
  }
 }
});

test('portal detail denial stops the scan even on HTTP success',async()=>{
 for(const body of ['"0"','0'])
   await assert.rejects(request('detail',{}, {fetcher:reply(200,body)}),e=>e.kind==='auth');
});
