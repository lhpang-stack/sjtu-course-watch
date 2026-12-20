"use strict";
const $ = id => document.getElementById(id);
let state=null,failures=0,lastConnection=null,quitting=false,volumeEditing=false;
let confirmPendingEvent=null,dialogEvent=null,stateGeneration=0,refreshRequest=0,activeRefresh=null;
let startPending=false,catalogPending=false,catalogPage=0,lastTargetsKey=null,lastContextKey=null;
let activePage='monitor',monitorRenderKey=null,queueOrder=[],lastStoredQueue=null;
let categoryRenderKey=null;
const chosenCategories=new Set(),chosenClasses=new Set(),choiceControls=new Map();
let pageSize=80,visibleRows=[];
const mutedCategories=new Set();
const customSelectWidgets=[];
let activeSelectWidget=null;
function syncCustomSelects(){for(const w of customSelectWidgets)w.sync();}
const preference=(key,fallback)=>{try{return localStorage.getItem(key)||fallback;}catch{return fallback;}};
function remember(key,value){try{localStorage.setItem(key,String(value));}catch{}}

function waitClock(seconds){
 const total=Math.ceil(seconds),pad=n=>String(n).padStart(2,'0');
 return [Math.floor(total/3600),Math.floor(total/60)%60,total%60].map(pad).join(':');
}
const schoolWait=s=>localized('学校要求稍后再试')+'  '+waitClock(s.schoolWaitSeconds);
const localized=value=>globalThis.SJTUI18n?.translate(value)??value;
const translatedSearch=(value,kind)=>globalThis.SJTUI18n?.lookup?.(value,kind)??localized(value);
const LOGIN_RECOVERY='点击“连接学校”打开工作页，完成登录后点击“检查连接”。同一账号与选课阶段无需重新读取课程仓库。';
const browserAlarm=new Audio('/assets/alarm.wav');browserAlarm.loop=true;browserAlarm.preload='none';
let audioReady=false,audioStarting=false,audioFailure='',localSilencedAlarm=null;
const time=v=>v?new Date(v*1000).toLocaleTimeString('zh-CN',{hour12:false}):'—';
const readingTime=v=>v?new Date(v*1000).toLocaleString(globalThis.SJTUI18n?.locale()||'zh-CN',{hour12:false}):'—';
const display=v=>Array.isArray(v)?v.join('、'):v===null||v===undefined?'':String(v);
function text(parent,tag,content,cls){const el=document.createElement(tag);el.textContent=content;if(cls)el.className=cls;if(['courseName','teacherTime'].includes(cls))el.setAttribute('data-school-text','');parent.appendChild(el);return el;}
function effectiveAlarmVolume(settings){return settings?.muted?0:Number(settings?.volumePercent??80)/100;}
function pauseBrowserSound(){browserAlarm.pause();}
async function playBrowserSound(){
 if(audioStarting||!browserAlarm.paused)return;
 audioStarting=true;browserAlarm.volume=state?.alarmSettings?.muted?0:Number($('volume').value)/100;
 try{await browserAlarm.play();audioReady=true;audioFailure='';}catch{audioReady=false;audioFailure='浏览器暂不能播放声音，请点击测试启用。';}finally{audioStarting=false;}
}
function syncBrowserSound(alarm,offline=false){
 if(!volumeEditing)browserAlarm.volume=effectiveAlarmVolume(state?.alarmSettings);
 const wanted=alarm.active&&localSilencedAlarm!==alarmKey(alarm)&&(offline?(!state?.alarmSettings?.muted&&Number($('volume').value)>0):alarm.sounding!==false);
 if(wanted&&(alarm.soundError||offline)&&audioReady)playBrowserSound();else if(!wanted||(!alarm.soundError&&!offline))pauseBrowserSound();
 $('audioStatus').textContent=audioFailure||(!browserAlarm.paused?'浏览器备用铃声正在响铃':audioReady?'浏览器备用铃声已启用，请保持此观察台打开。':'点击测试，同时启用浏览器备用铃声。');
}
function isCourseAlarm(alarm){return alarm?.kind==='availability'||alarm?.kind==='course_available';}
function stopAlarm(){if(state?.alarm?.active)return confirmRefresh();localSilencedAlarm=state?.alarm?alarmKey(state.alarm):null;pauseBrowserSound();$('audioStatus').textContent='本页试听已停止。';return Promise.resolve(null);}
function testAlarm(){if(state?.alarm?.active&&state.alarm.kind!=='test'){playBrowserSound();return;}localSilencedAlarm=null;playBrowserSound();return act('test-alarm').then(result=>{if(!result&&!state?.alarm?.active)pauseBrowserSound();return result;});}
function armFutureSoundQuietly(key){
 if(audioReady||audioStarting)return;
 audioStarting=true;browserAlarm.volume=0;
 browserAlarm.play().then(()=>{audioReady=true;audioFailure='';},()=>{audioReady=false;audioFailure='请点击测试启用后续铃声。';}).finally(()=>{
  pauseBrowserSound();browserAlarm.volume=Number($('volume').value)/100;audioStarting=false;
  if(!quitting&&state?.alarm?.active&&alarmKey(state.alarm)!==key)syncBrowserSound(state.alarm);
 });
}
function alarmKey(alarm){
 // Course and failure events survive clock changes. Only older alerts without
 // an identifier need to fall back to their kind and timestamp.
 return alarm?.eventId||(alarm?.failureId?'failure:'+alarm.failureId:(alarm?.kind||'unknown')+':'+(alarm?.at??''));
}
function availability(row){return row.displayState==='numeric'&&Number.isFinite(row.selection)&&Number.isFinite(row.capacity)&&row.selection>=0&&row.capacity>row.selection;}
function mergedReading(original,live){
 if(!live)return original;
 return {...original,...live,
  selection:Number.isFinite(live.selection)?live.selection:original.selection,
  capacity:Number.isFinite(live.capacity)?live.capacity:original.capacity};
}
function isOpenSeat(row){
 return availability(row)||(row.displayState==='unknown'&&Number.isFinite(row.selection)&&Number.isFinite(row.capacity)&&row.capacity>0&&row.selection>=0&&row.selection<row.capacity);
}
function isFullSeat(row){
 return row.displayState==='full'||(Number.isFinite(row.selection)&&Number.isFinite(row.capacity)&&row.capacity>0&&row.selection>=row.capacity);
}
function remainingSeats(row){
 if(isOpenSeat(row))return row.capacity-row.selection;
 if(isFullSeat(row))return 0;
 return -1;
}
function seatBadgeInfo(row){
 if(availability(row)){
  const left=row.capacity-row.selection;
  return {text:row.selection+' / '+row.capacity,kind:'available',hint:'余 '+left+' 名额'};
 }
 if(isFullSeat(row)){
  const detail=Number.isFinite(row.selection)&&Number.isFinite(row.capacity)&&row.capacity>0?row.selection+' / '+row.capacity+' 已满':'已满';
  return {text:detail,kind:'full',hint:'当前已满'};
 }
 if(isOpenSeat(row)){
  const left=row.capacity-row.selection;
  return {text:row.selection+' / '+row.capacity,kind:'open',hint:'未超容（距上限差 '+left+' 人）'};
 }
 return {text:'',kind:'',hint:''};
}
function seatEvidence(parent,row,at){
   const item=text(parent,'li','','seatEvidence');
   text(item,'strong',[row.code,row.name].filter(Boolean).join('  ')).setAttribute('data-school-text','');
   text(item,'b',row.selection+' / '+row.capacity,'seatNumbers').setAttribute('data-no-translate','');
   if(row.className)text(item,'span',row.className,'seatClass').setAttribute('data-no-translate','');
   const teacher=text(item,'span',teacherNames(row.teachers)||'老师待确认');
   teacher.setAttribute('data-school-text','');teacher.setAttribute('data-translation-kind','name');
   const schedule=text(item,'span',timetableText(row.schedule)||'时间待确认');
   schedule.setAttribute('data-school-text','');schedule.setAttribute('data-translation-kind','schedule');
   if(row.location)text(item,'span',venueText(row.location)).setAttribute('data-school-text','');
   if(row.code){
    const copy=text(item,'button','复制代码','small copyCodeBtn');copy.type='button';
    copy.onclick=()=>{navigator.clipboard?.writeText?.(row.code);feedback('已复制 '+row.code);};
   }
   text(item,'time',readingTime(row.selectionAt||at)).setAttribute('data-no-translate','');
}

