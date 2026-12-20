# SJTU选课助手

> 帮你在电脑上盯着上海交通大学教务网的课程余位。一旦出现空位，第一时间弹窗并响铃提醒你去手动选课。

[![Release](https://img.shields.io/badge/release-v1.0.0-1d4ed8)](https://github.com/lhpang-stack/sjtu-course-watch/releases/latest)
[![Platform](https://img.shields.io/badge/platform-macOS%20arm64%20%7C%20Windows%20x64-475569)](https://github.com/lhpang-stack/sjtu-course-watch/releases/latest)
[![Date](https://img.shields.io/badge/date-2026--12--20-0f766e)](CHANGELOG.md)

---

## 它能帮你做什么

- **盯余位不费眼**：把想蹲的教学班加入监测队列，后台按周期帮你刷新余位。有空位立刻弹窗 + 响铃 + 系统通知，点一下就能直达选课页。
- **内置教务网窗口**：直接用软件内的 jAccount 页面登录，不用装浏览器插件，也不用折腾 Python 或命令行。
- **课表一眼看清**：自动生成完整 **1–13 节周课表**，相邻同课块自动合并、共享时段并列显示，按周次识别真正的时间冲突。
- **筛选又快又准**：支持按课程代码、课名、教师、校区、教室、星期、**1–13 节多选**以及**未满 / 已满 / 未公布**状态组合筛选，并可按剩余名额排序。
- **贴心提醒控制**：支持静音开关、响铃重复次数、音量调节与**免打扰时段**；支持简体中文、繁体中文与 English（含离线翻译模型，无需联网调外部翻译 API）。

> **安全边界**：本软件是**非官方本地工具**，**只做只读查询与提醒，绝不会自动选课或退课**。你的 jAccount 登录态、课程库和设置只保存在你自己电脑的本地目录中，不上传任何第三方服务器。

---

## 下载与安装

请前往 **[GitHub Releases（v1.0.0）](https://github.com/lhpang-stack/sjtu-course-watch/releases/latest)** 下载对应系统的安装包（不要下载 GitHub 自动生成的 `Source code` 压缩包，那个不能直接打开）。

| 系统 | 下载文件 | 安装方式 |
| --- | --- | --- |
| **macOS**（Apple Silicon，macOS 14+） | `SJTU-Course-Watch-1.0.0-macOS-arm64.zip` | 解压后把 **SJTU选课助手.app** 拖进 **应用程序（Applications）**，双击打开。<br>*首次打开如提示“无法验证开发者”，请到“系统设置 → 隐私与安全性”点击“仍要打开”。* |
| **Windows**（64 位，Windows 10 1809+ / 11） | `SJTU-Course-Watch-1.0.0-Windows-x64.zip` | 完整解压压缩包（务必保留同目录下的 `_internal` 文件夹），双击 **SJTU选课助手.exe** 运行。<br>*建议放到独立文件夹，右键创建桌面快捷方式并固定到任务栏。* |

---

## 四步上手

1. **连接学校**：点击「连接学校」，在软件内置窗口里完成 **jAccount** 登录。
2. **更新课程列表**：进入「课程库」点击「更新课程列表」，拉取当前学期你可见的全部教学班。
3. **加入监测队列**：按代码、星期、节次、校区或余位状态筛选，勾选想蹲的班（也可预览周课表与时间冲突），回到「监测中心」点击「开始监测」。
4. **手动完成选课**：听到提醒后切到「自主选课」页签手动提交，等待学校确认后再点「核对已选」。

完整操作说明与快捷键见 **[使用帮助](docs/guides/HELP.md)**（软件左侧「帮助」页签也支持离线搜索）。

---

## 常见问题

<details>
<summary><b>现在不是选课阶段，打开能干嘛？</b></summary>
可以先打开软件熟悉界面、调节音量、点击「测试弹窗与铃声」试试提醒效果。开放选课后点「重新检查」即可开始使用。
</details>

<details>
<summary><b>会不会帮我自动抢课、退课，或者有账号风险？</b></summary>
不会。助手不会替你点击提交选课或退课，只读取你本来在教务网就看得见的课程列表，并在出现空位时提醒你自己操作。所有数据仅保存在本机。
</details>

<details>
<summary><b>关闭软件后再打开，还需要重新登录吗？</b></summary>
课程库、监测队列和偏好设置都会保存在本机。登录会话保存在独立私密目录中，下次打开会尝试自动恢复连接；如果学校会话已过期，重新扫码登录一次即可。
</details>

<details>
<summary><b>监测时需要注意什么？</b></summary>
监测期间请保持电脑联网、不要休眠，并让软件保持运行（可最小化到托盘）。
</details>

---

## 免责声明

本项目为上海交通大学学生自用/开源效率工具，与学校教务处及官方平台无隶属关系。请遵守学校网络与选课管理规定，最终选课结果以教学信息服务网为准。

---

## 维护与开发

本项目由作者独立开发与维护，**v1.0.0（2026-12-20）** 起正式发布双平台桌面版。

- 更新日志：[CHANGELOG.md](CHANGELOG.md) · 许可说明：[licenses/README.md](licenses/README.md) · 文档索引：[docs/README.md](docs/README.md)
- 从源码运行与贡献：[CONTRIBUTING.md](CONTRIBUTING.md) · [本机构建说明](packaging/README.md)
