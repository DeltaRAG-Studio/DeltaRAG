# 发布 deltarag 到 PyPI

CLI、API、MCP 与引擎属于同一个 Python 分发包，沿用主项目的稳定标签 `vX.Y.Z`，不引入 CLI 专用标签。版本由 `pyproject.toml` 声明，`src/deltarag/__init__.py`、安装后的元数据必须与标签去掉 `v` 后完全一致。不要移动已经发布的标签。

## 首次启用

- PyPI Trusted Publisher：`DeltaRAG-Studio/DeltaRAG`、工作流文件名 `publish-pypi.yml`、环境 `pypi`、项目 `deltarag`。不添加 PyPI 密钥。
- 在 GitHub 的 `pypi` Environment 保留标签规则 `v*`（不是分支），建议保护版本标签和工作流文件、启用必要的发布审批。先将工作流合入默认分支，再从包含它的提交发版。
- 仅发布 GitHub 已公开且非 prerelease 的稳定版本。裸标签 push 本身不会上传 PyPI；既有 Release 流程仍负责镜像和 GitHub 附件。

## 两个入口，同一套验收

1. 现有 `release.yml` 构建 Studio，用 Git 跟踪文件和 Studio 在临时目录构建包，在 GitHub 上传前检查正式包。由于 [GITHUB_TOKEN 创建的 Release 不会触发后续发布事件](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow)，独立的 `dispatch-pypi` 作业在 Release 成功后用临时仓库令牌在原标签发起 dispatch，并传递 Release ID 及 wheel、sdist 校验和清单的摘要。只取这两个附件并核对摘要，不重复编译前端。不要手工 dispatch 替代发版。
2. 维护者直接在 GitHub 发布正式 Release 时，`release.published` 从事件提交构建前端和两个包。此路径不使用手工上传的附件作为发布输入。

两条路径都在测试前和审批后按标签核验 Release ID、发布状态与提交。先跑后端测试，再验包，随后 Python 3.11、3.12、3.13 分别在仓库以外的独立虚拟环境安装 wheel 和 sdist。检查依赖、入口、版本，运行 setup 和 MCP 帮助，实际启动 `deltarag` 并访问回环健康接口和 Studio。当前主命令没有 help 模式。

只有最后的发布作业使用 [PyPI OIDC](https://docs.pypi.org/trusted-publishers/using-a-publisher/)，不签出源码或安装包，仅下载通过验收的同一个不可变 Actions 产物。发布前检查 Environment 审批中的标签。不要用跳过已存在文件的方式掩盖版本冲突。

## 核验与故障处理

在 Linux x64 干净工作区调试（Python 3.12、uv、Node 24、pnpm，输出目录 dist 须不存在）：

```bash
tag="v$(uv version --short)"
pnpm --dir frontend install --frozen-lockfile
pnpm --dir frontend build
scripts/build_python_dist.sh dist
scripts/verify_python_dist.sh "$tag" dist
scripts/test_python_dist.sh "$tag"
```

- 校验归档路径、文件名、元数据、内嵌 Studio、敏感文件与凭据特征；用校验和固定的 Gitleaks 扫描展开后的内容。现有测试假值和维护状态键只按规则、路径及单行 SHA-256 精确复核。新告警只查看规则和位置，不把命中原文贴入日志；需排除真实泄露后才可调整误报记录。
- Release 被撤回、标记预发布、标签变更、摘要不符或审批超时，均先核实原因。上传前失败且产物仍有效时可重跑失败作业；重跑全部作业会产生新的 artifact ID。若自动衔接本身失败，核对默认分支和标签都含该工作流，再重跑 `dispatch-pypi`。
- 上传后在 PyPI 核对版本、两个文件的 SHA-256 及发布来源；自动路径应与 GitHub Release 相同。部分上传或错误版本先核对 PyPI 实际状态，必要时撤回有问题的版本并递增版本号，不覆盖或重用旧文件名。
