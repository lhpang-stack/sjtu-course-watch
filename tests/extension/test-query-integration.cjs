'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
function harness({pauseCourse=null,badDetails=0,overlap=false,stall=false,missingTabReads=0,afterPublish=null,beforePublish=null,grow=false}={}) {
 const messages=[],requests=[];let listener;
 const values={xh_id:'synthetic-account',xkmcjzxskcs:'10',xxdm:'10248',rlkz:'1',xkkzrlsrlmxsfs:'0'};
 const element=id=>({value:values[id]||'',isConnected:true,getClientRects:()=>[{}],click(){throw Error('UI must not be clicked');}});
 const tab={...element('tab_kklx_11'),id:'tab_kklx_11',textContent:'公选',getAttribute:k=>k==='onclick'?"queryCourse(this,'11','round','2026','major','qualification')":null};
 const extra={...tab,id:'tab_kklx_12',textContent:'其他课程',getAttribute:()=>"queryCourse(this,'12','round','2026','major','qualification')"};
 let reads=0;
 const document={title:'自主选课',body:{innerText:'2026-2027 学年 1 学期 第三轮（选课时间：）'},
 getElementById:id=>id===tab.id?tab:id===extra.id?extra:element(id),
 querySelector:selector=>selector.startsWith('[id=')?element(selector.slice(5,-2)):null,
 querySelectorAll:selector=>selector.startsWith('a[role=')&&missingTabReads--<=0?(grow&&++reads>1?[tab,extra]:[tab]):[],
 createElement:()=>{let raw='';return {set innerHTML(v){raw=v;},content:{querySelector:selector=>element(selector.slice(5,-2)),querySelectorAll:()=>[],get textContent(){return raw.replace(/<[^>]*>/g,'');}}};}};
 const row={kch_id:'COURSE',jxb_id:'CLASS',kcrow:'1',kch:'TEST101',kcmc:'测试课',jxbmc:'(2026-2027-1)-TEST101-01',yxzrs:'12',jxbxf:'2',cxbj:'0',fxbj:'0'};
 const detail={jxb_id:'CLASS',jsxx:'private/老师/教授',sksj:'周一',jxdd:'教室',kkxymc:'学院',xqumc:'校区',kcxzmc:'选修',skfsmc:'中文',jxbrl:'30'};
 const fetcher=async(url,options)=>{
  requests.push({url,params:Object.fromEntries(new URLSearchParams(options.body))});
  if(stall)return new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>reject(Error('aborted'))));
  const rows=overlap?[row,{...row,jxb_id:'UNSELECTED',jxbmc:'TEST101-02'},
   {...row,kch_id:'OTHER',jxb_id:'TARGET2',kcrow:'2',kch:'TEST1010',jxbmc:'TEST1010-01'}]:[row];
  const course=requests.at(-1).params.kch_id;
  if(url.includes('WithKch')&&pauseCourse&&course===pauseCourse){
   pauseCourse=null;
   throw Object.assign(Error('fixture budget'),{kind:'budget'});
  }
  if(url.includes('WithKch')&&badDetails-- > 0)return {ok:true,status:200,text:async()=>'[]'};
  const details=rows.filter(r=>r.kch_id===course).map(r=>({...detail,jxb_id:r.jxb_id}));
  const data=url.includes('PartDisplay')?JSON.stringify({flag:'1',tmpList:rows}):url.includes('WithKch')?JSON.stringify(details):'<input>';
  return {ok:true,status:200,text:async()=>data};
 };
 const context=vm.createContext({document,location:{hostname:'i.sjtu.edu.cn',pathname:'/xsxk/zzxkyzb_cxZzxkYzbIndex.html'},
 getComputedStyle:()=>({display:'block',visibility:'visible'}),TextEncoder,URLSearchParams,AbortController,fetch:fetcher,
 crypto:require('node:crypto').webcrypto,setTimeout,clearTimeout,setInterval,clearInterval,
 chrome:{runtime:{id:'test',onMessage:{addListener(fn){listener=fn;}},sendMessage:async m=>{messages.push(m);if(m.type==='watch_scan_status'&&m.scanStatus.step==='publish')beforePublish?.(tab,values);if(m.catalog?.completedCategoryIds.length)afterPublish?.(tab,values);return {ok:true};}}}});
 for(const name of ['query-data','query-context','query-transport','query-runner','reader'])vm.runInContext(fs.readFileSync(path.join(__dirname, '../../src/sjtu_course_watch/resources/extension',name+'.js'),'utf8').replace('chrome.runtime.onMessage.addListener((message, sender, reply)', 'globalThis.testBuildTasks = buildTasks; chrome.runtime.onMessage.addListener((message, sender, reply)'),context);
 const dispatch=message=>new Promise(resolve=>listener(message,{id:'test'},resolve));
 const scan=config=>dispatch({type:'watch_scan',role:'selection',opId:'op',deadlineAt:Date.now()+15000,config});
 return {scan,dispatch,messages,requests,values,tab,document,row,plan:(config,choices)=>context.testBuildTasks(config,choices)};
}
test('production dispatch completes a response catalog with no UI mutation and no search filters',async()=>{
 const h=harness();const result=await h.scan({mode:'catalog',catalogRunId:'run'});
 assert.equal(result.ok,true,result.message);assert.equal(result.value.catalog.complete,true);
 assert.equal(h.requests.length,3);
 assert.equal(h.requests[2].params.kch_id,'COURSE','Preserve original case for server requests');
 assert.ok(h.requests.every(r=>!Object.keys(r.params).some(k=>k.includes('filter'))));
 const records=h.messages.filter(m=>m.catalog).flatMap(m=>m.catalog.courses);
 assert.equal(records.length,1);assert.equal(records[0].displayState,'numeric');assert.equal(records[0].selection,12);
 assert.ok(!JSON.stringify(records).includes('private'));
});
test('aborting production dispatch cancels an in-flight HTTP request and publishes no records',async()=>{
 const h=harness({stall:true});const scan=h.scan({mode:'catalog',catalogRunId:'run'});
 while(!h.requests.length)await new Promise(r=>setTimeout(r,1));
 await h.dispatch({type:'watch_abort',opId:'op'});
 const result=await scan;assert.equal(result.ok,false);assert.equal(result.kind,'busy');
 assert.ok(!h.messages.some(m=>m.catalog?.courses.length));
});
test('monitoring starts a fresh sweep and point targets do not publish unrelated classes',async()=>{
 const h=harness();const config={mode:'availability',monitorRunId:'monitor',targets:{categoryIds:[],classIds:['OTHER']},targetCourses:[{id:'OTHER',code:'TEST102',categoryIds:['tab_kklx_11']}]};
 let result=await h.scan(config);assert.equal(result.ok,true,result.message);assert.equal(h.requests.length,2);
 assert.ok(h.messages.every(m=>!m.observations?.length));
 await new Promise(r=>setTimeout(r,0));result=await h.scan(config);assert.equal(result.ok,true,result.message);assert.equal(h.requests.length,4);
});
test('repeat catalog reads skip known details while retaining a fresh list query',async()=>{
 const h=harness();await h.scan({mode:'catalog',catalogRunId:'initial'});
 const prior=h.messages.find(m=>m.catalog?.courses.length).catalog.courses[0];
 const signature=require('node:crypto').createHash('sha256').update(JSON.stringify([prior.code,prior.className])).digest('hex').slice(0,32);
 const context=h.messages.find(m=>m.context)?.context;
 await new Promise(r=>setTimeout(r,0));
 const result=await h.scan({mode:'catalog',catalogRunId:'refresh',cachedContextKey:context.key,cachedClasses:{CLASS:signature}});
 assert.equal(result.ok,true,result.message);assert.equal(h.requests.length,5,'Second run: category + list, no detail request');
 assert.ok(h.messages.some(m=>m.catalog?.courses.some(c=>c.reuse===true)));
});
test('a different account cache is ignored',async()=>{
 const h=harness();const signature=require('node:crypto').createHash('sha256').update(JSON.stringify(['TEST101','(2026-2027-1)-TEST101-01'])).digest('hex').slice(0,32);
 const result=await h.scan({mode:'catalog',catalogRunId:'refresh',cachedContextKey:'different',cachedClasses:{CLASS:signature}});
 assert.equal(result.ok,true,result.message);assert.equal(h.requests.length,3);
 assert.ok(!h.messages.some(m=>m.catalog?.courses.some(c=>c.reuse)));
});
test('point monitoring sends course filter for both list and detail, using catalog targets',async()=>{
 const h=harness();const result=await h.scan({mode:'availability',monitorRunId:'point',targets:{categoryIds:[],classIds:['CLASS']},targetCourses:[{id:'CLASS',code:'TEST101',categoryIds:['tab_kklx_11']}]});
 assert.equal(result.ok,true,result.message);assert.equal(h.requests.length,3);
 assert.equal(h.requests[1].params['filter_list[0]'],'TEST101');assert.equal(h.requests[2].params['filter_list[0]'],'TEST101');
 const obs=h.messages.flatMap(m=>m.observations||[]);assert.equal(obs.length,1);assert.equal(obs[0].id,'CLASS');
 assert.equal(obs[0].teachers,'老师 / 教授');
 assert.equal(obs[0].schedule,'周一');
 assert.equal(obs[0].location,'教室');
 assert.ok(!JSON.stringify(obs).includes('private'));
});

