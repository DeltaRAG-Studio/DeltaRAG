import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Building2,
  Check,
  ChevronDown,
  Command as CommandIcon,
  FileDiff,
  FolderGit2,
  GitBranch,
  Globe,
  Home,
  Layers,
  LogIn,
  LogOut,
  MessageSquare,
  Monitor,
  Moon,
  PanelLeftClose,
  Plus,
  Search,
  Settings2,
  Shield,
  Sun,
  Upload,
  User,
} from "lucide-react";
import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import { BrandLogo } from "@/components/ui/BrandLogo";
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Input,
} from "@/components/ui/primitives";
import { useI18n, type MessageKey } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { useChatStreamStore } from "@/stores/chatStreamStore";
import {
  applyThemeToDom,
  useWorkspaceStore,
  type ThemePreference,
} from "@/stores/workspaceStore";
import { CommandPalette } from "./CommandPalette";
import { UploadDocumentModal } from "./UploadDocumentModal";

const NAV_ITEMS: { to: string; key: MessageKey; icon: typeof Activity; exact: boolean }[] = [
  { to: "/overview", key: "nav.overview", icon: Activity, exact: true },
  { to: "/chat", key: "nav.chat", icon: MessageSquare, exact: false },
  { to: "/documents", key: "nav.documents", icon: FileDiff, exact: false },
  { to: "/playground", key: "nav.playground", icon: Search, exact: false },
  { to: "/tree", key: "nav.tree", icon: GitBranch, exact: false },
  { to: "/settings", key: "nav.settings", icon: Settings2, exact: false },
];

