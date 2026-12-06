import { conversationPath } from "@/lib/chatRoutes";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Command } from "cmdk";
import {
  Activity,
  Download,
  FileDiff,
  FileText,
  GitBranch,
  Globe,
  Library,
  MessageSquare,
  Monitor,
  Moon,
  Search,
  Settings2,
  Sparkles,
  Sun,
  Upload,
  Users,
} from "lucide-react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import { useI18n } from "@/i18n";
import { useAuthStore } from "@/stores/authStore";
import { usePwaStore } from "@/stores/pwaStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";

export function CommandPalette() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { setLocale, t } = useI18n();
  const {
    activeCollection,
    commandOpen,
    setCommandOpen,
    setTheme,
    openUploadModal,
  } = useWorkspaceStore();
  const isStandalone = usePwaStore((s) => s.isStandalone);
  const deferredPrompt = usePwaStore((s) => s.deferredPrompt);
  const isIosSafari = usePwaStore((s) => s.isIosSafari);
  const promptInstall = usePwaStore((s) => s.promptInstall);
  const canInstallPwa = !isStandalone && (Boolean(deferredPrompt) || isIosSafari);
  const activeTenantId = useAuthStore((s) => s.activeTenant?.tenant_id ?? "default");
  const currentUserId = useAuthStore((s) => s.currentUser?.user_id);
  const peopleEnabled = useAuthStore((s) => s.currentUser?.people_enabled !== false);

  const { data: docs = [] } = useQuery({
    queryKey: ["documents", activeCollection],
    queryFn: () => api.listDocuments(activeCollection),
    enabled: commandOpen,
  });

  const { data: conversations = [] } = useQuery({
    queryKey: ["chat-conversations", activeTenantId, currentUserId],
    queryFn: api.listConversations,
    enabled: commandOpen,
  });

  const go = (path: string) => {
    setCommandOpen(false);
    navigate(path);
  };

  const handleSeedDemo = () => {
    setCommandOpen(false);
    toast.promise(api.seedDemo(activeCollection), {
      loading: t("cmd.seeding"),
      success: (receipts) => {
        qc.invalidateQueries({ queryKey: ["collections"] });
        qc.invalidateQueries({ queryKey: ["documents", activeCollection] });
        qc.invalidateQueries({ queryKey: ["commits", activeCollection] });
        return t("cmd.seeded", { count: receipts.length });
      },
      error: (err: Error) => err.message,
    });
  };

  return (
    <DialogPrimitive.Root open={commandOpen} onOpenChange={setCommandOpen}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="dialog-overlay-anim fixed inset-0 z-50 bg-black/45 backdrop-blur-[2px]" />
        <DialogPrimitive.Content className="dialog-content-anim fixed left-1/2 top-[12%] sm:top-[38%] z-50 w-[calc(100vw-1.5rem)] max-w-lg -translate-x-1/2 sm:-translate-y-1/2 overflow-hidden rounded-xl border border-hairline-strong bg-elevated shadow-2xl focus:outline-none">
          <DialogPrimitive.Title className="sr-only">Command Palette</DialogPrimitive.Title>
          <Command className="flex flex-col">
          <div className="flex items-center border-b border-hairline px-3">
            <Search className="mr-2 h-4 w-4 shrink-0 text-fg-muted" />
            <Command.Input
              autoFocus
              placeholder={t("cmd.placeholder")}
              className="h-11 w-full bg-transparent text-base sm:text-[13px] text-fg placeholder:text-fg-muted focus:outline-none"
            />
            <kbd className="hidden sm:inline rounded border border-hairline bg-sidebar px-1.5 py-0.5 font-mono text-[10px] text-fg-muted">
              ESC
            </kbd>
          </div>

          <Command.List className="max-h-[min(340px,56dvh)] overflow-y-auto p-1.5 text-xs">
            <Command.Empty className="py-8 text-center text-fg-muted">
              {t("cmd.empty")}
            </Command.Empty>

            <Command.Group
              heading={t("cmd.nav")}
              className="px-1.5 py-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted"
            >
              <Command.Item
                onSelect={() => go("/overview")}
                className="flex items-center gap-2 rounded-md px-2 py-2 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
              >
                <Activity className="h-3.5 w-3.5 text-fg-muted" />
                {t("page.overview")}
              </Command.Item>
              <Command.Item
                onSelect={() => go("/kb")}
                className="flex items-center gap-2 rounded-md px-2 py-2 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
              >
                <Library className="h-3.5 w-3.5 text-fg-muted" />
                {t("page.kb")}
              </Command.Item>
              {peopleEnabled && (
                <Command.Item
                  onSelect={() => go("/people")}
                  className="flex items-center gap-2 rounded-md px-2 py-2 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
                >
                  <Users className="h-3.5 w-3.5 text-fg-muted" />
                  {t("page.people")}
                </Command.Item>
              )}
              <Command.Item
                onSelect={() => go("/documents")}
                className="flex items-center gap-2 rounded-md px-2 py-2 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
              >
                <FileDiff className="h-3.5 w-3.5 text-fg-muted" />
                {t("page.documents")}
              </Command.Item>
              <Command.Item
                onSelect={() => go("/playground")}
                className="flex items-center gap-2 rounded-md px-2 py-2 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
              >
                <Search className="h-3.5 w-3.5 text-fg-muted" />
                {t("page.playground")}
              </Command.Item>
              <Command.Item
                onSelect={() => go("/tree")}
                className="flex items-center gap-2 rounded-md px-2 py-2 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
              >
                <GitBranch className="h-3.5 w-3.5 text-fg-muted" />
                {t("page.tree")}
              </Command.Item>
              <Command.Item
                onSelect={() => go("/settings")}
                className="flex items-center gap-2 rounded-md px-2 py-2 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
              >
                <Settings2 className="h-3.5 w-3.5 text-fg-muted" />
                {t("page.settings")}
              </Command.Item>
              <Command.Item
                onSelect={() => go("/chat")}
                className="flex items-center gap-2 rounded-md px-2 py-2 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
              >
                <MessageSquare className="h-3.5 w-3.5 text-fg-muted" />
                {t("page.chat")}
              </Command.Item>
            </Command.Group>

            {conversations.length > 0 && (
              <Command.Group
                heading={t("cmd.conversations")}
                className="mt-1 px-1.5 py-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted"
              >
                {conversations.map((conv) => (
                  <Command.Item
                    key={conv.conversation_id}
                    value={`${conv.title} ${conv.conversation_id}`}
                    onSelect={() => go(conversationPath(conv.conversation_id))}
                    className="flex items-center gap-2 rounded-md px-2 py-2 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
                  >
                    <MessageSquare className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                    <span className="truncate">{conv.title || t("chat.newChat")}</span>
                  </Command.Item>
                ))}
              </Command.Group>
            )}

            {docs.length > 0 && (
              <Command.Group
                heading={t("cmd.docsIn", { collection: activeCollection })}
                className="mt-1 px-1.5 py-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted"
              >
                {docs.map((doc) => (
                  <Command.Item
                    key={doc.lineage_id}
                    value={`${doc.title} ${doc.external_id}`}
                    onSelect={() => go(`/diff/${doc.lineage_id}`)}
                    className="flex items-center justify-between rounded-md px-2 py-2 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
                  >
                    <span className="flex items-center gap-2 truncate">
                      <FileText className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                      <span className="truncate">{doc.title}</span>
                    </span>
                    <span className="font-mono text-[11px] text-fg-muted">
                      v{doc.current_version}
                    </span>
                  </Command.Item>
                ))}
              </Command.Group>
            )}

            <Command.Group
              heading={t("cmd.actions")}
              className="mt-1 px-1.5 py-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted"
            >
              <Command.Item
                onSelect={() => {
                  setCommandOpen(false);
                  openUploadModal();
                }}
                className="flex items-center gap-2 rounded-md px-2 py-2 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
              >
                <Upload className="h-3.5 w-3.5 text-fg-muted" />
                {t("cmd.uploadDoc")}
              </Command.Item>
              <Command.Item
                onSelect={handleSeedDemo}
                className="flex items-center gap-2 rounded-md px-2 py-2 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
              >
                <Sparkles className="h-3.5 w-3.5 text-delta-inserted" />
                {t("cmd.loadDemo")}
              </Command.Item>
              {canInstallPwa && (
                <Command.Item
                  onSelect={() => {
                    setCommandOpen(false);
                    void promptInstall();
                  }}
                  className="flex items-center gap-2 rounded-md px-2 py-2 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
                >
                  <Download className="h-3.5 w-3.5 text-delta-shifted" />
                  {t("pwa.installApp")}
                </Command.Item>
              )}
            </Command.Group>

            <Command.Group
              heading={t("cmd.appearance")}
              className="mt-1 px-1.5 py-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted"
            >
              <Command.Item
                onSelect={() => {
                  setTheme("system");
                  setCommandOpen(false);
                }}
                className="flex items-center gap-2 rounded-md px-2 py-1.5 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
              >
                <Monitor className="h-3.5 w-3.5 text-fg-muted" />
                {t("cmd.themeSystem")}
              </Command.Item>
              <Command.Item
                onSelect={() => {
                  setTheme("light");
                  setCommandOpen(false);
                }}
                className="flex items-center gap-2 rounded-md px-2 py-1.5 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
              >
                <Sun className="h-3.5 w-3.5 text-fg-muted" />
                {t("cmd.themeLight")}
              </Command.Item>
              <Command.Item
                onSelect={() => {
                  setTheme("dark");
                  setCommandOpen(false);
                }}
                className="flex items-center gap-2 rounded-md px-2 py-1.5 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
              >
                <Moon className="h-3.5 w-3.5 text-fg-muted" />
                {t("cmd.themeDark")}
              </Command.Item>
              <Command.Item
                onSelect={() => {
                  setLocale("zh");
                  setCommandOpen(false);
                }}
                className="flex items-center gap-2 rounded-md px-2 py-1.5 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
              >
                <Globe className="h-3.5 w-3.5 text-fg-muted" />
                {t("cmd.langZh")}
              </Command.Item>
              <Command.Item
                onSelect={() => {
                  setLocale("en");
                  setCommandOpen(false);
                }}
                className="flex items-center gap-2 rounded-md px-2 py-1.5 text-[13px] text-fg aria-selected:bg-muted cursor-pointer"
              >
                <Globe className="h-3.5 w-3.5 text-fg-muted" />
                {t("cmd.langEn")}
              </Command.Item>
            </Command.Group>
          </Command.List>
        </Command>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
