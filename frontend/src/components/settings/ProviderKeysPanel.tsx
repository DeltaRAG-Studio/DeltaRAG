import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, Loader2, Pencil, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { ProviderKeyInput, ProviderKeyView } from "@/api/types";
import { ProviderBrandIcon } from "@/components/mcp/HarnessLogos";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Switch } from "@/components/ui/Switch";
import {
  Badge,
  Button,
  ConfirmDialog,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Input,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";

const PROVIDER_META: Record<
  ProviderKeyInput["provider"],
  { label: string; descZh: string; descEn: string }
> = {
  openai_compat: {
    label: "OpenAI-Compatible",
    descZh: "OpenAI 及标准兼容 API 端点",
    descEn: "OpenAI and OpenAI-compatible endpoints",
  },
  dashscope: {
    label: "DashScope",
    descZh: "阿里云百炼模型服务平台",
    descEn: "Alibaba Cloud Model Studio (DashScope)",
  },
  jina: {
    label: "Jina AI",
    descZh: "Jina 多模态嵌入（v4）与精排（m0 / v3.5）接口",
    descEn: "Jina Search Foundation API (embeddings-v4 & reranker-m0/v3.5)",
  },
  deepseek: {
    label: "DeepSeek",
    descZh: "DeepSeek 官方推理与对话接口",
    descEn: "Official DeepSeek API endpoint",
  },
  vllm: {
    label: "vLLM",
    descZh: "本地或私有部署的 vLLM 服务",
    descEn: "Self-hosted vLLM inference server",
  },
};

const empty = {
  provider: "openai_compat",
  base_url: "",
  label: "",
  models: [],
  enabled: true,
  key: "",
} satisfies ProviderKeyInput;

export function ProviderKeysPanel({ adminToken }: { adminToken?: string }) {
  const { locale } = useI18n();
  const zh = locale === "zh";
  const queryClient = useQueryClient();
  const queryKey = ["provider-keys", adminToken ?? ""];
  const { data: keys = [], error, isPending, refetch } = useQuery({
    queryKey,
    queryFn: () => api.listProviderKeys(adminToken),
    refetchInterval: 15_000,
  });
  const [editing, setEditing] = useState<ProviderKeyView | "new" | null>(null);
  const [draft, setDraft] = useState<ProviderKeyInput>(empty);
  const [models, setModels] = useState("");
  const [deleting, setDeleting] = useState<ProviderKeyView | null>(null);

  function updateCache(items: ProviderKeyView[]) {
    queryClient.setQueryData(queryKey, items);
    void queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
  }

  const save = useMutation({
    mutationFn: () => api.saveProviderKey(
      editing && editing !== "new" ? editing.id : undefined,
      { ...draft, models: models.split(/[,，\n]+/).map((model) => model.trim()).filter(Boolean) },
      adminToken,
    ),
    onSuccess: (items) => {
      updateCache(items);
      setEditing(null);
      setDraft(empty);
      toast.success(zh ? "已保存 Key" : "Key saved");
    },
    onError: (failure) => toast.error(failure.message),
  });

  const remove = useMutation({
    mutationFn: (id: string) => api.deleteProviderKey(id, adminToken),
    onSuccess: updateCache,
    onError: (failure) => toast.error(failure.message),
  });

  function edit(item: ProviderKeyView | "new") {
    setDraft(item === "new" ? empty : {
      provider: item.provider,
      base_url: item.base_url,
      label: item.label,
      models: item.models,
      enabled: item.enabled,
      key: "",
    });
    setModels(item === "new" ? "" : item.models.join(", "));
    setEditing(item);
  }

  const groups = new Map<string, { provider: ProviderKeyInput["provider"]; url: string; items: ProviderKeyView[] }>();
  for (const item of keys) {
    const key = `${item.provider}|${item.base_url}`;
    const existing = groups.get(key);
    if (existing) existing.items.push(item);
    else groups.set(key, { provider: item.provider, url: item.base_url, items: [item] });
  }

  return (
    <section className="space-y-4 border-t border-hairline pt-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-fg">
            <KeyRound className="h-4 w-4 text-fg-muted" />
            {zh ? "供应商多 Key 管理" : "Provider API keys"}
          </h2>
          <p className="mt-0.5 text-xs text-fg-muted">
            {zh
              ? "同一供应商和接口地址下，可按模型分配多把 Key，自动轮询并跳过暂时熔断的 Key。"
              : "Assign multiple keys per provider and endpoint. Requests rotate across healthy keys and skip cooled-down ones."}
          </p>
        </div>
        <Button size="sm" variant="secondary" onClick={() => edit("new")}>
          <Plus className="h-3.5 w-3.5" />
          {zh ? "添加 Key" : "Add key"}
        </Button>
      </div>

      {isPending && (
        <div className="flex items-center gap-2 py-3 text-xs text-fg-muted">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          <span>{zh ? "正在加载…" : "Loading…"}</span>
        </div>
      )}

      {error && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-delta-danger/30 bg-delta-danger/8 px-3 py-2 text-xs text-delta-danger">
          <span>{error.message}</span>
          <Button size="sm" variant="ghost" onClick={() => void refetch()}>
            {zh ? "重试" : "Retry"}
          </Button>
        </div>
      )}

      {!isPending && !error && keys.length === 0 && (
        <div className="rounded-xl border border-dashed border-hairline bg-sidebar/20 px-4 py-5 text-center text-xs text-fg-muted">
          {zh ? "暂未配置额外的多 Key 轮询池，当前将使用主模型配置中的 API Key。" : "No pooled provider keys yet. Requests use the primary API key from model settings."}
        </div>
      )}

      <div className="space-y-3">
        {[...groups.values()].map(({ provider, url, items }) => (
          <div key={`${provider}|${url}`} className="space-y-1.5">
            <div className="flex items-center gap-1.5 px-1 text-[11px] text-fg-muted">
              <ProviderBrandIcon provider={provider} size={13} />
              <span className="font-medium text-fg-secondary">{PROVIDER_META[provider].label}</span>
              <span>·</span>
              <span className="truncate font-mono">{url}</span>
            </div>
            <div className="space-y-1.5">
              {items.map((item) => (
                <div
                  key={item.id}
                  className="flex flex-wrap items-center justify-between gap-2.5 rounded-xl border border-hairline bg-card px-3.5 py-2.5 transition-colors hover:border-hairline-strong"
                >
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-xs font-medium text-fg">{item.label}</span>
                      <Badge className="font-mono text-[10px] text-fg-muted">{item.masked_key}</Badge>
                      {!item.enabled ? (
                        <Badge className="text-[10px] text-fg-muted">{zh ? "已停用" : "Disabled"}</Badge>
                      ) : item.cooldown_seconds > 0 ? (
                        <Badge className="border-delta-inserted/30 bg-delta-inserted/10 font-mono text-[10px] text-delta-inserted tabular-nums">
                          {zh ? `熔断 ${item.cooldown_seconds}s` : `Cooling ${item.cooldown_seconds}s`}
                        </Badge>
                      ) : (
                        <Badge className="border-delta-reused/30 bg-delta-reused/10 text-[10px] text-delta-reused">
                          {zh ? "可用" : "Active"}
                        </Badge>
                      )}
                    </div>
                    <p className="truncate font-mono text-[10.5px] text-fg-muted">
                      {item.models.length > 0 ? item.models.join(", ") : (zh ? "适用全部模型" : "All models")}
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <Button
                      size="icon"
                      variant="ghost"
                      className="h-7 w-7"
                      aria-label={zh ? "编辑 Key" : "Edit key"}
                      onClick={() => edit(item)}
                    >
                      <Pencil className="h-3.5 w-3.5" />
                    </Button>
                    <Button
                      size="icon"
                      variant="ghost"
                      className="h-7 w-7 hover:text-delta-danger"
                      aria-label={zh ? "删除 Key" : "Delete key"}
                      onClick={() => setDeleting(item)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>

      <Dialog
        open={editing !== null}
        onOpenChange={(open) => {
          if (!open && !save.isPending) {
            setEditing(null);
            setDraft(empty);
          }
        }}
      >
        <DialogContent className="max-w-md rounded-2xl">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <KeyRound className="h-4 w-4 text-fg-muted" />
              {editing === "new" ? (zh ? "添加供应商 Key" : "Add provider key") : (zh ? "编辑供应商 Key" : "Edit provider key")}
            </DialogTitle>
            <DialogDescription>
              {zh ? "配置同一接口地址下的轮询 API Key，可限定适用模型。" : "Configure a pooled API key for a provider endpoint."}
            </DialogDescription>
          </DialogHeader>
          <form
            className="space-y-3"
            onSubmit={(event) => {
              event.preventDefault();
              save.mutate();
            }}
          >
            <div className="space-y-1.5">
              <label className="block text-[11px] font-medium text-fg-secondary">
                {zh ? "供应商" : "Provider"}
              </label>
              <OptionSelect
                ariaLabel={zh ? "供应商" : "Provider"}
                value={draft.provider}
                onValueChange={(value) => setDraft({ ...draft, provider: value as ProviderKeyInput["provider"] })}
                options={(Object.entries(PROVIDER_META) as [ProviderKeyInput["provider"], (typeof PROVIDER_META)[ProviderKeyInput["provider"]]][]).map(
                  ([id, meta]) => ({
                    value: id,
                    label: meta.label,
                    description: zh ? meta.descZh : meta.descEn,
                    icon: <ProviderBrandIcon provider={id} size={14} />,
                  }),
                )}
              />
            </div>

            <label className="block space-y-1.5">
              <span className="text-[11px] font-medium text-fg-secondary">
                {zh ? "接口地址（与模型配置一致）" : "Base URL (match model settings)"}
              </span>
              <Input
                required
                type="url"
                placeholder="https://api.openai.com/v1"
                value={draft.base_url}
                onChange={(event) => setDraft({ ...draft, base_url: event.target.value })}
              />
            </label>

            <label className="block space-y-1.5">
              <span className="text-[11px] font-medium text-fg-secondary">
                {zh ? "名称" : "Label"}
              </span>
              <Input
                required
                placeholder={zh ? "例如：主账号 Key #2" : "e.g. Primary Key #2"}
                value={draft.label}
                onChange={(event) => setDraft({ ...draft, label: event.target.value })}
              />
            </label>

            <label className="block space-y-1.5">
              <span className="text-[11px] font-medium text-fg-secondary">API Key</span>
              <Input
                required={editing === "new"}
                type="password"
                autoComplete="new-password"
                value={draft.key}
                onChange={(event) => setDraft({ ...draft, key: event.target.value })}
                placeholder={editing === "new" ? "sk-..." : (zh ? "留空保留当前 Key" : "Leave blank to keep current key")}
              />
            </label>

            <label className="block space-y-1.5">
              <span className="text-[11px] font-medium text-fg-secondary">
                {zh ? "模型 ID（逗号分隔，留空适用全部）" : "Model IDs (comma separated, blank for all)"}
              </span>
              <Input
                placeholder="gpt-4o, qwen-plus"
                value={models}
                onChange={(event) => setModels(event.target.value)}
              />
            </label>

            <label className="flex cursor-pointer select-none items-center gap-2 pt-0.5 text-xs text-fg-secondary">
              <Switch
                checked={draft.enabled}
                onChange={(event) => setDraft({ ...draft, enabled: event.target.checked })}
              />
              <span>{zh ? "启用此 Key" : "Enable this key"}</span>
            </label>

            <div className="flex justify-end gap-2 pt-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={save.isPending}
                onClick={() => {
                  setEditing(null);
                  setDraft(empty);
                }}
              >
                {zh ? "取消" : "Cancel"}
              </Button>
              <Button type="submit" variant="primary" size="sm" disabled={save.isPending}>
                {save.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {zh ? "保存" : "Save"}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => { if (!open) setDeleting(null); }}
        title={zh ? "删除 API Key" : "Delete API key"}
        description={deleting?.label ?? ""}
        cancelLabel={zh ? "取消" : "Cancel"}
        confirmLabel={zh ? "删除" : "Delete"}
        onConfirm={() => {
          if (deleting) remove.mutate(deleting.id);
          setDeleting(null);
        }}
      />
    </section>
  );
}
