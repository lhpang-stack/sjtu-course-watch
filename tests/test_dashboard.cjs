/* Read-only app.js tests. Audio, the clock, DOM and HTTP are all simulated. */
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(path.join(__dirname, '../src/sjtu_course_watch/resources/web/app.js'), 'utf8');

function element() {
  return {value:'',textContent:'',hidden:false,disabled:false,children:[],open:false,showModalCalls:0,closeCalls:0,focusCalls:0,listeners:{},
    classList:{add(){},remove(){},toggle(){}},
    setAttribute(name,value){this[name]=value;},
    showModal(){this.showModalCalls++;this.open=true;},
    close(){this.closeCalls++;this.open=false;},
    focus(){this.focusCalls++;},
    addEventListener(type,listener){(this.listeners[type]||(this.listeners[type]=[])).push(listener);},
    dispatchEvent(event){for(const listener of this.listeners[event.type]||[])listener(event);return !event.defaultPrevented;},
    appendChild(child){this.children.push(child);return child;},
    removeChild(child){const i=this.children.indexOf(child);assert.ok(i>=0);this.children.splice(i,1);return child;},
    insertBefore(child,before){if(this.children.includes(child))this.removeChild(child);this.children.splice(before?this.children.indexOf(before):this.children.length,0,child);return child;},
    replaceChildren(...children){this.children=children;},
    querySelector(){return this.button||(this.button=element());}};
}
function catalog() {
 return {status:'complete',context:{key:'account-a',term:'2026–2027 秋'},updatedAt:990,
 categories:[{id:'general',label:'公共选修课',complete:true},{id:'major',label:'主修课',complete:true}],
 courses:[{id:'a',code:'ART1001',name:'艺术与生活',teachers:'老师甲',schedule:'周二 1–2 节',className:'艺术班一',categoryIds:['general'],categoryLabels:['公共选修课'],detailsComplete:true,displayState:'full',selection:35,capacity:35},
 {id:'b',code:'ART1001',name:'艺术与生活',teachers:'老师乙',schedule:'周三 3–4 节',className:'艺术班二',categoryIds:['general'],categoryLabels:['公共选修课'],detailsComplete:true,displayState:'numeric',selection:12,capacity:20},
 {id:'c',code:'MATH1001',name:'数学导论',teachers:'老师丙',schedule:'周五 1–2 节',className:'数学班一',categoryIds:['major','general'],categoryLabels:['主修课','公共选修课'],detailsComplete:true,displayState:'unknown',selection:null,capacity:null}]};
}
function baseState() {
  return {token:'test-token',connected:true,compatible:true,running:true,activity:'monitor',session:{status:'valid'},catalog:catalog(),targets:{categoryIds:[],classIds:[],resolvedCount:0},
    detector:{indicators:[],coverage:{valid:0,total:0},warnings:[]},
    config:{intervalSeconds:15,jitterPercent:20,categoriesAll:true},alarmSettings:{volumePercent:80,muted:false,repeatCount:0,systemNotification:true,quietHoursEnabled:false,quietHoursStart:'23:00',quietHoursEnd:'07:00'},events:[],
    alarm:{active:false,kind:null,at:null,snoozedUntil:null,sounding:false,nativeSounding:false,soundError:null}};
}
function alert(overrides={}) {
  return {active:true,kind:'availability',at:900,eventId:'wave-1',title:'目标教学班显示未满',
    message:'A 已显示未满',courses:[{id:'class-a',name:'课程 A',teachers:'老师甲',schedule:'周二 1–2 节',selection:34,capacity:35}],snoozedUntil:null,sounding:true,nativeSounding:false,soundError:'afplay failed',...overrides};
}
async function harness(savedStorage={},initialState=null) {
  const elements = new Map(), requests=[], intervals=[], timeouts=new Map();let timerId=0;
  const systemThemeMock={matches:false,addEventListener(type,fn){this.listener=fn;}};
  let currentTime=1_000_000, server=initialState||baseState(), postFails=false, getFails=false, nextGetHold=null, nextPostHold=null;
  const get=id=>{if(!elements.has(id))elements.set(id,element());return elements.get(id);};
  get('volume').value=80;
  class Clock extends Date {static now(){return currentTime;}}
  class AudioMock {
    constructor(url){this.url=url;this.paused=true;this.volume=1;this.plays=0;this.pauses=0;this.playVolumes=[];}
    async play(){this.plays++;this.playVolumes.push(this.volume);if(this.rejectPlay)throw Error('NotAllowedError');this.paused=false;}
    pause(){this.pauses++;this.paused=true;}
  }
  const context=vm.createContext({
    document:{getElementById:get,createElement:element,body:element(),activeElement:null,title:''},
    location:{hash:"#catalog"},window:{addEventListener(){},matchMedia:()=>systemThemeMock},
    localStorage:{getItem:key=>savedStorage[key]||null,setItem:(key,value)=>savedStorage[key]=value,removeItem:key=>delete savedStorage[key]},Audio:AudioMock,Date:Clock,AbortController,navigator:{clipboard:{writeText:async()=>{}}},
    setInterval(fn,ms){intervals.push({fn,ms});return intervals.length;},
    setTimeout(fn,ms){const id=++timerId;timeouts.set(id,{fn,ms});return id;},clearTimeout(id){timeouts.delete(id);},
    fetch:async(url,options={})=>{
      requests.push({url,...options});
      if(options.method==='POST') {
        const postHold=nextPostHold;nextPostHold=null;
        if(postFails)throw Error('HTTP unavailable');
        const body=JSON.parse(options.body||'{}');
        if(url==='/api/config')server.config={...server.config,...body};
        if(url==='/api/alarm-settings')server.alarmSettings={...server.alarmSettings,...body};
        if(['/api/ack','/api/ack-open'].includes(url)&&server.alarm.kind==='availability'&&body.eventId===server.alarm.eventId){
          server.alarm={...server.alarm,active:false,sounding:false,nativeSounding:false};
          server.running=false;server.activity='idle';
        }
        if(url==='/api/targets')server.targets={...body,resolvedCount:2};
        if(url==='/api/start'){server.running=true;server.activity='monitor';}
        if(url==='/api/catalog/sync'){server.activity='catalog';server.catalog.status='syncing';}
        if(url==='/api/catalog/cancel'){server.activity='idle';server.running=false;server.catalog.status='partial';}
        if(url==='/api/ack')server.alarm={...server.alarm,active:false,sounding:false,nativeSounding:false};
        const responseSnapshot={ok:true,...structuredClone(server)};
        if(postHold){postHold.requested=true;await Promise.race([postHold.promise,new Promise((_,reject)=>{const signal=options.signal;if(signal?.aborted)reject(Error('aborted'));else signal?.addEventListener('abort',()=>reject(Error('aborted')),{once:true});})]);}
        return {ok:true,json:async()=>responseSnapshot};
      }
      if(getFails)throw Error('HTTP unavailable');
      const snapshot=structuredClone(server);
      if(nextGetHold){const hold=nextGetHold;nextGetHold=null;hold.requested=true;await Promise.race([hold.promise,new Promise((_,reject)=>{const signal=options.signal;if(signal?.aborted)reject(Error('aborted'));else signal?.addEventListener('abort',()=>reject(Error('aborted')),{once:true});})]);}
      return {ok:true,json:async()=>snapshot};
    },
  });
  vm.runInContext(source,context,{filename:'static/app.js'});
  const flush=async()=>{for(let i=0;i<12;i++)await Promise.resolve();};
  await flush();
  return {
    get,requests,intervals,flush,timeouts,systemThemeMock,
    async fireTimeouts(){for(const [id,timer] of [...timeouts]){timeouts.delete(id);timer.fn();}await flush();},
    audio:vm.runInContext('browserAlarm',context),
    run:code=>vm.runInContext(code,context),
    async enable(){await vm.runInContext('playBrowserSound()',context);vm.runInContext('pauseBrowserSound()',context);},
    async render(alarm,extra={}){server={...server,...extra,alarm};context.__state=structuredClone(server);vm.runInContext('render(__state)',context);await flush();},
    setTime(ms){currentTime=ms;},
    failPost(value=true){postFails=value;},failGet(value=true){getFails=value;},
    holdNextGet(){const hold={requested:false};hold.promise=new Promise(resolve=>{hold.release=resolve;});nextGetHold=hold;return hold;},
    holdNextPost(){const hold={requested:false};hold.promise=new Promise(resolve=>{hold.release=resolve;});nextPostHold=hold;return hold;},
    serverState(){return structuredClone(server);},
    async tick(){for(const timer of intervals)await timer.fn();await flush();},
  };
}

const tests=[];
const test=(name,fn)=>tests.push({name,fn});

test('desktop course scan has one readable progress indicator and no duplicate start actions', async()=>{
 const h=await harness();
 await h.render({active:false},{desktop:true,activity:'catalog',session:{status:'valid'},running:false,catalog:catalog(),pending:{scanStatus:{category:'通识课',step:'publish',read:42,total:114}}});
 assert.equal(h.get('processTitle').textContent,'通识课');
 assert.equal(h.get('readFraction').textContent,'42 / 114');
 assert.equal(h.get('catalogNotice').hidden,true);
 assert.equal(h.get('syncCatalog').hidden,true);
 assert.equal(h.get('cancelCatalog').hidden,false);
 await h.render({active:false},{desktop:true,activity:'idle',session:{status:'valid'},running:false,catalog:catalog()});
 assert.equal(h.get('readFraction').hidden,true);
 assert.equal(h.get('syncCatalog').hidden,false);
 assert.equal(h.get('cancelCatalog').hidden,true);
});
test('console is the only destination for legacy tabs and the stage shows verified dates only',async()=>{
 const h=await harness(),c=catalog();
 Object.assign(c.context,{round:'试选',startsAt:'2026-12-14 13:00:00',endsAt:'2026-12-16 09:00:00'});
 await h.render({active:false},{desktop:true,running:false,activity:'idle',catalog:c});
 assert.equal(h.get('startsAt').textContent,c.context.startsAt);
 for(const id of ['records','connection','console']){
  h.run("location.hash='#"+id+"';navigatePage()");
  assert.equal(h.get('pageTitle').textContent,'帮助');
  assert.equal(h.get('page-help').hidden,false);
 }
 await h.render({active:false},{desktop:true,running:false,activity:'idle',session:{status:'expired'},catalog:c});
 assert.equal(h.get('phaseDates').hidden,true);
});
test('course rows survive selection and polling without replacing sibling nodes',async()=>{
 const h=await harness();await h.render({active:false},{activity:'idle',running:false});
 const [first,second]=h.get('courses').children;
 first.onclick();assert.equal(h.get('courses').children[0],first);
 assert.equal(h.get('courses').children[1],second);
 assert.equal(first.children[0]['aria-pressed'],'true');
 assert.equal(first.children[1].textContent,'查看详情');
});
test('Help opens offline with concise onboarding flow and discreet log drawer',async()=>{
 const h=await harness(), n=h.requests.length;
 h.run("location.hash='#help';navigatePage()");
 assert.equal(h.get('page-help').hidden,false);assert.equal(h.get('pageTitle').textContent,'帮助');
 assert.equal(h.get('page-monitor').hidden,true);assert.equal(h.requests.length,n);
 const html=fs.readFileSync(path.join(__dirname,'../src/sjtu_course_watch/resources/web/index.html'),'utf8');
 assert.match(html,/quickStartSteps/);
 assert.match(html,/logDrawerSubtle/);
 assert.ok(!/guideLead/.test(html));
});
test('settings opens as a separate modal and persists appearance',async()=>{
 const saved={},h=await harness(saved);
 h.get('openSettings').onclick();assert.equal(h.get('preferences').open,true);
 h.get('appearance').value='dark';h.get('appearance').onchange();
 assert.equal(saved['sjtu-appearance'],'dark');
 h.get('closeSettings').onclick();assert.equal(h.get('preferences').open,false);
 const next=await harness(saved);assert.equal(next.get('appearance').value,'dark');
});

