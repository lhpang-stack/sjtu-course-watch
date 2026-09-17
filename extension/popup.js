'use strict';
const $ = id => document.getElementById(id);
async function send(message) {
  const response = await chrome.runtime.sendMessage(message);
  if (!response?.ok) throw new Error(response?.message || '扩展暂时不可用，请重开弹窗。');
  return response;
}
async function refresh() {
  try {
    const {status} = await send({type: 'popup_status'});
    $('status').textContent = status.connected ? (status.busy ? '已连接 · 正在查询' : '已连接本机程序') : (status.paired ? '等待本机程序连接' : '尚未配对');
    $('status').className = 'status ' + (status.connected ? 'ok' : '');
    $('detail').textContent = status.lastError || (status.lastSampleAt ? '上次读取：' + new Date(status.lastSampleAt * 1000).toLocaleTimeString('zh-CN') : '配对后，请在控制台读取个人课程目录。');
    $('selection').disabled = !status.tabs?.selection;
    $('restore').disabled = status.busy || !status.tabs?.selection;
  } catch (error) { $('message').textContent = error.message; }
}
$('pair').addEventListener('click', async () => {
  try {
    await send({type: 'popup_pair', token: $('token').value.trim()});
    $('token').value = '';
    $('message').textContent = '已保存。连接通常在几秒内完成。';
    await refresh();
  } catch (error) { $('message').textContent = error.message; }
});
$('dashboard').addEventListener('click', () => chrome.tabs.create({url: 'http://127.0.0.1:17321/'}));
$('restore').addEventListener('click', async () => {
  try {
    await send({type: 'popup_restore'});
    $('message').textContent = '已重新打开专用课程页面。加载完成后，请回控制台重新读取课程目录。';
    await refresh();
  } catch (error) { $('message').textContent = error.message; }
});
for (const role of ['selection']) $(role).addEventListener('click', async () => {
  try { await send({type: 'popup_show', role}); } catch (error) { $('message').textContent = error.message; }
});
refresh();
setInterval(refresh, 1500);
