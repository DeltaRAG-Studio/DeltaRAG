import packageInfo from "../../../package.json";
import type { Locale } from "@/i18n";
import { rcReleaseNotes } from "./rcReleaseNotes";

export const APP_VERSION = packageInfo.version;
export const GITHUB_REPO_URL = "https://github.com/DeltaRAG-Studio/DeltaRAG";

export const RELEASE_NOTES: Record<
  "zh" | "en",
  Array<{ version: string; date: string; tag: string; items: string[] }>
> = {
  zh: [
    rcReleaseNotes.zh,
    {
      version: "v0.3.3",
      date: "2026-12-12",
      tag: "",
      items: [
        "企业工作区单点登录（SSO）预览版支持客户自管的 OIDC 提供方，管理员可配置并邀请成员，企业会话限定在本工作区。",
        "可选的正式知识库要求文档先发布，并在每次写入和修订时记录带时区的生效时间；Studio 在建库、上传和保存时提供发布控件。",
        "Exp 10 检索升级：引用保留原始来源版本，支持精确标识符排序、结构召回恢复、自适应重排与大纲权重，单结果查询可绕过向量检索。",
        "开放注册默认关闭；归档权限与永久删除分离；消息渠道凭据加密存储；公开健康检查不再探测外部服务。",
      ],
    },
    {
      version: "v0.3.0",
      date: "2026-12-09",
      tag: "",
      items: [
        "长文档对齐不再为万级切片分配巨大的临时矩阵。历史目录加权、视觉名额保底和目录差分路由默认开启；同步上传仍返回 200。",
        "从 v0.2.9 原地升级会保留文档、历史、向量和对话，并为既有账号补建个人工作区。未绑定工作区的旧 IM 渠道会提示重新保存。",
        "GitHub 连接器为正式可用。其余连接器为 Beta，微信 iLink 为 Preview。PostgreSQL 部署请使用单个 API 副本。",
      ],
    },
    {
      version: "v0.2.9",
      date: "2026-12-08",
      tag: "",
      items: [
        "恢复版本更新弹窗的彩色纸屑动画，登录页加入与工作台一致的骨架加载状态。",
        "Studio 新增日语。Full 部署可按需启用原生 Docling 版面解析。",
        "统一验证、密码重置、邀请和 SMTP 测试邮件样式。阿里云百炼模型设置改用「国际版」。",
        "平台管理员可在用户页管理所有租户；聊天工具调用在当前回复结束后继续展开。",
        "概览按需下载公开示例，基准测试新增 LivingDocBench 与 QASPER 逐题回放。",
        "完善 LivingDocBench 的语料采集与核验流程，并补充公开 PDF 的解析和检索对照。",
      ],
    },
    {
      version: "v0.2.8",
      date: "2026-12-07",
      tag: "",
      items: [
        "Studio 全面体验升级：前端 i18n 新增繁中、德语、法语、西语（共 6 种语言）；新增含左侧导航栏与对话列表的完整骨架屏加载 UI 与 401/403/404/500 报错页；/documents 新增「数据库可视化」（2D 双时态分区矩阵 + 3D/4D 时空坐标系）；/overview 支持静态与动态多版本数据集分类独立导入，并将 4 套 BEIR/HotpotQA 示例与 2 套动态多版本示例直接内置进 Python 包与 Docker 镜像，彻底解决全新服务器示例数为 0 的问题。",
        "模型、技能与实验室能力增强：AI 对话弹窗区分内置/外部 Skills 并严格 RBAC 隔离；/settings/models 区分阿里云百炼中国大陆版与海外版端点及独立凭据；修复知识库自定义向量维度不生效的 Bug（默认维度保持 1024）；/settings/lab 新增平台级数据库持久化的 /login 视觉风格开关（仅平台管理员可访问，默认关闭）。",
        "身份认证与 MCP 安全加固：修复 /settings/profile 添加 Passkey 报 500 问题；/settings/others 与 /settings/mcp 支持反代 HTTPS/SSL 自动识别，邮箱验证开关与 SMTP 开启状态联动，支持未保存草稿直接发送测试邮件，/login 登录页移除冗余第三方协议勾选；封堵 /api/v1/system/mcp-config 越权与宿主机路径泄露并新增 Studio /mcp 端点；RBAC 升级 CAS 乐观锁并新增登录防爆破限流、版本化数据库迁移与历史分区复合索引。",
        "低门槛与防冲突部署升级：所有 Docker 宿主机默认端口统一迁移至非冲突高位端口段（Studio 18080、ParadeDB 15432、Qdrant 16333/16334、Redis 16379、RustFS 19000/19001、vLLM 18001-18003、Ollama 21434）；新增零克隆一键启动、交互式向导（--wizard）、--full --components / --ollama / --proxy 全模式覆盖、依赖端口默认仅绑 127.0.0.1、公网随机强密码、升级前自动备份与失败回滚以及备份/恢复/保数据卸载。",
      ],
    },
    {
      version: "v0.2.7",
      date: "2026-12-07",
      tag: "",
      items: [
        "统一路由检索与持久化异步解析：新增 REST /retrieve、Scoped Tools /routed-search 与 MCP routed_search（支持 auto/corpus_hybrid/tree_drilldown/blended 与双时态快照），新增 POST .../upsert-file-async（202 毫秒级入队）与 ingest_jobs 崩溃恢复及分阶段 P50/P95 延迟统计。",
        "新增 PostgreSQL Row-Level Security（19 张租户表可选引擎级物理隔离、连接池租户绑定与归还防串流清理）及一揽子高危安全加固（封堵非存在库写入绕过、Demo 写入锁定、私有库 /blobs ACL、SVG 沙箱 CSP、系统探针鉴权脱敏、重置码防爆破与 XFF 信任边界）。",
        "新增 Jina AI 云端多模态适配（jina-embeddings-v4/v3、jina-reranker-m0/v3.5/v3/v2-base-multilingual），修复 Docker 容器内 DeltaRAG 连接宿主机本地 vLLM/Ollama 的网关与代理劫持问题，并修复 Qdrant <1024 维补零向量静默零召回与 ParadeDB BM25 标点 500。",
        "升级 /settings/lab 新增 5 项默认关闭的持久化实验室开关（含零 LLM Merkle tree_diff 变更路由），统一 /login 与 /settings/teams 平台管理员文案，并完成 Exp 5（Merkle 目录树 vs PageIndex）、LivingDocBench v1 规范及产业落地场景实证报告。",
      ],
    },
    {
      version: "v0.2.6",
      date: "2026-12-07",
      tag: "",
      items: [
        "科研成果反哺线上 RAG 核心引擎：跨模态精排默认候选预算下调至 Pareto 最优点 8（约降 30% 重排费用并降低 P95 延迟）；FastCDC 针对中文长句启用自适应 Gear 掩码，中文头/中/尾编辑复用率由 34.9% / 48.4% / 87.1% 跃升至 97.1% / 94.2% / 97.1%；CSR 演化对齐实现 100% 确定性索引排序与并列打平；Qdrant 活跃投影新增 Churn-Aware 段压缩阈值配置；修复跨页回退缺失坐标继承旧框的隐患并保持 100% 正文向量复用。",
        "上线零费用在线演示模式（DELTARAG_DEMO_MODE=true）：内置 4 套多版本示例库、一键只读体验入口、限流反代与快照重置脚本；部署脚本新增 --demo、--latest 与跨系统后台自动更新（macOS launchd / Linux systemd & cron / Windows Task Scheduler）。",
        "全面升级用量分析（/usage）与基准测试可视化（/benchmark）：支持多厂商模型成本估算与 11 种主流货币实时汇率换算；新增实时 SSE 反黑盒检索流水线可视化、阶段瀑布耗时与逐题归因追踪。",
        "完成 Exp 3 真实 PDF 端到端多模态评测（9 PDF / 216 题 / Docling 区域引文 +65.74pp）、LivingDocBench 多版本实测，以及 Exp 6 全模块消融、25K 文本稀释保底检验与 100 轮高 Churn PostgreSQL/Qdrant 压测。",
      ],
    },
    {
      version: "v0.2.5",
      date: "2026-12-06",
      tag: "",
      items: [
        "设置新增个人 / 工作区 / 平台三级作用域管理（模型、外部 MCP 与 Skills），支持策略准入、版本乐观锁校验、凭据池加密轮询以及从 GitHub 仓库一键导入 Skills。",
        "新增独立模型用途路由（会话标题、写作辅助、追问建议）与严格系统提示词约束，提升结构化输出稳定性；外部 MCP 升级至 Streamable HTTP 发现与 SSRF 安全传输。",
        "全面升级编辑模式（/editor）：目录支持收起展开、AI 辅助写作复用对话式交互体验、支持内联图片上传与工具栏草稿胶囊，并铺满窗口四边等距显示。",
        "全面升级用量（/usage）、基准测试（/benchmark）、文档列表与对话折叠体验（深度思考与工具调用完成后自动收起），统一全站下拉菜单与弹窗规范。",
        "新增平台实验室（/settings/lab），支持启用直线全屏 ASCII 彩虹登录页；登录页回归经典测评卡片并支持点击弹窗查看全量基准详情（BEIR SciFact / NFCorpus / ViDoRe TAT-DQA）；提供 Lite 到 PostgreSQL 迁移脚本。",
      ],
    },
    {
      version: "v0.2.4",
      date: "2026-12-06",
      tag: "",
      items: [
        "关于页直接展示待更新版本的发布说明，并新增开源项目致谢。",
        "知识库设置统一基本设置和访问权限的入口。侧栏与向导同步排序，设置页按个人、工作区或平台展示范围。",
        "新增用量、基准测试和带作用域的 API Key。可评测所选知识库或复制 AI 调用提示词，并支持 OKF、NLWeb 和 OpenAI 形状的检索接口。",
        "新增对话分享、Markdown 文档编辑与双语服务条款。已有账号直接登录，注册单独确认协议。",
        "Linux、macOS 和 Windows 可用轻量脚本启动单容器。检索接口会报告各通道的就绪状态和降级原因。",
      ],
    },
    {
      version: "v0.2.3",
      date: "2026-12-06",
      tag: "",
      items: [
        "历史目录浏览与检索共用同一快照：REST 目录接口与 MCP browse_doc_tree 支持 at_time / as_known_at，按可见修订重算章节引用。",
        "检索新增可选 historical_tree_boost：只对快照内已可见候选加分并复用查询向量；FIPS 203 对照章节 Hit@5 由 26/40 提升到 27/40，MRR 0.480 → 0.514，错误修订命中为 0。",
        "预约生效（staged）修订启用页级跳过：受控 52 页 PDF 复用 51 页，生效边界后仍召回新增证据。",
        "目录图谱改为右栏详情与筛选，占比按可见权重显示（<0.1% 单独标注），环形图仅展开所选文档章节，图表支持键盘操作，新增拆分/合并状态。",
        "模型设置把附加模型并入嵌入、重排、对话各自区块并校验重复；对话输入区在窄屏收起为图标；README 七种语言新增界面截图。",
      ],
    },
    {
      version: "v0.2.2",
      date: "2026-12-06",
      tag: "",
      items: [
        "模型服务新增模型池：可从不同供应商添加多个嵌入、重排与对话模型，逐条配置端点、密钥、向量维度、多模态、思考能力与上下文长度，并支持测试、编辑、设为默认。",
        "新增模型大全：内置精选模型库（含向量维度与多模态能力），并实时拉取 models.dev 与 OpenRouter 的上下文、模态与思考能力，一键加入模型池。",
        "知识库支持按库绑定嵌入与重排模型及向量维度；已有向量后嵌入模型锁定，多模态知识库强制使用支持图像的模型。/kb 新增新建入口与模型徽标。",
        "跨知识库检索按库解析嵌入/重排模型，向量空间不同时按排名融合，避免分数混排。",
        "新增每小时自动检查更新：设置 → 关于页可关闭，发现新版本时右下角弹出提示，点击即可查看更新内容并跳转 GitHub Release。",
      ],
    },
    {
      version: "v0.2.1",
      date: "2026-12-05",
      tag: "",
      items: [
        "新增知识库页（/kb）：在当前工作区里改名、改简介、删除，并打开对应文档；卡片显示创建者头像和名称，页头切换工作区。",
        "对话移到设置下方。侧栏按时间列出最近对话，对话页去掉记录抽屉，保留新建，并支持把当前对话导出为 TXT、JSON 或 Markdown。",
        "快速跳转可以搜索任意对话。空白对话提供更多预设问题，并用「换一批」轮换。",
        "网络搜索新增 DeepSeek Search API。示例数据补上 BEIR FiQA-2018，凑满 6 组公开样本。",
        "顶部知识库切换器只负责切换，并显示会被截断的简介。",
      ],
    },
    {
      version: "v0.2.0",
      date: "2026-12-05",
      tag: "",
      items: [
        "新增多租户工作区逻辑隔离与分级 RBAC（支持按工作区覆盖成员角色、直接添加/移除成员、会话归属隔离与设置页子路由权限控制）。",
        "新增个人资料设置（/settings/profile），支持上传自定义头像、修改昵称/职位/简介、修改密码及下线其他设备会话。",
        "重构目录结构视图为 50/50 分屏交互式面积图（Treemap）与可旋转双层环形图（Sunburst），并升级跨版本分块演化轨迹与多通道召回归因流水线。",
        "接入 @lobehub/icons 官方品牌图标库，覆盖 MCP 客户端（Grok Build、Claude、Windsurf、Codex 等）、模型提供商与全量模型图标。",
        "支持配置多个对话模型并在 AI 对话页随时切换，支持 AI 回答内联渲染知识库图表与侧栏点击预览引用文档。",
        "核心算法升级：跨版本演化对齐改用分块 int32 CSR 精确矩阵乘（NIST FIPS 203 对齐加速 46.6x）、持久化可恢复异步回填队列与两阶段联邦检索。",
      ],
    },
    {
      version: "v0.1.0",
      date: "2026-12-04",
      tag: "Initial",
      items: [
        "发布 LLM-Free 增量多模态 RAG 引擎核心：Stage-0 页级跳过、Docling/MinerU 布局解析、BLAKE3/xxHash64 精确差分复用。",
        "实现三分区双时态隔离（Active / Staged / History），支持零幽灵召回、历史时间点回溯（Point-in-Time）与跨版本对比。",
        "支持阿里百炼（DashScope qwen3-vl）、本地 vLLM 与 OpenAI 兼容服务，内置 MCP Server（Stdio / Streamable HTTP）与 React Studio 工作台。",
      ],
    },
  ],
  en: [
    rcReleaseNotes.en,
    {
      version: "v0.3.3",
      date: "2026-12-12",
      tag: "",
      items: [
        "Enterprise workspace SSO preview supports customer-managed OIDC providers. Administrators configure the provider and invite members, and enterprise sessions stay scoped to their workspace.",
        "Opt-in formal knowledge bases require published documents and an explicit, timezone-aware effective date on every write and revision. Studio exposes the publication controls when creating a knowledge base, uploading, or saving an edit.",
        "Exp 10 retrieval: citations keep the original source version, with exact identifier ranking, structural recall recovery, adaptive reranking and outline weighting, and an embedding bypass for unique single-result queries.",
        "Open signup now defaults to closed, archive access is separate from permanent deletion, messaging channel credentials are encrypted at rest, and public health checks no longer probe live providers.",
      ],
    },
    {
      version: "v0.3.0",
      date: "2026-12-09",
      tag: "",
      items: [
        "Large-document alignment no longer allocates a huge temporary matrix. Historical tree boost, visual reservation, and tree-diff routing are on by default. Synchronous upload still returns 200.",
        "An in-place upgrade from v0.2.9 keeps documents, history, vectors, and chats, and gives existing accounts a personal workspace. An old IM channel without a workspace asks you to save it again.",
        "GitHub import is generally available. The other connectors are Beta, and WeChat iLink is Preview. Run PostgreSQL with one API replica.",
      ],
    },
    {
      version: "v0.2.9",
      date: "2026-12-08",
      tag: "",
      items: [
        "Restored the release celebration and added a sign-in skeleton that matches the Studio.",
        "Added Japanese to the Studio and optional native Docling parsing for Full deployments.",
        "Updated the verification, password reset, invitation, and SMTP test emails to match the Studio.",
        "Added platform-wide user and workspace management. Tool calls stay open after the current reply.",
        "Overview downloads public samples on demand. Benchmarks can replay LivingDocBench and QASPER results.",
        "Expanded LivingDocBench corpus intake and verification, and added a paired parser and retrieval study on public PDFs.",
      ],
    },
    {
      version: "v0.2.8",
      date: "2026-12-07",
      tag: "",
      items: [
        "Major Studio UX upgrades: added 4 new UI locales (zh-TW, de, fr, es — 6 languages total); added full shimmer Skeleton UI including floating left sidebar & chat-list skeletons plus 401/403/404/500 error pages; added Database Visualization on /documents (2D Bi-Temporal Partition Matrix + interactive 3D/4D Space-Time Atlas); split /overview sample datasets into Static & Dynamic categories and bundled 4 BEIR/HotpotQA static packs + 2 multi-version dynamic packs directly inside the Python package & Docker image.",
        "Model, Skills & Lab enhancements: split Chat Tools & Skills into Built-in vs External Skills with strict RBAC isolation; distinguished Alibaba Bailian China Mainland vs International endpoints and credentials; fixed custom per-KB embedding dimensions not taking effect (keeping default 1024d); and moved /settings/lab login visual style to a platform-persisted, Platform Admin-only toggle (off by default).",
        "Auth, MCP & Storage hardening: fixed Passkey HTTP 500; added proxy-aware HTTPS/SSL detection on /settings/others & /settings/mcp, gated email verification on SMTP enablement, enabled SMTP test-email using unsaved form drafts, and removed redundant OAuth terms checkbox on /login; hardened /api/v1/system/mcp-config against unauthenticated/non-admin leaks and mounted Studio /mcp; upgraded RBAC to CAS optimistic locking with login brute-force lockout, versioned schema migrations, and chunks_history bi-temporal indexes.",
        "Low-barrier, conflict-free deployment overhaul: shifted all Docker host ports to non-conflicting high ports (Studio 18080, ParadeDB 15432, Qdrant 16333/16334, Redis 16379, RustFS 19000/19001, vLLM 18001-18003, Ollama 21434); added zero-clone Quickstart, --wizard, --full --components / --ollama / --proxy across all modes, loopback-pinned backing services, auto-generated public secrets, pre-upgrade backup + rollback, and --backup/--restore/--uninstall.",
      ],
    },
    {
      version: "v0.2.7",
      date: "2026-12-07",
      tag: "",
      items: [
        "Unified routed retrieval & durable async parsing: added REST /retrieve, Scoped Tools /routed-search, and MCP routed_search (auto/corpus_hybrid/tree_drilldown/blended with bi-temporal snapshots), plus POST .../upsert-file-async (202 immediate enqueue), crash-recoverable ingest_jobs, and stage P50/P95 latency metrics.",
        "Added optional 19-table PostgreSQL Row-Level Security (RLS) with pool-safe tenant context binding and closed critical security audit findings (non-existent KB write bypass, demo upload lockouts, private KB /blobs ACL, SVG CSP sandbox, authenticated infrastructure/probe endpoints with credential redaction, password-reset brute-force lockout, and trusted-proxy XFF handling).",
        "Added Jina AI cloud multimodal support (jina-embeddings-v4/v3 and jina-reranker-m0/v3.5/v3/v2-base-multilingual), fixed Docker-to-host local vLLM/Ollama connectivity via host.docker.internal + proxy bypass, and fixed Qdrant <1024d zero-recall and ParadeDB BM25 punctuation HTTP 500s.",
        "Expanded /settings/lab with 5 opt-in, backend-persisted research toggles (all off by default, including zero-LLM Merkle tree_diff change routing), clarified Platform Admin vs Workspace Admin copy across /login and /settings/teams, and published Exp 5 (Merkle TOC vs PageIndex), LivingDocBench v1 Spec, and real-world scenario research.",
      ],
    },
    {
      version: "v0.2.6",
      date: "2026-12-07",
      tag: "",
      items: [
        "Research-backed production RAG upgrades: lowered default rerank candidate budget to the Pareto optimum of 8 (~30% lower rerank cost and lower P95 latency); added CJK-aware FastCDC Gear masks boosting Chinese head/mid/tail edit reuse from 34.9% / 48.4% / 87.1% to 97.1% / 94.2% / 97.1%; enforced 100% deterministic CSR tie-breaking; added churn-aware Qdrant compaction thresholds; and decoupled cross-page exact-content vector reuse from stale bounding boxes.",
        "Added zero-API-cost Online Demo Mode (DELTARAG_DEMO_MODE=true) with four seeded multi-version KBs, 1-click viewer entry, rate-limiting proxies, and snapshot reset tooling, plus universal deploy upgrades (--demo, --latest, and cross-OS background auto-update).",
        "Upgraded Usage (/usage) with multi-vendor cost estimation and 11-currency live FX conversion, and added an anti-black-box live SSE RAG pipeline visualizer on /benchmark with stage waterfalls and candidate score decompositions.",
        "Published formal Exp 3 real-PDF multimodal retrieval (+65.74pp region citation Hit@4 on Docling), LivingDocBench multi-version evaluations, and Exp 6 engine ablations, 25K text-dilution visual reservation tests, and 100-round high-churn PostgreSQL/Qdrant HNSW stress tests.",
      ],
    },
    {
      version: "v0.2.5",
      date: "2026-12-06",
      tag: "",
      items: [
        "Added three-tier scoped settings (personal, workspace, platform) for Models, external MCP, and Skills with policy enforcement, version-checked writes, encrypted provider API key pools with rotation, and GitHub Skills import.",
        "Added independent model purpose routing (titles, writing assist, follow-up suggestions) with structured prompt constraints, plus Streamable HTTP MCP discovery refresh and pinned public HTTPS transport.",
        "Upgraded the browser Markdown editor (/editor) with a collapsible outline, conversational AI writing sidebar, inline CAS image uploads, compact toolbar draft controls, and symmetrical full-height viewport layout.",
        "Polished Usage (/usage), Benchmarks (/benchmark), Documents table layout, and Chat auto-collapse for finished deep-thinking and tool-call blocks, while standardizing searchable OptionSelect menus and official dialogs across Studio.",
        "Added platform Lab settings (/settings/lab) for opt-in straight-beam ASCII rainbow sign-in, click-to-inspect full-corpus benchmark dialogs on /login (BEIR SciFact, NFCorpus, ViDoRe TAT-DQA), and Lite-to-PostgreSQL migration tooling.",
      ],
    },
    {
      version: "v0.2.4",
      date: "2026-12-06",
      tag: "",
      items: [
        "About shows release notes for the available update and adds open-source acknowledgements.",
        "Knowledge-base settings combine general and access controls. The sidebar and tour share an order, and settings show personal, workspace or platform context.",
        "Added usage tracking, selected-base benchmarks, scoped keys and a copyable AI API guide. Integration endpoints support OKF, NLWeb and OpenAI-shaped search.",
        "Added conversation sharing, Markdown editing and bilingual legal pages. Existing users can sign in without accepting registration terms again.",
        "Linux, macOS and Windows launchers support single-container deployment. Search reports channel readiness and degradation.",
      ],
    },
    {
      version: "v0.2.3",
      date: "2026-12-06",
      tag: "",
      items: [
        "历史目录浏览与检索共用同一快照：REST 目录接口与 MCP browse_doc_tree 支持 at_time / as_known_at，按可见修订重算章节引用。",
        "检索新增可选 historical_tree_boost：只对快照内已可见候选加分并复用查询向量；FIPS 203 对照章节 Hit@5 由 26/40 提升到 27/40，MRR 0.480 → 0.514，错误修订命中为 0。",
        "预约生效（staged）修订启用页级跳过：受控 52 页 PDF 复用 51 页，生效边界后仍召回新增证据。",
        "目录图谱改为右栏详情与筛选，占比按可见权重显示（<0.1% 单独标注），环形图仅展开所选文档章节，图表支持键盘操作，新增拆分/合并状态。",
        "模型设置把附加模型并入嵌入、重排、对话各自区块并校验重复；对话输入区在窄屏收起为图标；README 七种语言新增界面截图。",
      ],
    },
    {
      version: "v0.2.2",
      date: "2026-12-06",
      tag: "",
      items: [
        "模型服务新增模型池：可从不同供应商添加多个嵌入、重排与对话模型，逐条配置端点、密钥、向量维度、多模态、思考能力与上下文长度，并支持测试、编辑、设为默认。",
        "新增模型大全：内置精选模型库（含向量维度与多模态能力），并实时拉取 models.dev 与 OpenRouter 的上下文、模态与思考能力，一键加入模型池。",
        "知识库支持按库绑定嵌入与重排模型及向量维度；已有向量后嵌入模型锁定，多模态知识库强制使用支持图像的模型。/kb 新增新建入口与模型徽标。",
        "跨知识库检索按库解析嵌入/重排模型，向量空间不同时按排名融合，避免分数混排。",
        "新增每小时自动检查更新：设置 → 关于页可关闭，发现新版本时右下角弹出提示，点击即可查看更新内容并跳转 GitHub Release。",
      ],
    },
    {
      version: "v0.2.1",
      date: "2026-12-05",
      tag: "",
      items: [
        "Added a knowledge base page (/kb) to rename, describe, delete, and open bases in the current workspace, with the creator's avatar and name. The header switches workspaces.",
        "Moved Chat below Settings. The sidebar lists recent conversations by time, the in-page history drawer is gone, and the current thread can be exported as TXT, JSON, or Markdown.",
        "Quick jump searches any conversation. The empty chat screen rotates a larger set of starter prompts.",
        "Added DeepSeek Search as a web-search provider and a sixth public sample, BEIR FiQA-2018.",
        "The header knowledge-base switcher only switches bases and shows a truncated description.",
      ],
    },
    {
      version: "v0.2.0",
      date: "2026-12-05",
      tag: "",
      items: [
        "Multi-tenant workspace data isolation and fine-grained RBAC with per-workspace role overrides, direct member management, conversation ownership, and role-gated settings routes.",
        "Added Personal Profile settings (/settings/profile) with custom avatar uploads, display name/title/bio editing, password updates, and multi-device session revocation.",
        "Rebuilt Document Structure explorer into a 50/50 interactive Treemap & smoothly rotating Sunburst canvas with leader lines, version chunk timeline, and multi-channel retrieval attribution.",
        "Integrated @lobehub/icons official brand logos for MCP clients (Grok Build, Claude, Windsurf, Codex), model providers, and models.",
        "Multi-chat-model configuration in Settings with instant switching in AI Chat, inline Markdown media rendering, and side-panel document citation previews.",
        "Core engine upgrades: chunked int32 CSR exact cross-version alignment (46.6x speedup on NIST FIPS 203), persistent recoverable async embedding queue, and two-phase federated search.",
      ],
    },
    {
      version: "v0.1.0",
      date: "2026-12-04",
      tag: "Initial",
      items: [
        "Launched LLM-Free incremental multimodal RAG engine with Stage-0 page-skip, Docling/MinerU layout parsing, and exact chunk-level hash reuse.",
        "Three-partition bi-temporal isolation (Active / Staged / History) guaranteeing zero stale ghost recall with point-in-time and timeline diff queries.",
        "Native support for Alibaba Bailian (DashScope), local vLLM, and OpenAI-compatible providers, plus 6-tool MCP Server and React Studio UI.",
      ],
    },
  ],
};