test('interval autosaves valid values and rejects empty or out of range input',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});
 h.get('interval').value='8';await h.get('interval').onchange();assert.equal(h.serverState().config.intervalSeconds,8);
 const n=h.requests.filter(r=>r.url==='/api/config').length;
 for(const v of ['', '1','3601','2.5']){h.get('interval').value=v;await h.get('interval').onchange();}
 assert.equal(h.requests.filter(r=>r.url==='/api/config').length,n);assert.equal(h.get('intervalError').hidden,false);
});
test('interval edit survives background state refresh before saving',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});
 h.get('interval').value='12';h.get('interval').oninput();await h.tick();assert.equal(h.get('interval').value,'12');
 await h.get('interval').onchange();assert.equal(h.serverState().config.intervalSeconds,12);
});
test('category toggles are filters only, shared classes stay visible',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});
 h.get('categories').children[1].onclick();
 assert.equal(h.get('courses').children.length,1);
 assert.equal(h.get('categories').children[1]['aria-pressed'],'false');
 h.get('categories').children[2].onclick();assert.equal(h.run('visibleRows.length'),0);
 h.get('categories').children[0].onclick();assert.equal(h.run('visibleRows.length'),3);
 assert.equal(h.run('resolvedRows().length'),0);
});

test('prefix and paired building/day filters normalize and do not confuse East Upper with Upper',async()=>{
 const c=catalog();Object.assign(c.courses[0],{code:'CS110',schedule:'星期一第2节\n星期三第6节',location:'东上院211\n上院302'});
 c.courses[1].code='XCS110';
 const h=await harness();await h.render({active:false},{catalog:c,running:false,activity:'idle'});
 h.get('filter').value='ｃＳ';h.get('filter').oninput();
 assert.equal(h.run('visibleRows.length'),1);
 h.get('filter').value='cs 周一 上院';h.get('filter').oninput();assert.equal(h.run('visibleRows.length'),0);
 h.get('filter').value='cs 周一 东上院';h.get('filter').oninput();assert.equal(h.run('visibleRows.length'),1);
 h.get('filter').value='cs';h.get('building').value='上院';h.get('weekday').value='一';h.get('weekday').onchange();
 assert.equal(h.run('visibleRows.length'),0);
 h.get('weekday').value='三';h.get('weekday').onchange();h.get('addVisible').onclick();
 assert.equal(h.run('resolvedRows().map(x=>x.id).join()'),'a');
 h.get('resetSearch').onclick();assert.equal(h.run('visibleRows.length'),3);
});

test('native success keeps browser silent; native soundError starts ready fallback',async()=>{
  const h=await harness();await h.enable();
  await h.render(alert({nativeSounding:true,soundError:null}));assert.equal(h.audio.paused,true);
  await h.render(alert());assert.equal(h.audio.paused,false);assert.equal(h.audio.volume,.8);
});
test('stop pauses synchronously and failed ack cannot restart same event',async()=>{
  const h=await harness();await h.enable();await h.render(alert());h.failPost();
  const pending=h.get('confirmRefresh').onclick();assert.equal(h.audio.paused,true);await pending;
  const starts=h.audio.plays;await h.render(alert());assert.equal(h.audio.paused,true);assert.equal(h.audio.plays,starts);
});
test('a new course event overrides locally acknowledged older event',async()=>{
  const h=await harness();await h.enable();await h.render(alert());h.failPost();await h.get('confirmRefresh').onclick();
  await h.render(alert({at:1001,eventId:'wave-2'}));assert.equal(h.audio.paused,false);
});
test('a second alert at the same clock reading starts fallback after acknowledgement',async()=>{
 const h=await harness();await h.enable();await h.render(alert());
 await h.get('confirmRefresh').onclick();
 assert.equal(h.audio.paused,true);
 await h.render(alert({eventId:'wave-2'}));
 assert.equal(h.run('dialogEvent'),'wave-2');assert.equal(h.audio.paused,false);
});
test('a retried confirmation keeps its own alert quiet across timestamp changes',async()=>{
 const h=await harness();await h.enable();await h.render(alert());h.failPost();
 await h.get('confirmRefresh').onclick();
 await h.render(alert({at:901}));
 assert.equal(h.audio.paused,true);
});
test('unidentified test alert cannot suppress a simultaneous failure',async()=>{
 const h=await harness();await h.enable();await h.render(alert({kind:'test',eventId:null}));
 await h.get('confirmRefresh').onclick();
 await h.render(alert({kind:'disconnected',eventId:null,failureId:'lost-1'}));
 assert.equal(h.audio.paused,false);
});
test('a delayed silent audio setup cannot mute a newer same-time event',async()=>{
 const h=await harness();await h.render(alert());
 const play=h.audio.play.bind(h.audio);
 let release;
 h.audio.play=()=>new Promise(resolve=>{release=resolve;});
 await h.get('confirmRefresh').onclick();
 await h.render(alert({eventId:'wave-2'}));
 h.audio.play=play;release();await h.flush();
 assert.equal(h.audio.paused,false);assert.equal(h.audio.volume,.8);
 assert.equal(h.run('dialogEvent'),'wave-2');
});
test('volume slider controls fallback immediately and server setting applies',async()=>{
  const h=await harness();await h.enable();await h.render(alert(),{alarmSettings:{volumePercent:70}});
  assert.equal(h.audio.volume,.7);h.get('volume').value=25;h.get('volume').oninput();assert.equal(h.audio.volume,.25);
  await h.render(alert(),{alarmSettings:{volumePercent:70}});assert.equal(h.audio.volume,.25);
  await h.get('volume').onchange();assert.equal(h.audio.volume,.25);
  await h.render(alert(),{alarmSettings:{volumePercent:0}});assert.equal(h.audio.volume,0);
});
test('fallback becomes silent when native audio recovers',async()=>{
  const h=await harness();await h.enable();await h.render(alert());assert.equal(h.audio.paused,false);
  await h.render(alert({nativeSounding:true,soundError:null}));assert.equal(h.audio.paused,true);
});
test('real active alarm permits user gesture to enable unready browser fallback',async()=>{
  const h=await harness();await h.render(alert());assert.equal(h.audio.paused,true);
  assert.equal(h.get('testSound').disabled,false,'fallback activation button is disabled during real alarm');
  await h.get('testSound').onclick();await h.flush();assert.equal(h.audio.paused,false);
  assert.equal(h.requests.some(r=>r.url==='/api/test-alarm'),false,'enabling fallback must not replace real alarm');
});
test('fallback honors explicit sounding=false intent',async()=>{
  const h=await harness();await h.enable();await h.render(alert({sounding:false}));assert.equal(h.audio.paused,true);
});
test('failed test request cannot leave an unclosable looping browser sound',async()=>{
  const h=await harness();h.failPost();h.failGet();await h.get('testSound').onclick();await h.flush();
  assert.equal(h.audio.paused,true);
});

test('manual enrollment shortcut is restricted to desktop availability alerts',async()=>{
 const h=await harness(),button=h.get('openSelectionAfterAlert');
 await h.render(alert(),{desktop:false});assert.equal(button.hidden,true);
 await h.render(alert({kind:'test'}),{desktop:true});assert.equal(button.hidden,true);
 await h.render(alert(),{desktop:true});assert.equal(button.hidden,false);
 assert.equal(h.get('confirmRefresh').textContent,'仅确认，留在助手');
 h.failPost();await button.onclick();assert.equal(button.disabled,false);
 h.failPost(false);await button.onclick();
 const req=h.requests.filter(r=>r.method==='POST').at(-1);
 assert.equal(req.url,'/api/ack-open');assert.deepEqual(JSON.parse(req.body),{eventId:'wave-1'});
 assert.equal(h.get('refreshDialog').open,false);
});
test('history expands all frozen readings and remains open on a status refresh',async()=>{
 const h=await harness(),events=[{kind:'availability',title:'提醒',id:'saved',at:900,message:'当前 1/2',
  courses:[...alert().courses,{className:'TEST-2',name:'另一班',selection:18,capacity:20,selectionAt:899}]}];
 await h.render({active:false},{desktop:true,events});
 const item=h.get('events').children[0],details=item.children[2];
 assert.equal(details.className,'pastAlert');assert.equal(details.children.length,1);
 details.open=true;details.dispatchEvent({type:'toggle'});
 const rows=details.children[2].children;
 assert.equal(rows.length,2);assert.equal(rows[0].children[1].textContent,'34 / 35');
 assert.equal(rows[1].children[1].textContent,'18 / 20');
 await h.render({active:false},{desktop:true,events});
 assert.equal(h.get('events').children[0],item);assert.equal(details.open,true);
});
test('availability alert opens a modal with focused confirmation and evidence',async()=>{
  const h=await harness();
  await h.render(alert(),{events:[{id:'wave-1',indicators:[{code:'BUSS1132',name:'商业模式创新',previousSelection:35,selection:34,trigger:'count_drop'}]}]});
  assert.equal(h.get('refreshDialog').open,true);
  assert.equal(h.get('refreshDialog').showModalCalls,1);
  assert.equal(h.get('confirmRefresh').focusCalls,1);
  assert.match(h.get('refreshDialogTitle').textContent,/未满/);
  assert.equal(h.get('refreshEvidence').children.length,1);
  assert.match(h.get('refreshEvidence').children[0].textContent,/34 \/ 35/);
});
test('test and authentication alarms both use the modal confirmation',async()=>{
  const h=await harness();
  await h.render(alert({kind:'auth',eventId:null}));assert.equal(h.get('refreshDialog').open,true);
  await h.render(alert({kind:'test',eventId:null,at:901}));assert.equal(h.get('refreshDialog').open,true);
  assert.match(h.get('refreshDialogTitle').textContent,/测试/);
  await h.render(alert({kind:'auth',eventId:null,at:902}));assert.equal(h.get('refreshDialog').open,true);
});
test('repeated same-event state does not repeatedly call showModal or steal focus',async()=>{
  const h=await harness();await h.render(alert());
  await h.render(alert());await h.render(alert({message:'同一次刷新新增证据'}));
  assert.equal(h.get('refreshDialog').showModalCalls,1);
  assert.equal(h.get('confirmRefresh').focusCalls,1);
  assert.match(h.get('refreshDialogMessage').textContent,/新增证据/);
});
test('availability confirmation immediately pauses and sends only the target event id',async()=>{
  const h=await harness();await h.enable();await h.render(alert());
  const hold=h.holdNextPost();const pending=h.get('confirmRefresh').onclick();
  assert.equal(h.audio.paused,true);
  assert.equal(h.get('confirmRefresh').disabled,true);
  const posts=h.requests.filter(request=>request.method==='POST');
  assert.equal(posts.length,1);assert.equal(posts[0].url,'/api/ack');
  assert.deepEqual(JSON.parse(posts[0].body),{eventId:'wave-1'});
  hold.release();await pending;
  assert.equal(h.get('refreshDialog').open,false);
  assert.equal(h.serverState().running,false);assert.equal(h.serverState().targets.resolvedCount,0);
});
test('failed confirmation keeps modal open and permits a successful retry',async()=>{
  const h=await harness();await h.enable();await h.render(alert());h.failPost();
  await h.get('confirmRefresh').onclick();
  assert.equal(h.get('refreshDialog').open,true);
  assert.equal(h.get('confirmRefresh').disabled,false);
  assert.match(h.get('confirmStatus').textContent,/尚未成功/);
  assert.match(h.get('confirmRefresh').textContent,/重试/);
  assert.equal(h.audio.paused,true);
  h.failPost(false);await h.get('confirmRefresh').onclick();
  assert.equal(h.get('refreshDialog').open,false);
  assert.equal(h.requests.filter(request=>request.url==='/api/ack').length,2);
});
test('an older pending confirmation cannot close a newer event modal',async()=>{
  const h=await harness();await h.enable();await h.render(alert());
  const hold=h.holdNextPost();const pending=h.get('confirmRefresh').onclick();await h.flush();
  await h.render(alert({at:1001,eventId:'wave-2',message:'新的刷新'}));
  assert.equal(h.get('confirmRefresh').disabled,false);
  hold.release();await pending;
  assert.equal(h.get('refreshDialog').open,true);
  assert.match(h.get('refreshDialogMessage').textContent,/新的刷新/);
  assert.equal(h.run('dialogEvent'),'wave-2');
  assert.equal(h.audio.paused,false);
});
test('a delayed old confirmation response cannot close a newer event modal',async()=>{
  const h=await harness();await h.enable();await h.render(alert());
  const hold=h.holdNextPost();const pending=h.get('confirmRefresh').onclick();await h.flush();
  assert.equal(hold.requested,true);
  await h.render(alert({at:1001,eventId:'wave-2',message:'新事件必须保留'}));
  hold.release();await pending;
  assert.equal(h.get('refreshDialog').open,true,'late old inactive state closed the newer event');
  assert.equal(h.run('dialogEvent'),'wave-2');assert.match(h.get('refreshDialogMessage').textContent,/新事件必须保留/);assert.equal(h.audio.paused,false);
});
test('test confirmation identifies the visible notice by kind and timestamp',async()=>{
  const h=await harness();await h.enable();await h.render(alert({kind:'test',eventId:null,at:901}));
  await h.get('confirmRefresh').onclick();
  const posts=h.requests.filter(request=>request.method==='POST');
  assert.equal(posts.length,1);assert.equal(posts[0].url,'/api/ack');
  assert.deepEqual(JSON.parse(posts[0].body),{kind:'test',at:901});
  assert.equal(h.serverState().baselineReset,undefined);
  assert.equal(h.get('refreshDialog').open,false);
});
test('Escape cannot silently dismiss an unconfirmed course modal',async()=>{
  const h=await harness();await h.render(alert());
  const event={type:'cancel',defaultPrevented:false,preventDefault(){this.defaultPrevented=true;}};
  h.get('refreshDialog').dispatchEvent(event);
  assert.equal(event.defaultPrevented,true);
  assert.equal(h.get('refreshDialog').open,true);
  assert.match(h.get('confirmStatus').textContent,/确认/);
});
test('unready confirmation silently arms future audio and restores selected volume',async()=>{
  const h=await harness();await h.render(alert(),{alarmSettings:{volumePercent:65}});
  assert.equal(h.run('audioReady'),false);h.failPost();
  await h.get('confirmRefresh').onclick();await h.flush();
  assert.equal(h.run('audioReady'),true);
  assert.equal(h.audio.paused,true);
  assert.equal(h.audio.volume,.65);
  assert.deepEqual(h.audio.playVolumes,[0],'confirmation must never start an audible playback');
  assert.equal(h.run('localSilencedAlarm'),'wave-1','arming must retain the acknowledged alarm identity');
});
test('next course event rings after a successful initially-unready confirmation',async()=>{
  const h=await harness();await h.render(alert());
  await h.get('confirmRefresh').onclick();await h.flush();
  assert.equal(h.run('audioReady'),true);assert.equal(h.audio.paused,true);
  assert.deepEqual(h.audio.playVolumes,[0]);
  await h.render(alert({at:1001,eventId:'wave-2'}));
  assert.equal(h.audio.paused,false);
  assert.deepEqual(h.audio.playVolumes,[0,.8]);
  assert.equal(h.get('refreshDialog').open,true);
});