let eventListKey=null;
function eventCategory(e){
 if(['availability','availability_acknowledged','course_available'].includes(e?.kind))return 'availability';
 if(['failure','disconnected','auth','timeout'].includes(e?.kind))return 'failure';
 return 'system';
}
function buildDiagnosticExport(s){
 return {
  exportedAt:new Date(Date.now()).toISOString(),
  version:s?.version||'',
  desktop:!!s?.desktop,
  session:s?.session?{status:s.session.status,checkedAt:s.session.checkedAt||null}:null,
  config:s?.config||null,
  alarmSettings:s?.alarmSettings||null,
  events:s?.events||[],
 };
}
function exportEvents(){
 if(!state||!(state.events||[]).length)return;
 const payload=JSON.stringify(buildDiagnosticExport(state),null,2);
 try{
  if(typeof Blob!=='undefined'&&typeof URL!=='undefined'&&typeof URL.createObjectURL==='function'){
   const url=URL.createObjectURL(new Blob([payload],{type:'application/json;charset=utf-8'}));
   const link=document.createElement('a');
   link.href=url;link.download='sjtu-course-watch-events.json';
   link.click?.();
   setTimeout(()=>URL.revokeObjectURL?.(url),1000);
   feedback('已导出运行记录');
   return;
  }
 }catch{}
 navigator.clipboard?.writeText?.(payload).then(()=>feedback('已复制运行记录到剪贴板'),()=>feedback('导出失败，请重试',true));
}
function renderEvents(s,force=false){
 const all=s.events||[],filter=$('eventFilter').value||'';
 $('exportEvents').disabled=!all.length;
 const meta=$('logSummaryMeta');
 if(meta){
  if(all.length){
   const latest=all[all.length-1];
   meta.textContent=localized('共')+' '+all.length+' · '+time(latest?.at||latest?.timestamp);
  }else{
   meta.textContent=localized('暂无记录');
  }
 }
 const drawer=$('logDrawer');
 if(!force&&drawer&&drawer.tagName==='DETAILS'&&drawer.open===false)return;
 const recent=(filter?all.filter(e=>eventCategory(e)===filter):all).slice(-30).reverse();
 // Availability events are immutable. Avoid recreating open controls on each poll.
 const key=JSON.stringify([globalThis.SJTUI18n?.locale(),s.desktop,filter,recent.map(({courses,...info})=>info)]);
 if(key===eventListKey)return;
 eventListKey=key;
 const list=$('events'),expanded=new Set();
 for(const el of list.querySelectorAll?.('details[open]')||[])expanded.add(el.getAttribute('data-event'));
 list.replaceChildren();
 for(const e of recent){
  const li=text(list,'li','');
  li.setAttribute('data-category',eventCategory(e));
  text(li,'time',readingTime(e.at||e.timestamp)).setAttribute('data-no-translate','');
  const title=e.kind==='availability_acknowledged'?'本轮监测已结束':e.title;
  text(li,'div',title||e.message||e.type||e.kind||'运行事件');
  if(s.desktop&&e.kind==='availability'&&e.id&&e.courses?.length){
   const details=text(li,'details','','pastAlert');
   details.setAttribute('data-event',e.id);
   text(details,'summary','查看提醒时的教学班'+'  '+e.courses.length);
   const populate=()=>{
    if(!details.open||details.children.length>1)return;
    text(details,'p','仅供回查，当前余位请以学校页面为准。','confirmedNote');
    const rows=text(details,'ul','','refreshEvidence');
    for(const row of e.courses)seatEvidence(rows,row,e.at);
   };
   details.addEventListener('toggle',populate);
   if(expanded.has(e.id)){details.open=true;populate();}
  }else if(title&&e.message){
   text(li,'div',e.kind==='availability'?e.message.replace('本次监测已暂停，确认后结束；请自行前往选课。',''):e.message);
  }
  if(e.occurrences>1)text(li,'div','累计 '+e.occurrences+' 次  最近 '+time(e.lastAt||e.at),'confirmedNote');
  if(e.recoveredAt)text(li,'div','已恢复  '+time(e.recoveredAt),'confirmedNote');
  if(e.acknowledgedAt)text(li,'div','已确认  '+time(e.acknowledgedAt),'confirmedNote');
 }
 if(!recent.length)text(list,'li',filter?'没有匹配的记录':'还没有记录');
}
function renderRefreshDialog(alarm){
 const dialog=$('refreshDialog'),show=alarm.active;
 if(!show){if(dialog.open)dialog.close();dialogEvent=null;return;}
 if($('preferences').open)$('preferences').close();
 const key=alarmKey(alarm),isTest=alarm.kind==='test';
 const interrupted=state?.desktop&&alarm.kind==='disconnected'&&state.session?.status==='connection_error';
 if(dialogEvent!==key){$('confirmStatus').textContent='';dialogEvent=key;}
 $('refreshDialogKind').textContent=isTest?'弹窗与铃声测试':isCourseAlarm(alarm)?'目标课程提醒':'运行提醒';
 $('refreshDialogTitle').textContent=isTest?'这是一次测试提醒':isCourseAlarm(alarm)?'目标教学班已显示未满':alarm.title||'监测提醒';
 $('refreshDialogMessage').textContent=isTest?'检查弹窗是否醒目、铃声是否清晰。确认后停止本次测试。':alarm.message||'选课页已显示可用名额，请前往学校页面查看并自行选课。';
 $('confirmExplanation').textContent=isTest?'本次为测试提醒，确认不会改变监测目标或运行状态。':isCourseAlarm(alarm)?'本轮已停止继续查询。确认后停止响铃并关闭弹窗，监测队列保持不变。可直接开始下一轮监测。':'确认后停止响铃并关闭提醒，请查看控制台。';
 $('confirmRefresh').textContent=confirmPendingEvent===key?'正在确认…':isTest?'确认收到，停止测试':isCourseAlarm(alarm)&&state.desktop?'仅确认，留在助手':isCourseAlarm(alarm)?'确认收到，停止监测':'确认收到，关闭提醒';
 if(state?.desktop&&alarm.kind==='auth')$('confirmExplanation').textContent='查询已停止，队列已保留。请重新连接学校，确认后手动开始监测。';
 if(interrupted){
  $('refreshDialogTitle').textContent='学校连接中断';
  $('confirmExplanation').textContent='查询已停止，队列已保留。请重新连接学校，确认后手动开始监测。';
 }
 if(alarm.quietHoursActive&&!isTest)$('confirmExplanation').textContent+=' 当前处于免打扰时段，已抑制响铃与系统通知。';
 const open=$('openSelectionAfterAlert');
 open.hidden=!(state.desktop&&alarm.kind==='availability'&&alarm.eventId);
 open.disabled=confirmPendingEvent===key;
 $('confirmRefresh').classList.toggle('primary',open.hidden);
 $('confirmRefresh').disabled=confirmPendingEvent===key;
 $('refreshEvidence').replaceChildren();
 const event=(state.events||[]).find(e=>e.id===alarm.eventId)||{};
 const courses=alarm.courses||event.courses||[];
 const showEvidence=state.desktop&&isCourseAlarm(alarm)&&courses.length;
 if(showEvidence)$('refreshDialogMessage').textContent='人数为提醒触发时的记录。请在学校页面确认余位并自行选课。';
 for(const row of courses){
  if(showEvidence){
   seatEvidence($('refreshEvidence'),row,alarm.at);
   continue;
  }
  text($('refreshEvidence'),'li',[row.name||row.code||'目标教学班',teacherNames(row.teachers)||'老师待确认',timetableText(row.schedule)||row.className||'时间待确认',Number.isFinite(row.selection)&&Number.isFinite(row.capacity)?row.selection+' / '+row.capacity+' 人':'已显示未满'].join('  '));
 }
 dialog.classList.toggle('test',isTest);
 if(!dialog.open){if($('courseDialog').open)$('courseDialog').close();dialog.showModal();$('confirmRefresh').focus();}
}
async function confirmRefresh(openSchool=false){
 const alarm=state?.alarm||{},key=alarmKey(alarm);
 if(!alarm.active||confirmPendingEvent===key)return;
 if(openSchool&&(!state.desktop||alarm.kind!=='availability'||!alarm.eventId))return;
 if(openSchool){
  const event=(state.events||[]).find(e=>e.id===alarm.eventId)||{};
  const firstCode=(alarm.courses||event.courses||[]).find(r=>r.code)?.code;
  if(firstCode)navigator.clipboard?.writeText?.(firstCode);
 }
 $('openSelectionAfterAlert').disabled=true;
 localSilencedAlarm=key;pauseBrowserSound();armFutureSoundQuietly(key);confirmPendingEvent=key;
 $('confirmRefresh').disabled=true;$('confirmStatus').textContent='本页已停声，正在确认关闭…';
 const result=await act(openSchool?'ack-open':'ack',alarm.eventId?{eventId:alarm.eventId}:{kind:alarm.kind,at:alarm.at});
 if(confirmPendingEvent===key)confirmPendingEvent=null;
 if(quitting)return;
 if(!result&&alarmKey(state?.alarm)===key&&state?.alarm?.active){$('confirmStatus').textContent='本页已停声，但确认尚未成功。本机铃声可能仍在播放，请重试确认。';$('openSelectionAfterAlert').disabled=false;$('confirmRefresh').disabled=false;$('confirmRefresh').textContent='重试确认';}
 else if(state)renderRefreshDialog(state.alarm||{});
}
function busy(){return !!(failures||state?.running||['catalog','monitor','alert','session'].includes(state?.activity)||state?.alarm?.active||startPending||catalogPending);}
function catalogReady(){return state?.catalog?.status==='complete'&&(state.catalog.courses||[]).every(c=>c.detailsComplete===true);}
function editable(){return catalogReady()&&!busy();}
function targetPayload(){return {categoryIds:[...chosenCategories],classIds:[...chosenClasses]};}
function selected(row){return chosenClasses.has(row.id)||(row.categoryIds||[]).some(id=>chosenCategories.has(id));}
function resolvedRows(){
 const rows=(state?.catalog?.courses||[]).filter(selected),byId=new Map(rows.map(row=>[row.id,row]));
 if(state?.catalog?.status==='complete')queueOrder=queueOrder.filter(id=>byId.has(id));
 const known=new Set(queueOrder);
 for(const row of rows)if(!known.has(row.id)){queueOrder.push(row.id);known.add(row.id);}
 return queueOrder.map(id=>byId.get(id)).filter(Boolean);
}
function persistQueue(){
 const context=state?.catalog?.context?.key;
 if(!context||state.catalog.status!=='complete')return;
 try{
  const targets=targetPayload();
  // Store each long ID once. Category-only rows still need their own ID.
  const positions=new Map(targets.classIds.map((id,index)=>[id,index]));
  const order=queueOrder.map(id=>positions.get(id)??id);
  const saved=JSON.stringify({context,...targets,order});
  if(saved!==lastStoredQueue){localStorage.setItem('sjtu-monitor-queue',saved);lastStoredQueue=saved;retireDraft=false;}
  $('draftError').hidden=true;
 }catch{
  $('draftError').textContent='队列草稿无法保存，退出应用后可能丢失。';
  $('draftError').hidden=false;
 }
}
function queueChanged(){
 draftEdited=true;renderCatalog();persistQueue();
 const count=resolvedRows().length;
 feedback('监测队列已更新'+'  '+count);
 $('catalogSelectionCount').animate?.([{transform:'scale(1.04)'},{transform:'none'}],{duration:190});
}
function removeQueuedRow(row){
 for(const categoryId of row.categoryIds||[]){if(!chosenCategories.has(categoryId))continue;chosenCategories.delete(categoryId);for(const other of state.catalog.courses)if(other.id!==row.id&&(other.categoryIds||[]).includes(categoryId))chosenClasses.add(other.id);}
 chosenClasses.delete(row.id);
}
function clearDraft(){chosenCategories.clear();chosenClasses.clear();queueOrder=[];categoryRenderKey=null;monitorRenderKey=null;}
let draftEdited=false,retireDraft=false;
function discardPreviousDraft(){
 try{
  localStorage.removeItem('sjtu-monitor-queue');
  retireDraft=false;
  $('draftError').hidden=true;
 }catch{
  $('draftError').textContent='旧队列草稿无法清除，请检查本机存储后重试。';
  $('draftError').hidden=false;
 }
}
function queueKey(targets){
 return JSON.stringify([...(targets.categoryIds||[])].sort())+'|'+JSON.stringify([...(targets.classIds||[])].sort());
}
function syncDraft(s){
 const targets=s.targets||{},key=queueKey(targets),context=s.catalog?.context?.key||null;
 const changed=context!==lastContextKey,initial=lastTargetsKey===null;
 const confirmed=key===queueKey(targetPayload());
 if(changed||initial){
  if(changed&&!initial)resetSearch();
  clearDraft();draftEdited=false;lastStoredQueue=null;$('draftError').hidden=true;
  let restored=targets;
  // A different verified identity invalidates the previous draft even if
  // the replacement catalog is empty or its first refresh gets interrupted.
  if(!initial&&lastContextKey&&(context||s.session?.status==='context_changed'))retireDraft=true;
  if(initial&&context){
   try{
    const cached=JSON.parse(localStorage.getItem('sjtu-monitor-queue')||'null');
    if(cached?.context&&cached.context!==context)retireDraft=true;
    if(!s.running&&s.activity==='idle'&&!s.alarm?.active&&cached?.context===context&&
       Array.isArray(cached.categoryIds)&&Array.isArray(cached.classIds)){
     restored=cached;
     // Older drafts use strings throughout, including numeric-looking IDs.
     const order=Array.isArray(cached.order)?cached.order:[];
     queueOrder=[...new Set(order.map(id=>Number.isInteger(id)?cached.classIds[id]:id)
       .filter(id=>typeof id==='string'))];
     draftEdited=queueKey(cached)!==key;
    }
   }catch{}
  }
  for(const id of restored.categoryIds||[])chosenCategories.add(id);
  for(const id of restored.classIds||[])chosenClasses.add(id);
 }else if(confirmed){
  draftEdited=false;
 }else if((key!==lastTargetsKey&&!draftEdited)||s.running||s.activity==='alert'){
  // An active run always displays the actual monitored targets.
  chosenCategories.clear();chosenClasses.clear();draftEdited=false;
  for(const id of targets.categoryIds||[])chosenCategories.add(id);
  for(const id of targets.classIds||[])chosenClasses.add(id);
 }
 if(retireDraft)discardPreviousDraft();
 lastTargetsKey=key;lastContextKey=context;
 if(s.catalog?.status!=='complete')return;
 const cats=new Set((s.catalog.categories||[]).map(c=>c.id)),classes=new Set((s.catalog.courses||[]).map(c=>c.id));
 for(const id of chosenCategories)if(!cats.has(id))chosenCategories.delete(id);
 for(const id of chosenClasses)if(!classes.has(id))chosenClasses.delete(id);
 resolvedRows();persistQueue();
}
function renderTargetSummary(){
 const count=resolvedRows().length,ready=state?.connected&&state?.compatible,valid=state?.session?.status==='valid';

 const unique=state?.pending?.uniqueTargets??state?.lastCycle?.uniqueTargets??0;
 $('coverageDetail').textContent=failures?'监测状态待确认':state?.running?'本轮已确认 '+Math.min(unique,count)+' / '+count+' 个目标':'类别与单班合并去重';
 $('targetSummary').textContent=count?'已选择 '+count+' 个教学班':'尚未选择监测对象';
 $('targetHint').textContent=failures?'暂时无法读取本机状态，正在自动重试。':state?.activity==='alert'?'确认提醒后保留监测队列，可直接开始下一轮。':state?.alarm?.active?'请先确认并关闭当前提醒，再继续设置。':!catalogReady()?'更新课程列表后选择教学班。':state?.running?'正在读取本轮目标；停止后可以修改选择。':!valid?'请先点击“检查连接”确认学校登录。':count?'若开始时目标已显示未满，也会立即提醒。':'在课程库选择教学班。';
 $('start').disabled=state?.schoolWaitSeconds>0||!ready||!valid||!catalogReady()||busy()||!count;
 $('start').textContent='开始监测';
 $('start').hidden=!!state?.running||!count||!valid;
 $('stop').hidden=!state?.running;
 $('browseLibrary').hidden=!!state?.running||!valid||!!count||state?.activity==='catalog';
 $('clearSelection').hidden=false;
 $('catalogSelectionCount').textContent=count?'监测队列 '+count:'尚未选择';
 $('stop').disabled=!state?.running||startPending;
 $('clearSelection').disabled=!editable()||!count;
}
function renderCategories(){
 const codes=new Set();
 for(const row of state.catalog?.courses||[])for(const id of row.categoryIds||[])codes.add(id);
 const categories=(state.catalog?.categories||[]).filter(c=>codes.has(c.id));
 if(state.catalog?.status==='complete'){
  for(const id of mutedCategories)if(!codes.has(id))mutedCategories.delete(id);
 }
 const key=JSON.stringify([categories.map(c=>[c.id,c.label]),[...mutedCategories]]);
 if(categoryRenderKey===key)return;
 categoryRenderKey=key;
 const group=$('categories');
 group.replaceChildren();group.hidden=!categories.length;
 function chip(label,pressed,apply){
  const button=text(group,'button',label,'categoryChip');
  button.type='button';button.setAttribute('aria-pressed',String(pressed));
  const index=group.children.length-1;
  button.onclick=()=>{apply();catalogPage=0;renderCatalog();group.children[index]?.focus({preventScroll:true});};
 }
 chip('全部课程',!mutedCategories.size,()=>mutedCategories.clear());
 for(const c of categories)chip(c.label||'未命名类别',!mutedCategories.has(c.id),()=>{
  if(!mutedCategories.delete(c.id))mutedCategories.add(c.id);
 });
}
function timetableText(value){
 const raw=display(value).trim();
 return /^[-—–－\s]+$/.test(raw)?'':raw;
}
function teacherNames(value){
 const raw=display(value).trim();
 // The portal puts the roster in brackets, followed by titles on a separate line.
 const names=[...raw.matchAll(/【([^】]+)】/g)].map(m=>m[1]);
 return (raw.startsWith('【')&&names.length?names.join('、'):raw)
  .split(/[；;、]/).map(part=>timetableText(part.split(/[/／]/)[0])).filter(Boolean).join('、');
}
function venueText(value){return timetableText(value)||'地点待定';}
let openDetails=null;
let unconfirmedIds=new Set();
function readingSource(reading,fromMonitor){
 if(!fromMonitor)return '目录快照';
 const age=Date.now()/1000-reading.selectionAt;
 return !unconfirmedIds.has(reading.id)&&!failures&&state?.running&&!state?.lastError&&age>=-5&&age<=30?'监测读数':'历史读数';
}
function renderLastReading(s){
 // Catalog batches also advance lastSuccess. Only timestamp verified seat observations here.
 let latest=null;
 for(const row of s?.observations||[]){
  if(!['numeric','full'].includes(row.displayState)||!Number.isFinite(row.selectionAt))continue;
  if(!latest||row.selectionAt>latest.selectionAt)latest=row;
 }
 const historical=latest&&readingSource(latest,true)==='历史读数';
 $('lastLabel').textContent=historical?'历史读数':'最近监测读数';
 $('last').textContent=time(latest?.selectionAt);
 $('lastStamp').hidden=!latest;
 $('lastDate').hidden=!historical;
 $('lastDate').textContent=historical?new Date(latest.selectionAt*1000).toLocaleDateString(globalThis.SJTUI18n?.locale()||'zh-CN'):'';
}
function withTeachingChanges(row,reading){
 const change=reading?.teachingChanges;
 if(!change)return row;
 return {...row,teachers:change.teachers??row.teachers,schedule:change.schedule??row.schedule,location:change.location??row.location};
}
function showCourseDetails(row,reading,fromMonitor){
 row=withTeachingChanges(row,reading);
 const source=readingSource(reading,fromMonitor);
 const signature=JSON.stringify([row,reading,source,globalThis.SJTUI18n?.locale()]);
 if($('courseDialog').open&&openDetails?.signature===signature)return;
 openDetails={id:row.id,context:state?.catalog?.context?.key,signature};
 $('readingSource').textContent=source;
 const stamp=fromMonitor?reading.selectionAt:row.observedAt;
 $('readingTime').textContent=readingTime(stamp);
 const reused=!!row.detailsReused;
 $('detailStamp').hidden=!row.detailsComplete||(!reused&&!row.detailsAt);
 $('detailOrigin').textContent=reused?'课程详情  本机缓存':'课程详情  上次读取';
 $('detailTime').textContent=row.detailsAt?readingTime(row.detailsAt):'—';
 $('teachingChange').hidden=!reading.teachingChanges;
 $('detailHint').hidden=!reused;
 $('detailHint').textContent=reused?'请更新课程列表以核对课表。':'';

 $('courseDialogTitle').setAttribute('data-school-text','');$('courseDialogTitle').textContent=[row.code,row.name].filter(Boolean).join('  ');
 const dl=$('courseDialogFields');dl.replaceChildren();
 const excluded=new Set(['已选/容量','选课备注','教学模式','待释放容量','实际释放时间','目录读取时间','详情来源','教学地点','上课教师']);
 const fields=[['教学班',row.className],['任课老师',teacherNames(row.teachers)||'任课老师待确认'],['上课时间',timetableText(row.schedule)||'上课时间待确认'],['上课地点',venueText(row.location)],['开课学院',row.department],['校区',row.campus],['学分',row.credits],['授课语言',row.teachingLanguage],['课程性质',row.courseType],['备注',row.notes],['已选人数',reading.selection],['容量',reading.capacity]];
 const known=new Set();for(const [name,val] of [...fields,...Object.entries(row.detailFields||{})]){if(excluded.has(name)||known.has(name))continue;known.add(name);if(val===null||val===undefined||val==='')continue;text(dl,'dt',name);const valueNode=text(dl,'dd',display(val));valueNode.setAttribute('data-school-text','');if(/教师|老师/.test(name))valueNode.setAttribute('data-translation-kind','name');else if(/上课时间/.test(name))valueNode.setAttribute('data-translation-kind','schedule');}
 if(!$('courseDialog').open){$('courseDialog').showModal();$('closeCourseDialog').focus();}
}
function refreshOpenDetails(s){
 if(!$('courseDialog').open||!openDetails)return;
 const row=s.catalog?.courses?.find(item=>item.id===openDetails.id);
 if(!row||openDetails.context!==s.catalog?.context?.key){$('courseDialog').close();openDetails=null;return;}
 const live=s.observations?.find(item=>item.id===row.id);
 showCourseDetails(row,live||row,!!live);
}
// Full catalog responses replace their row objects. Compact /state responses
// retain those objects, so a weak cache expires with the old catalog.
const searchIndex=new WeakMap();
function normalizeSearch(value){
 return value.normalize('NFKC').toLowerCase().replace(/星期|礼拜|禮拜|週/g,'周')
  .replace(/周天/g,'周日').replace(/[–—−]/g,'-').trim();
}
function matchesCourse(row,terms,language,revision){
 let entry=searchIndex.get(row);
 if(!entry){
  const code=normalizeSearch(row.code||'');
  const raw=[row.name,code?normalizeSearch(row.className||'').replaceAll(code,' '):row.className,teacherNames(row.teachers)||'任课老师待确认',timetableText(row.schedule),
   row.campus,venueText(row.location),row.department,row.courseType,row.teachingLanguage,...(row.categoryLabels||[])].join(' ');
  entry={code,text:normalizeSearch(raw)};
  searchIndex.set(row,entry);
 }
 return terms.every(term=>{
  if(entry.code.startsWith(term)||entry.text.includes(term))return true;
  if(language==='zh-CN'||(language==='zh-TW'&&!/[\u3400-\u9fff]/.test(term)))return false;
  if(entry.language!==language||entry.revision!==revision){
   const extra=language==='zh-TW'?localized(entry.text):[
    translatedSearch(row.name||''),
    localized(venueText(row.location)),translatedSearch(teacherNames(row.teachers),'name'),translatedSearch(timetableText(row.schedule),'schedule'),
    ...(row.categoryLabels||[]).map(label=>translatedSearch(label))].join(' ');
   entry.extra=normalizeSearch(extra);
   entry.language=language;entry.revision=revision;
  }
  return entry.extra.includes(term);
 });
}
function resetSearch(){
 for(const id of ['filter','weekday','building','seatFilter','periodFilter','sortBy'])$(id).value='';
 selectedPeriods.clear();periodExcludeEarly=false;syncPeriodPicker();
 mutedCategories.clear();$('onlyQueued').checked=false;catalogPage=0;
 syncCustomSelects();
}
const WEEKDAY_INDEX={'一':1,'二':2,'三':3,'四':4,'五':5,'六':6,'日':7,'天':7};
const WEEKDAY_NAMES=['','一','二','三','四','五','六','日'];
function parseWeeksSpec(spec){
 if(!spec)return null;
 const weeks=new Set();
 for(const part of spec.split(/[,，、;；]/)){
  const m=part.match(/(\d{1,2})(?:\s*[-–—~～]\s*(\d{1,2}))?\s*周(?:\s*[（(]?\s*([单双])\s*[）)]?)?/);
  if(!m)continue;
  const start=Number(m[1]),end=Number(m[2]||m[1]),parity=m[3]||'';
  if(start<1||end<start||end>30)continue;
  for(let w=start;w<=end;w++){
   if(parity==='单'&&w%2===0)continue;
   if(parity==='双'&&w%2===1)continue;
   weeks.add(w);
  }
 }
 return weeks.size?weeks:null;
}
const selectedPeriods=new Set();
let periodExcludeEarly=false;
function shortWeekLabel(spec){
 if(!spec)return '';
 const s=spec.replace(/\s+/g,'').replace(/（/g,'(').replace(/）/g,')');
 if(/\(单\)/.test(s))return s.replace(/周?\(单\)/g,'').replace(/周/g,'')+'周单';
 if(/\(双\)/.test(s))return s.replace(/周?\(双\)/g,'').replace(/周/g,'')+'周双';
 const cleaned=s.replace(/周/g,'');
 return cleaned?cleaned+'周':'';
}
function parseScheduleSlots(schedule){
 const raw=display(schedule);if(!raw)return [];
 const slots=[];
 // Match weekday + period span + optional braced week spec (allowing nested odd/even parens).
 const re=/(?:星期|周)([一二三四五六日天])\s*第?\s*(\d{1,2})(?:\s*[-–—~～,、]\s*(\d{1,2}))?\s*节(?:\s*\{([^}]*周[^}]*)\}|\s*\(([^)]*周[^)]*)\)|\s*（([^）]*周[^）]*)）)?/g;
 for(const match of raw.matchAll(re)){
  const day=WEEKDAY_INDEX[match[1]],start=Number(match[2]),end=Number(match[3]||match[2]);
  const spec=match[4]||match[5]||match[6]||'';
  if(day&&start>0&&end>=start)slots.push({day,start,end,weeks:parseWeeksSpec(spec),weekLabel:shortWeekLabel(spec)});
 }
 return slots;
}
function slotOverlap(a,b){
 if(a.day!==b.day)return null;
 const start=Math.max(a.start,b.start),end=Math.min(a.end,b.end);
 if(start>end)return null;
 if(a.weeks&&b.weeks){
  let shared=false;
  for(const w of a.weeks)if(b.weeks.has(w)){shared=true;break;}
  if(!shared)return null;
 }
 return {day:a.day,start,end,periodText:start===end?start+'节':start+'–'+end+'节'};
}
function matchesPeriod(row,period){
 const hasSet=selectedPeriods.size>0;
 if(!periodExcludeEarly&&!hasSet&&!period)return true;
 const slots=parseScheduleSlots(row.schedule);
 if(periodExcludeEarly||period==='no-early'){
  if(slots.some(s=>s.start<=2))return false;
 }
 if(hasSet){
  if(!slots.some(s=>Array.from(selectedPeriods).some(p=>s.start<=p&&p<=s.end)))return false;
 }else if(period&&period!=='no-early'){
  const nums=String(period).split(',').map(Number).filter(n=>n>=1&&n<=13);
  if(nums.length&&!slots.some(s=>nums.some(p=>s.start<=p&&p<=s.end)))return false;
 }
 return true;
}
function syncPeriodFilterValue(){
 const parts=[];
 if(periodExcludeEarly)parts.push('no-early');
 if(selectedPeriods.size)parts.push(...[...selectedPeriods].sort((a,b)=>a-b));
 $('periodFilter').value=periodExcludeEarly&&!selectedPeriods.size?'no-early':(!periodExcludeEarly&&selectedPeriods.size===1?String([...selectedPeriods][0]):parts.join(','));
 syncPeriodPicker();
}
function syncPeriodPicker(){
 const label=$('periodPickerLabel'),noEarly=$('periodNoEarlyBtn'),grid=$('periodGrid');
 if(label){
  const nums=[...selectedPeriods].sort((a,b)=>a-b);
  const txt=[];
  if(periodExcludeEarly)txt.push(localized('避开早八'));
  if(nums.length)txt.push(nums.length<=3?nums.join('、')+' 节':nums.length+' 节');
  label.textContent=txt.length?txt.join(' · '):localized('全部节次');
 }
 if(noEarly)noEarly.setAttribute('aria-pressed',String(periodExcludeEarly));
 if(grid){
  for(const btn of grid.querySelectorAll?.('button[data-period]')||[]){
   btn.setAttribute('aria-pressed',String(selectedPeriods.has(Number(btn.getAttribute('data-period')))));
  }
 }
}
function firstWeekdayRank(schedule){
 const slots=parseScheduleSlots(schedule);
 if(!slots.length)return 999;
 return Math.min(...slots.map(s=>s.day*100+s.start));
}
function findQueueConflicts(rows){
 const parsed=rows.map(row=>({row,id:row.id,code:row.code||'',slots:parseScheduleSlots(row.schedule)}));
 const ids=new Set(),pairs=[],reasons=new Map();
 const addReason=(id,text)=>{if(!reasons.has(id))reasons.set(id,[]);reasons.get(id).push(text);};
 for(let i=0;i<parsed.length;i++){
  if(!parsed[i].slots.length)continue;
  for(let j=i+1;j<parsed.length;j++){
   if(!parsed[j].slots.length||parsed[i].id===parsed[j].id)continue;
   // Parallel sections of the same course are mutual backups, not schedule conflicts.
   if(parsed[i].code&&parsed[i].code===parsed[j].code)continue;
   let hit=null;
   for(const a of parsed[i].slots){
    for(const b of parsed[j].slots){hit=slotOverlap(a,b);if(hit)break;}
    if(hit)break;
   }
   if(hit){
    ids.add(parsed[i].id);ids.add(parsed[j].id);
    const left=parsed[i].code||parsed[i].row.name||parsed[i].id;
    const right=parsed[j].code||parsed[j].row.name||parsed[j].id;
    const when='周'+WEEKDAY_NAMES[hit.day]+' '+hit.periodText;
    pairs.push(left+' 与 '+right+'（'+when+'）');
    addReason(parsed[i].id,'与 '+right+' 冲突（'+when+'）');
    addReason(parsed[j].id,'与 '+left+' 冲突（'+when+'）');
   }
  }
 }
 return {ids,pairs,reasons};
}
function conflictWithQueue(row,queuedParsed){
 if(!queuedParsed.length)return '';
 const slots=parseScheduleSlots(row.schedule);
 if(!slots.length)return '';
 for(const q of queuedParsed){
  if(q.id===row.id||(row.code&&q.code&&row.code===q.code))continue;
  for(const a of slots){
   for(const b of q.slots){
    const hit=slotOverlap(a,b);
    if(hit)return '与队列中 '+(q.code||q.name)+' 冲突（周'+WEEKDAY_NAMES[hit.day]+' '+hit.periodText+'）';
   }
  }
 }
 return '';
}
function matchesMeeting(row,day,building){
 if(!day&&!building)return true;
 const times=normalizeSearch(display(row.schedule)).split(/\r?\n/);
 const rooms=display(row.location).trim().split(/\r?\n/);
 const checkTime=t=>!day||t.includes('周'+day);
 const checkRoom=room=>{
  if(!building)return true;
  const value=timetableText(room).replaceAll('東','东');
  if(!value||/不排教室|待定|未安排/.test(value))return building==='地点待定';
  const hall=value.match(/东?[上中下]院/g);
  return hall?hall.includes(building):building==='其他地点';
 };
 if(times.length===rooms.length)return times.some((t,i)=>checkTime(t)&&checkRoom(rooms[i]));
 return times.some(checkTime)&&rooms.some(checkRoom);
}
const courseNodes=new Map();
function renderCourses(){
 const rows=state?.catalog?.courses||[],query=normalizeSearch($('filter').value),canEdit=editable();
 const day=$('weekday').value,building=$('building').value;
 const seat=$('seatFilter').value,period=$('periodFilter').value,sort=$('sortBy').value;
 const category=mutedCategories.size>0;
 const queued=!!$('onlyQueued').checked,terms=query?query.split(/\s+/):[];
 const typedDay=terms.find(t=>/^周[一二三四五六日]$/.test(t))?.slice(1);
 const typedHall=terms.find(t=>/^([东東])?[上中下]院$/.test(t))?.replace('東','东');
 const language=globalThis.SJTUI18n?.locale()||'zh-CN',revision=globalThis.SJTUI18n?.revision?.()||0;
 const latest=new Map((state?.observations||[]).map(row=>[row.id,row]));
 const queuedParsed=resolvedRows().map(r=>({id:r.id,code:r.code||'',name:r.name||'',slots:parseScheduleSlots(r.schedule)})).filter(r=>r.slots.length);
 let availCount=0,fullCount=0;
 const filtered=rows.filter(original=>{
  if(category&&original.categoryIds?.length&&original.categoryIds.every(id=>mutedCategories.has(id)))return false;
  if(queued&&!selected(original))return false;
  const reading=mergedReading(original,latest.get(original.id));
  if(seat==='available'&&!isOpenSeat(reading))return false;
  if(seat==='full'&&!isFullSeat(reading))return false;
  if(seat==='unknown'&&(isOpenSeat(reading)||isFullSeat(reading)))return false;
  if((period||periodExcludeEarly||selectedPeriods.size)&&!matchesPeriod(withTeachingChanges(original,latest.get(original.id)),period))return false;
  if(query||day||building){
   const row=withTeachingChanges(original,latest.get(original.id));
   if((typedDay&&day&&typedDay!==day)||(typedHall&&building&&typedHall!==building))return false;
   if(!matchesMeeting(row,day||typedDay,building||typedHall)||(query&&!matchesCourse(row,terms,language,revision)))return false;
  }
  if(isOpenSeat(reading))availCount++;
  else if(isFullSeat(reading))fullCount++;
  return true;
 });
 if(sort==='seats')filtered.sort((a,b)=>remainingSeats(mergedReading(b,latest.get(b.id)))-remainingSeats(mergedReading(a,latest.get(a.id))));
 else if(sort==='code')filtered.sort((a,b)=>(a.code||'').localeCompare(b.code||'','zh-CN'));
 else if(sort==='name')filtered.sort((a,b)=>(a.name||'').localeCompare(b.name||'','zh-CN'));
 else if(sort==='weekday')filtered.sort((a,b)=>firstWeekdayRank(a.schedule)-firstWeekdayRank(b.schedule));
 const hasFilter=!(!query&&!category&&!queued&&!day&&!building&&!seat&&!period&&!periodExcludeEarly&&!selectedPeriods.size&&!sort);
 $('resetSearch').hidden=false;
 $('resetSearch').disabled=!hasFilter;
 const pages=Math.max(1,Math.ceil(filtered.length/pageSize));catalogPage=Math.min(catalogPage,pages-1);
 const pageRows=filtered.slice(catalogPage*pageSize,(catalogPage+1)*pageSize);
 visibleRows=pageRows;
 $('addVisible').disabled=!canEdit||!pageRows.some(row=>row.detailsComplete&&!selected(row));
 $('addVisible').setAttribute('aria-label','将本页教学班加入监测队列');
 const host=$('courses'),retained=new Set(pageRows.map(row=>row.id));
 for(const [id,entry] of courseNodes){
  if(retained.has(id))continue;
  host.removeChild(entry.article);
  choiceControls.delete('class:'+id);
  courseNodes.delete(id);
 }
 if(!courseNodes.size&&host.children.length)host.replaceChildren();
 for(const [index,original] of pageRows.entries()){
   const row=withTeachingChanges(original,latest.get(original.id)),checked=selected(row);
   const reading=mergedReading(row,latest.get(row.id)),source=readingSource(reading,latest.has(row.id));
   const seatInfo=seatBadgeInfo(reading);
   const conflictHint=checked?'':conflictWithQueue(row,queuedParsed);
   const signature=JSON.stringify([language,state.catalog.context?.key,row.code,row.name,row.teachers,row.schedule,row.location,
     row.campus,row.categoryIds,row.detailsComplete,reading.selection,reading.capacity,reading.displayState,source,canEdit,conflictHint]);
   const cached=courseNodes.get(row.id);
   if(cached?.signature===signature){
    if(cached.checked!==checked){
     cached.article.className='courseCard'+(checked?' selected':'');
     cached.label.setAttribute('aria-pressed',String(checked));cached.checked=checked;
    }
    if(host.children[index]!==cached.article)host.insertBefore(cached.article,host.children[index]||null);
    continue;
   }
   if(cached)host.removeChild(cached.article);
   const article=document.createElement('article');article.className='courseCard'+(checked?' selected':'');
   host.insertBefore(article,host.children[index]||null);
   const label=text(article,'div','','courseMain');label.setAttribute('role','button');label.tabIndex=canEdit?0:-1;label.setAttribute('aria-pressed',String(checked));label.setAttribute('aria-disabled',String(!canEdit||row.detailsComplete!==true));choiceControls.set('class:'+row.id,label);
   const toggle=()=>{if(!editable()||row.detailsComplete!==true)return;
    if(selected(row))removeQueuedRow(row);else chosenClasses.add(row.id);
    queueChanged();
    const next=choiceControls.get('class:'+row.id);
    if(next)next.focus({preventScroll:true});else $('filter').focus({preventScroll:true});
   };
   article.onclick=toggle;label.onclick=event=>{event?.stopPropagation?.();toggle();};label.onkeydown=event=>{if(event.key===' '||event.key==='Enter'){event.preventDefault();toggle();}};
   courseNodes.set(row.id,{signature,article,label,checked});
   const content=text(label,'div','','courseContent'),top=text(content,'div','','courseTop');
   text(top,'span',[row.code,row.name||'课程名称待确认'].filter(Boolean).join('  '),'courseName');
   const badgeCls='courseState'+(source!=='监测读数'?' snapshot':seatInfo.kind?' '+seatInfo.kind:'');
   const badge=text(top,'span',seatInfo.text,badgeCls);
   if(seatInfo.kind)badge.setAttribute('data-seat',seatInfo.kind);
   badge.hidden=!badge.textContent;
   badge.title=[localized(source),time(reading.selectionAt||row.observedAt),seatInfo.hint].filter(Boolean).join('  ');
   if(conflictHint){
    const clash=text(top,'span','与队列冲突','courseConflictHint');
    clash.title=conflictHint;
   }
   const identity=text(content,'div','','teacherTime');text(identity,'span',teacherNames(row.teachers)||'任课老师待确认').setAttribute('data-translation-kind','name');text(identity,'span',timetableText(row.schedule)||'上课时间待确认').setAttribute('data-translation-kind','schedule');
   const venue=[row.campus,venueText(row.location)].filter(Boolean).join('  ');
   if(venue)text(identity,'span',venue);
   if(!badge.hidden)text(content,'span',source,'readingOrigin');
   const details=text(article,'button','查看详情','courseDetailsButton');details.type='button';
   details.onclick=event=>{
    event?.stopPropagation?.();
    const current=state.catalog.courses.find(c=>c.id===row.id);
    const live=state.observations?.find(c=>c.id===row.id);
    if(current)showCourseDetails(current,live||current,!!live);
   };
   if(!row.detailsComplete)text(content,'div','详情尚未完整读取','includedNote');
  }
 if(!filtered.length)text($('courses'),'div',queued&&!query&&!category&&!day&&!building&&!seat&&!period&&!periodExcludeEarly&&!selectedPeriods.size?'队列为空':hasFilter?'没有匹配的教学班':state?.catalog?.status==='syncing'?'正在读取课程':'尚无课程','emptyState');
 $('shown').textContent=filtered.length+' 个教学班';
 $('seatSummary').hidden=!(availCount||fullCount);
 $('seatSummary').textContent=availCount||fullCount?'· '+availCount+' 未满 · '+fullCount+' 已满':'';$('pageLabel').textContent=(catalogPage+1)+' / '+pages+' 页';$('previousPage').disabled=catalogPage===0;$('nextPage').disabled=catalogPage>=pages-1;
 $('bottomPages').hidden=pages<=1;
 $('topPages').hidden=pages<=1;
 $('topPageLabel').textContent=(catalogPage+1)+' / '+pages;
 $('topPrevious').disabled=catalogPage===0;$('topNext').disabled=catalogPage>=pages-1;
}
const pages={monitor:['监测中心','','stepMonitor'],help:['帮助','','stepHelp']};
function navigatePage(){
 const name=(location.hash||'#monitor').slice(1);
 activePage=['help','console','connection','records'].includes(name)?'help':'monitor';
 const library=name==='catalog';
 document.body.classList.toggle('libraryView',library);
 $('stepCatalog').classList.toggle('active',library);
 $('stepCatalog').setAttribute('aria-current',library?'page':'false');
 if(state&&!failures)renderSession(state);
 $('headerMonitorActions').hidden=activePage!=='monitor'||library;
 for(const [id,meta] of Object.entries(pages)){
  $('page-'+id).hidden=id!==activePage;
  $(meta[2]).setAttribute('aria-current',id===activePage&&!library?'page':'false');
  $(meta[2]).classList.toggle('active',id===activePage&&!library);
 }
 $('pageTitle').textContent=library?'课程库':pages[activePage][0];$('pageSubtitle').textContent=pages[activePage][1];
 if(typeof window.scrollTo==='function')window.scrollTo({top:0,left:0,behavior:'instant'});
 if(state)renderCatalog();
}
const SCHEDULE_PERIODS=[1,2,3,4,5,6,7,8,9,10,11,12,13];
let queueGridKey=null;
function renderQueueScheduleGrid(rows,conflicts){
 const host=$('queueScheduleGrid');
 if(!host)return;
 const hasSlots=rows.some(r=>parseScheduleSlots(r.schedule).length);
 host.hidden=!hasSlots;
 if(!hasSlots){queueGridKey=null;host.replaceChildren();return;}
 const gridKey=JSON.stringify([globalThis.SJTUI18n?.locale(),rows.map(r=>[r.id,r.code,r.schedule]),conflicts.pairs]);
 if(queueGridKey===gridKey)return;
 queueGridKey=gridKey;
 host.replaceChildren();
 const place=(el,col,row,span=1)=>{
  if(!el.style)return;
  el.style.gridColumn=String(col);
  el.style.gridRow=span>1?row+' / span '+span:String(row);
 };
 const corner=text(host,'span','节','miniGridHeadCell');
 place(corner,1,1);
 for(let d=1;d<=7;d++){
  const head=text(host,'span','周'+WEEKDAY_NAMES[d],'miniGridHeadCell');
  place(head,d+1,1);
 }
 for(const p of SCHEDULE_PERIODS){
  const label=text(host,'span',String(p),'miniGridBand');
  place(label,1,p+1);
 }
 // For each weekday column, group identical consecutive periods into one merged block.
 for(let d=1;d<=7;d++){
  const perPeriod=[];
  for(const p of SCHEDULE_PERIODS){
   const slotList=[];
   for(const r of rows){
    const matched=parseScheduleSlots(r.schedule).filter(s=>s.day===d&&s.start<=p&&p<=s.end);
    for(const s of matched)slotList.push({row:r,slot:s});
   }
   const key=slotList.map(({row:r,slot:s})=>(r.id||'')+':'+(r.code||'')+':'+(s.weekLabel||'')).sort().join('|');
   perPeriod.push({p,slotList,key});
  }
  let idx=0;
  while(idx<perPeriod.length){
   const cur=perPeriod[idx];
   let endIdx=idx+1;
   while(endIdx<perPeriod.length&&perPeriod[endIdx].key===cur.key)endIdx++;
   const span=endIdx-idx;
   if(!cur.slotList.length){
    for(let k=idx;k<endIdx;k++){
     const empty=text(host,'span','','miniGridCell');
     place(empty,d+1,cur.p+(k-idx)+1);
    }
    idx=endIdx;
    continue;
   }
   const slotList=cur.slotList;
   const conflictingRows=new Set();
   for(let i=0;i<slotList.length;i++){
    for(let j=i+1;j<slotList.length;j++){
     const a=slotList[i],b=slotList[j];
     if(a.row.code&&a.row.code===b.row.code)continue;
     if(slotOverlap(a.slot,b.slot)){conflictingRows.add(a.row.id);conflictingRows.add(b.row.id);}
    }
   }
   const hasConflict=conflictingRows.size>0;
   const cell=text(host,'span','','miniGridCell '+(hasConflict?'conflict':'occupied')+(span>1?' merged':''));
   cell.setAttribute?.('data-day',String(d));
   cell.setAttribute?.('data-period',String(cur.p));
   cell.setAttribute?.('data-span',String(span));
   place(cell,d+1,cur.p+1,span);
   if(slotList.length===1){
    const {row:r,slot:s}=slotList[0];
    const code=text(cell,'span',r.code||r.name||'','miniGridCode');
    if(s.weekLabel)text(cell,'span',s.weekLabel,'miniGridWeek');
    cell.title=[r.code,r.name,s.weekLabel?('('+s.weekLabel+')'):''].filter(Boolean).join(' ');
   }else{
    const stack=text(cell,'span','','miniGridStack');
    for(const {row:r,slot:s} of slotList){
     const chip=text(stack,'span','','miniGridChip'+(conflictingRows.has(r.id)?' conflict':''));
     text(chip,'span',r.code||r.name||'','miniGridCode');
     if(s.weekLabel)text(chip,'span',s.weekLabel,'miniGridWeek');
     chip.title=[r.code,r.name,s.weekLabel?('('+s.weekLabel+')'):''].filter(Boolean).join(' ');
    }
    cell.title=slotList.map(({row:r,slot:s})=>[r.code,r.name,s.weekLabel?('('+s.weekLabel+')'):''].filter(Boolean).join(' ')).join('\n');
   }
   idx=endIdx;
  }
 }
}
const queueLines=new Map();
function renderMonitorTargets(){
 if(activePage!=='monitor')return;
 const latest=new Map((state?.observations||[]).map(row=>[row.id,row]));
 const rows=resolvedRows().map(row=>withTeachingChanges(row,latest.get(row.id))),canEdit=editable();
 const language=globalThis.SJTUI18n?.locale()||'zh-CN',context=state?.catalog?.context?.key;
 const key=JSON.stringify([language,context,needsSchoolCheck(state),rows.map(row=>[row.id,row.code,row.name,row.teachers,row.schedule,row.categoryIds,unconfirmedIds.has(row.id)]),canEdit]);
 $('queueCount').textContent=rows.length+' 个教学班';
 const draft=rows.length>0&&needsSchoolCheck(state)&&!state?.running;
 $('draftOrigin').hidden=!draft;
 $('queueHint').textContent=state?.running?'监测期间队列已锁定，停止后可调整。':state?.alarm?.active?'确认提醒后保留队列，可继续调整。':'';
 if(draft&&catalogReady()&&!state?.alarm?.active)$('queueHint').textContent='队列来自本机缓存。请连接学校核对账号、学期和轮次后再开始监测。';
 if(rows.length&&!catalogReady()&&!state?.alarm?.active){
  $('queueHint').textContent=state?.activity==='catalog'?'正在核对队列，完整更新后才会移除已下架的教学班。':'队列草稿已保留。请完整更新课程列表后再开始监测。';
 }
 if(state?.running&&unconfirmedIds.size)$('queueHint').textContent='部分教学班尚未取得有效读数，已在队列中标出。监测将继续。';
 if(failures)$('queueHint').textContent='队列暂时锁定，恢复连接后请核对监测状态。';
 $('queueHint').hidden=!$('queueHint').textContent;
 if(key===monitorRenderKey)return;
 monitorRenderKey=key;
 const scroller=$('monitorTargets'),scroll=scroller.scrollTop||0;
 const ids=new Set(rows.map(row=>row.id));
 for(const [id,entry] of queueLines){
  if(ids.has(id))continue;
  if(rows.length)scroller.removeChild(entry.line);
  queueLines.delete(id);
  choiceControls.delete('queue:'+id);
 }
 if(!queueLines.size)scroller.replaceChildren();
 const conflicts=findQueueConflicts(rows);
 const codeCounts=new Map();
 for(const row of rows)if(row.code)codeCounts.set(row.code,(codeCounts.get(row.code)||0)+1);
 const liveReadings=new Map((state?.observations||[]).map(item=>[item.id,item]));
 $('queueConflictNotice').hidden=!conflicts.ids.size;
 $('queueConflictNotice').textContent=conflicts.ids.size?'不同课程存在上课时间冲突：'+conflicts.pairs.slice(0,3).join('；')+(conflicts.pairs.length>3?' 等 '+conflicts.pairs.length+' 组':'')+'。':'';
 renderQueueScheduleGrid(rows,conflicts);
 if(!rows.length)text(scroller,'p',needsSchoolCheck(state)?'登录后可添加监测目标':'从课程库添加监测目标','emptyState');
 const syncQueueMeta=(line,entry,seatInfo,_parallelText,conflictReasons)=>{
  const hasAny=!!(seatInfo.text||conflictReasons?.length);
  if(!hasAny){
   if(entry.meta){line.removeChild(entry.meta);entry.meta=null;}
   return;
  }
  const metaKey=JSON.stringify([seatInfo.text,seatInfo.kind,conflictReasons||[]]);
  if(entry.meta&&entry.metaKey===metaKey)return;
  if(!entry.meta)entry.meta=text(line,'div','','queueMeta');
  else entry.meta.replaceChildren();
  entry.metaKey=metaKey;
  if(seatInfo.text){
   const s=text(entry.meta,'span',seatInfo.text,'queueSeatBadge'+(seatInfo.kind?' '+seatInfo.kind:''));
   s.title=seatInfo.hint;
  }
  if(conflictReasons?.length){
   const c=text(entry.meta,'span','时间冲突','conflictBadge');
   c.title=conflictReasons.join('；');
  }
 };
 for(const [index,row] of rows.entries()){
  const signature=JSON.stringify([context,language,row.code,row.name,row.categoryIds]);
  const old=queueLines.get(row.id);
  const conflictReasons=conflicts.reasons.get(row.id)||null;
  const reading=mergedReading(row,liveReadings.get(row.id));
  const seatInfo=seatBadgeInfo(reading);
  const parallelCount=row.code?(codeCounts.get(row.code)||0):0;
  const parallelText=parallelCount>1?'同课 '+parallelCount+' 班':'';
  if(old?.signature===signature){
   if(old.teachers!==row.teachers){
    old.teachers=row.teachers;
    old.line.children[2].textContent=teacherNames(row.teachers)||'任课老师待确认';
   }
   if(old.schedule!==row.schedule){
    old.schedule=row.schedule;
    old.line.children[3].textContent=timetableText(row.schedule)||'上课时间待确认';
   }
   if(unconfirmedIds.has(row.id)&&!old.notice){
    old.notice=document.createElement('span');old.notice.textContent='未确认余量';old.notice.className='unconfirmedSeat';
    old.line.insertBefore(old.notice,old.meta||null);
   }
   if(!unconfirmedIds.has(row.id)&&old.notice){old.line.removeChild(old.notice);old.notice=null;}
   syncQueueMeta(old.line,old,seatInfo,parallelText,conflictReasons);
   const disabled=!canEdit;
   if(old.remove.disabled!==disabled)old.remove.disabled=disabled;
   if(scroller.children[index]!==old.line)scroller.insertBefore(old.line,scroller.children[index]||null);
   continue;
  }
  if(old)scroller.removeChild(old.line);
  const line=document.createElement('div');line.className='queueRow';line.setAttribute('role','listitem');
  if(!old&&index===queueLines.size)scroller.appendChild(line);
  else scroller.insertBefore(line,scroller.children[index]||null);
  for(const [value,cls] of [[row.code,'queueCode'],[row.name,'queueName'],[teacherNames(row.teachers)||'任课老师待确认','queueTeachers'],[timetableText(row.schedule)||'上课时间待确认','queueSchedule']]){const cell=text(line,'span',value,cls);cell.setAttribute('data-school-text','');if(cls==='queueTeachers')cell.setAttribute('data-translation-kind','name');else if(cls==='queueSchedule')cell.setAttribute('data-translation-kind','schedule');}
  const details=text(line,'button','查看详情','courseDetailsButton queueDetails');details.type='button';details.onclick=()=>{const reading=(state?.observations||[]).find(item=>item.id===row.id);const current=(state?.catalog?.courses||[]).find(item=>item.id===row.id)||row;showCourseDetails(current,reading||current,!!reading);};
  const remove=text(line,'button','×','queueRemove');remove.type='button';remove.disabled=!canEdit;remove.setAttribute('aria-label','移出监测队列：'+row.code+' '+row.name);remove.title='移出监测队列';choiceControls.set('queue:'+row.id,remove);
  const notice=unconfirmedIds.has(row.id)?text(line,'span','未确认余量','unconfirmedSeat'):null;
  const entry={signature,line,remove,notice,meta:null,metaKey:'',teachers:row.teachers,schedule:row.schedule};
  syncQueueMeta(line,entry,seatInfo,parallelText,conflictReasons);
  queueLines.set(row.id,entry);
  remove.onclick=()=>{if(!editable())return;const index=queueOrder.indexOf(row.id);removeQueuedRow(row);queueChanged();const next=queueOrder[Math.min(index,queueOrder.length-1)];if(next)choiceControls.get('queue:'+next)?.focus();else $('queueHeading').focus();};
 }
 scroller.scrollTop=scroll;
}

