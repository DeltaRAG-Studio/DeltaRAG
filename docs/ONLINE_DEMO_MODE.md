# DeltaRAG 线上演示模式（Online Demo Mode）

设置 `DELTARAG_DEMO_MODE=true` 后，同一部署同时提供正常登录、注册和免注册演示。演示沙箱使用独立的 SQLite 数据库、本地 CAS（内容寻址存储）和 Mock（模拟）多模态引擎。正常账号继续使用部署配置中的数据库、模型和注册策略。

## 一、核心特性与预置演示内容

当 `DELTARAG_DEMO_MODE=true` 启动时，服务自动完成以下初始化（幂等，重复重启不会重复写入）：

1. **免注册一键体验**：
   - 自动初始化 RBAC，并创建只读访客账号 `demo@deltarag.local`（角色 `viewer`）与内部锁定管理员账号。
   - 登录页（`/`、`/login`）默认选中「演示」滑块，并保留「登录」和「注册」。点击「一键进入在线体验」会调用 `POST /api/v1/auth/demo-login` 获取只读访客会话并进入 Studio。退出演示后可切换到账号登录或注册。
   - 顶部提供演示模式提示条与快捷跳转入口（50 页 PDF 演进 / 双时态检索 / 目录图谱 / 评测报告 / 三维时空图谱 / 私有部署指南）。

2. **自动预置多版本示例知识库**：
   - **`default`（DeltaCloud SLA / 隐私条款 & 多模态图表库）**：
     - `docs/pricing-and-sla.md`（`v1 → v2`：套餐涨价、旧 Basic Auth 废止、Webhook HMAC 新增）
     - `legal/enterprise-privacy-policy.md`（`v1 → v2 → v3`：三版合规演进与模型训练零使用承诺）
     - `reports/q3-multimodal-benchmark.pdf`（`v1 → v2`：性能柱状图视觉 Diff + 系统架构拓扑图跨页 `SHIFTED` 零重算复用）
   - **`finance-reports`（财报与双时态业绩指引）**：
     - `finance/nebula-2026-quarterly-report.md`（Q2 → Q3 营收与毛利修订）
     - `finance/nebula-2026-q4-guidance.md`（**预约生效 `valid_from = now + 30d`**，隔离存放于 `chunks_staged`，现行检索 0% 提前泄漏）
     - `finance/nebula-revenue-charts.pdf`（Q2 → Q3 营收柱状图视觉对比）
   - **`operations-50p-pdf`（50 页运维手册 PDF 五版演进）**：
     - `operations/manual-50p.pdf`（`v1` 50 页基线 → `v2` 仅改 2 页并触发 Stage-0 跳过 48/50 页 → `v3` 插页与章节重命名 → `v4` 删页无幽灵召回 → `v5` 52 页预约生效版本）
   - **`official-samples`（可选，本地挂载 `benchmarks/datasets/studio/` 时自动加载）**：
     - 自动导入 `beir_scifact` / `beir_fiqa` 官方评测语料样例。

3. **预置对话与评测报告**：
   - `/chat` 预置一条含工具调用时间线（`compare_versions` + `search_latest`）、可点击文档引证与内嵌视觉图表的只读示范会话；访客新建会话即可实时试用零费用本地多模态检索对话。
   - `/benchmark` 启动自动完成一次离线 `deltarag_core` BEIR 协议评测，打开页面即可查看 nDCG@10 / MRR@10 / Recall@10 与 LlamaIndex/Haystack 基线对比，并可随时再次点击运行。

## 二、安全边界与零上游 API 费用硬约束

下列限制适用于演示沙箱。生产账号仍按平台权限操作。

| 防护面 | 锁定策略 |
| :--- | :--- |
| **零上游 API 费用** | `enforce_demo_config()` 强制锁定 `embedding=mock`、`reranker=mock`、`llm=none`、`web_search=none`、`web_fetch=none (fallback=false)`、`profiles=[]`，忽略环境变量中的 `DASHSCOPE_API_KEY` 与历史数据库持久化配置。 |
| **禁止主机/外部探测** | 强制关闭 `mcp_stdio_enabled`、`allow_local_provider_urls`，返回 `403` 禁用 `/api/v1/tools/web-fetch`、MCP `web_fetch`、外部 MCP 配置、模型连接测试、拉取上游模型列表、GitHub Skill 导入与 IM 通道。 |
| **禁止自由注册与篡改** | 返回 `403` 禁用 `/api/v1/auth/register`、`/api/v1/auth/login-or-register`、个人资料/头像/密码修改、OAuth/Passkey/SMTP、全局设置写入、会话公开分享链接、文档写入、连接器配置/浏览/导入，以及 `/git/{collection}.git` 的克隆与推送。 |
| **资源与频次上限** | 内置 `DemoRateLimiter` 按 IP 限流（登录、检索、对话、评测）；限制单条消息长度（默认 2000 字符）、对话轮次（30 轮）、禁止聊天上传文件、限制多模态检索图片 ≤ 2MB、评测仅允许运行内置 `deltarag_core`，并自动裁剪历史访客会话与过期 Session。 |

接口 `GET /api/v1/auth/status` 中，`demo.enabled` 表示部署提供演示入口，`demo_mode` 表示当前会话是演示访客。

## 三、快速启动与公网部署

### 1. 本地开发 / 验证

```bash
DELTARAG_DEMO_MODE=true DELTARAG_HOST=127.0.0.1 DELTARAG_PORT=8000 deltarag-api
```

### 2. 一键脚本部署（推荐）

使用 `scripts/deploy.sh --demo`（Windows PowerShell 使用 `.\scripts\deploy.ps1 -Demo`）一键启动单容器演示栈：