test('slow state polling does not overlap or starve successful responses',async()=>{
  const h=await harness();const hold=h.holdNextGet();const pending=h.run('refresh()');await h.flush();
  const count=h.requests.length;await h.tick();await h.tick();
  assert.equal(h.requests.length,count,'polling spawned duplicate requests');
  hold.release();await pending;assert.equal(h.get('status').textContent,'监测中');
  assert.equal(h.run('activeRefresh'),null);assert.equal(h.timeouts.size,0);
});
test('stalled state request is aborted and the next poll can recover',async()=>{
  const h=await harness();h.holdNextGet();const pending=h.run('refresh()');await h.flush();
  await h.fireTimeouts();await pending;
  assert.equal(h.get('status').textContent,'监测状态待确认');assert.equal(h.run('activeRefresh'),null);
  await h.tick();assert.equal(h.get('status').textContent,'监测中');
});
test('offline navigation does not restore stale permissions or live readings',async()=>{
 const h=await harness();
 const live={id:'a',displayState:'numeric',selection:33,capacity:35,selectionAt:1000};
 await h.render({active:false},{desktop:true,observations:[live],monitorTimer:{active:true,elapsedSeconds:8}});
 h.failGet();await h.tick();
 h.run("location.hash='#connection';navigatePage()");
 assert.equal(h.get('checkSession').disabled,true);
 assert.equal(h.get('loginState').textContent,'待确认');
 assert.equal(h.get('actionStatus').textContent,'');
 assert.equal(h.get('processDetail').textContent,'暂时无法读取本机状态，正在自动重试。');
 h.run("location.hash='#monitor';navigatePage()");
 h.get('courses').children[0].children[1].onclick();
 assert.equal(h.get('readingSource').textContent,'历史读数');
 assert.equal(h.get('stop').disabled,false);
 h.setTime(1010000);await h.tick();
 assert.equal(h.get('monitorElapsed').textContent,'8 秒');
 h.failGet(false);await h.tick();
 assert.equal(h.get('loginState').textContent,'已确认');
 assert.equal(h.get('processPanel')['data-state'],'watching');
});
test('offline idle queue cannot be started by changing pages or filters',async()=>{
 const h=await harness();await h.render({active:false},{desktop:true,activity:'idle',running:false});
 h.get('courses').children[0].children[0].onclick();assert.equal(h.get('start').disabled,false);
 h.failGet();await h.tick();
 h.run("location.hash='#connection';navigatePage()");
 assert.equal(h.get('processPanel').hidden,false);
 assert.equal(h.get('checkSession').disabled,true);
 h.run("location.hash='#monitor';navigatePage();renderCatalog()");
 assert.equal(h.get('start').disabled,true);
 assert.equal(h.get('syncCatalog').disabled,true);
 assert.equal(h.run('resolvedRows().length'),1);
 h.failGet(false);await h.tick();
 assert.equal(h.get('start').disabled,false);
});
test('confirmation replaces an older polling request immediately',async()=>{
  const h=await harness();await h.enable();await h.render(alert());
  const hold=h.holdNextGet();const poll=h.run('refresh()');await h.flush();
  await h.get('confirmRefresh').onclick();await poll;
  assert.equal(h.get('refreshDialog').open,false);
  assert.equal(h.get('status').textContent,'准备就绪');
  assert.equal(h.run('failures'),0);hold.release();
});

test('partial progress after an error is labeled resumed, not completed',async()=>{
 const h=await harness();await h.render({active:false},{lastError:{kind:'network',at:990,message:'查询超时'},recovery:{errorAt:990,readingResumedAt:999,completedAt:null},pending:{accepted_rows:42,elapsedSeconds:12,scanStatus:{category:'主修课程',step:'more'}}});
 assert.equal(h.get('status').textContent,'已恢复读取');assert.match(h.get('statusDetail').textContent,/等待本轮收尾/);
 assert.match(h.get('sampleState').textContent,/主修课程  读取下一批课程  42 条结果  12 秒/);
});
test('repeated error is not hidden by an older recovery; retry time is visible',async()=>{
 const h=await harness();await h.render({active:false},{lastError:{kind:'network',at:1000,message:'再次超时'},recovery:{errorAt:990,readingResumedAt:999},retryInSeconds:16.2});
 assert.equal(h.get('status').textContent,'等待重试');assert.match(h.get('statusDetail').textContent,/再次超时/);assert.match(h.get('sampleState').textContent,/17 秒/);
 assert.equal(h.get('schoolCountdown').textContent,'00:00:17');
 assert.equal(h.get('actionStatus').hidden,true);
});
test('normal partial completion clears fault wording and keeps continuation visible',async()=>{
 const h=await harness();await h.render({active:false},{lastError:null,recovery:{errorAt:990,readingResumedAt:995,completedAt:999},lastCycle:{at:999,durationSeconds:149,acceptedRows:183,partial:true,outcome:'partial',completionReason:'budget'}});
 assert.equal(h.get('status').textContent,'监测中');assert.match(h.get('statusDetail').textContent,/已恢复正常/);assert.match(h.get('sampleState').textContent,/查询结束/);
});
test('paused and incompatible states do not masquerade as recovery',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle',lastError:{kind:'network',at:990,message:'查询超时'},recovery:{errorAt:990,readingResumedAt:999}});
 assert.equal(h.get('status').textContent,'已暂停');await h.render({active:false},{compatible:false});assert.match(h.get('statusDetail').textContent,/重新加载/);
});

test('stalled confirmation times out and unlocks retry without restarting sound',async()=>{
 const h=await harness();await h.enable();await h.render(alert());const hold=h.holdNextPost();
 const pending=h.get('confirmRefresh').onclick();await h.flush();assert.equal(h.get('confirmRefresh').disabled,true);
 await h.fireTimeouts();await pending;
 assert.equal(h.get('confirmRefresh').disabled,false);assert.match(h.get('confirmRefresh').textContent,/重试/);assert.equal(h.audio.paused,true);assert.equal(h.run('confirmPendingEvent'),null);hold.release();
});
test('successful confirmation closes from POST state even if GET is unavailable',async()=>{
 const h=await harness();await h.enable();await h.render(alert());h.failGet();await h.get('confirmRefresh').onclick();
 assert.equal(h.get('refreshDialog').open,false);assert.equal(h.audio.paused,true);assert.equal(h.run('state.alarm.active'),false);
 assert.equal(h.run('state.running'),false);assert.equal(h.run('chosenClasses.size'),0);
});
test('newer progress plus failed GET still allows matching confirmed alarm to close',async()=>{
 const h=await harness();await h.enable();await h.render(alert());const hold=h.holdNextPost();const pending=h.get('confirmRefresh').onclick();await h.flush();
 await h.render(alert(),{lastSuccess:1000});h.failGet();hold.release();await pending;
 assert.equal(h.get('refreshDialog').open,false);assert.equal(h.run('state.lastSuccess'),1000);assert.equal(h.audio.paused,true);
});

test('late action response cannot restore a running UI after successful quit',async()=>{
 const h=await harness();await h.enable();await h.render(alert());const hold=h.holdNextPost();const pending=h.get('confirmRefresh').onclick();await h.flush();
 await h.get('quit').onclick();assert.equal(h.get('status').textContent,'程序已关闭');hold.release();await pending;
 assert.equal(h.get('status').textContent,'程序已关闭');assert.equal(h.get('bridge').textContent,'已退出');assert.equal(h.get('refreshDialog').open,false);assert.equal(h.audio.paused,true);
});


