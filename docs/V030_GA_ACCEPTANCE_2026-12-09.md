# v0.3.0 正式版验收

日期：2026-12-09。基线是 `03a021c`（v0.3.0-rc.1）之上的本地提交：成员创建团队工作区（`3ac2574`）、大文档对齐离开 Python CSR 扫描（`b1b940d`）、Exp 7 规模与演化目录差分证据（`b6ccc88`）。本文件记录其后的发版收口。RC 当天的 4 页样本和 GitHub 提交切换仍以 [RC 生产验收](RC_PRODUCTION_ACCEPTANCE_2026-12-08.md) 为准。

## 门禁

- `.venv/bin/ruff check src tests benchmarks`：All checks passed.
- 前端 `pnpm exec tsc --noEmit && pnpm exec vitest run`：23 个文件、69 项通过。七种语言的文案键与占位符由 `frontend/src/i18n/i18n.test.ts` 对照英文检查。
- 前端 `pnpm build`：成功，约 18 秒。
- `git diff --check`：无空白错误。
- `.venv/bin/python -m pytest -q --ignore=tests/test_docker_enterprise_stack.py`：532 passed, 26 skipped, 6 warnings in 144.99s。PostgreSQL 升级用例连的是本次冒烟的 ParadeDB，因此没有被跳过。

## 大文档内核

`b1b940d` 把标题对齐改为向量化矩阵、最小父级占比和分块 BLAS 余弦，避免 500–700 页修订上的 Python CSR 扫描和约 676 MB 临时矩阵。`/diff` 的目录状态仍是 `unchanged`、`added`、`removed`、`modified`、`shifted`。搜索响应可以多带 `section_changes`，Studio 在命中上方列出最多 8 条。只传入两份目录的调用保持原来的结果形状。

## v0.2.9 原地升级

`tests/test_v029_to_v030_upgrade.py` 在 SQLite 上构造多用户、团队工作区、两版本文档、历史切片、通配 API Key、对话，以及未绑定工作区的 IM 通道。启动 v0.3.0 后：

- 文档版本、切片文本和已存向量指纹不变，启动过程没有新的嵌入调用。
- 存量用户获得个人工作区，原有成员角色保持不变。
- 成员持有的通配 API Key 可以搜索，不能再执行超出当前角色的永久删除。
- 未绑定工作区的旧通道在列表中带有可操作说明；测试和回调返回 HTTP 409，保存后绑定到当前工作区。

同一文件在本机 ParadeDB（`127.0.0.1:55432`）上再跑一遍：文档仍是版本 2，个人工作区被补建，既有成员角色还在，`embedding_jobs` 行数不变。

`tests/test_deploy_script.py` 覆盖 `scripts/deploy.sh`：v0.2.9 且选择了 Docling 时，升级先做 PostgreSQL 备份，拉取 `ghcr.io/deltarag-studio/deltarag:v0.3.0` 和 `ghcr.io/docling-project/docling-serve:v1.41.0`，新部署失败后重启升级前的镜像，版本文件保持 `v0.2.9`。

## 连接器与 WeChat

本机没有 `GITHUB_TOKEN`、`GH_TOKEN`、Notion、飞书、Google、Confluence 或在线视觉模型的密钥，因此没有重跑实号导入。GitHub 仍标为 GA，依据是 2026-12-08 的真实 API 提交切换；无人值守的分支移动没有在本次重测。Google Drive、SharePoint、OneDrive、Notion、飞书/Lark、Confluence Cloud 在目录、设置页和文档中标为 Beta。WeChat iLink 标为 Preview。Beta 说明写明 8 MB 响应上限、默认 5 分钟轮询，以及源端删除后保留已导入副本和历史版本。

## Full 栈冒烟

独立项目 `deltarag-v030-smoke`：ParadeDB `55432`、Qdrant `26333`、Redis `26379`、RustFS `29000`，以及 `ghcr.io/docling-project/docling-serve:v1.41.0` 映射到 `127.0.0.1:15001`。API 用本仓库的虚拟环境启动，嵌入是 mock，没有付费模型调用。没有在线视觉密钥，所以这不是真实视觉模型冒烟。

24 页带图 PDF，第 12 页从 Revision A 改为 Revision B：

- 版本 2，复用 46 个切片，跳过 23 页。
- 版本 1 和版本 2 的目录树都带有第 1–24 页的整数页码，对应文本分别仍是 Revision A 和 Revision B。
- 24 个图片区域。回读其中一个对象返回 HTTP 200，正文是 PNG。
- 8 路并发搜索和文档列表全部 HTTP 200。
- 另一个账号读取默认知识库返回 HTTP 403。
- MCP 错误 bearer 返回 HTTP 401。带 `search:read` 的密钥通过 Streamable HTTP 调用 `search_latest`，附带一张图片和一个文本文件，返回 5 条命中。

随后把 Docling Serve 地址指到一个拒绝连接的端口，再提交只改了第 12 页的版本。调用失败后整份文档按 PyMuPDF 的页缓存身份重解析：版本 3，跳过 0 页。同一份字节再提交一次，跳过 24 页，说明回退后的缓存没有和 Docling Serve 的页身份混用。

最后用 `upsert-file-async` 提交 4 页 PDF，在任务处理中对 API 进程发送 SIGKILL。新进程启动后该任务变为 `READY`，`handbook.pdf` 和 `async.pdf` 各只有一条谱系，搜索 Revision C 仍返回命中。

命令是 `sh scripts/v030_ga_smoke.sh`。本次通过的进程约 98 秒，结果 JSON 的 `status` 为 `passed`。

## 产品收口

- `historical_tree_boost_default`、`rrf_visual_slot_reservation_no_rerank`、`tree_diff_change_routing` 默认开启。`async_ingest_pipeline` 保持关闭，`upsert-file` 仍返回 HTTP 200 和 `DiffReceipt`。
- 部署文档写明 PostgreSQL 在 v0.3.0 使用单 API worker、单副本。同文档写锁在进程内，分布式锁排到 v0.4.0。
- 设置页的 MinerU 选项标明生产解析委托给 Docling 或 PyMuPDF。
- 版本号为 `0.3.0`（`pyproject.toml`、`src/deltarag/__init__.py`、`frontend/package.json`）。

未纳入本版：外部科研基线、LivingDocBench v2、多副本分布式写锁、SAML/SCIM、S3 或 Webhook 推送连接器、原生 MinerU 生产接入、跨页超宽逻辑表，以及本地 NVIDIA vLLM 视觉矩阵。
