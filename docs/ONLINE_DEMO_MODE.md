# DeltaRAG 线上演示模式（Online Demo Mode）

基于单容器 **Lite（SQLite + 本地 CAS）+ Mock 多模态引擎** 的零费用公网体验沙箱，由 `DELTARAG_DEMO_MODE=true` 开关控制，供 GitHub 访客与顶会 Demo Paper 评审零注册、零 API 费用在线试用。

## 一、核心特性与预置演示内容

当 `DELTARAG_DEMO_MODE=true` 启动时，服务自动完成以下初始化（幂等，重复重启不会重复写入）：

1. **免注册一键体验**：
   - 自动初始化 RBAC，并创建只读访客账号 `demo@deltarag.local`（角色 `viewer`）与内部锁定管理员账号。
   - 登录页（`/`、`/login`）展示「一键进入在线体验」入口，调用 `POST /api/v1/auth/demo-login` 发放受限只读会话 Cookie，直接进入 Studio。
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

启用 `DELTARAG_DEMO_MODE=true` 后，后端在配置加载、持久化配置读取及路由层多重加固：

| 防护面 | 锁定策略 |
| :--- | :--- |
| **零上游 API 费用** | `enforce_demo_config()` 强制锁定 `embedding=mock`、`reranker=mock`、`llm=none`、`web_search=none`、`web_fetch=none (fallback=false)`、`profiles=[]`，忽略环境变量中的 `DASHSCOPE_API_KEY` 与历史数据库持久化配置。 |
| **禁止主机/外部探测** | 强制关闭 `mcp_stdio_enabled`、`allow_local_provider_urls`，返回 `403` 禁用 `/api/v1/tools/web-fetch`、MCP `web_fetch`、外部 MCP 配置、模型连接测试、拉取上游模型列表、GitHub Skill 导入与 IM 通道。 |
| **禁止自由注册与篡改** | 返回 `403` 禁用 `/api/v1/auth/register`、`/api/v1/auth/login-or-register`、个人资料/头像/密码修改、OAuth/Passkey/SMTP、全局设置写入、会话公开分享链接、文档写入、连接器配置/浏览/导入，以及 `/git/{collection}.git` 的克隆与推送。 |
| **资源与频次上限** | 内置 `DemoRateLimiter` 按 IP 限流（登录、检索、对话、评测）；限制单条消息长度（默认 2000 字符）、对话轮次（30 轮）、禁止聊天上传文件、限制多模态检索图片 ≤ 2MB、评测仅允许运行内置 `deltarag_core`，并自动裁剪历史访客会话与过期 Session。 |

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

### 4. 定时快照重置（Cron）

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
| `DELTARAG_DEMO_MODE` | `false` | 设为 `true` 开启线上演示沙箱模式 |
| `DELTARAG_DEMO_WORKSPACE_NAME` | `DeltaRAG Live Demo` | 演示工作区名称 |
| `DELTARAG_DEMO_RESET_INTERVAL_HOURS` | `6` | 前端提示条显示的定时重置周期（小时） |
| `DELTARAG_DEMO_RATE_LIMIT_RPM` | `60` | 单 IP 每分钟请求限额（后端兜底限流） |
| `DELTARAG_TRUSTED_PROXY_IPS` | 空 | 逗号分隔的可信反向代理 IP。部署 Caddy 或 Nginx 时填写直接连接应用的代理 IP，并由代理设置客户端转发头。留空时同一个代理的请求共用后端限额。 |
| `DELTARAG_DEMO_SEED_50PAGE_PDF` | `true` | 是否预置 50 页五版运维手册 PDF |
| `DELTARAG_DEMO_SEED_PUBLIC_SAMPLES` | `true` | 本地存在 `benchmarks/datasets/studio/` 时是否导入官方评测样例 |
| `DELTARAG_DEMO_SEED_BENCHMARK` | `true` | 启动时是否预跑内置 `deltarag_core` 评测报告 |