function needsSchoolCheck(s){
 return failures>0||s?.session?.status==='outside_period'||(s?.desktop&&s.session?.status!=='valid');
}
function renderCatalog(){
 const catalog=state?.catalog||{},categories=catalog.categories||[],courses=catalog.courses||[],complete=categories.filter(c=>c.complete).length;
 const labels={empty:'尚未读取',syncing:'正在读取',partial:'目录尚不完整',complete:'课程列表已就绪',error:'读取遇到问题'};
 $('catalogStatus').hidden=state.activity==='catalog';
 $('catalogStatus').textContent=labels[catalog.status]||'尚未读取';$('catalogStatus').className='pill '+(catalogReady()?'good':['error','partial'].includes(catalog.status)?'bad':'');
 const stamp=catalog.status==='complete'&&Number.isFinite(catalog.updatedAt)&&catalog.updatedAt>0?catalog.updatedAt:null;
 $('catalogUpdated').hidden=!stamp;
 $('catalogUpdatedTime').textContent=stamp?readingTime(stamp):'';
 if(catalog.status==='partial'&&courses.length&&state.session?.status==='valid'&&state.session.retainedRound){
  $('catalogStatus').textContent='保留的课程  待更新';
  $('catalogStatus').className='pill';
 }
 if(needsSchoolCheck(state)&&catalogReady()){
  $('catalogStatus').textContent='本地缓存';$('catalogStatus').className='pill';
 }
 $('syncCatalog').disabled=state?.schoolWaitSeconds>0||needsSchoolCheck(state)||!state?.connected||!state?.compatible||busy()||catalogPending;
 $('refreshDetails').disabled=needsSchoolCheck(state)||busy()||catalogPending;
 $('syncCatalog').hidden=state?.activity==='catalog';
 $('cancelCatalog').hidden=state?.activity!=='catalog';$('cancelCatalog').disabled=catalogPending;
 if(activePage==='monitor'){
  if(location.hash==='#catalog'){renderCategories();renderCourses();}
  renderMonitorTargets();
 }
 renderTargetSummary();
}
const scanSteps={category:'读取类别信息',reset:'准备查询条件',query:'查询课程',details:'补读教学班详情',reuse:'复用已存详情',more:'读取下一批课程',publish:'保存并确认读数',finish:'本轮收尾'};
const statusArt={
 ready:'<path class="seal" d="M14 2.8q2-1.1 4 0l3.2 1.9 3.7.7q2 .4 2.6 2.6l.6 3.5 1.7 2.8q1.2 2 0 4l-1.7 2.8-.7 3.6q-.5 2-2.6 2.5l-3.6.7-3.2 1.8q-2 1.1-4 0L10.8 28l-3.6-.7q-2.1-.4-2.6-2.5l-.7-3.6-1.7-2.8q-1.2-2 0-4l1.7-2.8.6-3.5q.6-2.2 2.6-2.6l3.7-.7z"/><path class="tick" pathLength="1" d="m9.6 16.3 4.2 4.1 8.7-9"/>',
 watching:'<circle cx="16" cy="16" r="13.2" fill="currentColor" fill-opacity=".08" stroke-opacity=".35" stroke-width="1.6"/><circle cx="16" cy="16" r="8.8" stroke-opacity=".45" stroke-width="1.5" stroke-dasharray="3 2.5"/><circle cx="16" cy="16" r="4.4" stroke-opacity=".55" stroke-width="1.4"/><path class="radar" d="M16 16V2.8a13.2 13.2 0 0 1 11.4 6.6Z" fill="currentColor" fill-opacity=".28" stroke="none"/><path class="radar" d="M16 16 27.4 9.4" stroke-width="2" stroke-linecap="round"/><circle class="radarDot" cx="16" cy="16" r="2.4" fill="currentColor" stroke="none"/>',
 idle:'<rect x="5" y="6" width="22" height="20" rx="5" fill="currentColor" fill-opacity=".13"/><path d="M10 3v6m12-6v6M6 13h20m-15 6h4m5 0h1"/>',
 waiting:'<circle cx="16" cy="16" r="13" fill="currentColor" fill-opacity=".1"/><path d="M16 8v8"/><path class="hand" d="M16 16l6 3"/>',
 error:'<path class="seal" d="M12 5Q16-1 20 5l10 18q2 5-4 5H6q-6 0-4-5Z"/><path class="cut" d="M16 10v8m0 4v.3"/>',
 login:'<rect x="4" y="5" width="24" height="22" rx="5" fill="currentColor" fill-opacity=".12"/><circle cx="16" cy="13" r="3.3"/><path d="M10 23q1-8 12 0"/>'
};
function setProcessState(kind,title){
 const panel=$('processPanel'),icon=$('processIcon');
 const art=kind==='error'&&['unknown','expired'].includes(state?.session?.status)&&!failures?'login':kind;
 panel.setAttribute('data-state',kind);
 if(icon.getAttribute?.('data-icon')!==art){
  icon.innerHTML='<svg viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><defs><linearGradient id="medallion" x2="0" y2="1"><stop stop-color="#477fc1"/><stop offset=".48" stop-color="#1b4a86"/><stop offset="1" stop-color="#092958"/></linearGradient></defs>'+statusArt[art]+'</svg>';
  icon.setAttribute('data-icon',art);
 }
 if(title&&$('processTitle').textContent!==title)$('processTitle').textContent=title;
}
function processState(s,ready){
 if(!s)return 'idle';
 if(ready&&s.schoolWaitSeconds>0)return 'waiting';
 if(ready&&['outside_period','awaiting_login'].includes(s.session?.status))return 'waiting';
 const error=s.lastError,resumed=error&&s.recovery?.errorAt===error.at&&s.recovery?.readingResumedAt>=error.at;
 if(s.authPaused||['expired','identity_error','upgrade_required','connection_error','context_changed'].includes(s.session?.status)||s.catalog?.error||(!ready&&(s.connected||s.running||s.catalog?.status==='complete'))||(error&&!resumed)||(ready&&s.catalog?.status==='complete'&&s.session?.status==='unknown'))return 'error';
 if(s.activity==='alert'||s.running)return 'watching';
 if(ready&&s.session?.status==='valid'&&s.catalog?.status==='complete'&&s.activity==='idle')return 'ready';
 return 'idle';
}
function renderScanStatus(s,ready){
 const error=s.lastError,message=typeof error==='string'?error:error?.message||'查询遇到异常',recovery=s.recovery||{};
 const resumed=error&&recovery.errorAt===error.at&&recovery.readingResumedAt>=error.at;
 let status='准备就绪',detail='选择监测对象后，点击开始。';
 if(!ready&&s.desktop){status='内置查询器未连接';detail='请重新启动应用。';}
 else if(!ready){status=s.running?'连接中断':'等待连接';detail=s.connected?'请在 Chrome 扩展管理页重新加载选课助手。':'请先连接浏览器组件。';}
 else if(s.session?.status==='awaiting_login'){status='等待完成登录';detail=s.session.message;}
 else if(s.session?.status==='outside_period'){status=s.session.accountLabel?'学校账号已关联  当前不在选课阶段':'当前不在选课阶段';detail='开放后重新检查';}
 else if(s.desktop&&s.session?.status==='unknown'&&s.activity==='idle'){status='连接教学信息服务网';detail='使用 jAccount 扫码登录';}
 else if(s.desktop&&s.session?.status==='expired'){status='需要学校登录';detail=s.session.message||'使用 jAccount 扫码登录';}
 else if(s.session?.status==='context_changed'){status='需要更新课程目录';detail=s.session?.message||'账号或选课轮次已变化，请重新读取个人课程目录。';}
 else if(s.authPaused||s.session?.status==='expired'){status='等待重新登录';detail=(s.session?.message||message)+' '+LOGIN_RECOVERY;}
 else if(s.activity==='session'){status='正在检查学校连接';detail='确认登录与选课阶段，不更新课程仓库。';}
 else if(['identity_error','upgrade_required','connection_error'].includes(s.session?.status)){status=s.session.status==='upgrade_required'?'连接器需要更新':s.session.status==='identity_error'?'学校页面待确认':'学校连接未就绪';detail=s.session.message||'请检查连接。';}
 else if(s.activity==='alert'){status='等待确认提醒';detail='本轮已停止查询；确认提醒后保留监测队列。';}
 else if(s.activity==='catalog'){
  if(error){status=resumed?'已恢复读取':s.pending?'正在重试目录':'等待重试目录';detail=resumed?'已恢复读取课程目录，正在等待本轮收尾。':message;}
  else{status='读取课程目录';detail='正在统计课程';}
 }
 else if(s.running){
  if(error){status=resumed?'已恢复读取':s.pending?'正在重试':'等待重试';detail=resumed?'已重新收到有效人数，正在等待本轮收尾。上次异常：'+message:message;}
  else{status='监测中';detail=recovery.completedAt&&Date.now()/1000-recovery.completedAt<60?'已恢复正常扫描，继续检查目标教学班。':'仅检查已选目标，发现显示未满即提醒。';}
 }else if(s.catalog?.error){status='目录读取已停止';detail=typeof s.catalog.error==='string'?s.catalog.error:s.catalog.error.message||'请重新读取个人课程目录。';}
 else if(error){status='已暂停';detail='本轮已暂停。上次异常：'+message;}
 else if(!catalogReady()){status='等待课程目录';detail='更新课程列表后选择教学班。';}
 else if(s.session?.status!=='valid'){status='等待登录确认';detail='已保留课程仓库；点击“检查连接”确认学校登录。';}
 if(s.schoolWaitSeconds>0&&s.activity==='idle')detail=schoolWait(s);
 $('status').textContent=status;$('statusDetail').textContent=detail;
 const pending=s.pending,step=pending?.scanStatus,scope=s.scope||{},cycle=s.lastCycle;
 const categories=[...new Set([...(pending?.scope?.categories||[]),step?.category].filter(Boolean))].join('、');
 if(s.desktop&&s.session?.status==='connection_error'){
  $('sampleState').textContent=s.session.message||'学校连接中断';
 }else if(s.session?.status==='awaiting_login'){
  $('sampleState').textContent='等待完成登录';
 }else if(s.activity==='session'){
  $('sampleState').textContent='正在检查学校连接';
 }else if(pending){
  $('sampleState').textContent=[categories,scanSteps[step?.step]||'查询中',(pending.accepted_rows||0)+' 条结果',Math.floor(pending.elapsedSeconds||0)+' 秒'].filter(Boolean).join('  ');
 }else{
  if(s.session?.status==='outside_period'){
   $('sampleState').textContent='已暂停学校查询，开放后请重新检查。';
   return;
  }
  const parts=[cycle?'查询结束':'暂无查询'];
  if(cycle){parts.push(time(cycle.at),(scope.categories||[]).join('、'),(cycle.uniqueTargets??cycle.acceptedRows??0)+' 个教学班');}
  if((s.running||s.activity==='catalog')&&s.retryInSeconds>0)parts.push(Math.ceil(s.retryInSeconds)+' 秒后继续');
  $('sampleState').textContent=parts.filter(Boolean).join('  ');
 }
}
function renderSession(s){
 if(failures){renderOffline();return;}
 const native=!!s.desktop;
 for(const id of ['pairingGuide','extensionPathRow','pairingTokenRow','connectionBrowserLoginStep'])$(id).hidden=native;
 const firstStep=$('connectionLoginStep');
 if(firstStep)firstStep.textContent=native?'点击“连接学校”，在应用内完成学校登录。':'安装浏览器扩展，填写下方配对码。';
 const session=s.session||{},labels={awaiting_login:'等待完成登录',outside_period:'当前不在选课阶段',unknown:'尚未检查',checking:'正在检查连接',valid:'学校连接已确认',expired:'需要学校登录',identity_error:'页面信息待确认',connection_error:'连接检查未完成',upgrade_required:'组件需要更新',context_changed:'账号或选课轮次已变化'};
 $('connectionTitle').textContent=labels[session.status]||'等待检查';
 $('connectionDetail').textContent=[session.message,session.status==='expired'?LOGIN_RECOVERY:''].filter(Boolean).join(' ')||LOGIN_RECOVERY;
 const waiting=session.status==='awaiting_login';
 const outside=session.status==='outside_period',confirmed=session.status==='valid';
 $('sessionCard').hidden=!native;
 $('loginGuide').hidden=native;
 $('processPanel').hidden=activePage==='help'||(native&&!s.running&&!s.alarm?.active&&s.activity==='idle'&&
  location.hash==='#catalog'&&confirmed&&catalogReady()&&!s.lastError&&!s.schoolWaitSeconds&&!s.catalog.error);
 $('loginState').textContent=waiting?'等待完成登录':(confirmed||(outside&&session.accountLabel))?'已确认':session.status==='expired'?'需要学校登录':session.status==='checking'?'正在检查…':'待确认';

 $('checkedTime').textContent=readingTime(session.checkedAt);
 $('returnStep').textContent=native?'返回自主选课页后，应用会自动检查。若页面没有更新，请重新检查。':'返回此页再次点击连接按钮，确认学号、学期与选课阶段。';
 if(native){
  if(confirmed)$('connectionDetail').textContent=session.retainedRound?session.message:'';
  if(outside)$('connectionTitle').textContent='已连接教学信息服务网';
  firstStep.textContent='使用 jAccount 扫码登录';
  if(session.status==='expired'||session.status==='unknown')$('connectionDetail').textContent=session.status==='expired'&&session.message||firstStep.textContent;
 }
 if(s.schoolWaitSeconds>0)$('connectionDetail').textContent=schoolWait(s);
 const canConnect=!(s.schoolWaitSeconds>0)&&s.connected&&s.compatible&&!s.running&&!['catalog','monitor','session','alert'].includes(s.activity)&&!['availability','test'].includes(s.alarm?.active?s.alarm.kind:'');
 $('linkAccount').hidden=!native||!outside||!!session.accountLabel||!canConnect;
 $('quickLinkAccount').hidden=$('linkAccount').hidden||activePage!=='monitor';
 $('checkSession').disabled=!canConnect;
 $('checkSession').textContent=waiting&&native?'继续登录':session.status==='connection_error'?'重新连接':s.activity==='session'?'正在检查…':outside?'重新检查':confirmed?'检查连接':'连接学校';$('cancelSession').hidden=!waiting&&s.activity!=='session';
 $('schoolAction').hidden=!native||activePage==='help'||!canConnect||confirmed;
 $('schoolAction').textContent=$('checkSession').textContent;
 $('cancelLogin').hidden=!native||!waiting||activePage==='help';
 $('processDetail').hidden=!native;
 const context=confirmed?s.catalog?.context||{}:outside?session:{};
 document.body.classList.toggle('noIdentity',!!native&&!context.accountLabel&&!context.term);
 $('accountBadge').textContent=context.accountLabel?context.accountLabel.replace(/^(.{3})[•*]+(.{3})$/,'$1*****$2'):'待确认';
 $('termBadge').textContent=context.term||'待确认';
 $('roundBadge').textContent=outside?'未开放':context.round||'待确认';
 const dates=confirmed&&context.startsAt&&context.endsAt;
 $('phaseDates').hidden=!dates;
 for(const key of ['startsAt','endsAt']){
  const value=dates?context[key]:'';
  if($(key).textContent!==value)$(key).textContent=value;
 }

}
let timerReceivedAt=0;
function renderMonitorTimer(){
 const timer=state?.monitorTimer;
 const live=!!(timer?.active&&state?.running&&!failures);
 $('monitorElapsed').hidden=!live;
 $('processPanel').classList.toggle('liveMonitor',live);
 $('stepMonitor').classList.toggle('running',live);
 const elapsed=Math.max(0,Number(timer?.elapsedSeconds)||0)+(timer?.active&&!failures&&!document.body.classList.contains?.('offline')?Math.max(0,Date.now()-timerReceivedAt)/1000:0);
 const total=Math.floor(elapsed),hours=Math.floor(total/3600),minutes=Math.floor(total%3600/60),seconds=total%60;
 const language=globalThis.SJTUI18n?.locale()||'zh-CN',units=language==='en'?['h','min','s']:[language==='zh-TW'?'時':'时','分','秒'];
 $('monitorElapsed').setAttribute('data-no-translate','');
 const timerLabel=[[hours,units[0]],[minutes,units[1]],[seconds,units[2]]].filter(([n],i)=>n||(!total&&i===2)).map(([n,u])=>n+' '+u).join('  ');
 if($('monitorElapsed').textContent!==timerLabel)$('monitorElapsed').textContent=timerLabel;
}
setInterval(renderMonitorTimer,250);
const recoveryMessages={
 'school-wait':'未能恢复学校要求的等待时间。如上次查询受限，请等学校指定的时间结束后再连接。',
 'config':'轮询设置已恢复默认值，请核对查询间隔。',
 'alarm-settings':'提醒设置已恢复为默认（音量 80%），请在监测前确认。',
 'pairing':'已重新生成本机连接凭据，无需修改 jAccount 密码。',
 'catalog':'课程库无法恢复，请连接学校并重新更新课程列表。',
 'targets':'未能恢复上次保存的监测目标，请核对队列。'
};
let recoverySignature='';
$('dismissRecovery').onclick=()=>{$('recoveryNotice').hidden=true;};
function renderRecovery(files){
 const keys=Array.isArray(files)?files.filter(key=>Object.hasOwn(recoveryMessages,key)):[];
 const signature=JSON.stringify(keys);
 if(signature===recoverySignature)return;
 recoverySignature=signature;
 $('recoveryItems').replaceChildren();
 for(const key of keys)text($('recoveryItems'),'li',recoveryMessages[key]);
 $('recoveryNotice').hidden=!keys.length;
}
function render(s){
 renderRecovery(s.recoveredFiles);
 globalThis.SJTUI18n?.configureTranslation?.({token:s.token,available:!!s.offlineTranslation});
 if(s.catalog&&!Object.hasOwn(s.catalog,'courses')){
  if(!state?.catalog?.courses||s.catalogVersion!==state.catalogVersion)throw Error('课程仓库缓存已失效，请刷新页面');
  s={...s,catalog:{...s.catalog,courses:state.catalog.courses}};
 }
 unconfirmedIds=new Set(s.running?s.unconfirmedIds||[]:[]);
 const finishedCatalog=state?.activity==='catalog'&&s.activity==='idle'&&s.catalog?.status==='complete'&&!s.lastError;
 stateGeneration++;state=s;timerReceivedAt=Date.now();failures=0;document.body.classList.remove('offline');renderMonitorTimer();const ready=s.connected&&s.compatible;
 $('bridge').textContent=s.desktop?(ready?'内置查询器已就绪':'内置查询器未连接'):(ready?'浏览器已连接':s.connected?'请重新加载连接组件':'浏览器未连接');$('bridge').className='pill '+(ready?'good':'bad');
 syncDraft(s);renderScanStatus(s,ready);renderSession(s);renderCatalog();
 const waitingForSchool=ready&&s.schoolWaitSeconds>0;
 const autoRetry=s.running||s.activity==='catalog';
 setProcessState(processState(s,ready),waitingForSchool?'学校要求稍后再试':$('status').textContent);
 const countdown=$('schoolCountdown');
 const retrying=ready&&autoRetry&&!s.pending&&s.retryInSeconds>0&&!!s.lastError;
 countdown.hidden=!(waitingForSchool||retrying);
 countdown.textContent=countdown.hidden?'':waitClock(autoRetry?Math.max(s.retryInSeconds||0,s.schoolWaitSeconds||0):s.schoolWaitSeconds);
 const scan=s.pending?.scanStatus||(s.activity==='catalog'&&s.lastCycle?.completionReason==='budget'&&s.catalogProgress?.fetched?s.lastCycle.scanStatus:null);
 const reading=s.activity==='catalog',catalogError=typeof s.catalog?.error==='string'?s.catalog.error:s.catalog?.error?.message;
 const progress=s.catalogProgress;
 const processed=progress?(progress.reused||0)+(progress.fetched||0):(s.pending?.accepted_rows||0);
 $('catalogNotice').hidden=!reading&&!catalogError;
 $('catalogNotice').textContent=catalogError||('正在更新课程列表  已读取 '+processed+' 个教学班  '+(scanSteps[scan?.step]||'正在整理'));
 $('actionStatus').hidden=reading||!!catalogError||waitingForSchool||retrying;
 $('processDetail').textContent=s.activity==='catalog'?'正在更新课程仓库  已整理 '+processed+' 个教学班':s.running&&!s.lastError?'发现名额后提醒':$('statusDetail').textContent;
 if(reading&&!catalogError&&s.catalog?.courses?.length){
  const info=(scan?.category?scan.category+'  ':'')+'已载入 '+s.catalog.courses.length+' 个教学班  已核对详情 '+processed+' 个教学班';
  $('catalogNotice').textContent='正在更新课程列表  '+info;
  $('processDetail').textContent='正在更新课程仓库  '+info;
 }
 const notice=$('catalogNotice'),panel=$('processPanel'),fraction=$('readFraction');
 const live=reading&&!catalogError&&!s.lastError&&!waitingForSchool;
 panel.classList.toggle('isReading',live);
 panel.classList.toggle('isChecking',s.activity==='session');
 panel.setAttribute('aria-busy',String(live||s.activity==='session'));
 fraction.hidden=true;
 if(s.desktop&&s.activity==='idle'&&s.session?.status==='valid'&&!s.lastError&&!catalogError){
  if(catalogReady()){
   $('processDetail').textContent='';
  }else if(location.hash==='#catalog')$('processDetail').textContent='';
 }
 if(live&&scan?.step!=='reuse'){
  $('processTitle').textContent=scan?.category||'正在读取课程';
  $('processDetail').hidden=false;
  $('processDetail').textContent='正在统计课程';
  if(!Number.isInteger(scan?.total))panel.style?.setProperty('--progress','0%');
 }
 if(s.desktop&&reading&&!catalogError)notice.hidden=true;
 notice.classList.toggle('syncLive',reading&&!catalogError);
 if(!reading||!Number.isInteger(scan?.total))notice.style?.setProperty('--progress','0%');
 if(reading&&!catalogError&&scan?.category&&(Number.isInteger(scan.total)||['category','reset','query','more'].includes(scan.step))){
  const lang=globalThis.SJTUI18n?.locale()||'zh-CN';
  const counted=Number.isInteger(scan.total)&&Number.isInteger(scan.read);
  const verb=lang==='en'?(counted?'Reading':'Counting courses'):lang==='zh-TW'?(counted?'正在讀取':'正在統計課程'):(counted?'正在读取':'正在统计课程');
  const line=verb+'  '+scan.category+(counted?'   '+scan.read+' / '+scan.total:' …');
  notice.textContent=line;
  $('processDetail').textContent=line;
  if(live&&s.desktop){
   $('processDetail').textContent=verb;
   fraction.hidden=!counted;
   const value=counted?scan.read+' / '+scan.total:'';
   if(fraction.textContent!==value){
    fraction.textContent=value;
    fraction.animate?.([{opacity:.5,transform:'translateY(3px)'},{opacity:1,transform:'none'}],{duration:200});
   }
   panel.style?.setProperty('--progress',counted?(scan.total?100*scan.read/scan.total:100)+'%':'0%');
  }
  notice.style?.setProperty('--progress',counted?(scan.total?100*scan.read/scan.total:100)+'%':'0%');
 }
 if(waitingForSchool||retrying)$('processDetail').textContent=autoRetry?'倒计时结束后自动重试，可随时停止。':'倒计时结束后可手动查询，不会自动开始监测。';
 $('storageError').hidden=!s.storageError;$('storageError').textContent=s.storageError||'';
 renderLastReading(s);$('cadence').hidden=!s.lastCycle;$('cadence').textContent=s.lastCycle?'最近一轮耗时 '+Math.round(s.lastCycle.durationSeconds||0)+' 秒':'等待首轮完成';
 $('token').value=s.token||'';$('extensionPath').value=s.extensionPath||'';$('selectionLink').href=s.config?.selectionUrl||'https://i.sjtu.edu.cn/';if(!intervalDirty&&document.activeElement!==$('interval'))$('interval').value=s.config?.intervalSeconds??5;
 $('interval').disabled=busy();
 const alarm=s.alarm||{},alarmSettings=s.alarmSettings||{},muted=!!alarmSettings.muted;
 const repeatCount=Number.isInteger(alarmSettings.repeatCount)?alarmSettings.repeatCount:0;
 const systemNotification=alarmSettings.systemNotification!==false;
 const quietEnabled=!!alarmSettings.quietHoursEnabled;
 if(!volumeEditing){$('volume').value=alarmSettings.volumePercent??80;$('volumeLabel').textContent=muted?'已静音':$('volume').value+'%';}
 $('volume').disabled=muted;
 $('muteToggle').setAttribute('aria-pressed',String(muted));
 $('muteToggle').textContent=muted?'取消静音':'静音';
 $('repeatCount').value=String(repeatCount);
 $('systemNotification').checked=systemNotification;
 $('quietHoursEnabled').checked=quietEnabled;
 $('quietHoursRange').hidden=!quietEnabled;
 if(document.activeElement!==$('quietHoursStart'))$('quietHoursStart').value=alarmSettings.quietHoursStart||'23:00';
 if(document.activeElement!==$('quietHoursEnd'))$('quietHoursEnd').value=alarmSettings.quietHoursEnd||'07:00';
 syncTimePickers();
 $('quietHoursNotice').hidden=!alarm.quietHoursActive;
 $('testSound').disabled=false;
 $('soundError').hidden=!alarm.soundError&&!alarm.notificationError;$('soundError').textContent=[alarm.soundError?(alarm.soundError+(audioReady?' 已启用浏览器备用声音，请保持观察台打开。':' 请点击“测试弹窗与铃声”启用备用声音。')):'',alarm.notificationError||''].filter(Boolean).join(' ');
 syncBrowserSound(alarm);renderRefreshDialog(alarm);refreshOpenDetails(s);
 $('alarm').hidden=!alarm.active;$('alarm').classList.toggle('test',alarm.kind==='test');$('alarmKind').textContent=alarm.kind==='test'?'测试提醒':isCourseAlarm(alarm)?'目标课程提醒':'请检查监测状态';$('alarmTitle').textContent=alarm.title||'监测提醒';$('alarmMessage').textContent=alarm.message||'';
 $('alarmOpenSelection').hidden=!(s.desktop&&alarm.active&&alarm.kind==='availability'&&alarm.eventId);
 $('alarmOpenSelection').disabled=confirmPendingEvent===alarmKey(alarm);
 document.title='SJTU选课助手';
 renderEvents(s);
 syncCustomSelects();
 if(finishedCatalog)feedback('课程库已更新'+'  '+s.catalog.courses.length);
}
function renderOffline(){
 const retry='暂时无法读取本机状态，正在自动重试。';
 document.body.classList.add('offline');
 if(failures===1)$('actionStatus').textContent='';
 $('catalogNotice').hidden=true;
 $('readFraction').hidden=true;
 $('processPanel').classList.remove('isReading','isChecking');
 $('processPanel').setAttribute('aria-busy','false');
 $('bridge').textContent='本机程序未连接';$('bridge').className='pill bad';
 $('status').textContent='监测状态待确认';
 setProcessState('error','本机程序连接中断');
 $('processPanel').hidden=activePage==='help';$('processDetail').hidden=false;
 for(const id of ['statusDetail','processDetail','connectionDetail','sampleState'])$(id).textContent=retry;
 $('phaseDates').hidden=true;
 for(const id of ['loginState','accountBadge','termBadge','roundBadge'])$(id).textContent='待确认';
 $('connectionTitle').textContent='本机程序连接中断';
 $('schoolCountdown').hidden=true;
 $('schoolAction').hidden=true;
 for(const id of ['checkSession','start','syncCatalog','interval'])$(id).disabled=true;
 renderMonitorTimer();renderLastReading(state);
 if(failures===3&&!state?.alarm?.active){
  $('alarm').hidden=false;$('alarmTitle').textContent='本机程序连接中断';
  $('alarmMessage').textContent='当前无法确认监测仍在运行，请检查本机程序是否已关闭。';
  $('alarmKind').textContent='连接故障';
 }
}
async function refresh(force=false){
 if(quitting)return;if(activeRefresh&&!force)return;if(activeRefresh)activeRefresh.controller.abort();
 const request=++refreshRequest,generation=stateGeneration,controller=new AbortController(),pending={controller,request};activeRefresh=pending;
 const timeout=setTimeout(()=>controller.abort(),8000);
 try{const r=await fetch('/api/state'+(state?.catalogVersion?'?catalogVersion='+encodeURIComponent(state.catalogVersion):''),{cache:'no-store',signal:controller.signal});if(!r.ok)throw Error('本机程序响应异常');const snapshot=await r.json();if(quitting||request!==refreshRequest||generation!==stateGeneration)return;render(snapshot);}
 catch(e){
  if(quitting||request!==refreshRequest||generation!==stateGeneration)return;
  failures++;
  if(state?.alarm)syncBrowserSound(state.alarm,true);
  if(failures===1&&$('courseDialog').open)$('courseDialog').close();
  renderOffline();
  if(state&&failures===1)renderCatalog();
 }
 finally{clearTimeout(timeout);if(activeRefresh===pending)activeRefresh=null;}
}
let feedbackTimer;
function feedback(message,error=false){
 const status=$('actionStatus');
 clearTimeout(feedbackTimer);
 status.classList.toggle('failed',error);
 status.textContent=message;
 status.hidden=!message;
 if(!message)return;
 status.animate?.([{opacity:0,transform:'translateY(8px)'},{opacity:1,transform:'none'}],{duration:180});
 feedbackTimer=setTimeout(()=>{status.textContent='';status.hidden=true;},error?7500:2600);
}
async function act(path,data={},quiet=false){
 if(quitting||!state?.token)return null;
 const generation=stateGeneration,controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),8000);
 try{
  if(!quiet)feedback('处理中…');const r=await fetch('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-Watch-Token':state.token},body:JSON.stringify(data),signal:controller.signal});const result=await r.json();
  if(quitting)return null;if(!r.ok||result.error)throw Error(result.error||result.message||'操作失败');clearTimeout(timeout);
  const messages={'session/check':'','test-alarm':'已触发测试提醒',ack:'已确认关闭提醒','ack-open':'已确认关闭提醒',start:'本轮监测已开始',stop:'','catalog/sync':'已开始读取个人课程目录','catalog/cancel':'已停止读取，未完成的目录暂不能用于监测','alarm-settings':'提醒设置已保存',config:'查询间隔已保存'};if(!quiet&&messages[path])feedback(path==='catalog/sync'?'':messages[path]);
  if(result.alarm&&result.config&&(result.catalog||result.detector)&&generation===stateGeneration){
   ++refreshRequest;activeRefresh?.controller.abort();render(result);
  }else{
   // Late acknowledgements may update only their matching event, never a newer alert.
   if((path==='ack'||path==='ack-open')&&result.alarm?.active===false&&state.alarm?.active&&result.alarm.at===state.alarm.at&&alarmKey(result.alarm)===alarmKey(state.alarm)){
    const stopped=isCourseAlarm(state.alarm);render({...state,alarm:result.alarm,...(stopped?{running:false,activity:'idle'}:{})});
   }
   await refresh(true);
  }
  return result;
 }catch(e){if(quitting)return null;feedback(controller.signal.aborted?'本机操作响应超时，请检查当前状态后重试。':e.message,true);return null;}
 finally{clearTimeout(timeout);}
}
async function startMonitoring(){
 if(intervalDirty){await saveInterval();if(intervalDirty){$('openSettings').onclick();$('interval').focus();return;}}
 if(startPending||!editable()||!resolvedRows().length||state?.session?.status!=='valid'||!state?.connected||!state?.compatible)return;
 const targets=targetPayload();startPending=true;renderTargetSummary();
 try{if(await act('targets',targets)&&!failures){const started=await act('start');if(started){location.hash='monitor';navigatePage();}}}finally{startPending=false;if(state&&!quitting)renderCatalog();}
}
async function syncCatalog(){
 if(intervalDirty){await saveInterval();if(intervalDirty){$('openSettings').onclick();$('interval').focus();return;}}
 if(needsSchoolCheck(state)||catalogPending||busy()||!state?.connected||!state?.compatible)return;
 catalogPending=true;renderCatalog();try{const result=await act('catalog/sync', $('refreshDetails').checked?{refreshDetails:true}:{});if(result){catalogPage=0;}}finally{catalogPending=false;if(state&&!quitting)renderCatalog();}
}
$('cancelSession').onclick=()=>act('stop',{},true);
$('cancelLogin').onclick=()=>$('cancelSession').onclick();
$('schoolAction').onclick=()=>$('checkSession').onclick();
$('checkSession').onclick=()=>{
 if(failures)return;
 const status=state?.session?.status;
 return act('session/check',{action:state?.desktop&&status==='awaiting_login'?'resume':['valid','outside_period'].includes(status)?'check':'open'});
};
$('openSelectionAfterAlert').onclick=()=>confirmRefresh(true);
$('alarmOpenSelection').onclick=()=>confirmRefresh(true);
$('confirmRefresh').onclick=()=>confirmRefresh();$('refreshDialog').addEventListener('cancel',event=>{event.preventDefault();$('confirmStatus').textContent='请点击确认收到，以停止响铃并关闭本轮提醒。';});