```bash
# 本地 / 单容器预览（http://127.0.0.1:8080）
./scripts/deploy.sh --demo

# 搭配 Caddy（自动 Let's Encrypt HTTPS，自动开启 DELTARAG_COOKIE_SECURE=true）
./scripts/deploy.sh --demo --proxy caddy --domain demo.your-domain.com

# 搭配 Nginx（内置 limit_req_zone 三级限流 + SSE 防缓冲）
./scripts/deploy.sh --demo --proxy nginx

# 查看部署计划 / 状态 / 日志 / 停止
./scripts/deploy.sh --demo --plan
./scripts/deploy.sh --demo --status
./scripts/deploy.sh --demo --logs
./scripts/deploy.sh --demo --stop
```

### 3. 直接使用 Docker Compose（等价命令）

```bash
# 单容器预览
docker compose -f docker-compose.demo.yml up -d --build

# Caddy 反代
DEMO_DOMAIN=demo.your-domain.com DELTARAG_COOKIE_SECURE=true \
  docker compose -f docker-compose.demo.yml --profile caddy up -d --build

# Nginx 反代
DELTARAG_COOKIE_SECURE=true \
  docker compose -f docker-compose.demo.yml --profile nginx up -d --build
```

### 4. 演示入口 + Full 企业栈共存（`--demo-full`）

`--demo` 是单容器 Lite + Mock 的零成本沙箱。若生产侧需要 PostgreSQL/ParadeDB、Qdrant、RustFS 与 Redis，同时又要保留免注册演示入口，使用 `--demo-full`：

```bash
./scripts/deploy.sh --demo-full
# 等价：docker compose -f docker-compose.demo-full.yml up -d --build
```

两种实例的分工：

| | 生产实例 | 演示沙箱 |
| :--- | :--- | :--- |
| 存储 | PostgreSQL/ParadeDB | 独立 SQLite（`/app/data/demo-sandbox`） |
| 向量 | Qdrant | embedded |
| 对象存储 | RustFS（S3） | local |
| 缓存 | Redis | memory |
| 模型 | 部署配置的真实模型 | 强制 mock（`enforce_demo_config`） |
| 定时重置 | 不受影响 | 仅沙箱目录 |

生产实例在 `create_app()` 中以 `demo.enabled = False` 构造，因此**不会**被 `enforce_demo_config()` 锁定；沙箱目录必须与生产 CAS 目录分离，否则 `sandbox_config()` 会直接抛出 `ValueError` 拒绝启动。

主密钥按后端分别解析：生产（postgres）使用 `cas_dir` 的父目录 `/app/data/.master.key`，沙箱（sqlite）使用自身目录下的 `.master.key`，两者互不覆盖。

演示模式仍禁止 vLLM 与 Ollama（`--demo-full --vllm` 或 `--ollama` 会以退出码 2 拒绝）。

### 5. 定时快照重置（Cron）

演示 Compose 配置将既有的 `./data/demo` 继续用作沙箱，将生产账号和数据存放在 `./data/demo-production`。快照重置脚本只操作沙箱目录。直接使用环境变量启动时，沙箱默认使用生产 SQLite 路径旁的 `demo-sandbox` 子目录。从旧版独立演示迁移时，可用 `DELTARAG_DEMO_SANDBOX_DIR` 指向原演示目录，并为生产库配置不同的路径。

首次注册生产管理员时，在「注册」选项卡填入 `DELTARAG_BOOTSTRAP_TOKEN`。若启动时未指定令牌，容器会生成一个，可从生产数据目录的 `.bootstrap-token` 文件读取。

首次启动健康后抓取一份干净黄金快照，后续每 6 小时秒级原子恢复：

```bash
chmod +x scripts/demo_reset.sh
./scripts/demo_reset.sh --snapshot

# 加入 crontab（每 6 小时重置一次）：
# 0 */6 * * * /path/to/DeltaRAG/scripts/demo_reset.sh --reset >> /var/log/deltarag-demo-reset.log 2>&1
```

## 四、环境变量一览

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `DELTARAG_DEMO_MODE` | `false` | 设为 `true` 在常规登录页开启演示入口 |
| `DELTARAG_DEMO_SANDBOX_DIR` | 生产 SQLite 路径旁的 `demo-sandbox` | 演示数据库和文件的独立目录 |
| `DELTARAG_DEMO_FULL_DATA_DIR` | `./data/demo-full` | `--demo-full` 部署的数据目录（生产库 + `demo-sandbox/`） |
| `DELTARAG_DEMO_PRODUCTION_DATA_DIR` | `./data/demo-production` | 演示 Compose 部署中的生产数据目录 |
| `DELTARAG_DEMO_WORKSPACE_NAME` | `DeltaRAG Live Demo` | 演示工作区名称 |
| `DELTARAG_DEMO_RESET_INTERVAL_HOURS` | `6` | 前端提示条显示的定时重置周期（小时） |
| `DELTARAG_DEMO_RATE_LIMIT_RPM` | `60` | 单 IP 每分钟请求限额（后端兜底限流） |
| `DELTARAG_TRUSTED_PROXY_IPS` | 空 | 逗号分隔的可信反向代理 IP。部署 Caddy 或 Nginx 时填写直接连接应用的代理 IP，并由代理设置客户端转发头。留空时同一个代理的请求共用后端限额。 |
| `DELTARAG_DEMO_SEED_50PAGE_PDF` | `true` | 是否预置 50 页五版运维手册 PDF |
| `DELTARAG_DEMO_SEED_PUBLIC_SAMPLES` | `true` | 本地存在 `benchmarks/datasets/studio/` 时是否导入官方评测样例 |
| `DELTARAG_DEMO_SEED_BENCHMARK` | `true` | 启动时是否预跑内置 `deltarag_core` 评测报告 |
