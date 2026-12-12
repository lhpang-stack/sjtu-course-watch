# 测试索引

统一入口：`python -X utf8 scripts/run_tests.py`。自动使用临时数据、模拟学校响应与隔离端口，不访问真实学校或播放铃声。

| 分类 | 位置 |
| --- | --- |
| 课程、目录、身份、监测流程 | `test_catalog_refresh.py`、`test_product.py`、`test_session.py`、`test_detector.py` |
| 本机服务与通信 | `test_server.py`、`test_websocket_fragments.py`、`test_native_peer.py` |
| 平台、启动与通知 | `test_packaging.py`、`test_platform_services.py`、`test_startup_ui.py`、`test_notification_translation.py` |
| 版本与构建信息 | `test_repository_tools.py` |
| 界面与三语 | `test_dashboard.cjs`、`test_i18n.cjs`、`test_local_translation.cjs`、`test_translation.py` |
| 内置查询桥 | `test_native_reader.cjs` |
| 共用学校查询及兼容扩展 | `extension/test-*.cjs` |

原生 Qt 与实际模型的隔离检查位于应用的 `desktop_check.py`，由解压包检查调用，因此 CI 也能发现漏打包的引擎、资源和字典。真实学校功能另按 [实机验收](../docs/development/ACCEPTANCE.md)记录，不混入离线测试结论。