// Returning from the school tab must not show a stale login check.
document.addEventListener?.('visibilitychange',()=>{
 if(document.visibilityState==='visible'&&state?.desktop)refresh(true);
});
setPageSize(preference('sjtu-page-size',80));
let previousView=location.hash||'#monitor',motion;
window.addEventListener('hashchange',()=>{
 const next=location.hash||'#monitor';
 if(previousView===next)return;
 const order=['#monitor','#catalog','#console','#help'];
 const offset=order.indexOf(next)>=order.indexOf(previousView)?8:-8;
 previousView=next;
 motion?.cancel();
 navigatePage();
 if(!window.matchMedia('(prefers-reduced-motion: reduce)').matches){
  motion=$('top').animate?.([{opacity:.78,transform:'translateX('+offset+'px)'},{opacity:1,transform:'none'}],
    {duration:125,easing:'cubic-bezier(.18,.8,.32,1)'});
 }
});
navigatePage();
$('start').onclick=startMonitoring;$('stop').onclick=()=>act('stop',{},true);$('testSound').onclick=testAlarm;
$('syncCatalog').onclick=syncCatalog;$('cancelCatalog').onclick=()=>act('catalog/cancel');$('clearSelection').onclick=()=>{if(editable()){clearDraft();queueChanged();}};
let volumeRevision=0;
$('volume').oninput=()=>{volumeRevision++;volumeEditing=true;$('volumeLabel').textContent=$('volume').value+'%';browserAlarm.volume=Number($('volume').value)/100;};
$('volume').onchange=async()=>{
 const revision=++volumeRevision;
 const saved=await act('alarm-settings',{volumePercent:Number($('volume').value)});
 if(revision!==volumeRevision)return;
 volumeEditing=false;
 if(!saved){
  const applied=state?.alarmSettings?.volumePercent??80;
  $('volume').value=applied;$('volumeLabel').textContent=state?.alarmSettings?.muted?'已静音':applied+'%';browserAlarm.volume=effectiveAlarmVolume(state?.alarmSettings);
 }
};
$('muteToggle').onclick=()=>act('alarm-settings',{muted:!(state?.alarmSettings?.muted)});
$('repeatCount').onchange=async()=>{
 const saved=await act('alarm-settings',{repeatCount:Number($('repeatCount').value)});
 if(!saved)$('repeatCount').value=String(state?.alarmSettings?.repeatCount??0);
};
$('systemNotification').onchange=async()=>{
 const saved=await act('alarm-settings',{systemNotification:$('systemNotification').checked});
 if(!saved)$('systemNotification').checked=state?.alarmSettings?.systemNotification!==false;
};
$('quietHoursEnabled').onchange=async()=>{
 const enabled=$('quietHoursEnabled').checked;
 $('quietHoursRange').hidden=!enabled;
 const saved=await act('alarm-settings',{quietHoursEnabled:enabled});
 if(!saved){
  const applied=!!state?.alarmSettings?.quietHoursEnabled;
  $('quietHoursEnabled').checked=applied;$('quietHoursRange').hidden=!applied;
 }
};
const saveQuietHoursWindow=async()=>{
 const start=$('quietHoursStart').value,end=$('quietHoursEnd').value;
 if(!start||!end)return;
 const saved=await act('alarm-settings',{quietHoursStart:start,quietHoursEnd:end});
 if(!saved){
  $('quietHoursStart').value=state?.alarmSettings?.quietHoursStart||'23:00';
  $('quietHoursEnd').value=state?.alarmSettings?.quietHoursEnd||'07:00';
 }
};
$('quietHoursStart').onchange=$('quietHoursEnd').onchange=saveQuietHoursWindow;
$('filter').oninput=()=>{catalogPage=0;renderCourses();};
$('onlyQueued').onchange=$('filter').oninput;
$('weekday').onchange=$('building').onchange=$('seatFilter').onchange=$('sortBy').onchange=$('filter').oninput;
$('periodFilter').onchange=()=>{
 const raw=String($('periodFilter').value||'');
 selectedPeriods.clear();periodExcludeEarly=false;
 if(raw){
  for(const part of raw.split(',')){
   if(part==='no-early')periodExcludeEarly=true;
   else{const n=Number(part);if(n>=1&&n<=13)selectedPeriods.add(n);}
  }
 }
 syncPeriodPicker();
 catalogPage=0;renderCourses();
};
$('eventFilter').onchange=()=>{if(state)renderEvents(state,true);};
$('exportEvents').onclick=exportEvents;
function setPageSize(value){
 pageSize=[20,40,80,120,200].includes(Number(value))?Number(value):80;
 $('pageSize').value=String(pageSize);
 syncCustomSelects();
}
$('pageSize').onchange=()=>{setPageSize($('pageSize').value);remember('sjtu-page-size',pageSize);catalogPage=0;renderCourses();};
$('addVisible').onclick=()=>{
 if(!editable())return;
 for(const row of visibleRows)if(row.detailsComplete===true&&!selected(row))chosenClasses.add(row.id);
 queueChanged();
};
$('resetSearch').onclick=()=>{resetSearch();renderCatalog();$('filter').focus();};
function turnPage(step){
 const next=Math.max(0,catalogPage+step);
 if(next===catalogPage)return;
 catalogPage=next;
 renderCourses();
 const host=$('courses');
 if(host?.classList){
  host.classList.remove('pageTurn');
  void host.offsetWidth;
  host.classList.add('pageTurn');
 }
}
$('previousPage').onclick=$('topPrevious').onclick=()=>turnPage(-1);
$('nextPage').onclick=$('topNext').onclick=()=>turnPage(1);
document.addEventListener?.('keydown',event=>{
 if($('preferences').open||$('courseDialog').open||$('refreshDialog').open||event.isComposing||event.defaultPrevented)return;
 if((event.metaKey||event.ctrlKey)&&!event.altKey&&!event.shiftKey&&event.key.toLowerCase()==='f'){
  event.preventDefault();
  if(location.hash!=='#catalog'){location.hash='#catalog';navigatePage();}$('filter').focus();$('filter').select?.();
 }
});
let intervalDirty=false,intervalSaving=false,intervalTimer=null;
async function saveInterval(){
 clearTimeout(intervalTimer);
 if(!intervalDirty||intervalSaving||busy())return;
 const raw=String($('interval').value).trim(),value=Number(raw);
 if(!raw||!Number.isInteger(value)||value<2||value>3600){$('intervalError').hidden=false;$('intervalError').textContent='请输入 2–3600 的整数';return;}
 $('intervalError').hidden=true;intervalSaving=true;
 const result=await act('config',{intervalSeconds:value},true);
 intervalSaving=false;
 if(result&&String($('interval').value).trim()===raw){intervalDirty=false;$('intervalError').hidden=true;}
 else if(result) return saveInterval();
 else{$('intervalError').hidden=false;$('intervalError').textContent='未能保存，请重新输入后重试。';}
}
$('interval').oninput=()=>{intervalDirty=true;clearTimeout(intervalTimer);intervalTimer=setTimeout(saveInterval,500);};
$('interval').onchange=()=>{intervalDirty=true;return saveInterval();};
$('interval').onblur=()=>saveInterval();
$('settings').onsubmit=e=>{e.preventDefault();return saveInterval();};
async function copy(v){try{await navigator.clipboard.writeText(v);$('actionStatus').textContent='已复制';}catch{$('actionStatus').textContent='请手动选中并复制';}}
$('copyToken').onclick=()=>copy($('token').value);$('copyPath').onclick=()=>copy(state?.extensionPath||'extension');
$('quit').onclick=async()=>{if(!state?.token)return;try{const r=await fetch('/api/quit',{method:'POST',headers:{'Content-Type':'application/json','X-Watch-Token':state.token},body:'{}'});if(!r.ok)throw Error('退出失败');if(state.desktop&&(await r.json()).deferred)return;quitting=true;++stateGeneration;++refreshRequest;activeRefresh?.controller.abort();if($('refreshDialog').open)$('refreshDialog').close();document.body.classList.add('offline');pauseBrowserSound();$('alarm').hidden=true;$('status').textContent='程序已关闭';setProcessState('idle','程序已关闭');$('bridge').textContent='已退出';$('statusDetail').textContent='需要时重新打开“SJTU选课助手”应用。';for(const id of ['start','stop','testSound','quit','syncCatalog','cancelCatalog'])$(id).disabled=true;}catch(e){$('actionStatus').textContent=e.message;}};
refresh();setInterval(()=>{if(state?.activity!=='catalog'||document.visibilityState!=='visible')refresh();},2000);
 // Only the local status endpoint is polled. Never change school request cadence.
 setInterval(()=>{if(state?.activity==='catalog'&&document.visibilityState==='visible')refresh();},500);

