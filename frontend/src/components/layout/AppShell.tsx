import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Building2,
  Check,
  ChevronDown,
  Command as CommandIcon,
  Compass,
  FileDiff,
  FolderGit2,
  GitBranch,
  Globe,
  LogOut,
  Menu,
  MessageSquare,
  Monitor,
  Moon,
  PanelLeftClose,
  Plus,
  Search,
  Settings2,
  Shield,
  Sun,
  Trash2,
  Upload,
  User,
  X,
} from "lucide-react";
import { Suspense, useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import { BrandLogo } from "@/components/ui/BrandLogo";
import { ErrorBoundary } from "@/components/ui/ErrorBoundary";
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
import { useI18n, type MessageKey } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { useChatStreamStore } from "@/stores/chatStreamStore";
import { useWorkspaceStore, type ThemePreference } from "@/stores/workspaceStore";
import { OnboardingTour } from "@/components/onboarding/OnboardingTour";
import { CommandPalette } from "./CommandPalette";
import { UploadDocumentModal } from "./UploadDocumentModal";

const NAV_ITEMS: {
  to: string;
  key: MessageKey;
  tourId: string;
  icon: typeof Activity;
  exact: boolean;
}[] = [
  { to: "/overview", key: "nav.overview", tourId: "nav-overview", icon: Activity, exact: true },
  { to: "/chat", key: "nav.chat", tourId: "nav-chat", icon: MessageSquare, exact: false },
  { to: "/documents", key: "nav.documents", tourId: "nav-documents", icon: FileDiff, exact: false },
  { to: "/playground", key: "nav.playground", tourId: "nav-playground", icon: Search, exact: false },
  { to: "/tree", key: "nav.tree", tourId: "nav-tree", icon: GitBranch, exact: false },
  { to: "/settings", key: "nav.settings", tourId: "nav-settings", icon: Settings2, exact: false },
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
    openTour,
  } = useWorkspaceStore();

  const [newColOpen, setNewColOpen] = useState(false);
  const [newColName, setNewColName] = useState("");
  const [newColDesc, setNewColDesc] = useState("");
  const [deleteColTarget, setDeleteColTarget] = useState<string | null>(null);

  const [newWsOpen, setNewWsOpen] = useState(false);
  const [newWsName, setNewWsName] = useState("");
  const [newWsPlan, setNewWsPlan] = useState<"personal" | "team" | "enterprise">("team");
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const activeStreamsCount = useChatStreamStore((s) => s.activeCount);
  const { currentUser, activeTenant, tenants, refresh: refreshAuth, logout, switchTenant } =
    useAuthStore();
  const canWrite = (currentUser?.effective_role ?? currentUser?.role) !== "viewer";

  // Close mobile nav drawer on route change
  useEffect(() => {
    setMobileNavOpen(false);
  }, [location.pathname]);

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

  // Fallback to first existing collection if localStorage points to a removed one
  useEffect(() => {
    if (collections.length > 0 && !collections.some((c) => c.name === activeCollection)) {
      setActiveCollection(collections[0].name);
    }
  }, [collections, activeCollection, setActiveCollection]);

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

  const deleteColMutation = useMutation({
    mutationFn: (name: string) => api.deleteCollection(name),
    onSuccess: (_res, deletedName) => {
      qc.invalidateQueries({ queryKey: ["collections"] });
      qc.invalidateQueries({ queryKey: ["documents"] });
      qc.invalidateQueries({ queryKey: ["commits"] });
      if (activeCollection === deletedName) {
        const remaining = collections.filter((c) => c.name !== deletedName);
        setActiveCollection(remaining[0]?.name ?? "default");
      }
      setDeleteColTarget(null);
      toast.success(t("shell.colDeleted", { name: deletedName }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const createWsMutation = useMutation({
    mutationFn: () => api.createTenant({ name: newWsName.trim(), plan: newWsPlan }),
    onSuccess: async (tn) => {
      await refreshAuth();
      try {
        await switchTenant(tn.tenant_id);
        qc.invalidateQueries();
      } catch {
        // ignore if already active
      }
      setNewWsOpen(false);
      setNewWsName("");
      toast.success(t("rbac.tenantCreated", { name: tn.name }));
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
    if (location.pathname.startsWith("/settings")) {
      const sub = location.pathname.split("/")[2];
      const subMap: Record<string, MessageKey> = {
        profile: "settings.tabProfile",
        models: "settings.tabModels",
        engine: "settings.tabEngine",
        mcp: "settings.tabMcp",
        skills: "settings.tabSkills",
        teams: "settings.tabRbac",
        about: "settings.tabAbout",
      };
      return sub && subMap[sub] ? `${t("page.settings")} / ${t(subMap[sub])}` : t("page.settings");
    }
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
      {/* Mobile Drawer Backdrop */}
      {mobileNavOpen && (
        <div
          className="fixed inset-0 z-40 bg-black/45 backdrop-blur-[2px] md:hidden"
          onClick={() => setMobileNavOpen(false)}
        />
      )}

      {/* Floating Rounded-Rectangle Left Sidebar (Desktop static + Mobile slide-over) */}
      <aside
        className={cn(
          "flex h-full shrink-0 flex-col rounded-2xl border border-hairline bg-card/95 backdrop-blur-md shadow-[0_2px_12px_rgba(0,0,0,0.04)] dark:shadow-[0_6px_24px_rgba(0,0,0,0.35)] transition-[width,transform] duration-200 overflow-hidden",
          "fixed inset-y-2.5 left-2.5 z-50 w-[236px] md:static md:translate-x-0",
          mobileNavOpen ? "translate-x-0" : "-translate-x-[calc(100%+20px)]",
          sidebarCollapsed ? "md:w-[62px]" : "md:w-[228px]",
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
              aria-label={t("shell.collapseSidebar")}
              className="hidden md:inline-flex rounded-lg p-1.5 text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
              title={t("shell.collapseSidebar")}
            >
              <PanelLeftClose className="h-4 w-4" />
            </button>
          )}
          <button
            type="button"
            onClick={() => setMobileNavOpen(false)}
            aria-label="Close"
            className="inline-flex md:hidden rounded-lg p-1.5 text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Workspace (Tenant) Switcher */}
        {!sidebarCollapsed && (
          <div className="px-2.5 pb-2" data-tour="sidebar-workspace">
            <DropdownMenu.Root>
              <DropdownMenu.Trigger asChild>
                <button
                  type="button"
                  className="flex w-full items-center justify-between rounded-xl border border-hairline bg-sidebar/70 px-2.5 py-2 text-xs hover:border-hairline-strong hover:bg-sidebar transition-colors cursor-pointer"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <Building2 className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                    <span className="truncate font-medium text-fg">
                      {activeTenant?.name ?? t("shell.localWorkspace")}
                    </span>
                  </div>
                  <ChevronDown className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                </button>
              </DropdownMenu.Trigger>
              <DropdownMenu.Portal>
                <DropdownMenu.Content
                  align="start"
                  sideOffset={6}
                  className="popover-anim z-50 w-[216px] rounded-xl border border-hairline-strong bg-elevated p-1.5 shadow-xl"
                >
                  <div className="px-2 py-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                    {t("shell.workspaces")}
                  </div>
                  {tenants.map((tn) => (
                    <DropdownMenu.Item
                      key={tn.tenant_id}
                      onSelect={async () => {
                        if (activeTenant?.tenant_id === tn.tenant_id) return;
                        try {
                          await switchTenant(tn.tenant_id);
                          qc.removeQueries({ queryKey: ["chat-messages"] });
                          qc.removeQueries({ queryKey: ["documents"] });
                          qc.invalidateQueries();
                          toast.success(t("rbac.switchedTenant", { name: tn.name }));
                        } catch (err) {
                          toast.error(err instanceof Error ? err.message : String(err));
                        }
                      }}
                      className="flex items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                    >
                      <span className="flex items-center gap-1.5 min-w-0">
                        <Building2 className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                        <span className="truncate">{tn.name}</span>
                      </span>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <span className="rounded bg-muted px-1 py-0.2 font-mono text-[9.5px] uppercase text-fg-muted">
                          {tn.plan}
                        </span>
                        {activeTenant?.tenant_id === tn.tenant_id && (
                          <Check className="h-3.5 w-3.5 text-delta-reused" />
                        )}
                      </div>
                    </DropdownMenu.Item>
                  ))}
                  {currentUser?.role === "admin" && (
                    <>
                      <DropdownMenu.Separator className="my-1 h-px bg-hairline" />
                      <DropdownMenu.Item
                        onSelect={() => setNewWsOpen(true)}
                        className="flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs font-medium text-fg-secondary outline-none hover:bg-muted hover:text-fg cursor-pointer"
                      >
                        <Plus className="h-3.5 w-3.5" />
                        {t("shell.newWorkspace")}
                      </DropdownMenu.Item>
                    </>
                  )}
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
                data-tour={item.tourId}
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
                  {currentUser?.avatar_url ? (
                    <img
                      src={currentUser.avatar_url}
                      alt={currentUser.username}
                      className="h-8 w-8 rounded-full object-cover"
                    />
                  ) : currentUser ? (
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
                          {currentUser.effective_role ?? currentUser.role}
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

                <DropdownMenu.Item
                  onSelect={() => navigate("/settings/profile")}
                  className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                >
                  <User className="h-3.5 w-3.5 text-fg-muted" />
                  <span>{t("settings.tabProfile")}</span>
                </DropdownMenu.Item>

                {(!currentUser || currentUser.role === "admin") && (
                  <DropdownMenu.Item
                    onSelect={() => navigate("/settings/teams")}
                    className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                  >
                    <Shield className="h-3.5 w-3.5 text-fg-muted" />
                    <span>{t("rbac.teamAndSettings")}</span>
                  </DropdownMenu.Item>
                )}

                <DropdownMenu.Item
                  onSelect={() => openTour()}
                  className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                >
                  <Compass className="h-3.5 w-3.5 text-fg-muted" />
                  <span>{t("tour.replay")}</span>
                </DropdownMenu.Item>

                <DropdownMenu.Separator className="my-1 h-px bg-hairline" />

                <DropdownMenu.Item
                  onSelect={async () => {
                    await logout();
                    toast.success(t("auth.signedOut"));
                    navigate("/login", { replace: true });
                  }}
                  className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-delta-danger outline-none hover:bg-delta-danger/10 cursor-pointer"
                >
                  <LogOut className="h-3.5 w-3.5" />
                  <span>{t("auth.signOut")}</span>
                </DropdownMenu.Item>
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
        </div>
      </aside>

      {/* Right Main Floating Workspace Container */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden rounded-2xl border border-hairline bg-canvas shadow-[0_1px_6px_rgba(0,0,0,0.03)] dark:shadow-[0_6px_24px_rgba(0,0,0,0.3)]">
        {/* Top 48px Studio Bar */}
        <header className="flex h-12 shrink-0 items-center justify-between border-b border-hairline bg-canvas/85 px-3 sm:px-4 backdrop-blur-md">
          <div className="flex items-center gap-1.5 text-xs min-w-0">
            <button
              type="button"
              onClick={() => setMobileNavOpen(true)}
              aria-label={t("shell.openMenu")}
              className="inline-flex md:hidden h-7 w-7 shrink-0 items-center justify-center rounded-lg text-fg-secondary hover:bg-muted hover:text-fg transition-colors cursor-pointer"
            >
              <Menu className="h-4 w-4" />
            </button>
            {/* Top-left Breadcrumb Scope: Workspace Switcher on /settings/*, Knowledge Base Switcher elsewhere */}
            {location.pathname.startsWith("/settings") ? (
              <DropdownMenu.Root>
                <DropdownMenu.Trigger asChild>
                  <button
                    type="button"
                    className="inline-flex h-7 items-center gap-1.5 rounded-lg border border-transparent px-2 text-fg-secondary hover:border-hairline hover:bg-card hover:text-fg transition-colors cursor-pointer"
                  >
                    <Building2 className="h-3.5 w-3.5 text-fg-muted" />
                    <span className="max-w-[180px] truncate font-medium text-fg">
                      {activeTenant?.name ?? t("shell.platformScope")}
                    </span>
                    <ChevronDown className="h-3 w-3 text-fg-muted" />
                  </button>
                </DropdownMenu.Trigger>
                <DropdownMenu.Portal>
                  <DropdownMenu.Content
                    align="start"
                    sideOffset={6}
                    className="popover-anim z-50 w-60 rounded-xl border border-hairline-strong bg-elevated p-1.5 shadow-xl"
                  >
                    <div className="px-2 py-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                      {t("shell.workspaces")}
                    </div>
                    {tenants.map((tn) => (
                      <DropdownMenu.Item
                        key={tn.tenant_id}
                        onSelect={async () => {
                          if (activeTenant?.tenant_id === tn.tenant_id) return;
                          try {
                            await switchTenant(tn.tenant_id);
                            qc.removeQueries({ queryKey: ["chat-messages"] });
                            qc.removeQueries({ queryKey: ["documents"] });
                            qc.invalidateQueries();
                            toast.success(t("rbac.switchedTenant", { name: tn.name }));
                          } catch (err) {
                            toast.error(err instanceof Error ? err.message : String(err));
                          }
                        }}
                        className="flex items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                      >
                        <span className="flex items-center gap-1.5 min-w-0">
                          <Building2 className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                          <span className="truncate">{tn.name}</span>
                        </span>
                        {activeTenant?.tenant_id === tn.tenant_id && (
                          <Check className="h-3.5 w-3.5 shrink-0 text-delta-reused" />
                        )}
                      </DropdownMenu.Item>
                    ))}
                  </DropdownMenu.Content>
                </DropdownMenu.Portal>
              </DropdownMenu.Root>
            ) : (
              <DropdownMenu.Root>
                <DropdownMenu.Trigger asChild>
                  <button
                    type="button"
                    className="inline-flex h-7 items-center gap-1.5 rounded-lg border border-transparent px-2 text-fg-secondary hover:border-hairline hover:bg-card hover:text-fg transition-colors cursor-pointer"
                  >
                    <FolderGit2 className="h-3.5 w-3.5 text-fg-muted" />
                    <span className="max-w-[160px] truncate font-mono font-medium text-fg">
                      {activeCollection}
                    </span>
                    <ChevronDown className="h-3 w-3 text-fg-muted" />
                  </button>
                </DropdownMenu.Trigger>
                <DropdownMenu.Portal>
                  <DropdownMenu.Content
                    align="start"
                    sideOffset={6}
                    className="popover-anim z-50 w-64 rounded-xl border border-hairline-strong bg-elevated p-1.5 shadow-xl"
                  >
                    <div className="px-2 py-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                      {t("shell.collections")}
                    </div>
                    <div className="max-h-64 overflow-y-auto space-y-0.5">
                      {collections.map((c) => (
                        <div
                          key={c.collection_id}
                          className="group flex items-center justify-between gap-1 rounded-lg px-1.5 py-1 hover:bg-muted transition-colors"
                        >
                          <DropdownMenu.Item
                            onSelect={() => setActiveCollection(c.name)}
                            className="flex flex-1 min-w-0 items-center justify-between gap-2 rounded px-1 py-0.5 text-xs text-fg outline-none cursor-pointer"
                          >
                            <span className="truncate font-mono">{c.name}</span>
                            <span className="shrink-0 text-[10px] text-fg-muted">
                              {t("shell.docCount", { count: c.document_count })}
                            </span>
                          </DropdownMenu.Item>
                          <div className="flex items-center gap-1 shrink-0">
                            {c.name === activeCollection && (
                              <Check className="h-3.5 w-3.5 text-delta-reused" />
                            )}
                            {canWrite && collections.length > 1 && c.name !== "default" && (
                              <button
                                type="button"
                                aria-label={t("shell.deleteCollection")}
                                title={t("shell.deleteCollection")}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setDeleteColTarget(c.name);
                                }}
                                className="rounded p-1 text-fg-muted opacity-0 group-hover:opacity-100 hover:bg-delta-danger/15 hover:text-delta-danger transition-all cursor-pointer"
                              >
                                <Trash2 className="h-3 w-3" />
                              </button>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                    {canWrite && (
                      <>
                        <DropdownMenu.Separator className="my-1 h-px bg-hairline" />
                        <DropdownMenu.Item
                          onSelect={() => setNewColOpen(true)}
                          className="flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-xs font-medium text-fg-secondary outline-none hover:bg-muted hover:text-fg cursor-pointer"
                        >
                          <Plus className="h-3.5 w-3.5" />
                          {t("shell.newCollection")}
                        </DropdownMenu.Item>
                      </>
                    )}
                  </DropdownMenu.Content>
                </DropdownMenu.Portal>
              </DropdownMenu.Root>
            )}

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
              aria-label={themeTooltip}
              title={themeTooltip}
              className="h-7 w-7 rounded-lg"
            >
              <ThemeIcon className="h-3.5 w-3.5" />
            </Button>

            {canWrite && (
              <Button
                variant="primary"
                size="sm"
                data-tour="header-upload"
                onClick={() => openUploadModal()}
                className="rounded-lg"
              >
                <Upload className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">{t("shell.uploadDoc")}</span>
              </Button>
            )}
          </div>
        </header>

        {/* Main Scrollable Content */}
        <main className="min-h-0 flex-1 overflow-auto">
          <ErrorBoundary>
            <Suspense
              fallback={
                <div className="flex h-full min-h-[40vh] items-center justify-center text-xs text-fg-muted">
                  {t("common.loading")}
                </div>
              }
            >
              <Outlet />
            </Suspense>
          </ErrorBoundary>
        </main>
      </div>

      {/* Global Modals & Onboarding Tour */}
      <CommandPalette />
      <UploadDocumentModal />
      <OnboardingTour />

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

      {/* Delete Collection Confirmation Dialog */}
      <ConfirmDialog
        open={Boolean(deleteColTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteColTarget(null);
        }}
        title={t("shell.confirmDeleteColTitle", { name: deleteColTarget ?? "" })}
        description={t("shell.confirmDeleteColDesc")}
        cancelLabel={t("shell.cancel")}
        confirmLabel={t("chat.confirmDeleteBtn")}
        pending={deleteColMutation.isPending}
        onConfirm={() => {
          if (deleteColTarget) deleteColMutation.mutate(deleteColTarget);
        }}
      />

      {/* Create Workspace (Tenant) Dialog */}
      <Dialog open={newWsOpen} onOpenChange={setNewWsOpen}>
        <DialogContent className="max-w-md rounded-2xl">
          <DialogHeader>
            <DialogTitle>{t("shell.createWorkspaceTitle")}</DialogTitle>
            <DialogDescription>{t("shell.createWorkspaceDesc")}</DialogDescription>
          </DialogHeader>
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              if (newWsName.trim()) createWsMutation.mutate();
            }}
          >
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-fg-secondary">
                {t("shell.workspaceNameLabel")}
              </label>
              <Input
                placeholder={t("rbac.newTenantPlaceholder")}
                value={newWsName}
                onChange={(e) => setNewWsName(e.target.value)}
                required
              />
            </div>
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-fg-secondary">
                {t("shell.workspacePlanLabel")}
              </label>
              <select
                className="h-9 w-full rounded-lg border border-hairline bg-canvas px-2.5 text-xs text-fg"
                value={newWsPlan}
                onChange={(e) =>
                  setNewWsPlan(e.target.value as "personal" | "team" | "enterprise")
                }
              >
                <option value="personal">personal</option>
                <option value="team">team</option>
                <option value="enterprise">enterprise</option>
              </select>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button type="button" variant="ghost" onClick={() => setNewWsOpen(false)}>
                {t("shell.cancel")}
              </Button>
              <Button
                type="submit"
                variant="primary"
                disabled={!newWsName.trim() || createWsMutation.isPending}
              >
                {createWsMutation.isPending ? t("shell.creating") : t("shell.create")}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
