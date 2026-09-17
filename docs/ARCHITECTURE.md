# 架构

本文描述当前 1.1.3 实现。后续的个人目录、范围选择与目标监测设计见 [产品需求](PRODUCT_REQUIREMENTS.md) 和 [个人课程目录方案](PERSONAL_CATALOG.md)，尚未接入下面的数据链路。

**产品整体定位为可独立部署的软件系统，至少支持 macOS/Windows。** 浏览器扩展属于网页连接组件。Mac 是当前实现和验证环境，目标架构需从现在分离共享核心、平台服务、浏览器连接与安装分发；详见 [部署与分发要求](DEPLOYMENT_REQUIREMENTS.md)。

```mermaid
flowchart LR
    Page[学校选课页面] --> Reader[reader.js 页面读取]
    Reader --> Worker[worker.js 扩展协调]
    Worker <-->|本机 WebSocket| Server[server.py]
    Server --> Detector[detector.py 人数与基线]
    Detector --> Server
    Server <-->|本机 HTTP| UI[static 观察台]
    Server --> Native[macOS 原生提醒]
    UI --> BrowserAudio[浏览器备用铃声]
```

## 扫描与故障

扩展在专用页面中正常操作分类、查询与分页。每批数据校验轮次身份、新鲜度和页面读取状态，再交给服务比较。服务、扩展和页面读取器分别设有时间限制；失败保留已接收的数据并显示故障，避免无限等待。

当前通信协议为 `selection_drop_v2`。日志和配对配置在服务目录下的 `runtime/`，默认监听 `127.0.0.1:17321`。本机修改请求需经过来源及配对令牌校验。

## 提醒确认

有效人数下降或明确的满额转未满触发提醒。同一事件合并窗口内的变化合并展示。确认操作匹配事件身份并停止铃声；确认前采集但迟到的数据不进入新基线。每个教学班确认后的首次有效新读取用于建立基线，后续读取再比较。

## 当前部署边界

启动器、原生音频与通知面向 macOS。扩展选择器和类别结构针对当前 SJTU 页面。浏览器备用铃声依赖用户先启用音频，并保持观察台打开。详细待改进项见路线图。
