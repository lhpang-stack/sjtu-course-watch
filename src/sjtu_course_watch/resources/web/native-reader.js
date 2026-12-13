/* Runs in Qt's isolated world on the exact school selection page only. */
(() => {
  'use strict';
  if (location.origin !== 'https://i.sjtu.edu.cn' ||
      location.pathname !== '/xsxk/zzxkyzb_cxZzxkYzbIndex.html') return;
  let listener, bridge, current = null, serial = 0;
  const pending = new Map();
  const send = message => new Promise((resolve, reject) => {
    const id = ++serial;
    const timer = setTimeout(() => {
      pending.delete(id); reject(new Error('Native reader acknowledgement timed out'));
    }, 10000);
    pending.set(id, value => {clearTimeout(timer); resolve(value);});
    bridge.receive(JSON.stringify({request: id, message}));
  });
  // Compatibility adapter for the existing, extensively tested read-only reader.
  globalThis.chrome = {runtime: {
    id: 'native-desktop',
    onMessage: {addListener: callback => {listener = callback;}},
    sendMessage: async message => {
      if (!current || message.opId !== current.id) return {ok:false,kind:'busy',message:'本轮查询已结束。'};
      if (message.type === 'watch_scan_status') return send({type:'sample_progress',
        id:current.id,observations:[],scanStatus:message.scanStatus});
      if (message.type === 'watch_batch') return send({...message,type:'sample_progress',id:current.id});
      throw new Error('Unsupported native reader request');
    }
  }};
  new QWebChannel(qt.webChannelTransport, channel => {
    bridge = channel.objects.reader;
    bridge.answered.connect(raw => {
      const answer = JSON.parse(raw), callback = pending.get(answer.request);
      if (callback) {pending.delete(answer.request); callback(answer.value);}
    });
    globalThis.SJTUDesktopReader = {
      probe: () => new Promise(resolve => listener({type:'watch_probe',role:'selection'},
        {id:'native-desktop'},resolve)),
      cancel: id => listener({type:'watch_abort',opId:id},{id:'native-desktop'},()=>{}),
      sample: command => {
        if (current) {
          send({type:'sample_result',id:command.id,observations:[],
            errors:[{id:'*',kind:'busy',message:'上一轮查询尚未结束。'}]}).catch(()=>{});
          return;
        }
        current = command;
        const startedAt = Date.now()/1000;
        listener({type:'watch_scan',role:'selection',opId:command.id,config:command.config,
          deadlineAt:Date.now()+(command.config.sampleTimeoutSeconds || 175)*1000-1000},
          {id:'native-desktop'}, answer => {
            const result = answer.ok ? answer.value : {observations:[],identity:answer.identity,
              errors:[{id:'*',kind:answer.kind || 'dom',message:answer.message,retryAfterSeconds:answer.retryAfterSeconds}]};
            send({...result,type:'sample_result',id:command.id,startedAt,
              finishedAt:Date.now()/1000}).catch(()=>{});
            if (current === command) current = null;
          });
      }
    };
  });
})();