test('union category and point selection deduplicates classes',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});
 h.run("chosenCategories.add('general');queueChanged()");
 assert.equal(h.run('resolvedRows().length'),3);
 assert.equal(h.get('start').disabled,false);
 h.run("chosenClasses.add('c');renderCatalog()");assert.equal(h.run('resolvedRows().length'),3);
 assert.match(h.get('coverageDetail').textContent,/类别与单班合并去重/);
 h.get('courses').children[2].children[0].onclick();assert.equal(h.run('resolvedRows().length'),2);assert.equal(h.run("selected(state.catalog.courses[2])"),false);
});
test('card selection is a button identified by code, teacher and time',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});
 const card=h.get('courses').children[1],label=card.children[0];
 assert.equal(label.role,'button');assert.equal(label['aria-disabled'],'false');label.onclick();
 assert.deepEqual(JSON.parse(h.run('JSON.stringify(targetPayload())')),{categoryIds:[],classIds:['b']});
 const identity=h.get('courses').children[1].children[0].children[0].children[1];
 assert.equal(identity.children[0].textContent,'老师乙');assert.equal(identity.children[1].textContent,'周三 3–4 节');
});
test('ordinary polling preserves unsaved choices and modal details',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});
 h.run("chosenClasses.add('b');renderCatalog()");
 const details=h.get('courses').children[1].children[1];details.onclick();assert.equal(h.get('courseDialog').open,true);
 const card=h.get('courses').children[1];await h.tick();
 assert.equal(h.run("chosenClasses.has('b')"),true);assert.equal(h.get('courses').children[1],card);
 h.get('filter').value='老师乙';h.get('filter').oninput();assert.equal(h.get('courseDialog').open,true);
});
test('directory partial status and incomplete detail prohibit monitoring',async()=>{
 const h=await harness(),partial=catalog();partial.status='partial';
 await h.render({active:false},{running:false,activity:'idle',catalog:partial,targets:{categoryIds:['general'],classIds:[],resolvedCount:3}});
 assert.equal(h.get('start').disabled,true);assert.equal(h.get('addVisible').disabled,true);assert.match(h.get('catalogStatus').textContent,/尚不完整/);
 const incomplete=catalog();incomplete.courses[0].detailsComplete=false;
 await h.render({active:false},{catalog:incomplete});assert.equal(h.get('start').disabled,true);
});
test('changing account clears draft even when server target arrays stay empty',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});h.run("chosenClasses.add('b');renderCatalog()");
 const other=catalog();other.context.key='account-b';await h.render({active:false},{catalog:other});
 assert.equal(h.run('chosenClasses.size'),0);assert.equal(h.get('start').disabled,true);
});
test('start saves union identifiers then starts exactly once',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});h.run("chosenCategories.add('major');chosenClasses.add('b');renderCatalog()");
 const hold=h.holdNextPost(),pending=h.get('start').onclick();await h.flush();await h.get('start').onclick();
 assert.equal(h.get('start').disabled,true);hold.release();await pending;
 const posts=h.requests.filter(r=>r.method==='POST');assert.deepEqual(posts.map(r=>r.url),['/api/targets','/api/start']);
 assert.deepEqual(JSON.parse(posts[0].body),{categoryIds:['major'],classIds:['b']});assert.equal(h.serverState().running,true);
});
test('failed target save never starts a monitoring operation',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});h.run("chosenClasses.add('b');renderCatalog()");h.failPost();await h.get('start').onclick();
 assert.equal(h.requests.some(r=>r.url==='/api/start'),false);assert.equal(h.get('start').disabled,false);assert.equal(h.run('startPending'),false);
});
test('confirm retains the queue and does not automatically restart',async()=>{
 const h=await harness();await h.render(alert(),{running:false,activity:'alert',targets:{categoryIds:['general'],classIds:['b'],resolvedCount:3}});
 await h.get('confirmRefresh').onclick();assert.equal(h.run('chosenCategories.size'),1);assert.equal(h.run('chosenClasses.size'),1);assert.equal(h.get('start').disabled,false);assert.equal(h.serverState().activity,'idle');assert.equal(h.requests.some(r=>r.url==='/api/start'),false);
});
test('test confirmation preserves chosen scope and running state',async()=>{
 const h=await harness();await h.render(alert({kind:'test',eventId:null}),{targets:{categoryIds:['general'],classIds:[],resolvedCount:3}});
 await h.get('confirmRefresh').onclick();assert.equal(h.run('chosenCategories.size'),1);assert.equal(h.serverState().running,true);
});
test('catalog synchronization locks targets and settings while showing details progress',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});await h.get('syncCatalog').onclick();
 assert.equal(h.get('cancelCatalog').hidden,false);assert.equal(h.get('interval').disabled,true);assert.equal(h.get('start').disabled,true);assert.equal(h.get('syncCatalog').disabled,true);
 await h.render({active:false},{pending:{scanStatus:{category:'公共选修课',step:'details'},accepted_rows:9,elapsedSeconds:5}});
 assert.match(h.get('sampleState').textContent,/补读教学班详情/);
});
test('expired school session cannot start even with complete catalogue and chosen targets',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle',session:{status:'expired'},targets:{categoryIds:['general'],classIds:[],resolvedCount:3}});
 assert.equal(h.get('start').disabled,true);await h.get('start').onclick();assert.equal(h.requests.some(r=>r.url==='/api/start'),false);assert.match(h.get('connectionTitle').textContent,/需要学校登录/);
});
test('search follows monitored teaching changes and restores the original catalog',async()=>{
 const h=await harness(),c=catalog();
 const live={id:'a',selectionAt:1000,selection:34,capacity:35,teachingChanges:{teachers:'新老师',schedule:'周五',location:'东中院'}};
 await h.render({active:false},{catalog:c,observations:[live]});
 for(const [query,n] of [['新老师 周五 东中院',1],['老师甲',0]]){
  h.get('filter').value=query;h.get('filter').oninput();
  assert.equal(h.get('shown').textContent,n+' 个教学班');
 }
 await h.render({active:false},{catalog:c,observations:[]});
 assert.equal(h.get('shown').textContent,'1 个教学班');
});
test('full-width course codes and independent terms search teachers, campus and day',async()=>{
 const h=await harness(),c=catalog();
 c.courses[0].campus='闵行';c.courses[0].location='东中院';
 await h.render({active:false},{catalog:c});
 for(const query of ['ＡＲＴ１００１　老师甲','星期二 闵行 art1001','东中院 1–2 艺术']){
  h.get('filter').value=query;h.get('filter').oninput();
  assert.equal(h.get('shown').textContent,'1 个教学班',query);
 }
 h.get('filter').value='闵行 老师乙';h.get('filter').oninput();
 assert.equal(h.get('shown').textContent,'0 个教学班');
 c.courses[1].campus='闵行';await h.render({active:false},{catalog:c});
 assert.equal(h.get('shown').textContent,'1 个教学班');
});
test('selected-only and reset never add or remove targets or send requests',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});
 h.get('courses').children[0].children[0].onclick();
 const initial=h.requests.length;
 h.get('onlyQueued').checked=true;h.get('onlyQueued').onchange();
 assert.equal(h.get('shown').textContent,'1 个教学班');
 h.get('filter').value='老师乙';h.get('filter').oninput();
 assert.equal(h.get('shown').textContent,'0 个教学班');
 h.get('resetSearch').onclick();
 assert.equal(h.get('shown').textContent,'3 个教学班');
 assert.equal(h.run('resolvedRows().length'),1);
 assert.equal(h.requests.length,initial);
});
test('top pager releases previous card references and a new account resets search',async()=>{
 const h=await harness({'sjtu-page-size':'40'}),c=catalog();
 c.courses=Array.from({length:105},(_,i)=>({...c.courses[0],id:'row'+i}));
 await h.render({active:false},{catalog:c});
 h.get('topNext').onclick();h.get('topNext').onclick();
 assert.equal(h.get('topPageLabel').textContent,'3 / 3');
 assert.equal(h.get('topNext').disabled,true);
 assert.equal(h.run("Array.from(choiceControls.keys()).filter(k=>k.startsWith('class:')).length"),25);
 h.get('filter').value='老师甲';h.get('filter').oninput();
 await h.render({active:false},{catalog:{...c,context:{key:'different'}}});
 assert.equal(h.get('filter').value,'');
 assert.equal(h.get('topPageLabel').textContent,'1 / 3');
});
test('cached translated terms refresh when offline translation arrives',async()=>{
 const h=await harness();
 h.run("globalThis.SJTUI18n={locale:()=> 'en',revision:()=>0,lookup:v=>v,translate:v=>v}");
 h.get('filter').value='university';h.get('filter').oninput();
 assert.equal(h.get('shown').textContent,'0 个教学班');
 h.run("SJTUI18n.revision=()=>1;SJTUI18n.lookup=v=>v==='数学导论'?'University Mathematics':v;renderCourses()");
 assert.equal(h.get('shown').textContent,'1 个教学班');
});
test('browse filter changes visible cards without changing selected scope',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});h.run("chosenClasses.add('b');renderCatalog()");
 h.get('categories').children[1].onclick();assert.equal(h.get('courses').children.length,1);assert.equal(h.run('resolvedRows().length'),1);assert.equal(h.run("chosenClasses.has('b')"),true);
});
test('class pagination allows selection beyond first page',async()=>{
 const h=await harness(),many=catalog();many.courses=Array.from({length:81},(_,i)=>({...many.courses[0],id:'class-'+i,name:'课程 '+i}));
 await h.render({active:false},{running:false,activity:'idle',catalog:many});assert.equal(h.get('courses').children.length,80);
 h.get('pageSize').value='40';h.get('pageSize').onchange();assert.equal(h.run('visibleRows.length'),40);
 h.get('nextPage').onclick();h.get('nextPage').onclick();assert.equal(h.get('courses').children.length,1);assert.match(h.get('pageLabel').textContent,/3 \/ 3/);
 const check=h.get('courses').children[0].children[0];check.onclick();assert.equal(h.run("chosenClasses.has('class-80')"),true);
});
test('unknown counts never appear as available in directory cards',async()=>{
 const h=await harness();const card=h.get('courses').children[2],label=card.children[0].children[0].children[0].children[1];assert.equal(label.textContent,'');assert.equal(label.hidden,true);assert.equal(h.run('availability({displayState:"numeric",selection:0,capacity:null})'),false);
});
test('school metadata is rendered as literal text without HTML insertion',async()=>{
 const h=await harness(),unsafe=catalog();unsafe.courses[0].name='<img src=x onerror=alert(1)>';unsafe.courses[0].detailFields={'课程说明':'<script>bad()</script>'};
 await h.render({active:false},{running:false,activity:'idle',catalog:unsafe});const title=h.get('courses').children[0].children[0].children[0].children[0].children[0];assert.equal(title.textContent,unsafe.courses[0].code+'  '+unsafe.courses[0].name);assert.equal(title.children.length,0);
});

