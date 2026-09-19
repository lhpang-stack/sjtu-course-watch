# 架构

SJTU选课助手由本机服务、浏览器连接器和网页界面组成。Mac 与 Windows 共享业务代码，通过平台接口提供声音、通知与数据目录。

```mermaid
flowchart LR
    App[Mac / Windows 启动器] --> Service[本机服务]
    App --> Extension[稳定路径中的连接器]
    School[用户已登录的学校工作页] --> Reader[只读课程查询]
    Reader --> Extension
    Extension <-->|WebSocket| Service
    Service --> Catalog[个人课程与监测队列]
    Catalog --> Alert[名额判断与提醒]
    Service <-->|HTTP| UI[助手界面]
```

## 模块

下列 Python 文件均位于 `src/sjtu_course_watch/`，模块间使用包内相对导入。

| 模块 | 职责 |
| --- | --- |
| `launcher.py` | 启动、端口及版本检查、后台进程生命周期 |
| `server.py` | 本机 HTTP / WebSocket、配对校验、调度及提醒基础能力 |
| `product.py` | 目录更新、身份检查、监测队列、名额提醒与确认 |
| `catalog.py` | 课程字段校验、分类归属、目录完整性和持久化 |
| `platform_paths.py` | 各平台数据位置与连接器资源导出 |
| `platform_services.py` | Mac / Windows 原生声音与通知 |
| `version.py` | 共享应用版本及通信协议 |
| `resources/extension/` | 学校查询、分页、详情、任务期限与浏览器桥接 |
| `resources/web/` | 三页界面、队列、状态、主题和离线语言切换 |

`detector.py` 仍被底层服务及其回归使用；当前产品的目标名额判断由 `product.py` 负责。它属于代码依赖，不作为整理文档时的历史文件删除。

## 查询与提醒

主流程为 `idle → catalog → idle → monitor → alert → idle`，连接检查使用独立任务。目录只有完成全部可见范围的读取才允许开始监测。类别与单班选择合并并以教学班 ID 去重。

仅最新、身份一致且人数有效的未满读数触发提醒。提醒后停止新查询；确认停铃、关窗并结束本轮，保留队列。取消、事件 ID、轮次和时间校验防止迟到结果或重复确认影响新任务。每轮监测查询结果写入系统日程。

## 身份与通信

学校页面中的账号、学期和选课阶段用于绑定数据上下文；界面仅展示脱敏学号。身份改变停止旧任务并清除旧范围。恢复保存的目录不等于恢复登录，不自动开始监测。

服务只监听 `127.0.0.1`。修改请求检查来源和本机令牌；WebSocket 检查扩展来源、首帧配对及消息尺寸。传输支持合法文本分片、心跳和完整消息 UTF-8 校验。协议仍为 `catalog_monitor_v4`，版本起点调整不改变协议名称。

应用不保存学校密码、Cookie 或选课操作令牌，不发送选退课请求。用户学校会话保留在浏览器中。

## 资源与发布

运行资源集中在源码包的 `resources/`，安装包保留同样的相对布局；统一由 `platform_paths.resource_directory()` 定位，不依赖当前工作目录。用户数据仍保存在平台独立目录。连接器导出到稳定路径，升级后需浏览器重新加载。端口被其他版本占用时明确报错，不自动终止旧程序。

构建只收集源码和资源，不包含个人缓存。GitHub CI 执行双平台回归，再分别构建并验证解压后的原生包。详见 [发布说明](RELEASE.md)。
