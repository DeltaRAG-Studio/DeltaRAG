import { MessageSquare, PanelLeftClose, Pencil, Plus, Trash2, X } from "lucide-react";
import { useMemo, useState } from "react";
import type { ChatConversation } from "@/api/types";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { useChatStreamStore } from "@/stores/chatStreamStore";

function groupConversationsByTime(
  conversations: ChatConversation[],
  labels: { today: string; prev7: string; earlier: string },
): { label: string; items: ChatConversation[] }[] {
  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const sevenDaysAgo = startOfToday - 7 * 86_400_000;

  const today: ChatConversation[] = [];
  const prev7: ChatConversation[] = [];
  const earlier: ChatConversation[] = [];

  for (const conv of conversations) {
    const ts = Date.parse(conv.updated_at || conv.created_at || "");
    if (!Number.isNaN(ts) && ts >= startOfToday) {
      today.push(conv);
    } else if (!Number.isNaN(ts) && ts >= sevenDaysAgo) {
      prev7.push(conv);
    } else {
      earlier.push(conv);
    }
  }

  return [
    { label: labels.today, items: today },
    { label: labels.prev7, items: prev7 },
    { label: labels.earlier, items: earlier },
  ].filter((g) => g.items.length > 0);
}

interface ConversationSidebarProps {
  open: boolean;
  mobileOpen: boolean;
  conversations: ChatConversation[];
  activeConvId: string | null;
  creating: boolean;
  isStreaming: boolean;
  onCloseDesktop: () => void;
  onCloseMobile: () => void;
  onNewChat: () => void;
  onSelectConversation: (id: string) => void;
  onRenameConversation: (id: string, title: string) => void;
  onDeleteRequest: (id: string, title: string) => void;
}

