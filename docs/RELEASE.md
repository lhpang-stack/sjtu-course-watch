# Mac 部署包与每轮交付

本轮交付一个内置 Python 运行时的 `.app`，连同安装说明压缩为 ZIP。用户解压、拖入应用程序、双击运行，不需要 Python、Node、Codex 或源码目录。应用打开本机控制台；Chrome 连接组件负责在用户已登录的网站中进行只读查询。

## 当前支持范围

- 实机：Apple Silicon arm64，macOS 26.6.2。
- 构建环境：Python 3.14.2、PyInstaller 6.22.3；构建依赖全部固定于 `packaging/requirements-build.txt`。
- Intel Mac、较旧 macOS 和 Windows 尚未验证；跨平台路径接口已经分离，但这不代表 Windows 部署包已经完成。
- 本轮使用本机临时签名（ad-hoc），无 Apple Developer ID 和公证。从网络下载后的 Gatekeeper 体验尚不符合免额外安全确认的公开正式发布标准。

## 2.0.2 升级说明

本轮继续处理实机详情读取卡住的问题：学校展开课程详情时可能替换整张课程卡片，读取器需要重新定位当前卡片；大目录在一轮查询时间耗尽后需要保留已经确认的进度，再继续补读。浏览器协议仍为 `catalog_monitor_v2`。实际回归、部署包及学校页面验证结果见 [验证记录](VALIDATION.md)。

安装新 App 后，在 Chrome 扩展管理页重新加载同一路径的连接组件，确认版本为 **2.0.2**，然后刷新专用选课页并重新读取目录。保留原配对与用户数据，无需重新安装组件或重新配对。

## 2.0.1 升级说明

本轮修复了组合式教学班编号无法读取及单类别失败阻断后续目录的问题。浏览器协议同步升级为 catalog_monitor_v2；安装新 App 后，需在 Chrome 扩展管理页重新加载同一路径的连接组件（版本 2.0.1），再刷新专用选课页并重新读取目录。配对码保留，无需重新安装或重新配对。旧协议连接会明确显示不兼容。

## 安装和运行

见安装包内 `开始使用.txt`。应用数据位于 `~/Library/Application Support/SJTU Course Watch/`，其中：

| 目录 | 内容 |
| --- | --- |
| `runtime/` | 本机配对、设置、个人目录及运行记录 |
| `browser-extension/` | 稳定路径的浏览器连接组件 |

个人数据不写入 App、下载目录或 Git。升级替换 App 不丢失用户目录；连接组件更新后需要在 Chrome 扩展页重新加载。旧版端口冲突会明确提示，由用户关闭旧实例，启动器不会接管或结束旧监测。

## 开发者构建

在仓库根目录执行：

```sh
python3 scripts/build_macos.py
```

脚本在 `.venv-build` 建立独立环境，安装固定依赖，收集明确允许的应用资源，生成 App、安装说明、源文件摘要及 SHA-256 校验文件。个人运行目录、日志和课程数据不参与打包。默认产物：`dist/releases/SJTU-Course-Watch-2.0.2-macOS-arm64.zip`。

脚本随后解压**刚生成的 ZIP**至全新临时目录：从已打包的可执行文件启动本机服务，检查产品版本、空白初始状态、页面/声音资源、稳定扩展导出、重复启动、退出、后台重新启动及配对数据保留。测试移除 Python 开发环境变量，PATH 只含系统目录；使用独立本机端口与临时数据，禁用本机声音，不连接学校、不开浏览器、不影响正在使用的监测器。

```sh
python3 -m unittest discover -s tests -p test_packaging.py
python3 scripts/smoke_macos_package.py dist/releases/SJTU-Course-Watch-2.0.2-macOS-arm64.zip
```

本机集成测试需要允许绑定和访问临时 loopback 端口。`--skip-smoke` 只用于调试，使用该选项的构建不能标作已验证部署包。构建输出中 `build-info.json` 记录实际 Python/系统、版本和源文件 SHA-256；更改任何代码后必须重新构建并测试 ZIP。

## 正式公开发布尚需完成

1. 取得开发者签名身份，使用 `SJTU_CODESIGN_IDENTITY` 签署，再完成 Apple 公证及联网下载后的安装验收。
2. 在声明支持的最旧 macOS 和其他架构实机运行同一份部署包检查，不以构建成功替代兼容性验证。
3. 完成 Windows 原生打包、声音/通知及浏览器配对验收。
4. 发布前检查包内不含个人数据，附版本说明、已验证设备范围及校验值。仓库公开与正式发布需单独明确执行。

PyInstaller 的 [官方用法](https://pyinstaller.org/en/stable/usage.html) 说明了 macOS App 结构和签名参数；其 [官方手册](https://pyinstaller.org/en/stable/) 明确说明运行包无需另装 Python、不同系统需分别构建。本轮采用目录式 App，避免每次启动临时解包，并保留随包运行时许可。
