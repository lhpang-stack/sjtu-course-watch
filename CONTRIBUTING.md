# 开发约定

## 分支与共同维护

通常从最新 `main` 创建 `codex/` 功能分支，提交 PR。正在进行的独立客户端工作继续使用 `codex/standalone-desktop` / PR #8；仓库整理也包含在此分支中，不复制一套 Mac / Windows 业务代码。

课程、监测、界面及查询代码放在 `src/sjtu_course_watch/`。声音、通知和文件位置通过 `platform_services.py`、`platform_paths.py` 处理；系统差异限制在这些接口及平台打包配置中。

## 开发环境

Mac：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r packaging/requirements/runtime.txt
.venv/bin/python scripts/build/prepare_translation_models.py
export SJTU_TRANSLATION_MODELS="$PWD/build/translation-models/models"
.venv/bin/python scripts/run_app.py
```

Windows PowerShell：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r packaging/requirements/runtime.txt
.\.venv\Scripts\python.exe scripts/build/prepare_translation_models.py
$env:SJTU_TRANSLATION_MODELS = (Resolve-Path '.\build\translation-models\models').Path
.\.venv\Scripts\python.exe scripts/run_app.py
```

上述入口以脚本自身位置找到源码，不依赖终端当前目录。模型仅用于本机翻译；发布包随包提供。

## 回归与检查

```sh
python -X utf8 scripts/run_tests.py
python scripts/check/verify_local_service.py
python scripts/sync_version.py --check
```

离线回归需要 Python 和 Node.js，不需要 Qt、翻译模型或学校登录。CI 使用 Node.js 24，覆盖 Mac / Python 3.14 和 Windows / Python 3.12、3.14。本机 HTTP / WebSocket 测试使用隔离临时端口和数据。

所有用例放在 `tests/`，入口自动发现；测试分类见 [测试索引](tests/README.md)。不连接学校或播放真实闹钟。真实登录、完整课程读取、持续监测和人工听音另行验收，不能由 CI 通过替代。

## 资产与提交

- 根目录只保留项目入口说明、更新记录、协作约定及版本控制配置。源码、工具、打包配置、测试和许可分别归类。
- `scripts/run_app.py`、`run_tests.py`、`sync_version.py` 是统一入口；辅助命令按 `build/`、`check/`、`benchmarks/` 分类。
- 产品变更共用源码，在两平台回归并检查两套安装包。路径整理也必须通过源码服务与原生包检查。
- 版本从 `version.py` 统一同步，操作规则见 [版本与发布](docs/development/RELEASE.md)。不要独立修改浏览器或某个平台版本。
- `build/`、`dist/`、虚拟环境、账号凭据、Cookie、配对码、个人课程和运行日志不提交。仓库保持私有，不改变现有代码授权。
- 历史版本通过 Git 提交、标签和 Release 查询，不新增源码副本或备份脚本。尚在使用的兼容服务及扩展保留在源码中。

PR 说明问题、结果及实际验证。历史变化集中写入 `CHANGELOG.md`，用户操作、开发环境和发布步骤各有一个主说明文件，按链接引用。
