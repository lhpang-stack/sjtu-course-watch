"use strict";
const $ = id => document.getElementById(id);
let state=null,failures=0,lastConnection=null,quitting=false,volumeEditing=false;
let confirmPendingEvent=null,dialogEvent=null,stateGeneration=0,refreshRequest=0,activeRefresh=null;
let startPending=false,catalogPending=false,catalogPage=0,lastTargetsKey=null,lastContextKey=null;
let categoryRenderKey=null,courseRenderKey=null,categoryOptionsKey=null;
const chosenCategories=new Set(),chosenClasses=new Set(),openDetails=new Set(),choiceControls=new Map();
const PAGE_SIZE=40;
const LOGIN_RECOVERY='在浏览器扩展中点击“查看专用选课页”，完成登录后点击“登录后恢复监测页”，再回到这里重新读取目录。';
const browserAlarm=new Audio('/assets/alarm.wav');browserAlarm.loop=true;browserAlarm.preload='none';
let audioReady=false,audioStarting=false,audioFailure='',localSilencedAlarm=null;
const time=v=>v?new Date(v*1000).toLocaleTimeString('zh-CN',{hour12:false}):'—';
const display=v=>Array.isArray(v)?v.join('、'):v===null||v===undefined?'':String(v);
function text(parent,tag,content,cls){const el=document.createElement(tag);el.textContent=content;if(cls)el.className=cls;parent.appendChild(el);return el;}
function pauseBrowserSound(){browserAlarm.pause();}
async function playBrowserSound(){
 if(audioStarting||!browserAlarm.paused)return;
 audioStarting=true;browserAlarm.volume=Number($('volume').value)/100;
 try{await browserAlarm.play();audioReady=true;audioFailure='';}catch{audioReady=false;audioFailure='浏览器暂不能播放声音，请点击测试启用。';}finally{audioStarting=false;}
}
function syncBrowserSound(alarm,offline=false){
 if(!volumeEditing)browserAlarm.volume=Number(state?.alarmSettings?.volumePercent??85)/100;
 const wanted=alarm.active&&localSilencedAlarm!==alarm.at&&(offline?Number($('volume').value)>0:alarm.sounding!==false);
 if(wanted&&(alarm.soundError||offline)&&audioReady)playBrowserSound();else if(!wanted||(!alarm.soundError&&!offline))pauseBrowserSound();
 $('audioStatus').textContent=audioFailure||(!browserAlarm.paused?'浏览器备用铃声正在响铃':audioReady?'浏览器备用铃声已启用，请保持此观察台打开。':'点击测试，同时启用浏览器备用铃声。');
}
function isCourseAlarm(alarm){return alarm?.kind==='availability'||alarm?.kind==='course_available';}
function stopAlarm(){if(state?.alarm?.active)return confirmRefresh();localSilencedAlarm=state?.alarm?.at??null;pauseBrowserSound();$('audioStatus').textContent='本页试听已停止。';return Promise.resolve(null);}
function testAlarm(){if(state?.alarm?.active&&state.alarm.kind!=='test'){playBrowserSound();return;}localSilencedAlarm=null;playBrowserSound();return act('test-alarm');}
function armFutureSoundQuietly(at){
 if(audioReady||audioStarting)return;
 audioStarting=true;browserAlarm.volume=0;
 browserAlarm.play().then(()=>{audioReady=true;audioFailure='';},()=>{audioReady=false;audioFailure='请点击测试启用后续铃声。';}).finally(()=>{
  pauseBrowserSound();browserAlarm.volume=Number($('volume').value)/100;audioStarting=false;
  if(!quitting&&state?.alarm?.active&&state.alarm.at!==at)syncBrowserSound(state.alarm);
 });
}
function alarmKey(alarm){return alarm?.eventId||String(alarm?.at??'');}
function availability(row){return row.displayState==='numeric'&&Number.isFinite(row.selection)&&Number.isFinite(row.capacity)&&row.selection>=0&&row.capacity>row.selection;}
function renderRefreshDialog(alarm){
 const dialog=$('refreshDialog'),show=alarm.active&&(isCourseAlarm(alarm)||alarm.kind==='test');
 if(!show){if(dialog.open)dialog.close();dialogEvent=null;return;}
 const key=alarmKey(alarm),isTest=alarm.kind==='test';
 if(dialogEvent!==key){$('confirmStatus').textContent='';dialogEvent=key;}
 $('refreshDialogKind').textContent=isTest?'弹窗与铃声测试':'目标课程提醒';
 $('refreshDialogTitle').textContent=isTest?'这是一次测试提醒':'目标教学班已显示未满';
 $('refreshDialogMessage').textContent=isTest?'检查弹窗是否醒目、铃声是否清晰。确认后停止本次测试。':alarm.message||'选课页已显示可用名额，请前往学校页面查看并自行选课。';
 $('confirmExplanation').textContent=isTest?'本次为测试提醒，确认不会改变监测目标或运行状态。':'本轮已停止继续查询。确认后停止响铃、关闭弹窗并清空本次选择。再次监测时，请重新选择目标并开始。';
 $('confirmRefresh').textContent=confirmPendingEvent===key?'正在确认…':isTest?'确认收到，停止测试':'确认收到，停止监测';
 $('confirmRefresh').disabled=confirmPendingEvent===key;
 $('refreshEvidence').replaceChildren();
 const event=(state.events||[]).find(e=>e.id===alarm.eventId)||{};
 for(const row of (alarm.courses||event.courses||[]).slice(0,12)){
  text($('refreshEvidence'),'li',[row.name||row.code||'目标教学班',display(row.teachers)||'老师待确认',display(row.schedule)||row.className||'时间待确认',Number.isFinite(row.selection)&&Number.isFinite(row.capacity)?row.selection+' / '+row.capacity+' 人':'已显示未满'].join(' · '));
 }
 dialog.classList.toggle('test',isTest);
 if(!dialog.open){dialog.showModal();$('confirmRefresh').focus();}
}
async function confirmRefresh(){
 const alarm=state?.alarm||{},key=alarmKey(alarm);
 if(!alarm.active||confirmPendingEvent===key)return;
 localSilencedAlarm=alarm.at;pauseBrowserSound();armFutureSoundQuietly(alarm.at);confirmPendingEvent=key;
 $('confirmRefresh').disabled=true;$('confirmStatus').textContent='本页已停声，正在确认关闭…';
 const result=await act('ack',alarm.kind==='test'?{}:alarm.eventId?{eventId:alarm.eventId}:{});
 if(confirmPendingEvent===key)confirmPendingEvent=null;
 if(quitting)return;
 if(!result&&alarmKey(state?.alarm)===key&&state?.alarm?.active){$('confirmStatus').textContent='本页已停声，但确认尚未成功。本机铃声可能仍在播放，请重试确认。';$('confirmRefresh').disabled=false;$('confirmRefresh').textContent='重试确认';}
 else if(state)renderRefreshDialog(state.alarm||{});
}
function busy(){return !!(state?.running||['catalog','monitor','alert'].includes(state?.activity)||state?.alarm?.active||startPending||catalogPending);}
function catalogReady(){return state?.catalog?.status==='complete'&&(state.catalog.courses||[]).every(c=>c.detailsComplete===true);}
function editable(){return catalogReady()&&!busy();}
function targetPayload(){return {categoryIds:[...chosenCategories],classIds:[...chosenClasses]};}
function selected(row){return chosenClasses.has(row.id)||(row.categoryIds||[]).some(id=>chosenCategories.has(id));}
function resolvedRows(){return (state?.catalog?.courses||[]).filter(selected);}
function clearDraft(){chosenCategories.clear();chosenClasses.clear();categoryRenderKey=null;courseRenderKey=null;}
function syncDraft(s){
 const targets=s.targets||{},key=JSON.stringify([...(targets.categoryIds||[])].sort())+'|'+JSON.stringify([...(targets.classIds||[])].sort()),context=s.catalog?.context?.key||null;
 if(key!==lastTargetsKey||context!==lastContextKey){clearDraft();for(const id of targets.categoryIds||[])chosenCategories.add(id);for(const id of targets.classIds||[])chosenClasses.add(id);lastTargetsKey=key;lastContextKey=context;}
 // A refreshed directory may remove classes while retaining the same account.
 const cats=new Set((s.catalog?.categories||[]).map(c=>c.id)),classes=new Set((s.catalog?.courses||[]).map(c=>c.id));
 for(const id of chosenCategories)if(!cats.has(id))chosenCategories.delete(id);
 for(const id of chosenClasses)if(!classes.has(id))chosenClasses.delete(id);
}
function renderTargetSummary(){
 const count=resolvedRows().length,ready=state?.connected&&state?.compatible,valid=state?.session?.status==='valid';
 $('armed').textContent=count+' 个';
 $('coverageDetail').textContent=chosenCategories.size+' 个类别 + '+chosenClasses.size+' 个单选教学班 · 自动去重';
 $('targetSummary').textContent=count?'已选择 '+count+' 个教学班':'尚未选择监测对象';
 $('targetHint').textContent=state?.activity==='alert'?'等待确认提醒；确认后请重新选择目标。':state?.alarm?.active?'请先确认并关闭当前提醒，再继续设置。':!catalogReady()?'完整读取课程目录后，勾选类别或教学班。':state?.running?'正在读取本轮目标；停止后可以修改选择。':!valid?'请先确认学校登录并更新课程目录。':count?'若开始时目标已显示未满，也会立即提醒。':'勾选左侧类别，或逐个选择老师与上课时间。';
 $('start').disabled=!ready||!valid||!catalogReady()||busy()||!count;
 $('start').textContent=startPending?'正在开始…':state?.running?'正在监测':'开始监测';
 $('stop').disabled=!state?.running||startPending;
 $('clearSelection').disabled=!editable()||!count;
}
function renderCategories(){
 const categories=state?.catalog?.categories||[],rows=state?.catalog?.courses||[],canEdit=editable();
 const counts=new Map();for(const row of rows)for(const id of row.categoryIds||[])counts.set(id,(counts.get(id)||0)+1);
 const key=JSON.stringify([categories,[...counts],[...chosenCategories],canEdit]);
 if(key!==categoryRenderKey){
  categoryRenderKey=key;$('categories').replaceChildren();
  for(const category of categories){
   const label=text($('categories'),'label','','categoryChoice'+(chosenCategories.has(category.id)?' selected':'')+(!canEdit?' disabled':''));
   const check=document.createElement('input');check.type='checkbox';check.checked=chosenCategories.has(category.id);check.disabled=!canEdit;label.appendChild(check);choiceControls.set('category:'+category.id,check);
   const title=text(label,'span',category.label||'未命名类别','categoryLabel');text(title,'small',(counts.get(category.id)||0)+' 个教学班'+(category.complete?'':' · 读取中'));
   check.onchange=()=>{if(!editable())return;if(check.checked)chosenCategories.add(category.id);else chosenCategories.delete(category.id);renderCatalog();choiceControls.get('category:'+category.id)?.focus();};
  }
  if(!categories.length)text($('categories'),'p','读取后自动显示你可见的课程类别。','subtle');
 }
 const optionsKey=JSON.stringify(categories.map(c=>[c.id,c.label]));
 if(optionsKey!==categoryOptionsKey){categoryOptionsKey=optionsKey;const old=$('browseCategory').value;$('browseCategory').replaceChildren();const all=text($('browseCategory'),'option','所有类别');all.value='';for(const c of categories){const option=text($('browseCategory'),'option',c.label);option.value=c.id;}$('browseCategory').value=categories.some(c=>c.id===old)?old:'';}
}
function renderCourses(){
 const rows=state?.catalog?.courses||[],query=$('filter').value.trim().toLowerCase(),category=$('browseCategory').value,canEdit=editable();
 const filtered=rows.filter(row=>(!category||(row.categoryIds||[]).includes(category))&&[row.name,row.code,row.className,display(row.teachers),display(row.schedule),...(row.categoryLabels||[])].join(' ').toLowerCase().includes(query));
 const pages=Math.max(1,Math.ceil(filtered.length/PAGE_SIZE));catalogPage=Math.min(catalogPage,pages-1);
 const pageRows=filtered.slice(catalogPage*PAGE_SIZE,(catalogPage+1)*PAGE_SIZE);
 const latest=new Map((state?.observations||[]).map(row=>[row.id,row]));
 const key=JSON.stringify([pageRows,pageRows.map(row=>latest.get(row.id)),targetPayload(),canEdit,query,category,catalogPage]);
 if(key!==courseRenderKey){
  courseRenderKey=key;$('courses').replaceChildren();
  for(const row of pageRows){
   const included=(row.categoryIds||[]).some(id=>chosenCategories.has(id)),checked=selected(row),article=text($('courses'),'article','','courseCard'+(checked?' selected':''));
   const label=text(article,'label','','courseMain'),check=document.createElement('input');check.type='checkbox';check.checked=checked;check.disabled=!canEdit||included||row.detailsComplete!==true;label.appendChild(check);choiceControls.set('class:'+row.id,check);
   check.onchange=()=>{if(!editable()||included)return;if(check.checked)chosenClasses.add(row.id);else chosenClasses.delete(row.id);renderCatalog();choiceControls.get('class:'+row.id)?.focus();};
   const reading=latest.get(row.id)||row,prefix=latest.has(row.id)?'最近：':'目录时：';
   const content=text(label,'div','','courseContent'),top=text(content,'div','','courseTop');text(top,'span',row.name||row.code||'课程名称待确认','courseName');text(top,'span',reading.displayState==='full'?prefix+'已满':availability(reading)?prefix+reading.selection+' / '+reading.capacity:'人数待确认','courseState'+(reading.displayState==='full'?' full':availability(reading)?' available':''));
   const identity=text(content,'div','','teacherTime');text(identity,'span',display(row.teachers)||'任课老师待确认');text(identity,'span',display(row.schedule)||'上课时间待确认');
   text(content,'div',[row.code,...(row.categoryLabels||[]),display(row.campus)].filter(Boolean).join(' · '),'courseCode');
   if(included)text(content,'div',chosenClasses.has(row.id)?'类别已包含 · 也已单独选择':'已包含在勾选的类别中','includedNote');
   const details=text(article,'details','','courseDetails');details.open=openDetails.has(row.id);details.ontoggle=()=>{if(details.open)openDetails.add(row.id);else openDetails.delete(row.id);};text(details,'summary','查看教学班详情');const dl=text(details,'dl','','detailGrid');
   const fields=[['教学班',row.className],['任课老师',display(row.teachers)],['上课时间',display(row.schedule)],['上课地点',display(row.location)],['开课学院',row.department],['校区',row.campus],['学分',row.credits],['授课语言',row.teachingLanguage],['课程性质',row.courseType],['备注',row.notes],['目录读取时间',time(row.observedAt)],...(latest.has(row.id)?[['本轮人数读取',time(reading.selectionAt)]]:[])];
   const known=new Set();for(const [name,val] of [...fields,...Object.entries(row.detailFields||{})]){if(known.has(name)||val===null||val===undefined||val==='')continue;known.add(name);text(dl,'dt',name);text(dl,'dd',display(val));}
   if(!row.detailsComplete)text(content,'div','详情尚未完整读取','includedNote');
  }
  if(!filtered.length)text($('courses'),'div',query||category?'没有匹配的教学班，请换一个关键词或类别。':state?.catalog?.status==='syncing'?'正在从学校页面读取课程。每批读取完成后会显示在这里。':'这里将列出你可见的课程与教学班。先点击“读取 / 更新课程目录”。','emptyState');
 }
 $('shown').textContent=filtered.length+' 个教学班';$('pageLabel').textContent=(catalogPage+1)+' / '+pages+' 页';$('previousPage').disabled=catalogPage===0;$('nextPage').disabled=catalogPage>=pages-1;
}
function renderCatalog(){
 const catalog=state?.catalog||{},categories=catalog.categories||[],courses=catalog.courses||[],complete=categories.filter(c=>c.complete).length;
 const labels={empty:'尚未读取',syncing:'正在读取',partial:'目录尚不完整',complete:'目录已就绪',error:'读取遇到问题'};
 $('catalogStatus').textContent=labels[catalog.status]||'尚未读取';$('catalogStatus').className='pill '+(catalogReady()?'good':['error','partial'].includes(catalog.status)?'bad':'');
 $('catalogSummary').textContent=categories.length?'已读取 '+courses.length+' 个教学班 · '+complete+' / '+categories.length+' 个类别完成'+(catalog.updatedAt?' · '+time(catalog.updatedAt)+' 更新':''):'先连接学校，再读取个人课程。';
 $('catalogError').hidden=!catalog.error;$('catalogError').textContent=typeof catalog.error==='string'?catalog.error:catalog.error?.message||'';
 $('syncCatalog').disabled=!state?.connected||!state?.compatible||busy()||catalogPending;
 $('cancelCatalog').hidden=state?.activity!=='catalog';$('cancelCatalog').disabled=catalogPending;
 renderCategories();renderCourses();renderTargetSummary();
}
const scanSteps={category:'切换课程类别',reset:'准备查询条件',query:'查询课程',details:'读取教学班详情',more:'加载更多课程',publish:'接收课程读数',finish:'本轮收尾'};
function renderScanStatus(s,ready){
 const error=s.lastError,message=typeof error==='string'?error:error?.message||'查询遇到异常',recovery=s.recovery||{};
 const resumed=error&&recovery.errorAt===error.at&&recovery.readingResumedAt>=error.at;
 let status='准备就绪',detail='选择监测对象后，点击开始。';
 if(!ready){status=s.running?'连接中断':'等待连接';detail=s.connected?'请在 Chrome 扩展管理页重新加载选课助手。':'请先连接浏览器组件。';}
 else if(s.session?.status==='context_changed'){status='需要更新课程目录';detail=s.session?.message||'账号或选课轮次已变化，请重新读取个人课程目录。';}
 else if(s.authPaused||s.session?.status==='expired'){status='等待重新登录';detail=(s.session?.message||message)+' '+LOGIN_RECOVERY;}
 else if(s.activity==='alert'){status='等待确认提醒';detail='已停止继续查询，请确认提醒后重新选择目标。';}
 else if(s.activity==='catalog'){
  if(error){status=resumed?'已恢复读取':s.pending?'正在重试目录':'等待重试目录';detail=resumed?'已恢复读取课程目录，正在等待本轮收尾。':message;}
  else{status='读取课程目录';detail='正在按类别读取教学班和详情，全部完成后可以开始监测。';}
 }
 else if(s.running){
  if(error){status=resumed?'已恢复读取':s.pending?'正在重试':'等待重试';detail=resumed?'已重新收到有效人数，正在等待本轮收尾。上次异常：'+message:message;}
  else{status='监测中';detail=recovery.completedAt&&Date.now()/1000-recovery.completedAt<60?'已恢复正常扫描，继续检查目标教学班。':'仅检查已选目标，发现显示未满即提醒。';}
 }else if(s.catalog?.error){status='目录读取已停止';detail=typeof s.catalog.error==='string'?s.catalog.error:s.catalog.error.message||'请重新读取个人课程目录。';}
 else if(error){status='已暂停';detail='本轮已暂停。上次异常：'+message;}
 else if(!catalogReady()){status='等待课程目录';detail='读取完整目录后，再选择类别或教学班。';}
 else if(s.session?.status!=='valid'){status='等待登录确认';detail='已保留本机课程目录；请读取 / 更新目录，确认本次学校登录。';}
 $('status').textContent=status;$('statusDetail').textContent=detail;
 const pending=s.pending,step=pending?.scanStatus;
 if(pending){const parts=[step?.category,scanSteps[step?.step],Number.isFinite(pending.elapsedSeconds)?'已用 '+Math.floor(pending.elapsedSeconds)+' 秒':'','已收到 '+(pending.accepted_rows||0)+' 条课程读数'];$('sampleState').textContent=parts.filter(Boolean).join(' · ');}
 else $('sampleState').textContent=(s.running||s.activity==='catalog')&&s.retryInSeconds>0?'距下轮查询约 '+Math.ceil(s.retryInSeconds)+' 秒':'';
 const cycle=s.lastCycle,outcomes={complete:'正常完成',partial:'分批完成，剩余页面下轮继续',failed:'异常结束',cancelled:'已取消'};
 $('cycleDetail').textContent=cycle?'最近一轮 '+time(cycle.at)+' · '+(outcomes[cycle.outcome]||'已结束')+' · 收到 '+(cycle.acceptedRows||0)+' 条读数 · 耗时 '+Math.round(cycle.durationSeconds||0)+' 秒':'';
}
function renderSession(s){
 const session=s.session||{},labels={unknown:'尚未检查',valid:'最近确认登录有效',expired:'登录已失效',context_changed:'账号或选课轮次已变化'};
 $('sessionStatus').textContent=labels[session.status]||'尚未检查';$('sessionMessage').textContent=[session.message||'读取目录时检查学校登录。',session.checkedAt?'最近检查 '+time(session.checkedAt):'',session.status==='expired'?LOGIN_RECOVERY:''].filter(Boolean).join(' · ');
 const context=s.catalog?.context||{};$('contextLabel').textContent=[context.accountLabel,context.term,context.round].filter(Boolean).join(' · ');
 $('stepConnect').classList.toggle('done',s.connected&&s.compatible);$('stepCatalog').classList.toggle('done',catalogReady());$('stepCatalog').classList.toggle('current',s.activity==='catalog');$('stepMonitor').classList.toggle('current',s.running||s.activity==='alert');
}
function render(s){
 stateGeneration++;state=s;failures=0;document.body.classList.remove('offline');const ready=s.connected&&s.compatible;
 $('bridge').textContent=ready?'浏览器已连接':s.connected?'请重新加载连接组件':'浏览器未连接';$('bridge').className='pill '+(ready?'good':'bad');if(lastConnection!==ready){$('setup').open=!ready;lastConnection=ready;}
 syncDraft(s);renderScanStatus(s,ready);renderSession(s);renderCatalog();
 $('storageError').hidden=!s.storageError;$('storageError').textContent=s.storageError||'';
 $('last').textContent=time(s.lastSuccess);$('cadence').textContent='每轮结束后等待 '+(s.config?.intervalSeconds??15)+' 秒';
 $('token').value=s.token||'';$('extensionPath').textContent=s.extensionPath||'等待本机程序提供路径';$('selectionLink').href=s.config?.selectionUrl||'https://i.sjtu.edu.cn/';if(document.activeElement!==$('interval'))$('interval').value=s.config?.intervalSeconds??15;
 $('interval').disabled=busy();$('settings').querySelector('button').disabled=busy();
 const scope=s.scope||{};$('scope').textContent='最近读取：'+((scope.categories||[]).join('、')||'尚无')+' · 本轮 '+(scope.rowsSeen||0)+' 个教学班'+(scope.partial?' · 继续分批读取':'');
 const alarm=s.alarm||{};
 if(!volumeEditing){$('volume').value=s.alarmSettings?.volumePercent??85;$('volumeLabel').textContent=$('volume').value+'%';}
 $('stopSound').disabled=false;$('testSound').disabled=false;
 $('soundError').hidden=!alarm.soundError;$('soundError').textContent=alarm.soundError?(alarm.soundError+(audioReady?' 已启用浏览器备用声音，请保持观察台打开。':' 请点击“测试弹窗与铃声”启用备用声音。')):'';
 syncBrowserSound(alarm);renderRefreshDialog(alarm);
 $('ack').textContent=isCourseAlarm(alarm)?'确认收到，停止监测':'确认收到，停止提醒';$('alarm').hidden=!alarm.active;$('alarm').classList.toggle('test',alarm.kind==='test');$('alarmKind').textContent=alarm.kind==='test'?'测试提醒':isCourseAlarm(alarm)?'目标课程提醒':'请检查监测状态';$('alarmTitle').textContent=alarm.title||'监测提醒';$('alarmMessage').textContent=alarm.message||'';document.title=alarm.active?'【提醒】'+(alarm.title||'交大选课助手'):'交大选课助手';
 $('events').replaceChildren();for(const e of [...(s.events||[])].reverse().slice(0,30)){const li=text($('events'),'li','');text(li,'time',time(e.at||e.timestamp));text(li,'div',e.title||e.message||e.type||e.kind||'运行事件');if(e.title&&e.message)text(li,'div',e.message);if(e.occurrences>1)text(li,'div','累计 '+e.occurrences+' 次 · 最近 '+time(e.lastAt||e.at),'confirmedNote');if(e.recoveredAt)text(li,'div','已恢复 · '+time(e.recoveredAt),'confirmedNote');if(e.acknowledgedAt)text(li,'div','已确认 · '+time(e.acknowledgedAt),'confirmedNote');}if(!s.events?.length)text($('events'),'li','还没有记录');
}
async function refresh(force=false){
 if(quitting)return;if(activeRefresh&&!force)return;if(activeRefresh)activeRefresh.controller.abort();
 const request=++refreshRequest,generation=stateGeneration,controller=new AbortController(),pending={controller,request};activeRefresh=pending;
 const timeout=setTimeout(()=>controller.abort(),8000);
 try{const r=await fetch('/api/state',{cache:'no-store',signal:controller.signal});if(!r.ok)throw Error('本机程序响应异常');const snapshot=await r.json();if(quitting||request!==refreshRequest||generation!==stateGeneration)return;render(snapshot);}
 catch(e){if(quitting||request!==refreshRequest||generation!==stateGeneration)return;failures++;if(state?.alarm)syncBrowserSound(state.alarm,true);document.body.classList.add('offline');$('bridge').textContent='本机程序未连接';$('bridge').className='pill bad';$('status').textContent='监测状态待确认';$('statusDetail').textContent='暂时无法读取本机状态，正在自动重试。';$('start').disabled=true;$('syncCatalog').disabled=true;if(failures===3){$('alarm').hidden=false;$('alarmTitle').textContent='本机程序连接中断';$('alarmMessage').textContent='当前无法确认监测仍在运行，请检查本机程序是否已关闭。';$('alarmKind').textContent='连接故障';}}
 finally{clearTimeout(timeout);if(activeRefresh===pending)activeRefresh=null;}
}
async function act(path,data={}){
 if(quitting||!state?.token)return null;
 const generation=stateGeneration,controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),8000);
 try{
  $('actionStatus').textContent='处理中…';const r=await fetch('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-Watch-Token':state.token},body:JSON.stringify(data),signal:controller.signal});const result=await r.json();
  if(quitting)return null;if(!r.ok||result.error)throw Error(result.error||result.message||'操作失败');clearTimeout(timeout);
  const messages={'test-alarm':'已触发测试提醒',ack:'已确认关闭提醒',start:'本轮监测已开始',stop:'本轮监测已停止','catalog/sync':'已开始读取个人课程目录','catalog/cancel':'已停止读取，未完成的目录暂不能用于监测','alarm-settings':'提示音音量已保存',config:'查询间隔已保存'};$('actionStatus').textContent=messages[path]||'已完成';
  if(result.alarm&&result.config&&(result.catalog||result.detector)&&generation===stateGeneration){
   if(path==='ack'&&isCourseAlarm(state.alarm)&&result.alarm.active===false&&alarmKey(result.alarm)===alarmKey(state.alarm))clearDraft();
   ++refreshRequest;activeRefresh?.controller.abort();render(result);
  }else{
   // Late acknowledgements may update only their matching event, never a newer alert.
   if(path==='ack'&&result.alarm?.active===false&&state.alarm?.active&&result.alarm.at===state.alarm.at&&alarmKey(result.alarm)===alarmKey(state.alarm)){
    const stopped=isCourseAlarm(state.alarm);if(stopped)clearDraft();render({...state,alarm:result.alarm,...(stopped?{running:false,activity:'idle',targets:{categoryIds:[],classIds:[],resolvedCount:0}}:{})});
   }
   await refresh(true);
  }
  return result;
 }catch(e){if(quitting)return null;$('actionStatus').textContent=controller.signal.aborted?'本机操作响应超时，请检查当前状态后重试。':e.message;return null;}
 finally{clearTimeout(timeout);}
}
async function startMonitoring(){
 if(startPending||!editable()||!resolvedRows().length||state?.session?.status!=='valid'||!state?.connected||!state?.compatible)return;
 const targets=targetPayload();startPending=true;renderTargetSummary();
 try{if(await act('targets',targets))await act('start');}finally{startPending=false;if(state&&!quitting)renderCatalog();}
}
async function syncCatalog(){
 if(catalogPending||busy()||!state?.connected||!state?.compatible)return;
 catalogPending=true;renderCatalog();try{const result=await act('catalog/sync');if(result){clearDraft();catalogPage=0;}}finally{catalogPending=false;if(state&&!quitting)renderCatalog();}
}
$('confirmRefresh').onclick=confirmRefresh;$('refreshDialog').addEventListener('cancel',event=>{event.preventDefault();$('confirmStatus').textContent='请点击确认收到，以停止响铃并关闭本轮提醒。';});
$('stepConnect').onclick=()=>{$('setup').open=true;};
$('start').onclick=startMonitoring;$('stop').onclick=()=>act('stop');$('ack').onclick=stopAlarm;$('stopSound').onclick=stopAlarm;$('testSound').onclick=testAlarm;
$('syncCatalog').onclick=syncCatalog;$('cancelCatalog').onclick=()=>act('catalog/cancel');$('clearSelection').onclick=()=>{if(editable()){clearDraft();renderCatalog();}};
$('volume').oninput=()=>{volumeEditing=true;$('volumeLabel').textContent=$('volume').value+'%';browserAlarm.volume=Number($('volume').value)/100;};$('volume').onchange=async()=>{await act('alarm-settings',{volumePercent:Number($('volume').value)});volumeEditing=false;};
$('filter').oninput=()=>{catalogPage=0;renderCourses();};$('browseCategory').onchange=()=>{catalogPage=0;renderCourses();};$('previousPage').onclick=()=>{catalogPage=Math.max(0,catalogPage-1);renderCourses();};$('nextPage').onclick=()=>{catalogPage++;renderCourses();};
$('settings').onsubmit=e=>{e.preventDefault();if(!busy())act('config',{intervalSeconds:Number($('interval').value)});};
async function copy(v){try{await navigator.clipboard.writeText(v);$('actionStatus').textContent='已复制';}catch{$('actionStatus').textContent='请手动选中并复制';}}
$('copyToken').onclick=()=>copy($('token').value);$('copyPath').onclick=()=>copy(state?.extensionPath||'extension');
$('quit').onclick=async()=>{if(!state?.token)return;try{const r=await fetch('/api/quit',{method:'POST',headers:{'Content-Type':'application/json','X-Watch-Token':state.token},body:'{}'});if(!r.ok)throw Error('退出失败');quitting=true;++stateGeneration;++refreshRequest;activeRefresh?.controller.abort();if($('refreshDialog').open)$('refreshDialog').close();document.body.classList.add('offline');pauseBrowserSound();$('alarm').hidden=true;$('status').textContent='程序已关闭';$('bridge').textContent='已退出';$('statusDetail').textContent='需要时重新打开“交大选课助手”应用。';for(const id of ['start','stop','testSound','quit','syncCatalog','cancelCatalog'])$(id).disabled=true;}catch(e){$('actionStatus').textContent=e.message;}};
refresh();setInterval(()=>refresh(),2000);
