const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
const root=path.join(__dirname,'../src/sjtu_course_watch/resources/web');
class Element{
 constructor(tag='DIV',attrs={}){this.nodeType=1;this.tagName=tag;this.attrs=attrs;this.childNodes=[];this.value='';}
 append(node){node.parentElement=this;this.childNodes.push(node);return node;}
 closest(selector){if(selector.startsWith('[')&&this.hasAttribute(selector.slice(1,-1)))return this;return this.parentElement?.closest(selector)||null;}
 hasAttribute(name){return Object.hasOwn(this.attrs,name);}getAttribute(name){return this.attrs[name];}setAttribute(name,value){this.attrs[name]=value;}
}
function fixture(){
 const events={},html=new Element('HTML'),selection=new Element('SELECT'),requests=[],holds=[];
 const document={documentElement:html,addEventListener:(key,fn)=>events[key]=fn,dispatchEvent:()=>{},getElementById:()=>selection};
 const context=vm.createContext({document,setTimeout,clearTimeout,localStorage:{getItem:()=>null,setItem(){}},Event:class{constructor(type){this.type=type;}},MutationObserver:class{observe(){}disconnect(){}},fetch(url,options){assert.equal(url,'/api/translate');requests.push(JSON.parse(options.body));return new Promise(resolve=>holds.push(resolve));}});
 for(const file of ['opencc.js','locales.js','i18n.js'])vm.runInContext(fs.readFileSync(path.join(root,file),'utf8'),context);
 const course=html.append(new Element('SPAN',{'data-school-text':''})),node=course.append({nodeType:3,nodeValue:'陌生课程测试名称'});
 events.DOMContentLoaded();context.SJTUI18n.configureTranslation({token:'local-test-only',available:true});
 return {context,node,requests,holds,finish(index,text){holds[index]({ok:true,json:async()=>({translations:[text]})});}};
}
async function until(fn){const deadline=Date.now()+2000;while(!fn()){if(Date.now()>deadline)throw Error('Test deadline');await new Promise(resolve=>setTimeout(resolve,10));}}
test('late English translation preserves the original across language changes',async()=>{
 const f=fixture(),api=f.context.SJTUI18n;api.change('en');await until(()=>f.requests.length===1);
 assert.equal(f.node.nodeValue,'…');api.change('zh-TW');const converted=f.node.nodeValue;
 assert.equal(converted,'陌生課程測試名稱');f.finish(0,'English course name');await until(()=>api.revision()>0);
 assert.equal(f.node.nodeValue,converted);api.change('zh-CN');assert.equal(f.node.nodeValue,'陌生课程测试名称');
 api.change('en');assert.equal(f.node.nodeValue,'English course name');assert.equal(f.requests.length,1);
});
test('unavailable translation has an explicit localized result and keeps original',async()=>{
 const f=fixture(),api=f.context.SJTUI18n;api.change('en');await until(()=>f.requests.length===1);
 f.holds[0]({ok:false});await until(()=>f.node.nodeValue==='陌生课程测试名称 (Translation unavailable)');
 assert.equal(api.lookup('陌生课程测试名称'),f.node.nodeValue);
 api.change('zh-CN');assert.equal(f.node.nodeValue,'陌生课程测试名称');
 api.change('en');await until(()=>f.requests.length===2);
 f.finish(1,'Recovered course');await until(()=>f.node.nodeValue==='Recovered course');
 assert.equal(api.lookup('陌生课程测试名称'),'Recovered course');
});
test('redrawing during an in-flight translation does not enqueue it again',async()=>{
 const f=fixture(),api=f.context.SJTUI18n;api.change('en');await until(()=>f.requests.length===1);
 api.change('zh-TW');api.change('en');
 f.finish(0,'Course');await until(()=>f.node.nodeValue==='Course');
 await new Promise(resolve=>setTimeout(resolve,100));
 assert.equal(f.requests.length,1);
});
