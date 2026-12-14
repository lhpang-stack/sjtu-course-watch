/* Same-origin, read-only HTTP transport. Never accepts an arbitrary URL. */
(() => {
  'use strict';
  const PATHS = Object.freeze({category: '/xsxk/zzxkyzb_cxZzxkYzbDisplay.html', list: '/xsxk/zzxkyzb_cxZzxkYzbPartDisplay.html', detail: '/xsxk/zzxkyzbjk_cxJxbWithKchZzxkYzb.html'});
  const failure = (kind, message) => Object.assign(new Error(message), {kind});
  async function request(kind, params, {signal, fetcher = fetch, timeoutMs = 18000} = {}) {
    if (!Object.hasOwn(PATHS, kind)) throw failure('dom', '请求不在只读查询范围内。');
    if (!params || Object.getPrototypeOf(params) !== Object.prototype || Object.keys(params).some(k => /cookie|password|token|do_jxb|csrf/i.test(k))) throw failure('dom', '只读查询参数不受支持。');
    if (signal?.aborted) throw failure('busy', '查询已取消。');
    const controller = new AbortController();
    const abort = () => controller.abort();
    signal?.addEventListener('abort', abort, {once: true});
    const timer = setTimeout(abort, timeoutMs);
    try {
      const response = await fetcher(PATHS[kind] + '?gnmkdm=N253512', {method: 'POST', credentials: 'same-origin',
        cache: 'no-store', redirect: 'manual', signal: controller.signal,
        headers: {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8', 'X-Requested-With': 'XMLHttpRequest'},
        body: new URLSearchParams(params).toString()});
      // Fetch hides the destination of a manual redirect. Never follow it or replay the POST.
      if (controller.signal.aborted) throw failure(signal?.aborted ? 'busy' : 'network', '查询已取消或超时。');
      if (response.type === 'opaqueredirect' || [301, 302, 303, 307, 308].includes(response.status))
        throw failure('auth', '学校查询发生跳转，请检查学校登录状态后再继续。');
      if (response.status === 401 || response.status === 403) throw failure('auth', '学校拒绝了查询，请检查登录状态与访问权限。');
      if (response.status === 429 || response.status === 503) {
        const error = response.status === 429
          ? failure('rate_limit', '学校提示查询过于频繁，已停止本轮请求。')
          : failure('network', '学校系统暂不可用，请稍后重新检查。');
        const header = response.headers?.get?.('Retry-After')?.trim() || '';
        const seconds = /^\d+$/.test(header) ? Number(header) :
          /GMT$/i.test(header) ? Math.ceil((Date.parse(header) - Date.now()) / 1000) : 0;
        if (Number.isSafeInteger(seconds) && seconds > 0) error.retryAfterSeconds = seconds;
        throw error;
      }
      if (!response.ok) throw failure('network', `学校查询返回 HTTP ${response.status}，本轮未读取的数据不会记为空。`);
      const raw = await response.text();
      if (controller.signal.aborted) throw failure(signal?.aborted ? 'busy' : 'network', '查询已取消或超时。');
      if (raw.length > 10000000) throw failure('dom', '学校查询响应超出允许大小。');
      // Only inspect top-level notices. Course names and notes are data.
      let data, notice;
      try {
        data = JSON.parse(raw);
        notice = typeof data === 'string' ? data :
          [data?.message, data?.msg, data?.error, data?.errorMessage].filter(v => typeof v === 'string').join(' ');
      } catch {
        const markup = raw.replace(/<!--[\s\S]*?-->|<(script|style|template)\b[^>]*>[\s\S]*?<\/\1\s*>/gi, ' ');
        if (/<input\b[^>]*\btype\s*=\s*["']?password\b/i.test(markup)) throw failure('auth', '学校会话已失效，请重新登录。');
        notice = markup.replace(/<[^>]*>/g, ' ').replace(/&nbsp;|&#160;/gi, ' ');
      }
      const compact = notice.replace(/\s/g, '');
      if (/(?:登录|会话|session).{0,12}(?:过期|失效|超时)|请.{0,6}重新登录|未登录/i.test(compact)) throw failure('auth', '学校会话已失效，请重新登录。');
      if (/操作过于频繁|访问过于频繁|请求过于频繁|toomanyrequests/i.test(compact)) throw failure('rate_limit', '学校提示查询过于频繁，已停止本轮请求。');
      if (/系统正在维护|系统维护中|系统暂不可用|服务暂不可用/.test(compact)) throw failure('network', '学校系统暂不可用，请稍后重新检查。');
      if (compact.includes('当前不属于选课阶段')) throw failure('outside_period', '当前不在选课阶段');
      if (kind === 'category') return raw;
      if (kind === 'detail' && (data === '0' || data === 0))
        throw failure('auth', '教学信息服务网拒绝了教学班查询，已停止读取。');
      if (data !== undefined) return data;
      throw failure('dom', '学校返回了非预期内容，未将其视为空结果。');
    } catch (e) {
      if (e.kind) throw e;
      throw failure(signal?.aborted ? 'busy' : 'network', signal?.aborted ? '查询已取消。' : '学校查询连接失败或超时，请检查网络与登录状态。');
    } finally { clearTimeout(timer); signal?.removeEventListener('abort', abort); }
  }
  const api = Object.freeze({request});
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else globalThis.SJTUQueryTransport = api;
})();
