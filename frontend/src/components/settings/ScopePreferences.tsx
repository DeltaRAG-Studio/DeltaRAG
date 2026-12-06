import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Loader2, Plug, RotateCcw, Save, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import { AiModelIcon } from "@/components/mcp/HarnessLogos";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Switch } from "@/components/ui/Switch";
import { Button, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import type { ResourceKind, ResourceScope, ScopeDefaults, ScopePolicy } from "./scopedResources";

const modelFields = [
  { key: "chat", label: "scopes.chatModel", descZh: "会话默认选用的对话模型", descEn: "Default model selected for conversations" },
  { key: "title", label: "settings.purposeTitle", descZh: "生成对话标题使用的模型", descEn: "Model for generating chat titles" },
  { key: "follow_ups", label: "settings.purposeFollowUps", descZh: "推荐追问使用的模型", descEn: "Model for suggested follow-up prompts" },
  { key: "writing", label: "settings.purposeWriting", descZh: "文档写作助手使用的模型", descEn: "Model for document editor AI assist" },
] as const;

const resourceKinds = [
  { kind: "models", label: "scopes.models", descZh: "允许在此作用域下启用自定义模型", descEn: "Allow custom models in this scope" },
  { kind: "mcp", label: "scopes.mcp", descZh: "允许在此作用域下启用外部 MCP 工具", descEn: "Allow external MCP servers in this scope" },
  { kind: "skills", label: "settings.tabSkills", descZh: "允许在此作用域下启用自定义 Skills", descEn: "Allow custom skills in this scope" },
] as const;

const csv = (value: string) => [...new Set(value.split(/[,\n]/).map((item) => item.trim()).filter(Boolean))];

export function ScopePreferences({
  mode,
  scope,
  path,
  workspace,
  actor,
  onDirtyChange,
}: {
  mode: "defaults" | "policy";
  scope: ResourceScope;
  path: string;
  workspace: string;
  actor: string;
  onDirtyChange: (dirty: boolean) => void;
}) {
  const { t, locale } = useI18n();
  const zh = locale === "zh";
  const qc = useQueryClient();

  const effective = useQuery({
    queryKey: ["effective-resources", scope === "platform" ? "" : workspace, actor],
    queryFn: () => api.getEffectiveResources(scope === "platform" ? undefined : workspace),
    enabled: mode === "defaults",
  });
  const defaultQueryKey = ["scoped-defaults", path, workspace, actor];
  const policyQueryKey = ["scoped-policy", path, workspace, actor];
  const defaults = useQuery({
    queryKey: defaultQueryKey,
    queryFn: () => api.getScopedDefaults(path),
    enabled: mode === "defaults",
  });
  const policy = useQuery({
    queryKey: policyQueryKey,
    queryFn: () => api.getScopePolicy(path),
    enabled: mode === "policy" && scope !== "personal",
  });

  const [pendingDefaults, setPendingDefaults] = useState<ScopeDefaults | null>(null);
  const [pendingPolicy, setPendingPolicy] = useState<ScopePolicy | null>(null);
  const [policyText, setPolicyText] = useState<Partial<Record<"mcp_hosts" | "blocked_ids" | "denied_tool_scopes", string>>>({});
  const dirty = mode === "defaults"
    ? Boolean(pendingDefaults)
    : Boolean(pendingPolicy || Object.keys(policyText).length);

  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange]);

  const current = pendingDefaults ?? defaults.data;
  const rule = pendingPolicy ?? policy.data;

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["effective-resources"] });
    void qc.invalidateQueries({ queryKey: ["chat-meta"] });
    void qc.invalidateQueries({ queryKey: ["api-key-scopes"] });
  };

  const saveDefaults = useMutation({
    mutationFn: (value: ScopeDefaults) => api.saveScopedDefaults(path, value),
    onSuccess: (value) => {
      qc.setQueryData(defaultQueryKey, value);
      setPendingDefaults(null);
      refresh();
      toast.success(t("settings.savedToast"));
    },
    onError: (error: Error) => toast.error(error.message),
  });

  const savePolicy = useMutation({
    mutationFn: (value: ScopePolicy) => api.saveScopePolicy(path, value),
    onSuccess: (value) => {
      qc.setQueryData(policyQueryKey, value);
      setPendingPolicy(null);
      setPolicyText({});
      refresh();
      toast.success(t("settings.savedToast"));
    },
    onError: (error: Error) => toast.error(error.message),
  });

  const visible = (kind: ResourceKind) => (effective.data?.[kind] ?? []).filter((item) =>
    scope === "personal" || item.scope_type === "platform" || (scope === "workspace" && item.scope_type === "workspace"),
  );
  const sourceLabel = {
    platform: t("skills.scopePlatform"),
    workspace: t("scopes.workspace"),
    personal: t("skills.scopePersonal"),
  };

  if (mode === "defaults") {
    if (defaults.isPending || effective.isPending) {
      return (
        <div className="flex items-center gap-2 py-6 text-xs text-fg-muted">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          <span>{t("settings.loading")}</span>
        </div>
      );
    }
    if (defaults.error || effective.error) {
      return (
        <p role="alert" className="rounded-lg border border-delta-danger/30 bg-delta-danger/8 px-3 py-2 text-xs text-delta-danger">
          {(defaults.error ?? effective.error)?.message}
        </p>
      );
    }
    if (!current || !effective.data) return null;

    const enabledModels = visible("models").filter((item) => item.effective_enabled);

    return (
      <div className="space-y-5">
        <div className="grid gap-3.5 sm:grid-cols-2">
          {modelFields.map(({ key, label, descZh, descEn }) => (
            <div key={key} className="space-y-1.5">
              <label className="block text-[11px] font-medium text-fg-secondary">{t(label)}</label>
              <OptionSelect
                ariaLabel={t(label)}
                value={current[key] || "__inherit"}
                onValueChange={(next) =>
                  setPendingDefaults({ ...current, [key]: next === "__inherit" ? "" : next })
                }
                options={[
                  {
                    value: "__inherit",
                    label: t("scopes.inherit"),
                    description: zh ? descZh : descEn,
                    icon: <Sparkles className="h-3.5 w-3.5 text-fg-muted" />,
                  },
                  ...enabledModels.map((item) => ({
                    value: item.id,
                    label: item.name,
                    description: `${sourceLabel[item.scope_type]} · ${item.id}`,
                    icon: <AiModelIcon model={item.name} size={14} />,
                  })),
                ]}
              />
            </div>
          ))}
        </div>

        {(["mcp", "skills"] as const).map((kind) => {
          const enabledItems = visible(kind).filter((item) => item.effective_enabled);
          if (enabledItems.length === 0) return null;
          return (
            <div key={kind} className="space-y-2 border-t border-hairline pt-4">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-fg">
                  {t(kind === "skills" ? "settings.tabSkills" : "scopes.mcp")}
                </span>
                <span className="text-[11px] text-fg-muted">
                  {zh ? `已默认启用 ${current[kind].length} 项` : `${current[kind].length} enabled by default`}
                </span>
              </div>
              <div className="flex flex-wrap gap-2">
                {enabledItems.map((item) => {
                  const active = current[kind].includes(item.id);
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() =>
                        setPendingDefaults({
                          ...current,
                          [kind]: active
                            ? current[kind].filter((id) => id !== item.id)
                            : [...current[kind], item.id],
                        })
                      }
                      className={cn(
                        "inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs transition-colors",
                        active
                          ? "border-accent/50 bg-accent/10 font-medium text-fg"
                          : "border-hairline bg-sidebar/25 text-fg-secondary hover:border-hairline-strong hover:text-fg",
                      )}
                    >
                      {active ? (
                        <Check className="h-3.5 w-3.5 text-accent" />
                      ) : kind === "mcp" ? (
                        <Plug className="h-3 w-3 text-fg-muted" />
                      ) : (
                        <Sparkles className="h-3 w-3 text-fg-muted" />
                      )}
                      <span>{item.name}</span>
                      <span className="text-[10px] text-fg-muted">· {sourceLabel[item.scope_type]}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          );
        })}

        <div className="flex items-center justify-end gap-2 border-t border-hairline pt-4">
          {pendingDefaults && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={saveDefaults.isPending}
              onClick={() => setPendingDefaults(null)}
            >
              <RotateCcw className="h-3.5 w-3.5" />
              {t("settings.discard")}
            </Button>
          )}
          <Button
            type="button"
            variant="primary"
            size="sm"
            disabled={!pendingDefaults || saveDefaults.isPending}
            onClick={() => saveDefaults.mutate(current)}
          >
            {saveDefaults.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
            {t("settings.save")}
          </Button>
        </div>
      </div>
    );
  }

  // Policy mode
  if (scope === "personal") return null;
  if (policy.isPending) {
    return (
      <div className="flex items-center gap-2 py-6 text-xs text-fg-muted">
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
        <span>{t("settings.loading")}</span>
      </div>
    );
  }
  if (policy.error) {
    return (
      <p role="alert" className="rounded-lg border border-delta-danger/30 bg-delta-danger/8 px-3 py-2 text-xs text-delta-danger">
        {policy.error.message}
      </p>
    );
  }
  if (!rule) return null;

  const policyDirty = Boolean(pendingPolicy || Object.keys(policyText).length);

  return (
    <div className="space-y-5">
      <div className="grid gap-2.5 sm:grid-cols-2">
        <label className="flex cursor-pointer select-none items-center justify-between gap-3 rounded-xl border border-hairline bg-sidebar/25 px-3.5 py-2.5 transition-colors hover:border-hairline-strong">
          <span className="min-w-0">
            <span className="block text-xs font-medium text-fg">{t("scopes.allowPersonal")}</span>
            <span className="mt-0.5 block text-[10.5px] text-fg-muted">
              {zh ? "允许成员配置自己的模型、MCP 或技能" : "Allow members to configure personal overrides"}
            </span>
          </span>
          <Switch
            checked={rule.allow_personal}
            onChange={(event) => setPendingPolicy({ ...rule, allow_personal: event.target.checked })}
          />
        </label>

        {resourceKinds.map(({ kind, label, descZh, descEn }) => (
          <label
            key={kind}
            className="flex cursor-pointer select-none items-center justify-between gap-3 rounded-xl border border-hairline bg-sidebar/25 px-3.5 py-2.5 transition-colors hover:border-hairline-strong"
          >
            <span className="min-w-0">
              <span className="block text-xs font-medium text-fg">{t(label)}</span>
              <span className="mt-0.5 block text-[10.5px] text-fg-muted">{zh ? descZh : descEn}</span>
            </span>
            <Switch
              checked={!rule.disabled_resources.includes(kind)}
              onChange={(event) => setPendingPolicy({
                ...rule,
                disabled_resources: event.target.checked
                  ? rule.disabled_resources.filter((item) => item !== kind)
                  : [...rule.disabled_resources, kind],
              })}
            />
          </label>
        ))}
      </div>

      <div className="grid gap-3.5 sm:grid-cols-2">
        {([
          ["blocked_ids", "scopes.blockedIds", "id-1, id-2"],
          ["denied_tool_scopes", "scopes.deniedScopes", "docs:write, mcp:admin"],
          ...(scope === "platform" ? [["mcp_hosts", "scopes.mcpHosts", "api.example.com, mcp.internal"] as const] : []),
        ] as const).map(([key, label, placeholder]) => (
          <label key={key} className="block space-y-1.5">
            <span className="text-[11px] font-medium text-fg-secondary">{t(label)}</span>
            <Input
              placeholder={placeholder}
              value={policyText[key] ?? rule[key].join(", ")}
              onChange={(event) => setPolicyText({ ...policyText, [key]: event.target.value })}
            />
          </label>
        ))}
      </div>

      <div className="flex items-center justify-end gap-2 border-t border-hairline pt-4">
        {policyDirty && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={savePolicy.isPending}
            onClick={() => {
              setPendingPolicy(null);
              setPolicyText({});
            }}
          >
            <RotateCcw className="h-3.5 w-3.5" />
            {t("settings.discard")}
          </Button>
        )}
        <Button
          type="button"
          variant="primary"
          size="sm"
          disabled={!policyDirty || savePolicy.isPending}
          onClick={() => savePolicy.mutate({
            ...rule,
            blocked_ids: csv(policyText.blocked_ids ?? rule.blocked_ids.join(",")),
            denied_tool_scopes: csv(policyText.denied_tool_scopes ?? rule.denied_tool_scopes.join(",")),
            mcp_hosts: csv(policyText.mcp_hosts ?? rule.mcp_hosts.join(",")),
          })}
        >
          {savePolicy.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
          {t("settings.save")}
        </Button>
      </div>
    </div>
  );
}
