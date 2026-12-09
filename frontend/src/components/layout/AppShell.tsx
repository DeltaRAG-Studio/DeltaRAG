import { conversationPath } from "@/lib/chatRoutes";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Building2,
  Check,
  ChevronDown,
  ChevronRight,
  Command as CommandIcon,
  Compass,
  Download,
  FolderGit2,
  Loader2,
  LogOut,
  Menu,
  Monitor,
  Moon,
  PanelLeftClose,
  Pencil,
  Plus,
  Search,
  Shield,
  Sun,
  Users,
  Sparkles,
  Trash2,
  Upload,
  User,
  X,
} from "lucide-react";
import { Suspense, useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useMatch, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import { canOpenPlatformUsers } from "@/components/settings/settingsAccess";
import { BrandLogo } from "@/components/ui/BrandLogo";
import { GlobalScopeBadge } from "./GlobalScopeBadge";
import { headerScopeFor } from "./shellScope";
import { ErrorBoundary } from "@/components/ui/ErrorBoundary";
import { LocaleSwitcher } from "@/components/ui/LocaleSwitcher";
import { PageSkeleton, SidebarChatListSkeleton } from "@/components/ui/Skeleton";
import {
  Button,
  ConfirmDialog,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Input,
} from "@/components/ui/primitives";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { useUpdateWatcher } from "@/hooks/useUpdateWatcher";
import { useI18n, type MessageKey } from "@/i18n";
import { groupConversationsByTime } from "@/lib/conversationGroups";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { useChatStreamStore } from "@/stores/chatStreamStore";
import { usePwaStore } from "@/stores/pwaStore";
import { useWorkspaceStore, type ThemePreference } from "@/stores/workspaceStore";
import { OnboardingTour } from "@/components/onboarding/OnboardingTour";
import { CreateKnowledgeBaseDialog } from "@/components/kb/CreateKnowledgeBaseDialog";
import { UpdateNotesDialog } from "@/components/release/UpdateNotesDialog";
import { WhatsNewDialog } from "@/components/release/WhatsNewDialog";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { CommandPalette } from "./CommandPalette";
import { OfflineBanner } from "./PwaManager";
import { UploadDocumentModal } from "./UploadDocumentModal";
import { STUDIO_NAV_ITEMS } from "./studioNavigation";

export function AppShell() {
  const location = useLocation();
  const navigate = useNavigate();
  const activeConversationId = useMatch("/chat/:conversationId")?.params.conversationId;
  const qc = useQueryClient();
  const { t } = useI18n();
  useUpdateWatcher();

  const {
    activeCollection,
    setActiveCollection,
    theme,
    setTheme,
    sidebarCollapsed,
    toggleSidebar,
    navChatListOpen,
    setNavChatListOpen,
    setCommandOpen,
    openUploadModal,
    openTour,
  } = useWorkspaceStore();

  const [newColOpen, setNewColOpen] = useState(false);

  const [newWsOpen, setNewWsOpen] = useState(false);
  const [newWsName, setNewWsName] = useState("");
  const [newWsPlan, setNewWsPlan] = useState<"personal" | "team" | "enterprise">("team");
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const isDesktop = useMediaQuery("(min-width: 768px)", true);
  const isCollapsed = isDesktop && sidebarCollapsed;

  const isStandalone = usePwaStore((s) => s.isStandalone);
  const deferredPrompt = usePwaStore((s) => s.deferredPrompt);
  const isIosSafari = usePwaStore((s) => s.isIosSafari);
  const promptInstall = usePwaStore((s) => s.promptInstall);
  const canInstallPwa = !isStandalone && (Boolean(deferredPrompt) || isIosSafari);

  const activeStreamsCount = useChatStreamStore((s) => s.activeCount);
  const {
    currentUser,
    activeTenant,
    tenants,
    initialized: authInitialized,
    demoMode,
    demoInfo,
    refresh: refreshAuth,
    logout,
    switchTenant,
    allowWorkspaceCreation,
  } = useAuthStore();
  const [signOutOpen, setSignOutOpen] = useState(false);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameText, setRenameText] = useState("");
  const skipChatRename = useRef(false);
  const [deleteChatTarget, setDeleteChatTarget] = useState<{ id: string; title: string } | null>(null);
  const signOutMutation = useMutation({
    mutationFn: logout,
    onSuccess: () => {
      toast.success(t("auth.signedOut"));
      navigate("/login", { replace: true });
    },
  });
  const canWrite = (currentUser?.effective_role ?? currentUser?.role) !== "viewer";
  const navItems = STUDIO_NAV_ITEMS.filter(
    (item) => item.to !== "/people" || currentUser?.people_enabled !== false,
  );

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

  const { data: conversations = [], isLoading: conversationsLoading } = useQuery({
    queryKey: ["chat-conversations", activeTenant?.tenant_id ?? "default", currentUser?.user_id],
    queryFn: api.listConversations,
    enabled: !isCollapsed,
  });
  const { activeTenant: chatTenant, currentUser: chatUser } = useAuthStore();
  const { data: chatFeatures } = useQuery({
    queryKey: ["chat-meta", chatTenant?.tenant_id ?? "default", chatUser?.user_id],
    queryFn: api.getChatMeta,
    enabled: !isCollapsed,
    staleTime: 30_000,
  });
  const regenerateTitle = useMutation({
    mutationFn: api.regenerateConversationTitle,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["chat-conversations"] });
      toast.success(t("chat.titleSaved"));
    },
    onError: (error: Error) => toast.error(error.message),
  });
  const renameChatMutation = useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) =>
      api.updateConversation(id, { title }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["chat-conversations"] });
      toast.success(t("chat.titleSaved"));
    },
    onError: (err: Error) => toast.error(err.message),
  });
  const deleteChatMutation = useMutation({
    mutationFn: (id: string) => api.deleteConversation(id),
    onSuccess: (_result, deletedId) => {
      qc.setQueryData<typeof conversations>(["chat-conversations", activeTenant?.tenant_id ?? "default", currentUser?.user_id],
        (items) => items?.filter((item) => item.conversation_id !== deletedId));
      qc.invalidateQueries({ queryKey: ["chat-conversations"] });
      if (activeConversationId === deletedId) navigate("/chat", { replace: true });
      setDeleteChatTarget(null);
      toast.success(t("chat.chatDeleted"));
    },
    onError: (err: Error) => toast.error(err.message),
  });
  const commitChatRename = (id: string) => {
    if (skipChatRename.current) {
      skipChatRename.current = false;
      setRenamingId(null);
      return;
    }
    const title = renameText.trim();
    const current = conversations.find((item) => item.conversation_id === id)?.title ?? "";
    setRenamingId(null);
    if (!title || title === current || renameChatMutation.isPending) return;
    renameChatMutation.mutate({ id, title });
  };

  const recentChats = conversations.slice(0, 20);
  const groupedChats = groupConversationsByTime(recentChats, {
    today: t("chat.today"),
    prev7: t("chat.prev7Days"),
    earlier: t("chat.earlier"),
  });
  const showPlatformUsers = canOpenPlatformUsers({
    initialized: authInitialized,
    demoMode,
    currentUser,
  });
  const requestedScope = headerScopeFor(location.pathname, currentUser?.role);
  const headerScope = requestedScope === "global" && !showPlatformUsers ? "personal" : requestedScope;

  // Fallback to first existing collection if localStorage points to a removed one
  useEffect(() => {
    if (collections.length > 0 && !collections.some((c) => c.name === activeCollection)) {
      setActiveCollection(collections[0].name);
    }
  }, [collections, activeCollection, setActiveCollection]);

  const canCreateWorkspace = Boolean(
    currentUser
    && currentUser.role !== "pending"
    && currentUser.access_status !== "disabled"
    && currentUser.access_status !== "banned"
    && !demoMode
    && (currentUser.role === "admin" || allowWorkspaceCreation),
  );

  const createWsMutation = useMutation({
    mutationFn: () => api.createTenant({
      name: newWsName.trim(),
      plan: currentUser?.role === "admin" ? newWsPlan : "team",
    }),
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
    if (location.pathname.startsWith("/usage")) return t("page.usage");
    if (location.pathname.startsWith("/benchmark")) return t("page.benchmark");
    if (location.pathname === "/kb" || location.pathname.startsWith("/kb/")) return t("page.kb");
    if (location.pathname.startsWith("/people")) return t("page.people");
    if (location.pathname.startsWith("/settings")) {
      const sub = location.pathname.split("/")[2];
      const subMap: Record<string, MessageKey> = {
        profile: "settings.tabProfile",
        models: "settings.tabModels",
        engine: "settings.tabEngine",
        mcp: "settings.tabMcp",
        skills: "settings.tabSkills",
        teams: "settings.tabRbac",
        im: "settings.tabIm",
        others: "settings.tabOthers",
        api: "settings.tabApi",
        lab: "settings.tabLab",
        about: "settings.tabAbout",
      };
      if (sub === "users") return `${t("page.settings")} / ${t("settings.tabUsers")}`;
      return sub && subMap[sub] ? `${t("page.settings")} / ${t(subMap[sub])}` : t("page.settings");
    }
    return "DeltaRAG";
  })();

  const cycleTheme = () => {
    const order: ThemePreference[] = ["system", "light", "dark"];
    const next = order[(order.indexOf(theme) + 1) % order.length];
    setTheme(next);
  };

  const ThemeIcon = theme === "system" ? Monitor : theme === "dark" ? Moon : Sun;
  const themeTooltip =
    theme === "system"
      ? t("shell.themeSystem")
      : theme === "dark"
        ? t("shell.themeDark")
        : t("shell.themeLight");

  return (
    <div className="flex h-dvh w-full gap-0 md:gap-2.5 overflow-hidden bg-sidebar/90 dark:bg-[#0d0e11] p-0 md:p-2.5 text-fg">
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
          "flex h-full shrink-0 flex-col border border-hairline bg-card/95 backdrop-blur-md shadow-[0_2px_12px_rgba(0,0,0,0.04)] dark:shadow-[0_6px_24px_rgba(0,0,0,0.35)] transition-[width,transform] duration-200 overflow-hidden",
          "fixed inset-y-0 left-0 z-50 w-[min(276px,84vw)] rounded-r-2xl border-l-0 pt-safe pb-safe md:static md:inset-auto md:rounded-2xl md:border md:pt-0 md:pb-0 md:translate-x-0",
          mobileNavOpen ? "translate-x-0" : "-translate-x-[calc(100%+20px)]",
          isCollapsed ? "md:w-[62px]" : "md:w-[228px]",
        )}
      >
        {/* Brand Row — clicking logo when collapsed expands the sidebar */}
        <div
          className={cn(
            "flex h-13 shrink-0 items-center px-3",
            isCollapsed ? "justify-center" : "justify-between",
          )}
        >
          <button
            type="button"
            onClick={() => (isCollapsed ? toggleSidebar() : navigate("/overview"))}
            className={cn(
              "flex items-center gap-2.5 text-left cursor-pointer group rounded-xl transition-colors",
              isCollapsed && "p-1.5 hover:bg-muted/80",
            )}
            title={isCollapsed ? t("shell.expandSidebar") : "DeltaRAG"}
          >
            <BrandLogo className="h-7 w-7 shrink-0 transition-transform duration-150 group-hover:scale-105" />
            {!isCollapsed && (
              <span className="text-[15px] font-semibold tracking-tight text-fg">
                DeltaRAG
              </span>
            )}
          </button>
          {!isCollapsed && (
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
            className="inline-flex md:hidden rounded-lg p-2 text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Workspace (Tenant) Switcher */}
        {!isCollapsed && (
          <div className="px-2.5 pb-2" data-tour="sidebar-workspace">
            {headerScope === "global" ? (
              <GlobalScopeBadge variant="sidebar" />
            ) : (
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
                  className="popover-anim z-50 w-[min(220px,calc(100vw-2rem))] rounded-xl border border-hairline-strong bg-elevated p-1.5 shadow-xl"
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
                  {canCreateWorkspace && (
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
            )}
          </div>
        )}

        {/* Primary Navigation */}
        <nav className="flex-1 space-y-1 overflow-y-auto px-2 py-1.5">
          {navItems.map((item) => {
            const Icon = item.icon;
            const label = t(item.key);
            const showStreamingDot = item.to === "/chat" && activeStreamsCount > 0;
            const isChat = item.to === "/chat";
            return (
              <div key={item.to}>
                <div className={cn("flex items-center", isCollapsed && "justify-center")}>
                  <NavLink
                    to={item.to}
                    end={item.exact}
                    data-tour={item.tourId}
                    title={isCollapsed ? label : undefined}
                    className={({ isActive }) =>
                      cn(
                        "relative flex min-w-0 flex-1 items-center gap-2.5 rounded-xl px-2.5 py-2.5 text-[13.5px] font-medium transition-all md:py-2 md:text-[13px]",
                        isActive
                          ? "bg-muted/90 text-fg shadow-2xs"
                          : "text-fg-secondary hover:bg-muted/50 hover:text-fg",
                        isCollapsed && "justify-center px-0",
                      )
                    }
                  >
                    <span className="relative flex shrink-0">
                      <Icon className="h-4 w-4 shrink-0" />
                      {showStreamingDot && isCollapsed && (
                        <span className="absolute -right-1 -top-1 h-2 w-2 animate-pulse rounded-full bg-delta-reused" />
                      )}
                    </span>
                    {!isCollapsed && (
                      <span className="flex min-w-0 flex-1 items-center justify-between">
                        <span className="truncate">{label}</span>
                        {showStreamingDot && (
                          <span className="ml-1.5 inline-flex items-center gap-1 rounded-full bg-delta-reused/15 px-1.5 py-0.5 text-[10px] font-medium text-delta-reused">
                            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-delta-reused" />
                            {activeStreamsCount}
                          </span>
                        )}
                      </span>
                    )}
                  </NavLink>
                  {isChat && !isCollapsed && (
                    <>
                      <button
                        type="button"
                        aria-expanded={navChatListOpen}
                        aria-label={navChatListOpen ? t("shell.collapseChatHistory") : t("shell.expandChatHistory")}
                        title={navChatListOpen ? t("shell.collapseChatHistory") : t("shell.expandChatHistory")}
                        onClick={() => setNavChatListOpen(!navChatListOpen)}
                        className="inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg text-fg-muted hover:bg-muted hover:text-fg"
                      >
                        {navChatListOpen ? (
                          <ChevronDown className="h-3.5 w-3.5" />
                        ) : (
                          <ChevronRight className="h-3.5 w-3.5" />
                        )}
                      </button>
                      <button
                        type="button"
                        aria-label={t("chat.newChat")}
                        title={t("chat.newChat")}
                        onClick={() => navigate("/chat?new=1")}
                        className="mr-0.5 inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg text-fg-muted hover:bg-muted hover:text-fg"
                      >
                        <Plus className="h-3.5 w-3.5" />
                      </button>
                    </>
                  )}
                </div>
                {isChat && !isCollapsed && navChatListOpen && (
                  <div className="mb-1 ml-3 mt-0.5 space-y-2 border-l border-hairline pl-2">
                    {conversationsLoading ? (
                      <SidebarChatListSkeleton rows={4} />
                    ) : groupedChats.length === 0 ? (
                      <p className="px-2 py-1 text-[11px] text-fg-muted">{t("shell.noChatHistory")}</p>
                    ) : (
                      groupedChats.map((group) => (
                        <div key={group.label} className="space-y-0.5">
                          <p className="px-2 py-0.5 text-[10px] font-medium text-fg-muted">{group.label}</p>
                          {group.items.map((conv) => {
                            const isEditing = renamingId === conv.conversation_id;
                            const active =
                              activeConversationId === conv.conversation_id;
                            return (
                              <div
                                key={conv.conversation_id}
                                className={cn(
                                  "group flex items-center gap-0.5 rounded-lg pr-0.5",
                                  active
                                    ? "bg-muted/90 text-fg"
                                    : "text-fg-secondary hover:bg-muted/60 hover:text-fg",
                                )}
                              >
                                {isEditing ? (
                                  <input
                                    autoFocus
                                    value={renameText}
                                    aria-label={t("chat.rename")}
                                    onChange={(e) => setRenameText(e.target.value)}
                                    onBlur={() => commitChatRename(conv.conversation_id)}
                                    onKeyDown={(e) => {
                                      if (e.key === "Enter") {
                                        e.preventDefault();
                                        (e.target as HTMLInputElement).blur();
                                      } else if (e.key === "Escape") {
                                        skipChatRename.current = true;
                                        (e.target as HTMLInputElement).blur();
                                      }
                                    }}
                                    className="my-0.5 w-full rounded border border-hairline-strong bg-canvas px-2 py-1 text-xs text-fg focus:outline-none"
                                  />
                                ) : (
                                  <>
                                    <Link
                                      to={conversationPath(conv.conversation_id)}
                                      aria-current={active ? "page" : undefined}
                                      title={conv.title}
                                      className="min-w-0 flex-1 cursor-pointer truncate rounded-lg px-2 py-1.5 text-left text-[12px]"
                                    >
                                      {conv.title || t("chat.newChat")}
                                    </Link>
                                    {chatFeatures?.model_purposes?.title && (
                                      <button
                                        type="button"
                                        aria-label={t("chat.regenerateTitle")}
                                        title={t("chat.regenerateTitle")}
                                        disabled={regenerateTitle.isPending}
                                        onClick={() => regenerateTitle.mutate(conv.conversation_id)}
                                        className={cn(
                                          "inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-fg-muted hover:bg-canvas hover:text-fg disabled:opacity-40",
                                          regenerateTitle.isPending && regenerateTitle.variables === conv.conversation_id
                                            ? "opacity-100"
                                            : "md:opacity-0 md:group-hover:opacity-100 md:focus-visible:opacity-100",
                                        )}
                                      >
                                        {regenerateTitle.isPending && regenerateTitle.variables === conv.conversation_id ? (
                                          <Loader2 className="h-3 w-3 animate-spin" />
                                        ) : (
                                          <Sparkles className="h-3 w-3" />
                                        )}
                                      </button>
                                    )}
                                    {!(demoMode && conv.conversation_id === "demo-showcase-conversation") && (
                                      <>
                                        <button
                                          type="button"
                                          aria-label={t("chat.rename")}
                                          title={t("chat.rename")}
                                          onClick={() => {
                                            setRenamingId(conv.conversation_id);
                                            setRenameText(conv.title);
                                          }}
                                          className="inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-fg-muted hover:bg-canvas hover:text-fg md:opacity-0 md:group-hover:opacity-100"
                                        >
                                          <Pencil className="h-3 w-3" />
                                        </button>
                                        <button
                                          type="button"
                                          aria-label={t("chat.deleteChat")}
                                          title={t("chat.deleteChat")}
                                          onClick={() =>
                                            setDeleteChatTarget({
                                              id: conv.conversation_id,
                                              title: conv.title,
                                            })
                                          }
                                          className="inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-fg-muted hover:bg-canvas hover:text-delta-danger md:opacity-0 md:group-hover:opacity-100"
                                        >
                                          <Trash2 className="h-3 w-3" />
                                        </button>
                                      </>
                                    )}
                                  </>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      ))
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </nav>

        {/* Optional PWA Install Pill inside Sidebar when installable */}
        {canInstallPwa && !isCollapsed && (
          <div className="px-2.5 pb-2">
            <button
              type="button"
              onClick={() => void promptInstall()}
              className="flex w-full items-center justify-center gap-2 rounded-xl border border-hairline bg-sidebar/75 px-3 py-2 text-xs font-medium text-fg-secondary hover:border-hairline-strong hover:bg-muted hover:text-fg transition-colors cursor-pointer"
            >
              <Download className="h-3.5 w-3.5 text-delta-shifted" />
              <span>{t("pwa.installApp")}</span>
            </button>
          </div>
        )}

        {/* Bottom-Left Multi-Tenant User Avatar & RBAC Menu */}
        <div className="border-t border-hairline p-2">
          <DropdownMenu.Root>
            <DropdownMenu.Trigger asChild>
              <button
                type="button"
                title={
                  isCollapsed
                    ? currentUser?.username ?? t("shell.localUser")
                    : t("shell.userWorkspaceHint")
                }
                className={cn(
                  "flex w-full items-center gap-2.5 rounded-xl p-1.5 text-left transition-colors hover:bg-muted/70 cursor-pointer",
                  isCollapsed && "justify-center px-0",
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
                {!isCollapsed && (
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

                {showPlatformUsers && (
                  <DropdownMenu.Item
                    onSelect={() => navigate("/settings/users")}
                    className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                  >
                    <Users className="h-3.5 w-3.5 text-fg-muted" />
                    <span>{t("settings.tabUsers")}</span>
                  </DropdownMenu.Item>
                )}

                <DropdownMenu.Item
                  onSelect={() => openTour()}
                  className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                >
                  <Compass className="h-3.5 w-3.5 text-fg-muted" />
                  <span>{t("tour.replay")}</span>
                </DropdownMenu.Item>

                {canInstallPwa && (
                  <DropdownMenu.Item
                    onSelect={() => void promptInstall()}
                    className="flex items-center gap-2 rounded-lg px-2 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                  >
                    <Download className="h-3.5 w-3.5 text-delta-shifted" />
                    <span>{t("pwa.installApp")}</span>
                  </DropdownMenu.Item>
                )}

                <DropdownMenu.Separator className="my-1 h-px bg-hairline" />

                <DropdownMenu.Item
                  onSelect={() => setSignOutOpen(true)}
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

      {/* Right Main Floating Workspace Container (Edge-to-edge on mobile PWA, floating rounded panel on desktop) */}
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden rounded-none border-0 md:rounded-2xl md:border md:border-hairline bg-canvas md:shadow-[0_1px_6px_rgba(0,0,0,0.03)] md:dark:shadow-[0_6px_24px_rgba(0,0,0,0.3)]">
        {/* Top 48px Studio Bar + iOS Safe Area */}
        <header className="shrink-0 border-b border-hairline bg-canvas/85 backdrop-blur-md pt-safe">
          <div className="flex h-12 items-center justify-between gap-1.5 sm:gap-2 px-2.5 sm:px-4">
          <div className="flex items-center gap-1 sm:gap-1.5 text-xs min-w-0">
            <button
              type="button"
              onClick={() => setMobileNavOpen(true)}
              aria-label={t("shell.openMenu")}
              className="inline-flex md:hidden h-9 w-9 shrink-0 items-center justify-center rounded-lg text-fg-secondary hover:bg-muted hover:text-fg transition-colors cursor-pointer"
            >
              <Menu className="h-4 w-4" />
            </button>
            {headerScope === "global" ? (
              <GlobalScopeBadge variant="header" />
            ) : headerScope === "personal" || headerScope === "platform" ? (
              <span className="inline-flex min-w-0 items-center gap-1.5 px-1.5 font-medium text-fg sm:px-2">
                {headerScope === "platform" ? (
                  <BrandLogo className="size-4 shrink-0" />
                ) : currentUser?.avatar_url ? (
                  <img src={currentUser.avatar_url} alt="" className="size-5 shrink-0 rounded-full object-cover" />
                ) : (
                  <span
                    aria-hidden="true"
                    className="flex size-5 shrink-0 items-center justify-center rounded-full text-[10px] font-semibold text-white"
                    style={{ backgroundColor: currentUser?.avatar_color ?? "#27272a" }}
                  >
                    {(currentUser?.username || "?").slice(0, 2).toUpperCase()}
                  </span>
                )}
                <span className="max-w-[32vw] truncate sm:max-w-[180px]">
                  {headerScope === "platform" ? "DeltaRAG" : currentUser?.username ?? t("shell.localUser")}
                </span>
              </span>
            ) : headerScope === "workspace" ? (
              <DropdownMenu.Root>
                <DropdownMenu.Trigger asChild>
                  <button
                    type="button"
                    className="inline-flex h-8 sm:h-7 min-w-0 items-center gap-1.5 rounded-lg border border-transparent px-1.5 sm:px-2 text-fg-secondary hover:border-hairline hover:bg-card hover:text-fg transition-colors cursor-pointer"
                  >
                    <Building2 className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                    <span className="min-w-0 max-w-[32vw] truncate sm:max-w-[180px] font-medium text-fg">
                      {activeTenant?.name ?? t("shell.platformScope")}
                    </span>
                    <ChevronDown className="h-3 w-3 shrink-0 text-fg-muted" />
                  </button>
                </DropdownMenu.Trigger>
                <DropdownMenu.Portal>
                  <DropdownMenu.Content
                    align="start"
                    sideOffset={6}
                    className="popover-anim z-50 w-[min(15rem,calc(100vw-1.5rem))] rounded-xl border border-hairline-strong bg-elevated p-1.5 shadow-xl"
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
                    className="inline-flex h-8 sm:h-7 min-w-0 items-center gap-1.5 rounded-lg border border-transparent px-1.5 sm:px-2 text-fg-secondary hover:border-hairline hover:bg-card hover:text-fg transition-colors cursor-pointer"
                  >
                    <FolderGit2 className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                    <span className="min-w-0 max-w-[32vw] truncate sm:max-w-[160px] font-mono font-medium text-fg">
                      {activeCollection}
                    </span>
                    <ChevronDown className="h-3 w-3 shrink-0 text-fg-muted" />
                  </button>
                </DropdownMenu.Trigger>
                <DropdownMenu.Portal>
                  <DropdownMenu.Content
                    align="start"
                    sideOffset={6}
                    className="popover-anim z-50 w-[min(20rem,calc(100vw-1.5rem))] rounded-xl border border-hairline-strong bg-elevated p-1.5 shadow-xl"
                  >
                    <div className="px-2 py-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                      {t("shell.collections")}
                    </div>
                    <div className="max-h-72 overflow-y-auto space-y-0.5">
                      {collections.map((c) => (
                        <DropdownMenu.Item
                          key={c.collection_id}
                          onSelect={() => setActiveCollection(c.name)}
                          className="flex items-start gap-2 rounded-lg px-2 py-1.5 text-xs text-fg outline-none cursor-pointer data-[highlighted]:bg-muted"
                        >
                          <span className="min-w-0 flex-1">
                            <span className="flex items-center justify-between gap-2">
                              <span className="truncate font-mono">{c.name}</span>
                              <span className="shrink-0 text-[10px] text-fg-muted">
                                {t("shell.docCount", { count: c.document_count })}
                              </span>
                            </span>
                            {c.description ? (
                              <span className="mt-0.5 block truncate text-[10px] text-fg-muted">
                                {c.description}
                              </span>
                            ) : null}
                          </span>
                          {c.name === activeCollection ? (
                            <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-delta-reused" />
                          ) : (
                            <span className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                          )}
                        </DropdownMenu.Item>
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

            <span className="hidden shrink-0 text-fg-muted/50 sm:inline">/</span>
            <span className="sr-only sm:not-sr-only sm:truncate sm:font-medium sm:text-fg">{pageTitle}</span>
          </div>

          <div className="flex shrink-0 items-center gap-1 sm:gap-1.5">
            <Button
              variant="ghost"
              size="icon"
              onClick={() => setCommandOpen(true)}
              aria-label={t("shell.search")}
              title={t("shell.search")}
              className="inline-flex sm:hidden h-8 w-8 rounded-lg"
            >
              <Search className="h-3.5 w-3.5" />
            </Button>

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

            <LocaleSwitcher variant="ghost" />

            <Button
              variant="ghost"
              size="icon"
              onClick={cycleTheme}
              aria-label={themeTooltip}
              title={themeTooltip}
              className="h-8 w-8 sm:h-7 sm:w-7 rounded-lg"
            >
              <ThemeIcon className="h-3.5 w-3.5" />
            </Button>

            {canWrite && (
              <Button
                variant="primary"
                size="sm"
                data-tour="header-upload"
                aria-label={t("shell.uploadDoc")}
                title={t("shell.uploadDoc")}
                onClick={() => openUploadModal()}
                className="h-8 sm:h-7 rounded-lg px-2.5"
              >
                <Upload className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">{t("shell.uploadDoc")}</span>
              </Button>
            )}
          </div>
          </div>
        </header>

        <OfflineBanner />

        {demoMode && (
          <div className="shrink-0 border-b border-delta-reused/25 bg-delta-reused/[0.06] px-3 py-1.5 text-[11.5px] text-fg-secondary">
            <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-2">
              <div className="flex min-w-0 items-center gap-2">
                <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-delta-reused/40 bg-delta-reused/15 px-2 py-0.5 text-[10px] font-semibold tracking-wide text-delta-reused">
                  <Sparkles className="h-2.5 w-2.5" />
                  {t("demo.bannerBadge")}
                </span>
                <span className="truncate text-fg-secondary">
                  {t("demo.bannerText", { hours: demoInfo?.reset_interval_hours ?? 6 })}
                </span>
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => {
                    if (collections.some((c) => c.name === "operations-50p-pdf")) {
                      setActiveCollection("operations-50p-pdf");
                    }
                    navigate("/documents");
                  }}
                  className="cursor-pointer rounded-md border border-hairline bg-card/85 px-2 py-0.5 text-[11px] font-medium text-fg-secondary transition-colors hover:border-hairline-strong hover:text-fg"
                >
                  {t("demo.jumpPdf")}
                </button>
                <button
                  type="button"
                  onClick={() => navigate("/playground")}
                  className="cursor-pointer rounded-md border border-hairline bg-card/85 px-2 py-0.5 text-[11px] font-medium text-fg-secondary transition-colors hover:border-hairline-strong hover:text-fg"
                >
                  {t("demo.jumpTimeTravel")}
                </button>
                <button
                  type="button"
                  onClick={() => navigate("/tree")}
                  className="cursor-pointer rounded-md border border-hairline bg-card/85 px-2 py-0.5 text-[11px] font-medium text-fg-secondary transition-colors hover:border-hairline-strong hover:text-fg"
                >
                  {t("demo.jumpTree")}
                </button>
                <button
                  type="button"
                  onClick={() => navigate("/benchmark")}
                  className="cursor-pointer rounded-md border border-hairline bg-card/85 px-2 py-0.5 text-[11px] font-medium text-fg-secondary transition-colors hover:border-hairline-strong hover:text-fg"
                >
                  {t("demo.jumpBenchmark")}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    if (collections.some((c) => c.name === "operations-50p-pdf")) {
                      setActiveCollection("operations-50p-pdf");
                    }
                    navigate("/documents?atlas=1");
                  }}
                  className="cursor-pointer rounded-md border border-hairline bg-card/85 px-2 py-0.5 text-[11px] font-medium text-fg-secondary transition-colors hover:border-hairline-strong hover:text-fg"
                >
                  {t("demo.jumpAtlas")}
                </button>
                <a
                  href="https://github.com/DeltaRAG-Studio/DeltaRAG"
                  target="_blank"
                  rel="noreferrer"
                  className="rounded-md border border-delta-reused/35 bg-delta-reused/10 px-2 py-0.5 text-[11px] font-medium text-delta-reused transition-colors hover:bg-delta-reused/20"
                >
                  {t("demo.selfHost")} ↗
                </a>
              </div>
            </div>
          </div>
        )}

        {/* Main Scrollable Content */}
        <main className="min-h-0 flex-1 overflow-auto overscroll-y-contain">
          <ErrorBoundary>
            <Suspense fallback={<PageSkeleton />}>
              <Outlet />
            </Suspense>
          </ErrorBoundary>
        </main>

        {/* Native-Style Mobile Bottom Tab Bar (PWA & Touch Ergonomics) */}
        <nav
          aria-label="Mobile Navigation"
          className="md:hidden shrink-0 border-t border-hairline bg-card/95 backdrop-blur-md pb-safe"
        >
          <div
            className="grid items-center px-1 py-1"
            style={{ gridTemplateColumns: `repeat(${navItems.length}, minmax(0, 1fr))` }}
          >
            {navItems.map((item) => {
              const Icon = item.icon;
              const showStreamingDot = item.to === "/chat" && activeStreamsCount > 0;
              return (
                <NavLink
                  key={`mobile-${item.to}`}
                  to={item.to}
                  end={item.exact}
                  data-tour={item.tourId}
                  className={({ isActive }) =>
                    cn(
                      "relative flex flex-col items-center justify-center gap-0.5 rounded-xl py-1.5 px-0.5 text-[10px] font-medium transition-colors",
                      isActive ? "text-fg" : "text-fg-muted hover:text-fg-secondary",
                    )
                  }
                >
                  {({ isActive }) => (
                    <>
                      <span
                        className={cn(
                          "relative flex h-6 w-10 items-center justify-center rounded-full transition-colors",
                          isActive && "bg-muted",
                        )}
                      >
                        <Icon className="h-4 w-4 shrink-0" />
                        {showStreamingDot && (
                          <span className="absolute right-1.5 top-0.5 h-2 w-2 rounded-full bg-delta-reused animate-pulse" />
                        )}
                      </span>
                      <span className="max-w-full truncate leading-tight">
                        {t(item.shortKey)}
                      </span>
                    </>
                  )}
                </NavLink>
              );
            })}
          </div>
        </nav>
      </div>

      {/* Global Modals & Onboarding Tour */}
      <CommandPalette />
      <UploadDocumentModal />
      <OnboardingTour />
      <WhatsNewDialog />
      <UpdateNotesDialog />

      <CreateKnowledgeBaseDialog
        open={newColOpen}
        onOpenChange={setNewColOpen}
        onCreated={(col) => {
          setActiveCollection(col.name);
          qc.invalidateQueries({ queryKey: ["collections"] });
          toast.success(t("shell.colCreated", { name: col.name }));
        }}
      />

      <ConfirmDialog
        open={Boolean(deleteChatTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteChatTarget(null);
        }}
        title={t("chat.confirmDeleteChatTitle")}
        description={t("chat.confirmDeleteChatDesc")}
        preview={deleteChatTarget?.title}
        cancelLabel={t("shell.cancel")}
        confirmLabel={t("chat.confirmDeleteBtn")}
        pending={deleteChatMutation.isPending}
        onConfirm={() => {
          if (deleteChatTarget) deleteChatMutation.mutate(deleteChatTarget.id);
        }}
      />

      <ConfirmDialog
        open={signOutOpen}
        onOpenChange={setSignOutOpen}
        title={t("auth.signOutConfirmTitle")}
        description={t("auth.signOutConfirmDescription")}
        cancelLabel={t("shell.cancel")}
        confirmLabel={t("auth.signOut")}
        pending={signOutMutation.isPending}
        variant="primary"
        onConfirm={() => signOutMutation.mutate()}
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
            {currentUser?.role === "admin" && (
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-fg-secondary">
                  {t("shell.workspacePlanLabel")}
                </label>
                <OptionSelect
                  value={newWsPlan}
                  onValueChange={(next) => setNewWsPlan(next as "personal" | "team" | "enterprise")}
                  options={[
                    { value: "personal", label: "personal" },
                    { value: "team", label: "team" },
                    { value: "enterprise", label: "enterprise" },
                  ]}
                />
              </div>
            )}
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
