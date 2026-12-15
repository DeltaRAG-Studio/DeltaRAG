import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Building2,
  Cpu,
  Globe,
  Layers,
  Loader2,
  Pencil,
  Plug,
  Plus,
  Shield,
  SlidersHorizontal,
  Trash2,
  User,
  Zap,
} from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import { ProviderBrandIcon } from "@/components/mcp/HarnessLogos";
import { ScopePreferences } from "@/components/settings/ScopePreferences";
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
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { emptyResource, type Resource, type ResourceScope } from "./scopedResources";
import { DASHSCOPE_CN_COMPAT_URL, DASHSCOPE_INTL_COMPAT_URL } from "./dashscope";

const PROVIDER_META: Record<string, { label: string; descZh: string; descEn: string; localOnly?: boolean }> = {
  openai_compat: { label: "OpenAI-Compatible", descZh: "OpenAI 及标准兼容接口", descEn: "OpenAI and compatible APIs" },
  deepseek: { label: "DeepSeek", descZh: "DeepSeek 官方对话/推理 API", descEn: "Official DeepSeek API" },
  ollama: { label: "Ollama", descZh: "本地 Ollama 模型服务（仅平台作用域）", descEn: "Local Ollama server (Platform scope only)", localOnly: true },
  vllm: { label: "vLLM", descZh: "私有化 vLLM 推理服务（仅平台作用域）", descEn: "Self-hosted vLLM server (Platform scope only)", localOnly: true },
};

const SCOPE_ICON = {
  platform: Globe,
  workspace: Building2,
  personal: User,
} as const;

type PanelSubTab = "resources" | "defaults" | "policy";

