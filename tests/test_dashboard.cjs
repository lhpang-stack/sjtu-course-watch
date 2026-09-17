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
function baseState() {
  return {token:'test-token',connected:true,compatible:true,running:true,
    detector:{indicators:[],coverage:{valid:0,total:0},warnings:[]},
    config:{intervalSeconds:15,categoriesAll:true},alarmSettings:{volumePercent:85},events:[],
    alarm:{active:false,kind:null,at:null,snoozedUntil:null,sounding:false,nativeSounding:false,soundError:null}};
}
function alert(overrides={}) {
  return {active:true,kind:'global_refresh',at:900,eventId:'wave-1',title:'全局刷新已发生',
    message:'A 35 → 34',snoozedUntil:null,sounding:true,nativeSounding:false,soundError:'afplay failed',...overrides};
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
        if(url==='/api/ack-refresh'&&server.alarm.kind==='global_refresh'&&body.eventId===server.alarm.eventId){
          server.alarm={...server.alarm,active:false,sounding:false,nativeSounding:false};
          server.baselineReset={at:currentTime/1000,pending:true,total:2,ready:0};
        }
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
test('a new global event overrides locally acknowledged older event',async()=>{
  const h=await harness();await h.enable();await h.render(alert());h.failPost();await h.get('ack').onclick();
  await h.render(alert({at:1001,eventId:'wave-2'}));assert.equal(h.audio.paused,false);
});
test('local snooze holds 60 seconds after failed POST, then resumes on next state',async()=>{
  const h=await harness();await h.enable();await h.render(alert());h.failPost();await h.get('snooze').onclick();
  assert.equal(h.audio.paused,true);h.setTime(1_059_999);await h.render(alert());assert.equal(h.audio.paused,true);
  h.setTime(1_060_000);await h.render(alert());assert.equal(h.audio.paused,false);
});
test('new global event overrides local snooze for older event',async()=>{
  const h=await harness();await h.enable();await h.render(alert());h.failPost();await h.get('snooze').onclick();
  h.setTime(1_001_000);await h.render(alert({at:1001,eventId:'wave-2'}));assert.equal(h.audio.paused,false);
});
test('server snooze expiry restores fallback',async()=>{
  const h=await harness();await h.enable();await h.render(alert({snoozedUntil:1060,sounding:false}));
  assert.equal(h.audio.paused,true);h.setTime(1_060_000);await h.render(alert());assert.equal(h.audio.paused,false);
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
test('local snooze recovers after 60 seconds even while state HTTP remains down',async()=>{
  const h=await harness();await h.enable();await h.render(alert());h.failPost();await h.get('snooze').onclick();h.failGet();
  h.setTime(1_060_000);await h.tick();assert.equal(h.audio.paused,false);
});
test('failed test request leaves an enabled local stop control while browser audio plays',async()=>{
  const h=await harness();h.failPost();h.failGet();await h.get('testSound').onclick();await h.flush();
  assert.equal(h.audio.paused,false);
  assert.equal(h.get('stopSound').disabled,false,'browser test is looping but stop button remains disabled');
  const stop=h.get('stopSound').onclick();assert.equal(h.audio.paused,true);await stop;
});

test('global refresh opens a modal with focused confirmation and evidence',async()=>{
  const h=await harness();
  await h.render(alert(),{events:[{id:'wave-1',indicators:[{code:'BUSS1132',name:'商业模式创新',previousSelection:35,selection:34,trigger:'count_drop'}]}]});
  assert.equal(h.get('refreshDialog').open,true);
  assert.equal(h.get('refreshDialog').showModalCalls,1);
  assert.equal(h.get('confirmRefresh').focusCalls,1);
  assert.match(h.get('refreshDialogTitle').textContent,/全局刷新/);
  assert.equal(h.get('refreshEvidence').children.length,1);
  assert.match(h.get('refreshEvidence').children[0].textContent,/35 → 34/);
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
test('global confirmation immediately pauses and sends only the target event id',async()=>{
  const h=await harness();await h.enable();await h.render(alert());
  const hold=h.holdNextPost();const pending=h.get('confirmRefresh').onclick();
  assert.equal(h.audio.paused,true);
  assert.equal(h.get('confirmRefresh').disabled,true);
  const posts=h.requests.filter(request=>request.method==='POST');
  assert.equal(posts.length,1);assert.equal(posts[0].url,'/api/ack-refresh');
  assert.deepEqual(JSON.parse(posts[0].body),{eventId:'wave-1'});
  hold.release();await pending;
  assert.equal(h.get('refreshDialog').open,false);
  assert.equal(h.serverState().baselineReset.pending,true);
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
  assert.equal(h.requests.filter(request=>request.url==='/api/ack-refresh').length,2);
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
test('test confirmation calls ordinary ack and never resets baselines',async()=>{
  const h=await harness();await h.enable();await h.render(alert({kind:'test',eventId:null,at:901}));
  await h.get('confirmRefresh').onclick();
  const posts=h.requests.filter(request=>request.method==='POST');
  assert.equal(posts.length,1);assert.equal(posts[0].url,'/api/ack');
  assert.deepEqual(JSON.parse(posts[0].body),{});
  assert.equal(h.serverState().baselineReset,undefined);
  assert.equal(h.get('refreshDialog').open,false);
});
test('Escape cannot silently dismiss an unconfirmed refresh modal',async()=>{
  const h=await harness();await h.render(alert());
  const event={type:'cancel',defaultPrevented:false,preventDefault(){this.defaultPrevented=true;}};
  h.get('refreshDialog').dispatchEvent(event);
  assert.equal(event.defaultPrevented,true);
  assert.equal(h.get('refreshDialog').open,true);
  assert.match(h.get('confirmStatus').textContent,/确认/);
});
test('baseline preparation progress and readiness are visible',async()=>{
  const h=await harness();const inactive={active:false};
  await h.render(inactive,{baselineReset:{at:1000,pending:true,total:2019,ready:650}});
  assert.match(h.get('baselineDetail').textContent,/650 \/ 2019/);
  await h.render(inactive,{baselineReset:{at:1000,pending:false,total:2019,ready:2019}});
  assert.match(h.get('baselineDetail').textContent,/已就绪/);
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
test('next global event rings after a successful initially-unready confirmation',async()=>{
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
  assert.equal(h.get('status').textContent,'监测中');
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
 const h=await harness();await h.render({active:false},{running:false,lastError:{kind:'network',at:990,message:'查询超时'},recovery:{errorAt:990,readingResumedAt:999}});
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
 assert.equal(h.run('state.baselineReset.pending'),true);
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

(async()=>{
  let failures=0;
  for(const {name,fn} of tests){try{await fn();console.log('PASS',name);}catch(error){failures++;console.log('FAIL',name,'--',error.message);}}
  console.log(JSON.stringify({tests:tests.length,passed:tests.length-failures,failed:failures,realAudioPlayed:false}));
  process.exitCode=failures?1:0;
})();