test('shared-category point targets consolidate one course query while preserving the exact union',()=>{
 const h=harness(),choices=[{id:'a',label:'A'},{id:'b',label:'B'}];
 const config={mode:'availability',targets:{categoryIds:[],classIds:['ONE','TWO']},targetCourses:[{id:'ONE',code:'TEST',categoryIds:['a','b']},{id:'TWO',code:'TEST',categoryIds:['b']}]};
 const plan=h.plan(config,choices);assert.equal(plan.length,1);assert.equal(plan[0].category.id,'b');assert.equal(plan[0].targetIds.size,2);
 config.targets.categoryIds=['a'];const union=h.plan(config,choices);assert.equal(union.length,2);assert.equal(union[0].keyword,'');assert.deepEqual([...union[1].targetIds],['TWO']);
});
test('connection check validates a fresh category response without reading lists or course details',async()=>{
 const h=harness();const result=await h.scan({mode:'session',sessionRunId:'check',sessionAction:'check'});
 assert.equal(result.ok,true,result.message);assert.equal(result.value.completionReason,'complete');
 assert.equal(h.requests.length,1);assert.ok(h.requests[0].url.includes('Display.html'));
 assert.equal(result.value.observations.length,0);assert.equal(result.value.catalog,undefined);
 assert.ok(!h.messages.some(m=>m.catalog||m.observations?.length));
});