export function AppShell() {
  const location = useLocation();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { locale, setLocale, t } = useI18n();

  const {
    activeCollection,
    setActiveCollection,
    theme,
    setTheme,
    sidebarCollapsed,
    toggleSidebar,
    setCommandOpen,
    openUploadModal,
  } = useWorkspaceStore();

  const [newColOpen, setNewColOpen] = useState(false);
  const [newColName, setNewColName] = useState("");
  const [newColDesc, setNewColDesc] = useState("");

  const activeStreamsCount = useChatStreamStore((s) => s.activeCount);
  const { currentUser, activeTenant, tenants, refresh: refreshAuth, logout, switchTenant } =
    useAuthStore();

  useEffect(() => {
    void refreshAuth();
  }, [refreshAuth]);

  // Sync system color scheme live when theme === "system"
  useEffect(() => {
    applyThemeToDom(theme);
    if (theme !== "system") return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const listener = () => applyThemeToDom("system");
    mq.addEventListener("change", listener);
    return () => mq.removeEventListener("change", listener);
  }, [theme]);

  // Global Cmd+K / Ctrl+K shortcut
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCommandOpen(true);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [setCommandOpen]);

  const { data: collections = [] } = useQuery({
    queryKey: ["collections"],
    queryFn: api.listCollections,
  });

  const { data: health } = useQuery({
    queryKey: ["system-health"],
    queryFn: () => api.getHealth(false),
    staleTime: 30_000,
  });

  const embedProvider = health?.providers.find((p) => p.role === "embedding");

  const createColMutation = useMutation({
    mutationFn: () => api.createCollection(newColName.trim(), newColDesc.trim()),
    onSuccess: (col) => {
      qc.invalidateQueries({ queryKey: ["collections"] });
      setActiveCollection(col.name);
      setNewColOpen(false);
      setNewColName("");
      setNewColDesc("");
      toast.success(t("shell.colCreated", { name: col.name }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const pageTitle = (() => {
    if (location.pathname === "/overview" || location.pathname === "/") return t("page.overview");
    if (location.pathname.startsWith("/chat")) return t("page.chat");
    if (location.pathname.startsWith("/diff/")) return t("page.diff");
    if (location.pathname.startsWith("/documents")) return t("page.documents");
    if (location.pathname.startsWith("/playground")) return t("page.playground");
    if (location.pathname.startsWith("/tree")) return t("page.tree");
    if (location.pathname.startsWith("/settings")) return t("page.settings");
    return "DeltaRAG";
  })();

  const cycleTheme = () => {
    const order: ThemePreference[] = ["system", "light", "dark"];
    const next = order[(order.indexOf(theme) + 1) % order.length];
    setTheme(next);
  };

  const toggleLocale = () => {
    setLocale(locale === "zh" ? "en" : "zh");
  };

  const ThemeIcon = theme === "system" ? Monitor : theme === "dark" ? Moon : Sun;
  const themeTooltip =
    theme === "system"
      ? t("shell.themeSystem")
      : theme === "dark"
        ? t("shell.themeDark")
        : t("shell.themeLight");

  return (
    <div className="flex h-screen w-screen gap-2.5 overflow-hidden bg-sidebar/90 dark:bg-[#0d0e11] p-2.5 text-fg">
      {/* Floating Rounded-Rectangle Left Sidebar (ChatGPT Desktop style) */}
      <aside
        className={cn(
          "flex h-full shrink-0 flex-col rounded-2xl border border-hairline bg-card/95 backdrop-blur-md shadow-[0_2px_12px_rgba(0,0,0,0.04)] dark:shadow-[0_6px_24px_rgba(0,0,0,0.35)] transition-[width] duration-200 overflow-hidden",
          sidebarCollapsed ? "w-[62px]" : "w-[228px]",
        )}
      >
        {/* Brand Row — clicking logo when collapsed expands the sidebar */}
        <div
          className={cn(
            "flex h-13 shrink-0 items-center px-3",
            sidebarCollapsed ? "justify-center" : "justify-between",
          )}
        >
          <button
            type="button"
            onClick={() => (sidebarCollapsed ? toggleSidebar() : navigate("/overview"))}
            className={cn(
              "flex items-center gap-2.5 text-left cursor-pointer group rounded-xl transition-colors",
              sidebarCollapsed && "p-1.5 hover:bg-muted/80",
            )}
            title={sidebarCollapsed ? t("shell.expandSidebar") : "DeltaRAG"}
          >
            <BrandLogo className="h-7 w-7 shrink-0 transition-transform duration-150 group-hover:scale-105" />
            {!sidebarCollapsed && (
              <span className="text-[15px] font-semibold tracking-tight text-fg">
                DeltaRAG
              </span>
            )}
          </button>
          {!sidebarCollapsed && (
            <button
              type="button"
              onClick={toggleSidebar}
              className="rounded-lg p-1.5 text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
              title={t("shell.collapseSidebar")}
            >
              <PanelLeftClose className="h-4 w-4" />
            </button>
          )}
        </div>

        {/* Collection Switcher */}
        {!sidebarCollapsed && (
          <div className="px-2.5 pb-2">
            <DropdownMenu.Root>
              <DropdownMenu.Trigger asChild>
                <button
                  type="button"
                  className="flex w-full items-center justify-between rounded-xl border border-hairline bg-sidebar/70 px-2.5 py-2 text-xs hover:border-hairline-strong hover:bg-sidebar transition-colors cursor-pointer"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <Layers className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                    <span className="truncate font-medium text-fg">{activeCollection}</span>
                  </div>
                  <ChevronDown className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                </button>
              </DropdownMenu.Trigger>
              <DropdownMenu.Portal>
                <DropdownMenu.Content
                  align="start"
                  sideOffset={6}
                  className="popover-anim z-50 w-[208px] rounded-xl border border-hairline-strong bg-elevated p-1.5 shadow-xl"
                >
                  <div className="px-2 py-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                    {t("shell.collections")}
                  </div>
                  {collections.map((c) => (
                    <DropdownMenu.Item
                      key={c.collection_id}
                      onSelect={() => setActiveCollection(c.name)}
                      className="flex items-center justify-between rounded-lg px-2 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                    >
                      <span className="truncate">{c.name}</span>
                      <div className="flex items-center gap-1.5">
                        <span className="text-[10px] text-fg-muted">
                          {t("shell.docCount", { count: c.document_count })}
                        </span>
                        {c.name === activeCollection && (
                          <Check className="h-3.5 w-3.5 text-delta-reused" />
                        )}
                      </div>
                    </DropdownMenu.Item>
                  ))}
                  <DropdownMenu.Separator className="my-1 h-px bg-hairline" />
                  <DropdownMenu.Item
                    onSelect={() => setNewColOpen(true)}
                    className="flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs font-medium text-fg-secondary outline-none hover:bg-muted hover:text-fg cursor-pointer"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    {t("shell.newCollection")}
                  </DropdownMenu.Item>
                </DropdownMenu.Content>
              </DropdownMenu.Portal>
            </DropdownMenu.Root>
          </div>
        )}

        {/* Primary Navigation */}
        <nav className="flex-1 space-y-1 overflow-y-auto px-2 py-1.5">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const label = t(item.key);
            const showStreamingDot = item.to === "/chat" && activeStreamsCount > 0;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.exact}
                title={sidebarCollapsed ? label : undefined}
                className={({ isActive }) =>
                  cn(
                    "relative flex items-center gap-2.5 rounded-xl px-2.5 py-2 text-[13px] font-medium transition-all",
                    isActive
                      ? "bg-muted/90 text-fg shadow-2xs"
                      : "text-fg-secondary hover:bg-muted/50 hover:text-fg",
                    sidebarCollapsed && "justify-center px-0",
                  )
                }
              >
                <span className="relative flex shrink-0">
                  <Icon className="h-4 w-4 shrink-0" />
                  {showStreamingDot && sidebarCollapsed && (
                    <span className="absolute -right-1 -top-1 h-2 w-2 rounded-full bg-delta-reused animate-pulse" />
                  )}
                </span>
                {!sidebarCollapsed && (
                  <span className="flex flex-1 items-center justify-between min-w-0">
                    <span className="truncate">{label}</span>
                    {showStreamingDot && (
                      <span className="ml-1.5 inline-flex items-center gap-1 rounded-full bg-delta-reused/15 px-1.5 py-0.5 text-[10px] font-medium text-delta-reused">
                        <span className="h-1.5 w-1.5 rounded-full bg-delta-reused animate-pulse" />
                        {activeStreamsCount}
                      </span>
                    )}
                  </span>
                )}
              </NavLink>
            );
          })}
        </nav>

        {/* Bottom-Left Multi-Tenant User Avatar & RBAC Menu */}
        <div className="border-t border-hairline p-2">
          <DropdownMenu.Root>
            <DropdownMenu.Trigger asChild>
              <button
                type="button"
                title={
                  sidebarCollapsed
                    ? currentUser?.username ?? t("shell.localUser")
                    : t("shell.userWorkspaceHint")
                }
                className={cn(
                  "flex w-full items-center gap-2.5 rounded-xl p-1.5 text-left transition-colors hover:bg-muted/70 cursor-pointer",
                  sidebarCollapsed && "justify-center px-0",
                )}
              >
                <div
                  className="relative flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-xs font-semibold text-white shadow-2xs"
                  style={{
                    backgroundColor: currentUser?.avatar_color ?? "#27272a",
                  }}
                >
                  {currentUser ? (
                    <span>{currentUser.username.slice(0, 2).toUpperCase()}</span>
                  ) : (
                    <User className="h-4 w-4" />
                  )}
                  <span className="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-2 border-card bg-delta-reused" />
                </div>
                {!sidebarCollapsed && (
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="truncate text-[12.5px] font-medium text-fg leading-tight">
                        {currentUser?.username ?? t("shell.localUser")}
                      </span>
                      {currentUser && (
                        <span className="shrink-0 rounded bg-muted px-1 py-0.2 font-mono text-[9.5px] uppercase text-fg-muted">
                          {currentUser.role}
                        </span>
                      )}
                    </div>
                    <div className="truncate text-[10.5px] text-fg-muted leading-tight mt-0.5">
                      {activeTenant?.name ?? t("shell.localWorkspace")}
                    </div>
                  </div>
                )}
              </button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content
                side="top"
                align="start"
                sideOffset={8}
                className="popover-anim z-50 w-56 rounded-xl border border-hairline-strong bg-elevated p-1.5 shadow-xl space-y-1"
              >
                <div className="px-2 py-1.5 border-b border-hairline">
                  <div className="text-xs font-semibold text-fg truncate">
                    {currentUser?.username ?? t("shell.localUser")}
                  </div>
                  <div className="text-[10.5px] text-fg-muted truncate">
                    {currentUser?.email ?? t("shell.localWorkspace")}
                  </div>
                </div>

                {tenants.length > 0 && currentUser && (
                  <div className="py-0.5">
                    <div className="px-2 py-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                      {t("rbac.workspaces")}
                    </div>
                    {tenants.map((tn) => (
                      <DropdownMenu.Item
                        key={tn.tenant_id}
                        onSelect={async () => {
                          try {
                            await switchTenant(tn.tenant_id);
                            toast.success(t("rbac.switchedTenant", { name: tn.name }));
                          } catch (err) {
                            toast.error(err instanceof Error ? err.message : String(err));
                          }
                        }}
                        className="flex items-center justify-between rounded-lg px-2 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                      >
                        <span className="flex items-center gap-1.5 truncate">
                          <Building2 className="h-3.5 w-3.5 text-fg-muted shrink-0" />
                          <span className="truncate">{tn.name}</span>
                        </span>
                        {activeTenant?.tenant_id === tn.tenant_id && (
                          <Check className="h-3.5 w-3.5 text-delta-reused shrink-0" />
                        )}
                      </DropdownMenu.Item>
                    ))}
                  </div>
                )}

                <DropdownMenu.Separator className="my-1 h-px bg-hairline" />

                <DropdownMenu.Item
                  onSelect={() => navigate("/settings")}
                  className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                >
                  <Shield className="h-3.5 w-3.5 text-fg-muted" />
                  <span>{t("rbac.teamAndSettings")}</span>
                </DropdownMenu.Item>

                <DropdownMenu.Item
                  onSelect={() => navigate("/")}
                  className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                >
                  <Home className="h-3.5 w-3.5 text-fg-muted" />
                  <span>{t("landing.visitLanding")}</span>
                </DropdownMenu.Item>

                <DropdownMenu.Separator className="my-1 h-px bg-hairline" />

                {currentUser ? (
                  <DropdownMenu.Item
                    onSelect={async () => {
                      await logout();
                      toast.success(t("auth.signedOut"));
                      navigate("/");
                    }}
                    className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-delta-danger outline-none hover:bg-delta-danger/10 cursor-pointer"
                  >
                    <LogOut className="h-3.5 w-3.5" />
                    <span>{t("auth.signOut")}</span>
                  </DropdownMenu.Item>
                ) : (
                  <DropdownMenu.Item
                    onSelect={() => navigate("/")}
                    className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                  >
                    <LogIn className="h-3.5 w-3.5 text-fg-muted" />
                    <span>{t("auth.signInOrUp")}</span>
                  </DropdownMenu.Item>
                )}
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
        </div>
      </aside>

      {/* Right Main Floating Workspace Container */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden rounded-2xl border border-hairline bg-canvas shadow-[0_1px_6px_rgba(0,0,0,0.03)] dark:shadow-[0_6px_24px_rgba(0,0,0,0.3)]">
        {/* Top 48px Studio Bar */}
        <header className="flex h-12 shrink-0 items-center justify-between border-b border-hairline bg-canvas/85 px-4 backdrop-blur-md">
          <div className="flex items-center gap-2 text-xs">
            <span className="flex items-center gap-1.5 text-fg-muted">
              <FolderGit2 className="h-3.5 w-3.5" />
              <span className="font-mono">{activeCollection}</span>
            </span>
            <span className="text-fg-muted/50">/</span>
            <span className="font-medium text-fg">{pageTitle}</span>
          </div>

          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setCommandOpen(true)}
              className="hidden sm:flex h-7 items-center gap-2 rounded-lg border border-hairline bg-card px-2.5 text-xs text-fg-muted hover:border-hairline-strong hover:text-fg transition-colors cursor-pointer"
            >
              <CommandIcon className="h-3 w-3" />
              <span>{t("shell.quickJump")}</span>
              <kbd className="rounded border border-hairline bg-sidebar px-1 font-mono text-[10px]">
                ⌘K
              </kbd>
            </button>

            <Button
              variant="ghost"
              size="sm"
              onClick={toggleLocale}
              title={t("shell.langSwitch")}
              className="h-7 rounded-lg px-2 text-[11px] font-medium"
            >
              <Globe className="h-3.5 w-3.5" />
              <span>{locale === "zh" ? "中文" : "EN"}</span>
            </Button>

            <Button
              variant="ghost"
              size="icon"
              onClick={cycleTheme}
              title={themeTooltip}
              className="h-7 w-7 rounded-lg"
            >
              <ThemeIcon className="h-3.5 w-3.5" />
            </Button>

            <Button
              variant="primary"
              size="sm"
              onClick={() => openUploadModal()}
              className="rounded-lg"
            >
              <Upload className="h-3.5 w-3.5" />
              <span>{t("shell.uploadDoc")}</span>
            </Button>
          </div>
        </header>

        {/* Main Scrollable Content */}
        <main className="min-h-0 flex-1 overflow-auto">
          <Outlet />
        </main>
      </div>

      {/* Global Modals */}
      <CommandPalette />
      <UploadDocumentModal />

      {/* Create Collection Dialog */}
      <Dialog open={newColOpen} onOpenChange={setNewColOpen}>
        <DialogContent className="max-w-md rounded-2xl">
          <DialogHeader>
            <DialogTitle>{t("shell.createColTitle")}</DialogTitle>
            <DialogDescription>{t("shell.createColDesc")}</DialogDescription>
          </DialogHeader>
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              if (newColName.trim()) createColMutation.mutate();
            }}
          >
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-fg-secondary">
                {t("shell.colName")}
              </label>
              <Input
                placeholder={t("shell.colNamePlaceholder")}
                value={newColName}
                onChange={(e) => setNewColName(e.target.value)}
                required
              />
            </div>
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-fg-secondary">
                {t("shell.colDesc")}
              </label>
              <Input
                placeholder={t("shell.colDescPlaceholder")}
                value={newColDesc}
                onChange={(e) => setNewColDesc(e.target.value)}
              />
            </div>
            <div className="flex items-center justify-between pt-2">
              <Badge className="font-mono">
                {embedProvider?.model ?? "mock"} · {health?.embedding_dim ?? 1024}d
              </Badge>
              <div className="flex gap-2">
                <Button type="button" variant="ghost" onClick={() => setNewColOpen(false)}>
                  {t("shell.cancel")}
                </Button>
                <Button
                  type="submit"
                  variant="primary"
                  disabled={!newColName.trim() || createColMutation.isPending}
                >
                  {createColMutation.isPending ? t("shell.creating") : t("shell.create")}
                </Button>
              </div>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
