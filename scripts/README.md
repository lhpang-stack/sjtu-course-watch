# 工具命令索引

在仓库根目录执行下列命令；从其他目录可改用脚本的绝对路径。应用运行代码位于 `src/`，此目录只保存开发及交付工具。

| 目的 | 命令 | 说明 |
| --- | --- | --- |
| 启动客户端 | `python scripts/run_app.py` | 需要运行依赖与准备好的模型 |
| 全部离线回归 | `python -X utf8 scripts/run_tests.py` | 无真实学校请求或铃声 |
| 版本检查 | `python scripts/sync_version.py --check` | Python、浏览器静态字段及首页版本状态 |
| 版本同步 | `python scripts/sync_version.py --set X.Y.Z` | 不创建标签或 Release |
| 准备模型 | `python scripts/build/prepare_translation_models.py` | 固定来源和 SHA-256 |
| Mac 构建 | `python scripts/build/build_macos.py` | 自动解压和检查安装包 |
| Windows 构建 | `python -X utf8 scripts/build/build_windows.py` | 自动解压和检查安装包 |
| 本机服务检查 | `python scripts/check/verify_local_service.py` | 隔离测试兼容服务入口，不访问学校 |
| 解压包检查 | `scripts/check/smoke_macos_package.py` / `smoke_windows_package.py` | 接受 ZIP 路径，由构建自动调用 |
| 兼容扩展诊断 | `scripts/check/verify_extension_bridge.py` | 旧连接方式的人工诊断；不属于离线回归 |
| 合成性能基准 | `python scripts/benchmarks/benchmark_catalog.py` | 合成课程，支持与 Git 历史比较 |

`build_metadata.py`、图标、许可收集及原生窗口检查是构建内部工具。版本与交付规则见 [发布说明](../docs/development/RELEASE.md)。
