# SJTU选课助手

在自己的电脑上监测上海交通大学选课页面中的可见教学班。目标出现有效的未满名额时，发出弹窗与持续铃声，由用户自行前往学校页面选课。

**当前版本：1.0.0。** 以已完成双系统整合的功能为起点重新编号，后续从此版本递增。本项目为非官方工具，不自动选课或退课。

## 下载与使用

从 [Releases](https://github.com/lhpang-stack/sjtu-course-watch/releases/latest) 下载对应平台的 ZIP：

| 平台 | 安装包 |
| --- | --- |
| macOS · Apple Silicon | `SJTU-Course-Watch-1.0.0-macOS-arm64.zip` |
| Windows · x64 | `SJTU-Course-Watch-1.0.0-Windows-x64.zip` |

程序自带运行时，无需安装 Python 或 Node.js。读取学校课程需要浏览器连接器和用户自己的学校登录会话，目前以 Chrome 为已验证方案。安装后在“学校连接”完成配对及登录，再到“监测中心”更新课程列表、选择目标并开始。

完整步骤见 [使用指南](docs/USAGE.md)。

## 功能

- 读取当前身份可见课程，支持分类浏览、搜索、教学班详情与增量更新。
- 按类别或单个教学班加入同一监测队列；停止监测、确认提醒后保留队列。
- 显示监测时长、最近有效读取、查询状态和系统日程。
- 支持深色、浅色、跟随系统主题，以及简体中文、繁体中文、英语、法语界面。
- 本机保存课程、队列和配对信息；不保存学校密码或 Cookie。

英语、法语中没有可靠译名的学校课程文本保留原文。程序依赖电脑、本机服务、浏览器及学校会话持续可用；查询失败、缺失人数不会被当作空位。

## 仓库结构

| 位置 | 内容 |
| --- | --- |
| 根目录 Python 模块 | 启动器、本机服务、课程与监测逻辑、平台接口 |
| `version.py` | 应用版本与桥接协议 |
| `extension/` | 浏览器连接器运行文件 |
| `static/`、`assets/` | 界面与声音资源 |
| `tests/` | Python、界面、语言及浏览器扩展回归 |
| `scripts/` | 测试、版本同步、构建与安装包验证 |
| `packaging/` | 双平台构建配置与随包安装说明 |
| `licenses/` | 第三方组件许可原文 |
| `docs/` | 使用、架构与发布说明 |

## 开发

```sh
python launcher.py
python -X utf8 scripts/run_tests.py
```

源码服务使用 Python 标准库；测试另需 Node.js。开发流程见 [CONTRIBUTING.md](CONTRIBUTING.md)，技术结构见 [架构说明](docs/ARCHITECTURE.md)，构建及版本流程见 [发布说明](docs/RELEASE.md)。所有产品改动从同一源码分别验证和构建 Mac、Windows 两套包。

[更新记录](CHANGELOG.md) · [第三方许可](licenses/README.md)
