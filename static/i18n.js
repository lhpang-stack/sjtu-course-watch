/* Offline interface localization and local Chinese script conversion. No network requests. */
'use strict';
(()=>{
 const locales=['zh-CN','zh-TW','en','fr'];
 let locale='zh-CN';try{const saved=localStorage.getItem('sjtu-language');if(locales.includes(saved))locale=saved;}catch{}
 const traditional=OpenCC.Converter({from:'cn',to:'tw'});
 const dictionaries=globalThis.SJTU_MESSAGES;
 const textSources=new WeakMap(),attributeSources=new WeakMap();
 const escape=s=>s.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');
 let pattern=null,entries={};
 function rebuild(){entries={...(dictionaries[locale]||{})};const keys=Object.keys(entries).sort((a,b)=>b.length-a.length);pattern=keys.length?new RegExp(keys.map(escape).join('|'),'gu'):null;}
 function translate(input){const value=String(input??'');if(locale==='zh-CN')return value;if(locale==='zh-TW')return traditional(value);let result=pattern?value.replace(pattern,key=>entries[key]):value;if(locale==='en')result=result.replace(/\b1 classes\b/g,'1 class').replace(/\b1 pages\b/g,'1 page').replace(/\b1 items\b/g,'1 item');if(locale==='fr')result=result.replace(/\b1 groupes\b/g,'1 groupe').replace(/\b1 pages\b/g,'1 page').replace(/\b1 éléments\b/g,'1 élément');return result;}
 function visit(root){
  if(!root)return;
  if(root.nodeType===3){const current=root.nodeValue,prior=textSources.get(root);const source=prior&&current===prior.output?prior.source:current;const school=root.parentElement?.closest('[data-school-text]');const output=school&&['en','fr'].includes(locale)?(entries[source]||source):translate(source);textSources.set(root,{source,output});if(current!==output)root.nodeValue=output;return;}
  if(root.nodeType!==1&&root.nodeType!==9)return;
  if(root.nodeType===1){if(['SCRIPT','STYLE','CODE','TEXTAREA'].includes(root.tagName)||root.closest('[data-no-translate]'))return;
   for(const attr of ['aria-label','title','placeholder']){if(!root.hasAttribute(attr))continue;let saved=attributeSources.get(root);if(!saved){saved={};attributeSources.set(root,saved);}const current=root.getAttribute(attr),prior=saved[attr];const source=prior&&current===prior.output?prior.source:current,output=translate(source);saved[attr]={source,output};if(current!==output)root.setAttribute(attr,output);}
  }
  for(const child of root.childNodes)visit(child);
 }
 const observer=new MutationObserver(records=>{observer.disconnect();for(const record of records)visit(record.target);observe();});
 function observe(){observer.observe(document.documentElement,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['title','aria-label','placeholder']});}
 function apply(){observer.disconnect();document.documentElement.lang=locale;visit(document.documentElement);observe();}
 function change(value){if(!locales.includes(value))return;locale=value;rebuild();try{localStorage.setItem('sjtu-language',locale);}catch{}apply();document.dispatchEvent(new Event('sjtu-language-change'));}
 document.addEventListener('DOMContentLoaded',()=>{
  const select=document.getElementById('languageSetting');select.value=locale;select.onchange=()=>change(select.value);
  rebuild();apply();
 });
 globalThis.SJTUI18n={translate,locale:()=>locale,change,traditional};rebuild();
})();
