# SJTU选课助手

在自己的电脑上监测上海交通大学当前身份可见的教学班。出现有效的未满名额时，用弹窗和铃声提醒；选课仍由用户在学校页面完成。

Mac 与 Windows 共用源码，分别构建安装包。本项目是非官方工具，不自动选课或退课。

## 安装独立桌面应用

应用自带浏览引擎与离线翻译模型，无需安装浏览器扩展或开发环境。

| 电脑 | 安装方式 |
| --- | --- |
| Apple Silicon Mac，macOS 14 起 | 打开磁盘映像，将 **SJTU选课助手** 拖入 **Applications**。等复制完成，推出映像，从“应用程序”启动。 |
| Windows 10 1809 起或 Windows 11，x64 | 运行 **SJTU选课助手-Windows-x64-Setup.exe**，完成后从开始菜单打开。使用免安装包时请完整解压 ZIP，保留同目录下的 `_internal` 文件夹，双击 **SJTU选课助手.exe**。 |

独立应用目前在本机构建和验证，仓库尚未提供对应的直接下载。GitHub 的源码压缩包不能直接安装。开发者可按[本机构建说明](packaging/README.md)生成安装包。

## 第一次使用

[打开使用教程和常见问题](docs/guides/HELP.md)。应用左侧的“帮助”页签也能离线查看并搜索这些问题。

1. 点击“连接学校”，在内置学校页面用 jAccount 完成认证。
2. 如果显示“不在选课阶段”，可以先测试提醒。开放后点击“重新检查”，核对身份、学期和选课阶段。
3. 在“课程库”点击“更新课程列表”。按代码前缀、星期和地点筛选。点选单班或用“全选”加入当前页，在“监测中心”启动提醒。
4. 打开“自主选课”，在教学信息服务网手动提交，等待学校反馈后点击“核对已选”。使用其他浏览器时请登录同一账号并刷新。

[使用指南](docs/guides/USAGE.md)  /  [实机验收](docs/development/ACCEPTANCE.md)

## 仓库导航

| 目录 | 内容 |
| --- | --- |
| `src/sjtu_course_watch/` | 启动、原生窗口、本机服务、课程与监测业务、平台接口、翻译 |
| `src/sjtu_course_watch/resources/` | 共用界面、只读查询器及兼容扩展、提醒声音 |
| `scripts/` | 统一启动、回归与版本同步入口 |
| `scripts/build/` | 两平台构建、模型准备、图标和许可收集、共用构建信息 |
| `scripts/check/` | 源码服务、解压安装包与兼容扩展检查 |
| `scripts/benchmarks/` | 使用合成数据的性能基准 |
| `packaging/` | 平台打包配置、安装说明、固定依赖和模型清单 |
| `docs/` | [说明文件索引](docs/README.md)：用户指南、架构、验收、发布 |
| `tests/` | Python、界面、本机翻译、通信和扩展回归 |
| `licenses/` | 需随包保留的第三方许可与声明 |
| `.github/` | 双系统 CI 与 PR 模板 |

`build/`、`dist/`、虚拟环境和个人运行数据均不提交到 Git。模型由固定清单下载并校验后随包提供，源码仓库不储存模型或 ZIP。第三方许可不作为开发残留删除。

## 开发入口

```sh
python scripts/run_app.py
python -X utf8 scripts/run_tests.py
python scripts/sync_version.py --check
```

独立客户端启动需要 Qt 与本机翻译依赖；离线回归只需要 Python 和 Node.js，不需要学校账号、模型或 Qt。依赖安装、模型准备及两系统启动方式见 [开发约定](CONTRIBUTING.md)。

[更新记录](CHANGELOG.md) · [架构](docs/development/ARCHITECTURE.md) · [第三方许可](licenses/README.md)
