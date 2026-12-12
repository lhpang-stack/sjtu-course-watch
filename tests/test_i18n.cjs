const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm'),assert=require('node:assert/strict');
const root=path.join(__dirname,'..','src','sjtu_course_watch','resources','web');
class Element{
 constructor(tag='DIV',attrs={}){this.nodeType=1;this.tagName=tag;this.attrs=attrs;this.childNodes=[];this.dataset={};this.value='';}
 append(node){node.parentElement=this;this.childNodes.push(node);return node;}
 closest(selector){if(selector==='[data-no-translate]'&&this.hasAttribute('data-no-translate'))return this;if(selector==='[data-school-text]'&&this.hasAttribute('data-school-text'))return this;return this.parentElement?.closest(selector)||null;}
 hasAttribute(name){return Object.hasOwn(this.attrs,name);}getAttribute(name){return this.attrs[name];}setAttribute(name,value){this.attrs[name]=value;}
}
function run(saved='zh-CN'){
 const events={},rootNode=new Element('HTML'),selection=new Element('SELECT',{'data-no-translate':''}),storage={'sjtu-language':saved};let requests=0,mutate;
 const document={documentElement:rootNode,addEventListener:(key,fn)=>events[key]=fn,dispatchEvent:e=>events[e.type]?.(e),getElementById:()=>selection,querySelectorAll:()=>[]};
 const context=vm.createContext({document,localStorage:{getItem:key=>storage[key],setItem:(key,value)=>storage[key]=value},MutationObserver:class{constructor(callback){mutate=callback;}observe(){}disconnect(){}},Event:class{constructor(type){this.type=type;}},fetch(){requests++;throw Error('No network allowed');}});
 for(const name of ['opencc.js','locales.js','i18n.js'])vm.runInContext(fs.readFileSync(path.join(root,name),'utf8'),context);
 const node=value=>rootNode.append({nodeType:3,nodeValue:value});return {context,node,rootNode,selection,storage,mutate:records=>mutate(records),start:()=>events.DOMContentLoaded(),api:context.SJTUI18n,requests:()=>requests};
}
let count=0;function test(name,fn){fn();count++;console.log('PASS '+name);}
test('batched inserts avoid revisiting unchanged siblings and nested mutations',()=>{
 const h=run('en');h.start();
 const queue=h.rootNode.append(new Element()),old=queue.append(new Element());
 let visits=0;
 old.closest=()=>{visits++;return null;};
 const records=[];
 for(let i=0;i<500;i++){
  const row=queue.append(new Element()),label=row.append({nodeType:3,nodeValue:'偏好设置'});
  records.push({type:'childList',target:queue,addedNodes:[row]},{type:'childList',target:row,addedNodes:[label]});
 }
 h.mutate(records);
 assert.equal(visits,0);
 assert.ok(queue.childNodes.slice(1).every(row=>row.childNodes[0].nodeValue==='Preferences'));
});
test('only three locales are offered, with no Japanese or German dictionary',()=>{const h=run();assert.deepEqual(Object.keys(h.context.SJTU_MESSAGES).sort(),['en']);const html=fs.readFileSync(path.join(root,'index.html'),'utf8');assert.match(html,/value="zh-CN"/);assert.match(html,/value="zh-TW"/);assert.doesNotMatch(html,/value="(?:ja|de|fr)"/);});
test('English translations are populated',()=>{const h=run(),d=h.context.SJTU_MESSAGES;assert.ok(Object.keys(d.en).length>380);for(const lang of ['en'])for(const v of Object.values(d[lang]))assert.ok(v.trim());});
test('switching languages reversibly updates existing text, placeholders and labels',()=>{const h=run(),title=h.node('偏好设置'),input=h.rootNode.append(new Element('INPUT',{'aria-label':'搜索教学班',placeholder:'搜索课程名、老师、时间或课程号'}));h.start();h.api.change('en');assert.equal(title.nodeValue,'Preferences');assert.equal(input.getAttribute('aria-label'),'Search classes');h.api.change('zh-CN');assert.equal(title.nodeValue,'偏好设置');assert.equal(input.getAttribute('aria-label'),'搜索教学班');assert.equal(h.requests(),0);});
test('Traditional Chinese converts complete course phrases locally',()=>{const h=run();h.start();h.api.change('zh-TW');assert.equal(h.api.translate('大学物理（A类）与软件工程'),'大學物理（A類）與軟件工程');assert.equal(h.requests(),0);});
test('school course text is never partially translated by UI fragments',()=>{const h=run(),school=h.rootNode.append(new Element('SPAN',{'data-school-text':''})),text=school.append({nodeType:3,nodeValue:'课程查询与运行记录'});h.start();h.api.change('en');assert.equal(text.nodeValue,'课程查询与运行记录');h.api.change('zh-TW');assert.equal(text.nodeValue,'課程查詢與運行記錄');});
test('native language menu names and course identifiers stay unchanged',()=>{const h=run(),menu=h.rootNode.append(new Element('SELECT',{'data-no-translate':''})),name=menu.append({nodeType:3,nodeValue:'简体中文'}),code=h.node('PHY1262');h.start();h.api.change('en');assert.equal(name.nodeValue,'简体中文');assert.equal(code.nodeValue,'PHY1262');});
test('locale survives reload, unsupported previous languages fall back safely',()=>{const h=run('fr');h.start();assert.equal(h.api.locale(),'zh-CN');assert.equal(h.storage['sjtu-language'],'zh-CN');h.api.change('en');assert.equal(h.storage['sjtu-language'],'en');const old=run('ja');old.start();assert.equal(old.api.locale(),'zh-CN');old.api.change('de');assert.equal(old.api.locale(),'zh-CN');});
test('desktop controls work without a course translation model',()=>{
 const h=run();h.start();h.api.change('en');
 for(const label of ['管理学校连接','停止监测','连接学校','更新课程列表','同时刷新已有课程详细信息','继续登录','确认并打开选课页 ↗','仅确认，留在助手']){
  const text=h.api.translate(label);
  assert.ok(text.trim());assert.doesNotMatch(text,/[一-鿿]/);
 }
 assert.equal(h.requests(),0);
});
console.log(JSON.stringify({tests:count,passed:count,networkRequests:0}));
