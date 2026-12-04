import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Command as CommandIcon,
  FileDiff,
  FolderGit2,
  GitBranch,
  Globe,
  Layers,
  MessageSquare,
  Monitor,
  Moon,
  Plus,
  Search,
  Settings2,
  Sun,
  Upload,
} from "lucide-react";
import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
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
import {
  applyThemeToDom,
  useWorkspaceStore,
  type ThemePreference,
} from "@/stores/workspaceStore";
import { CommandPalette } from "./CommandPalette";
import { UploadDocumentModal } from "./UploadDocumentModal";

const NAV_ITEMS: { to: string; key: MessageKey; icon: typeof Activity; exact: boolean }[] = [
  { to: "/", key: "nav.overview", icon: Activity, exact: true },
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

  const embedProvider = health?.providers.find((p) => p.role === "embedding");

  const pageTitle = (() => {
    if (location.pathname === "/") return t("page.overview");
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
    <div className="flex h-screen w-screen overflow-hidden bg-canvas text-fg">
      {/* Left Precision Sidebar */}
      <aside
        className={cn(
          "flex h-full shrink-0 flex-col border-r border-hairline bg-sidebar transition-[width] duration-200",
          sidebarCollapsed ? "w-[58px]" : "w-[232px]",
        )}
      >
        {/* Brand Row */}
        <div className="flex h-12 items-center justify-between border-b border-hairline px-3">
          <button
            type="button"
            onClick={() => navigate("/")}
            className="flex items-center gap-2 text-left cursor-pointer"
          >
            <div className="flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-accent text-accent-fg font-mono text-xs font-semibold">
              Δ
            </div>
            {!sidebarCollapsed && (
              <span className="text-[14px] font-semibold tracking-tight text-fg">
                DeltaRAG
              </span>
            )}
          </button>
          <button
            type="button"
            onClick={toggleSidebar}
            className="rounded p-1 text-fg-muted hover:bg-muted hover:text-fg cursor-pointer"
            title={sidebarCollapsed ? t("shell.expandSidebar") : t("shell.collapseSidebar")}
          >
            {sidebarCollapsed ? (
              <ChevronRight className="h-3.5 w-3.5" />
            ) : (
              <ChevronLeft className="h-3.5 w-3.5" />
            )}
          </button>
        </div>

        {/* Collection Switcher */}
        {!sidebarCollapsed && (
          <div className="border-b border-hairline p-2.5">
            <DropdownMenu.Root>
              <DropdownMenu.Trigger asChild>
                <button
                  type="button"
                  className="flex w-full items-center justify-between rounded-md border border-hairline bg-card px-2.5 py-1.5 text-xs hover:border-hairline-strong transition-colors cursor-pointer"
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
                  sideOffset={4}
                  className="z-50 w-[210px] rounded-lg border border-hairline-strong bg-elevated p-1 shadow-xl"
                >
                  <div className="px-2 py-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                    {t("shell.collections")}
                  </div>
                  {collections.map((c) => (
                    <DropdownMenu.Item
                      key={c.collection_id}
                      onSelect={() => setActiveCollection(c.name)}
                      className="flex items-center justify-between rounded-md px-2 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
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
                    className="flex items-center gap-1.5 rounded-md px-2 py-1.5 text-xs font-medium text-fg-secondary outline-none hover:bg-muted hover:text-fg cursor-pointer"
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
        <nav className="flex-1 space-y-0.5 overflow-y-auto p-2">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const label = t(item.key);
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.exact}
                title={sidebarCollapsed ? label : undefined}
                className={({ isActive }) =>
                  cn(
                    "flex items-center gap-2.5 rounded-md px-2.5 py-1.5 text-[13px] font-medium transition-colors",
                    isActive
                      ? "bg-card text-fg border border-hairline shadow-2xs"
                      : "text-fg-secondary hover:bg-muted/60 hover:text-fg border border-transparent",
                    sidebarCollapsed && "justify-center px-0",
                  )
                }
              >
                <Icon className="h-4 w-4 shrink-0" />
                {!sidebarCollapsed && <span className="truncate">{label}</span>}
              </NavLink>
            );
          })}
        </nav>
      </aside>

      {/* Right Main Area */}
      <div className="flex min-w-0 flex-1 flex-col">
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
              className="hidden sm:flex h-7 items-center gap-2 rounded-md border border-hairline bg-card px-2.5 text-xs text-fg-muted hover:border-hairline-strong hover:text-fg transition-colors cursor-pointer"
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
              className="h-7 px-2 text-[11px] font-medium"
            >
              <Globe className="h-3.5 w-3.5" />
              <span>{locale === "zh" ? "中文" : "EN"}</span>
            </Button>

            <Button
              variant="ghost"
              size="icon"
              onClick={cycleTheme}
              title={themeTooltip}
              className="h-7 w-7"
            >
              <ThemeIcon className="h-3.5 w-3.5" />
            </Button>

            <Button variant="primary" size="sm" onClick={() => openUploadModal()}>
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
        <DialogContent className="max-w-md">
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
