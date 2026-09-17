/* Read-only app.js tests. Audio, the clock, DOM and HTTP are all simulated. */
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync(path.join(__dirname, '../static/app.js'), 'utf8');

function element() {
  return {value:'',textContent:'',hidden:false,disabled:false,children:[],open:false,showModalCalls:0,closeCalls:0,focusCalls:0,listeners:{},
    classList:{add(){},remove(){},toggle(){}},
    showModal(){this.showModalCalls++;this.open=true;},
    close(){this.closeCalls++;this.open=false;},
    focus(){this.focusCalls++;},
    addEventListener(type,listener){(this.listeners[type]||(this.listeners[type]=[])).push(listener);},
    dispatchEvent(event){for(const listener of this.listeners[event.type]||[])listener(event);return !event.defaultPrevented;},
    appendChild(child){this.children.push(child);return child;},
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
    config:{intervalSeconds:15,categoriesAll:true},alarmSettings:{volumePercent:85},events:[],
    alarm:{active:false,kind:null,at:null,snoozedUntil:null,sounding:false,nativeSounding:false,soundError:null}};
}
function alert(overrides={}) {
  return {active:true,kind:'availability',at:900,eventId:'wave-1',title:'目标教学班显示未满',
    message:'A 已显示未满',courses:[{id:'class-a',name:'课程 A',teachers:'老师甲',schedule:'周二 1–2 节',selection:34,capacity:35}],snoozedUntil:null,sounding:true,nativeSounding:false,soundError:'afplay failed',...overrides};
}
async function harness() {
  const elements = new Map(), requests=[], intervals=[], timeouts=new Map();let timerId=0;
  let currentTime=1_000_000, server=baseState(), postFails=false, getFails=false, nextGetHold=null, nextPostHold=null;
  const get=id=>{if(!elements.has(id))elements.set(id,element());return elements.get(id);};
  get('volume').value=85;
  class Clock extends Date {static now(){return currentTime;}}
  class AudioMock {
    constructor(url){this.url=url;this.paused=true;this.volume=1;this.plays=0;this.pauses=0;this.playVolumes=[];}
    async play(){this.plays++;this.playVolumes.push(this.volume);if(this.rejectPlay)throw Error('NotAllowedError');this.paused=false;}
    pause(){this.pauses++;this.paused=true;}
  }
  const context=vm.createContext({
    document:{getElementById:get,createElement:element,body:element(),activeElement:null,title:''},
    Audio:AudioMock,Date:Clock,AbortController,navigator:{clipboard:{writeText:async()=>{}}},
    setInterval(fn,ms){intervals.push({fn,ms});return intervals.length;},
    setTimeout(fn,ms){const id=++timerId;timeouts.set(id,{fn,ms});return id;},clearTimeout(id){timeouts.delete(id);},
    fetch:async(url,options={})=>{
      requests.push({url,...options});
      if(options.method==='POST') {
        const postHold=nextPostHold;nextPostHold=null;
        if(postFails)throw Error('HTTP unavailable');
        const body=JSON.parse(options.body||'{}');
        if(url==='/api/alarm-settings')server.alarmSettings.volumePercent=body.volumePercent;
        if(url==='/api/ack'&&server.alarm.kind==='availability'&&body.eventId===server.alarm.eventId){
          server.alarm={...server.alarm,active:false,sounding:false,nativeSounding:false};
          server.running=false;server.activity='idle';server.targets={categoryIds:[],classIds:[],resolvedCount:0};
        }
        if(url==='/api/targets')server.targets={...body,resolvedCount:2};
        if(url==='/api/start'){server.running=true;server.activity='monitor';}
        if(url==='/api/catalog/sync'){server.activity='catalog';server.catalog.status='syncing';server.targets={categoryIds:[],classIds:[],resolvedCount:0};}
        if(url==='/api/catalog/cancel'){server.activity='idle';server.running=false;server.catalog.status='partial';server.targets={categoryIds:[],classIds:[],resolvedCount:0};}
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
    get,requests,intervals,flush,timeouts,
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

test('native success keeps browser silent; native soundError starts ready fallback',async()=>{
  const h=await harness();await h.enable();
  await h.render(alert({nativeSounding:true,soundError:null}));assert.equal(h.audio.paused,true);
  await h.render(alert());assert.equal(h.audio.paused,false);assert.equal(h.audio.volume,.85);
});
test('stop pauses synchronously and failed ack cannot restart same event',async()=>{
  const h=await harness();await h.enable();await h.render(alert());h.failPost();
  const pending=h.get('stopSound').onclick();assert.equal(h.audio.paused,true);await pending;
  const starts=h.audio.plays;await h.render(alert());assert.equal(h.audio.paused,true);assert.equal(h.audio.plays,starts);
});
test('a new course event overrides locally acknowledged older event',async()=>{
  const h=await harness();await h.enable();await h.render(alert());h.failPost();await h.get('ack').onclick();
  await h.render(alert({at:1001,eventId:'wave-2'}));assert.equal(h.audio.paused,false);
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
test('failed test request leaves an enabled local stop control while browser audio plays',async()=>{
  const h=await harness();h.failPost();h.failGet();await h.get('testSound').onclick();await h.flush();
  assert.equal(h.audio.paused,false);
  assert.equal(h.get('stopSound').disabled,false,'browser test is looping but stop button remains disabled');
  const stop=h.get('stopSound').onclick();assert.equal(h.audio.paused,true);await stop;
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
test('test alarms open a modal while auth alarms do not',async()=>{
  const h=await harness();
  await h.render(alert({kind:'auth',eventId:null}));assert.equal(h.get('refreshDialog').open,false);
  await h.render(alert({kind:'test',eventId:null,at:901}));assert.equal(h.get('refreshDialog').open,true);
  assert.match(h.get('refreshDialogTitle').textContent,/测试/);
  await h.render(alert({kind:'auth',eventId:null,at:902}));assert.equal(h.get('refreshDialog').open,false);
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
test('test confirmation calls ordinary ack without an event ID',async()=>{
  const h=await harness();await h.enable();await h.render(alert({kind:'test',eventId:null,at:901}));
  await h.get('confirmRefresh').onclick();
  const posts=h.requests.filter(request=>request.method==='POST');
  assert.equal(posts.length,1);assert.equal(posts[0].url,'/api/ack');
  assert.deepEqual(JSON.parse(posts[0].body),{});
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
  assert.equal(h.run('localSilencedAlarm'),900,'arming must retain the acknowledged alarm identity');
});
test('next course event rings after a successful initially-unready confirmation',async()=>{
  const h=await harness();await h.render(alert());
  await h.get('confirmRefresh').onclick();await h.flush();
  assert.equal(h.run('audioReady'),true);assert.equal(h.audio.paused,true);
  assert.deepEqual(h.audio.playVolumes,[0]);
  await h.render(alert({at:1001,eventId:'wave-2'}));
  assert.equal(h.audio.paused,false);
  assert.deepEqual(h.audio.playVolumes,[0,.85]);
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
 assert.match(h.get('sampleState').textContent,/主修课程 · 加载更多课程 · 已用 12 秒 · 已收到 42/);
});
test('repeated error is not hidden by an older recovery; retry time is visible',async()=>{
 const h=await harness();await h.render({active:false},{lastError:{kind:'network',at:1000,message:'再次超时'},recovery:{errorAt:990,readingResumedAt:999},retryInSeconds:16.2});
 assert.equal(h.get('status').textContent,'等待重试');assert.match(h.get('statusDetail').textContent,/再次超时/);assert.match(h.get('sampleState').textContent,/17 秒/);
});
test('normal partial completion clears fault wording and keeps continuation visible',async()=>{
 const h=await harness();await h.render({active:false},{lastError:null,recovery:{errorAt:990,readingResumedAt:995,completedAt:999},lastCycle:{at:999,durationSeconds:149,acceptedRows:183,partial:true,outcome:'partial',completionReason:'budget'}});
 assert.equal(h.get('status').textContent,'监测中');assert.match(h.get('statusDetail').textContent,/已恢复正常/);assert.match(h.get('cycleDetail').textContent,/分批完成，剩余页面下轮继续/);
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
 const category=h.get('categories').children[0].children[0];category.checked=true;category.onchange();
 assert.equal(h.run('resolvedRows().length'),3);
 assert.equal(h.get('start').disabled,false);
 h.run("chosenClasses.add('c');renderCatalog()");assert.equal(h.run('resolvedRows().length'),3);
 assert.match(h.get('coverageDetail').textContent,/1 个类别 \+ 1 个单选/);
 assert.equal(h.get('courses').children[2].children[0].children[0].disabled,true,'category-included class cannot be individually unchecked');
});
test('point selection is a checkbox identified by teacher and time',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});
 const card=h.get('courses').children[1],label=card.children[0],check=label.children[0];
 assert.equal(check.type,'checkbox');assert.equal(check.disabled,false);check.checked=true;check.onchange();
 assert.deepEqual(JSON.parse(h.run('JSON.stringify(targetPayload())')),{categoryIds:[],classIds:['b']});
 const identity=h.get('courses').children[1].children[0].children[1].children[1];
 assert.equal(identity.children[0].textContent,'老师乙');assert.equal(identity.children[1].textContent,'周三 3–4 节');
});
test('ordinary polling preserves unsaved choices and expanded details',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});
 h.run("chosenClasses.add('b');renderCatalog()");
 const details=h.get('courses').children[1].children[1];details.open=true;details.ontoggle();
 const card=h.get('courses').children[1];await h.tick();
 assert.equal(h.run("chosenClasses.has('b')"),true);assert.equal(h.get('courses').children[1],card);
 h.get('filter').value='老师乙';h.get('filter').oninput();assert.equal(h.get('courses').children[0].children[1].open,true);
});
test('directory partial status and incomplete detail prohibit monitoring',async()=>{
 const h=await harness(),partial=catalog();partial.status='partial';
 await h.render({active:false},{running:false,activity:'idle',catalog:partial,targets:{categoryIds:['general'],classIds:[],resolvedCount:3}});
 assert.equal(h.get('start').disabled,true);assert.equal(h.get('categories').children[0].children[0].disabled,true);assert.match(h.get('catalogStatus').textContent,/尚不完整/);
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
test('confirm clears local choices and does not automatically restart',async()=>{
 const h=await harness();await h.render(alert(),{running:false,activity:'alert',targets:{categoryIds:['general'],classIds:['b'],resolvedCount:3}});
 await h.get('confirmRefresh').onclick();assert.equal(h.run('chosenCategories.size'),0);assert.equal(h.run('chosenClasses.size'),0);assert.equal(h.get('start').disabled,true);assert.equal(h.serverState().activity,'idle');assert.equal(h.requests.some(r=>r.url==='/api/start'),false);
});
test('test confirmation preserves chosen scope and running state',async()=>{
 const h=await harness();await h.render(alert({kind:'test',eventId:null}),{targets:{categoryIds:['general'],classIds:[],resolvedCount:3}});
 await h.get('confirmRefresh').onclick();assert.equal(h.run('chosenCategories.size'),1);assert.equal(h.serverState().running,true);
});
test('catalog synchronization locks targets and settings while showing details progress',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});await h.get('syncCatalog').onclick();
 assert.equal(h.get('cancelCatalog').hidden,false);assert.equal(h.get('interval').disabled,true);assert.equal(h.get('start').disabled,true);assert.equal(h.get('syncCatalog').disabled,true);
 await h.render({active:false},{pending:{scanStatus:{category:'公共选修课',step:'details'},accepted_rows:9,elapsedSeconds:5}});
 assert.match(h.get('sampleState').textContent,/读取教学班详情/);
});
test('expired school session cannot start even with complete catalogue and chosen targets',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle',session:{status:'expired'},targets:{categoryIds:['general'],classIds:[],resolvedCount:3}});
 assert.equal(h.get('start').disabled,true);await h.get('start').onclick();assert.equal(h.requests.some(r=>r.url==='/api/start'),false);assert.match(h.get('sessionStatus').textContent,/失效/);
});
test('browse filter changes visible cards without changing selected scope',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});h.run("chosenClasses.add('b');renderCatalog()");
 h.get('browseCategory').value='major';h.get('browseCategory').onchange();assert.equal(h.get('courses').children.length,1);assert.equal(h.run('resolvedRows().length'),1);assert.equal(h.run("chosenClasses.has('b')"),true);
});
test('class pagination allows selection beyond first page',async()=>{
 const h=await harness(),many=catalog();many.courses=Array.from({length:81},(_,i)=>({...many.courses[0],id:'class-'+i,name:'课程 '+i}));
 await h.render({active:false},{running:false,activity:'idle',catalog:many});assert.equal(h.get('courses').children.length,40);
 h.get('nextPage').onclick();h.get('nextPage').onclick();assert.equal(h.get('courses').children.length,1);assert.match(h.get('pageLabel').textContent,/3 \/ 3/);
 const check=h.get('courses').children[0].children[0].children[0];check.checked=true;check.onchange();assert.equal(h.run("chosenClasses.has('class-80')"),true);
});
test('unknown counts never appear as available in directory cards',async()=>{
 const h=await harness();const card=h.get('courses').children[2],label=card.children[0].children[1].children[0].children[1];assert.equal(label.textContent,'人数待确认');assert.equal(h.run('availability({displayState:"numeric",selection:0,capacity:null})'),false);
});
test('school metadata is rendered as literal text without HTML insertion',async()=>{
 const h=await harness(),unsafe=catalog();unsafe.courses[0].name='<img src=x onerror=alert(1)>';unsafe.courses[0].detailFields={'课程说明':'<script>bad()</script>'};
 await h.render({active:false},{running:false,activity:'idle',catalog:unsafe});const title=h.get('courses').children[0].children[0].children[1].children[0].children[0];assert.equal(title.textContent,unsafe.courses[0].name);assert.equal(title.children.length,0);
});

