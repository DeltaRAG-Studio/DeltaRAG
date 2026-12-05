import { useQuery } from "@tanstack/react-query";
import {
  Brain,
  Database,
  Download,
  Images,
  Loader2,
  RefreshCw,
  Search,
  Sparkles,
  Unplug,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/api/client";
import type { ModelCatalogEntry } from "@/api/types";
import type { ModelProfileDraft, RoleKey } from "@/components/settings/types";
import { Badge, Button, Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, Input } from "@/components/ui/primitives";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { useI18n, type MessageKey } from "@/i18n";

interface ModelCatalogPanelProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  initialRole: RoleKey;
  adminToken?: string;
  onAdd: (draft: ModelProfileDraft) => void;
}

const ROLE_LABEL: Record<RoleKey, MessageKey> = {
  embedding: "settings.poolRoleEmbedding",
  reranker: "settings.poolRoleReranker",
  llm: "settings.poolRoleLlm",
};

function toProfile(entry: ModelCatalogEntry, fallbackRole: RoleKey): ModelProfileDraft {
  const role: RoleKey =
    entry.role_hint === "embedding" || entry.role_hint === "reranker" || entry.role_hint === "llm"
      ? entry.role_hint
      : fallbackRole;
  const provider =
    entry.provider === "dashscope" || entry.provider === "deepseek" || entry.provider === "ollama"
      ? entry.provider
      : "openai_compat";
  return {
    id: `mp_${Math.random().toString(36).slice(2, 10)}`,
    label: entry.name,
    role,
    provider,
    model: entry.model_id || entry.name,
    base_url: entry.base_url || "",
    api_key: "",
    clear_api_key: false,
    dimensions: entry.dimensions ?? 1024,
    supports_vision: entry.supports_vision,
    supports_thinking: entry.supports_thinking,
    context_window: entry.context_window,
    batch_size: 8,
    top_n_candidates: 12,
    timeout_seconds: 60,
    source: entry.source,
  };
}

