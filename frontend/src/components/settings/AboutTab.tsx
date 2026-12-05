import { useMutation } from "@tanstack/react-query";
import {
  ArrowUpRight,
  CheckCircle2,
  ChevronDown,
  Clock,
  Compass,
  Cpu,
  ExternalLink,
  GitBranch,
  Layers,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Star,
} from "lucide-react";
import { useState } from "react";
import { api } from "@/api/client";
import { BrandLogo } from "@/components/ui/BrandLogo";
import { Badge, Button, Collapsible } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { useWorkspaceStore } from "@/stores/workspaceStore";

export const APP_VERSION = "0.2.0";
export const GITHUB_REPO_URL = "https://github.com/DeltaRAG-Studio/DeltaRAG";

const RELEASE_NOTES: Record<
  "zh" | "en",
  Array<{ version: string; date: string; tag: string; items: string[] }>
> = {
  zh: [
    {
      version: "v0.2.0",
      date: "2026-12-05",
      tag: "Current",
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
    {
      version: "v0.2.0",
      date: "2026-12-05",
      tag: "Current",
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

export function AboutTab() {
  const { locale, t } = useI18n();
  const openTour = useWorkspaceStore((s) => s.openTour);
  const notes = RELEASE_NOTES[locale === "en" ? "en" : "zh"];

  // Keep ONLY the current version expanded by default; collapse all older versions
  const [expandedVersions, setExpandedVersions] = useState<Record<string, boolean>>(() => {
    const initial: Record<string, boolean> = {};
    for (const rel of notes) {
      initial[rel.version] = rel.tag === "Current";
    }
    return initial;
  });

  const updateMutation = useMutation({
    mutationFn: () => api.checkUpdate(),
  });

  const toggleVersion = (ver: string) => {
    setExpandedVersions((prev) => ({ ...prev, [ver]: !prev[ver] }));
  };

  const updateData = updateMutation.data;

  return (
    <div className="flex flex-col gap-6 divide-y divide-hairline">
      {/* Section 1: Brand Identity, GitHub Star & Update Check */}
      <section className="space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-4 rounded-2xl border border-hairline bg-sidebar/30 p-5">
          <div className="flex items-start gap-4 min-w-0">
            <div className="flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl border border-hairline-strong bg-card shadow-xs">
              <BrandLogo className="h-9 w-9" />
            </div>
            <div className="space-y-1.5 min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-lg font-semibold tracking-tight text-fg">DeltaRAG</h2>
                <Badge className="border-delta-reused/30 bg-delta-reused/10 font-mono text-[11px] font-medium text-delta-reused">
                  v{APP_VERSION}
                </Badge>
                <Badge className="font-mono text-[10.5px]">Apache-2.0</Badge>
              </div>
              <p className="max-w-2xl text-xs leading-relaxed text-fg-secondary">
                {t("about.description")}
              </p>

              {/* GitHub Repo URL + Star CTA */}
              <div className="flex flex-wrap items-center gap-2 pt-1.5">
                <a
                  href={GITHUB_REPO_URL}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/35 bg-amber-500/10 px-3 py-1.5 text-xs font-medium text-amber-700 hover:bg-amber-500/18 dark:text-amber-300 transition-colors"
                >
                  <Star className="h-3.5 w-3.5 fill-amber-500/70 text-amber-500" />
                  <span>{t("about.starOnGithub")}</span>
                  <ArrowUpRight className="h-3 w-3 opacity-70" />
                </a>
                <a
                  href={GITHUB_REPO_URL}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-hairline bg-card px-2.5 py-1.5 font-mono text-[11px] text-fg-secondary hover:border-hairline-strong hover:text-fg transition-colors"
                >
                  <span>DeltaRAG-Studio/DeltaRAG</span>
                  <ExternalLink className="h-3 w-3 opacity-60" />
                </a>
                <button
                  type="button"
                  onClick={openTour}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-hairline bg-card px-2.5 py-1.5 text-[11.5px] font-medium text-fg-secondary hover:border-hairline-strong hover:text-fg transition-colors cursor-pointer"
                >
                  <Compass className="h-3.5 w-3.5 text-fg-muted" />
                  <span>{t("tour.replay")}</span>
                </button>
              </div>

              <div className="flex flex-wrap items-center gap-1.5 pt-1">
                {["FastAPI", "React 19", "PostgreSQL / SQLite", "Docling", "MCP", "Zero-LLM Indexing"].map(
                  (tech) => (
                    <Badge key={tech} className="font-mono text-[10px]">
                      {tech}
                    </Badge>
                  ),
                )}
              </div>
            </div>
          </div>

          {/* Live Check for Updates against DeltaRAG-Studio/DeltaRAG */}
          <div className="flex flex-col items-start sm:items-end gap-1.5 shrink-0">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={updateMutation.isPending}
              onClick={() => updateMutation.mutate()}
            >
              {updateMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RefreshCw className="h-3.5 w-3.5" />
              )}
              {updateMutation.isPending ? t("about.checkingUpdate") : t("about.checkUpdate")}
            </Button>

            {updateData ? (
              <div className="text-[11px] max-w-[260px] sm:text-right space-y-1">
                {updateData.status === "ok" && updateData.has_update ? (
                  <a
                    href={updateData.release_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 font-medium text-delta-shifted hover:underline"
                  >
                    <span>
                      {t("about.updateAvailable", { version: `v${updateData.latest_version}` })}
                    </span>
                    <ArrowUpRight className="h-3 w-3" />
                  </a>
                ) : updateData.status === "ok" ? (
                  <span className="text-delta-reused font-medium">
                    {t("about.upToDate", { version: `v${updateData.current_version}` })}
                  </span>
                ) : updateData.status === "no_releases" ? (
                  <span className="text-fg-muted">
                    {t("about.noReleasesYet", { version: `v${updateData.current_version}` })}
                  </span>
                ) : (
                  <span className="text-delta-danger">
                    {t("about.updateCheckFailed")}
                  </span>
                )}
              </div>
            ) : (
              <span className="text-[11px] text-fg-muted max-w-[240px] sm:text-right">
                {t("about.updateRepoBound")}
              </span>
            )}
          </div>
        </div>

        {/* Core Pillars */}
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
          {[
            {
              icon: GitBranch,
              title: t("about.pillarDiffTitle"),
              desc: t("about.pillarDiffDesc"),
            },
            {
              icon: Clock,
              title: t("about.pillarTemporalTitle"),
              desc: t("about.pillarTemporalDesc"),
            },
            {
              icon: Layers,
              title: t("about.pillarMultiTitle"),
              desc: t("about.pillarMultiDesc"),
            },
            {
              icon: ShieldCheck,
              title: t("about.pillarRbacTitle"),
              desc: t("about.pillarRbacDesc"),
            },
          ].map((item) => {
            const Icon = item.icon;
            return (
              <div
                key={item.title}
                className="rounded-xl border border-hairline bg-card p-3.5 space-y-1.5"
              >
                <div className="flex items-center gap-2 text-xs font-semibold text-fg">
                  <Icon className="h-3.5 w-3.5 text-fg-muted shrink-0" />
                  <span>{item.title}</span>
                </div>
                <p className="text-[11.5px] leading-relaxed text-fg-muted">{item.desc}</p>
              </div>
            );
          })}
        </div>
      </section>

      {/* Section 2: What's New / Collapsible Changelog */}
      <section className="pt-6 space-y-4">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-fg flex items-center gap-1.5">
              <Sparkles className="h-4 w-4 text-fg-muted" />
              {t("about.whatsNewTitle")}
            </h3>
            <p className="mt-0.5 text-xs text-fg-muted">{t("about.whatsNewSub")}</p>
          </div>
          <a
            href={`${GITHUB_REPO_URL}/blob/main/CHANGELOG.md`}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 rounded-md border border-hairline bg-card px-2 py-0.5 font-mono text-[10px] text-fg-muted hover:text-fg transition-colors"
          >
            <span>CHANGELOG.md</span>
            <ExternalLink className="h-2.5 w-2.5" />
          </a>
        </div>

        <div className="space-y-2.5">
          {notes.map((rel) => {
            const isOpen = Boolean(expandedVersions[rel.version]);
            const isCurrent = rel.tag === "Current";
            return (
              <div
                key={rel.version}
                className={cn(
                  "rounded-xl border transition-colors overflow-hidden",
                  isCurrent
                    ? "border-hairline-strong bg-sidebar/30"
                    : "border-hairline bg-sidebar/15",
                )}
              >
                <button
                  type="button"
                  onClick={() => toggleVersion(rel.version)}
                  className="flex w-full items-center justify-between gap-2 px-4 py-3 text-left hover:bg-muted/40 transition-colors cursor-pointer"
                >
                  <div className="flex items-center gap-2">
                    <ChevronDown
                      className={cn(
                        "h-3.5 w-3.5 text-fg-muted transition-transform duration-200",
                        !isOpen && "-rotate-90",
                      )}
                    />
                    <span className="font-mono text-sm font-semibold text-fg">{rel.version}</span>
                    <Badge
                      className={
                        isCurrent
                          ? "border-delta-reused/30 bg-delta-reused/10 font-mono text-[10px] text-delta-reused"
                          : "font-mono text-[10px]"
                      }
                    >
                      {rel.tag}
                    </Badge>
                    {!isOpen && (
                      <span className="text-[11px] text-fg-muted">
                        ({rel.items.length})
                      </span>
                    )}
                  </div>
                  <span className="font-mono text-[11px] text-fg-muted">{rel.date}</span>
                </button>

                <Collapsible open={isOpen}>
                  <div className="border-t border-hairline/70 px-4 py-3">
                    <ul className="space-y-1.5">
                      {rel.items.map((line, i) => (
                        <li
                          key={i}
                          className="flex items-start gap-2 text-xs leading-relaxed text-fg-secondary"
                        >
                          <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-delta-reused/80" />
                          <span>{line}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                </Collapsible>
              </div>
            );
          })}
        </div>
      </section>

      {/* Section 3: Runtime & Build Info */}
      <section className="pt-6">
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11.5px] text-fg-muted">
          <span className="inline-flex items-center gap-1.5">
            <Cpu className="h-3.5 w-3.5" />
            DeltaRAG Studio · v{APP_VERSION}
          </span>
          <a
            href={GITHUB_REPO_URL}
            target="_blank"
            rel="noreferrer"
            className="font-mono text-[11px] hover:text-fg transition-colors"
          >
            {GITHUB_REPO_URL}
          </a>
        </div>
      </section>
    </div>
  );
}