export function ConversationSidebar({
  open,
  mobileOpen,
  conversations,
  activeConvId,
  creating,
  isStreaming,
  onCloseDesktop,
  onCloseMobile,
  onNewChat,
  onSelectConversation,
  onRenameConversation,
  onDeleteRequest,
}: ConversationSidebarProps) {
  const { t } = useI18n();
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameText, setRenameText] = useState("");

  // Subscribe only to the set of streaming conversation IDs (not every token delta)
  const streamingIdsKey = useChatStreamStore((s) =>
    Object.values(s.streams)
      .filter((st) => st.isStreaming)
      .map((st) => st.conversationId)
      .sort()
      .join(","),
  );
  const streamingSet = useMemo(
    () => new Set(streamingIdsKey ? streamingIdsKey.split(",") : []),
    [streamingIdsKey],
  );

  const groupedConversations = useMemo(
    () =>
      groupConversationsByTime(conversations, {
        today: t("chat.today"),
        prev7: t("chat.prev7Days"),
        earlier: t("chat.earlier"),
      }),
    [conversations, t],
  );

  const listContent = (isMobile: boolean) => (
    <>
      <div
        className={cn(
          "flex shrink-0 items-center justify-between gap-2 px-3 pt-3 pb-2",
          isMobile ? "w-full" : "w-[244px]",
        )}
      >
        <button
          type="button"
          onClick={() => {
            onNewChat();
            if (isMobile) onCloseMobile();
          }}
          disabled={creating || isStreaming}
          className="flex flex-1 h-9 sm:h-8 items-center justify-center gap-1.5 rounded-lg border border-hairline bg-canvas px-3 text-xs font-medium text-fg hover:border-hairline-strong hover:bg-muted/60 transition-colors cursor-pointer disabled:opacity-50"
        >
          <Plus className="h-3.5 w-3.5" />
          <span>{t("chat.newChat")}</span>
        </button>
        <button
          type="button"
          onClick={isMobile ? onCloseMobile : onCloseDesktop}
          aria-label={t("chat.toggleHistory")}
          title={t("chat.toggleHistory")}
          className="flex h-9 w-9 sm:h-8 sm:w-8 shrink-0 items-center justify-center rounded-lg text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
        >
          {isMobile ? <X className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
        </button>
      </div>

      <div
        className={cn(
          "flex-1 overflow-y-auto px-2 pb-3 space-y-3",
          isMobile ? "w-full" : "w-[244px]",
        )}
      >
        {conversations.length === 0 ? (
          <div className="px-3 py-10 text-center text-[11.5px] text-fg-muted">
            {t("chat.noConversations")}
          </div>
        ) : (
          groupedConversations.map((group) => (
            <div key={group.label} className="space-y-0.5">
              <div className="sticky top-0 z-10 bg-sidebar/90 px-2.5 py-1 text-[10.5px] font-medium text-fg-muted backdrop-blur-xs">
                {group.label}
              </div>
              {group.items.map((conv) => {
                const active = conv.conversation_id === activeConvId;
                const isEditing = renamingId === conv.conversation_id;
                return (
                  <div
                    key={conv.conversation_id}
                    onClick={() => {
                      onSelectConversation(conv.conversation_id);
                      if (isMobile) onCloseMobile();
                    }}
                    className={cn(
                      "group flex items-center justify-between gap-1 rounded-lg px-2.5 py-2 text-[12.5px] transition-colors cursor-pointer",
                      active
                        ? "bg-muted/90 font-medium text-fg"
                        : "text-fg-secondary hover:bg-muted/50 hover:text-fg",
                    )}
                  >
                    {isEditing ? (
                      <input
                        autoFocus
                        value={renameText}
                        onChange={(e) => setRenameText(e.target.value)}
                        onClick={(e) => e.stopPropagation()}
                        onBlur={() => {
                          if (renameText.trim()) {
                            onRenameConversation(conv.conversation_id, renameText.trim());
                          }
                          setRenamingId(null);
                        }}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" && renameText.trim()) {
                            onRenameConversation(conv.conversation_id, renameText.trim());
                            setRenamingId(null);
                          } else if (e.key === "Escape") {
                            setRenamingId(null);
                          }
                        }}
                        className="w-full rounded border border-hairline-strong bg-canvas px-2 py-0.5 text-xs text-fg focus:outline-none"
                      />
                    ) : (
                      <>
                        <div className="flex items-center gap-2 min-w-0">
                          {streamingSet.has(conv.conversation_id) ? (
                            <span className="h-2 w-2 shrink-0 rounded-full bg-delta-reused animate-pulse" />
                          ) : (
                            <MessageSquare className="h-3.5 w-3.5 shrink-0 text-fg-muted/80" />
                          )}
                          <span className="truncate">{conv.title}</span>
                        </div>
                        <div className="flex shrink-0 items-center gap-0.5 opacity-100 md:opacity-0 md:group-hover:opacity-100 transition-opacity">
                          <button
                            type="button"
                            aria-label="Rename conversation"
                            onClick={(e) => {
                              e.stopPropagation();
                              setRenamingId(conv.conversation_id);
                              setRenameText(conv.title);
                            }}
                            className="rounded p-1.5 md:p-1 text-fg-muted hover:bg-canvas hover:text-fg cursor-pointer"
                          >
                            <Pencil className="h-3 w-3" />
                          </button>
                          <button
                            type="button"
                            aria-label={t("chat.deleteChat")}
                            title={t("chat.deleteChat")}
                            onClick={(e) => {
                              e.stopPropagation();
                              onDeleteRequest(conv.conversation_id, conv.title);
                            }}
                            className="rounded p-1.5 md:p-1 text-fg-muted hover:bg-canvas hover:text-delta-danger cursor-pointer"
                          >
                            <Trash2 className="h-3 w-3" />
                          </button>
                        </div>
                      </>
                    )}
                  </div>
                );
              })}
            </div>
          ))
        )}
      </div>
    </>
  );

  return (
    <>
      {/* Desktop Collapsible Drawer */}
      <aside
        aria-hidden={!open}
        className={cn(
          "hidden md:flex shrink-0 flex-col bg-sidebar/35 overflow-hidden transition-[width,opacity] duration-200 ease-out",
          open
            ? "w-[244px] border-r border-hairline opacity-100"
            : "w-0 border-r-0 opacity-0 pointer-events-none",
        )}
      >
        {listContent(false)}
      </aside>

      {/* Mobile Slide-Over History Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-40 flex md:hidden">
          <div
            className="fixed inset-0 bg-black/45 backdrop-blur-[2px]"
            onClick={onCloseMobile}
          />
          <aside className="relative z-10 flex h-full w-[min(280px,84vw)] flex-col border-r border-hairline bg-card pt-safe pb-safe shadow-2xl">
            {listContent(true)}
          </aside>
        </div>
      )}
    </>
  );
}
