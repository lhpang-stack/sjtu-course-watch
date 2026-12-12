/* Resumable catalog scheduler. Checkpoints advance only after publish succeeds. */
(() => {
  'use strict';
  const failure = message => Object.assign(new Error(message), {kind: 'dom'});
  const fatal = e => ['budget','busy','context','auth','outside_period','rate_limit','network'].includes(e.kind);
  function create(categories) {
    return {categories, completed: new Set(), cursor: 0, states: new Map(categories.map(c => [c.taskKey || c.id, {
      next: 1, seen: new Set(), page: null, buffer: [], done: new Set(), failures: new Map(), exhausted: false,
    }]))};
  }
  async function run(state, hooks) {
    const errors = [];
    let exhaustedDetails = false;
    for (let visited=0; visited<state.categories.length; visited++) {
      const category=state.categories[state.cursor], taskKey=category.taskKey||category.id, c=state.states.get(taskKey), tried=new Set();
      if(!state.completed.has(taskKey)) {
        try {
          hooks.check();
          const context=await hooks.context(category);
          const read=async (course,start=c.next)=>{
            hooks.check(); tried.add(course.id);
            const previous=c.failures.get(course.id);
            try {
              const records=await hooks.details(category,context,course);
              hooks.check();
              if(hooks.batchPublish)c.buffer.push(...records);
              else await hooks.publish(category,records);
              hooks.check();
              c.failures.delete(course.id);
            } catch(e) {
              if(fatal(e))throw e;
              c.failures.set(course.id,{course,start,attempts:(previous?.attempts||0)+1,message:String(e.message).slice(0,200)});
            }
          };
          const flush=async()=>{
            if(c.buffer.length){hooks.check();await hooks.publish(category,c.buffer);hooks.check();c.buffer=[];}
          };
          const retryPages=new Map();
          const refreshRetryPage=async start=>{
            let page=retryPages.get(start);
            if(!page || hooks.refreshPage(page)){
              page=await hooks.list(category,context,start);
              hooks.check();
              retryPages.set(start,page);
            }
            return page;
          };
          while(!c.exhausted) {
            hooks.check();
            if(!c.page) {
              const page=await hooks.list(category,context,c.next);
              if(page.courses.some(course=>c.seen.has(course.id)))throw failure('分页重复返回此前课程，已停止该类别，未标记完整。');
              c.page=page;c.done.clear();
            }
            for(let index=0;index<c.page.courses.length;index++) {
              if(c.done.has(c.page.courses[index].id))continue;
              if(hooks.refreshPage?.(c.page)){
                const fresh=await refreshRetryPage(c.next);
                if(!hooks.samePage(c.page,fresh))throw failure('续读时课程列表发生变化，将重新读取。');
                c.page=fresh;
              }
              const course=c.page.courses[index];
              await read(course);
              // Failed details enter their own queue; later pages can still advance.
              c.done.add(course.id);
            }
            await flush();
            for(const course of c.page.courses)c.seen.add(course.id);
            c.next=c.page.next;c.exhausted=c.page.terminal;c.page=null;c.done.clear();
          }
          for(const problem of [...c.failures.values()]) {
            if(problem.attempts>=3||tried.has(problem.course.id))continue;
            let course=problem.course;
            // Failure entries can outlive their source page across a budget boundary.
            if(!hooks.batchPublish && hooks.sameCourse){
              const page=await refreshRetryPage(problem.start);
              const fresh=page.courses.find(item=>item.id===course.id);
              if(!fresh||!hooks.sameCourse(course,fresh))throw failure('续读时课程列表发生变化，将重新读取。');
              course=fresh;
            }
            await read(course,problem.start);
          }
          await flush();
          if(c.failures.size) {
            if(hooks.batchPublish && [...c.failures.values()].some(problem=>problem.attempts>=3))
              exhaustedDetails = true;
            for(const problem of c.failures.values())errors.push({id:category.id,kind:'dom',message:`${category.label}：${problem.message}（${problem.attempts}/3）`});
          } else {
            hooks.check();await hooks.complete(category);hooks.check();state.completed.add(taskKey);
          }
        } catch(e) {
          if(fatal(e))throw e;
          errors.push({id:category.id,kind:'dom',message:`${category.label}：${String(e.message).slice(0,200)}`});
        }
      }
      state.cursor=(state.cursor+1)%state.categories.length;
    }
    // A spent retry queue cannot make progress on the next scheduler tick.
    if(exhaustedDetails)return {errors:[{id:'*',kind:'catalog_exhausted',message:'部分课程详情连续三次读取失败，已停止更新并保留队列。请稍后重新更新课程列表。'}],complete:false};
    return {errors:errors.slice(0,100),complete:state.completed.size===state.categories.length};
  }
  const api=Object.freeze({create,run});
  if(typeof module!=='undefined'&&module.exports)module.exports=api;else globalThis.SJTUQueryRunner=api;
})();
