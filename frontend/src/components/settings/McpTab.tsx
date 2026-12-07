import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  CheckCircle2,
  ChevronDown,
  Copy,
  ExternalLink,
  FolderCheck,
  Loader2,
  Lock,
  Plus,
  Terminal,
  Trash2,
  Zap,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { ExternalMcpServerView, McpHarnessItem } from "@/api/types";
import { HarnessLogo } from "@/components/mcp/HarnessLogos";
import {
  Badge,
  Button,
  Collapsible,
  ConfirmDialog,
  Input,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn, copyToClipboard } from "@/lib/utils";
import { Switch } from "@/components/ui/Switch";
import { OptionSelect } from "@/components/ui/OptionSelect";

export function McpTab({
  adminToken,
  canManage = true,
}: {
  adminToken?: string;
  canManage?: boolean;
}) {
  const queryClient = useQueryClient();
  const { t } = useI18n();

  const [addMcpOpen, setAddMcpOpen] = useState(false);
  const [mcpName, setMcpName] = useState("");
  const [mcpTransport, setMcpTransport] = useState<"http" | "stdio">("http");
  const [mcpUrl, setMcpUrl] = useState("");
  const [mcpCommand, setMcpCommand] = useState("");
  const [mcpArgsText, setMcpArgsText] = useState("");
  const [mcpToken, setMcpToken] = useState("");
  const [expandedMcpIds, setExpandedMcpIds] = useState<Record<string, boolean>>({});
  const [testingMcpId, setTestingMcpId] = useState<string | null>(null);
  const [manualMcpOpen, setManualMcpOpen] = useState(false);
  const [installingHarness, setInstallingHarness] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<ExternalMcpServerView | null>(null);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    };
  }, []);

  const { data: mcpCfg } = useQuery({
    queryKey: ["mcp-config"],
    queryFn: api.getMcpConfig,
  });

  const { data: externalMcps = [] } = useQuery({
    queryKey: ["external-mcp", adminToken ?? ""],
    queryFn: () => api.listExternalMcp(adminToken),
    enabled: canManage,
    retry: false,
  });

  const createMcpMutation = useMutation({
    mutationFn: () =>
      api.createExternalMcp(
        {
          name: mcpName.trim(),
          transport: mcpTransport,
          url: mcpTransport === "http" ? mcpUrl.trim() : "",
          command: mcpTransport === "stdio" ? mcpCommand.trim() : "",
          args:
            mcpTransport === "stdio"
              ? mcpArgsText
                  .split(/\s+/)
                  .map((s) => s.trim())
                  .filter(Boolean)
              : [],
          auth_token: mcpToken.trim() || undefined,
          enabled: true,
        },
        adminToken,
      ),
    onSuccess: async (created) => {
      setMcpName("");
      setMcpUrl("");
      setMcpCommand("");
      setMcpArgsText("");
      setMcpToken("");
      setAddMcpOpen(false);
      queryClient.invalidateQueries({ queryKey: ["external-mcp"] });
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      toast.success(t("mcp.extAddedToast", { name: created.name }));
      setTestingMcpId(created.id);
      try {
        await api.testExternalMcp(created.id, adminToken);
        queryClient.invalidateQueries({ queryKey: ["external-mcp"] });
        queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      } finally {
        setTestingMcpId(null);
      }
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const toggleMcpMutation = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) =>
      api.toggleExternalMcp(id, enabled, adminToken),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      return queryClient.invalidateQueries({ queryKey: ["external-mcp"] });
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const deleteMcpMutation = useMutation({
    mutationFn: (id: string) => api.deleteExternalMcp(id, adminToken),
    onSuccess: () => {
      setDeleteTarget(null);
      queryClient.invalidateQueries({ queryKey: ["external-mcp"] });
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      toast.success(t("mcp.extDeletedToast"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const handleTestExternalMcp = async (srv: ExternalMcpServerView) => {
    setTestingMcpId(srv.id);
    try {
      const updated = await api.testExternalMcp(srv.id, adminToken);
      queryClient.invalidateQueries({ queryKey: ["external-mcp"] });
      queryClient.invalidateQueries({ queryKey: ["chat-meta"] });
      if (updated.status === "connected") {
        toast.success(t("mcp.extTestOk", { name: srv.name, count: updated.tools.length }));
        setExpandedMcpIds((prev) => ({ ...prev, [srv.id]: true }));
      } else {
        toast.error(updated.last_error || t("mcp.extTestFail"));
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err));
    } finally {
      setTestingMcpId(null);
    }
  };

  const handleLocalHarnessInstall = async (h: McpHarnessItem) => {
    setInstallingHarness(h.id);
    try {
      await api.installMcpHarness(h.id, adminToken);
      toast.success(t("mcp.installedToast", { name: h.name }));
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err));
    } finally {
      setInstallingHarness(null);
    }
  };

  const handleCopyCli = async (h: McpHarnessItem) => {
    if (!h.cli_command) return;
    const ok = await copyToClipboard(h.cli_command);
    if (ok) toast.success(t("mcp.cliCopiedToast", { name: h.name }));
  };

  const copyJson = async (key: string, obj: unknown) => {
    const ok = await copyToClipboard(JSON.stringify(obj, null, 2));
    if (!ok) return;
    setCopiedKey(key);
    toast.success(t("settings.copiedToast"));
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    copyTimerRef.current = window.setTimeout(() => setCopiedKey(null), 1600);
  };

  return (
    <div className="flex flex-col gap-6 divide-y divide-hairline">
      {/* Section A: External MCP Servers (Admin only) */}
      {canManage && (
      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-fg">{t("mcp.externalTitle")}</h2>
            <p className="mt-0.5 text-xs text-fg-muted">{t("mcp.externalSub")}</p>
          </div>
          <Button
            variant={addMcpOpen ? "ghost" : "primary"}
            size="sm"
            onClick={() => setAddMcpOpen((v) => !v)}
          >
            <Plus
              className={cn(
                "h-3.5 w-3.5 transition-transform duration-200",
                addMcpOpen && "rotate-45",
              )}
            />
            {addMcpOpen ? t("shell.cancel") : t("mcp.addExternal")}
          </Button>
        </div>

        <Collapsible open={addMcpOpen}>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (!mcpName.trim()) return;
              createMcpMutation.mutate();
            }}
            className="rounded-xl border border-hairline bg-sidebar/40 p-4 space-y-3.5 mb-2"
          >
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label className="text-[11px] font-medium text-fg-secondary">
                  {t("mcp.extName")}
                </label>
                <Input
                  required
                  value={mcpName}
                  onChange={(e) => setMcpName(e.target.value)}
                  placeholder="e.g. GitHub / Notion / Context7"
                />
              </div>
              <div className="space-y-1.5">
                <label className="text-[11px] font-medium text-fg-secondary">
                  {t("mcp.extTransport")}
                </label>
                <OptionSelect
                  value={mcpTransport}
                  onValueChange={(next) => setMcpTransport(next as "http" | "stdio")}
                  options={[
                    { value: "http", label: "Streamable HTTP / SSE" },
                    { value: "stdio", label: "Local Stdio Process" },
                  ]}
                />
              </div>
            </div>

            {mcpTransport === "http" ? (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-fg-secondary">
                    {t("mcp.extUrl")}
                  </label>
                  <Input
                    required
                    className="font-mono text-xs"
                    value={mcpUrl}
                    onChange={(e) => setMcpUrl(e.target.value)}
                    placeholder="https://mcp.example.com/mcp"
                  />
                </div>
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-fg-secondary">
                    {t("mcp.extToken")}
                  </label>
                  <Input
                    type="password"
                    className="font-mono text-xs"
                    value={mcpToken}
                    onChange={(e) => setMcpToken(e.target.value)}
                    placeholder={t("settings.apiKeyOptional")}
                  />
                </div>
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-fg-secondary">
                    {t("mcp.extCommand")}
                  </label>
                  <Input
                    required
                    className="font-mono text-xs"
                    value={mcpCommand}
                    onChange={(e) => setMcpCommand(e.target.value)}
                    placeholder="npx or uvx"
                  />
                </div>
                <div className="space-y-1.5">
                  <label className="text-[11px] font-medium text-fg-secondary">
                    {t("mcp.extArgs")}
                  </label>
                  <Input
                    className="font-mono text-xs"
                    value={mcpArgsText}
                    onChange={(e) => setMcpArgsText(e.target.value)}
                    placeholder="-y @modelcontextprotocol/server-filesystem /tmp"
                  />
                </div>
              </div>
            )}

            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => setAddMcpOpen(false)}
              >
                {t("shell.cancel")}
              </Button>
              <Button
                type="submit"
                variant="primary"
                size="sm"
                disabled={createMcpMutation.isPending}
              >
                {createMcpMutation.isPending && (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                )}
                {t("mcp.extSaveConnect")}
              </Button>
            </div>
          </form>
        </Collapsible>

        {externalMcps.length === 0 ? (
          <div className="rounded-xl border border-dashed border-hairline px-4 py-6 text-center text-xs text-fg-muted">
            {t("mcp.externalEmpty")}
          </div>
        ) : (
          <div className="space-y-2">
            {externalMcps.map((srv) => {
              const open = Boolean(expandedMcpIds[srv.id]);
              const probing = testingMcpId === srv.id;
              return (
                <div
                  key={srv.id}
                  className="rounded-xl border border-hairline bg-sidebar/25 overflow-hidden"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5">
                    <div className="flex items-center gap-2.5 min-w-0">
                      <span
                        className={cn(
                          "h-2 w-2 shrink-0 rounded-full",
                          srv.status === "connected"
                            ? "bg-delta-reused"
                            : srv.status === "error"
                              ? "bg-delta-danger"
                              : "bg-fg-muted/50",
                        )}
                      />
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
                          <span className="text-[13px] font-medium text-fg truncate">
                            {srv.name}
                          </span>
                          <Badge className="font-mono text-[10px] uppercase">
                            {srv.transport}
                          </Badge>
                          <span className="text-[11px] text-fg-muted">
                            {t("mcp.extToolCount", { count: srv.tools.length })}
                          </span>
                        </div>
                        <div className="truncate font-mono text-[11px] text-fg-muted">
                          {srv.transport === "http"
                            ? srv.url
                            : `${srv.command} ${srv.args.join(" ")}`.trim()}
                        </div>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5">
                      <label className="inline-flex items-center gap-1.5 px-2 text-xs text-fg-secondary cursor-pointer select-none">
                        <Switch
                          aria-label={srv.name} disabled={toggleMcpMutation.isPending}
                          checked={srv.enabled}
                          onChange={(e) =>
                            toggleMcpMutation.mutate({
                              id: srv.id,
                              enabled: e.target.checked,
                            })
                          }
                        />
                        <span>{srv.enabled ? t("common.enabled") : t("common.disabled")}</span>
                      </label>

                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={probing}
                        onClick={() => void handleTestExternalMcp(srv)}
                      >
                        {probing ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <Zap className="h-3 w-3" />
                        )}
                        {t("mcp.extProbe")}
                      </Button>

                      {srv.tools.length > 0 && (
                        <button
                          type="button"
                          aria-label="Toggle tools"
                          onClick={() =>
                            setExpandedMcpIds((prev) => ({ ...prev, [srv.id]: !prev[srv.id] }))
                          }
                          className="rounded-md p-1.5 text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
                        >
                          <ChevronDown
                            className={cn(
                              "h-3.5 w-3.5 transition-transform duration-200",
                              !open && "-rotate-90",
                            )}
                          />
                        </button>
                      )}

                      <button
                        type="button"
                        aria-label={`Delete ${srv.name}`}
                        onClick={() => setDeleteTarget(srv)}
                        className="rounded-md p-1.5 text-fg-muted hover:bg-muted hover:text-delta-danger transition-colors cursor-pointer"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>

                  {srv.last_error && (
                    <div className="border-t border-hairline bg-delta-danger/8 px-3.5 py-1.5 text-[11px] text-delta-danger">
                      {srv.last_error}
                    </div>
                  )}

                  <Collapsible open={open && srv.tools.length > 0}>
                    <div className="border-t border-hairline bg-canvas/60 px-3.5 py-2.5 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                      {srv.tools.map((tool) => (
                        <div
                          key={tool.name}
                          className="rounded-md bg-sidebar/50 px-2.5 py-1.5 text-[11px]"
                        >
                          <div className="font-mono font-medium text-fg">{tool.name}</div>
                          {tool.description && (
                            <p className="line-clamp-2 text-fg-muted mt-0.5">
                              {tool.description}
                            </p>
                          )}
                        </div>
                      ))}
                    </div>
                  </Collapsible>
                </div>
              );
            })}
          </div>
        )}
      </section>
      )}

      {/* Section B: Expose DeltaRAG to External AI Clients */}
      {mcpCfg?.harnesses && mcpCfg.harnesses.length > 0 && (
        <section className={cn("space-y-4", canManage && "pt-6")}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-fg">{t("mcp.quickInstall")}</h2>
              <p className="mt-0.5 text-xs text-fg-muted">{t("mcp.quickInstallHint")}</p>
            </div>
            {mcpCfg.shared_db_credentials && (
              <Badge className="border-delta-reused/30 bg-delta-reused/10 text-[10px] text-delta-reused">
                <CheckCircle2 className="h-3 w-3" />
                {t("settings.mcpSharedNote")}
              </Badge>
            )}
          </div>

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {mcpCfg.harnesses.map((h) => (
              <div
                key={h.id}
                className="flex flex-col justify-between gap-3 rounded-xl border border-hairline bg-sidebar/25 p-3.5 hover:border-hairline-strong transition-colors"
              >
                <div className="flex items-center gap-2.5">
                  <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-hairline bg-canvas text-fg">
                    <HarnessLogo id={h.id} className="h-4.5 w-4.5" />
                  </div>
                  <div className="min-w-0">
                    <div className="text-[13px] font-medium text-fg">{h.name}</div>
                    <div className="truncate font-mono text-[10px] text-fg-muted">
                      {h.config_path
                        ? h.config_path.replace(/^\/Users\/[^/]+/, "~")
                        : h.kind === "cli"
                          ? "CLI"
                          : "Deep Link"}
                    </div>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-1.5">
                  {h.deeplink && (
                    <a
                      href={h.deeplink}
                      className="inline-flex h-7 flex-1 items-center justify-center gap-1.5 rounded-md bg-accent px-2.5 text-xs font-medium text-accent-fg hover:opacity-90 transition-opacity"
                    >
                      <ExternalLink className="h-3 w-3" />
                      {t("mcp.openApp")}
                    </a>
                  )}
                  {canManage && h.can_local_install && (
                    <Button
                      variant={h.deeplink ? "secondary" : "primary"}
                      size="sm"
                      className="flex-1"
                      disabled={installingHarness === h.id}
                      onClick={() => void handleLocalHarnessInstall(h)}
                    >
                      {installingHarness === h.id ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                      ) : (
                        <FolderCheck className="h-3 w-3" />
                      )}
                      {t("mcp.writeConfig")}
                    </Button>
                  )}
                  {h.cli_command && (
                    <Button
                      variant="secondary"
                      size="sm"
                      className="flex-1"
                      onClick={() => void handleCopyCli(h)}
                    >
                      <Terminal className="h-3 w-3" />
                      {t("mcp.copyCli")}
                    </Button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* Section C: Collapsible Manual JSON & Built-in Tools Reference */}
      <section className="pt-6 space-y-3">
        <button
          type="button"
          onClick={() => setManualMcpOpen((v) => !v)}
          className="flex w-full items-center justify-between text-left cursor-pointer group"
        >
          <div>
            <h2 className="text-sm font-semibold text-fg">{t("mcp.manualConfig")}</h2>
            <p className="text-xs text-fg-muted">{t("settings.mcpSub")}</p>
          </div>
          <ChevronDown
            className={cn(
              "h-4 w-4 text-fg-muted transition-transform duration-200 group-hover:text-fg",
              !manualMcpOpen && "-rotate-90",
            )}
          />
        </button>

        <Collapsible open={manualMcpOpen}>
          <div className="space-y-4 pt-2">
            <Tabs defaultValue="stdio">
              <TabsList>
                <TabsTrigger value="stdio">
                  <Terminal className="h-3.5 w-3.5" /> {t("settings.mcpStdio")}
                </TabsTrigger>
                <TabsTrigger value="http">{t("settings.mcpHttp")}</TabsTrigger>
              </TabsList>

              <TabsContent value="stdio" className="mt-3">
                <div className="relative">
                  <pre className="overflow-x-auto rounded-lg border border-hairline bg-sidebar/30 p-3.5 pt-11 sm:pt-3.5 sm:pr-24 font-mono text-xs leading-relaxed text-fg-secondary">
                    {JSON.stringify(mcpCfg?.stdio ?? {}, null, 2)}
                  </pre>
                  <Button
                    variant="secondary"
                    size="sm"
                    className="absolute right-2.5 top-2.5"
                    onClick={() => void copyJson("stdio", mcpCfg?.stdio)}
                  >
                    {copiedKey === "stdio" ? (
                      <Check className="h-3.5 w-3.5 text-delta-reused" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" />
                    )}
                    {copiedKey === "stdio" ? t("settings.copied") : t("settings.copy")}
                  </Button>
                </div>
              </TabsContent>

              <TabsContent value="http" className="mt-3 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-hairline bg-sidebar/40 px-3 py-2 font-mono text-[11px] text-fg-secondary">
                  <span className="overflow-x-auto">
                    uv run deltarag-mcp --transport streamable-http --port 8001
                  </span>
                  {mcpCfg?.ssl_detected && (
                    <Badge className="inline-flex shrink-0 items-center gap-1 border-delta-reused/35 bg-delta-reused/10 font-mono text-[10px] text-delta-reused">
                      <Lock className="h-2.5 w-2.5" />
                      HTTPS / SSL
                    </Badge>
                  )}
                </div>
                <div className="relative">
                  <pre className="overflow-x-auto rounded-lg border border-hairline bg-sidebar/30 p-3.5 pt-11 sm:pt-3.5 sm:pr-24 font-mono text-xs leading-relaxed text-fg-secondary">
                    {JSON.stringify(mcpCfg?.streamable_http ?? {}, null, 2)}
                  </pre>
                  <Button
                    variant="secondary"
                    size="sm"
                    className="absolute right-2.5 top-2.5"
                    onClick={() => void copyJson("http", mcpCfg?.streamable_http)}
                  >
                    {copiedKey === "http" ? (
                      <Check className="h-3.5 w-3.5 text-delta-reused" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" />
                    )}
                    {copiedKey === "http" ? t("settings.copied") : t("settings.copy")}
                  </Button>
                </div>
              </TabsContent>
            </Tabs>

            <div className="pt-1">
              <div className="mb-2.5 text-[11px] font-medium uppercase tracking-wider text-fg-muted">
                {t("settings.mcpTools", { count: mcpCfg?.tools.length ?? 6 })}
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                {(mcpCfg?.tools ?? []).map((tool) => (
                  <div
                    key={tool.name}
                    className="rounded-lg border border-hairline bg-sidebar/20 p-3 space-y-1.5"
                  >
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-mono text-xs font-semibold text-fg">{tool.name}</span>
                      {tool.scopes?.map((scope) => <Badge key={scope} className="font-mono text-[10px]">{scope}</Badge>)}
                    </div>
                    <p className="text-[11.5px] leading-relaxed text-fg-muted">
                      {tool.description}
                    </p>
                    <div className="flex flex-wrap gap-1 pt-0.5">
                      {tool.params.map((pm) => (
                        <Badge key={pm} className="font-mono text-[10px]">
                          {pm}
                        </Badge>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </Collapsible>
      </section>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
        title={t("mcp.confirmDeleteTitle", { name: deleteTarget?.name ?? "" })}
        description={t("mcp.confirmDeleteDesc")}
        cancelLabel={t("shell.cancel")}
        confirmLabel={t("chat.confirmDeleteBtn")}
        pending={deleteMcpMutation.isPending}
        onConfirm={() => {
          if (deleteTarget) deleteMcpMutation.mutate(deleteTarget.id);
        }}
      />
    </div>
  );
}
