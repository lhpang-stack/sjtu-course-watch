"use strict";
const $ = id => document.getElementById(id);
let state=null, failures=0, lastConnection=null, quitting=false;
let volumeEditing=false;
let confirmPendingEvent=null,dialogEvent=null,stateGeneration=0,refreshRequest=0;
let activeRefresh=null;
const browserAlarm=new Audio('/assets/alarm.wav');browserAlarm.loop=true;browserAlarm.preload='none';
let audioReady=false,audioStarting=false,audioFailure='',localSilencedAlarm=null,localSnoozeUntil=0,localSnoozeAlarm=null;
function pauseBrowserSound(){browserAlarm.pause();}
async function playBrowserSound(){
 if(audioStarting||!browserAlarm.paused)return;
 audioStarting=true;browserAlarm.volume=Number($('volume').value)/100;
 try{await browserAlarm.play();audioReady=true;audioFailure='';}catch(e){audioReady=false;audioFailure='浏览器暂不能播放声音，请点击试听启用。';}finally{audioStarting=false;}
}
function syncBrowserSound(alarm,offline=false){
 if(!volumeEditing)browserAlarm.volume=Number(state?.alarmSettings?.volumePercent??85)/100;
 const snoozed=alarm.snoozedUntil>Date.now()/1000||(localSnoozeAlarm===alarm.at&&localSnoozeUntil>Date.now());
 const wanted=alarm.active&&!snoozed&&localSilencedAlarm!==alarm.at&&(offline?Number($('volume').value)>0:alarm.sounding!==false);
 if(wanted&&(alarm.soundError||offline)&&audioReady)playBrowserSound();else if(!wanted||(!alarm.soundError&&!offline))pauseBrowserSound();
 $('audioStatus').textContent=audioFailure||(!browserAlarm.paused?'浏览器备用铃声正在响铃':audioReady?'浏览器备用铃声已启用；请保持此观察台打开。':'点击试听，启用浏览器备用铃声。');
}
function stopAlarm(){if(state?.alarm?.active&&state.alarm.kind==='global_refresh')return confirmRefresh();localSilencedAlarm=state?.alarm?.at??null;pauseBrowserSound();return act('ack');}
function testAlarm(){if(state?.alarm?.active&&state.alarm.kind!=='test'){playBrowserSound();return;}localSilencedAlarm=null;localSnoozeUntil=0;playBrowserSound();return act('test-alarm');}
function snoozeAlarm(){localSnoozeAlarm=state?.alarm?.at??null;localSnoozeUntil=Date.now()+60000;pauseBrowserSound();return act('snooze',{seconds:60});}
function ringNow(){localSilencedAlarm=null;localSnoozeUntil=0;return act('ring-now');}
function armFutureSoundQuietly(at){
 if(audioReady||audioStarting)return;
 audioStarting=true;browserAlarm.volume=0;
 browserAlarm.play().then(()=>{audioReady=true;audioFailure='';},()=>{audioReady=false;audioFailure='请点击试听启用后续铃声。';}).finally(()=>{
  pauseBrowserSound();browserAlarm.volume=Number($('volume').value)/100;audioStarting=false;
  if(!quitting&&state?.alarm?.active&&state.alarm.at!==at)syncBrowserSound(state.alarm);
 });
}
function alarmKey(alarm){return alarm?.eventId||String(alarm?.at??'');}
function renderRefreshDialog(alarm){
 const dialog=$('refreshDialog');
 const show=alarm.active&&(alarm.kind==='global_refresh'||alarm.kind==='test');
 if(!show){if(dialog.open)dialog.close();dialogEvent=null;return;}
 const key=alarmKey(alarm),isTest=alarm.kind==='test';
 if(dialogEvent!==key){$('confirmStatus').textContent='';dialogEvent=key;}
 $('refreshDialogKind').textContent=isTest?'弹窗与铃声测试':'全局刷新提醒';
 $('refreshDialogTitle').textContent=isTest?'这是一次测试提醒':'检测到全局刷新';
 $('refreshDialogMessage').textContent=isTest?'检查提示是否醒目、铃声是否清晰。确认后停止本次测试。':alarm.message||'已检测到选课页人数下降或从已满变为未满。';
 $('confirmExplanation').textContent=isTest?'这是试听，不会重置课程基线，也不会改变监测状态。':'确认后立即停止响铃，并以接下来的新读数建立下一轮基线。监测会自动继续。';
 $('confirmRefresh').textContent=confirmPendingEvent===key?'正在确认…':isTest?'确认收到，停止测试':'确认收到，继续监测';
 $('confirmRefresh').disabled=confirmPendingEvent===key;
 $('refreshEvidence').replaceChildren();
 const event=(state.events||[]).find(e=>e.id===alarm.eventId)||{};
 for(const row of (event.indicators||[]).slice(0,5)){const change=row.trigger==='full_to_numeric'||row.trigger==='both'?'已满 → '+row.selection+' 人':row.previousSelection+' → '+row.selection+' 人';text($('refreshEvidence'),'li',(row.name||row.code||row.className)+'：'+change);}
 dialog.classList.toggle('test',isTest);
 if(!dialog.open){dialog.showModal();$('confirmRefresh').focus();}
}
async function confirmRefresh(){
 const alarm=state?.alarm||{},key=alarmKey(alarm);
 if(!alarm.active||confirmPendingEvent===key)return;
 localSilencedAlarm=alarm.at;pauseBrowserSound();armFutureSoundQuietly(alarm.at);confirmPendingEvent=key;
 $('confirmRefresh').disabled=true;$('confirmStatus').textContent='响铃已停止，正在确认…';
 const globalRefresh=alarm.kind==='global_refresh';
 const result=await act(globalRefresh?'ack-refresh':'ack',globalRefresh?{eventId:alarm.eventId}:{});
 if(confirmPendingEvent===key)confirmPendingEvent=null;
 if(quitting)return;
 if(!result&&alarmKey(state?.alarm)===key&&state?.alarm?.active){$('confirmStatus').textContent='本页已停声，但确认尚未成功。请再次点击确认。';$('confirmRefresh').disabled=false;$('confirmRefresh').textContent='重试确认';}
 else if(state)renderRefreshDialog(state.alarm||{});
}
const time=v=>v?new Date(v*1000).toLocaleTimeString('zh-CN',{hour12:false}):'—';
const value=v=>Number.isFinite(v)?String(v):'—';
const labels={baseline:'已建立基线',rebase_pending:'等待新基线',watching:'监测中',monitoring:'监测中',opened:'已满转为未满',available:'已满转为未满',stable:'人数未变',increased:'人数增加',decreased:'人数减少',drop:'人数减少',stale:'样本已过期',invalid:'数据不可用',cooldown:'已合并到刷新提醒',confirmed:'刷新已提醒',fresh:'有效样本'};
function text(parent,tag,content,cls){const el=document.createElement(tag);el.textContent=content;if(cls)el.className=cls;parent.appendChild(el);return el;}
function renderCourses(){
 const rows=state?.detector?.indicators||[], query=$('filter').value.trim().toLowerCase();
 const filtered=rows.filter(row=>{const o=row.observation||row.latest||row;return [o.name,o.code,o.className,o.category].join(' ').toLowerCase().includes(query);});
 filtered.sort((a,b)=>{const x=a.observation||a,y=b.observation||b;return Number((b.change??y.change)<0)-Number((a.change??x.change)<0)||(y.selectionAt||0)-(x.selectionAt||0);});
 $('courses').replaceChildren();
 for(const row of filtered.slice(0,100)){const o=row.observation||row.latest||row,tr=document.createElement('tr'),name=text(tr,'td','');text(name,'div',o.name||o.code||o.id,'courseName');text(name,'div',o.className||o.code||o.id,'courseCode');text(tr,'td',(row.previousDisplayState??o.previousDisplayState)==='full'?'已满':value(row.previousSelection??o.previousSelection));text(tr,'td',o.displayState==='full'?'已满':value(o.selection));const delta=row.change??o.change;text(tr,'td',Number.isFinite(delta)?(delta>0?'+':'')+delta:'—',delta<0?'decrease':'');text(tr,'td',o.category||'—','cellstate');const label=row.state||row.status;text(tr,'td',labels[label]||label||'有效样本','cellstate');text(tr,'td',time(o.selectionAt||row.at),'cellstate');$('courses').appendChild(tr);}
 if(!filtered.length){const tr=document.createElement('tr');const td=text(tr,'td',query?'没有匹配的教学班':'等候第一个有效样本','cellstate');td.colSpan=7;$('courses').appendChild(tr);}
 $('shown').textContent=filtered.length>100?'共 '+filtered.length+' 个匹配，仅展示前 100 个；全部样本均参与判断':'显示 '+filtered.length+' 个教学班';
}
const scanSteps={category:'切换课程类别',reset:'准备查询条件',query:'查询人数',more:'加载更多课程',publish:'接收人数',finish:'本轮收尾'};
function renderScanStatus(s,ready){
 const error=s.lastError, message=typeof error==='string'?error:error?.message||'查询遇到异常';
 const recovery=s.recovery||{};
 const resumed=error&&recovery.errorAt===error.at&&recovery.readingResumedAt>=error.at;
 let status='已暂停',detail='点击开始监测，将重新建立人数基线。';
 if(!ready){status=s.running?'连接中断':'已暂停';detail=s.connected?'请在 Chrome 扩展管理页重新加载选课观察扩展。':'等待浏览器扩展连接。';}
 else if(s.authPaused){status='等待重新登录';detail=message;}
 else if(s.running){
  if(error){status=resumed?'已恢复读取':s.pending?'正在重试':'等待重试';detail=resumed?'已重新收到有效人数，正在等待本轮收尾。上次异常：'+message:message;}
  else{status='监测中';detail=recovery.completedAt&&Date.now()/1000-recovery.completedAt<60?'已恢复正常扫描，继续监测人数变化。':'逐批获取并检查新的人数。';}
 }else if(error){detail='监测已暂停。上次异常：'+message;}
 $('status').textContent=status;$('statusDetail').textContent=detail;
 const pending=s.pending,step=pending?.scanStatus;
 if(pending){
  const parts=[step?.category,scanSteps[step?.step],Number.isFinite(pending.elapsedSeconds)?'已用 '+Math.floor(pending.elapsedSeconds)+' 秒':'', '已收到 '+(pending.accepted_rows||0)+' 条人数读数'];
  $('sampleState').textContent=parts.filter(Boolean).join(' · ');
 }else $('sampleState').textContent=s.running&&s.retryInSeconds>0?'距下轮查询约 '+Math.ceil(s.retryInSeconds)+' 秒':'';
 const cycle=s.lastCycle;
 const outcomes={complete:'正常完成',partial:'分批完成，剩余页面下轮继续',failed:'异常结束',cancelled:'已取消'};
 $('cycleDetail').textContent=cycle?'最近一轮 '+time(cycle.at)+' · '+(outcomes[cycle.outcome]||'已结束')+' · 收到 '+(cycle.acceptedRows||0)+' 条读数 · 耗时 '+Math.round(cycle.durationSeconds||0)+' 秒':'';
}
function render(s){stateGeneration++;state=s;failures=0;document.body.classList.remove('offline');const ready=s.connected&&s.compatible;$('bridge').textContent=ready?'浏览器已连接':s.connected?'请重新加载扩展':'浏览器未连接';$('bridge').className='pill '+(ready?'good':'bad');if(lastConnection!==ready){$('setup').open=!ready;lastConnection=ready;}
 renderScanStatus(s,ready);
 $('last').textContent=time(s.lastSuccess);$('armed').textContent=value(s.detector?.coverage?.valid??0);$('coverageDetail').textContent='累计记录 '+(s.detector?.coverage?.total??0)+' 个教学班';const baseline=s.baselineReset||s.detector?.baselineReset;$('baselineDetail').textContent=baseline?.at?(baseline.pending?'下一轮基线：'+(baseline.ready??0)+' / '+baseline.total+' 个已更新':'新基线已就绪，等待下一次变化'):'';$('cadence').textContent='每轮完成后等待 '+(s.config?.intervalSeconds??15)+' 秒';$('start').disabled=!ready||s.running;$('stop').disabled=!s.running;
 $('token').value=s.token||'';$('selectionLink').href=s.config?.selectionUrl||'https://i.sjtu.edu.cn/';if(document.activeElement!==$('interval'))$('interval').value=s.config?.intervalSeconds??15;if(document.activeElement!==$('categoriesAll'))$('categoriesAll').checked=s.config?.categoriesAll!==false;renderCourses();
 const warnings=s.detector?.warnings||[];$('warnings').textContent=warnings.length?warnings.map(w=>typeof w==='string'?w:w.message||w.kind||'采样提示').join('；'):'已有有效基线；任一教学班人数下降或已满转为未满，即可触发提醒。';
 const scope=s.scope||{};$('scope').textContent='最近扫描：'+((scope.categories||[]).join('、')||'尚无')+' · 本轮读取 '+(scope.rowsSeen||0)+' 个教学班'+(scope.partial?' · 继续分批扫描':'');
 for(const id of ['interval','categoriesAll'])$(id).disabled=s.running;$('settings').querySelector('button').disabled=s.running;
 const alarm=s.alarm||{};const snoozed=alarm.active&&alarm.snoozedUntil>Date.now()/1000;
 if(!volumeEditing){$('volume').value=s.alarmSettings?.volumePercent??85;$('volumeLabel').textContent=$('volume').value+'%';}
 $('stopSound').disabled=false;$('test').disabled=alarm.active&&alarm.kind!=='test';$('testSound').disabled=false;$('snooze').hidden=snoozed;$('ringNow').hidden=!snoozed;
 $('snoozeStatus').textContent=snoozed?Math.ceil(alarm.snoozedUntil-Date.now()/1000)+' 秒后重新响铃':alarm.nativeSounding?'本机铃声播放中':alarm.sounding?'提醒保持开启':'';
 $('soundError').hidden=!alarm.soundError;$('soundError').textContent=alarm.soundError?(alarm.soundError+(audioReady?' 已启用浏览器备用声音，请保持观察台打开。':' 请点击“试听并启用备用铃声”。')):'';syncBrowserSound(alarm);
 $('ack').textContent=alarm.kind==='global_refresh'?'确认收到，继续监测':'停止响铃';renderRefreshDialog(alarm);$('alarm').classList.toggle('snoozed',snoozed);$('alarm').hidden=!alarm.active;$('alarm').classList.toggle('test',alarm.kind==='test');$('alarmKind').textContent=alarm.kind==='test'?'测试提醒':alarm.kind==='global_refresh'?'检测到选课页人数或满额状态变化':'请检查监测状态';$('alarmTitle').textContent=alarm.title||'监测提醒';$('alarmMessage').textContent=alarm.message||'';document.title=alarm.active?'【提醒】'+(alarm.title||'选课监测'):'选课刷新观察台';
 $('events').replaceChildren();for(const e of [...(s.events||[])].reverse().slice(0,30)){const li=text($('events'),'li','');text(li,'time',time(e.at||e.timestamp));text(li,'div',e.title||e.message||e.type||e.kind||'监测事件');if(e.title&&e.message)text(li,'div',e.message);if(e.occurrences>1)text(li,'div','累计 '+e.occurrences+' 次 · 最近 '+time(e.lastAt||e.at),'confirmedNote');if(e.recoveredAt)text(li,'div','已恢复 · '+time(e.recoveredAt),'confirmedNote');if(e.acknowledgedAt)text(li,'div','已确认 · '+time(e.acknowledgedAt),'confirmedNote');}if(!s.events?.length)text($('events'),'li','还没有记录');
}
async function refresh(force=false){
 if(quitting)return;
 if(activeRefresh&&!force)return;
 if(activeRefresh)activeRefresh.controller.abort();
 const request=++refreshRequest,generation=stateGeneration,controller=new AbortController();
 const pending={controller,request};activeRefresh=pending;
 const timeout=setTimeout(()=>controller.abort(),8000);
 try{
  const r=await fetch('/api/state',{cache:'no-store',signal:controller.signal});
  if(!r.ok)throw Error('本地程序响应异常');
  const snapshot=await r.json();
  if(quitting||request!==refreshRequest||generation!==stateGeneration)return;
  render(snapshot);
 }catch(e){
  if(quitting||request!==refreshRequest||generation!==stateGeneration)return;
  failures++;if(state?.alarm)syncBrowserSound(state.alarm,true);
  document.body.classList.add('offline');$('bridge').textContent='本地程序未连接';$('bridge').className='pill bad';
  $('status').textContent='监测状态待确认';$('statusDetail').textContent='暂时无法读取本机状态，正在自动重试。';$('start').disabled=true;
  if(failures===3){$('alarm').hidden=false;$('alarmTitle').textContent='本地程序连接中断';$('alarmMessage').textContent='当前无法确认监测仍在运行，请检查本机程序是否已关闭。';$('alarmKind').textContent='连接故障';}
 }finally{clearTimeout(timeout);if(activeRefresh===pending)activeRefresh=null;}
}
async function act(path,data={}){
 if(quitting||!state?.token)return;
 const generation=stateGeneration,controller=new AbortController();
 const timeout=setTimeout(()=>controller.abort(),8000);
 try{
  $('actionStatus').textContent='处理中…';
  const r=await fetch('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-Watch-Token':state.token},body:JSON.stringify(data),signal:controller.signal});
  const result=await r.json();
  if(quitting)return null;
  if(!r.ok||result.error)throw Error(result.error||result.message||'操作失败');
  clearTimeout(timeout);
  $('actionStatus').textContent=path==='test-alarm'?'已触发测试提醒':path==='ack-refresh'?'已确认收到，正在准备下一轮基线；监测继续':path==='ack'?'已停止响铃':path==='snooze'?'已稍后提醒':path==='alarm-settings'?'提示音音量已保存':'已完成';
  if(result.alarm&&result.detector&&result.config&&generation===stateGeneration){
   ++refreshRequest;activeRefresh?.controller.abort();render(result);
  }else{
   // A confirmed acknowledgement may close only the same alarm, even if a
   // newer progress snapshot arrived while the acknowledgement was in flight.
   if((path==='ack-refresh'||path==='ack')&&result.alarm?.active===false&&state.alarm?.active&&result.alarm.at===state.alarm.at&&alarmKey(result.alarm)===alarmKey(state.alarm))render({...state,alarm:result.alarm});
   await refresh(true);
  }
  return result;
 }catch(e){if(quitting)return null;$('actionStatus').textContent=controller.signal.aborted?'本机操作响应超时，请检查当前状态后重试。':e.message;return null;}
 finally{clearTimeout(timeout);}
}
$('confirmRefresh').onclick=confirmRefresh;$('refreshDialog').addEventListener('cancel',event=>{event.preventDefault();$('confirmStatus').textContent='请点击确认收到，以停止响铃并准备下一轮。';});
$('start').onclick=()=>act('start');$('stop').onclick=()=>act('stop');$('test').onclick=testAlarm;$('ack').onclick=stopAlarm;$('stopSound').onclick=stopAlarm;$('testSound').onclick=testAlarm;$('snooze').onclick=snoozeAlarm;$('ringNow').onclick=ringNow;
$('volume').oninput=()=>{volumeEditing=true;$('volumeLabel').textContent=$('volume').value+'%';browserAlarm.volume=Number($('volume').value)/100;};$('volume').onchange=async()=>{await act('alarm-settings',{volumePercent:Number($('volume').value)});volumeEditing=false;};$('filter').oninput=renderCourses;$('settings').onsubmit=e=>{e.preventDefault();act('config',{intervalSeconds:Number($('interval').value),categoriesAll:$('categoriesAll').checked});};
async function copy(v){try{await navigator.clipboard.writeText(v);$('actionStatus').textContent='已复制';}catch{$('actionStatus').textContent='请手动选中并复制';}}
$('copyToken').onclick=()=>copy($('token').value);$('copyPath').onclick=()=>copy(state?.extensionPath||'extension');
$('quit').onclick=async()=>{if(!state?.token)return;try{const r=await fetch('/api/quit',{method:'POST',headers:{'Content-Type':'application/json','X-Watch-Token':state.token},body:'{}'});if(!r.ok)throw Error('退出失败');quitting=true;++stateGeneration;++refreshRequest;activeRefresh?.controller.abort();if($('refreshDialog').open)$('refreshDialog').close();document.body.classList.add('offline');pauseBrowserSound();$('alarm').hidden=true;$('status').textContent='程序已关闭';$('bridge').textContent='已退出';$('statusDetail').textContent='需要时重新运行“启动观察台.command”。';for(const id of ['start','stop','test','quit'])$(id).disabled=true;}catch(e){$('actionStatus').textContent=e.message;}};
refresh();setInterval(()=>refresh(),2000);
