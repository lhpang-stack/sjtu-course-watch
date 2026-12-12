/* Parameters transcribed from the school's queryCourse/loadCoursesByPaged/loadJxbxxZzxk.
 * Each category's returned inputs override only that category's snapshot; never the page. */
(() => {
  'use strict';
  const LIST = 'rwlx xklc xkly bklx_id sfkkjyxdxnxq kzkcgs xqh_id jg_id njdm_id_1 zyh_id_1 gnjkxdnj zyh_id zyfx_id njdm_id bh_id bjgkczxbbjwcx xbm xslbdm mzm xz ccdm xsbj sfkknj sfkkzy kzybkxy sfznkx zdkxms sfkxq bhbcyxkjxb sfkcfx kkbk kkbkdj bklbkcj sfkgbcx sfrxtgkcxd xkkz_xh tykczgxdcs xkxnm xkxqm kklxdm bbhzxjxb zxgbxkkg xkkz_id rlkz xkzgbj'.split(' ');
  const DETAIL = 'rwlx xkly bklx_id sfkkjyxdxnxq kzkcgs xqh_id jg_id zyh_id zyfx_id txbsfrl njdm_id bh_id xbm xslbdm mzm xz ccdm xsbj sfkknj gnjkxdnj sfkkzy kzybkxy sfznkx zdkxms sfkxq bhbcyxkjxb sfkcfx bbhzxjxb kkbk kkbkdj bklbkcj xkxnm xkxqm xkxskcgskg rlkz cdrlkz cxcykclxxskg rlzlkz kklxdm jxbzcxskg zxgbxkkg xklc xkkz_id'.split(' ');
  const EXTRA = 'xszxzt jxbzbkg jxbzb jxbzhkg zh xkmcjzxskcs xkkzrlsrlmxsfs xxdm'.split(' ');
  const requiredCategory = 'rwlx xklc xkly bklx_id sfkkjyxdxnxq kzkcgs gnjkxdnj bjgkczxbbjwcx sfkknj sfkkzy kzybkxy sfznkx zdkxms sfkxq bhbcyxkjxb sfkcfx kkbk kkbkdj bklbkcj sfkgbcx sfrxtgkcxd tykczgxdcs bbhzxjxb zxgbxkkg rlkz xkzgbj txbsfrl xkxskcgskg cdrlkz cxcykclxxskg rlzlkz jxbzcxskg'.split(' ');
  const fail = () => Object.assign(new Error('学校类别查询参数缺失或结构发生变化，请重新打开选课页。'), {kind:'context'});
  function snapshot(root) {
    const result = {};
    for (const name of new Set([...LIST, ...DETAIL, ...EXTRA])) {
      const element = root.querySelector('[id="' + (name === 'jg_id' ? 'jg_id_1' : name) + '"]');
      if (element && 'value' in element) result[name] = String(element.value);
    }
    return result;
  }
  function categoryArgs(tab) {
    const match = tab.getAttribute('onclick')?.match(/^\s*queryCourse\(this\s*,\s*'([A-Za-z0-9_-]+)'\s*,\s*'([A-Za-z0-9_-]+)'\s*,\s*'([A-Za-z0-9_-]*)'\s*,\s*'([A-Za-z0-9_-]*)'\s*,\s*'([A-Za-z0-9_-]*)'\s*\)\s*;?\s*$/);
    if (!match) throw fail();
    return Object.fromEntries(['kklxdm','xkkz_id','njdm_id','zyh_id','xkkz_xh'].map((key,i)=>[key,match[i+1]]));
  }
  function display(base, args) {
    if (base.xszxzt === undefined) throw fail();
    return {xkkz_id:args.xkkz_id, xszxzt:base.xszxzt, kklxdm:args.kklxdm, njdm_id:args.njdm_id, zyh_id:args.zyh_id, kspage:'0',jspage:'0'};
  }
  function combine(base, args, categoryInputs) {
    if (requiredCategory.some(key => categoryInputs[key] === undefined)) throw fail();
    const values = {...base, ...categoryInputs, ...args};
    if ([...LIST,...DETAIL].some(key => values[key] === undefined)) throw fail();
    return values;
  }
  function list(values, start, keyword = '') {
    const size = values.xkmcjzxskcs ? Number(values.xkmcjzxskcs) : 10;
    if (!Number.isSafeInteger(size) || size < 1 || size > 100 || !Number.isSafeInteger(start) || start < 1) throw fail();
    const params = Object.fromEntries(LIST.map(k=>[k,values[k]]));
    if (values.jxbzbkg === '1') { if(values.jxbzb === undefined) throw fail(); params.jxbzb = values.jxbzb; }
    if (values.jxbzhkg === '1') { if(values.zh === undefined) throw fail(); params.zh = values.zh; }
    if (keyword) params['filter_list[0]'] = keyword;
    return {params:{...params,kspage:String(start),jspage:String(start+size-1)},size};
  }
  function detail(values, course) {
    if (!course.rows.length || course.rows.some(r=>r.cxbj !== course.rows[0].cxbj || r.fxbj !== course.rows[0].fxbj)) throw fail();
    const first = course.rows[0];
    if (first.cxbj === undefined || first.fxbj === undefined) throw fail();
    return {...Object.fromEntries(DETAIL.map(k=>[k,values[k]])),kch_id:course.requestId,cxbj:String(first.cxbj),fxbj:String(first.fxbj)};
  }
  function displayState(values, row, detail) {
    // Use the same strict count parser as mergeDetails, without coercing arrays or null.
    const {integer} = globalThis.SJTUQueryData || require('./query-data.js');
    const n=integer(row.yxzrs), capacity=integer(detail.jxbrl);
    if (n === null || capacity === null || values.xxdm !== '10248') return 'unknown';
    if (capacity > 0 && n < capacity) return 'numeric';
    return values.xkkzrlsrlmxsfs !== undefined && values.xkkzrlsrlmxsfs !== '1' && ['rlkz','cdrlkz','rlzlkz'].some(k=>values[k]==='1') ? 'full' : 'unknown';
  }
  const api=Object.freeze({snapshot,categoryArgs,display,combine,list,detail,displayState});
  if(typeof module!=='undefined'&&module.exports)module.exports=api;else globalThis.SJTUQueryContext=api;
})();
