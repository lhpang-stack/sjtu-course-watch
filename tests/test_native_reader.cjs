const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../src/sjtu_course_watch/resources/web/native-reader.js'),'utf8');
function fixture(origin='https://i.sjtu.edu.cn'){
 let answer,callback;
 const messages=[],operations=[];
 const channel={answered:{connect(fn){answer=fn;}},receive(raw){const envelope=JSON.parse(raw);messages.push(envelope.message);answer(JSON.stringify({request:envelope.request,value:{ok:true}}));}};
 const context=vm.createContext({location:{origin,pathname:'/xsxk/zzxkyzb_cxZzxkYzbIndex.html'},setTimeout,clearTimeout,qt:{webChannelTransport:{}},QWebChannel:class{constructor(transport,ready){ready({objects:{reader:channel}});}}});
 vm.runInContext(source,context);
 if(context.chrome)context.chrome.runtime.onMessage.addListener((message,sender,reply)=>{operations.push(message);if(message.type==='watch_scan')callback=reply;else reply({ok:true});});
 return {context,messages,operations,finish:value=>callback(value)};
}
test('school reader never installs in another origin',()=>{
 for(const origin of ['http://i.sjtu.edu.cn','https://i.sjtu.edu.cn.evil.test','https://jaccount.sjtu.edu.cn']){
  const f=fixture(origin);assert.equal(f.context.SJTUDesktopReader,undefined);assert.equal(f.context.chrome,undefined);
 }
});
test('partial batch is acknowledged, cancellation reaches reader, completion keeps cycle identity',async()=>{
 const f=fixture(),reader=f.context.SJTUDesktopReader;
 reader.sample({id:'cycle-a',config:{mode:'catalog',sampleTimeoutSeconds:30}});
 const result=await f.context.chrome.runtime.sendMessage({type:'watch_batch',opId:'cycle-a',observations:[],catalog:{courses:[{id:'class-a'}]}});
 assert.equal(result.ok,true);assert.equal(f.messages[0].type,'sample_progress');assert.equal(f.messages[0].id,'cycle-a');
 reader.cancel('cycle-a');assert.equal(f.operations.at(-1).type,'watch_abort');assert.equal(f.operations.at(-1).opId,'cycle-a');
 f.finish({ok:true,value:{observations:[],completionReason:'budget',scope:{partial:true}}});
 await Promise.resolve();assert.equal(f.messages.at(-1).id,'cycle-a');assert.equal(f.messages.at(-1).completionReason,'budget');
 assert.equal((await f.context.chrome.runtime.sendMessage({type:'watch_batch',opId:'cycle-a'})).ok,false);
});
test('overlapping sample cannot replace a current query or publish its progress',async()=>{
 const f=fixture();f.context.SJTUDesktopReader.sample({id:'first',config:{mode:'catalog'}});
 f.context.SJTUDesktopReader.sample({id:'second',config:{mode:'catalog'}});
 assert.equal(f.operations.filter(item=>item.type==='watch_scan').length,1);
 assert.equal(f.messages.at(-1).id,'second');assert.equal(f.messages.at(-1).errors[0].kind,'busy');
 const answer=await f.context.chrome.runtime.sendMessage({type:'watch_batch',opId:'second'});assert.equal(answer.ok,false);
 f.finish({ok:false,kind:'auth',message:'Session expired'});await Promise.resolve();
 assert.equal(f.messages.at(-1).errors[0].kind,'auth');assert.deepEqual(f.messages.at(-1).observations,[]);
});
