# 开发约定

## 共同维护两个平台

从最新 `main` 创建 `codex/` 功能分支。共用课程、监测、界面和连接器代码；音频、通知与文件位置分别通过 应用包内的 `platform_services.py`、`platform_paths.py` 处理。

每次提交执行：

```sh
python -X utf8 scripts/run_tests.py
```

当前 CI 使用 Node.js 24，并在 macOS / Python 3.14、Windows / Python 3.12 和 3.14 上回归。源码运行无需第三方 Python 库；构建依赖另见 [发布说明](docs/RELEASE.md)。HTTP 和 WebSocket 集成测试需要绑定本机临时端口。

测试全部放在 `tests/`；其中 `tests/extension/` 测试浏览器连接器，根层 `.cjs` 测试界面与翻译。增加用例后由统一入口发现，无需依赖 shell 通配符展开。

## 提交与合并

- PR 描述实际问题、最终行为和验证结果；文档只维护当前使用方式，版本变化写入 `CHANGELOG.md`。
- 涉及产品改动时，必须通过双平台回归及两套安装包检查，再合入 `main`。
- 版本统一由 `python scripts/sync_version.py --set X.Y.Z` 更新。不要独立修改某个平台或连接器版本。
- 构建产物放 `dist/releases/`，通过 GitHub Release 交付，不提交 ZIP、虚拟环境和运行数据。
- GitHub 仓库仍保持私有；版本起点变更不意味着公开仓库或改变代码授权方式。

## 保持行为边界

不自动选课、退课或提交课程变更。不提交密码、Cookie、配对码、个人课程缓存、运行日志或相关截图。

不把空列表、超时、缺失行等同于人数为零；只以有效新数据推进读取状态。保留取消、身份变化、迟到结果、重复确认等保护。

自动化使用模拟数据、隔离端口和临时目录，不连接学校或播放真实闹钟。真实登录、长期监测和人工听音需单独验收，不能由自动构建通过替代。

## 源码与资源位置

运行代码统一放在 `src/sjtu_course_watch/`，内部使用相对导入。界面、扩展与音频分别放在包内 `resources/web/`、`resources/extension/`、`resources/audio/`。不要在根目录新增运行脚本或复制一份平台专属业务代码。

跨平台源码启动入口为 `python scripts/run_app.py`，从任意工作目录使用该脚本的绝对路径也可启动。它只负责找到源码包，业务入口在 `sjtu_course_watch.launcher`。配置了 `src/` 为 Python 模块搜索路径的开发环境也可使用 `python -m sjtu_course_watch`。

`run_tests.py` 会为测试子进程配置源码搜索路径。原生打包使用同一个启动入口，并按相同的包内资源路径收集文件，避免源码运行与安装包运行使用不同定位规则。
