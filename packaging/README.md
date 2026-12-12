# 打包资产

## Mac 拖放安装包

在 Apple Silicon Mac 的仓库根目录执行 `python3 scripts/build/build_macos.py --dmg`。构建程序先检查 ZIP，再创建只读磁盘映像，挂载并复制到带中文和空格的临时目录。推出映像后校验签名并从副本启动离线桌面测试。全程不写入系统“应用程序”目录。

使用 `dist/releases/SJTU选课助手-macOS-arm64.dmg` 安装。相邻的校验文件和桌面检查报告用于核对内容。构建失败时请检查输出和报告中的提交与校验值，避免分发上次留下的文件。

| 位置 | 用途 |
| --- | --- |
| `macos/app.spec`、`macos/INSTALL.zh-CN.txt` | Mac 应用布局、图标和随包快速步骤 |
| `windows/app.spec`、`windows/INSTALL.zh-CN.txt` | Windows EXE 布局、图标和随包快速步骤 |
| `requirements/runtime.txt` | 两系统共用的客户端运行依赖 |
| `requirements/build-common.txt` | 两系统共用的固定构建依赖 |
| `requirements/macos.txt`、`requirements/windows.txt` | 各平台额外构建依赖，引用共用清单 |
| `translation-models.json` | 模型来源、版本、许可及 SHA-256 |

两套配置使用同一个 `scripts/run_app.py` 入口、同一个源码版本和共用构建信息。详细命令见 [版本与发布](../docs/development/RELEASE.md)，不要在本目录放已构建的包或个人数据。