// Pointer and keyboard activations share the same short, interruptible feedback.
document.addEventListener?.('click',event=>{
 const control=event.target.closest?.('button,a,[role="button"]');
 if(!control||window.matchMedia('(prefers-reduced-motion: reduce)').matches)return;
 const glyph=control.querySelector('svg.inkIcon');
 if(!glyph)return;
 glyph.animate?.([{scale:1},{scale:.86,offset:.35},{scale:1}],{duration:150,easing:'ease-out'});
},true);
const systemDark=window.matchMedia('(prefers-color-scheme: dark)');
function applyAppearance(){
 const mode=$('appearance').value;
 document.body.classList.toggle('darkTheme',mode==='dark'||(mode==='auto'&&systemDark.matches));
}
$('appearance').value=preference('sjtu-appearance','light');
$('appearance').onchange=()=>{remember('sjtu-appearance',$('appearance').value);applyAppearance();};
systemDark.addEventListener('change',applyAppearance);applyAppearance();
$('openSettings').onclick=()=>{$('languageSetting').value=globalThis.SJTUI18n?.locale()||'zh-CN';$('preferences').showModal();};
$('closeSettings').onclick=()=>$('preferences').close();
$('languageSetting').onchange=()=>globalThis.SJTUI18n?.change($('languageSetting').value);
$('closeCourseDialog').onclick=()=>$('courseDialog').close();