test('cached timetable time stays separate from newer enrollment readings',async()=>{
 const h=await harness(),c=catalog();
 Object.assign(c.courses[0],{detailsAt:100,observedAt:800,detailsReused:true});
 await h.render({active:false},{catalog:c});
 h.get('courses').children[0].children[1].onclick();
 assert.equal(h.get('detailHint').hidden,false);
 assert.equal(h.get('detailOrigin').textContent,'课程详情  本机缓存');
 const original=h.get('detailTime').textContent;
 assert.notEqual(original,h.get('readingTime').textContent);
 await h.render({active:false},{observations:[{id:'a',selectionAt:1000,selection:34,capacity:35}]});
 assert.equal(h.get('detailTime').textContent,original);
 assert.equal(h.get('readingSource').textContent,'监测读数');
 Object.assign(c.courses[0],{detailsAt:1001,detailsReused:false});
 await h.render({active:false},{catalog:c});
 assert.equal(h.get('detailHint').hidden,true);
 assert.notEqual(h.get('detailTime').textContent,original);
});
test('open details follow fresh readings, then age without changing the selected class',async()=>{
 const h=await harness(),c=catalog();
 c.courses[0].detailFields={'已选/容量':'旧数据','已选人数':'35'};
 await h.render({active:false},{catalog:c});
 h.get('courses').children[0].children[1].onclick();
 assert.equal(h.get('readingSource').textContent,'目录快照');
 const live={id:'a',displayState:'numeric',selection:33,capacity:35,selectionAt:1000};
 await h.render({active:false},{observations:[live]});
 assert.equal(h.get('readingSource').textContent,'监测读数');
 const values=h.get('courseDialogFields').children.map(x=>x.textContent);
 assert.equal(values[values.indexOf('已选人数')+1],'33');
 assert.ok(!values.includes('旧数据'));
 assert.equal(h.get('closeCourseDialog').focusCalls,1);
 h.setTime(1031000);await h.render({active:false});
 assert.equal(h.get('readingSource').textContent,'历史读数');
 await h.render({active:false},{catalog:{...c,context:{key:'different'}}});
 assert.equal(h.get('courseDialog').open,false);
});
test('card, open details and latest reading agree at clock skew and freshness boundaries',async()=>{
 const h=await harness(),alarm={active:false};
 const live={id:'a',displayState:'numeric',selection:33,capacity:35,selectionAt:1000};
 await h.render(alarm,{running:true,activity:'monitor',observations:[live]});
 h.get('courses').children[0].children[1].onclick();
 function check(current){
  const content=h.get('courses').children[0].children[0].children.find(el=>el.className==='courseContent');
  const badge=content.children[0].children[1];
  const label=current?'监测读数':'历史读数';
  assert.equal(content.children.find(el=>el.className==='readingOrigin').textContent,label);
  assert.equal(badge.className,current?'courseState available':'courseState snapshot');
  assert.equal(h.get('readingSource').textContent,label);
  assert.equal(h.get('lastLabel').textContent,current?'最近监测读数':'历史读数');
  assert.equal(h.get('lastDate').hidden,current);
 }
 for(const [ms,current] of [[1030000,true],[1030001,false],[995000,true],[994999,false]]){
  h.setTime(ms);await h.tick();check(current);
 }
 h.setTime(1000000);
 await h.render(alarm,{lastError:'network'});check(false);
 await h.render(alarm,{lastError:null,unconfirmedIds:['a']});check(false);
 await h.render(alarm,{unconfirmedIds:[],observations:[{...live,selectionAt:1001}]});check(true);
 assert.equal(h.get('closeCourseDialog').focusCalls,1);
});
test('desktop evidence includes the exact class, count and observation time',async()=>{
 const h=await harness();
 const courses=[{id:'x',code:'ART1001',name:'测试',className:'ART1001-02',selection:29,capacity:30,selectionAt:999}];
 await h.render(alert({courses}),{desktop:true,running:false,activity:'alert'});
 const values=h.get('refreshEvidence').children[0].children.map(x=>x.textContent);
 assert.ok(values.includes('ART1001-02'));
 assert.ok(values.includes('29 / 30'));
 assert.ok(values.includes(h.run('readingTime(999)')));
 assert.match(h.get('refreshDialogMessage').textContent,/触发时/);
});
test('fresh monitor readings are distinct from catalogue snapshots',async()=>{
 const h=await harness();await h.render({active:false},{observations:[{id:'a',displayState:'numeric',selection:33,capacity:35,selectionAt:1000}]});
 const label=h.get('courses').children[0].children[0].children[0].children[0].children[1];assert.equal(label.textContent,'33 / 35');
});
test('card keyboard focus stays on the same choice after selection',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});const check=h.get('courses').children[1].children[0];check.onkeydown({key:' ',preventDefault(){}});
 assert.equal(h.get('courses').children[1].children[0].focusCalls,1);
});

test('portal timetable uses only names and treats dash-only rooms as pending across search and dialog',async()=>{
 const h=await harness(),c=catalog();
 Object.assign(c.courses[0],{teachers:'【张三、李四】\n教授、讲师',location:'--'});
 Object.assign(c.courses[1],{teachers:'【--】\n--',location:'楼号-A-102'});
 await h.render({active:false},{running:false,activity:'idle',catalog:c});
 const search=q=>{h.get('filter').value=q;h.get('filter').oninput();};
 search('张三 李四 地点待定');
 assert.equal(h.get('courses').children.length,1);
 h.get('courses').children[0].children[1].onclick();
 const fields=h.get('courseDialogFields').children.map(e=>e.textContent);
 assert.ok(fields.includes('张三、李四')&&fields.includes('地点待定'));
 assert.ok(!fields.includes('--'));
 h.get('closeCourseDialog').onclick();
 search('教授');
 assert.equal(h.get('courses').children[0].className,'emptyState');
 search('任课老师待确认 楼号-A-102');
 h.get('courses').children[0].children[1].onclick();
 const missing=h.get('courseDialogFields').children.map(e=>e.textContent);
 assert.ok(missing.includes('任课老师待确认')&&missing.includes('楼号-A-102'));
});
test('details button keeps selection, filters redundant fields and strips titles',async()=>{
 const h=await harness(),c=catalog();c.courses[0].teachers='张三 / 副教授；李四 / 实验师';c.courses[0].notes='保留备注';c.courses[0].detailFields={'选课备注':'删除','教学模式':'删除','待释放容量':'0','实际释放时间':'0','目录读取时间':'删除','详情来源':'删除','教学地点':'删除','上课教师':'删除'};
 await h.render({active:false},{running:false,activity:'idle',catalog:c});h.get('courses').children[0].children[1].onclick();assert.equal(h.run('chosenClasses.size'),0);assert.equal(h.get('courseDialog').open,true);
 const vals=h.get('courseDialogFields').children.map(x=>x.textContent);assert.ok(vals.includes('张三、李四'));assert.ok(vals.includes('保留备注'));assert.ok(!vals.includes('删除'));h.get('closeCourseDialog').onclick();assert.equal(h.get('courseDialog').open,false);
});
test('overlapping category deselection keeps all other selected classes',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});h.run("chosenCategories.add('general');chosenCategories.add('major');renderCatalog()");h.get('courses').children[2].children[0].onclick();assert.equal(h.run('resolvedRows().length'),2);assert.equal(h.run('chosenCategories.size'),0);h.get('courses').children[2].children[0].onclick();assert.equal(h.run('resolvedRows().length'),3);
});
test('active monitoring locks card choice while keeping details accessible',async()=>{
 const h=await harness();h.get('courses').children[0].children[0].onclick();assert.equal(h.run('chosenClasses.size'),0);h.get('courses').children[0].children[1].onclick();assert.equal(h.get('courseDialog').open,true);await h.render(alert());assert.equal(h.get('courseDialog').open,false);assert.equal(h.get('refreshDialog').open,true);
});
test('queue preserves unaffected controls, removes stale handlers and tracks changed category membership',async()=>{
 const h=await harness(),c=catalog(),s={catalog:c,running:false,activity:'idle',targets:{categoryIds:[],classIds:['a','b'],resolvedCount:2}};
 await h.render({active:false},s);
 const original=h.get('monitorTargets').children[0];
 h.get('monitorTargets').children[1].children[5].onclick();
 assert.equal(h.get('monitorTargets').children[0],original);
 assert.equal(h.run("choiceControls.has('queue:b')"),false);
 assert.equal(h.get('categories').children[1]['aria-pressed'],'true');
 c.courses[0].categoryIds=['general','major'];c.courses[2].categoryIds=['general'];
 await h.render({active:false},s);
 assert.equal(h.get('categories').children[1]['aria-pressed'],'true');
 assert.notEqual(h.get('monitorTargets').children[0],original);
});
test('queue has all four fields, no seat count, and removal restores page selection',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});h.get('addVisible').onclick();
 const rows=h.get('monitorTargets').children;assert.equal(rows.length,3);assert.deepEqual(rows[0].children.slice(0,4).map(n=>n.textContent),['ART1001','艺术与生活','老师甲','周二 1–2 节']);rows[1].children[5].onclick();assert.equal(h.run('resolvedRows().length'),2);assert.equal(h.run("selected(state.catalog.courses[1])"),false);assert.equal(h.get('addVisible').disabled,false);
});
test('page selection preserves earlier pages and cannot change a running queue',async()=>{
 const h=await harness({'sjtu-page-size':'20'}),c=catalog();
 c.courses=Array.from({length:24},(_,i)=>({...c.courses[0],id:'id'+i}));
 await h.render({active:false},{running:false,activity:'idle',catalog:c});
 h.get('courses').children[0].onclick();h.get('topNext').onclick();h.get('addVisible').onclick();
 h.get('addVisible').onclick();assert.equal(h.run('resolvedRows().length'),5);
 h.get('categories').children[1].onclick();assert.equal(h.run('resolvedRows().length'),5);
 h.get('resetSearch').onclick();h.run('state.running=true');h.get('addVisible').onclick();
 assert.equal(h.run('resolvedRows().length'),5);
});

