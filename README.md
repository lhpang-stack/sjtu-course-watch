# SJTU Course Watch · 选课刷新观察台

在本机运行的交大选课页面观察与提醒工具：Chrome 扩展读取课程列表，Python 服务比较人数变化，观察台提供持续铃声、弹窗和确认后重建基线。

**当前阶段：来自 1.1.3 实用原型的开发基线，尚未作为成熟产品发布。** 当前适配上海交通大学教学信息服务网；其他学校及 Windows 尚未完成适配验证。

## 功能与边界

- 批量观察可访问课程类别，逐批检测同一教学班人数下降，或可见“已满”变为明确未满数字。
- 弹窗与循环铃声提醒；确认后停铃并逐班建立下一轮基线。
- 显示扫描范围、最新读取时间、故障与重试状态。
- 只操作课程分类、查询条件、查询和分页，不执行选课、退课，不保存学校密码或 Cookie。
- 配对码、设置及日志仅存于本机 `runtime/`，不纳入版本控制。

“页面人数下降代表全局同步”是当前使用场景中经使用者多次观察得到的判断前提，不是学校公开保证的接口契约。轮询可能漏掉两次采样间被新增选课抵消的减少。浏览器后台限流、休眠、网络故障和登录到期仍可能中断监测。

## 开始使用

当前面向 **macOS + Chrome**；需要 Python 3（当前本机验证为 3.14），Chrome 至少 116。运行部分只使用 Python 标准库；Node.js 用于开发测试。

```sh
git clone https://github.com/lhpang-stack/sjtu-course-watch.git
cd sjtu-course-watch
python3 launcher.py
```

也可双击 `启动观察台.command`。观察台默认位于 <http://127.0.0.1:17321>。

1. 在 Chrome 打开 `chrome://extensions`，开启开发者模式，加载仓库中的 `extension/`。
2. 将观察台提供的本机配对码填入扩展并连接。
3. 登录学校选课网站，在观察台测试弹窗与声音，随后手动开始监测。
4. 保持本机程序、Chrome 与观察台运行。登录到期后需人工重新登录。

详见 [使用说明](使用说明.md) 和 [扩展安装说明](extension/安装说明.md)。

### 已有安装的用户

开发副本与原有工具共享默认端口，暂不支持同时运行。克隆仓库不会自动迁移现有配对、日志或 Chrome 已加载的扩展路径。切换开发版前先退出旧版服务，再加载开发目录中的扩展并配对；不需要复制旧版 `runtime/`。

## 项目结构

| 路径 | 职责 |
| --- | --- |
| `extension/reader.js` | 页面读取、分类与分页 |
| `extension/worker.js` | 扩展通信、轮次管理与截止时间 |
| `detector.py` | 人数比较、基线与事件合并 |
| `server.py` | 本机 HTTP / WebSocket 服务、状态和提醒 |
| `static/` | 本机观察台界面 |
| `launcher.py` | macOS 后台启动与打开观察台 |
| `tests/`、`extension/test-*.cjs` | 本地模拟与集成测试 |
| `docs/` | 架构、开发计划及验证说明 |

## 开发与验证

```sh
python3 -m unittest discover -s tests
node extension/test-reader.cjs
node extension/test-worker.cjs
node extension/test-deadline.cjs
node extension/test-worker-deadline.cjs
node tests/test_dashboard.cjs
```

测试使用模拟页面、时钟、音频和本机连接，不访问学校。GitHub Actions 执行相同回归；自动化通过不代表已完成长期后台运行或真实音频验证。

请从 `main` 创建功能分支，通过 Pull Request 合并。参见 [开发约定](CONTRIBUTING.md)、[架构](docs/ARCHITECTURE.md)、[路线图与已知问题](docs/ROADMAP.md)。

网站适配依据：[首页、课程查询与选课页解析](docs/SITE_RECON.md) · [监测适配契约](docs/ADAPTER_CONTRACT.md)。当前优先完善 Mac 上的功能、界面与持续运行体验，设备及系统迁移留待后续阶段。

后续产品定义：[个人选课机会监测器需求](docs/PRODUCT_REQUIREMENTS.md) · [个人课程目录方案](docs/PERSONAL_CATALOG.md)。每位学生从自己的可见课程中选择监测范围；这些目录与目标选择功能尚待开发。

## 项目归属

非学校官方项目。仓库暂按私有开发管理，尚未选择开源许可证；对外公开或分发前再确定授权方式和支持范围。
