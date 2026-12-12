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

## 在 Apple Silicon Mac 上预检 Windows 运行时

以下命令在仓库根目录运行，需要 Python 3.11 或更新的开发环境。工具仅安装到构建目录。

```sh
python3 -m pip install --target build/win-tools/toolchain ziglang==0.13.0 pefile==2024.8.26
python3 -m pip download --only-binary=:all: --platform win_amd64 --python-version 3.12 --implementation cp --abi cp312 --no-deps --dest build/windows-wheels -r packaging/requirements/runtime.txt PySide6_Addons==6.10.3 PySide6_Essentials==6.10.3 shiboken6==6.10.3 setuptools==84.2.1
python3 scripts/build/prepare_windows.py
```

预检按 `windows/runtime-lock.json` 核对嵌入式 Python 和各依赖包，编译 GUI 启动器，验证图标、入口和所需组件，再清理临时解压目录。预检不生成交付包。Windows 运行验收仍须在 Windows x64 上执行 `python scripts/check/smoke_windows_package.py <ZIP路径>`，检查解压、启动、离线翻译、退出与队列恢复。

预检通过后，在干净的仓库根目录运行 `python3 scripts/build/build_windows_portable.py`，生成 `dist/windows-portable/SJTU选课助手-Windows-x64.zip`。仅从 Git 跟踪的应用文件及校验过的依赖组装。脚本解压到带中文和空格的路径，核对应用、模型、图标与入口，在旁边写入静态检查报告。Windows 实机检查仍使用上面的验收命令。

## Windows 当前用户安装向导

在 Mac 上准备好 NSIS 3 的 `makensis` 和 7-Zip 的 `7zz` 后，运行

```sh
python3 scripts/build/build_windows_setup.py dist/windows-portable/SJTU选课助手-Windows-x64.zip
```

保留 ZIP 旁的静态检查报告。脚本核对 ZIP 的 SHA-256，生成安装程序和卸载清单，解出安装程序并逐个核对原始文件。输出的 `-Setup.exe` 和对应检查报告位于 ZIP 同目录。报告中的 sourceCommit 指应用源码提交。

在 Windows x64 普通账户上验收时，检查系统语言对应的安装界面、开始菜单入口、首次启动、退出和“设置”内的卸载。程序安装到 `%LOCALAPPDATA%\Programs\SJTU Course Watch`。替换安装前先退出应用，再卸载旧程序，核对个人数据目录 `%LOCALAPPDATA%\SJTU Course Watch` 保留且重装后能恢复设置。检查安装目录存在额外文件时不会覆盖或删除这些文件。安装向导未签名，静态比对无法验证 Windows 上的实际安装行为。