if(document.addEventListener)document.addEventListener('sjtu-language-change',()=>{renderMonitorTimer();categoryRenderKey=null;monitorRenderKey=null;if(state)renderCatalog();syncPeriodPicker();syncCustomSelects();syncTimePickers();});

function closeActiveSelect(){
 if(!activeSelectWidget)return;
 const w=activeSelectWidget;
 activeSelectWidget=null;
 w.btn.setAttribute('aria-expanded','false');
 w.wrap.classList.remove('open');
 w.menu.hidden=true;
}
const customTimeWidgets=[];
let activeTimeWidget=null;
function syncTimePickers(){for(const w of customTimeWidgets)w.sync();}
function closeActiveTimePicker(){
 if(!activeTimeWidget)return;
 const w=activeTimeWidget;activeTimeWidget=null;
 w.btn.setAttribute('aria-expanded','false');w.wrap.classList.remove('open');w.menu.hidden=true;
}
function initPeriodPicker(){
 const btn=$('periodPickerBtn'),menu=$('periodPickerMenu'),grid=$('periodGrid'),noEarly=$('periodNoEarlyBtn'),clearBtn=$('periodClearBtn');
 if(!btn||!menu||!grid||!btn.addEventListener||!document.addEventListener||typeof document.createElement!=='function')return;
 grid.replaceChildren();
 for(let p=1;p<=13;p++){
  const cell=document.createElement('button');
  cell.type='button';cell.className='periodCellBtn';cell.setAttribute('data-period',String(p));
  cell.textContent=String(p);cell.setAttribute('aria-pressed','false');
  cell.onclick=ev=>{
   ev.stopPropagation();
   if(selectedPeriods.has(p))selectedPeriods.delete(p);else selectedPeriods.add(p);
   syncPeriodFilterValue();catalogPage=0;renderCourses();
  };
  grid.appendChild(cell);
 }
 const close=()=>{menu.hidden=true;btn.setAttribute('aria-expanded','false');btn.closest?.('.periodPicker')?.classList.remove('open');};
 const position=()=>{
  const rect=btn.getBoundingClientRect?.();
  if(!rect)return;
  menu.hidden=false;
  const vw=window.innerWidth||1280,vh=window.innerHeight||800;
  const mw=menu.offsetWidth||256,mh=menu.offsetHeight||210;
  const openUp=(vh-rect.bottom-10)<mh&&rect.top>mh;
  menu.style.left=Math.round(Math.max(8,Math.min(vw-mw-8,rect.left)))+'px';
  menu.style.top=Math.round(openUp?Math.max(8,rect.top-mh-6):Math.min(vh-mh-8,rect.bottom+6))+'px';
 };
 btn.onclick=ev=>{
  ev.stopPropagation();
  closeActiveSelect();closeActiveTimePicker();
  if(!menu.hidden){close();return;}
  syncPeriodPicker();
  if(menu.parentNode!==document.body)document.body.appendChild(menu);
  btn.setAttribute('aria-expanded','true');
  btn.closest?.('.periodPicker')?.classList.add('open');
  position();
 };
 if(noEarly)noEarly.onclick=ev=>{
  ev.stopPropagation();periodExcludeEarly=!periodExcludeEarly;
  syncPeriodFilterValue();catalogPage=0;renderCourses();
 };
 if(clearBtn)clearBtn.onclick=ev=>{
  ev.stopPropagation();periodExcludeEarly=false;selectedPeriods.clear();
  syncPeriodFilterValue();catalogPage=0;renderCourses();
 };
 document.addEventListener('click',ev=>{
  if(menu.hidden)return;
  if(!menu.contains(ev.target)&&!btn.contains(ev.target))close();
 });
 document.addEventListener('keydown',ev=>{if(ev.key==='Escape'&&!menu.hidden)close();});
 window.addEventListener?.('resize',close);
 window.addEventListener?.('scroll',close,true);
 syncPeriodPicker();
}
function initTimePickers(){
 if(typeof document==='undefined'||!document.addEventListener)return;
 const mins=['00','05','10','15','20','25','30','35','40','45','50','55'];
 for(const id of ['quietHoursStart','quietHoursEnd']){
  const input=$(id);
  if(!input||input.dataset?.uiEnhanced||typeof input.getBoundingClientRect!=='function')continue;
  input.dataset.uiEnhanced='1';
  const wrap=document.createElement('span');wrap.className='uiTimePicker';
  input.parentNode?.insertBefore(wrap,input);wrap.appendChild(input);
  input.classList.add('uiTimeNative');input.tabIndex=-1;
  const btn=document.createElement('button');btn.type='button';btn.className='uiTimeBtn';
  btn.setAttribute('aria-haspopup','dialog');btn.setAttribute('aria-expanded','false');
  btn.setAttribute('aria-label',input.getAttribute('aria-label')||'时间');
  const val=document.createElement('span');val.className='uiTimeVal';val.setAttribute('data-no-translate','');
  const ico=document.createElement('span');ico.className='uiTimeIcon';ico.setAttribute('aria-hidden','true');
  ico.innerHTML='<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><circle cx="8" cy="8" r="6"/><path d="M8 4.8V8l2.2 1.5"/></svg>';
  btn.appendChild(val);btn.appendChild(ico);wrap.appendChild(btn);
  const menu=document.createElement('div');menu.className='uiTimeMenu';menu.setAttribute('data-no-translate','');menu.hidden=true;
  const cols=document.createElement('div');cols.className='uiTimeCols';
  const hCol=document.createElement('div');hCol.className='uiTimeCol';
  const mCol=document.createElement('div');mCol.className='uiTimeCol';
  const parse=()=>{const [h,m]=String(input.value||'00:00').split(':');return [String(h||'00').padStart(2,'0'),String(m||'00').padStart(2,'0')];};
  const applyVal=(h,m)=>{
   const next=h+':'+m;
   const changed=input.value!==next;
   input.value=next;sync();
   if(changed)input.onchange?.({target:input});
  };
  const build=()=>{
   const [curH,curM]=parse();
   hCol.replaceChildren();mCol.replaceChildren();
   for(let h=0;h<24;h++){
    const hs=String(h).padStart(2,'0');
    const b=document.createElement('button');b.type='button';b.className='uiTimeItem';b.textContent=hs;
    b.setAttribute('aria-selected',String(hs===curH));
    b.onclick=ev=>{ev.stopPropagation();applyVal(hs,parse()[1]);build();};
    hCol.appendChild(b);
   }
   for(const ms of mins){
    const b=document.createElement('button');b.type='button';b.className='uiTimeItem';b.textContent=ms;
    b.setAttribute('aria-selected',String(ms===curM));
    b.onclick=ev=>{ev.stopPropagation();applyVal(parse()[0],ms);closeActiveTimePicker();};
    mCol.appendChild(b);
   }
   requestAnimationFrame(()=>{
    hCol.querySelector('[aria-selected="true"]')?.scrollIntoView?.({block:'center'});
    mCol.querySelector('[aria-selected="true"]')?.scrollIntoView?.({block:'center'});
   });
  };
  const header=document.createElement('div');header.className='uiTimeHead';
  header.innerHTML='<span>时</span><span>分</span>';
  cols.appendChild(hCol);cols.appendChild(mCol);
  menu.appendChild(header);menu.appendChild(cols);
  const sync=()=>{val.textContent=parse().join(':');};
  const position=()=>{
   const host=input.closest?.('dialog[open]')||document.body;
   if(menu.parentNode!==host)host.appendChild(menu);
   const rect=btn.getBoundingClientRect();
   menu.hidden=false;
   const mw=menu.offsetWidth||164,mh=menu.offsetHeight||236;
   const vw=window.innerWidth||1280,vh=window.innerHeight||800;
   const openUp=(vh-rect.bottom-10)<mh&&rect.top>mh;
   menu.style.left=Math.round(Math.max(8,Math.min(vw-mw-8,rect.left)))+'px';
   menu.style.top=Math.round(openUp?Math.max(8,rect.top-mh-6):Math.min(vh-mh-8,rect.bottom+6))+'px';
  };
  const widget={input,wrap,btn,menu,sync};
  btn.onclick=ev=>{
   ev.stopPropagation();closeActiveSelect();
   if(activeTimeWidget===widget){closeActiveTimePicker();return;}
   closeActiveTimePicker();activeTimeWidget=widget;
   btn.setAttribute('aria-expanded','true');wrap.classList.add('open');
   build();position();
  };
  customTimeWidgets.push(widget);
  sync();
 }
 document.addEventListener('click',ev=>{
  if(!activeTimeWidget)return;
  if(!activeTimeWidget.wrap.contains(ev.target)&&!activeTimeWidget.menu.contains(ev.target))closeActiveTimePicker();
 });
 document.addEventListener('keydown',ev=>{if(ev.key==='Escape'&&activeTimeWidget){ev.preventDefault();ev.stopPropagation();closeActiveTimePicker();}},true);
 window.addEventListener?.('resize',closeActiveTimePicker);
}
function initLogDrawer(){
 const drawer=$('logDrawer');
 if(!drawer||drawer.tagName!=='DETAILS'||!drawer.addEventListener)return;
 drawer.open=preference('sjtu-log-drawer-open','false')==='true';
 drawer.addEventListener('toggle',()=>{
  remember('sjtu-log-drawer-open',drawer.open);
  if(drawer.open&&state)renderEvents(state,true);
 });
}
function enhanceSelects(){
 if(typeof document==='undefined'||!document.querySelectorAll||!document.body?.appendChild||!document.addEventListener)return;
 const selects=document.querySelectorAll('select');
 for(const select of selects){
  if(select.id==='periodFilter'||select.dataset?.uiEnhanced||typeof select.getBoundingClientRect!=='function')continue;
  select.dataset.uiEnhanced='1';
  const wrap=document.createElement('span');
  wrap.className='uiSelect';
  select.parentNode?.insertBefore(wrap,select);
  wrap.appendChild(select);
  select.classList.add('uiSelectNative');
  select.tabIndex=-1;
  const noTranslate=select.hasAttribute('data-no-translate')||!!select.closest?.('[data-no-translate]');
  const btn=document.createElement('button');
  btn.type='button';
  btn.className='uiSelectBtn';
  btn.setAttribute('aria-haspopup','listbox');
  btn.setAttribute('aria-expanded','false');
  if(noTranslate)btn.setAttribute('data-no-translate','');
  const ariaLabel=select.getAttribute('aria-label');
  if(ariaLabel)btn.setAttribute('aria-label',ariaLabel);
  const labelSpan=document.createElement('span');
  labelSpan.className='uiSelectValue';
  if(noTranslate)labelSpan.setAttribute('data-no-translate','');
  const chevron=document.createElement('span');
  chevron.className='uiSelectChevron';
  chevron.setAttribute('aria-hidden','true');
  chevron.innerHTML='<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4.2 6.2 8 10l3.8-3.8"/></svg>';
  btn.appendChild(labelSpan);
  btn.appendChild(chevron);
  wrap.appendChild(btn);
  const menu=document.createElement('div');
  menu.className='uiSelectMenu';
  menu.setAttribute('role','listbox');
  if(noTranslate)menu.setAttribute('data-no-translate','');
  menu.hidden=true;
  let focusIdx=-1;
  const optionButtons=[];
  const buildOptions=()=>{
   optionButtons.length=0;
   menu.replaceChildren();
   const opts=Array.from(select.options||[]);
   opts.forEach((opt,i)=>{
    const item=document.createElement('button');
    item.type='button';
    item.className='uiSelectOption';
    item.setAttribute('role','option');
    item.dataset.value=opt.value;
    const isSel=opt.value===select.value;
    item.setAttribute('aria-selected',String(isSel));
    const txt=document.createElement('span');
    txt.className='uiSelectOptionLabel';
    txt.textContent=opt.textContent;
    const check=document.createElement('span');
    check.className='uiSelectCheck';
    check.setAttribute('aria-hidden','true');
    check.innerHTML=isSel?'<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m3.5 8.5 3 3 6-6.5"/></svg>':'';
    item.appendChild(txt);
    item.appendChild(check);
    item.onclick=ev=>{
     ev.stopPropagation();
     const changed=select.value!==opt.value;
     select.value=opt.value;
     sync();
     closeActiveSelect();
     btn.focus();
     if(changed)select.onchange?.({target:select});
    };
    item.onmouseenter=()=>{focusIdx=i;highlight();};
    menu.appendChild(item);
    optionButtons.push(item);
   });
  };
  const highlight=()=>{
   optionButtons.forEach((b,i)=>b.classList.toggle('isFocused',i===focusIdx));
  };
  const sync=()=>{
   const selOpt=select.options?.[select.selectedIndex];
   labelSpan.textContent=selOpt?selOpt.textContent:'';
   btn.disabled=!!select.disabled;
   wrap.classList.toggle('isDisabled',!!select.disabled);
   const currentLabel=select.getAttribute('aria-label');
   if(currentLabel)btn.setAttribute('aria-label',currentLabel);
   if(!menu.hidden)buildOptions();
  };
  const positionMenu=()=>{
   const host=select.closest?.('dialog[open]')||document.body;
   if(menu.parentNode!==host)host.appendChild(menu);
   const rect=btn.getBoundingClientRect();
   const minW=Math.max(rect.width,138);
   menu.style.minWidth=Math.round(minW)+'px';
   menu.style.left='0px';menu.style.top='0px';
   menu.hidden=false;
   const menuH=menu.offsetHeight||200;
   const menuW=menu.offsetWidth||minW;
   const vw=window.innerWidth||1280,vh=window.innerHeight||800;
   const spaceBelow=vh-rect.bottom-10;
   const openUp=spaceBelow<menuH&&rect.top-10>spaceBelow;
   const top=openUp?Math.max(8,rect.top-menuH-6):Math.min(vh-menuH-8,rect.bottom+6);
   const left=Math.max(8,Math.min(vw-menuW-8,rect.left));
   menu.style.left=Math.round(left)+'px';
   menu.style.top=Math.round(top)+'px';
   menu.classList.toggle('openUp',openUp);
  };
  const openMenu=()=>{
   if(select.disabled)return;
   if(activeSelectWidget&&activeSelectWidget!==widget)closeActiveSelect();
   buildOptions();
   activeSelectWidget=widget;
   btn.setAttribute('aria-expanded','true');
   wrap.classList.add('open');
   focusIdx=Math.max(0,select.selectedIndex||0);
   positionMenu();
   highlight();
   optionButtons[focusIdx]?.scrollIntoView?.({block:'nearest'});
  };
  btn.onclick=ev=>{
   ev.stopPropagation();
   if(activeSelectWidget===widget)closeActiveSelect();
   else openMenu();
  };
  btn.onkeydown=ev=>{
   if(['ArrowDown','ArrowUp','Enter',' '].includes(ev.key)){
    ev.preventDefault();
    if(activeSelectWidget!==widget){openMenu();return;}
    if(ev.key==='ArrowDown'){focusIdx=Math.min(optionButtons.length-1,focusIdx+1);highlight();optionButtons[focusIdx]?.scrollIntoView?.({block:'nearest'});}
    else if(ev.key==='ArrowUp'){focusIdx=Math.max(0,focusIdx-1);highlight();optionButtons[focusIdx]?.scrollIntoView?.({block:'nearest'});}
    else if(ev.key==='Enter'||ev.key===' '){optionButtons[focusIdx]?.click();}
   }else if(ev.key==='Escape'&&activeSelectWidget===widget){
    ev.preventDefault();ev.stopPropagation();closeActiveSelect();
   }
  };
  const widget={select,wrap,btn,menu,sync};
  customSelectWidgets.push(widget);
  sync();
 }
 document.addEventListener('click',ev=>{
  if(!activeSelectWidget)return;
  if(!activeSelectWidget.wrap.contains(ev.target)&&!activeSelectWidget.menu.contains(ev.target))closeActiveSelect();
 });
 document.addEventListener('keydown',ev=>{
  if(ev.key==='Escape'&&activeSelectWidget){ev.preventDefault();ev.stopPropagation();const b=activeSelectWidget.btn;closeActiveSelect();b.focus();}
 },true);
 window.addEventListener?.('resize',closeActiveSelect);
 window.addEventListener?.('scroll',closeActiveSelect,true);
}
function initPlatformShortcuts(){
 const mac=/Mac|iPhone|iPad|iPod/i.test(globalThis.navigator?.platform||globalThis.navigator?.userAgent||'');
 if(mac)return;
 for(const el of document.querySelectorAll?.('.shortcutKey')||[]){
  if(el.textContent?.includes('⌘'))el.textContent=el.textContent.replaceAll('⌘','Ctrl+');
 }
}
initPlatformShortcuts();
initLogDrawer();
enhanceSelects();
syncCustomSelects();
initPeriodPicker();
initTimePickers();
globalThis.sjtuDashboardReady=true;