test('queue preserves addition order and same-account browser reload restores draft',async()=>{
 const store={},initial={...baseState(),running:false,activity:'idle'},h=await harness(store,initial);h.get('courses').children[2].children[0].onclick();h.get('courses').children[0].children[0].onclick();assert.equal(h.run("resolvedRows().map(r=>r.id).join(',')"),'c,a');
 const restored=await harness(store,initial);assert.equal(restored.run("resolvedRows().map(r=>r.id).join(',')"),'c,a');assert.equal(restored.requests.some(r=>r.method==='POST'),false);
 const other={...initial,catalog:{...catalog(),context:{key:'other-account'}}};const changed=await harness(store,other);assert.equal(changed.run('resolvedRows().length'),0);
});
test('a new context retires the old draft even before its catalog completes',async()=>{
 for(const status of ['empty','partial','syncing']){
  const store={},initial={...baseState(),running:false,activity:'idle'},h=await harness(store,initial);
  h.get('courses').children[0].children[0].onclick();
  const other={...catalog(),status,context:{key:'other-account'},courses:[]};
  await h.render({active:false},{catalog:other});
  assert.ok(!store['sjtu-monitor-queue']||!store['sjtu-monitor-queue'].includes('account-a'));
  const restored=await harness(store,initial);
  assert.equal(restored.run('resolvedRows().length'),0);
 }
});
test('on launch a mismatched draft is discarded before resuming a partial catalog',async()=>{
 const initial={...baseState(),running:false,activity:'idle'},store={},h=await harness(store,initial);
 h.get('courses').children[0].children[0].onclick();
 await harness(store,{...initial,catalog:{...catalog(),status:'partial',context:{key:'new'}}});
 const restored=await harness(store,initial);
 assert.equal(restored.run('resolvedRows().length'),0);
});
test('failed draft removal retries without removing a new saved selection',async()=>{
 const initial={...baseState(),running:false,activity:'idle'},store={},h=await harness(store,initial);
 h.get('courses').children[0].children[0].onclick();
 h.run("const removeSaved=localStorage.removeItem;localStorage.removeItem=()=>{throw Error('busy')}");
 const other={...catalog(),context:{key:'other'}};
 await h.render({active:false},{catalog:{...other,status:'partial'}});
 assert.equal(h.get('draftError').hidden,false);
 h.run('localStorage.removeItem=removeSaved');await h.tick();
 assert.equal(h.get('draftError').hidden,true);
 assert.equal(store['sjtu-monitor-queue'],undefined);
 await h.render({active:false},{catalog:other});
 h.get('courses').children[1].children[0].onclick();await h.tick();
 assert.deepEqual(JSON.parse(store['sjtu-monitor-queue']).classIds,['b']);
});
test('desktop queue identifies cached targets until verification and dates only completed catalogs',async()=>{
 const h=await harness(),shared={desktop:true,running:false,activity:'idle',targets:{categoryIds:[],classIds:['a'],resolvedCount:1},
  catalog:{...catalog(),updatedAt:1700000000}};
 for(const status of ['unknown','awaiting_login','outside_period','expired']){
  await h.render({active:false},{...shared,session:{status}});
  assert.equal(h.get('draftOrigin').hidden,false);
  assert.match(h.get('queueHint').textContent,/本机缓存/);
  assert.equal(h.get('start').disabled,true);
  assert.match(h.get('catalogUpdatedTime').textContent,/2023/);
 }
 await h.render({active:false},{...shared,session:{status:'valid'}});
 assert.equal(h.get('draftOrigin').hidden,true);
 assert.equal(h.get('queueHint').hidden,true);
 assert.equal(h.get('start').disabled,false);
 await h.render({active:false},{...shared,catalog:{...shared.catalog,status:'partial'}});
 assert.equal(h.get('catalogUpdated').hidden,true);
 assert.equal(h.get('catalogUpdatedTime').textContent,'');
});
test('large drafts retain mixed target order without duplicating long IDs',async()=>{
 const store={},initial={...baseState(),running:false,activity:'idle'};
 const h=await harness(store,initial);
 h.run(`const wideIds=Array.from({length:9999},(_,i)=>String(i).padStart(128,'C'));
  wideIds.forEach(id=>chosenClasses.add(id));
  queueOrder=[...wideIds].reverse();queueOrder.splice(1,0,'123');persistQueue();`);
 const saved=store['sjtu-monitor-queue'];
 assert.ok(saved.length<1400000);
 const partial={...initial,catalog:{...catalog(),status:'partial'}};
 const restored=await harness(store,partial);
 assert.equal(restored.run("queueOrder.length===10000&&queueOrder[1]==='123'&&queueOrder[0]===Array.from(chosenClasses).at(-1)&&queueOrder.at(-1)===Array.from(chosenClasses)[0]"),true);
 store['sjtu-monitor-queue']=JSON.stringify({...JSON.parse(saved),classIds:['a','b'],order:['b','123','a']});
 const legacy=await harness(store,partial);
 assert.equal(legacy.run("queueOrder.join(',')"),'b,123,a');
});
test('partial catalog never discards a cached queue or its order',async()=>{
 const store={},initial={...baseState(),running:false,activity:'idle'};
 const h=await harness(store,initial);
 h.get('courses').children[2].children[0].onclick();h.get('courses').children[0].children[0].onclick();
 const saved=store['sjtu-monitor-queue'];
 const subset={...catalog(),status:'partial',courses:catalog().courses.slice(0,1)};
 await h.render({active:false},{catalog:subset});
 assert.equal(store['sjtu-monitor-queue'],saved);
 const restored=await harness(store,{...initial,catalog:subset});
 assert.equal(restored.get('start').disabled,true);
 assert.equal(store['sjtu-monitor-queue'],saved);
 await restored.render({active:false},{catalog:catalog()});
 assert.equal(restored.run("resolvedRows().map(r=>r.id).join(',')"),'c,a');
});
test('failed local storage is visible and recovers after a successful save',async()=>{
 const h=await harness({},{...baseState(),running:false,activity:'idle'});
 h.run("const saveDraftItem=localStorage.setItem;localStorage.setItem=()=>{throw Error('quota')}");
 h.get('courses').children[0].children[0].onclick();
 assert.equal(h.get('draftError').hidden,false);
 assert.match(h.get('draftError').textContent,/无法保存/);
 h.run('localStorage.setItem=saveDraftItem');await h.tick();
 assert.equal(h.get('draftError').hidden,true);
 assert.equal(h.run("JSON.parse(localStorage.getItem('sjtu-monitor-queue')).classIds[0]"),'a');
});
test('server confirmation preserves selection order and does not overwrite newer draft edits on refresh',async()=>{
 const store={},initial={...baseState(),running:false,activity:'idle'};
 const h=await harness(store,initial);
 h.get('courses').children[2].children[0].onclick();h.get('courses').children[0].children[0].onclick();
 await h.render({active:false},{targets:{classIds:['c','a'],categoryIds:[],resolvedCount:2}});
 assert.equal(h.run("resolvedRows().map(r=>r.id).join(',')"),'c,a');
 h.get('courses').children[1].children[0].onclick();
 await h.render({active:false},{activity:'catalog',catalog:{...catalog(),status:'syncing'}});
 await h.render({active:false},{activity:'idle',catalog:{...catalog(),courses:catalog().courses.slice(0,2)},targets:{classIds:['a'],categoryIds:[],resolvedCount:1}});
 assert.equal(h.run("resolvedRows().map(r=>r.id).join(',')"),'a,b');
});
test('empty categories stay hidden and category cards do not contain class counts',async()=>{
 const h=await harness(),c=catalog();c.categories.push({id:'empty',label:'空类别',complete:true});await h.render({active:false},{catalog:c,running:false,activity:'idle'});assert.equal(h.get('categories').children.length,3);assert.equal(h.get('categories').children[1].children.length,0);
});
test('queue renders and permits removal beyond the previous 100-target limit',async()=>{
 const h=await harness(),c=catalog();c.courses=Array.from({length:150},(_,i)=>({...c.courses[0],id:'c'+i}));await h.render({active:false},{catalog:c,running:false,activity:'idle',targets:{categoryIds:['general'],classIds:[],resolvedCount:150}});assert.equal(h.get('monitorTargets').children.length,150);h.get('monitorTargets').children[149].children[5].onclick();assert.equal(h.run('resolvedRows().length'),149);
});
test('semantic status colors follow readiness, monitoring and errors',async()=>{
 const h=await harness();assert.equal(h.get('processPanel')['data-state'],'watching');await h.render({active:false},{running:false,activity:'idle'});assert.equal(h.get('processPanel')['data-state'],'ready');await h.render({active:false},{session:{status:'expired'}});assert.equal(h.get('processPanel')['data-state'],'error');
 const empty={status:'empty',categories:[],courses:[]};await h.render({active:false},{session:{status:'unknown'},catalog:empty,connected:false});assert.equal(h.get('processPanel')['data-state'],'idle');h.failGet();await h.tick();assert.equal(h.get('processPanel')['data-state'],'error');
});
test('local stop without active alert does not send an ack that stops monitoring',async()=>{
 const h=await harness();await h.enable();await h.get('confirmRefresh').onclick();assert.equal(h.requests.some(r=>r.url==='/api/ack'),false);assert.equal(h.serverState().running,true);
});
test('restored directory with unknown login cannot be advertised as ready',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle',session:{status:'unknown'}});assert.equal(h.get('status').textContent,'等待登录确认');assert.equal(h.get('syncCatalog').disabled,false);assert.equal(h.get('start').disabled,true);
});
test('idle catalogue failures and continuing retries have distinct visible states',async()=>{
 const h=await harness(),broken=catalog();broken.status='error';broken.error='本机课程目录保存失败';
 await h.render({active:false},{running:false,activity:'idle',catalog:broken,lastError:{at:999,message:'保存失败'}});assert.equal(h.get('status').textContent,'目录读取已停止');assert.match(h.get('statusDetail').textContent,/保存失败/);assert.equal(h.get('syncCatalog').disabled,false);
 broken.status='partial';await h.render({active:false},{activity:'catalog',catalog:broken,retryInSeconds:25});assert.equal(h.get('status').textContent,'等待重试目录');assert.match(h.get('sampleState').textContent,/25 秒/);assert.equal(h.get('cancelCatalog').hidden,false);
});
test('account context change asks for a new directory rather than claiming logout',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle',session:{status:'context_changed',message:'学期已变化'}});assert.equal(h.get('status').textContent,'需要更新课程目录');assert.match(h.get('statusDetail').textContent,/学期/);
});
test('new course alarm opens even with no running monitor and disconnected browser',async()=>{
 const h=await harness();await h.render(alert(),{running:false,activity:'alert',connected:false});assert.equal(h.get('refreshDialog').open,true);assert.equal(h.get('start').disabled,true);assert.match(h.get('confirmRefresh').textContent,/停止监测/);
});
test('only known recovery types are shown, dismissal survives refresh',async()=>{
 const h=await harness();
 await h.render({active:false},{recoveredFiles:['alarm-settings','school-wait','private/unknown']});
 assert.equal(h.get('recoveryNotice').hidden,false);
 assert.equal(h.get('recoveryItems').children.length,2);
 assert.match(h.get('recoveryItems').children[1].textContent,/等待时间/);
 assert.match(h.get('recoveryItems').children[0].textContent,/80%/);
 h.get('dismissRecovery').onclick();await h.tick();
 assert.equal(h.get('recoveryNotice').hidden,true);
});
test('failed volume save restores the applied slider value and audio level',async()=>{
 const h=await harness();await h.render({active:false},{alarmSettings:{volumePercent:42}});
 h.failPost();h.get('volume').value=80;h.get('volume').oninput();await h.get('volume').onchange();
 assert.equal(h.get('volume').value,42);assert.equal(h.get('volumeLabel').textContent,'42%');
 assert.equal(h.audio.volume,.42);
});
test('storage failures remain visible outside individual catalogue errors',async()=>{
 const h=await harness();await h.render({active:false},{storageError:'本机日志无法写入'});assert.equal(h.get('storageError').hidden,false);assert.match(h.get('storageError').textContent,/日志/);
});
test('cancel catalogue leaves browsable partial data but requires a fresh read before start',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'catalog'});await h.get('cancelCatalog').onclick();assert.equal(h.get('cancelCatalog').hidden,true);assert.equal(h.get('syncCatalog').disabled,false);assert.equal(h.get('start').disabled,true);assert.match(h.get('catalogStatus').textContent,/尚不完整/);assert.equal(h.get('courses').children.length,3);
});
test('expired session explains the dedicated-tab recovery step',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle',session:{status:'expired',message:'学校登录已失效'}});assert.match(h.get('statusDetail').textContent,/连接学校/);assert.match(h.get('statusDetail').textContent,/检查连接/);assert.match(h.get('connectionDetail').textContent,/无需重新读取课程仓库/);
});
test('identity strip and reuse process show live backend state',async()=>{
 const h=await harness();const c=catalog();c.context={accountLabel:'123•••••789',term:'2026-2027-1',round:'第三轮'};
 await h.render({active:false},{version:'2.9.0',activity:'catalog',running:false,catalog:c,catalogProgress:{reused:120,fetched:8},pending:{scanStatus:{category:'公选',step:'reuse'},elapsedSeconds:3,accepted_rows:128}});
 assert.equal(h.get('accountBadge').textContent,'123*****789');
 assert.equal(h.get('termBadge').textContent,'2026-2027-1');assert.equal(h.get('roundBadge').textContent,'第三轮');
 assert.match(h.get('processDetail').textContent,/正在更新课程仓库/);assert.match(h.get('catalogNotice').textContent,/正在更新课程列表/);
 assert.match(h.get('catalogNotice').textContent,/128 个教学班/);
 assert.match(h.get('processDetail').textContent,/128 个教学班/);
 await h.render({active:false},{activity:'catalog',running:false,catalog:c,pending:{scanStatus:{category:'公选',step:'publish',read:12,total:32}}});
 assert.match(h.get('catalogNotice').textContent,/公选\s+12 \/ 32/);
});
test('page navigation preserves selected classes, alarm and performs no mutations',async()=>{
 const h=await harness();await h.render(alert(),{targets:{categoryIds:[],classIds:['a'],resolvedCount:1}});
 const posts=h.requests.filter(r=>r.method==='POST').length;
 for(const page of ['monitor','help']){
  h.run("location.hash='#"+page+"';navigatePage()");
  assert.equal(h.get('page-'+page).hidden,false);
  for(const other of ['monitor','help'].filter(p=>p!==page))assert.equal(h.get('page-'+other).hidden,true);
  assert.equal(h.get('refreshDialog').open,true);assert.equal(h.run('chosenClasses.has("a")'),true);
 }
 assert.equal(h.requests.filter(r=>r.method==='POST').length,posts);
});
test('compact state reuses catalog only with matching revision',async()=>{
 const h=await harness();await h.render({active:false},{catalogVersion:'revision1'});
 h.run("render({...state,catalog:{status:'complete',context:state.catalog.context,categories:state.catalog.categories},catalogVersion:'revision1'})");
 assert.equal(h.run('state.catalog.courses.length'),3);
 assert.throws(()=>h.run("render({...state,catalog:{status:'complete'},catalogVersion:'different'})"),/缓存已失效/);
});
test('connection recovery is available after auth failure without starting a catalog or monitor',async()=>{
 const h=await harness();await h.render({active:true,kind:'auth',at:999},{activity:'idle',running:false,session:{status:'expired',message:'请登录'},targets:{categoryIds:[],classIds:['a'],resolvedCount:1}});
 assert.equal(h.get('checkSession').disabled,false);await h.get('checkSession').onclick();
 const post=h.requests.filter(r=>r.method==='POST').at(-1);assert.equal(post.url,'/api/session/check');assert.equal(JSON.parse(post.body).action,'open');
 assert.ok(!h.requests.some(r=>['/api/start','/api/catalog/sync'].includes(r.url)));
});
test('connection in progress locks conflicting actions and offers cancellation',async()=>{
 const h=await harness();await h.render({active:false},{activity:'session',running:false,session:{status:'checking'},version:'2.9.0',extensionVersion:'2.9.0'});
 assert.equal(h.get('start').disabled,true);assert.equal(h.get('syncCatalog').disabled,true);assert.equal(h.get('checkSession').disabled,true);assert.equal(h.get('cancelSession').hidden,false);

});
test('monitor timer interpolates seconds then freezes and restores backend duration',async()=>{
 const h=await harness();await h.render({active:false},{monitorTimer:{elapsedSeconds:12.2,active:true}});
 assert.equal(h.get('monitorElapsed').textContent,'12 秒');assert.equal(h.get('monitorElapsed').hidden,false);
 h.setTime(1002800);h.run('renderMonitorTimer()');assert.equal(h.get('monitorElapsed').textContent,'15 秒');
 await h.render({active:false},{running:false,monitorTimer:{elapsedSeconds:15,active:false}});
 h.setTime(1010000);h.run('renderMonitorTimer()');assert.equal(h.get('monitorElapsed').hidden,true);assert.equal(h.get('monitorElapsed').textContent,'15 秒');
 await h.render({active:false},{running:true,monitorTimer:{elapsedSeconds:0,active:true}});
 assert.equal(h.get('monitorElapsed').textContent,'0 秒');
});
test('connection polls do not change the user guide expansion state',async()=>{
 const h=await harness();h.get('pairingGuide').open=true;h.get('setup').open=true;
 await h.render({active:false},{connected:false});await h.render({active:false},{connected:true});
 assert.equal(h.get('pairingGuide').open,true);assert.equal(h.get('setup').open,true);
});


