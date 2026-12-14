/* Pure, response-based school adapter. No browser actions or credentials here. */
(() => {
  'use strict';
  const error = (message,reason) => Object.assign(new Error(message), {kind:'dom',reason});
  const id = value => {
    if (typeof value !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(value)) throw error('查询返回了无法识别的课程或教学班编号。','invalid_id');
    return /^[a-f0-9]{32}$/i.test(value) ? value.toLowerCase() : value;
  };
  const integer = value => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 && value <= 1000000 ? value
    : typeof value === 'string' && /^\d{1,6}$/.test(value) ? Number(value) : null;
  function parseList(data, start, size = 10) {
    if (!data || data.flag !== '1' || !Array.isArray(data.tmpList)) throw error('课程列表响应格式发生变化，未将异常响应当作空目录。');
    if (!Number.isSafeInteger(start) || start < 1 || !Number.isSafeInteger(size) || size < 1 || size > 100 || data.tmpList.length > 5000) throw error('课程分页范围不受支持。');
    const groups = new Map(), classIds = new Set(), ranks = new Map();
    for (const raw of data.tmpList) {
      if (!raw || typeof raw !== 'object') throw error('课程列表包含无效条目。');
      const courseId = id(raw.kch_id), classId = id(raw.jxb_id), rank = integer(raw.kcrow);
      if (rank === null || rank < start || rank >= start + size || classIds.has(classId)) throw error('课程分页出现重复教学班或越界序号。');
      if (ranks.has(rank) && ranks.get(rank) !== courseId) throw error('课程分页序号与课程不一致。');
      ranks.set(rank, courseId); classIds.add(classId);
      if (!groups.has(courseId)) groups.set(courseId, {id: courseId, requestId: raw.kch_id, rank, rows: []});
      if (groups.get(courseId).rank !== rank) throw error('同一课程出现在多个分页序号。');
      for (const key of ['kch', 'kcmc', 'jxbmc']) if (typeof raw[key] !== 'string' || !raw[key].trim()) throw error('课程列表缺少名称或课程号。');
      // Only retain required course data, never arbitrary server metadata.
      const row = Object.fromEntries(['kch', 'kcmc', 'jxbmc', 'yxzrs', 'xf', 'jxbxf', 'cxbj', 'fxbj'].map(k => [k, raw[k]]));
      groups.get(courseId).rows.push({...row, kch_id: courseId, jxb_id: classId});
    }
    const courses = [...groups.values()].sort((a, b) => a.rank - b.rank);
    if (courses.length > size || courses.some((c, i) => c.rank !== start + i)) throw error('课程分页序号不连续，无法确认是否完整。');
    return {courses, terminal: courses.length < size, next: start + size};
  }
  function mergeDetails(course, data, category, plainText, at, stateFor = () => 'unknown') {
    if (!Array.isArray(data)) throw error('详情响应结构无法识别。','invalid_shape');
    if (data.length !== course.rows.length) throw error('教学班详情数量与列表不一致，保留为未完成。','different_count');
    const details = new Map();
    for (const item of data) {
      if (!item || typeof item !== 'object') throw error('教学班详情格式无效。');
      const key = id(item.jxb_id);
      if (details.has(key)) throw error('教学班详情包含重复编号。');
      details.set(key, item);
    }
    const fields = {schedule: ['sksj', '上课时间'], location: ['jxdd', '教学地点'], department: ['kkxymc', '开课学院'],
      campus: ['xqumc', '校区'], courseType: ['kcxzmc', '课程性质'], teachingLanguage: ['skfsmc', '授课语言'], notes: ['xkbz', '选课备注']};
    return course.rows.map(row => {
      const detail = details.get(row.jxb_id);
      if (!detail) throw error('详情教学班编号与列表不匹配。','missing_id');
      if (!['jxbrl','jsxx','sksj','jxdd'].some(k=>typeof detail[k]==='string'||typeof detail[k]==='number'))
        throw error('详情未包含可识别的容量或教学信息。','missing_fields');
      const teacherText = String(detail.jsxx ?? '').split(';').filter(Boolean).map(t => {
        const pieces = t.split('/');
        if (pieces.length < 2) return plainText(t);
        return pieces.slice(1).map(plainText).filter(Boolean).join(' / ');
      }).join('；');
      const effectiveRow = {...row, yxzrs: detail.yxzrs === undefined ? row.yxzrs : detail.yxzrs};
      const selection = integer(effectiveRow.yxzrs), capacity = integer(detail.jxbrl);
      const credit = String(detail.xf ?? row.jxbxf ?? row.xf ?? '');
      const credits = /^\d+(?:\.\d+)?$/.test(credit) && Number(credit) <= 1000 ? Number(credit) : null;
      const displayState = stateFor(effectiveRow, detail);
      const result = {id: row.jxb_id, code: row.kch, name: plainText(row.kcmc), className: plainText(row.jxbmc),
        queryRefs: {[category.id]: {courseId: course.requestId, cxbj: String(row.cxbj), fxbj: String(row.fxbj)}},
        categoryIds: [category.id], categoryLabels: [category.label], teachers: teacherText, selection, capacity,
        credits, displayState, detailsAt: at, observedAt: detail.yxzrs === undefined ? (course.observedAt ?? at) : at, detailsComplete: true, detailFields: {'上课教师': teacherText}};
      for (const [key, [source, label]] of Object.entries(fields)) {
        result[key] = plainText(String(detail[source] ?? ''));
        result.detailFields[label] = result[key];
      }
      for (const [key,label] of Object.entries({kclbmc:'课程类别',jxms:'教学模式',jxbzc:'教学班组成',kssj:'考试时间',dsfrl:'待释放容量',sjsfsj:'实际释放时间',yqmc:'园区',kcgsmc:'课程归属'})) {
        if (typeof detail[key] === 'string') result.detailFields[label] = plainText(detail[key]);
      }
      result.detailFields['教学班'] = result.className;
      result.detailFields['学分'] = credits === null ? '' : String(credits);
      result.detailFields['已选人数'] = selection === null ? '未能确认' : String(selection);
      result.detailFields['容量'] = capacity === null ? '未能确认' : String(capacity);
      return result;
    });
  }
  const api = Object.freeze({id, integer, parseList, mergeDetails});
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else globalThis.SJTUQueryData = api;
})();
