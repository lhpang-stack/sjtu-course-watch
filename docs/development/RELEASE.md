# 版本、分支与发布

<!-- version-status:start -->
| 状态 | 版本 | 获取方式 |
| --- | --- | --- |
| 已发布 | 1.0.0 | [GitHub Releases](https://github.com/lhpang-stack/sjtu-course-watch/releases/latest) |
| 当前源码（正式构建） | 1.0.0 | [本机构建](../../packaging/README.md) · [实机验收](ACCEPTANCE.md) |
<!-- version-status:end -->

## 版本来源

双系统独立桌面客户端自 **2026-12-20** 起以 **1.0.0** 作为正式发布起点；此前历史版本已备份为 `legacy-v1.0.0`、`legacy-v1.0.1` 与 `legacy-v1.1.0-macos` 标签。

`src/sjtu_course_watch/version.py` 是唯一的版本来源：

| 字段 | 含义 |
| --- | --- |
| `VERSION` | 当前源码和两平台安装包的版本 |
| `RELEASE_CHANNEL` | `candidate` 或 `stable`，写入两平台构建信息 |
| `LATEST_RELEASED_VERSION` | 实际已经发布的最新版本，用于 本文档 下载说明 |
| `PROTOCOL` | 通信协议；只有协议发生变化时才修改 |

查询器与兼容扩展必须使用静态版本，由同步脚本维护。本文档 的状态表也从这份版本信息生成，不手工复制版本号：

```sh
# 校验当前版本，不写入文件；回归和构建都会先运行此检查
python scripts/sync_version.py --check

# 更新当前候选版的静态版本和说明；不会创建 Git 标签或发布
python scripts/sync_version.py --set 1.0.0 --channel stable

# 仅在修改已发布版本记录后刷新 本文档 状态表
python scripts/sync_version.py --docs
```

同步脚本在写入前检查版本格式、正式版记录、查询器和 本文档 标记。`LATEST_RELEASED_VERSION` 不能大于 `VERSION`；正式发布完成后再更新该记录。产品变化统一写在根目录 `CHANGELOG.md`，未发布改动保持“开发中，尚未发布”。

## 分支与标签

- `main`：已经合入并通过检查的代码；最新源码未必就是最新 Release。
- `codex/*`：开发分支，通过 PR 提交共享源码、资源、测试和两平台配置。当前独立客户端在 `codex/standalone-desktop` / PR #8 中验收。
- `vX.Y.Z`：对应正式 Release 的不可变提交。不要移动旧标签、覆盖同名版本的包或回写历史编号。

每个产品版本交付两个平台包，使用同一个版本号和源码提交。保留平台差异所需的入口和打包配置，不另建一份业务源码。CI 使用同一分支的最新提交；新提交会取消该分支尚未完成的旧检查，避免过时构建占用队列。

## 构建

Mac / Apple Silicon，构建使用 Python 3.14：

```sh
python scripts/build/build_macos.py
```

Windows / x64，构建使用 Python 3.12：

```powershell
python -m pip install -r packaging/requirements/windows.txt
python -X utf8 scripts/build/build_windows.py
```

Mac 脚本在 `.venv-native-build/` 中安装 `packaging/requirements/macos.txt`。两平台依赖共同引用 `requirements/build-common.txt` 和 `requirements/runtime.txt`，平台清单只声明额外依赖。两份 `app.spec` 分别位于 `packaging/macos/` 与 `packaging/windows/`，入口均为 `scripts/run_app.py`。

模型来源、版本、许可与 SHA-256 固定在 `packaging/translation-models.json`。构建先下载并校验到忽略目录 `build/translation-models/`，随后与 Python、Qt WebEngine 及资源一并打包。用户无需安装 Python 或另行下载模型。第三方许可随包保留，个人课程库和学校会话不进入安装包。

当前候选版构建范围为 macOS 14+ / Apple Silicon 和 Windows 10 1809+ / Windows 11 x64；没有 Intel Mac 或 Windows ARM 原生包。Apple Developer ID 公证和 Windows 发布者签名尚未提供。

## 产物与来源

输出放在 `dist/releases/`，不提交到源码树：

| 文件 | 用途 |
| --- | --- |
| `SJTU-Course-Watch-<版本>-macOS-arm64.zip` | Mac 安装包 |
| `SJTU-Course-Watch-<版本>-Windows-x64.zip` | Windows 安装包 |
| `*.zip.sha256` | 对应 ZIP 校验值 |
| `*.desktop.json` | 解压包的原生客户端和本机翻译检查结果 |
| `*Windows-x64.smoke.json` | Windows 启动、退出及队列恢复结果 |

随包 `build-info.json` 来自 `scripts/build/build_metadata.py`，记录实际源码提交、工作区是否有改动、构建状态、实际构建 Python / PyInstaller 版本及源码、配置、许可文件哈希。源码 ZIP 没有 Git 信息时，提交记为 `null`、来源记为 `source-tree`，仍保留文件哈希；候选构建不伪装成尚不存在的发布标签。

GitHub Actions 的包位于对应运行记录的 Artifacts 中；这是临时验证产物。长期下载入口是正式 Release，二者在说明中分别标明。

## 验证与正式发布

1. 执行 `python -X utf8 scripts/run_tests.py`，校验版本并运行 Python、查询器、界面与语言回归。
2. CI 在 Mac 与 Windows 上重复回归，分别构建两套包。构建脚本自动解压，使用隔离数据、端口及不含 Python/Node 的子进程 PATH 检查启动、退出、持久化、Qt 通道、资源和中英模型。
3. 按 [实机验收](ACCEPTANCE.md)记录真实学校登录、完整课程读取、持续监测、人工听音及 VPN/代理环境。离线检查明确记录未访问学校，不能代替这些结果。
4. 验收完成后设为 `stable`，更新变更记录；核对最终提交的 CI 通过，再合入 `main`。从确定的同一提交构建两平台包，确认构建来源与校验文件。
5. 创建该提交的 `vX.Y.Z` 标签和 GitHub Release，将两平台 ZIP、SHA-256 与检查报告一同发布。说明列出实际验证范围。发布完成后更新 `LATEST_RELEASED_VERSION` 并重新生成 本文档 状态表。

需要单独检查源码服务启动时运行 `python scripts/check/verify_local_service.py`，报告默认写入 `build/verification-local.json`；它不访问学校。文件布局有变更时，还需完成两个原生包检查，确认从其他工作目录启动、后台子进程和资源定位正常。

## 升级

先退出旧程序，再替换 Mac 应用或完整 Windows 文件夹；不要将不同版本的文件混合复制。独立客户端需重新登录学校，已有课程库和队列留在平台数据目录。旧扩展版本的安装与更新见 [1.0 使用指南](../guides/LEGACY-1.0.md)，候选版使用见 [客户端指南](../guides/USAGE.md)。
