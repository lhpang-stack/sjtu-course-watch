# SJTU选课助手

在自己的电脑上监测上海交通大学选课页面中的可见教学班。目标出现有效的未满名额时，发出弹窗与持续铃声，由用户自行前往学校页面选课。

**当前版本：1.0.1。** 以 1.0.0 为统一起点，Mac 与 Windows 共同维护。本项目为非官方工具，不自动选课或退课。

**1.1.0 正在开发验证，尚未正式发布。** 新客户端使用应用内置的学校登录与查询页面，不依赖外部浏览器或插件；课程文本通过随包模型在本机翻译为英语、法语。开发分支的包尚需学校真实环境验收。

## 下载与使用

从 [Releases](https://github.com/lhpang-stack/sjtu-course-watch/releases/latest) 下载对应平台的 ZIP：

| 平台 | 安装包 |
| --- | --- |
| macOS · Apple Silicon | `SJTU-Course-Watch-1.0.1-macOS-arm64.zip` |
| Windows · x64 | `SJTU-Course-Watch-1.0.1-Windows-x64.zip` |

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

```text
src/sjtu_course_watch/          应用源码包
├── launcher.py                启动与进程管理
├── server.py                  本机服务与通信
├── product.py                 监测业务流程
├── catalog.py / detector.py   课程数据与底层检测
├── platform_*.py              系统接口与文件位置
├── version.py                 共享版本与协议
└── resources/                 随应用交付的资源
    ├── web/                   助手界面与离线翻译
    ├── extension/             浏览器连接器
    └── audio/                 提醒声音
scripts/                       开发启动、测试、构建与验证命令
tests/                         Python、界面、语言和扩展测试
packaging/                     Mac / Windows 打包配置与安装说明
docs/                          使用、架构和发布说明
licenses/                      第三方许可
.github/                       双系统 CI 与 PR 模板
```

本机运行数据不在源码树中；构建中间文件与发布包分别放在被忽略的 `build/`、`dist/`。

## 开发

```sh
python -m pip install -r packaging/requirements-desktop.txt
python scripts/prepare_translation_models.py
```

模型默认准备在 `build/translation-models/models`；源码运行需将 `SJTU_TRANSLATION_MODELS` 环境变量设为该绝对路径。发布包自带模型，无需设置此变量。

```sh
python scripts/run_app.py
python -X utf8 scripts/run_tests.py
```

源码服务使用 Python 标准库；测试另需 Node.js。开发流程见 [CONTRIBUTING.md](CONTRIBUTING.md)，技术结构见 [架构说明](docs/ARCHITECTURE.md)，构建及版本流程见 [发布说明](docs/RELEASE.md)。所有产品改动从同一源码分别验证和构建 Mac、Windows 两套包。

[更新记录](CHANGELOG.md) · [第三方许可](licenses/README.md)