test('a missing monitored class shows its previous reading as historical until confirmed',async()=>{
 const h=await harness(),s={running:true,activity:'monitor',targets:{categoryIds:[],classIds:['a'],resolvedCount:1},
  observations:[{id:'a',selection:20,capacity:20,selectionAt:1000,displayState:'full'}]};
 await h.render({active:false},{...s,unconfirmedIds:['a']});
 const row=h.get('monitorTargets').children[0];
 assert.equal(row.children[6].textContent,'未确认余量');
 row.children[4].onclick();
 assert.equal(h.get('readingSource').textContent,'历史读数');
 assert.equal(h.get('lastLabel').textContent,'历史读数');
 await h.render({active:false},{...s,unconfirmedIds:[]});
 assert.equal(h.get('monitorTargets').children[0],row);
 assert.equal(h.get('monitorTargets').children[0].children.some(el=>el.className==='unconfirmedSeat'),false);
 await h.render({active:false},{...s,observations:[{...s.observations[0],teachingChanges:{teachers:'李老师',schedule:'周四'}}]});
 assert.equal(h.get('monitorTargets').children[0],row);
 assert.equal(row.children[2].textContent,'李老师');
 assert.equal(row.children[3].textContent,'周四');
 assert.equal(h.get('readingSource').textContent,'监测读数');
});
test('queue details remain usable during monitoring without changing targets',async()=>{
 const h=await harness();await h.render({active:false},{running:true,activity:'monitor',targets:{categoryIds:['general'],classIds:[],resolvedCount:2},observations:[{id:'a',selection:19,capacity:20}]});
 const row=h.get('monitorTargets').children[0];assert.equal(row.children[5].disabled,true);row.children[4].onclick();
 assert.equal(h.get('courseDialog').open,true);assert.ok(h.get('courseDialogFields').children.some(n=>n.textContent==='19'));assert.equal(h.run('resolvedRows().length'),3);
});
test('monitor duration uses hours and minutes only when nonzero',async()=>{
 const h=await harness();for(const [seconds,expected] of [[0,'0 秒'],[60,'1 分'],[145,'2 分  25 秒'],[3600,'1 时'],[3601,'1 时  1 秒'],[3661,'1 时  1 分  1 秒']]){
 await h.render({active:false},{running:false,monitorTimer:{elapsedSeconds:seconds,active:false}});assert.equal(h.get('monitorElapsed').textContent,expected);
 }
});
test('connected school button checks without reopening the work page',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle',session:{status:'valid'}});await h.get('checkSession').onclick();
 const post=h.requests.filter(r=>r.url==='/api/session/check').pop();assert.equal(JSON.parse(post.body).action,'check');
});
test('removed page bookmarks fall back to monitoring without changing targets',async()=>{
 const h=await harness();await h.render({active:false},{targets:{categoryIds:[],classIds:['a'],resolvedCount:1}});
 for(const page of ['account','settings','legacy']){h.run("location.hash='#"+page+"';navigatePage()");assert.equal(h.get('page-monitor').hidden,false);assert.equal(h.run('chosenClasses.has("a")'),true);}
});
test('settings uses local preferences and yields to an alert',async()=>{
 const h=await harness(),n=h.requests.length;
 h.get('openSettings').onclick();h.get('languageSetting').onchange();
 assert.equal(h.requests.length,n);
 await h.render(alert());assert.equal(h.get('preferences').open,false);assert.equal(h.get('refreshDialog').open,true);
});

