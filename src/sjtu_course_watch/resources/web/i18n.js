/* Interface localization and course translation via the local desktop service. */
'use strict';
(()=>{
 const locales=['zh-CN','zh-TW','en'];
 let locale='zh-CN';try{const saved=localStorage.getItem('sjtu-language');if(locales.includes(saved))locale=saved;else if(saved)localStorage.setItem('sjtu-language',locale);}catch{}
 const traditional=OpenCC.Converter({from:'cn',to:'tw'});
 const dictionaries=globalThis.SJTU_MESSAGES;
 const textSources=new WeakMap(),attributeSources=new WeakMap();
 const escape=s=>s.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');
 let pattern=null,entries={};
 let revision=0;
 let translationConfig=null,translationTimer=null,translationBusy=false;
 const translated=new Map(),queued=new Map(),failed=new Set();
 const han=/[\u3400-\u9fff]/u;
 const keyFor=(language,kind,value)=>JSON.stringify([language,kind,value]);
 function dynamic(source,kind='text'){
  if(!translationConfig?.available||locale!=='en'||!han.test(source))return source;
  if(source.length>4000){
   const parts=source.match(/[\s\S]{1,2000}/g).map(part=>dynamic(part,kind));
   return parts.includes('…')?'…':parts.join(' ');
  }
  const key=keyFor(locale,kind,source);
  if(translated.has(key))return translated.get(key);
  queued.set(key,{language:locale,kind,text:source});
  if(!translationTimer&&!translationBusy)translationTimer=setTimeout(flushTranslations,30);
  return '…';
 }
 async function flushTranslations(){
  translationTimer=null;if(translationBusy||!translationConfig?.available||!queued.size)return;
  translationBusy=true;const batch=[],keys=[];let length=0;
  for(const [key,item] of queued){if(item.language!==locale)continue;if(batch.length===32||length+item.text.length>16000)break;keys.push(key);batch.push(item);length+=item.text.length;}
  if(!batch.length){translationBusy=false;return;}
  // Keep in-flight keys in the map so rendering again cannot enqueue duplicates.
  try{
   const response=await fetch('/api/translate',{method:'POST',headers:{'Content-Type':'application/json','X-Watch-Token':translationConfig.token},body:JSON.stringify({locale:batch[0].language,items:batch.map(({text,kind})=>({text,kind}))})});
   if(!response.ok)throw Error('Offline translation failed');
   const result=await response.json();
   if(!Array.isArray(result.translations)||result.translations.length!==batch.length||result.translations.some(value=>typeof value!=='string'||!value.trim()))throw Error('Invalid translation result');
   for(let i=0;i<keys.length;i++)translated.set(keys[i],result.translations[i]);
  }catch{
   for(let i=0;i<keys.length;i++){
    failed.add(keys[i]);
    translated.set(keys[i],batch[i].text+' (Translation unavailable)');
   }
  }finally{
   for(const key of keys)queued.delete(key);
   revision++;translationBusy=false;apply();
   if(queued.size&&!translationTimer)translationTimer=setTimeout(flushTranslations,30);
  }
 }
 function configureTranslation(value){const changed=!!value?.available!==!!translationConfig?.available;translationConfig=value;if(changed)apply();}
 function rebuild(){entries={...(dictionaries[locale]||{})};const keys=Object.keys(entries).sort((a,b)=>b.length-a.length);pattern=keys.length?new RegExp(keys.map(escape).join('|'),'gu'):null;}
 function translate(input){const value=String(input??'');if(locale==='zh-CN')return value;if(locale==='zh-TW')return traditional(value);let result=pattern?value.replace(pattern,key=>entries[key]):value;if(locale==='en')result=result.replace(/\b1 classes\b/g,'1 class').replace(/\b1 pages\b/g,'1 page').replace(/\b1 items\b/g,'1 item');return result;}
 function visit(root){
  if(!root)return;
  if(root.nodeType===3){const current=root.nodeValue,prior=textSources.get(root);const source=prior&&current===prior.output?prior.source:current;const school=root.parentElement?.closest('[data-school-text]');const known=school&&locale==='en'?(entries[source]||source):translate(source);const kind=root.parentElement?.closest('[data-translation-kind]')?.getAttribute('data-translation-kind')||'text';const output=translationConfig?.available&&locale==='en'&&han.test(known)?dynamic(source,kind):known;textSources.set(root,{source,output});if(current!==output)root.nodeValue=output;return;}
  if(root.nodeType!==1&&root.nodeType!==9)return;
  if(root.nodeType===1){if(['SCRIPT','STYLE','CODE','TEXTAREA'].includes(root.tagName)||root.closest('[data-no-translate]'))return;
   for(const attr of ['aria-label','title','placeholder']){if(!root.hasAttribute(attr))continue;let saved=attributeSources.get(root);if(!saved){saved={};attributeSources.set(root,saved);}const current=root.getAttribute(attr),prior=saved[attr];const source=prior&&current===prior.output?prior.source:current,known=translate(source),output=translationConfig?.available&&locale==='en'&&han.test(known)?dynamic(source):known;saved[attr]={source,output};if(current!==output)root.setAttribute(attr,output);}
  }
  for(const child of root.childNodes)visit(child);
 }
 const observer=new MutationObserver(records=>{
  observer.disconnect();
  try{
   // A batch can append thousands of rows to one parent. Visit new subtrees once.
   const roots=new Set();
   for(const record of records){
    if(record.type==='childList'){
     for(const child of record.addedNodes)roots.add(child);
    }else roots.add(record.target);
   }
   for(const node of roots){
    if(node.isConnected===false)continue;
    let parent=node.parentElement;
    while(parent&&!roots.has(parent))parent=parent.parentElement;
    if(parent||node.parentElement?.closest('[data-no-translate],script,style,code,textarea'))continue;
    visit(node);
   }
  }finally{observe();}
 });
 function observe(){observer.observe(document.documentElement,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['title','aria-label','placeholder']});}
 function apply(){observer.disconnect();document.documentElement.lang=locale;visit(document.documentElement);observe();}
 function change(value){
  if(!locales.includes(value))return;
  // Retry failed text on explicit return to English, never on each status poll.
  if(value==='en'&&locale!=='en'&&failed.size){
   for(const key of failed)translated.delete(key);
   failed.clear();revision++;
  }
  locale=value;rebuild();try{localStorage.setItem('sjtu-language',locale);}catch{}apply();document.dispatchEvent(new Event('sjtu-language-change'));}
 document.addEventListener('DOMContentLoaded',()=>{
  const select=document.getElementById('languageSetting');select.value=locale;select.onchange=()=>change(select.value);
  rebuild();apply();
 });
 // Match exactly the strings shown for school data, without queuing translations
 // for thousands of off-screen records just because a search was typed.
 function lookup(value,kind='text'){
  const original=String(value??'');
  if(locale==='zh-CN'||locale==='zh-TW')return translate(original);
  const cached=translated.size?translated.get(keyFor(locale,kind,original)):undefined;
  return cached??entries[original]??original;
 }
 globalThis.SJTUI18n={translate,lookup,revision:()=>revision,locale:()=>locale,change,traditional,configureTranslation};rebuild();
})();
