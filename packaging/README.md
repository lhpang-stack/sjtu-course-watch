# 打包资产

| 位置 | 用途 |
| --- | --- |
| `macos/app.spec`、`macos/INSTALL.zh-CN.txt` | Mac 应用布局、图标和随包快速步骤 |
| `windows/app.spec`、`windows/INSTALL.zh-CN.txt` | Windows EXE 布局、图标和随包快速步骤 |
| `requirements/runtime.txt` | 两系统共用的客户端运行依赖 |
| `requirements/build-common.txt` | 两系统共用的固定构建依赖 |
| `requirements/macos.txt`、`requirements/windows.txt` | 各平台额外构建依赖，引用共用清单 |
| `translation-models.json` | 模型来源、版本、许可及 SHA-256 |

两套配置使用同一个 `scripts/run_app.py` 入口、同一个源码版本和共用构建信息。详细命令见 [版本与发布](../docs/development/RELEASE.md)，不要在本目录放已构建的包或个人数据。