const japaneseNotes: typeof RELEASE_NOTES.en = [
  rcReleaseNotes.ja,
  {
    version: "v0.3.3",
    date: "2026-12-12",
    tag: "",
    items: [
      "エンタープライズワークスペースのシングルサインオン（SSO）プレビューが顧客管理型の OIDC プロバイダーに対応しました。管理者がプロバイダーを設定してメンバーを招待でき、エンタープライズセッションは該当ワークスペースに限定されます。",
      "オプションの正式ナレッジベースでは、文書の公開と、書き込み・改訂ごとのタイムゾーン付き発効日時の記録が必須になります。Studio はナレッジベース作成、アップロード、保存時に公開コントロールを表示します。",
      "Exp 10 の検索改善：引用に元のソース版を保持し、識別子の厳密ランキング、構造リコール回復、適応型リランキングとアウトライン重み付け、単一結果クエリの埋め込みバイパスを追加しました。",
      "オープン登録は既定で無効になり、アーカイブ権限と完全削除は分離され、メッセージチャネルの認証情報は暗号化保存され、公開ヘルスチェックは外部プロバイダーを確認しません。",
    ],
  },
  {
    version: "v0.2.9",
    date: "2026-12-08",
    tag: "",
    items: [
      "更新内容のダイアログに紙吹雪を復活させ、ログイン画面に読み込み中のスケルトンを追加しました。",
      "Studio が日本語に対応しました。Full 構成では必要に応じて Docling による PDF レイアウト解析を有効にできます。",
      "確認、パスワード再設定、招待、SMTP テストのメールデザインを統一しました。",
      "プラットフォーム管理者向けのユーザーとワークスペースの管理画面を追加しました。応答後もツール呼び出しを展開したままにします。",
      "概要から公開サンプルを必要に応じて取得し、ベンチマーク画面で LivingDocBench と QASPER の結果を再生できます。",
      "LivingDocBench の文書収集と検証の手順を整備し、公開 PDF の解析と検索の比較結果を追加しました。",
    ],
  },
  ...RELEASE_NOTES.en.filter((entry) => entry.tag !== "Current" && !["v0.3.3", "v0.2.9"].includes(entry.version)),
];

export function releaseNotesFor(locale: Locale) {
  if (locale === "ja") return japaneseNotes;
  return RELEASE_NOTES[locale === "zh" || locale === "zh-TW" ? "zh" : "en"];
}
