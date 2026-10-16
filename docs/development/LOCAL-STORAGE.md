# 本机空间与历史资产恢复

本机保留 `双系统合并/repository/` 作为唯一开发工作副本，包含共享源码、资源、测试、打包配置、说明和 Git 历史。安装包、模型下载、虚拟环境及构建缓存按需获取，不长期放在工作区。

## 2026-10-09 归档

历史资料保存于私有仓库的 [本机历史资产归档](https://github.com/lhpang-stack/sjtu-course-watch/releases/tag/untagged-a9fbafa356ba71bae84f)，标识为 `local-archive-2026-10-09`。该项保持草稿，不是新正式版本，也不改变独立客户端候选版的验收状态。

| 资产 | 内容 |
| --- | --- |
| `project-history-2026-10-09.tar.gz` | 448 份历史源码、调研、合作材料、Windows 交接和验证记录；内含逐文件 SHA-256 索引 |
| `archive-manifest.json` | 28 个独立交付包的原位置、大小、哈希及存放位置；4 个相同包引用既有 1.0.0 / 1.0.1 Release |
| `<哈希前缀>--<原文件名>.zip` | 其余 24 个去重后的历史交付包，包含不同构建的同版本候选包 |
| `SHA256SUMS.txt` | 本次归档资产的 SHA-256 |

草稿归档与私有仓库均需要有权限的 GitHub 账号。其保存周期不依赖 CI Artifacts 的到期时间。恢复旧代码时先读归档说明，不把旧交接目录覆盖到当前源码上。

## 按需恢复

从仓库根目录执行，使用已登录的 GitHub CLI：

```sh
gh release download local-archive-2026-10-09 --repo lhpang-stack/sjtu-course-watch --pattern archive-manifest.json --dir build/archive-restore
gh release download local-archive-2026-10-09 --repo lhpang-stack/sjtu-course-watch --pattern project-history-2026-10-09.tar.gz --dir build/archive-restore
```

需要某个历史安装包时，先在清单中核对原路径和 SHA-256，再把 `--pattern` 改成对应的完整归档文件名。已经在正式 Release 中的包从清单指定的原 Release 获取。不要只根据 `1.1.0` 文件名判断不同候选构建是否相同。

历史资料可解压到独立目录阅读。调研、邮件草稿与历史验证记录不是当前产品说明，当前操作以 [使用指南](../guides/USAGE.md)和 [实机验收](ACCEPTANCE.md)为准。

## 重建开发环境与安装包

本机空间清理会移除 `.venv-desktop/`、`.venv-native-build/`、下载模型、PyInstaller 缓存及 `dist/`。继续开发时按 [开发约定](../../CONTRIBUTING.md)重新创建虚拟环境、安装固定依赖和准备模型；构建两平台包见 [版本与发布](RELEASE.md)。

共享业务源码始终只有一份；平台差异在平台接口及 `packaging/macos/`、`packaging/windows/` 中维护。模型清单包含固定来源和 SHA-256；不要将安装包或虚拟环境提交到 Git 历史。

已安装应用和平台个人数据目录位于此工作区之外，不属于本机工作区缓存。清理开发副本不等于卸载已安装应用或删除学校个人数据。