export function ModelCatalogPanel({
  open,
  onOpenChange,
  initialRole,
  adminToken,
  onAdd,
}: ModelCatalogPanelProps) {
  const { t } = useI18n();
  const [query, setQuery] = useState("");
  const [debounced, setDebounced] = useState("");
  const [role, setRole] = useState<RoleKey | "all">(initialRole);
  const [provider, setProvider] = useState("all");
  const [nonce, setNonce] = useState(0);
  const refreshRef = useRef(false);

  useEffect(() => {
    if (open) setRole(initialRole);
  }, [open, initialRole]);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(query.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [query]);

  const { data, isFetching, error, refetch } = useQuery({
    queryKey: ["model-catalog", debounced, role, provider, nonce],
    queryFn: () => {
      const shouldRefresh = refreshRef.current;
      refreshRef.current = false;
      return api.fetchModelCatalog(
        {
          q: debounced,
          role: role === "all" ? undefined : role,
          provider: provider === "all" ? undefined : provider,
          limit: 120,
          refresh: shouldRefresh || undefined,
        },
        adminToken,
      );
    },
    enabled: open,
    staleTime: 60_000,
  });

  const providers = useMemo(() => {
    const seen = new Map<string, string>();
    for (const entry of data?.models ?? []) {
      if (!seen.has(entry.provider)) seen.set(entry.provider, entry.provider_label || entry.provider);
    }
    return Array.from(seen.entries()).sort((a, b) => a[1].localeCompare(b[1]));
  }, [data]);

  const sourceLabel =
    data?.source === "live"
      ? t("settings.catalogSourceLive", { sources: data.remote_sources.join(" + ") || "builtin" })
      : data?.source === "cache"
        ? t("settings.catalogSourceCache")
        : t("settings.catalogSourceBuiltin");

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[88vh] overflow-hidden sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Sparkles className="h-4 w-4" />
            {t("settings.catalogTitle")}
          </DialogTitle>
          <DialogDescription>{t("settings.catalogSub")}</DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-[180px] flex-1">
              <Search className="absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-muted" />
              <Input
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={t("settings.catalogSearch")}
                className="pl-8 text-xs"
              />
            </div>
            <OptionSelect
              className="w-36 shrink-0"
              size="sm"
              value={role}
              onValueChange={(next) => setRole(next as RoleKey | "all")}
              options={[
                { value: "all", label: t("settings.catalogAllRoles") },
                { value: "embedding", label: t(ROLE_LABEL.embedding) },
                { value: "reranker", label: t(ROLE_LABEL.reranker) },
                { value: "llm", label: t(ROLE_LABEL.llm) },
              ]}
            />
            <OptionSelect
              className="w-40 shrink-0"
              size="sm"
              value={provider}
              onValueChange={setProvider}
              options={[
                { value: "all", label: t("settings.catalogAllProviders") },
                ...providers.map(([value, label]) => ({ value, label })),
              ]}
            />
            <Button
              variant="secondary"
              size="sm"
              disabled={isFetching}
              onClick={() => {
                refreshRef.current = true;
                setNonce((n) => n + 1);
                void refetch();
              }}
            >
              {isFetching ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RefreshCw className="h-3.5 w-3.5" />
              )}
              {t("settings.catalogRefresh")}
            </Button>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-[11px] text-fg-muted">
            <Badge className="font-mono text-[10px]">{data?.models.length ?? 0}</Badge>
            <span>{sourceLabel}</span>
            {data?.fetched_at && (
              <span className="font-mono">
                {new Date(data.fetched_at).toLocaleString()}
              </span>
            )}
            {data?.detail && <span className="text-delta-danger">{data.detail}</span>}
            {error && <span className="text-delta-danger">{String(error)}</span>}
          </div>

          <div className="max-h-[57vh] space-y-1.5 overflow-y-auto pr-0.5">
            {isFetching && !data ? (
              <div className="flex items-center justify-center gap-2 py-10 text-xs text-fg-muted">
                <Loader2 className="h-4 w-4 animate-spin" />
                {t("settings.catalogLoading")}
              </div>
            ) : (data?.models.length ?? 0) === 0 ? (
              <div className="flex flex-col items-center gap-2 py-10 text-xs text-fg-muted">
                <Unplug className="h-5 w-5" />
                {t("settings.catalogEmpty")}
              </div>
            ) : (
              data?.models.map((entry) => (
                <div
                  key={entry.id}
                  className="flex flex-wrap items-start justify-between gap-2 rounded-lg border border-hairline bg-sidebar/20 px-3 py-2"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="truncate text-[12.5px] font-medium text-fg">{entry.name}</span>
                      <Badge className="text-[9.5px]">{entry.provider_label || entry.provider}</Badge>
                      <Badge className="border-hairline-strong text-[9.5px] uppercase">{entry.role_hint}</Badge>
                      {entry.source !== "builtin" && (
                        <Badge className="text-[9.5px] text-fg-muted">{entry.source}</Badge>
                      )}
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[10.5px] text-fg-muted">
                      <span className="truncate font-mono">{entry.id}</span>
                      {entry.dimensions ? (
                        <span className="inline-flex items-center gap-0.5">
                          <Database className="h-2.5 w-2.5" />
                          {entry.dimensions}d
                        </span>
                      ) : null}
                      {entry.context_window ? <span>{Math.round(entry.context_window / 1000)}K ctx</span> : null}
                      {entry.supports_vision && (
                        <span className="inline-flex items-center gap-0.5">
                          <Images className="h-2.5 w-2.5" />
                          {t("settings.poolVision")}
                        </span>
                      )}
                      {entry.supports_thinking && (
                        <span className="inline-flex items-center gap-0.5">
                          <Brain className="h-2.5 w-2.5" />
                          {t("settings.poolThinking")}
                        </span>
                      )}
                      {entry.release_date && <span>{entry.release_date}</span>}
                    </div>
                  </div>
                  <Button
                    variant="secondary"
                    size="sm"
                    className="shrink-0"
                    onClick={() => onAdd(toProfile(entry, initialRole))}
                  >
                    <Download className="h-3.5 w-3.5" />
                    {t("settings.catalogAdd")}
                  </Button>
                </div>
              ))
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
