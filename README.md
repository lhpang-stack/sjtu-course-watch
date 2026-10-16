# SJTU选课助手

在自己的电脑上监测上海交通大学当前身份可见的教学班。出现有效的未满名额时，用弹窗和铃声提醒；选课仍由用户在学校页面完成。

Mac 与 Windows 共用源码，分别构建安装包。本项目是非官方工具，不自动选课或退课。

<!-- version-status:start -->
| 状态 | 版本 | 获取方式 |
| --- | --- | --- |
| 已发布 | 1.0.1 | [GitHub Releases](https://github.com/lhpang-stack/sjtu-course-watch/releases/latest) |
| 当前源码（候选版，待验收） | 1.1.0 | 当前分支；CI 安装包见 [构建与验收](docs/development/RELEASE.md) |
<!-- version-status:end -->

## 下载与使用

- **已发布的 1.0 系列**：从 [Releases](https://github.com/lhpang-stack/sjtu-course-watch/releases/latest) 下载对应平台的 ZIP，按 [1.0 使用指南](docs/guides/LEGACY-1.0.md)安装。学校连接使用已验证的 Chrome 扩展方式。
- **当前独立客户端候选版**：使用内置学校窗口，无需外部浏览器或插件；课程文字在本机离线翻译。先读 [客户端使用指南](docs/guides/USAGE.md)，试用步骤及反馈见 [实机验收](docs/development/ACCEPTANCE.md)。尚未正式发布。

两种方式的课程库、监测队列、提醒流程与四语界面来自共享业务代码。停止或确认提醒后保留队列；失败、缺失或过期的读数不会被当作空余名额。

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

`main` 保持已合入并通过检查的代码。独立客户端目前在 `codex/standalone-desktop` 与 [PR #8](https://github.com/lhpang-stack/sjtu-course-watch/pull/8) 中验收；分支和 CI 产物不等于正式 Release。标签、版本号和源码提交的对应规则见 [版本与发布](docs/development/RELEASE.md)。

[更新记录](CHANGELOG.md) · [架构](docs/development/ARCHITECTURE.md) · [第三方许可](licenses/README.md)
