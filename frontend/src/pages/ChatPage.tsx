import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowDown,
  ArrowUp,
  Brain,
  Check,
  CheckCircle2,
  ChevronDown,
  Copy,
  Cpu,
  Database,
  ExternalLink,
  FileText,
  Globe,
  ListTree,
  Loader2,
  MessageSquare,
  PanelLeftClose,
  PanelLeftOpen,
  Paperclip,
  Pencil,
  Plus,
  RotateCcw,
  Search,
  Sparkles,
  Square,
  Trash2,
  Upload,
  Wrench,
  X,
  XCircle,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import type {
  ChatConversation,
  ChatToolCallRecord,
  ReasoningEffort,
} from "@/api/types";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import {
  Badge,
  Button,
  Collapsible,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Input,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn, formatMs } from "@/lib/utils";
import { useChatStreamStore } from "@/stores/chatStreamStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";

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

/**
 * DeepSeek `ReplyArea`-inspired Thinking + MCP Tool Call Timeline:
 * - Shimmer header with live elapsed seconds during thinking
 * - Left dot + vertical line rail connecting reasoning trace & tool steps
 */
function ReplyTimeline({
  thinking,
  toolCalls,
  isThinkingLive,
  isStreaming,
  elapsedSec,
}: {
  thinking: string;
  toolCalls: ChatToolCallRecord[];
  isThinkingLive: boolean;
  isStreaming: boolean;
  elapsedSec: number;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(true);
  const [expandedTools, setExpandedTools] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (isThinkingLive) setOpen(true);
  }, [isThinkingLive]);

  const hasThinking = Boolean(thinking);
  const hasTools = toolCalls.length > 0;
  if (!hasThinking && !hasTools) return null;

  const titleLabel = isThinkingLive
    ? elapsedSec > 0
      ? t("chat.thinkingElapsed", { sec: elapsedSec })
      : t("chat.thinkingLive")
    : elapsedSec > 0
      ? t("chat.thoughtFor", { sec: elapsedSec })
      : t("chat.thinkingProcess");

  return (
    <div className="mb-3 space-y-2">
      {/* DeepSeek-style collapsible thinking header */}
      {hasThinking && (
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          className="group inline-flex items-center gap-1.5 rounded-full bg-muted/60 px-3 py-1 text-xs text-fg-secondary hover:bg-muted hover:text-fg transition-colors cursor-pointer"
        >
          <Brain className={cn("h-3.5 w-3.5 text-fg-muted", isThinkingLive && "animate-pulse")} />
          <span className={cn("font-medium", isThinkingLive && "thinking-shimmer")}>
            {titleLabel}
          </span>
          <ChevronDown
            className={cn(
              "h-3.5 w-3.5 text-fg-muted transition-transform duration-200",
              !open && "-rotate-90",
            )}
          />
        </button>
      )}

      {/* Vertical Timeline Steps (Thinking + Tool Calls) with Smooth Collapse */}
      <div className="relative space-y-2 pl-4 before:absolute before:left-[5px] before:top-2 before:bottom-2 before:w-px before:bg-hairline-strong/70">
        {hasThinking && (
          <Collapsible open={open}>
            <div className="relative pb-1">
              <span
                className={cn(
                  "absolute -left-[15px] top-1.5 h-2 w-2 rounded-full border-2 border-canvas",
                  isThinkingLive ? "bg-fg animate-pulse" : "bg-fg-muted/70",
                )}
              />
              <div className="max-h-64 overflow-y-auto rounded-lg bg-sidebar/55 px-3 py-2 text-[12.5px] leading-relaxed text-fg-muted whitespace-pre-wrap">
                {thinking}
              </div>
            </div>
          </Collapsible>
        )}

        {toolCalls.map((tool) => {
          const expanded = Boolean(expandedTools[tool.id]);
          const hits = Array.isArray(tool.result?.hits)
            ? (tool.result?.hits as Array<Record<string, unknown>>)
            : [];
          const webResults = Array.isArray(tool.result?.results)
            ? (tool.result?.results as Array<Record<string, unknown>>)
            : [];
          const summary =
            typeof tool.result?.summary === "string"
              ? tool.result.summary
              : typeof tool.result?.error === "string"
                ? tool.result.error
                : "";

          return (
            <div key={tool.id} className="relative">
              <span
                className={cn(
                  "absolute -left-[15px] top-2.5 h-2 w-2 rounded-full border-2 border-canvas",
                  tool.status === "running"
                    ? "bg-delta-shifted animate-pulse"
                    : tool.status === "error"
                      ? "bg-delta-danger"
                      : "bg-delta-reused",
                )}
              />
              <div className="overflow-hidden rounded-lg bg-sidebar/55 transition-colors">
                <button
                  type="button"
                  onClick={() =>
                    setExpandedTools((prev) => ({ ...prev, [tool.id]: !prev[tool.id] }))
                  }
                  className="flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-[11.5px] hover:bg-muted/60 transition-colors cursor-pointer"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    {tool.status === "running" && isStreaming ? (
                      <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-delta-shifted" />
                    ) : tool.status === "error" ? (
                      <XCircle className="h-3.5 w-3.5 shrink-0 text-delta-danger" />
                    ) : (
                      <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-delta-reused" />
                    )}
                    <span className="font-mono text-[11px] font-medium text-fg">
                      {tool.status === "running" && isStreaming
                        ? t("chat.toolRunning", { name: tool.name })
                        : tool.status === "error"
                          ? t("chat.toolError", { name: tool.name })
                          : t("chat.toolDone", { name: tool.name })}
                    </span>
                    {summary && (
                      <span className="truncate text-[11px] text-fg-muted">· {summary}</span>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {tool.latency_ms != null && tool.status !== "running" && (
                      <span className="font-mono text-[10px] text-fg-muted">
                        {formatMs(tool.latency_ms)}
                      </span>
                    )}
                    <ChevronDown
                      className={cn(
                        "h-3.5 w-3.5 text-fg-muted transition-transform duration-200",
                        !expanded && "-rotate-90",
                      )}
                    />
                  </div>
                </button>

                <Collapsible open={expanded}>
                  <div className="space-y-2 border-t border-hairline/70 px-3 py-2.5 text-[11px]">
                    <div className="font-mono text-[10.5px] text-fg-muted break-all">
                      {JSON.stringify(tool.arguments)}
                    </div>
                    {hits.length > 0 ? (
                      <div className="space-y-1.5">
                        {hits.slice(0, 5).map((h, idx) => (
                          <div
                            key={idx}
                            className="rounded-md bg-canvas/80 px-2.5 py-2 space-y-1"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="font-medium text-fg truncate">
                                {String(h.doc_title ?? "")}
                              </span>
                              <span className="shrink-0 font-mono text-[10px] text-fg-muted">
                                v{String(h.version ?? 1)}
                              </span>
                            </div>
                            {typeof h.blob_uri === "string" && h.blob_uri && (
                              <img
                                src={`/${h.blob_uri}`}
                                alt="Retrieved visual"
                                className="max-h-24 rounded border border-hairline object-contain"
                              />
                            )}
                            <p className="line-clamp-2 text-fg-secondary">
                              {String(h.text ?? "")}
                            </p>
                          </div>
                        ))}
                      </div>
                    ) : webResults.length > 0 ? (
                      <div className="space-y-1.5">
                        {webResults.slice(0, 5).map((r, idx) => (
                          <a
                            key={idx}
                            href={String(r.url ?? "#")}
                            target="_blank"
                            rel="noreferrer"
                            className="block rounded-md bg-canvas/80 px-2.5 py-2 hover:bg-muted/70 transition-colors space-y-0.5"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="font-medium text-fg truncate">
                                {String(r.title ?? r.url ?? "")}
                              </span>
                              <ExternalLink className="h-3 w-3 shrink-0 text-fg-muted" />
                            </div>
                            <p className="line-clamp-2 text-fg-secondary">
                              {String(r.snippet ?? "")}
                            </p>
                          </a>
                        ))}
                      </div>
                    ) : tool.result ? (
                      <pre className="max-h-40 overflow-auto rounded-md bg-canvas/80 p-2 font-mono text-[10.5px] text-fg-secondary">
                        {JSON.stringify(tool.result, null, 2)}
                      </pre>
                    ) : null}
                  </div>
                </Collapsible>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** DeepSeek-style assistant bottom action strip (Copy Markdown + Regenerate + Delete). */
function AssistantActions({
  content,
  canRegenerate,
  onRegenerate,
  onDelete,
}: {
  content: string;
  canRegenerate: boolean;
  onRegenerate: () => void;
  onDelete?: () => void;
}) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);

  const handleCopy = () => {
    navigator.clipboard.writeText(content);
    setCopied(true);
    setTimeout(() => setCopied(false), 1400);
  };

  return (
    <div className="mt-2 flex items-center gap-1 text-fg-muted">
      <button
        type="button"
        onClick={handleCopy}
        title={t("chat.copyReply")}
        className="inline-flex h-7 items-center gap-1 rounded-lg px-2 text-[11px] hover:bg-muted hover:text-fg transition-colors cursor-pointer"
      >
        {copied ? (
          <Check className="h-3.5 w-3.5 text-delta-reused" />
        ) : (
          <Copy className="h-3.5 w-3.5" />
        )}
        <span>{copied ? t("chat.copied") : t("chat.copyCode")}</span>
      </button>
      {canRegenerate && (
        <button
          type="button"
          onClick={onRegenerate}
          title={t("chat.regenerate")}
          className="inline-flex h-7 items-center gap-1 rounded-lg px-2 text-[11px] hover:bg-muted hover:text-fg transition-colors cursor-pointer"
        >
          <RotateCcw className="h-3.5 w-3.5" />
          <span>{t("chat.regenerate")}</span>
        </button>
      )}
      {onDelete && (
        <button
          type="button"
          onClick={onDelete}
          title={t("chat.deleteMessage")}
          className="inline-flex h-7 items-center gap-1 rounded-lg px-2 text-[11px] hover:bg-muted hover:text-delta-danger transition-colors cursor-pointer"
        >
          <Trash2 className="h-3.5 w-3.5" />
          <span>{t("chat.deleteMessage")}</span>
        </button>
      )}
    </div>
  );
}

export function ChatPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const qc = useQueryClient();
  const { locale, t } = useI18n();
  const {
    activeCollection,
    chatHistoryOpen: historyOpen,
    setChatHistoryOpen: setHistoryOpen,
    chatJumpRailOpen: showJumpRail,
    setChatJumpRailOpen: setShowJumpRail,
  } = useWorkspaceStore();

  const streams = useChatStreamStore((s) => s.streams);
  const startStream = useChatStreamStore((s) => s.startStream);
  const stopStream = useChatStreamStore((s) => s.stopStream);
  const clearCompletedStream = useChatStreamStore((s) => s.clearCompletedStream);

  const [activeConvId, setActiveConvId] = useState<string | null>(
    () => searchParams.get("conv") || null,
  );
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameText, setRenameText] = useState("");

  const [input, setInput] = useState("");
  const [selectedModel, setSelectedModel] = useState("");
  const [reasoningEffort, setReasoningEffort] = useState<ReasoningEffort>("medium");
  const [enabledTools, setEnabledTools] = useState<string[]>([
    "search_latest",
    "list_documents",
    "time_travel_search",
    "compare_versions",
    "browse_doc_tree",
  ]);
  const [enabledSkills, setEnabledSkills] = useState<string[]>([
    "kb_researcher",
    "diagram_architect",
  ]);
  const [attachedFiles, setAttachedFiles] = useState<File[]>([]);
  const [saveToKb, setSaveToKb] = useState(false);
  const [isDragging, setIsDragging] = useState(false);
  const [showScrollBtn, setShowScrollBtn] = useState(false);

  // Unified Tools & Skills Modal + Multi-KB / Selected-Files Search Scope Modal
  const [toolsModalOpen, setToolsModalOpen] = useState(false);
  const [toolsSearch, setToolsSearch] = useState("");
  const [toolsCategory, setToolsCategory] = useState<
    "all" | "builtin_mcp" | "web_search" | "external_mcp" | "skills"
  >("all");

  const [scopeModalOpen, setScopeModalOpen] = useState(false);
  const [selectedCollections, setSelectedCollections] = useState<string[]>([activeCollection]);
  const [scopeCustomized, setScopeCustomized] = useState(false);
  const [selectedLineageIds, setSelectedLineageIds] = useState<string[]>([]);
  const [scopeFileFilter, setScopeFileFilter] = useState("");

  const [deleteConfirm, setDeleteConfirm] = useState<{
    kind: "conversation" | "message";
    id: string;
    preview: string;
  } | null>(null);
  const [tickSec, setTickSec] = useState(0);
  const toolsSyncedRef = useRef(false);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const viewportRef = useRef<HTMLDivElement>(null);
  const scrollBottomRef = useRef<HTMLDivElement>(null);
  const messageRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const dragDepthRef = useRef(0);

  const activeStream = activeConvId ? streams[activeConvId] : undefined;
  const isStreaming = Boolean(activeStream?.isStreaming);

  // Sync ?conv= deep-link parameter from background completion toast click
  useEffect(() => {
    const convParam = searchParams.get("conv");
    if (convParam) {
      setActiveConvId(convParam);
      setSearchParams({}, { replace: true });
    }
  }, [searchParams, setSearchParams]);

  // Preview object URLs for attached images (cleaned up automatically)
  const attachmentPreviews = useMemo(
    () =>
      attachedFiles.map((f) => ({
        file: f,
        isImage: f.type.startsWith("image/"),
        url: f.type.startsWith("image/") ? URL.createObjectURL(f) : null,
      })),
    [attachedFiles],
  );

  useEffect(() => {
    return () => {
      for (const p of attachmentPreviews) {
        if (p.url) URL.revokeObjectURL(p.url);
      }
    };
  }, [attachmentPreviews]);

  const { data: chatMeta } = useQuery({
    queryKey: ["chat-meta"],
    queryFn: api.getChatMeta,
  });

  const { data: allCollections = [] } = useQuery({
    queryKey: ["collections"],
    queryFn: api.listCollections,
  });

  // Keep default scope synced with activeCollection unless user explicitly customized multi-KB scope
  useEffect(() => {
    if (!scopeCustomized) {
      setSelectedCollections([activeCollection]);
      setSelectedLineageIds([]);
    }
  }, [activeCollection, scopeCustomized]);

  const effectiveCollections = useMemo(
    () => (selectedCollections.length > 0 ? selectedCollections : [activeCollection]),
    [selectedCollections, activeCollection],
  );

  const { data: scopedDocuments = [] } = useQuery({
    queryKey: ["chat-scope-docs", effectiveCollections.join(",")],
    queryFn: async () => {
      const lists = await Promise.all(
        effectiveCollections.map(async (col) => {
          try {
            const docs = await api.listDocuments(col);
            return docs.map((d) => ({ ...d, _collection: col }));
          } catch {
            return [];
          }
        }),
      );
      return lists.flat();
    },
    enabled: scopeModalOpen || selectedLineageIds.length > 0,
  });

  const { data: conversations = [] } = useQuery({
    queryKey: ["chat-conversations"],
    queryFn: api.listConversations,
  });

  const { data: fetchedMessages = [] } = useQuery({
    queryKey: ["chat-messages", activeConvId],
    queryFn: () => api.listChatMessages(activeConvId!),
    enabled: Boolean(activeConvId),
  });

  // Merge persisted messages + active background stream buffer seamlessly
  const localMessages = useMemo(() => {
    if (!activeStream) return fetchedMessages;
    const base = fetchedMessages;
    const alreadyPersisted =
      !activeStream.isStreaming &&
      base.some((m) => m.message_id === activeStream.assistantMsg.message_id);
    if (alreadyPersisted) return base;
    return [...base, activeStream.userMsg, activeStream.assistantMsg];
  }, [activeStream, fetchedMessages]);

  const followUps = activeStream?.followUps ?? [];

  // Clean up finished stream overlay once persisted messages include the final assistant message
  useEffect(() => {
    if (
      activeConvId &&
      activeStream &&
      !activeStream.isStreaming &&
      fetchedMessages.some((m) => m.message_id === activeStream.assistantMsg.message_id) &&
      activeStream.followUps.length === 0
    ) {
      clearCompletedStream(activeConvId);
    }
  }, [activeConvId, activeStream, fetchedMessages, clearCompletedStream]);

  // Sync selected model strictly to configured models
  useEffect(() => {
    if (!chatMeta) return;
    const configured = chatMeta.models ?? [];
    if (configured.length === 0) {
      setSelectedModel("");
      return;
    }
    if (!selectedModel || !configured.some((m) => m.id === selectedModel)) {
      setSelectedModel(chatMeta.default_model || configured[0].id);
    }
  }, [chatMeta, selectedModel]);

  // Auto-enable newly configured web_search and external MCP tools once metadata arrives
  useEffect(() => {
    if (!chatMeta?.tools || toolsSyncedRef.current) return;
    toolsSyncedRef.current = true;
    setEnabledTools(
      chatMeta.tools
        .filter((tool) => tool.source !== "web_search" || tool.configured !== false)
        .map((tool) => tool.name),
    );
  }, [chatMeta?.tools]);

  useEffect(() => {
    if (!activeConvId && conversations.length > 0) {
      setActiveConvId(conversations[0].conversation_id);
    }
  }, [conversations, activeConvId]);

  // Live thinking timer tick while streaming
  useEffect(() => {
    if (!activeStream?.isStreaming || !activeStream.thinkingStartedAt) return;
    const id = window.setInterval(() => {
      setTickSec(Math.max(1, Math.round((Date.now() - activeStream.thinkingStartedAt!) / 1000)));
    }, 500);
    return () => window.clearInterval(id);
  }, [activeStream?.isStreaming, activeStream?.thinkingStartedAt]);

  const scrollToBottom = useCallback((smooth = true) => {
    scrollBottomRef.current?.scrollIntoView({ behavior: smooth ? "smooth" : "auto" });
  }, []);

  useEffect(() => {
    if (!showScrollBtn) {
      scrollToBottom(true);
    }
  }, [localMessages.length, isStreaming, showScrollBtn, scrollToBottom]);

  const handleViewportScroll = () => {
    const el = viewportRef.current;
    if (!el) return;
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    setShowScrollBtn(distFromBottom > 140);
  };

  const createConvMutation = useMutation({
    mutationFn: () =>
      api.createConversation({
        collection_name: activeCollection,
        title: t("chat.newChat"),
        model: selectedModel || chatMeta?.default_model || "",
      }),
    onSuccess: (conv) => {
      qc.invalidateQueries({ queryKey: ["chat-conversations"] });
      setActiveConvId(conv.conversation_id);
      textareaRef.current?.focus();
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const renameConvMutation = useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) =>
      api.updateConversation(id, { title }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["chat-conversations"] });
      setRenamingId(null);
    },
  });

  const deleteConvMutation = useMutation({
    mutationFn: (id: string) => api.deleteConversation(id),
    onSuccess: (_res, deletedId) => {
      qc.invalidateQueries({ queryKey: ["chat-conversations"] });
      if (activeConvId === deletedId) {
        setActiveConvId(null);
      }
      setDeleteConfirm(null);
      toast.success(t("chat.chatDeleted"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const deleteMsgMutation = useMutation({
    mutationFn: ({ convId, msgId }: { convId: string; msgId: string }) =>
      api.deleteChatMessage(convId, msgId),
    onSuccess: () => {
      if (activeConvId) clearCompletedStream(activeConvId);
      qc.invalidateQueries({ queryKey: ["chat-messages", activeConvId] });
      qc.invalidateQueries({ queryKey: ["chat-conversations"] });
      setDeleteConfirm(null);
      toast.success(t("chat.messageDeleted"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  /** Prevent creating duplicate empty new conversations */
  const handleNewChat = () => {
    if (createConvMutation.isPending) return;
    if (localMessages.length === 0 && activeConvId) {
      toast(t("chat.alreadyNewChat"));
      textareaRef.current?.focus();
      return;
    }
    const existingEmpty = conversations.find(
      (c) => (c.message_count ?? 0) === 0 && !streams[c.conversation_id]?.isStreaming,
    );
    if (existingEmpty) {
      setActiveConvId(existingEmpty.conversation_id);
      textareaRef.current?.focus();
      return;
    }
    createConvMutation.mutate();
  };

  const groupedConversations = useMemo(
    () =>
      groupConversationsByTime(conversations, {
        today: t("chat.today"),
        prev7: t("chat.prev7Days"),
        earlier: t("chat.earlier"),
      }),
    [conversations, t],
  );

  const userTurns = useMemo(
    () => localMessages.filter((m) => m.role === "user"),
    [localMessages],
  );

  const toggleItem = (list: string[], id: string, setter: (v: string[]) => void) => {
    setter(list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);
  };

  const handleStop = () => {
    if (activeConvId) {
      void stopStream(activeConvId);
    }
  };

  const handleSend = async (presetPrompt?: string) => {
    const text = (presetPrompt ?? input).trim();
    if ((!text && attachedFiles.length === 0) || isStreaming) return;

    let convId = activeConvId;
    let convTitle =
      conversations.find((c) => c.conversation_id === convId)?.title || text.slice(0, 36);
    if (!convId) {
      const created = await api.createConversation({
        collection_name: activeCollection,
        title: text.slice(0, 36) || t("chat.newChat"),
        model: selectedModel || chatMeta?.default_model || "",
      });
      convId = created.conversation_id;
      convTitle = created.title;
      setActiveConvId(convId);
      qc.invalidateQueries({ queryKey: ["chat-conversations"] });
    }

    const filesToSend = [...attachedFiles];
    setInput("");
    setAttachedFiles([]);
    setShowScrollBtn(false);
    setTickSec(0);

    // Fire stream inside global store so leaving /chat NEVER aborts generation!
    void startStream({
      conversationId: convId,
      conversationTitle: convTitle || t("chat.newChat"),
      collectionName: effectiveCollections[0] || activeCollection,
      message: text,
      model: selectedModel || chatMeta?.default_model || "",
      reasoningEffort,
      enabledTools,
      enabledSkills,
      searchCollections: effectiveCollections,
      searchLineageIds: selectedLineageIds,
      files: filesToSend,
      saveToKb,
      queryClient: qc,
      toastLabels: {
        replyReadyTitle: t("chat.bgReplyReady"),
        replyReadyDesc: t("chat.bgReplyDesc"),
        viewNow: t("chat.bgReplyView"),
      },
    });
  };

  const effortOptions: { id: ReasoningEffort; label: string }[] = [
    { id: "off", label: t("chat.thinkOff") },
    { id: "low", label: t("chat.thinkLow") },
    { id: "medium", label: t("chat.thinkMedium") },
    { id: "high", label: t("chat.thinkHigh") },
  ];

  const deepThinkActive = reasoningEffort !== "off";
  const webSearchConfigured = Boolean(chatMeta?.web_search_configured);
  const activeToolsAndSkillsCount =
    enabledTools.filter((name) => name !== "web_search" || webSearchConfigured).length +
    enabledSkills.length;

  const scopeBadgeLabel = (() => {
    if (selectedLineageIds.length > 0) {
      return t("chat.scopeFilesCount", { count: selectedLineageIds.length });
    }
    if (effectiveCollections.length > 1) {
      return t("chat.scopeKbsCount", { count: effectiveCollections.length });
    }
    return effectiveCollections[0] || activeCollection;
  })();

  return (
    <div
      className="relative flex h-full min-h-0 overflow-hidden bg-canvas"
      onDragEnter={(e) => {
        e.preventDefault();
        dragDepthRef.current += 1;
        if (e.dataTransfer.types.includes("Files")) {
          setIsDragging(true);
        }
      }}
      onDragOver={(e) => e.preventDefault()}
      onDragLeave={(e) => {
        e.preventDefault();
        dragDepthRef.current -= 1;
        if (dragDepthRef.current <= 0) {
          dragDepthRef.current = 0;
          setIsDragging(false);
        }
      }}
      onDrop={(e) => {
        e.preventDefault();
        dragDepthRef.current = 0;
        setIsDragging(false);
        const files = Array.from(e.dataTransfer.files || []);
        if (files.length > 0) {
          setAttachedFiles((prev) => [...prev, ...files]);
        }
      }}
    >
      {/* Flat Single-Plane Collapsible Conversation History Drawer (Animated width + opacity) */}
      <aside
        aria-hidden={!historyOpen}
        className={cn(
          "hidden md:flex shrink-0 flex-col bg-sidebar/35 overflow-hidden transition-[width,opacity] duration-200 ease-out",
          historyOpen
            ? "w-[244px] border-r border-hairline opacity-100"
            : "w-0 border-r-0 opacity-0 pointer-events-none",
        )}
      >
        <div className="flex w-[244px] shrink-0 items-center justify-between gap-2 px-3 pt-3 pb-2">
          <button
            type="button"
            onClick={handleNewChat}
            disabled={createConvMutation.isPending || isStreaming}
            className="flex flex-1 h-8 items-center justify-center gap-1.5 rounded-lg border border-hairline bg-canvas px-3 text-xs font-medium text-fg hover:border-hairline-strong hover:bg-muted/60 transition-colors cursor-pointer disabled:opacity-50"
          >
            <Plus className="h-3.5 w-3.5" />
            <span>{t("chat.newChat")}</span>
          </button>
          <button
            type="button"
            onClick={() => setHistoryOpen(false)}
            title={t("chat.toggleHistory")}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
          >
            <PanelLeftClose className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 w-[244px] overflow-y-auto px-2 pb-3 space-y-3">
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
                      onClick={() => setActiveConvId(conv.conversation_id)}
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
                              renameConvMutation.mutate({
                                id: conv.conversation_id,
                                title: renameText.trim(),
                              });
                            } else {
                              setRenamingId(null);
                            }
                          }}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" && renameText.trim()) {
                              renameConvMutation.mutate({
                                id: conv.conversation_id,
                                title: renameText.trim(),
                              });
                            } else if (e.key === "Escape") {
                              setRenamingId(null);
                            }
                          }}
                          className="w-full rounded border border-hairline-strong bg-canvas px-2 py-0.5 text-xs text-fg focus:outline-none"
                        />
                      ) : (
                        <>
                          <div className="flex items-center gap-2 min-w-0">
                            {streams[conv.conversation_id]?.isStreaming ? (
                              <span className="h-2 w-2 shrink-0 rounded-full bg-delta-reused animate-pulse" />
                            ) : (
                              <MessageSquare className="h-3.5 w-3.5 shrink-0 text-fg-muted/80" />
                            )}
                            <span className="truncate">{conv.title}</span>
                          </div>
                          <div className="flex items-center gap-0.5 opacity-0 group-hover:opacity-100 transition-opacity">
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                setRenamingId(conv.conversation_id);
                                setRenameText(conv.title);
                              }}
                              className="rounded p-1 text-fg-muted hover:bg-canvas hover:text-fg cursor-pointer"
                            >
                              <Pencil className="h-3 w-3" />
                            </button>
                            <button
                              type="button"
                              title={t("chat.deleteChat")}
                              onClick={(e) => {
                                e.stopPropagation();
                                setDeleteConfirm({
                                  kind: "conversation",
                                  id: conv.conversation_id,
                                  preview: conv.title,
                                });
                              }}
                              className="rounded p-1 text-fg-muted hover:bg-canvas hover:text-delta-danger cursor-pointer"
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
      </aside>

      {/* Main Flat Chat Stream Surface (No extra nested border box) */}
      <div className="relative flex min-w-0 flex-1 flex-col overflow-hidden bg-canvas">
        {/* Subtle Floating Expand Pill when History Drawer is Collapsed */}
        <div
          className={cn(
            "hidden md:flex absolute left-3 top-3 z-20 items-center gap-1 rounded-full border border-hairline bg-canvas/90 p-1 shadow-xs backdrop-blur-md transition-all duration-200",
            !historyOpen
              ? "opacity-100 translate-x-0 pointer-events-auto"
              : "opacity-0 -translate-x-2 pointer-events-none",
          )}
        >
          <button
            type="button"
            onClick={() => setHistoryOpen(true)}
            title={t("chat.toggleHistory")}
            className="flex h-7 w-7 items-center justify-center rounded-full text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
          >
            <PanelLeftOpen className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={handleNewChat}
            disabled={createConvMutation.isPending || isStreaming}
            title={t("chat.newChat")}
            className="flex h-7 w-7 items-center justify-center rounded-full text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
          >
            <Plus className="h-3.5 w-3.5" />
          </button>
        </div>

        {/* Top subtle notice if chat LLM not configured */}
        {chatMeta && !chatMeta.llm_configured && (
          <div className="flex items-center justify-between gap-2 border-b border-hairline bg-sidebar/60 px-4 py-1.5 text-xs text-fg-secondary">
            <span>{t("chat.noLlmNotice")}</span>
            <Button variant="secondary" size="sm" onClick={() => navigate("/settings")}>
              {t("chat.goSettings")}
            </Button>
          </div>
        )}

        {/* Messages Viewport */}
        <div
          ref={viewportRef}
          onScroll={handleViewportScroll}
          className="relative min-h-0 flex-1 overflow-y-auto px-4 pt-6 pb-8"
        >
          <div className="mx-auto max-w-[780px] space-y-6">
            {localMessages.length === 0 ? (
              <div className="flex flex-col items-center justify-center pt-8 pb-6 text-center">
                <div className="mb-5 w-full max-w-[340px] overflow-hidden rounded-2xl border border-hairline bg-black px-5 py-3 shadow-[0_8px_28px_rgba(0,0,0,0.18)] dark:shadow-[0_10px_36px_rgba(0,0,0,0.5)]">
                  <img
                    src="/deltarag-cover.png"
                    alt="DeltaRAG"
                    className="mx-auto h-auto max-h-[155px] w-full object-contain select-none"
                  />
                </div>
                <h2 className="text-lg font-semibold tracking-tight text-fg">
                  {t("chat.emptyTitle")}
                </h2>
                <p className="mt-1.5 max-w-md text-[13px] leading-relaxed text-fg-muted">
                  {t("chat.emptyDesc")}
                </p>

                <div className="mt-7 grid w-full max-w-2xl grid-cols-1 gap-2.5 sm:grid-cols-3">
                  {[t("chat.prompt1"), t("chat.prompt2"), t("chat.prompt3")].map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      onClick={() => handleSend(prompt)}
                      className="rounded-2xl border border-hairline bg-card/85 p-3.5 text-left text-xs leading-relaxed text-fg-secondary hover:border-hairline-strong hover:bg-card hover:text-fg hover:shadow-xs transition-all cursor-pointer"
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              localMessages.map((msg, idx) => {
                const isUser = msg.role === "user";
                const isLast = idx === localMessages.length - 1;
                const isLastStreaming = isStreaming && isLast;
                const prevUserPrompt = !isUser
                  ? [...localMessages.slice(0, idx)].reverse().find((m) => m.role === "user")
                      ?.content
                  : undefined;

                return (
                  <div
                    key={msg.message_id}
                    ref={(el) => {
                      messageRefs.current[msg.message_id] = el;
                    }}
                    className={cn("group flex flex-col", isUser ? "items-end" : "items-start")}
                  >
                    {isUser ? (
                      <div className="flex flex-col items-end max-w-[82%]">
                        <div className="w-full space-y-2 rounded-[20px] rounded-tr-md border border-hairline bg-elevated/90 px-4 py-2.5 text-[14px] leading-relaxed text-fg shadow-2xs">
                          {msg.attachments.length > 0 && (
                            <div className="flex flex-wrap gap-2 pb-1">
                              {msg.attachments.map((att, i) =>
                                att.kind === "image" && att.preview_uri ? (
                                  <img
                                    key={i}
                                    src={att.preview_uri}
                                    alt={att.name}
                                    className="max-h-40 rounded-xl border border-hairline object-contain"
                                  />
                                ) : (
                                  <Badge key={i} className="rounded-lg font-mono text-[10.5px]">
                                    <FileText className="h-3 w-3" /> {att.name}
                                  </Badge>
                                ),
                              )}
                            </div>
                          )}
                          <div className="whitespace-pre-wrap">{msg.content}</div>
                        </div>
                        {!isStreaming && !msg.message_id.startsWith("tmp-") && (
                          <div className="mt-1 flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity">
                            <button
                              type="button"
                              onClick={() =>
                                setDeleteConfirm({
                                  kind: "message",
                                  id: msg.message_id,
                                  preview: msg.content.slice(0, 80),
                                })
                              }
                              title={t("chat.deleteMessage")}
                              className="inline-flex h-6 items-center gap-1 rounded-md px-1.5 text-[11px] text-fg-muted hover:bg-muted hover:text-delta-danger transition-colors cursor-pointer"
                            >
                              <Trash2 className="h-3 w-3" />
                              <span>{t("chat.deleteMessage")}</span>
                            </button>
                          </div>
                        )}
                      </div>
                    ) : (
                      <div className="w-full">
                        {/* DeepSeek-Style Thinking + MCP Tool Timeline */}
                        <ReplyTimeline
                          thinking={msg.thinking}
                          toolCalls={msg.tool_calls}
                          isThinkingLive={isLastStreaming && !msg.content}
                          isStreaming={isLastStreaming}
                          elapsedSec={
                            isLastStreaming
                              ? tickSec || (activeStream?.thinkDurationSec ?? 0)
                              : activeStream && msg.message_id === activeStream.assistantMsg.message_id
                                ? activeStream.thinkDurationSec
                                : 0
                          }
                        />

                        {/* Rendered Markdown / LaTeX / Code / Streaming-Safe Mermaid */}
                        {msg.content ? (
                          <div className="pt-0.5">
                            <MarkdownRenderer
                              content={msg.content}
                              isStreaming={isLastStreaming}
                            />
                          </div>
                        ) : isLastStreaming && !msg.thinking && msg.tool_calls.length === 0 ? (
                          <div className="flex items-center gap-1.5 py-2.5">
                            <span className="h-1.5 w-1.5 rounded-full bg-fg-muted animate-bounce [animation-delay:-0.3s]" />
                            <span className="h-1.5 w-1.5 rounded-full bg-fg-muted animate-bounce [animation-delay:-0.15s]" />
                            <span className="h-1.5 w-1.5 rounded-full bg-fg-muted animate-bounce" />
                          </div>
                        ) : null}

                        {/* DeepSeek-Style Bottom Actions (Copy + Regenerate + Delete) */}
                        {!isLastStreaming && msg.content && (
                          <AssistantActions
                            content={msg.content}
                            canRegenerate={Boolean(prevUserPrompt) && !isStreaming}
                            onRegenerate={() => {
                              if (prevUserPrompt) handleSend(prevUserPrompt);
                            }}
                            onDelete={
                              !msg.message_id.startsWith("tmp-")
                                ? () =>
                                    setDeleteConfirm({
                                      kind: "message",
                                      id: msg.message_id,
                                      preview: msg.content.slice(0, 80),
                                    })
                                : undefined
                            }
                          />
                        )}

                        {/* Suggested Follow-Up Chips generated by Default Utility Model */}
                        {isLast && !isStreaming && followUps.length > 0 && (
                          <div className="mt-3 flex flex-wrap gap-1.5">
                            {followUps.map((q, qIdx) => (
                              <button
                                key={qIdx}
                                type="button"
                                onClick={() => handleSend(q)}
                                className="inline-flex items-center gap-1.5 rounded-full border border-hairline bg-sidebar/60 px-3 py-1.5 text-left text-xs text-fg-secondary hover:border-hairline-strong hover:bg-muted hover:text-fg transition-colors cursor-pointer"
                              >
                                <Sparkles className="h-3 w-3 shrink-0 text-fg-muted" />
                                <span>{q}</span>
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                );
              })
            )}
            <div ref={scrollBottomRef} />
          </div>
        </div>

        {/* Scroll-to-Bottom Floating Pill */}
        {showScrollBtn && localMessages.length > 0 && (
          <div className="pointer-events-none sticky bottom-32 z-20 flex justify-center">
            <button
              type="button"
              onClick={() => scrollToBottom(true)}
              title={t("chat.scrollToBottom")}
              className="pointer-events-auto flex h-8 w-8 items-center justify-center rounded-full border border-hairline-strong bg-card/95 text-fg-secondary shadow-md hover:bg-muted hover:text-fg transition-all cursor-pointer"
            >
              <ArrowDown className="h-4 w-4" />
            </button>
          </div>
        )}

        {/* Sticky Floating DeepSeek / ChatGPT Desktop Capsule Composer */}
        <div className="sticky bottom-0 z-10 bg-gradient-to-t from-canvas via-canvas/95 to-transparent px-4 pt-2 pb-4">
          <div className="mx-auto max-w-[780px]">
            <div
              onClick={(e) => {
                if (e.target === e.currentTarget) textareaRef.current?.focus();
              }}
              className="rounded-[24px] border border-hairline-strong/80 bg-card/95 shadow-[0_6px_24px_rgba(0,0,0,0.05)] dark:shadow-[0_8px_28px_rgba(0,0,0,0.4)] transition-shadow focus-within:border-hairline-strong focus-within:shadow-[0_8px_30px_rgba(0,0,0,0.08)]"
            >
              {/* DeepSeek-Style Thumbnail Attachment Strip */}
              {attachmentPreviews.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 px-3.5 pt-3">
                  {attachmentPreviews.map(({ file, isImage, url }, idx) =>
                    isImage && url ? (
                      <div
                        key={`${file.name}-${idx}`}
                        className="group relative h-14 w-14 overflow-hidden rounded-xl border border-hairline bg-sidebar"
                      >
                        <img
                          src={url}
                          alt={file.name}
                          className="h-full w-full object-cover"
                        />
                        <button
                          type="button"
                          onClick={() =>
                            setAttachedFiles((prev) => prev.filter((_, i) => i !== idx))
                          }
                          className="absolute right-1 top-1 flex h-4 w-4 items-center justify-center rounded-full bg-fg/80 text-canvas opacity-0 group-hover:opacity-100 transition-opacity cursor-pointer"
                        >
                          <X className="h-2.5 w-2.5" />
                        </button>
                      </div>
                    ) : (
                      <div
                        key={`${file.name}-${idx}`}
                        className="inline-flex items-center gap-1.5 rounded-xl border border-hairline bg-sidebar/80 px-2.5 py-1.5 text-[11.5px] text-fg-secondary"
                      >
                        <FileText className="h-3.5 w-3.5 text-fg-muted" />
                        <span className="max-w-[150px] truncate">{file.name}</span>
                        <button
                          type="button"
                          onClick={() =>
                            setAttachedFiles((prev) => prev.filter((_, i) => i !== idx))
                          }
                          className="text-fg-muted hover:text-fg cursor-pointer"
                        >
                          <X className="h-3 w-3" />
                        </button>
                      </div>
                    ),
                  )}
                  {attachedFiles.some((f) => !f.type.startsWith("image/")) && (
                    <label className="inline-flex items-center gap-1.5 rounded-full border border-hairline bg-sidebar/60 px-2.5 py-1 text-[11px] text-fg-secondary cursor-pointer">
                      <input
                        type="checkbox"
                        checked={saveToKb}
                        onChange={(e) => setSaveToKb(e.target.checked)}
                        className="h-3 w-3 rounded accent-fg"
                      />
                      {t("chat.saveToKb")}
                    </label>
                  )}
                </div>
              )}

              {/* Auto-Growing Mirror Textarea (exact DeepSeek ChatInput pattern) */}
              <div className="relative w-full">
                <textarea
                  ref={textareaRef}
                  rows={1}
                  value={input}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                      e.preventDefault();
                      handleSend();
                    }
                  }}
                  onPaste={(e) => {
                    const files = Array.from(e.clipboardData.files || []);
                    if (files.length > 0) {
                      e.preventDefault();
                      setAttachedFiles((prev) => [...prev, ...files]);
                    }
                  }}
                  placeholder={t("chat.placeholder")}
                  className="absolute inset-0 h-full w-full resize-none bg-transparent px-4 pt-3.5 pb-1 text-[14px] leading-6 text-fg placeholder:text-fg-muted focus:outline-none"
                />
                <div
                  aria-hidden="true"
                  className="pointer-events-none invisible min-h-[52px] max-h-[220px] w-full overflow-y-auto whitespace-pre-wrap break-words px-4 pt-3.5 pb-1 text-[14px] leading-6"
                >
                  {`${input || " "}\n`}
                </div>
              </div>

              {/* Bottom Pill Controls Row */}
              <div className="flex flex-wrap items-center justify-between gap-2 px-3 pt-1.5 pb-2.5">
                <div className="flex flex-wrap items-center gap-1.5">
                  {/* DeepSeek-style DeepThink Pill Switcher */}
                  <DropdownMenu.Root>
                    <DropdownMenu.Trigger asChild>
                      <button
                        type="button"
                        className={cn(
                          "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-colors cursor-pointer",
                          deepThinkActive
                            ? "border-delta-shifted/40 bg-delta-shifted/10 text-delta-shifted hover:bg-delta-shifted/15"
                            : "border-hairline bg-transparent text-fg-secondary hover:bg-muted hover:text-fg",
                        )}
                      >
                        <Brain className="h-3.5 w-3.5" />
                        <span>{t("chat.deepThinking")}</span>
                        {deepThinkActive && (
                          <span className="text-[10.5px] opacity-80">
                            · {effortOptions.find((o) => o.id === reasoningEffort)?.label}
                          </span>
                        )}
                      </button>
                    </DropdownMenu.Trigger>
                    <DropdownMenu.Portal>
                      <DropdownMenu.Content
                        align="start"
                        sideOffset={6}
                        className="popover-anim z-50 w-40 rounded-xl border border-hairline-strong bg-elevated p-1 shadow-xl"
                      >
                        {effortOptions.map((opt) => (
                          <DropdownMenu.Item
                            key={opt.id}
                            onSelect={() => setReasoningEffort(opt.id)}
                            className="flex items-center justify-between rounded-lg px-2.5 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                          >
                            <span>{opt.label}</span>
                            {reasoningEffort === opt.id && (
                              <Check className="h-3.5 w-3.5 text-delta-reused" />
                            )}
                          </DropdownMenu.Item>
                        ))}
                      </DropdownMenu.Content>
                    </DropdownMenu.Portal>
                  </DropdownMenu.Root>

                  {/* Configured-Only Model Switcher Pill */}
                  <DropdownMenu.Root>
                    <DropdownMenu.Trigger asChild>
                      <button
                        type="button"
                        className="inline-flex h-8 items-center gap-1.5 rounded-full border border-hairline bg-transparent px-3 text-xs text-fg-secondary hover:border-hairline-strong hover:bg-muted hover:text-fg transition-colors cursor-pointer"
                      >
                        <Cpu className="h-3.5 w-3.5 text-fg-muted" />
                        <span className="max-w-[150px] truncate font-mono text-[11.5px]">
                          {selectedModel ||
                            chatMeta?.models?.[0]?.id ||
                            t("chat.modelUnconfigured")}
                        </span>
                        <ChevronDown className="h-3 w-3 text-fg-muted" />
                      </button>
                    </DropdownMenu.Trigger>
                    <DropdownMenu.Portal>
                      <DropdownMenu.Content
                        align="start"
                        sideOffset={6}
                        className="popover-anim z-50 w-64 rounded-xl border border-hairline-strong bg-elevated p-1.5 shadow-xl space-y-1"
                      >
                        <div className="px-2 py-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                          {t("chat.configuredModels")}
                        </div>
                        {(chatMeta?.models ?? []).length === 0 ? (
                          <div className="px-2.5 py-2 text-xs text-fg-muted">
                            {t("chat.noConfiguredModels")}
                          </div>
                        ) : (
                          <div className="max-h-56 overflow-y-auto space-y-0.5">
                            {(chatMeta?.models ?? []).map((m) => (
                              <DropdownMenu.Item
                                key={m.id}
                                onSelect={() => setSelectedModel(m.id)}
                                className="flex items-center justify-between rounded-lg px-2.5 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                              >
                                <span className="truncate font-mono text-[11.5px]">{m.label}</span>
                                {selectedModel === m.id && (
                                  <Check className="h-3.5 w-3.5 shrink-0 text-delta-reused" />
                                )}
                              </DropdownMenu.Item>
                            ))}
                          </div>
                        )}
                        <div className="border-t border-hairline pt-1">
                          <DropdownMenu.Item
                            onSelect={() => navigate("/settings")}
                            className="flex items-center justify-between rounded-lg px-2.5 py-1.5 text-xs text-fg-secondary outline-none hover:bg-muted hover:text-fg cursor-pointer"
                          >
                            <span>{t("chat.manageModelsInSettings")}</span>
                            <ExternalLink className="h-3 w-3" />
                          </DropdownMenu.Item>
                        </div>
                      </DropdownMenu.Content>
                    </DropdownMenu.Portal>
                  </DropdownMenu.Root>

                  {/* Search Scope Pill (Multi-KB + Selected Files) */}
                  <button
                    type="button"
                    onClick={() => setScopeModalOpen(true)}
                    className={cn(
                      "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-colors cursor-pointer",
                      effectiveCollections.length > 1 || selectedLineageIds.length > 0
                        ? "border-delta-shifted/40 bg-delta-shifted/10 text-delta-shifted hover:bg-delta-shifted/15"
                        : "border-hairline bg-transparent text-fg-secondary hover:border-hairline-strong hover:bg-muted hover:text-fg",
                    )}
                  >
                    <Database className="h-3.5 w-3.5" />
                    <span className="max-w-[120px] truncate">{scopeBadgeLabel}</span>
                  </button>

                  {/* Unified Tools & Skills Pill (includes Web Search, Built-in MCP, External MCP, Skills) */}
                  <button
                    type="button"
                    onClick={() => setToolsModalOpen(true)}
                    className={cn(
                      "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-colors cursor-pointer",
                      activeToolsAndSkillsCount > 0
                        ? "border-hairline bg-sidebar/80 text-fg hover:border-hairline-strong"
                        : "border-hairline bg-transparent text-fg-secondary hover:bg-muted hover:text-fg",
                    )}
                  >
                    <Wrench className="h-3.5 w-3.5 text-fg-muted" />
                    <span>{t("chat.toolsSkills")}</span>
                    <span className="rounded-full bg-muted px-1.5 py-0.2 font-mono text-[10px] text-fg-secondary">
                      {activeToolsAndSkillsCount}
                    </span>
                  </button>
                </div>

                {/* Right Action Icons + Circular Send / Stop Button */}
                <div className="flex items-center gap-1.5">
                  {userTurns.length > 0 && (
                    <button
                      type="button"
                      title={t("chat.quickJump")}
                      onClick={() => setShowJumpRail(!showJumpRail)}
                      className={cn(
                        "hidden xl:inline-flex h-8 w-8 items-center justify-center rounded-full text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer",
                        showJumpRail && "bg-muted text-fg",
                      )}
                    >
                      <ListTree className="h-4 w-4" />
                    </button>
                  )}

                  <input
                    ref={fileInputRef}
                    type="file"
                    multiple
                    accept="image/*,.pdf,.md,.markdown,.txt,.docx"
                    className="hidden"
                    onChange={(e) => {
                      const picked = Array.from(e.target.files || []);
                      if (picked.length > 0) {
                        setAttachedFiles((prev) => [...prev, ...picked]);
                      }
                      e.target.value = "";
                    }}
                  />
                  <button
                    type="button"
                    onClick={() => fileInputRef.current?.click()}
                    title={t("chat.attach")}
                    className="inline-flex h-8 w-8 items-center justify-center rounded-full text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
                  >
                    <Paperclip className="h-4 w-4" />
                  </button>

                  {isStreaming ? (
                    <button
                      type="button"
                      onClick={handleStop}
                      title={t("chat.stop")}
                      className="flex h-8 w-8 items-center justify-center rounded-full bg-delta-danger text-white shadow-xs hover:opacity-90 transition-opacity cursor-pointer"
                    >
                      <Square className="h-3 w-3 fill-current" />
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={!input.trim() && attachedFiles.length === 0}
                      onClick={() => handleSend()}
                      title={t("chat.send")}
                      className="flex h-8 w-8 items-center justify-center rounded-full bg-accent text-accent-fg shadow-xs hover:opacity-90 transition-opacity cursor-pointer disabled:opacity-35 disabled:cursor-not-allowed"
                    >
                      <ArrowUp className="h-4 w-4" />
                    </button>
                  )}
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Animated Flat Right Quick Jump Outline Rail */}
      <aside
        aria-hidden={!(showJumpRail && userTurns.length > 0)}
        className={cn(
          "hidden xl:flex shrink-0 flex-col bg-sidebar/30 overflow-hidden transition-[width,opacity] duration-200 ease-out",
          showJumpRail && userTurns.length > 0
            ? "w-[224px] border-l border-hairline opacity-100"
            : "w-0 border-l-0 opacity-0 pointer-events-none",
        )}
      >
        <div className="w-[224px] flex flex-1 flex-col p-3 overflow-hidden">
          <div className="mb-2 flex items-center justify-between text-[10.5px] font-medium uppercase tracking-wider text-fg-muted">
            <span className="flex items-center gap-1.5">
              <ListTree className="h-3 w-3" />
              {t("chat.quickJump")} ({userTurns.length})
            </span>
            <button
              type="button"
              onClick={() => setShowJumpRail(false)}
              className="rounded p-0.5 hover:bg-muted hover:text-fg cursor-pointer"
            >
              <X className="h-3 w-3" />
            </button>
          </div>
          <div className="flex-1 space-y-1 overflow-y-auto">
            {userTurns.map((turn, idx) => (
              <button
                key={turn.message_id}
                type="button"
                onClick={() =>
                  messageRefs.current[turn.message_id]?.scrollIntoView({
                    behavior: "smooth",
                    block: "start",
                  })
                }
                className="flex w-full items-start gap-1.5 rounded-lg px-2 py-1.5 text-left text-[11.5px] text-fg-secondary hover:bg-muted/70 hover:text-fg transition-colors cursor-pointer"
              >
                <span className="shrink-0 font-mono text-[10px] text-fg-muted">
                  {idx + 1}.
                </span>
                <span className="line-clamp-2 leading-snug">{turn.content}</span>
              </button>
            ))}
          </div>
        </div>
      </aside>

      {/* Drag-and-Drop Overlay Mask */}
      {isDragging && (
        <div className="pointer-events-none absolute inset-0 z-50 flex flex-col items-center justify-center gap-2 border-2 border-dashed border-fg/35 bg-canvas/85 backdrop-blur-sm">
          <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-card border border-hairline shadow-sm">
            <Upload className="h-5 w-5 text-fg" />
          </div>
          <span className="text-sm font-medium text-fg">{t("chat.dropFiles")}</span>
        </div>
      )}

      {/* Confirmation Dialog for Deleting Conversation or Message */}
      <Dialog
        open={Boolean(deleteConfirm)}
        onOpenChange={(open) => {
          if (!open) setDeleteConfirm(null);
        }}
      >
        <DialogContent className="max-w-sm rounded-2xl">
          <DialogHeader>
            <DialogTitle>
              {deleteConfirm?.kind === "conversation"
                ? t("chat.confirmDeleteChatTitle")
                : t("chat.confirmDeleteMsgTitle")}
            </DialogTitle>
            <DialogDescription>
              {deleteConfirm?.kind === "conversation"
                ? t("chat.confirmDeleteChatDesc")
                : t("chat.confirmDeleteMsgDesc")}
            </DialogDescription>
          </DialogHeader>
          {deleteConfirm?.preview && (
            <div className="mb-4 rounded-lg border border-hairline bg-sidebar/60 px-3 py-2 text-xs text-fg-secondary line-clamp-2">
              {deleteConfirm.preview}
            </div>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="ghost" size="sm" onClick={() => setDeleteConfirm(null)}>
              {t("shell.cancel")}
            </Button>
            <Button
              variant="danger"
              size="sm"
              disabled={deleteConvMutation.isPending || deleteMsgMutation.isPending}
              onClick={() => {
                if (!deleteConfirm) return;
                if (deleteConfirm.kind === "conversation") {
                  deleteConvMutation.mutate(deleteConfirm.id);
                } else if (activeConvId) {
                  deleteMsgMutation.mutate({
                    convId: activeConvId,
                    msgId: deleteConfirm.id,
                  });
                }
              }}
            >
              {(deleteConvMutation.isPending || deleteMsgMutation.isPending) && (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              )}
              {t("chat.confirmDeleteBtn")}
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      {/* Unified Tools & Skills Modal (Filterable: Built-in MCP, Web Search, External MCP, Skills) */}
      <Dialog open={toolsModalOpen} onOpenChange={setToolsModalOpen}>
        <DialogContent className="max-w-xl rounded-2xl">
          <DialogHeader>
            <DialogTitle>{t("chat.toolsModalTitle")}</DialogTitle>
            <DialogDescription>{t("chat.toolsModalDesc")}</DialogDescription>
          </DialogHeader>

          <div className="space-y-3">
            {/* Search & Category Tabs */}
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-muted" />
              <Input
                value={toolsSearch}
                onChange={(e) => setToolsSearch(e.target.value)}
                placeholder={t("chat.filterToolsPlaceholder")}
                className="pl-8"
              />
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              {(
                [
                  { id: "all", label: t("chat.catAll") },
                  { id: "builtin_mcp", label: t("chat.catBuiltin") },
                  { id: "web_search", label: t("chat.catWeb") },
                  { id: "external_mcp", label: t("chat.catExternal") },
                  { id: "skills", label: t("chat.catSkills") },
                ] as const
              ).map((cat) => (
                <button
                  key={cat.id}
                  type="button"
                  onClick={() => setToolsCategory(cat.id)}
                  className={cn(
                    "rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer",
                    toolsCategory === cat.id
                      ? "border-fg bg-accent text-accent-fg"
                      : "border-hairline bg-sidebar/50 text-fg-secondary hover:bg-muted hover:text-fg",
                  )}
                >
                  {cat.label}
                </button>
              ))}
            </div>

            {/* Filtered List */}
            {(() => {
              const q = toolsSearch.trim().toLowerCase();
              const filteredTools = (chatMeta?.tools ?? []).filter((tool) => {
                const src = tool.source ?? "builtin_mcp";
                if (toolsCategory === "skills") return false;
                if (toolsCategory !== "all" && src !== toolsCategory) return false;
                if (!q) return true;
                return (
                  tool.name.toLowerCase().includes(q) ||
                  tool.description.toLowerCase().includes(q) ||
                  (tool.server_name ?? "").toLowerCase().includes(q)
                );
              });
              const filteredSkills = (chatMeta?.skills ?? []).filter((skill) => {
                if (toolsCategory !== "all" && toolsCategory !== "skills") return false;
                if (!q) return true;
                return (
                  skill.name_zh.toLowerCase().includes(q) ||
                  skill.name_en.toLowerCase().includes(q) ||
                  skill.desc_zh.toLowerCase().includes(q) ||
                  skill.desc_en.toLowerCase().includes(q)
                );
              });

              if (filteredTools.length === 0 && filteredSkills.length === 0) {
                return (
                  <div className="rounded-xl border border-dashed border-hairline py-8 text-center text-xs text-fg-muted">
                    {t("chat.noToolsMatch")}
                  </div>
                );
              }

              return (
                <div className="max-h-[360px] space-y-2 overflow-y-auto pr-1">
                  {filteredTools.map((tool) => {
                    const isWeb = tool.source === "web_search";
                    const unconfiguredWeb = isWeb && !webSearchConfigured;
                    const on = !unconfiguredWeb && enabledTools.includes(tool.name);
                    return (
                      <div
                        key={tool.name}
                        onClick={() => {
                          if (unconfiguredWeb) return;
                          toggleItem(enabledTools, tool.name, setEnabledTools);
                        }}
                        className={cn(
                          "flex items-start justify-between gap-3 rounded-xl border p-3 transition-colors",
                          unconfiguredWeb
                            ? "border-hairline bg-sidebar/30"
                            : on
                              ? "border-hairline-strong bg-sidebar/60 cursor-pointer"
                              : "border-hairline bg-card hover:bg-muted/40 cursor-pointer",
                        )}
                      >
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            {isWeb ? (
                              <Globe className="h-3.5 w-3.5 text-delta-shifted" />
                            ) : (
                              <Wrench className="h-3.5 w-3.5 text-fg-muted" />
                            )}
                            <span className="font-mono text-xs font-medium text-fg">
                              {tool.name}
                            </span>
                            <Badge className="text-[10px]">
                              {isWeb
                                ? t("chat.catWeb")
                                : tool.source === "external_mcp"
                                  ? tool.server_name || t("chat.catExternal")
                                  : t("chat.catBuiltin")}
                            </Badge>
                          </div>
                          <p className="text-[11.5px] leading-relaxed text-fg-muted">
                            {tool.description}
                          </p>
                        </div>
                        {unconfiguredWeb ? (
                          <Button
                            type="button"
                            variant="secondary"
                            size="sm"
                            onClick={(e) => {
                              e.stopPropagation();
                              setToolsModalOpen(false);
                              navigate("/settings");
                            }}
                          >
                            {t("chat.configureInSettings")}
                          </Button>
                        ) : (
                          <span
                            className={cn(
                              "mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors",
                              on
                                ? "border-fg bg-accent text-accent-fg"
                                : "border-hairline-strong",
                            )}
                          >
                            {on && <Check className="h-3 w-3" />}
                          </span>
                        )}
                      </div>
                    );
                  })}

                  {filteredSkills.map((skill) => {
                    const on = enabledSkills.includes(skill.id);
                    return (
                      <div
                        key={skill.id}
                        onClick={() => toggleItem(enabledSkills, skill.id, setEnabledSkills)}
                        className={cn(
                          "flex items-start justify-between gap-3 rounded-xl border p-3 transition-colors cursor-pointer",
                          on
                            ? "border-hairline-strong bg-sidebar/60"
                            : "border-hairline bg-card hover:bg-muted/40",
                        )}
                      >
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex items-center gap-1.5">
                            <Sparkles className="h-3.5 w-3.5 text-delta-inserted" />
                            <span className="text-xs font-medium text-fg">
                              {locale === "zh" ? skill.name_zh : skill.name_en}
                            </span>
                            <Badge className="text-[10px]">{t("chat.catSkills")}</Badge>
                          </div>
                          <p className="text-[11.5px] leading-relaxed text-fg-muted">
                            {locale === "zh" ? skill.desc_zh : skill.desc_en}
                          </p>
                        </div>
                        <span
                          className={cn(
                            "mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors",
                            on
                              ? "border-fg bg-accent text-accent-fg"
                              : "border-hairline-strong",
                          )}
                        >
                          {on && <Check className="h-3 w-3" />}
                        </span>
                      </div>
                    );
                  })}
                </div>
              );
            })()}
          </div>
        </DialogContent>
      </Dialog>

      {/* Search Scope Modal (Federated Multi-KB + Selected Files Picker) */}
      <Dialog open={scopeModalOpen} onOpenChange={setScopeModalOpen}>
        <DialogContent className="max-w-xl rounded-2xl">
          <DialogHeader>
            <DialogTitle>{t("chat.scopeModalTitle")}</DialogTitle>
            <DialogDescription>{t("chat.scopeModalDesc")}</DialogDescription>
          </DialogHeader>

          <div className="space-y-4">
            {/* Multi-select Knowledge Bases */}
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-fg-secondary">
                  {t("chat.scopeCollections")}
                </span>
                <div className="flex items-center gap-2 text-[11px]">
                  <button
                    type="button"
                    onClick={() => {
                      setScopeCustomized(true);
                      setSelectedCollections(allCollections.map((c) => c.name));
                    }}
                    className="text-fg-muted hover:text-fg transition-colors cursor-pointer"
                  >
                    {t("chat.scopeSelectAll")}
                  </button>
                  <span className="text-hairline-strong">·</span>
                  <button
                    type="button"
                    onClick={() => {
                      setScopeCustomized(false);
                      setSelectedCollections([activeCollection]);
                      setSelectedLineageIds([]);
                    }}
                    className="text-fg-muted hover:text-fg transition-colors cursor-pointer"
                  >
                    {t("chat.scopeCurrentOnly")}
                  </button>
                </div>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {allCollections.map((col) => {
                  const checked = effectiveCollections.includes(col.name);
                  return (
                    <button
                      key={col.collection_id}
                      type="button"
                      onClick={() => {
                        setScopeCustomized(true);
                        setSelectedCollections((prev) => {
                          const exists = prev.includes(col.name);
                          if (exists) {
                            const next = prev.filter((n) => n !== col.name);
                            return next.length > 0 ? next : [col.name];
                          }
                          return [...prev, col.name];
                        });
                      }}
                      className={cn(
                        "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs transition-colors cursor-pointer",
                        checked
                          ? "border-fg bg-accent text-accent-fg font-medium"
                          : "border-hairline bg-sidebar/50 text-fg-secondary hover:bg-muted hover:text-fg",
                      )}
                    >
                      <Database className="h-3 w-3" />
                      <span className="font-mono">{col.name}</span>
                      <span className="opacity-70 text-[10px]">({col.document_count})</span>
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Optional Specific Files Picker */}
            <div className="space-y-2 border-t border-hairline pt-3">
              <div className="flex items-center justify-between">
                <div>
                  <div className="text-xs font-medium text-fg-secondary">
                    {t("chat.scopeFiles")}
                  </div>
                  <div className="text-[11px] text-fg-muted">{t("chat.scopeFilesHint")}</div>
                </div>
                {selectedLineageIds.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setSelectedLineageIds([])}
                    className="text-[11px] text-delta-shifted hover:underline cursor-pointer"
                  >
                    {t("chat.scopeClearFiles")} ({selectedLineageIds.length})
                  </button>
                )}
              </div>

              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-muted" />
                <Input
                  value={scopeFileFilter}
                  onChange={(e) => setScopeFileFilter(e.target.value)}
                  placeholder={t("chat.scopeFilesPlaceholder")}
                  className="pl-8"
                />
              </div>

              {(() => {
                const q = scopeFileFilter.trim().toLowerCase();
                const filtered = scopedDocuments.filter((d) => {
                  if (!q) return true;
                  return (
                    d.title.toLowerCase().includes(q) ||
                    d.external_id.toLowerCase().includes(q) ||
                    d._collection.toLowerCase().includes(q)
                  );
                });
                if (filtered.length === 0) {
                  return (
                    <div className="rounded-xl border border-dashed border-hairline py-6 text-center text-xs text-fg-muted">
                      {t("chat.scopeNoDocs")}
                    </div>
                  );
                }
                return (
                  <div className="max-h-56 space-y-1 overflow-y-auto pr-1">
                    {filtered.map((doc) => {
                      const checked = selectedLineageIds.includes(doc.lineage_id);
                      return (
                        <button
                          key={`${doc._collection}-${doc.lineage_id}`}
                          type="button"
                          onClick={() =>
                            toggleItem(selectedLineageIds, doc.lineage_id, setSelectedLineageIds)
                          }
                          className={cn(
                            "flex w-full items-center justify-between gap-2 rounded-lg border px-2.5 py-2 text-left transition-colors cursor-pointer",
                            checked
                              ? "border-delta-shifted/50 bg-delta-shifted/10"
                              : "border-hairline bg-card hover:bg-muted/40",
                          )}
                        >
                          <div className="flex items-center gap-2 min-w-0">
                            <FileText className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                            <div className="min-w-0">
                              <div className="truncate text-xs font-medium text-fg">
                                {doc.title}
                              </div>
                              <div className="truncate font-mono text-[10px] text-fg-muted">
                                {doc._collection} · {doc.external_id} · v{doc.current_version}
                              </div>
                            </div>
                          </div>
                          <span
                            className={cn(
                              "flex h-4 w-4 shrink-0 items-center justify-center rounded border",
                              checked
                                ? "border-fg bg-accent text-accent-fg"
                                : "border-hairline-strong",
                            )}
                          >
                            {checked && <Check className="h-3 w-3" />}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                );
              })()}
            </div>

            <div className="flex justify-end pt-1">
              <Button type="button" variant="primary" size="sm" onClick={() => setScopeModalOpen(false)}>
                {t("chat.scopeDone")}
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