test('legacy round proof uses current account and term without another request',async()=>{
 const h=harness();
 const r=await h.scan({mode:'session',sessionRunId:'check',sessionAction:'check',previousRound:'第一轮'});
 assert.ok(r.ok,r.message);
 const input=JSON.stringify(['synthetic-account','2026-2027-1','第一轮']);
 assert.equal(r.value.context.previousRoundKey,require('node:crypto').createHash('sha256').update(input).digest('hex'));
 assert.equal(h.requests.length,1);
 assert.ok(!JSON.stringify(r).includes('synthetic-account'));
});

test('late identity, round and tab arguments settle before one category check',async()=>{
 const h=harness(),args=h.tab.getAttribute;
 h.values.xh_id='undefined';
 h.document.body.innerText='2026-2027 学年 1 学期 null（选课时间：）';
 h.tab.getAttribute=()=>null;
 const pending=h.scan({mode:'session',sessionAction:'check'});
 await new Promise(resolve=>setTimeout(resolve,380));
 assert.equal(h.requests.length,0);
 h.values.xh_id='final-account-123';
 h.document.body.innerText='2026-2027 学年 1 学期 第三轮（选课时间：）';
 await new Promise(resolve=>setTimeout(resolve,400));
 assert.equal(h.requests.length,0);
 h.tab.getAttribute=args;
 const result=await pending;
 assert.equal(result.ok,true,result.message);
 assert.equal(result.value.context.accountLabel,'fin*****123');
 assert.equal(result.value.context.round,'第三轮');
 assert.equal(h.requests.length,1);
 assert.ok(!JSON.stringify(result).includes('final-account'));
});
test('session rejects a category replaced during the request',async()=>{
 const h=harness(),args=h.tab.getAttribute;
 h.tab.getAttribute=key=>h.requests.length?args(key).replace('round','changed'):args(key);
 const result=await h.scan({mode:'session',sessionAction:'check'});
 assert.equal(result.ok,false);
 assert.equal(result.kind,'context');
 assert.equal(h.requests.length,1);
});
test('opening check waits for late category tabs without extra school requests',async()=>{
 const h=harness({missingTabReads:2});
 const result=await h.scan({mode:'session',sessionAction:'check'});
 assert.equal(result.ok,true,result.message);
 assert.equal(h.requests.length,1);
 assert.equal(result.value.catalog,undefined);
});
test('cancelling while categories are pending prevents late reads',async()=>{
 const h=harness({missingTabReads:100});
 const result=h.scan({mode:'session',sessionAction:'check'});
 await new Promise(resolve=>setTimeout(resolve,60));
 await h.dispatch({type:'watch_abort',opId:'op'});
 assert.equal((await result).kind,'busy');
 assert.equal(h.requests.length,0);
});