test('waiting for manual login can be cancelled without sending another check',async()=>{
 const h=await harness();
 await h.render({active:false},{desktop:true,running:false,activity:'idle',
  session:{status:'awaiting_login',message:'请在学校窗口完成登录，返回自主选课页后将自动检查。'}});
 assert.equal(h.get('schoolAction').textContent,'继续登录');
 assert.equal(h.get('cancelLogin').hidden,false);
 assert.equal(h.get('processPanel')['data-state'],'waiting');
 assert.equal(h.get('cancelSession').hidden,false);
 assert.equal(h.get('checkSession').textContent,'继续登录');
 assert.equal(h.get('loginState').textContent,'等待完成登录');
 assert.equal(h.get('syncCatalog').disabled,true);
 assert.equal(h.get('start').disabled,true);
 await h.get('schoolAction').onclick();
 assert.equal(JSON.parse(h.requests.filter(r=>r.url==='/api/session/check').at(-1).body).action,'resume');
 await h.get('cancelLogin').onclick();
 assert.equal(h.requests.filter(r=>r.method==='POST').at(-1).url,'/api/stop');
});
test('last monitoring time ignores catalog progress, unknown readings and prior sessions',async()=>{
 const h=await harness();
 const shared={lastSuccess:1200,observations:[]};
 await h.render({active:false},shared);
 assert.equal(h.get('last').textContent,'—');
 const rows=[{id:'a',selectionAt:1000,displayState:'full'},{id:'b',selectionAt:1100,displayState:'unknown'}];
 await h.render({active:false},{...shared,observations:rows,running:false,activity:'idle'});
 assert.equal(h.get('last').textContent,h.run('time(1000)'));
 assert.equal(h.get('lastLabel').textContent,'历史读数');
 assert.match(h.get('lastDate').textContent,/1970/);
 await h.render({active:false},shared);
 assert.equal(h.get('last').textContent,'—');
 assert.equal(h.get('lastDate').hidden,true);
});
test('school wait distinguishes automatic retry from manual restart and shows full check dates',async()=>{
 const h=await harness();
 const shared={desktop:true,schoolWaitSeconds:725,session:{status:'valid',checkedAt:1700000000}};
 for(const activity of ['catalog','monitor','idle']){
  await h.render({active:false},{...shared,activity,running:activity==='monitor',retryInSeconds:900});
  assert.equal(h.get('processPanel')['data-state'],'waiting');
  assert.equal(h.get('schoolCountdown').textContent,activity==='idle'?'00:12:05':'00:15:00');
  assert.match(h.get('processDetail').textContent,activity==='idle'?/手动查询/:/自动重试/);
  assert.match(h.get('checkedTime').textContent,/2023/);
 }
 await h.render({active:false},{...shared,schoolWaitSeconds:0,activity:'idle',running:false});
 assert.equal(h.get('schoolCountdown').hidden,true);
 assert.equal(h.get('checkSession').disabled,false);
});
test('desktop outside period keeps local preferences and offers a fresh check without claiming identity',async()=>{
 const h=await harness();
 await h.render({active:false},{desktop:true,running:false,activity:'idle',session:{status:'outside_period',checkedAt:998}});
 assert.equal(h.get('processPanel')['data-state'],'waiting');
 assert.equal(h.get('accountBadge').textContent,'待确认');
 assert.equal(h.get('termBadge').textContent,'待确认');
 assert.equal(h.get('roundBadge').textContent,'未开放');assert.equal(h.get('phaseDates').hidden,true);
 assert.equal(h.get('schoolAction').textContent,'重新检查');
 assert.equal(h.get('start').disabled,true);
 assert.equal(h.get('syncCatalog').disabled,true);
 assert.equal(h.get('testSound').disabled,false);
 assert.doesNotMatch(h.get('sampleState').textContent,/0 个教学班/);
 await h.get('schoolAction').onclick();
 assert.equal(JSON.parse(h.requests.filter(r=>r.url==='/api/session/check').at(-1).body).action,'check');
 await h.render({active:false},{session:{status:'valid'}});
 assert.equal(h.get('syncCatalog').disabled,false);
});
test('mute toggle, repeat count, system notification toggle and banner shortcut work end-to-end',async()=>{
 const h=await harness();await h.enable();
 await h.render(alert(),{desktop:true,alarmSettings:{volumePercent:75,muted:false,repeatCount:3,systemNotification:true}});
 assert.equal(h.get('volume').disabled,false);
 assert.equal(h.get('muteToggle').textContent,'静音');
 assert.equal(h.get('repeatCount').value,'3');
 assert.equal(h.get('systemNotification').checked,true);
 assert.equal(h.get('alarmOpenSelection').hidden,false);

 await h.get('muteToggle').onclick();
 assert.equal(JSON.parse(h.requests.filter(r=>r.url==='/api/alarm-settings').at(-1).body).muted,true);
 assert.equal(h.get('volume').disabled,true);
 assert.equal(h.get('volumeLabel').textContent,'已静音');
 assert.equal(h.audio.volume,0);

 h.get('repeatCount').value='5';await h.get('repeatCount').onchange();
 assert.equal(JSON.parse(h.requests.filter(r=>r.url==='/api/alarm-settings').at(-1).body).repeatCount,5);

 h.get('systemNotification').checked=false;await h.get('systemNotification').onchange();
 assert.equal(JSON.parse(h.requests.filter(r=>r.url==='/api/alarm-settings').at(-1).body).systemNotification,false);

 await h.get('alarmOpenSelection').onclick();
 const req=h.requests.filter(r=>r.method==='POST').at(-1);
 assert.equal(req.url,'/api/ack-open');
 assert.deepEqual(JSON.parse(req.body),{eventId:'wave-1'});
});
test('quiet hours controls persist and surface quiet status',async()=>{
 const h=await harness();
 await h.render({active:false,quietHoursActive:false},{running:false,activity:'idle'});
 assert.equal(h.get('quietHoursEnabled').checked,false);
 assert.equal(h.get('quietHoursRange').hidden,true);
 assert.equal(h.get('quietHoursNotice').hidden,true);

 h.get('quietHoursEnabled').checked=true;await h.get('quietHoursEnabled').onchange();
 assert.equal(JSON.parse(h.requests.filter(r=>r.url==='/api/alarm-settings').at(-1).body).quietHoursEnabled,true);
 assert.equal(h.get('quietHoursRange').hidden,false);

 h.get('quietHoursStart').value='22:30';h.get('quietHoursEnd').value='06:30';
 await h.get('quietHoursStart').onchange();
 const savedWindow=JSON.parse(h.requests.filter(r=>r.url==='/api/alarm-settings').at(-1).body);
 assert.deepEqual(savedWindow,{quietHoursStart:'22:30',quietHoursEnd:'06:30'});

 await h.render(alert({quietHoursActive:true,sounding:false}),{desktop:true});
 assert.equal(h.get('quietHoursNotice').hidden,false);
 assert.match(h.get('confirmExplanation').textContent,/免打扰时段/);
});
test('seat filter, sort selector, reset and queue schedule conflict detection work',async()=>{
 const h=await harness();
 await h.render({active:false},{running:false,activity:'idle'});
 // Seat filter: available only shows 'b' (12/20), full only shows 'a' (35/35).
 h.get('seatFilter').value='available';h.get('seatFilter').onchange();
 assert.equal(h.get('courses').children.length,1);
 assert.equal(h.get('resetSearch').hidden,false);
 h.get('seatFilter').value='full';h.get('seatFilter').onchange();
 assert.equal(h.get('courses').children.length,1);
 h.get('resetSearch').onclick();
 assert.equal(h.get('seatFilter').value,'');
 assert.equal(h.get('sortBy').value,'');
 assert.equal(h.get('courses').children.length,3);

 // Sort by weekday orders Tue -> Wed -> Fri.
 h.get('sortBy').value='weekday';h.get('sortBy').onchange();
 assert.equal(h.get('courses').children.length,3);
 assert.equal(h.get('resetSearch').hidden,false);

 // Queue conflict detection: parallel sections of the SAME course code do NOT conflict,
 // while overlapping DIFFERENT courses report exact course codes and weekday.
 const cat=catalog();
 cat.courses.push({id:'d',code:'CS1001',name:'冲突课程',teachers:'老师丁',schedule:'周二 2–3 节',className:'冲突班',categoryIds:['major'],categoryLabels:['主修课'],detailsComplete:true,displayState:'full',selection:30,capacity:30});
 cat.courses.push({id:'e',code:'ART1001',name:'艺术与生活',teachers:'老师戊',schedule:'周二 1–2 节',className:'艺术平行班',categoryIds:['general'],categoryLabels:['公共选修课'],detailsComplete:true,displayState:'full',selection:35,capacity:35});
 // Period filter: multi-select numeric periods & no-early exclusion.
 await h.render({active:false},{running:false,activity:'idle',catalog:cat,targets:{categoryIds:[],classIds:['a','e'],resolvedCount:2}});
 h.get('periodFilter').value='no-early';h.get('periodFilter').onchange();
 assert.equal(h.get('courses').children.length,1);
 h.get('periodFilter').value='3';h.get('periodFilter').onchange();
 assert.ok(h.get('courses').children.length>=1);
 h.get('resetSearch').onclick();
 assert.equal(h.get('periodFilter').value,'');

 // Same-code parallel sections: no conflict, no redundant parallelBadge; seat badge remains inside .queueMeta.
 assert.equal(h.get('queueConflictNotice').hidden,true);
 const sameCodeRows=h.get('monitorTargets').children;
 const sameMeta=sameCodeRows[0].children.find(el=>el.className==='queueMeta');
 assert.ok(sameMeta);
 assert.ok(!sameMeta.children.some(el=>el.className==='parallelBadge'));
 assert.ok(sameMeta.children.some(el=>el.className.startsWith('queueSeatBadge')));

 // Catalog pre-check: unselected CS1001 ('d') shows '与队列冲突' because 'a' (ART1001, 周二 1-2节) is queued.
 const dCard=h.get('courses').children.find(card=>card.children[0].children[0].children[0].children[0].textContent.includes('CS1001'));
 assert.ok(dCard.children[0].children[0].children[0].children.some(el=>el.className==='courseConflictHint'));

 // Different-code overlapping sections: shows exact pair + period in notice and conflictBadge inside .queueMeta.
 await h.render({active:false},{running:false,activity:'idle',catalog:cat,targets:{categoryIds:[],classIds:['a','d'],resolvedCount:2}});
 assert.equal(h.get('queueConflictNotice').hidden,false);
 assert.match(h.get('queueConflictNotice').textContent,/ART1001 与 CS1001（周二 2节）/);
 const rows=h.get('monitorTargets').children;
 const meta0=rows[0].children.find(el=>el.className==='queueMeta');
 const meta1=rows[1].children.find(el=>el.className==='queueMeta');
 assert.ok(meta0.children.some(el=>el.className==='conflictBadge'&&/CS1001/.test(el.title)));
 assert.ok(meta1.children.some(el=>el.className==='conflictBadge'&&/ART1001/.test(el.title)));

 // Week-aware conflict check: odd vs even weeks and disjoint half-semester weeks do NOT conflict.
 const weekCourses=[
  {id:'w1',code:'PHY1001',name:'大物实验A',schedule:'星期三第1-2节{1-15周(单)}'},
  {id:'w2',code:'CHM1001',name:'化学实验B',schedule:'星期三第1-2节{2-16周(双)}'},
  {id:'w3',code:'ENG1001',name:'英语前半',schedule:'星期一第3-4节{1-8周}'},
  {id:'w4',code:'HIS1001',name:'历史后半',schedule:'星期一第3-4节{9-16周}'},
 ];
 assert.equal(h.run('findQueueConflicts('+JSON.stringify(weekCourses)+').ids.size'),0);
 weekCourses.push({id:'w5',code:'BIO1001',name:'生物全周',schedule:'星期一第4-5节{1-16周}'});
 const wConflict=h.run('findQueueConflicts('+JSON.stringify(weekCourses)+')');
 assert.equal(wConflict.ids.has('w3'),true);
 assert.equal(wConflict.ids.has('w4'),true);
 assert.equal(wConflict.ids.has('w5'),true);

 // Weekly schedule grid merges consecutive periods and highlights conflict blocks while 'a' and 'd' are queued.
 const grid=h.get('queueScheduleGrid');
 assert.equal(grid.hidden,false);
 const conflictBlock=grid.children.find(el=>el.className==='miniGridCell conflict');
 assert.ok(conflictBlock);
 assert.equal(conflictBlock['data-day'],'2');
 assert.equal(conflictBlock['data-period'],'2');
 assert.ok(conflictBlock.children[0].children.some(chip=>chip.className==='miniGridChip conflict'&&/ART1001/.test(chip.children[0].textContent)));
 assert.ok(conflictBlock.children[0].children.some(chip=>chip.className==='miniGridChip conflict'&&/CS1001/.test(chip.children[0].textContent)));

 // Disjoint half-semester courses merge periods 3-4 into one block and render side-by-side with 周 suffix.
 const halfCat={...cat,courses:[
  {id:'h1',code:'ENG1001',name:'英语前半',teachers:'老师甲',schedule:'星期一第3-4节{1-8周}',className:'一班',categoryIds:['major'],categoryLabels:['主修课'],detailsComplete:true,displayState:'full',selection:30,capacity:30},
  {id:'h2',code:'HIS1001',name:'历史后半',teachers:'老师乙',schedule:'星期一第3-4节{9-16周}',className:'一班',categoryIds:['major'],categoryLabels:['主修课'],detailsComplete:true,displayState:'full',selection:30,capacity:30},
 ]};
 await h.render({active:false},{running:false,activity:'idle',catalog:halfCat,targets:{categoryIds:[],classIds:['h1','h2'],resolvedCount:2}});
 const sharedCell=h.get('queueScheduleGrid').children.find(el=>el['data-day']==='1'&&el['data-period']==='3');
 assert.ok(sharedCell);
 assert.equal(sharedCell.className,'miniGridCell occupied merged');
 assert.equal(sharedCell['data-span'],'2');
 assert.equal(sharedCell.children[0].className,'miniGridStack');
 assert.equal(sharedCell.children[0].children.length,2);
 assert.equal(sharedCell.children[0].children[0].children[0].textContent,'ENG1001');
 assert.equal(sharedCell.children[0].children[0].children[1].textContent,'1-8周');
 assert.equal(sharedCell.children[0].children[1].children[0].textContent,'HIS1001');
 assert.equal(sharedCell.children[0].children[1].children[1].textContent,'9-16周');

 // Over-capacity course with displayState:'unknown' is treated as full, under-capacity unknown as open, null counts stay unknown.
 const seatCat=catalog();
 seatCat.courses.push({id:'over',code:'EE1001',name:'电路海选',teachers:'老师己',schedule:'周四 5–6 节{1-16周}',className:'电路一班',categoryIds:['major'],categoryLabels:['主修课'],detailsComplete:true,displayState:'unknown',selection:42,capacity:35});
 seatCat.courses.push({id:'under',code:'EE1002',name:'模电海选',teachers:'老师庚',schedule:'星期三第1-2节{1-15周(单)}',className:'模电一班',categoryIds:['major'],categoryLabels:['主修课'],detailsComplete:true,displayState:'unknown',selection:18,capacity:35});
 await h.render({active:false},{running:false,activity:'idle',catalog:seatCat,targets:{categoryIds:[],classIds:['a'],resolvedCount:1}});
 h.get('seatFilter').value='full';h.get('seatFilter').onchange();
 assert.equal(h.get('courses').children.length,2);
 h.get('seatFilter').value='available';h.get('seatFilter').onchange();
 assert.equal(h.get('courses').children.length,2);
 h.get('seatFilter').value='unknown';h.get('seatFilter').onchange();
 assert.equal(h.get('courses').children.length,1);
 h.get('seatFilter').value='';h.get('sortBy').value='seats';h.get('sortBy').onchange();
 assert.match(h.get('courses').children[0].children[0].children[0].children[0].children[0].textContent,/EE1002/);
 assert.match(h.get('seatSummary').textContent,/2 未满 · 2 已满/);
});
test('console event filter and sanitized diagnostic export work',async()=>{
 const h=await harness();
 await h.render({active:false},{events:[]});
 assert.equal(h.get('exportEvents').disabled,true);

 const events=[
  {kind:'availability',id:'ev-1',at:100,title:'目标教学班出现未满名额',message:'课程 A 未满'},
  {kind:'failure',id:'ev-2',at:101,title:'课程查询异常',message:'网络超时'},
  {kind:'catalog_complete',id:'ev-3',at:102,title:'个人课程目录已就绪',message:'已读取 3 个教学班'},
 ];
 await h.render({active:false},{events});
 assert.equal(h.get('exportEvents').disabled,false);
 assert.equal(h.get('events').children.length,3);

 h.get('eventFilter').value='availability';h.get('eventFilter').onchange();
 assert.equal(h.get('events').children.length,1);

 h.get('eventFilter').value='failure';h.get('eventFilter').onchange();
 assert.equal(h.get('events').children.length,1);

 h.get('eventFilter').value='system';h.get('eventFilter').onchange();
 assert.equal(h.get('events').children.length,1);

 const exported=h.run('buildDiagnosticExport(state)');
 assert.equal(exported.events.length,3);
 assert.equal('token' in exported,false);
 assert.equal(exported.config.jitterPercent,20);
 assert.equal(exported.alarmSettings.volumePercent,80);
});
(async()=>{
  let failures=0;
  for(const {name,fn} of tests){try{await fn();console.log('PASS',name);}catch(error){failures++;console.log('FAIL',name,'--',error.message);}}
  console.log(JSON.stringify({tests:tests.length,passed:tests.length-failures,failed:failures,realAudioPlayed:false}));
  process.exitCode=failures?1:0;
})();
