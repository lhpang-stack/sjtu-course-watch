# 2.14.0 双系统并轨记录

日期：2026-09-19。

## 来源

- Mac：mac-ui-20260919，共享源码及最新十项界面改进。
- Windows：SJTU-Course-Watch-Windows-to-Mac-2026-09-19-r2.zip，SHA-256 `60859abc85fe24f40532527a16867c0b57b26eb6ee39702c9a61379e064d85fa`。外层及所有内部清单校验通过。
- 与原始交接源码逐项比对，无两边同时修改的冲突；保留原Git历史以及未提交的Mac功能。

## 合并范围

共享WebSocket支持文本分片、跨帧UTF-8、控制帧穿插和1MiB整体消息上限；保留取消与迟到结果保护。增加无正文的断线诊断。Windows专用能力通过platform_services隔离，Mac仍使用afplay/osascript。

Windows启动器保留端口独占探测、UTF-8、隐藏后台进程及启动错误提示。新增原生waveOut音量与释放、系统通知、独立exe打包和包级检查。一次性工作机安装与真实学校读取脚本保留在离线交接档案，没有加入可复用仓库或CI。

## 两套发行

统一版本2.14.0，分别生成：

- SJTU-Course-Watch-2.14.0-macOS-arm64.zip
- SJTU-Course-Watch-2.14.0-Windows-x64.zip

Windows包须保留exe与_internal目录；Mac包为完整app。构建和校验分别在原生系统执行，不能靠重命名旧包代替。同一工作流生成两个独立artifact；上传artifact不等同于创建GitHub Release。未配置Developer ID/Windows证书签名或Mac公证。

## 验证边界

Windows回传：216项Python、33个Node顶层测试、17项解压包检查；一次真实目录2335教学班/12类别完成及落盘，复用1499、补读836。上述证据属于历史2.13.0 Windows r2。

当前合并版在Mac通过216项Python回归、33个Node顶层测试（含82项界面与7项语言检查），并通过新app的解压、启动、退出、重启及队列保留检查。Windows合并版验证由CI原生runner执行，状态见对应提交的Actions结果。人工听音、所有浏览器、长期监测和休眠恢复仍须独立验收，不能由自动测试替代。不得上传课程正文、配对信息或用户缓存来补齐记录。