test('catalog finalization rejects a changed school document after the last batch',async()=>{
 for(const afterPublish of [
   tab=>{tab.textContent='另一类别';},
   tab=>{tab.getClientRects=()=>[];},
   tab=>{tab.getAttribute=()=>"queryCourse(this,'11','other','2026','major','qualification')";},
   (_,values)=>{values.xh_id='another-account';}
 ]){
  const h=harness({afterPublish});
  const result=await h.scan({mode:'catalog',catalogRunId:'unstable'});
  assert.equal(result.ok,false);
  assert.equal(result.kind,'context');
  assert.ok(!h.messages.some(m=>m.catalog?.complete));
  assert.equal(h.requests.length,3);
 }
});
test('catalog waits for delayed tabs before launching the first read',async()=>{
 const h=harness({missingTabReads:1});
 const result=await h.scan({mode:'catalog',catalogRunId:'opening'});
 assert.equal(result.ok,true,result.message);
 assert.equal(result.value.catalog.complete,true);
 assert.equal(h.requests.length,3);
});

test('a second category appearing during startup joins the same catalog sweep',async()=>{
 const h=harness({grow:true});
 const result=await h.scan({mode:'catalog',catalogRunId:'growing'});
 assert.equal(result.ok,true,result.message);
 assert.equal(result.value.catalog.complete,true);
 assert.deepEqual([...result.value.catalog.completedCategoryIds].sort(),['tab_kklx_11','tab_kklx_12']);
 assert.equal(h.requests.filter(r=>r.url.includes('PartDisplay')).length,2);
 assert.ok(!JSON.stringify(h.messages).includes('qualification'));
});

const monitorConfig={mode:'availability',monitorRunId:'stable-monitor',targets:{categoryIds:['tab_kklx_11'],classIds:[]}};
test('monitor checks the category and identity again after the publish handshake',async()=>{
 for(const beforePublish of [
  tab=>{tab.textContent='替换类别';},
  tab=>{tab.getClientRects=()=>[];},
  tab=>{tab.getAttribute=()=>"queryCourse(this,'11','private-change','2026','major','qualification')";},
  (_,values)=>{values.xh_id='different-user';}
 ]){
  const h=harness({beforePublish});
  const result=await h.scan(monitorConfig);
  assert.equal(result.kind,'context');
  assert.equal(h.requests.length,3);
  assert.ok(!h.messages.some(m=>m.observations?.length));
  assert.ok(!JSON.stringify(result).includes('private-change'));
 }
});
test('monitor tolerates unrelated tabs but stops before requesting a changed target next sweep',async()=>{
 const h=harness({grow:true});
 const first=await h.scan(monitorConfig);
 assert.equal(first.ok,true,first.message);
 assert.equal(h.requests.length,3);
 await new Promise(resolve=>setTimeout(resolve,0));
 h.tab.textContent='新类别';
 const next=await h.scan(monitorConfig);
 assert.equal(next.kind,'context');
 assert.equal(h.requests.length,3);
 await new Promise(resolve=>setTimeout(resolve,0));
 const fresh=await h.scan({...monitorConfig,monitorRunId:'new-run'});
 assert.equal(fresh.ok,true,fresh.message);
});

test('overlapping course searches only request and publish the targets of each task',async()=>{
 const h=harness({overlap:true});
 const categoryIds=['tab_kklx_11'];
 const result=await h.scan({mode:'availability',monitorRunId:'overlap',
  targets:{categoryIds:[],classIds:['CLASS','TARGET2']},
  targetCourses:[{id:'CLASS',code:'TEST101',categoryIds},{id:'TARGET2',code:'TEST1010',categoryIds}]});
 assert.equal(result.ok,true,result.message);
 const details=h.requests.filter(r=>r.url.includes('WithKch'));
 assert.deepEqual(details.map(r=>[r.params['filter_list[0]'],r.params.kch_id]),[['TEST101','COURSE'],['TEST1010','OTHER']]);
 assert.deepEqual(h.messages.flatMap(m=>m.observations||[]).map(r=>r.id),['CLASS','TARGET2']);
 assert.equal(result.value.scope.rowsSeen,2);
});
test('whole-category monitoring still covers every returned teaching class',async()=>{
 const h=harness({overlap:true});
 const result=await h.scan(monitorConfig);
 assert.equal(result.ok,true,result.message);
 assert.deepEqual(h.messages.flatMap(m=>m.observations||[]).map(r=>r.id),['CLASS','UNSELECTED','TARGET2']);
 assert.equal(result.value.scope.rowsSeen,3);
});