export function ScopedResourcesPanel({
  kind,
  borderedTop = false,
}: {
  kind: "models" | "mcp";
  borderedTop?: boolean;
}) {
  const { t, locale } = useI18n();
  const zh = locale === "zh";
  const { currentUser, activeTenant, demoMode, demoInfo } = useAuthStore();
  const [selected, setSelected] = useState<ResourceScope | "">("");
  const [pendingScope, setPendingScope] = useState<ResourceScope | null>(null);
  const [subTab, setSubTab] = useState<PanelSubTab>("resources");
  const [preferencesDirty, setPreferencesDirty] = useState(false);

  const role = currentUser?.effective_role ?? currentUser?.role;
  const personalScope = role === "admin" || role === "member" || (demoMode && kind === "models");
  const choices: { value: ResourceScope; label: string }[] = [
    ...(currentUser?.role === "admin" ? [{ value: "platform" as const, label: t("skills.scopePlatform") }] : []),
    ...(role === "admin" && activeTenant
      ? [{ value: "workspace" as const, label: t("skills.scopeWorkspace", { name: activeTenant.name }) }]
      : []),
    ...(personalScope ? [{ value: "personal" as const, label: t("skills.scopePersonal") }] : []),
  ];
  const scope = (choices.find((item) => item.value === selected)?.value ?? choices[0]?.value) as ResourceScope | undefined;
  if (!currentUser || !activeTenant || !scope) return null;

  const workspace = encodeURIComponent(activeTenant.tenant_id);
  const path = scope === "platform"
    ? "/api/v1/platform/settings"
    : scope === "workspace"
      ? `/api/v1/workspaces/${workspace}/settings`
      : "/api/v1/me/settings";
  const defaultsPath = scope === "personal" ? `/api/v1/me/workspaces/${workspace}/settings` : path;

  const availableSubTabs: { id: PanelSubTab; label: string; icon: typeof Cpu }[] =
    kind === "models"
      ? [
          { id: "resources", label: zh ? "自定义模型" : "Custom models", icon: Cpu },
          { id: "defaults", label: t("scopes.defaults"), icon: SlidersHorizontal },
          ...(scope !== "personal" ? [{ id: "policy" as const, label: t("scopes.policy"), icon: Shield }] : []),
        ]
      : [{ id: "resources", label: t("scopes.mcp"), icon: Plug }];

  const effectiveSubTab: PanelSubTab = availableSubTabs.some((tab) => tab.id === subTab)
    ? subTab
    : "resources";

  const activeScopeIndex = Math.max(0, choices.findIndex((c) => c.value === scope));

  const selectScope = (next: ResourceScope) => {
    if (next === scope) return;
    if (preferencesDirty) {
      setPendingScope(next);
    } else {
      setSelected(next);
      if (next === "personal" && subTab === "policy") setSubTab("resources");
    }
  };

  return (
    <section className={cn("space-y-4", borderedTop && "border-t border-hairline pt-6")}>
      {/* Unified DeltaRAG Scope Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="flex items-center gap-2 text-sm font-semibold text-fg">
            <Layers className="h-4 w-4 text-fg-muted" />
            {t(kind === "models" ? "scopes.models" : "scopes.mcp")}
          </h2>
          <p className="mt-0.5 text-xs text-fg-muted">
            {choices.length === 1 && scope === "personal"
              ? (zh
                ? "这里只保存你自己的对话模型。"
                : "These settings apply only to your own chat model.")
              : (zh
                ? "按「平台 → 工作区 → 个人」层级配置覆盖与策略，下级作用域优先生效。"
                : "Configure overrides by scope (Platform → Workspace → Personal). Narrower scopes take precedence.")}
          </p>
          {demoMode && kind === "models" && (
            <p className="mt-1 text-xs text-fg-muted">
              {t("demo.chatModelReset", { hours: demoInfo?.reset_interval_hours ?? 6 })}
            </p>
          )}
        </div>

        {/* Smooth Sliding Scope Switcher */}
        {choices.length > 1 && (
          <div
            role="tablist"
            aria-label={t("skills.scopeLabel")}
            className="relative inline-grid rounded-lg border border-hairline bg-sidebar p-0.5"
            style={{ gridTemplateColumns: `repeat(${choices.length}, minmax(0, 1fr))` }}
          >
            <span
              aria-hidden="true"
              className="pointer-events-none absolute bottom-0.5 left-0.5 top-0.5 rounded-[6px] bg-card shadow-2xs transition-transform duration-200 ease-[cubic-bezier(0.22,1,0.36,1)]"
              style={{
                width: `calc((100% - 4px) / ${choices.length})`,
                transform: `translateX(${activeScopeIndex * 100}%)`,
              }}
            />
            {choices.map((choice) => {
              const active = choice.value === scope;
              const Icon = SCOPE_ICON[choice.value];
              return (
                <button
                  key={choice.value}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => selectScope(choice.value)}
                  className={cn(
                    "relative z-10 inline-flex cursor-pointer items-center justify-center gap-1.5 whitespace-nowrap rounded-[6px] px-2.5 py-1 text-xs font-medium transition-colors",
                    active ? "text-fg" : "text-fg-muted hover:text-fg",
                  )}
                >
                  <Icon className="h-3.5 w-3.5 shrink-0" />
                  <span className="max-w-[120px] truncate">{choice.label}</span>
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* Sub-tabs bar for Models scope (Resources / Defaults / Policy) */}
      {availableSubTabs.length > 1 && (
        <div className="flex items-center gap-1 border-b border-hairline">
          {availableSubTabs.map((tab) => {
            const active = tab.id === effectiveSubTab;
            const Icon = tab.icon;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setSubTab(tab.id)}
                className={cn(
                  "relative -mb-px inline-flex cursor-pointer items-center gap-1.5 border-b-2 px-3 py-2 text-xs font-medium transition-colors",
                  active
                    ? "border-fg text-fg"
                    : "border-transparent text-fg-muted hover:text-fg",
                )}
              >
                <Icon className="h-3.5 w-3.5" />
                <span>{tab.label}</span>
              </button>
            );
          })}
        </div>
      )}

      {/* Content */}
      {effectiveSubTab === "resources" ? (
        <ResourceList
          key={JSON.stringify(["resources", path, workspace, currentUser.user_id])}
          path={path + "/" + kind}
          kind={kind}
          scope={scope}
          actor={currentUser.user_id}
          workspace={activeTenant.tenant_id}
        />
      ) : (
        <ScopePreferences
          key={JSON.stringify(["preferences", effectiveSubTab, defaultsPath, workspace, currentUser.user_id])}
          mode={effectiveSubTab}
          scope={scope}
          path={defaultsPath}
          workspace={activeTenant.tenant_id}
          actor={currentUser.user_id}
          onDirtyChange={setPreferencesDirty}
        />
      )}

      <ConfirmDialog
        open={pendingScope !== null}
        onOpenChange={(open) => !open && setPendingScope(null)}
        title={t("settings.unsavedHint")}
        description={t("scopes.discard")}
        confirmLabel={t("editor.discardDraft")}
        cancelLabel={t("shell.cancel")}
        onConfirm={() => {
          if (pendingScope) {
            setSelected(pendingScope);
            if (pendingScope === "personal" && subTab === "policy") setSubTab("resources");
          }
          setPendingScope(null);
          setPreferencesDirty(false);
        }}
      />
    </section>
  );
}

function ResourceList({ path, kind, scope, actor, workspace }: {
  path: string;
  kind: "models" | "mcp";
  scope: ResourceScope;
  actor: string;
  workspace: string;
}) {
  const { t, locale } = useI18n();
  const zh = locale === "zh";
  const qc = useQueryClient();
  const queryKey = ["scoped-resources", path, actor, workspace];
  const resources = useQuery({ queryKey, queryFn: () => api.listScopedResources(path) });
  const [editing, setEditing] = useState<Resource | null>(null);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [form, setForm] = useState<typeof emptyResource>(emptyResource);
  const [deleting, setDeleting] = useState<Resource | null>(null);

  const refresh = () => {
    void qc.invalidateQueries({ queryKey });
    void qc.invalidateQueries({ queryKey: ["effective-resources"] });
    void qc.invalidateQueries({ queryKey: ["chat-meta"] });
    void qc.invalidateQueries({ queryKey: ["external-mcp"] });
  };
  const fail = (error: Error) => {
    refresh();
    toast.error(error.message);
  };
  const save = useMutation({
    mutationFn: ({ value, resource }: { value: Partial<typeof emptyResource> & { enabled?: boolean }; resource?: Resource }) =>
      api.saveScopedResource(path, value, resource),
    onSuccess: (saved, { value }) => {
      setDialogOpen(false);
      setEditing(null);
      setForm(emptyResource);
      refresh();
      if (kind === "mcp" && (value.url !== undefined || value.enabled === true) && saved.enabled) {
        probe.mutate(saved.id);
      }
    },
    onError: fail,
  });
  const remove = useMutation({
    mutationFn: (resource: Resource) => api.deleteScopedResource(path, resource),
    onSuccess: () => {
      setDeleting(null);
      refresh();
    },
    onError: fail,
  });
  const probe = useMutation({
    mutationFn: (id: string) => api.testScopedResource(path, id),
    onSuccess: (response) => {
      refresh();
      (response.ok ? toast.success : toast.error)(response.detail);
    },
    onError: fail,
  });

  const openCreate = () => {
    setEditing(null);
    setForm(emptyResource);
    setDialogOpen(true);
  };

  const openEdit = (item: Resource) => {
    setEditing(item);
    setForm({
      ...emptyResource,
      name: item.name,
      url: item.url ?? "",
      provider: item.provider ?? emptyResource.provider,
      model: item.model ?? "",
    });
    setDialogOpen(true);
  };

  const items = resources.data ?? [];
  const ScopeIcon = SCOPE_ICON[scope];

  return (
    <div className="space-y-3">
      {resources.error && (
        <p role="alert" className="rounded-lg border border-delta-danger/30 bg-delta-danger/8 px-3 py-2 text-xs text-delta-danger">
          {resources.error.message}
        </p>
      )}
      {resources.isPending && (
        <div className="flex items-center gap-2 py-4 text-xs text-fg-muted">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          <span>{t("settings.loading")}</span>
        </div>
      )}

      {resources.isSuccess && (
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 text-xs text-fg-muted">
            <ScopeIcon className="h-3.5 w-3.5" />
            {items.length > 0
              ? (zh ? `已配置 ${items.length} 项` : `${items.length} configured`)
              : (zh ? "当前作用域暂未添加自定义项" : "No custom entries in this scope yet")}
          </span>
          <Button size="sm" variant="secondary" onClick={openCreate}>
            <Plus className="h-3.5 w-3.5" />
            {t("scopes.add")}
          </Button>
        </div>
      )}

      {resources.isSuccess && items.length === 0 && (
        <div className="flex flex-col items-center justify-center gap-2.5 rounded-xl border border-dashed border-hairline bg-sidebar/20 px-4 py-7 text-center">
          <p className="text-xs text-fg-muted">
            {kind === "models"
              ? (zh ? "添加此作用域专属的模型接口，供对话或辅助任务选用。" : "Add scope-specific model endpoints for chat and helper tasks.")
              : (zh ? "添加此作用域专属的远程 MCP 服务。" : "Add scope-specific remote MCP servers.")}
          </p>
          <Button size="sm" variant="secondary" onClick={openCreate}>
            <Plus className="h-3.5 w-3.5" />
            {t("scopes.add")}
          </Button>
        </div>
      )}

      {items.length > 0 && (
        <div className="space-y-2">
          {items.map((item) => {
            const statusText = item.status || (item.provider ? PROVIDER_META[item.provider]?.label ?? item.provider : item.transport);
            const isHealthy = item.status === "ok" || item.status === "connected" || item.status === "ready";
            const isError = item.status === "error" || item.status === "failed";
            return (
              <div
                key={item.id}
                className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-hairline bg-card px-3.5 py-2.5 transition-colors hover:border-hairline-strong"
              >
                <div className="flex min-w-0 flex-1 items-center gap-2.5">
                  <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-hairline bg-sidebar/70 text-fg-secondary">
                    {kind === "models" && item.provider ? (
                      <ProviderBrandIcon provider={item.provider} size={15} />
                    ) : (
                      <Plug className="h-3.5 w-3.5" />
                    )}
                  </span>
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate text-xs font-medium text-fg">{item.name}</span>
                      {statusText && (
                        <Badge
                          className={cn(
                            "text-[10px]",
                            isHealthy && "border-delta-reused/30 bg-delta-reused/10 text-delta-reused",
                            isError && "border-delta-danger/30 bg-delta-danger/10 text-delta-danger",
                          )}
                        >
                          {statusText}
                        </Badge>
                      )}
                    </div>
                    <p title={item.id} className="truncate font-mono text-[10.5px] text-fg-muted">
                      {item.model || item.url} · {item.id}
                    </p>
                  </div>
                </div>
                <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                  <Switch
                    size="sm"
                    aria-label={item.name}
                    checked={item.enabled}
                    disabled={save.isPending}
                    onChange={(event) => save.mutate({ value: { enabled: event.target.checked }, resource: item })}
                  />
                  <Button
                    size="sm"
                    variant="secondary"
                    className="h-7 px-2 text-[11px]"
                    disabled={probe.isPending}
                    onClick={() => probe.mutate(item.id)}
                  >
                    {probe.isPending && probe.variables === item.id ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Zap className="h-3 w-3" />
                    )}
                    {t("settings.test")}
                  </Button>
                  {item.transport !== "stdio" && (
                    <Button
                      size="icon"
                      variant="ghost"
                      className="h-7 w-7"
                      aria-label={t("scopes.edit")}
                      title={t("scopes.edit")}
                      onClick={() => openEdit(item)}
                    >
                      <Pencil className="h-3.5 w-3.5" />
                    </Button>
                  )}
                  <Button
                    size="icon"
                    variant="ghost"
                    className="h-7 w-7 hover:text-delta-danger"
                    aria-label={t("scopes.delete")}
                    title={t("scopes.delete")}
                    onClick={() => setDeleting(item)}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Official DeltaRAG Dialog for Add / Edit Scoped Resource */}
      <Dialog
        open={dialogOpen}
        onOpenChange={(open) => {
          if (!open && !save.isPending) {
            setDialogOpen(false);
            setEditing(null);
          }
        }}
      >
        <DialogContent className="max-w-md rounded-2xl">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              {kind === "models" ? <Cpu className="h-4 w-4 text-fg-muted" /> : <Plug className="h-4 w-4 text-fg-muted" />}
              {editing ? t("scopes.edit") : t("scopes.add")}
            </DialogTitle>
            <DialogDescription>
              {kind === "models"
                ? (zh ? "配置当前作用域可用的自定义模型接口与凭据。" : "Configure a custom model endpoint for this scope.")
                : (zh ? "配置当前作用域可用的远程 MCP 服务地址与认证凭据。" : "Configure a remote MCP server endpoint for this scope.")}
            </DialogDescription>
          </DialogHeader>
          <form
            className="space-y-3"
            onSubmit={(event) => {
              event.preventDefault();
              const { provider, model, secret, clear_secret, name, url } = form;
              save.mutate({
                value: { name, url, secret: secret || undefined, clear_secret, ...(kind === "models" && { provider, model }) },
                resource: editing ?? undefined,
              });
            }}
          >
            <label className="block space-y-1.5">
              <span className="text-[11px] font-medium text-fg-secondary">{t("scopes.name")}</span>
              <Input
                aria-label={t("scopes.name")}
                placeholder={kind === "models" ? "My GPT-4o" : "Docs MCP"}
                value={form.name}
                required
                onChange={(event) => setForm((prev) => ({ ...prev, name: event.target.value }))}
              />
            </label>

            {kind === "models" && (
              <div className="space-y-1.5">
                <label className="block text-[11px] font-medium text-fg-secondary">
                  {zh ? "供应商" : "Provider"}
                </label>
                <OptionSelect
                  ariaLabel={zh ? "供应商" : "Provider"}
                  value={form.provider}
                  onValueChange={(provider) => setForm((prev) => ({ ...prev, provider }))}
                  options={Object.entries(PROVIDER_META)
                    .filter(([, meta]) => scope === "platform" || !meta.localOnly)
                    .map(([value, meta]) => ({
                      value,
                      label: meta.label,
                      description: zh ? meta.descZh : meta.descEn,
                      icon: <ProviderBrandIcon provider={value} size={14} />,
                    }))}
                />
                {scope !== "platform" && (
                  <p className="text-[11px] text-fg-muted">
                    {zh
                      ? "工作区与个人对话模型仅允许受控 HTTPS 云端主机。Jina AI 嵌入与精排可在平台模型池配置。"
                      : "Workspace and personal chat models use approved HTTPS hosts. Configure Jina AI embeddings and reranking in the platform model pool."}
                  </p>
                )}
              </div>
            )}

            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <label className="text-[11px] font-medium text-fg-secondary">HTTPS URL</label>
                {kind === "models" && form.provider === "openai_compat" && (
                  <div className="inline-flex items-center gap-1 text-[10.5px]">
                    <button
                      type="button"
                      onClick={() => setForm((prev) => ({ ...prev, url: DASHSCOPE_CN_COMPAT_URL }))}
                      className={cn(
                        "cursor-pointer rounded border px-1.5 py-0.5 transition-colors",
                        form.url === DASHSCOPE_CN_COMPAT_URL
                          ? "border-fg/40 bg-elevated text-fg font-medium"
                          : "border-hairline text-fg-muted hover:text-fg",
                      )}
                    >
                      {t("settings.dashscopeRegionCn")}
                    </button>
                    <button
                      type="button"
                      onClick={() => setForm((prev) => ({ ...prev, url: DASHSCOPE_INTL_COMPAT_URL }))}
                      className={cn(
                        "cursor-pointer rounded border px-1.5 py-0.5 transition-colors",
                        form.url === DASHSCOPE_INTL_COMPAT_URL
                          ? "border-fg/40 bg-elevated text-fg font-medium"
                          : "border-hairline text-fg-muted hover:text-fg",
                      )}
                    >
                      {t("settings.dashscopeRegionIntl")}
                    </button>
                  </div>
                )}
              </div>
              <Input
                aria-label="HTTPS URL"
                placeholder="https://"
                type="url"
                value={form.url}
                required
                onChange={(event) => setForm((prev) => ({ ...prev, url: event.target.value }))}
              />
            </div>

            {kind === "models" && (
              <label className="block space-y-1.5">
                <span className="text-[11px] font-medium text-fg-secondary">{t("scopes.modelName")}</span>
                <Input
                  aria-label={t("scopes.modelName")}
                  placeholder="gpt-4o / deepseek-chat"
                  required
                  value={form.model}
                  onChange={(event) => setForm((prev) => ({ ...prev, model: event.target.value }))}
                />
              </label>
            )}

            <label className="block space-y-1.5">
              <span className="text-[11px] font-medium text-fg-secondary">{t("scopes.secret")}</span>
              <Input
                aria-label={t("scopes.secret")}
                placeholder={editing?.has_secret ? (zh ? "留空保持当前密钥" : "Leave blank to keep current secret") : t("scopes.secret")}
                type="password"
                value={form.secret}
                onChange={(event) => setForm((prev) => ({ ...prev, secret: event.target.value, clear_secret: false }))}
              />
            </label>

            {editing?.has_secret && (
              <label className="flex cursor-pointer select-none items-center gap-2 pt-0.5 text-xs text-fg-secondary">
                <Switch
                  checked={form.clear_secret}
                  onChange={(event) => setForm((prev) => ({ ...prev, clear_secret: event.target.checked }))}
                />
                <span>{t("settings.clearKey")}</span>
              </label>
            )}

            <div className="flex justify-end gap-2 pt-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={save.isPending}
                onClick={() => setDialogOpen(false)}
              >
                {t("shell.cancel")}
              </Button>
              <Button type="submit" variant="primary" size="sm" disabled={save.isPending}>
                {save.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {t("settings.save")}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        title={t("scopes.delete")}
        description={deleting?.name ?? ""}
        confirmLabel={t("scopes.delete")}
        cancelLabel={t("shell.cancel")}
        pending={remove.isPending}
        onConfirm={() => { if (deleting) remove.mutate(deleting); }}
      />
    </div>
  );
}
