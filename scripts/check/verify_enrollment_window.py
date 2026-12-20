"""Offline integration test for the native reader using a synthetic page."""
from pathlib import Path
import sys
from unittest.mock import patch
import json
import re
import threading
import tempfile
import time

output = Path("build/enrollment-check")
output.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(Path.cwd()/'src'))
from sjtu_course_watch.desktop import QApplication, DesktopController, DesktopWindow, QUrl, SELECTION_URL
from sjtu_course_watch.server import WatchServer
from sjtu_course_watch.desktop import WORLD
sys.path.insert(0, str(Path.cwd()/'tests'))
from test_server import SilentNotifier
from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor

class Offline(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info):
        if info.requestUrl().scheme() in ('http','https'):
            info.block(True)

app = QApplication([])
def wait(condition, seconds=8):
    end = time.monotonic()+seconds
    while time.monotonic()<end:
        app.processEvents()
        if condition():
            return
        time.sleep(.01)
    raise RuntimeError(str(controller.session))

def settle():
    end = time.monotonic()+1.3
    wait(lambda: time.monotonic()>end)

def test_cycle():
    source=Path('src/sjtu_course_watch/resources/extension/query-context.js').read_text()
    fields=set(' '.join(re.findall(r"const (?:LIST|DETAIL|EXTRA|requiredCategory) = '([^']+)'",source)).split())
    fields.remove('jg_id')
    values=dict.fromkeys(fields,'0')
    values.update(jg_id_1='0',xh_id='synthetic-account',xkmcjzxskcs='10',xxdm='10248',rlkz='1')
    inputs=''.join(f'<input type="hidden" id="{key}" value="{v}">' for key,v in values.items())
    html="""<h5>2026-2027 学年 1 学期 第三轮（选课时间：模拟）</h5>
        <a role="tab" id="tab_kklx_11" onclick="queryCourse(this,'11','round','2026','major','qualification')">公共选修课</a>"""+inputs
    # Exercise the dashboard and HTTP check path. Hold only the external
    # navigation so the last closed document remains in place while loading.
    window.dashboard.page().runJavaScript("location.hash='#monitor'")
    settle()
    dashboard_click('schoolAction', '重新检查')
    wait(lambda: controller.activity == 'session')
    assert controller.session_action == 'check'
    with patch.object(window.school, 'setUrl') as navigation:
        controller.tick()
        navigation.assert_called_once_with(QUrl(SELECTION_URL))
        settle()
        assert controller.pending and window.waiting_navigation
    window.school.setHtml(html.replace('<a role=', '<a hidden role='), QUrl(SELECTION_URL))
    settle()
    assert controller.pending and controller.session['status'] == 'checking'
    assert not controller.running and not controller.catalog.courses
    mock="""globalThis.count='30';globalThis.requestLog=[];
    document.querySelector('a[role=tab]').hidden=false;
    globalThis.fetch=async function(url) {
     globalThis.requestLog.push(url);
     if(globalThis.periodClosed)return {ok:true,status:200,text:async()=>'对不起，当前不属于选课阶段，如有需要，请与管理员联系！'};
     if(globalThis.brokenDetails&&url.includes('WithKch'))return {status:200,ok:true,text:async()=>'[]'};
     if(globalThis.unavailable)return {status:503,ok:false,headers:{get:key=>key==='Retry-After'?'725':null}};
     if(globalThis.redirected)return {type:'opaqueredirect',status:0,ok:false};
     const row={kch_id:'COURSE',jxb_id:'CLASS',kcrow:'1',kch:'TEST101',kcmc:'测试课',jxbmc:'(2026-2027-1)-TEST101-01',yxzrs:globalThis.count==='29'?29:globalThis.count,jxbxf:'2',cxbj:'0',fxbj:'0'};
     const detail={jxb_id:'CLASS',jsxx:globalThis.count==='29'?'private/新老师/教授':'private/老师/教授',sksj:globalThis.count==='29'?'周五':'周一',jxdd:globalThis.count==='29'?'新教室':'教室',kkxymc:'学院',xqumc:'校区',kcxzmc:'选修',skfsmc:'中文',jxbrl:30};
     if(globalThis.detailCount!==undefined)detail.yxzrs=globalThis.detailCount;
     const data=url.includes('PartDisplay')?JSON.stringify({flag:'1',tmpList:[row]}):url.includes('WithKch')?JSON.stringify([detail]):""" + json.dumps(inputs) + """;
     return {ok:true,status:200,text:async()=>data};
    }; true"""
    def script(js):
        result=[]
        window.school.page().runJavaScript(js,WORLD,result.append)
        wait(lambda:bool(result))
        assert result[0] is True
    script(mock)
    wait(lambda:controller.activity=='idle')
    script("requestLog.length===1 && requestLog[0].includes('YzbDisplay.html')")
    assert not controller.running and not controller.catalog.courses
    print('PASS dashboard recheck waits for fresh document and late tabs, one category read only')
    print('login',controller.session['status'])
    assert controller.session['status']=='valid',controller.session
    script("globalThis.brokenDetails=true; true")
    dashboard_click('syncCatalog', '更新课程列表')
    wait(lambda: controller.activity=='catalog')
    for attempt in range(3):
        controller.next_sample=controller.monotonic()
        controller.tick()
        wait(lambda:not controller.pending)
        assert controller.activity==('idle' if attempt==2 else 'catalog')
    if controller.alarm['active']:
        controller.acknowledge()
    assert controller.catalog.status=='error' and '连续三次' in controller.catalog.error
    controller.tick()
    script("requestLog.filter(url=>url.includes('WithKch')).length===3")
    script("globalThis.brokenDetails=false; requestLog.length=0; true")
    print('PASS exhausted detail retry stops the catalog before a manual refresh')
    dashboard_click('syncCatalog', '更新课程列表')
    wait(lambda: controller.activity == 'catalog')
    controller.tick()
    wait(lambda:not controller.pending)
    print('catalog',controller.catalog.status,controller.last_error)
    assert controller.catalog.status=='complete'
    original = controller.catalog.courses['CLASS']['detailsAt']
    assert original and not controller.catalog.courses['CLASS']['detailsReused']
    settle()
    dashboard_click('syncCatalog', '更新课程列表')
    wait(lambda: controller.activity == 'catalog')
    controller.tick()
    wait(lambda: not controller.pending)
    cached = controller.catalog.courses['CLASS']
    assert cached['detailsReused'] and cached['detailsAt'] == original < cached['observedAt']
    script("requestLog.filter(url=>url.includes('WithKch')).length===1")
    def visible(expression):
        values = []
        window.dashboard.page().runJavaScript(expression, values.append)
        wait(lambda: bool(values), 2)
        return values[0] is True

    window.dashboard.page().runJavaScript("refresh(true)")
    wait(lambda: visible("!document.getElementById('syncCatalog').disabled && document.querySelector('.courseCard')!==null"))
    assert visible("document.getElementById('last').textContent==='—'")
    print('PASS catalog update alone does not report a monitoring time')
    controller.set_targets({'categoryIds':[],'classIds':['CLASS']})
    controller.start()
    controller.tick()
    wait(lambda:not controller.pending)
    assert controller.running and not controller.alarm['active'] and controller.observations['CLASS']['selection']==30
    # Check the dashboard over the actual local HTTP service and keep the
    # details open as the next sample arrives.
    window.dashboard.page().runJavaScript("location.hash='#catalog';refresh(true)")
    wait(lambda: visible("document.querySelector('.courseState')?.textContent==='已满'"))
    window.dashboard.page().runJavaScript("document.querySelector('.courseDetailsButton').click()")
    wait(lambda: visible("document.getElementById('courseDialog').open && document.getElementById('readingSource').textContent==='监测读数'"))
    settle()
    assert visible("!document.getElementById('detailHint').hidden && document.getElementById('detailOrigin').textContent.includes('本机缓存')")
    assert visible("document.getElementById('detailTime').textContent!==document.getElementById('readingTime').textContent")
    assert window.grab().save(str(output / 'full.png'))
    assert visible("document.getElementById('last').textContent!=='—'")
    print('PASS reused course details keep the original time while seat counts advance')
    # Break only the synthetic dashboard's local status request. Leave the
    # school fixture and controller alive to verify independent recovery.
    run = controller.monitor_run_id
    window.dashboard.page().runJavaScript("""
        window.savedFetch = window.fetch;
        window.fetch = (url, options) => String(url).startsWith('/api/state')
          ? Promise.reject(new Error('offline fixture')) : window.savedFetch(url, options);
        refresh(true);
    """)
    wait(lambda: visible("document.body.classList.contains('offline') && !document.getElementById('courseDialog').open"))
    window.dashboard.page().runJavaScript("location.hash='#console'")
    wait(lambda: visible("!document.getElementById('page-console').hidden && document.getElementById('checkSession').disabled && document.getElementById('loginState').textContent==='待确认'"))
    window.dashboard.page().runJavaScript("location.hash='#monitor'")
    wait(lambda: visible("!document.getElementById('page-monitor').hidden && !document.getElementById('stop').disabled && document.getElementById('start').disabled"))
    settle()
    assert visible("document.getElementById('lastLabel').textContent==='历史读数' && !document.getElementById('lastDate').hidden")
    assert window.grab().save(str(output / 'local-offline.png'))
    window.dashboard.page().runJavaScript("document.querySelector('.courseDetailsButton').click()")
    wait(lambda: visible("document.getElementById('courseDialog').open && document.getElementById('readingSource').textContent==='历史读数'"))
    window.dashboard.page().runJavaScript("window.fetch=window.savedFetch;delete window.savedFetch;refresh(true)")
    wait(lambda: visible("!document.body.classList.contains('offline') && document.getElementById('readingSource').textContent==='监测读数'"))
    assert visible("document.getElementById('lastLabel').textContent==='最近监测读数' && document.getElementById('last').textContent!=='—' && document.getElementById('lastDate').hidden")
    assert controller.running and controller.monitor_run_id == run
    # Simulate a renderer termination callback, then let Qt perform a real local reload.
    def reload_after_interruption():
        loaded = []
        window.dashboard.loadFinished.connect(loaded.append)
        try:
            window.dashboard_interrupted()
            window.dashboard_interrupted()
            assert window.dashboard_retry.isActive()
            wait(lambda: bool(loaded))
            assert loaded == [True]
        finally:
            window.dashboard.loadFinished.disconnect(loaded.append)
    script("globalThis.beforeReload=requestLog.length; true")
    reload_after_interruption()
    wait(lambda: visible("!document.getElementById('stop').disabled && document.querySelector('.queueRow')!==null"))
    script("beforeReload===requestLog.length")
    assert controller.running and controller.monitor_run_id == run
    print('PASS local dashboard reload retains the active monitor and school document')
    print('PASS local status failure, offline navigation, historical details and same-run recovery')
    script("globalThis.detailCount=null; true")
    controller.next_sample=controller.monotonic()
    controller.tick()
    wait(lambda:not controller.pending)
    assert controller.running and not controller.alarm['active']
    wait(lambda: visible("document.querySelector('.unconfirmedSeat')?.textContent==='未确认余量'"))
    settle()
    assert window.grab().save(str(output / 'unconfirmed.png'))
    print('PASS missing seat count marks the queue without raising availability')
    script("delete globalThis.detailCount; globalThis.count='29'; true")
    controller.next_sample=controller.monotonic()
    controller.tick()
    wait(lambda:not controller.pending)
    assert controller.alarm['kind']=='availability' and controller.alarm['active'] and not controller.running
    assert controller.alarm['courses'][0]['detailFields']['已选人数'] == '29'
    assert controller.catalog.courses['CLASS']['selection'] == 30
    wait(lambda: visible("document.getElementById('refreshDialog').open && !document.getElementById('courseDialog').open && document.getElementById('refreshEvidence').textContent.includes('29 / 30')"))
    settle()
    assert visible("document.querySelector('.seatClass')?.textContent.endsWith('TEST101-01')")
    assert visible("['新老师','周五','新教室'].every(t=>document.getElementById('refreshEvidence').textContent.includes(t))")
    assert controller.catalog.courses['CLASS']['schedule']=='周一'
    pending_event = controller.alarm['eventId']
    calls = len(controller.notifier.calls)
    reload_after_interruption()
    wait(lambda: visible("document.getElementById('refreshDialog').open && document.getElementById('refreshEvidence').textContent.includes('29 / 30')"))
    assert controller.alarm['eventId']==pending_event and len(controller.notifier.calls)==calls
    window.dashboard_interrupted()
    assert not window.dashboard_retry.isActive() and not window.recovery_bar.isHidden()
    window.retry_action.trigger()
    wait(lambda: window.recovery_bar.isHidden() and visible("document.getElementById('refreshDialog').open"))
    assert controller.alarm['eventId']==pending_event and len(controller.notifier.calls)==calls
    settle()
    print('PASS bounded dashboard recovery and manual retry preserve the same pending alert')
    assert window.grab().save(str(output / 'availability.png'))
    assert visible("!document.getElementById('openSelectionAfterAlert').hidden")
    window.dashboard.page().runJavaScript("document.getElementById('openSelectionAfterAlert').click()")
    wait(lambda: window.tabs.currentWidget() in window.extra_views)
    manual = window.tabs.currentWidget()
    wait(lambda: manual.page().requestedUrl().toString() == SELECTION_URL)
    assert manual.page().manual and manual.page().webChannel() is None
    assert window.school.url().toString() == SELECTION_URL
    window.close_school_tab(manual)
    print("PASS availability confirmation opens isolated manual selection tab")
    wait(lambda: controller.activity=='idle' and not controller.alarm['active'])
    wait(lambda: visible("!document.getElementById('refreshDialog').open && document.querySelector('.readingOrigin')?.textContent==='历史读数'"))
    assert controller.targets['resolvedCount']==1 and not controller.alarm['active']
    assert visible("['.queueRow','.courseCard'].every(s=>['新老师','周五'].every(t=>document.querySelector(s).textContent.includes(t)))")
    window.dashboard.page().runJavaScript("document.querySelector('.queueDetails').click()")
    wait(lambda: visible("document.getElementById('courseDialog').open && !document.getElementById('teachingChange').hidden"))
    assert visible("['新老师','新教室','周五'].every(t=>document.getElementById('courseDialogFields').textContent.includes(t)) && !document.getElementById('courseDialogFields').textContent.includes('周一')")
    settle()
    assert window.grab().save(str(output / 'changed-teaching.png'))
    window.dashboard.page().runJavaScript("document.getElementById('closeCourseDialog').click()")
    print("PASS teaching changes in queue, cards and details")
    print('Synthetic course: 30/30 full -> 29/30 alert -> confirmed, queue retained')
    window.dashboard.page().runJavaScript("location.hash='#console'")
    wait(lambda: visible("!!document.querySelector('.pastAlert summary')"))
    window.dashboard.page().runJavaScript("document.querySelector('.pastAlert summary').click()")
    wait(lambda: visible("document.querySelector('.pastAlert .seatNumbers')?.textContent==='29 / 30'"))
    settle()
    assert visible("document.querySelector('.pastAlert').open")
    assert visible("document.querySelector('.pastAlert .seatClass').textContent.endsWith('TEST101-01')")
    window.dashboard.page().runJavaScript("document.querySelector('.pastAlert').scrollIntoView({block:'center'})")
    settle()
    assert visible("['新老师','周五','新教室'].every(t=>document.querySelector('.pastAlert').textContent.includes(t))")
    print('PASS updated instructor, schedule and room in alert and history without mutating the catalog')
    assert window.grab().save(str(output / 'alert-history.png'))
    window.dashboard.page().runJavaScript("location.hash='#monitor'")
    settle()
    print('PASS historical seat reading retained after acknowledgement and dashboard refresh')
    # Detail count supersedes a full list row even when the JSON types differ.
    script("globalThis.count='30'; globalThis.detailCount=29; true")
    first_id = controller.alarm['eventId']
    previous_calls = len(controller.notifier.calls)
    window.dashboard.page().runJavaScript("document.getElementById('start').click()")
    wait(lambda: controller.running)
    controller.tick()
    wait(lambda: controller.alarm['active'] and not controller.pending)
    assert controller.alarm['eventId'] != first_id and not controller.running
    assert controller.notifier.active and len(controller.notifier.calls) == previous_calls + 1
    controller.acknowledge(first_id)
    assert controller.alarm['active'] and controller.notifier.active
    wait(lambda: visible("document.getElementById('refreshDialog').open && document.getElementById('refreshEvidence').textContent.includes('29 / 30')"))
    window.dashboard.page().runJavaScript("document.getElementById('confirmRefresh').click()")
    wait(lambda: controller.activity == 'idle' and not controller.alarm['active'])
    wait(lambda: visible("!document.getElementById('refreshDialog').open"))
    assert not controller.notifier.active and controller.targets['resolvedCount'] == 1
    assert len([e for e in controller.events if e.get('kind') == 'availability']) == 2
    assert not window.extra_views
    print('PASS manual restart alerts again on identical seats, late old acknowledgement ignored')
    # Interrupt the GUI after a completed sample, then recover through the
    # actual /api/session/check and /api/start handlers. The simulated
    # document remains in place so no school navigation is required.
    script("globalThis.count='30'; delete globalThis.detailCount; true")
    print('PASS numeric JSON counts in list and detail each trigger verified availability')
    controller.start()
    controller.tick()
    wait(lambda: not controller.pending)
    assert controller.running
    controller.last_gui_wall -= 65
    controller.tick()
    assert not controller.running and not controller.pending and not window.peer.closed
    assert controller.alarm['kind'] == 'disconnected'
    window.dashboard.page().runJavaScript('refresh(true)')
    wait(lambda: visible("document.getElementById('refreshDialog').open && document.getElementById('refreshDialogTitle').textContent==='学校连接中断'"))
    settle()
    assert window.grab().save(str(output / 'interrupted.png'))
    window.dashboard.page().runJavaScript("document.getElementById('confirmRefresh').click()")
    wait(lambda: not controller.alarm['active'])
    wait(lambda: visible("!document.getElementById('refreshDialog').open && document.getElementById('start').disabled && document.getElementById('schoolAction').textContent==='重新连接'"))
    window.dashboard.page().runJavaScript("document.getElementById('schoolAction').click()")
    wait(lambda: controller.activity == 'session')
    assert controller.session_action == 'open'
    controller.session_action = 'inspect'
    controller.tick()
    wait(lambda: controller.activity == 'idle')
    assert not controller.running and controller.targets['resolvedCount'] == 1
    wait(lambda: visible("!document.getElementById('start').disabled"))
    window.dashboard.page().runJavaScript("document.getElementById('start').click()")
    wait(lambda: controller.running)
    controller.tick()
    wait(lambda: not controller.pending)
    assert controller.observations['CLASS']['selection'] == 30
    script("globalThis.unavailable=true; requestLog.length=0; true")
    controller.next_sample = controller.monotonic()
    controller.tick()
    wait(lambda: not controller.pending)
    assert controller.running and controller.last_error['kind']=='network'
    assert 715 < controller.state()['retryInSeconds'] <= 725
    controller.tick()
    # A normal polling interval also shows 秒后继续. Wait for the rate-limit render.
    wait(lambda: visible("document.getElementById('sampleState').textContent.includes('秒后继续') && "
                         "document.getElementById('processTitle').textContent==='学校要求稍后再试' && "
                         "document.getElementById('processDetail').textContent.includes('自动重试') && "
                         "!document.getElementById('schoolCountdown').hidden"))
    script("requestLog.length===1")
    settle()
    assert window.grab().save(str(output/'school-wait.png'))
    print('PASS school Retry-After reaches the desktop countdown without another request')
    dashboard_click('stop', '停止监测')
    wait(lambda: not controller.running)
    wait(lambda: visible("['checkSession','syncCatalog','start'].every(id=>document.getElementById(id).disabled) && document.getElementById('statusDetail').textContent.includes('学校要求稍后再试')"))
    script("requestLog.length===1")
    assert visible("document.getElementById('processDetail').textContent.includes('手动查询')")
    controller.school_retry_at = controller.monotonic()
    wait(lambda: visible("!document.getElementById('start').disabled"))
    print('PASS stopping preserves the school wait and expiry unlocks manual queries')
    # Advance the fixture to the next scheduled read.
    script("globalThis.unavailable=false; globalThis.redirected=true; requestLog.length=0; true")
    controller.start()
    controller.tick()
    wait(lambda: controller.session['status']=='expired')
    assert not controller.running and not controller.pending and not controller.observations
    assert controller.targets['resolvedCount']==1 and controller.alarm['kind']=='auth'
    wait(lambda: visible("document.getElementById('refreshDialog').open && document.getElementById('confirmExplanation').textContent.includes('手动开始')"))
    window.dashboard.page().runJavaScript("document.getElementById('confirmRefresh').click()")
    wait(lambda: not controller.alarm['active'])
    wait(lambda: visible("document.getElementById('start').disabled && document.getElementById('connectionDetail').textContent.includes('跳转')"))
    controller.tick()
    script("requestLog.length===1")
    script("globalThis.redirected=false; true")
    dashboard_click('schoolAction', '连接学校')
    wait(lambda: controller.activity=='session')
    assert controller.session_action=='open'
    # Simulate return to the same authenticated document, never supply credentials.
    controller.session_action='inspect'
    controller.tick()
    wait(lambda: controller.activity=='idle')
    assert controller.session['status']=='valid' and not controller.running
    assert controller.targets['resolvedCount']==1 and not controller.observations
    wait(lambda: visible("!document.getElementById('start').disabled"))
    script("requestLog.length===2 && requestLog[1].includes('YzbDisplay.html')")
    window.dashboard.page().runJavaScript("document.getElementById('start').click()")
    wait(lambda: controller.running)
    controller.tick()
    wait(lambda: not controller.pending and 'CLASS' in controller.observations)
    assert controller.observations['CLASS']['selection']==30
    print('PASS redirect pauses after one request, clears readings, retains queue and requires manual restart')
    # The previously open document may still be visible after the round closes.
    script("globalThis.periodClosed=true; requestLog.length=0; true")
    controller.next_sample=controller.monotonic()
    controller.tick()
    wait(lambda: controller.session['status']=='outside_period')
    assert not controller.running and not controller.pending and not controller.observations
    assert controller.targets['resolvedCount']==1 and not controller.alarm['active']
    wait(lambda: visible("document.getElementById('start').disabled && document.getElementById('schoolAction').textContent==='重新检查'"))
    for _ in range(3):
        controller.next_sample=controller.monotonic()
        controller.tick()
        settle()
    script("requestLog.length===1")
    targets = json.dumps(controller.targets, sort_keys=True)
    wait(lambda: visible("document.getElementById('testSound').getClientRects().length>0"))
    dashboard_click('testSound', '测试弹窗与铃声')
    wait(lambda: controller.alarm['active'] and controller.alarm['kind']=='test')
    wait(lambda: visible("document.getElementById('refreshDialog').open && document.getElementById('openSelectionAfterAlert').hidden"))
    dashboard_click('confirmRefresh', '确认收到，停止测试')
    wait(lambda: not controller.alarm['active'] and not visible("document.getElementById('refreshDialog').open"))
    assert controller.session['status']=='outside_period' and controller.activity=='idle'
    assert not controller.running and not controller.pending
    assert json.dumps(controller.targets, sort_keys=True)==targets
    script("requestLog.length===1")
    print('PASS muted pre-opening test alert preserves targets and makes no new school request')
    dashboard_click('schoolAction', '重新检查')
    wait(lambda: controller.activity=='session')
    assert controller.session_action=='check'
    # Require a new document and fresh identity before re-enabling the queue.
    with patch.object(window.school, 'setUrl') as navigation:
        controller.tick()
        wait(lambda: navigation.called)
        navigation.assert_called_once_with(QUrl(SELECTION_URL))
    window.school.setHtml(html.replace('<a role=', '<a hidden role='), QUrl(SELECTION_URL))
    settle()
    script(mock)
    wait(lambda: controller.session['status']=='valid')
    assert not controller.running and not controller.observations and controller.targets['resolvedCount']==1
    wait(lambda: visible("!document.getElementById('start').disabled"))
    script("requestLog.length===1 && requestLog[0].includes('YzbDisplay.html')")
    window.dashboard.page().runJavaScript("document.getElementById('start').click()")
    wait(lambda: controller.running)
    controller.tick()
    wait(lambda: not controller.pending and 'CLASS' in controller.observations)
    assert controller.observations['CLASS']['selection']==30
    print('PASS round closure stops polling, preserves queue and requires a fresh check and manual restart')
    window.school_crashed(None, 1)
    assert controller.session['status'] == 'connection_error'
    assert not controller.running and not controller.observations
    assert controller.targets['resolvedCount'] == 1 and controller.alarm['kind'] == 'disconnected'
    controller.acknowledge()
    print('PASS simulated GUI gap, alert, recheck, manual restart and school interruption')

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    controller = DesktopController(runtime=Path(tmp), notifier=SilentNotifier())
    server = WatchServer(controller,port=0)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    window = DesktopWindow(controller,server.server_address[1],Path(tmp))
    window.dashboard.page().setAudioMuted(True)
    offline = Offline()
    window.school_profile.setUrlRequestInterceptor(offline)
    window.show()
    try:
        settle()
        window.grab().save(str(output/'welcome.png'))
        # Real Qt navigation with all external HTTP(S) intercepted locally.
        controller.check_session("open")
        controller.tick()
        wait(lambda: controller.session["status"] == "connection_error")
        assert window.tabs.currentWidget() is window.dashboard, "Failed login left the error page in front"
        assert not controller.pending and not controller.running and not controller.alarm["active"]
        settle()
        assert window.grab().save(str(output / "connection-failed.png"))
        print("PASS blocked school navigation returns to the dashboard without starting a query")
        from unittest.mock import Mock
        from sjtu_course_watch.desktop import QWebEngineLoadingInfo, school_load_error
        domains = QWebEngineLoadingInfo.ErrorDomain
        failure = Mock()
        failure.status.return_value = QWebEngineLoadingInfo.LoadStatus.LoadFailedStatus
        for domain, code, phrase in [(domains.CertificateErrorDomain,-202,'证书'),
                (domains.DnsErrorDomain,-105,'解析'),(domains.HttpStatusCodeDomain,403,'权限'),
                (domains.HttpStatusCodeDomain,429,'频繁'),(domains.HttpStatusCodeDomain,503,'暂不可用')]:
            failure.errorDomain.return_value = domain
            failure.errorCode.return_value = code
            assert phrase in school_load_error(failure)
        failure.errorString.assert_not_called()
        failure.url.assert_not_called()
        print("PASS DNS, certificate, access, rate and maintenance diagnostics")
        def login_page():
            controller.check_session()
            controller.session_action = 'inspect'
            controller.tick()
            window.school.setHtml('<html><body>jAccount</body></html>',
                                  QUrl('https://jaccount.sjtu.edu.cn/login'))
            wait(lambda: controller.session['status'] == 'awaiting_login')
            assert not controller.pending and not window.ready_timer.isActive()
            assert not controller.last_error and not controller.running
            controller.tick()
            assert not controller.pending

        def dashboard_click(button, label):
            window.assistant_action.trigger()
            window.dashboard.page().runJavaScript("refresh(true)")
            def click():
                result = []
                window.dashboard.page().runJavaScript(
                    "(()=>{const b=document.getElementById('" + button + "');"
                    "if(b.hidden||b.disabled||b.textContent!=='" + label + "')return false;"
                    "b.click();return true})()", result.append)
                wait(lambda: bool(result), 2)
                return result[0] is True
            wait(click)

        dashboard_click('schoolAction', '重新连接')
        wait(lambda: controller.activity == 'session')
        assert controller.session_action == 'open'
        controller.stop()
        window.school_loading(failure)
        assert controller.session['status'] == 'unknown'
        login_page()
        login_run = controller.session_run_id
        window.assistant_action.trigger()
        window.dashboard.page().runJavaScript("refresh(true)")
        settle()
        assert window.grab().save(str(output / 'awaiting-login.png'))
        dashboard_click('schoolAction', '继续登录')
        wait(lambda: window.tabs.currentWidget() is window.school)
        assert controller.session_run_id == login_run and not controller.pending
        # The offline fixture stands in for a fresh sign-in page after a reload.
        with patch.object(window.school, 'reload') as reload:
            window.reload_action.trigger()
            reload.assert_called_once()
        assert window.follow_login and controller.session['status'] == 'awaiting_login'
        popup = window.extra_school_view(manual=False)
        popup.setHtml('<input id="draft" value="local-test">', QUrl('https://jaccount.sjtu.edu.cn/login'))
        settle()
        dashboard_click('schoolAction', '继续登录')
        wait(lambda: window.tabs.currentWidget() is popup)
        value = []
        popup.page().runJavaScript("document.querySelector('#draft').value", value.append)
        wait(lambda: bool(value))
        assert value == ['local-test'] and not controller.pending
        dashboard_click('cancelLogin', '取消检查')
        wait(lambda: controller.session['status'] == 'unknown' and not window.follow_login)
        print('PASS dashboard sign-in resume, popup focus, reload handler and explicit cancellation')
        window.school.setHtml('<html><body>当前不属于选课阶段</body></html>', QUrl(SELECTION_URL))
        settle()
        assert controller.session['status'] == 'unknown' and controller.activity == 'idle'
        login_page()
        assert controller.session_run_id != login_run
        window.assistant_action.trigger()
        popup.setHtml('<p>stale login</p>', QUrl(SELECTION_URL))
        settle()
        assert controller.session['status'] == 'awaiting_login' and popup in window.extra_views
        assert window.tabs.currentWidget() is window.dashboard
        window.dispatch({'type': 'focus_login', 'run': login_run})
        assert window.tabs.currentWidget() is window.dashboard
        window.close_school_tab(popup)
        print('PASS stale popup return and delayed focus ignored during next login')
        window.school.setHtml('<html><head><title>自主选课</title></head><body><input type=hidden id=xh_id value=123456789012>缴费 查询 重置条件 对不起，当前不属于选课阶段，如有需要，请与管理员联系！</body></html>', QUrl(SELECTION_URL))
        settle()
        wait(lambda: controller.activity == 'session')
        controller.tick()
        wait(lambda: controller.activity=='idle')
        print(controller.session,flush=True)
        assert controller.session['status']=='outside_period'
        assert controller.session['accountLabel']=='123*****012'
        assert '123456789012' not in json.dumps(controller.state())
        assert window.tabs.currentWidget()==window.dashboard
        # Navigation and the dashboard HTTP refresh finish independently.
        # Verify the rendered state, not just the controller's status.
        def rendered():
            values = []
            window.dashboard.page().runJavaScript(
                "document.getElementById('schoolAction')?.textContent", values.append)
            wait(lambda: bool(values), 2)
            return values[0] == '重新检查'
        wait(rendered, 5)
        for page in ['monitor','help']:
            window.dashboard.page().runJavaScript("location.hash='#"+page+"'")
            settle()
            result = []
            window.dashboard.page().runJavaScript(
                "JSON.stringify([document.getElementById('page-'+location.hash.slice(1)).hidden,"
                "document.getElementById('start').disabled,document.getElementById('syncCatalog').disabled,"
                "document.getElementById('schoolAction').textContent,"
                "document.getElementById('sampleState').textContent])", result.append)
            wait(lambda: bool(result))
            assert result[0] == '[false,true,true,"重新检查","已暂停学校查询，开放后请重新检查。"]', result
            assert window.grab().save(str(output/(page+'.png')))
        test_cycle()
        print('PASS')
    finally:
        # Do not let a native exit prompt hide a failed assertion in this fixture.
        controller.stop()
        if controller.alarm["active"]:
            controller.acknowledge(controller.alarm.get("eventId") if controller.alarm["kind"] == "availability" else None)
        window.close()
        window.dispose_pages()
        app.processEvents()
        controller.close()
        server.shutdown()
        server.server_close()
