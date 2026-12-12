"""Synthetic desktop search workload. Requires the desktop runtime, no school session."""
from pathlib import Path
import sys, threading, tempfile, time, json
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'src'))
from sjtu_course_watch.desktop import QApplication, DesktopController, DesktopWindow
from sjtu_course_watch.server import WatchServer, NativeAlarm

WORKLOAD = r"""
(() => {
 const original=state,box=document.getElementById('filter');
 const courses=Array.from({length:5000},(_,i)=>({
   id:'mock'+i,code:'CS'+(1000+i),name:'合成课程 '+i,className:'SYNTH-'+i,
   categoryIds:['demo'],categoryLabels:['专业选修'],campus:'闵行',location:'东中院',
   teachers:i%2?'王老师':'张老师',schedule:i%3?'星期三第3-4节':'星期一第1-2节',
   detailsComplete:true,displayState:'full',selection:30,capacity:30
 }));
 const output={};
 try{
  state={...state,catalog:{...state.catalog,status:'complete',courses}};
  const trial=query=>{
   box.value=query;
   const start=performance.now();
   box.dispatchEvent(new Event('input'));
   void document.getElementById('courses').offsetHeight;
   return performance.now()-start;
  };
  output.coldMs=trial('cs1420');
  output.typingMs=[]; output.repeatMs=[];
  for(let i=0;i<5;i++){
   for(const q of ['cs','cs1','cs14','cs142','cs1420',''])output.typingMs.push(trial(q));
   for(let j=0;j<3;j++)output.repeatMs.push(trial(''));
  }
  output.matches={};
  for(const q of ['cs1420','张老师','cs1420 张老师','ＣＳ１４２０ 闵行 星期一','cs1420 王老师']){
   trial(q);output.matches[q]=document.querySelectorAll('#courses .courseCard').length;
  }
  const queue=document.getElementById('monitorTargets');
  const measure=fn=>{
   const start=performance.now();
   fn();
   void queue.offsetHeight;
   return performance.now()-start;
  };
  box.value='';
  state={...state,activity:'idle',running:false,catalog:{...state.catalog,categories:[{id:'demo',label:'专业选修'}]}};
  const addMs=measure(()=>selectCategory('demo',true));
  const initial=queue.children.length;
  const refreshMs=measure(()=>renderCatalog());
  const removeMs=measure(()=>queue.querySelectorAll('.queueRemove')[1500].click());
  const remaining=queue.children.length;
  const clearMs=measure(()=>selectCategory('demo',false));
  if(initial!==5000||remaining!==4999||resolvedRows().length)throw Error('Incorrect queue membership');
  output.queue={addMs,refreshMs,removeMs,clearMs,initial,remaining};
  return JSON.stringify(output);
 } finally {clearDraft();state=original; box.value='';renderCatalog();}
})()
"""
def run():
    import statistics
    app=QApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        c=DesktopController(runtime=Path(tmp),notifier=NativeAlarm(no_audio=True))
        server=WatchServer(c,port=0)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        w=DesktopWindow(c,server.server_address[1],Path(tmp))
        def evaluate(source):
            result=[]
            w.dashboard.page().runJavaScript(source,result.append)
            start=time.monotonic()
            while not result and time.monotonic()-start<60:
                app.processEvents()
                time.sleep(.005)
            if not result:raise TimeoutError('No response from the local dashboard')
            return result[0]
        try:
            w.show()
            deadline=time.monotonic()+15
            while not evaluate('typeof state!=="undefined" && !!state && !!window.SJTUI18n'):
                if time.monotonic()>deadline:raise RuntimeError('Dashboard not ready')
                time.sleep(.03)
            report={'courses':5000,'scope':'Qt WebEngine synchronous input and layout, 30 typing, 15 repeat inputs and one queue trial per language, no school or network timing','languages':{}}
            for locale in ['zh-CN','en','zh-TW']:
                evaluate("SJTUI18n.change('"+locale+"')")
                data=json.loads(evaluate(WORKLOAD))
                for key in ['typingMs','repeatMs']:
                    values=data.pop(key)
                    data[key+'Median']=round(statistics.median(values),2)
                    data[key+'Max']=round(max(values),2)
                data['coldMs']=round(data['coldMs'],2)
                report['languages'][locale]=data
            assert w.school.url().isEmpty() and not c.running
            print(json.dumps(report,ensure_ascii=False))
        finally:
            w.close()
            w.dispose_pages()
            app.processEvents()
            c.close()
            server.shutdown()
            server.server_close()

if __name__=='__main__':
    run()