test('monitor retries fresh lists after repeated detail failure and never reuses a stale seat',async()=>{
 const h=harness({badDetails:3});
 for(let attempt=0;attempt<3;attempt++){
  const failed=await h.scan(monitorConfig);
  assert.equal(failed.ok,true);
  assert.ok(failed.value.errors.length);
  assert.equal(h.messages.some(m=>m.observations?.length),false);
  await new Promise(resolve=>setTimeout(resolve,0));
 }
 h.row.yxzrs='30';
 const recovered=await h.scan(monitorConfig);
 assert.equal(recovered.ok,true,recovered.message);
 assert.equal(recovered.value.errors.length,0);
 assert.equal(h.requests.filter(r=>r.url.includes('PartDisplay')).length,4);
 const readings=h.messages.flatMap(m=>m.observations||[]);
 assert.equal(readings.length,1);
 assert.equal(readings[0].displayState,'full');
 assert.equal(readings[0].selection,30);
});

test('three invalid detail responses retire a catalog and manual refresh gets a fresh list',async()=>{
 const h=harness({badDetails:3});
 for(let i=1;i<=3;i++){
  const result=await h.scan({mode:'catalog',catalogRunId:'broken'});
  assert.equal(result.ok,true,result.message);
  assert.equal(result.value.catalog.complete,false);
  assert.equal(result.value.errors[0].kind,i===3?'catalog_exhausted':'dom');
  await new Promise(resolve=>setTimeout(resolve,0));
 }
 assert.equal(h.requests.filter(r=>r.url.includes('WithKch')).length,3);
 const fresh=await h.scan({mode:'catalog',catalogRunId:'fresh'});
 assert.equal(fresh.value.catalog.complete,true);
 assert.equal(h.requests.filter(r=>r.url.includes('PartDisplay')).length,2);
});

test('monitor continuation refreshes counts without repeating acknowledged course details',async()=>{
 const h=harness({overlap:true,pauseCourse:'OTHER'});
 const first=await h.scan(monitorConfig);
 assert.equal(first.value.completionReason,'budget');
 h.row.yxzrs='30';
 await new Promise(resolve=>setTimeout(resolve,0));
 const second=await h.scan(monitorConfig);
 assert.equal(second.value.completionReason,'complete');
 assert.equal(second.value.errors.length,0);
 assert.equal(h.requests.filter(r=>r.url.includes('PartDisplay')).length,2);
 assert.equal(h.requests.filter(r=>r.params.kch_id==='COURSE').length,1);
 const readings=h.messages.flatMap(m=>m.observations||[]).filter(r=>r.id==='TARGET2');
 assert.equal(readings.length,1);
 assert.equal(readings[0].selection,30);
 assert.equal(readings[0].displayState,'full');
});
test('a replaced class on a resumed page cannot inherit the old list count',async()=>{
 const h=harness({pauseCourse:'COURSE'});
 assert.equal((await h.scan(monitorConfig)).value.completionReason,'budget');
 h.row.jxb_id='REPLACED';
 await new Promise(resolve=>setTimeout(resolve,0));
 const next=await h.scan(monitorConfig);
 assert.equal(next.value.scope.partial,true);
 assert.match(next.value.errors[0].message,/课程列表发生变化/);
 assert.equal(h.messages.some(m=>m.observations?.length),false);
 assert.equal(h.requests.filter(r=>r.url.includes('WithKch')).length,1);
});

test('failed detail crossing a budget shares the refreshed page and drops the old seat count',async()=>{
 const h=harness({overlap:true,pauseCourse:'OTHER',badDetails:1});
 const first=await h.scan(monitorConfig);
 assert.equal(first.value.completionReason,'budget');
 assert.ok(!h.messages.some(m=>m.observations?.length));
 h.row.yxzrs='30';
 await new Promise(resolve=>setTimeout(resolve,0));
 const next=await h.scan(monitorConfig);
 assert.equal(next.value.errors.length,0);
 const records=h.messages.flatMap(m=>m.observations||[]);
 assert.equal(records.length,3);
 assert.deepEqual(records.map(row=>row.selection),[30,30,30]);
 assert.ok(records.every(row=>row.displayState==='full'));
 assert.equal(h.requests.filter(r=>r.url.includes('PartDisplay')).length,2);
});

test('catalog preview is visible before details and never counted as a seat reading',async()=>{
 const h=harness();
 const result=await h.scan({mode:'catalog',catalogRunId:'live',previewCatalog:true});
 assert.equal(result.value.catalog.complete,true);
 const rows=h.messages.flatMap(m=>m.catalog?.courses||[]);
 assert.equal(rows.length,2);
 assert.equal(rows[0].id,rows[1].id);
 assert.equal(rows[0].detailsComplete,false);
 assert.equal(rows[0].displayState,'unknown');
 assert.equal(rows[0].capacity,null);
 assert.equal(rows[1].detailsComplete,true);
 assert.equal(h.messages.flatMap(m=>m.observations||[]).length,0);
});
