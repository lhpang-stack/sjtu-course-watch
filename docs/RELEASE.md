# 版本与发布

## 版本起点

1.0.0 以当前双系统功能为基线。历史开发编号保留在 Git 历史中，不回写旧提交，不重置本机数据。

`src/sjtu_course_watch/version.py` 是 Python 运行时、构建和包检查的版本来源。浏览器必须使用静态版本字段，由下列命令统一更新并校验：

```sh
python scripts/sync_version.py --set 1.0.1
python scripts/sync_version.py --check
```

发布前同步 README 中的当前版本、包名及 `CHANGELOG.md`。版本一致性检查属于完整回归入口的一部分。

## 构建

macOS Apple Silicon，Python 3.14：

```sh
python scripts/build_macos.py
```

Windows x64，Python 3.12：

```sh
python -m pip install -r packaging/requirements-windows.txt
python -X utf8 scripts/build_windows.py
```

Mac 脚本创建 `.venv-native-build` 并安装 `packaging/requirements-build.txt` 的固定依赖。两平台构建都包含 Python 运行时、Qt WebEngine 与离线模型，无需用户安装开发环境。第三方许可随包保留。

输出位于 `dist/releases/`，分别为 `SJTU-Course-Watch-<版本>-macOS-arm64.zip` 和 `SJTU-Course-Watch-<版本>-Windows-x64.zip`，各自附 SHA-256。Windows 另附模拟启动检查 JSON；两平台另附 `.desktop.json` 内置客户端验证报告。这些文件不提交到源码树。

## 验证与交付

1. 执行 `python -X utf8 scripts/run_tests.py`。
2. GitHub PR 检查在 Mac 与 Windows 上重复回归，并分别构建安装包。
3. 构建脚本自动解压并运行程序，使用临时目录、隔离端口与模拟数据检查资源、启动、退出和持久化；不访问学校。
4. 合并通过检查的提交，创建对应 `v<版本>` 标签和 GitHub Release，将两套包与校验文件放在同一个 Release 中。
5. 发布说明列出产品变化和实际验证范围。真实学校登录、长时运行及人工听音不由自动化结果替代。

需要单独检查源码启动时运行 `python scripts/verify_online.py`。该脚本只做隔离的本机检查，报告默认写入 `build/verification-local.json`。

## 升级

退出旧程序，替换应用或完整 Windows 文件夹；在应用内重新登录学校。程序会保留既有数据目录，拒绝把仍在运行的其他版本当成新版本使用。

当前构建未提供 Apple Developer ID 公证或 Windows 发布者签名，版本设为 1.0.0 不改变这一状态。用户操作见 [使用指南](USAGE.md)。

## 源码包与原生入口

`packaging/` 中两份构建配置均以 `scripts/run_app.py` 为入口，从 `src/` 导入 `sjtu_course_watch`，把资源收集到安装包的 `sjtu_course_watch/resources/`。版本、声音、页面和连接器均来自同一个应用包。

调整文件布局后，必须同时执行源码启动验证和两个原生包检查，确保后台子进程、资源导出以及从其他工作目录启动都正常。

## 独立客户端构建边界

开发分支 1.1.0：当前包面向 macOS 14+ Apple Silicon 和 Windows 10 1809+/11 x64；尚未构建 Intel Mac 或 Windows ARM 原生包。系统支持声明与实际测试范围分别记录，不把 CI 等同于所有设备验收。

构建先从固定来源下载并校验 Argos 模型，模型位于被忽略的 `build/translation-models/`。Qt、翻译引擎及模型的许可与署名随包保留。安装包不包含学生课程、学校会话或开发机器的运行数据。

解压包检查使用无 Python/Node 的子进程 PATH，验证内置查询通道、学校会话不落盘、界面可加载、原生窗口的法语及深色主题同步、英法模型可推理及课程标识保留。检查明确记录 `schoolRequestsMade: false`。