test('fresh monitor readings are distinct from catalogue snapshots',async()=>{
 const h=await harness();await h.render({active:false},{observations:[{id:'a',displayState:'numeric',selection:33,capacity:35,selectionAt:1000}]});
 const label=h.get('courses').children[0].children[0].children[1].children[0].children[1];assert.equal(label.textContent,'最近：33 / 35');
});
test('checkbox keyboard focus stays on the same choice after selection',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle'});const check=h.get('courses').children[1].children[0].children[0];check.checked=true;check.onchange();
 assert.equal(h.get('courses').children[1].children[0].children[0].focusCalls,1);
});
test('local stop without active alert does not send an ack that stops monitoring',async()=>{
 const h=await harness();await h.enable();await h.get('stopSound').onclick();assert.equal(h.requests.some(r=>r.url==='/api/ack'),false);assert.equal(h.serverState().running,true);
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
test('storage failures remain visible outside individual catalogue errors',async()=>{
 const h=await harness();await h.render({active:false},{storageError:'本机日志无法写入'});assert.equal(h.get('storageError').hidden,false);assert.match(h.get('storageError').textContent,/日志/);
});
test('cancel catalogue leaves browsable partial data but requires a fresh read before start',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'catalog'});await h.get('cancelCatalog').onclick();assert.equal(h.get('cancelCatalog').hidden,true);assert.equal(h.get('syncCatalog').disabled,false);assert.equal(h.get('start').disabled,true);assert.match(h.get('catalogStatus').textContent,/尚不完整/);assert.equal(h.get('courses').children.length,3);
});
test('expired session explains the dedicated-tab recovery step',async()=>{
 const h=await harness();await h.render({active:false},{running:false,activity:'idle',session:{status:'expired',message:'学校登录已失效'}});assert.match(h.get('statusDetail').textContent,/查看专用选课页/);assert.match(h.get('statusDetail').textContent,/登录后恢复监测页/);assert.match(h.get('sessionMessage').textContent,/重新读取目录/);
});
(async()=>{
  let failures=0;
  for(const {name,fn} of tests){try{await fn();console.log('PASS',name);}catch(error){failures++;console.log('FAIL',name,'--',error.message);}}
  console.log(JSON.stringify({tests:tests.length,passed:tests.length-failures,failed:failures,realAudioPlayed:false}));
  process.exitCode=failures?1:0;
})();
