import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowDown,
  ArrowUp,
  Brain,
  Check,
  ChevronDown,
  Database,
  Download,
  Share2,
  ExternalLink,
  FileText,
  ListTree,
  Paperclip,
  Plus,
  Square,
  Upload,
  Wrench,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { api, ApiError } from "@/api/client";
import type { ReasoningEffort } from "@/api/types";
import { ChatMessageItem } from "@/components/chat/ChatMessageItem";
import { CHAT_PROMPT_PAGE, CHAT_PROMPTS } from "@/components/chat/chatPrompts";
import { ExportConversationDialog } from "@/components/chat/ExportConversationDialog";
import { ShareConversationDialog } from "@/components/chat/ShareConversationDialog";
import type { KbDocumentCitation } from "@/components/chat/MarkdownRenderer";
import { SearchScopeModal } from "@/components/chat/SearchScopeModal";
import { ToolsSkillsModal } from "@/components/chat/ToolsSkillsModal";
import {
  DocumentReaderBody,
  type DocumentReaderTarget,
} from "@/components/documents/DocumentReaderPanel";
import { AiModelIcon } from "@/components/mcp/HarnessLogos";
import { Switch } from "@/components/ui/Switch";
import { BrandLogo } from "@/components/ui/BrandLogo";
import { Button, ConfirmDialog } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { conversationPath } from "@/lib/chatRoutes";
import { assistantTimelineIdentity, syncDisclosureRoute } from "@/lib/replyDisclosure";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { useChatStreamStore } from "@/stores/chatStreamStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";

const EMPTY_FOLLOW_UPS: string[] = [];

export function ChatPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { conversationId } = useParams();
  const { key: locationKey } = useLocation();
  const oldConversationId = conversationId ? null : searchParams.get("conv");
  const newChatRequested = !conversationId && !oldConversationId && searchParams.get("new") === "1";
  const qc = useQueryClient();
  const { locale, t } = useI18n();
  const {
    activeCollection,
    chatJumpRailOpen: showJumpRail,
    setChatJumpRailOpen: setShowJumpRail,
  } = useWorkspaceStore();
  const activeTenantId = useAuthStore((s) => s.activeTenant?.tenant_id ?? "default");
  const currentUserId = useAuthStore((s) => s.currentUser?.user_id);
  const demoMode = useAuthStore((s) => s.demoMode);
  const prevTenantIdRef = useRef(activeTenantId);
  const tenantChanged = prevTenantIdRef.current !== activeTenantId;
  const handledNewChat = useRef<string | null>(null);
  const activeConvId = tenantChanged ? null : conversationId ?? null;
  const [mobileJumpOpen, setMobileJumpOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [shareOpen, setShareOpen] = useState(false);
  const [promptBatch, setPromptBatch] = useState(0);

  // Fine-grained store subscriptions so token updates in other conversations don't re-render ChatPage
  const activeStream = useChatStreamStore((s) =>
    activeConvId ? s.streams[activeConvId] : undefined,
  );
  const startStream = useChatStreamStore((s) => s.startStream);
  const stopStream = useChatStreamStore((s) => s.stopStream);
  const clearCompletedStream = useChatStreamStore((s) => s.clearCompletedStream);
  const recoverActiveStream = useChatStreamStore((s) => s.recoverActiveStream);

  const [input, setInput] = useState("");
  const [selectedModel, setSelectedModel] = useState("");
  const [reasoningEffort, setReasoningEffort] = useState<ReasoningEffort>("default");
  const [toolChoices, setToolChoices] = useState<Record<string, boolean>>({});
  const [skillChoices, setSkillChoices] = useState<Record<string, boolean>>({});
  const [attachedFiles, setAttachedFiles] = useState<File[]>([]);
  const [saveToKb, setSaveToKb] = useState(false);
  const addAttachments = (picked: File[]) => {
    if (demoMode || !picked.length) return;
    const files = [...attachedFiles, ...picked];
    if (files.length > 4 || files.reduce((total, file) => total + file.size, 0) > 6 * 1024 * 1024) {
      toast.error(t("chat.attachmentLimit"));
      return;
    }
    setAttachedFiles(files);
  };
  const [isDragging, setIsDragging] = useState(false);
  const [showScrollBtn, setShowScrollBtn] = useState(false);

  const [toolsModalOpen, setToolsModalOpen] = useState(false);
  const [scopeModalOpen, setScopeModalOpen] = useState(false);
  const [selectedCollections, setSelectedCollections] = useState<string[]>([activeCollection]);
  const [scopeCustomized, setScopeCustomized] = useState(false);
  const [selectedLineageIds, setSelectedLineageIds] = useState<string[]>([]);

  const [deleteConfirm, setDeleteConfirm] = useState<{
    kind: "conversation" | "message";
    id: string;
    preview: string;
  } | null>(null);
  const [previewDoc, setPreviewDoc] = useState<DocumentReaderTarget | null>(null);
  const [tickSec, setTickSec] = useState(0);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const viewportRef = useRef<HTMLDivElement>(null);
  const scrollBottomRef = useRef<HTMLDivElement>(null);
  const messageRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const dragDepthRef = useRef(0);

  const isStreaming = Boolean(activeStream?.isStreaming);

  useEffect(() => {
    if (oldConversationId && !tenantChanged) {
      navigate(conversationPath(oldConversationId), { replace: true });
    }
  }, [oldConversationId, navigate, tenantChanged]);

  // Attempt to recover in-flight server generation after page reload
  useEffect(() => {
    if (activeConvId) {
      void recoverActiveStream(activeConvId, qc);
    }
  }, [activeConvId, recoverActiveStream, qc]);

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
    queryKey: ["chat-meta", activeTenantId, currentUserId],
    queryFn: api.getChatMeta,
  });

  const { data: allCollections = [] } = useQuery({
    queryKey: ["collections"],
    queryFn: api.listCollections,
  });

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

  const { data: conversations = [], isPending: conversationsPending } = useQuery({
    queryKey: ["chat-conversations", activeTenantId, currentUserId],
    queryFn: api.listConversations,
  });

  const { data: fetchedMessages = [], error: messagesError, isPending: messagesPending, refetch: refetchMessages } = useQuery({
    queryKey: ["chat-messages", activeConvId, activeTenantId, currentUserId],
    queryFn: () => api.listChatMessages(activeConvId!),
    enabled: Boolean(activeConvId),
    retry: (count, error) => !(error instanceof ApiError && [403, 404].includes(error.status)) && count < 2,
  });

  // Merge persisted messages + active background stream buffer seamlessly
  const localMessages = useMemo(() => {
    if (!activeStream || messagesPending || messagesError) return fetchedMessages;
    const base = fetchedMessages;
    const alreadyPersisted =
      !activeStream.isStreaming &&
      base.some((m) => m.message_id === activeStream.assistantMsg.message_id);
    if (alreadyPersisted) return base;
    return [...base, activeStream.userMsg, activeStream.assistantMsg];
  }, [activeStream, fetchedMessages, messagesError, messagesPending]);

  // Precompute previous user prompt per message index in O(N) once instead of O(N^2) during render
  const prevUserPromptByIdx = useMemo(() => {
    let lastUserPrompt: string | undefined;
    return localMessages.map((m) => {
      if (m.role === "user") {
        lastUserPrompt = m.content;
        return undefined;
      }
      return lastUserPrompt;
    });
  }, [localMessages]);

  const followUps = activeStream?.followUps ?? EMPTY_FOLLOW_UPS;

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

  // Reset conversation & document scope cleanly when user switches tenant workspace
  useEffect(() => {
    if (prevTenantIdRef.current !== activeTenantId) {
      prevTenantIdRef.current = activeTenantId;
      if (conversationId || oldConversationId) navigate("/chat", { replace: true });
      setScopeCustomized(false);
      setSelectedLineageIds([]);
      setPreviewDoc(null);
      setSelectedModel("");
      setToolChoices({});
      setSkillChoices({});
    }
  }, [activeTenantId, conversationId, navigate, oldConversationId]);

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

  const enabledTools = useMemo(() => (chatMeta?.tools ?? [])
    .filter((tool) => tool.configured !== false && (toolChoices[tool.name] ??
      (tool.source !== "external_mcp" || !chatMeta?.default_mcp_tools || chatMeta.default_mcp_tools.includes(tool.name))))
    .map((tool) => tool.name), [chatMeta, toolChoices]);
  const enabledSkills = useMemo(() => (chatMeta?.skills ?? [])
    .filter((skill) => skillChoices[skill.id] ??
      (skill.builtin || !chatMeta?.default_skills || chatMeta.default_skills.includes(skill.id)))
    .map((skill) => skill.id), [chatMeta, skillChoices]);

  useEffect(() => {
    if (activeConvId || oldConversationId || newChatRequested || tenantChanged) return;
    if (conversations[0]) {
      navigate(conversationPath(conversations[0].conversation_id), { replace: true });
    }
  }, [conversations, activeConvId, oldConversationId, newChatRequested, tenantChanged, navigate]);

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

  // Follow new messages and live streaming growth automatically unless the user scrolled up
  const streamingContentLen = activeStream?.assistantMsg.content.length ?? 0;
  const streamingThinkingLen = activeStream?.assistantMsg.thinking.length ?? 0;

  useEffect(() => {
    if (!showScrollBtn) {
      scrollToBottom(!isStreaming);
    }
  }, [
    localMessages.length,
    isStreaming,
    streamingContentLen,
    streamingThinkingLen,
    showScrollBtn,
    scrollToBottom,
  ]);

  const handleViewportScroll = useCallback(() => {
    const el = viewportRef.current;
    if (!el) return;
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    setShowScrollBtn(distFromBottom > 140);
  }, []);

  const createConvMutation = useMutation({
    mutationFn: (_replace: boolean) =>
      api.createConversation({
        collection_name: activeCollection,
        title: t("chat.newChat"),
        model: selectedModel || chatMeta?.default_model || "",
      }),
    onSuccess: (conv, replace) => {
      qc.invalidateQueries({ queryKey: ["chat-conversations"] });
      navigate(conversationPath(conv.conversation_id), { replace });
      textareaRef.current?.focus();
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const deleteConvMutation = useMutation({
    mutationFn: (id: string) => api.deleteConversation(id),
    onSuccess: (_res, deletedId) => {
      qc.setQueryData<typeof conversations>(["chat-conversations", activeTenantId, currentUserId],
        (items) => items?.filter((item) => item.conversation_id !== deletedId));
      qc.invalidateQueries({ queryKey: ["chat-conversations"] });
      if (activeConvId === deletedId) navigate("/chat", { replace: true });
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

  const handleNewChat = useCallback((replace = false) => {
    if (createConvMutation.isPending) return;
    if (localMessages.length === 0 && activeConvId && !messagesPending && !messagesError) {
      toast(t("chat.alreadyNewChat"));
      textareaRef.current?.focus();
      return;
    }
    const streamsSnap = useChatStreamStore.getState().streams;
    const existingEmpty = conversations.find(
      (c) => (c.message_count ?? 0) === 0 && !streamsSnap[c.conversation_id]?.isStreaming,
    );
    if (existingEmpty) {
      navigate(conversationPath(existingEmpty.conversation_id), { replace });
      textareaRef.current?.focus();
      return;
    }
    createConvMutation.mutate(replace);
  }, [activeConvId, conversations, createConvMutation, localMessages.length, messagesError, messagesPending, navigate, t]);

  useEffect(() => {
    if (!newChatRequested || conversationsPending || tenantChanged || handledNewChat.current === locationKey) return;
    handledNewChat.current = locationKey;
    handleNewChat(true);
  }, [newChatRequested, conversationsPending, tenantChanged, locationKey, handleNewChat]);

  const promptPool = locale === "zh" ? CHAT_PROMPTS.zh : CHAT_PROMPTS.en;
  const visiblePrompts = Array.from({ length: CHAT_PROMPT_PAGE }, (_, index) => {
    return promptPool[(promptBatch * CHAT_PROMPT_PAGE + index) % promptPool.length];
  });

  const userTurns = useMemo(
    () => localMessages.filter((m) => m.role === "user"),
    [localMessages],
  );

  const toggleTool = useCallback((name: string) => {
    setToolChoices((prev) => ({ ...prev, [name]: !enabledTools.includes(name) }));
  }, [enabledTools]);

  const toggleSkill = useCallback((id: string) => {
    setSkillChoices((prev) => ({ ...prev, [id]: !enabledSkills.includes(id) }));
  }, [enabledSkills]);

  const toggleLineageId = useCallback((id: string) => {
    setSelectedLineageIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id],
    );
  }, []);

  const handleStop = () => {
    if (activeConvId) {
      void stopStream(activeConvId);
    }
  };

  const handleSend = useCallback(
    async (presetPrompt?: string) => {
      const text = (presetPrompt ?? input).trim();
      if ((!text && attachedFiles.length === 0) || isStreaming || createConvMutation.isPending
          || (activeConvId && messagesPending)) return;

      let convId = activeConvId;
      let convTitle =
        conversations.find((c) => c.conversation_id === convId)?.title || text.slice(0, 36);
      if (!convId) {
        try {
          const created = await api.createConversation({
            collection_name: activeCollection,
            title: t("chat.newChat"),
            model: selectedModel || chatMeta?.default_model || "",
          });
          convId = created.conversation_id;
          convTitle = created.title;
          navigate(conversationPath(convId), { replace: newChatRequested });
          qc.invalidateQueries({ queryKey: ["chat-conversations"] });
        } catch (err) {
          toast.error(err instanceof Error ? err.message : String(err));
          return;
        }
      }

      const filesToSend = presetPrompt ? [] : [...attachedFiles];
      if (!presetPrompt) {
        setInput("");
        setAttachedFiles([]);
      }
      setShowScrollBtn(false);
      setTickSec(0);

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
    },
    [
      activeCollection,
      activeConvId,
      navigate,
      newChatRequested,
      messagesPending,
      createConvMutation.isPending,
      attachedFiles,
      chatMeta?.default_model,
      conversations,
      effectiveCollections,
      enabledSkills,
      enabledTools,
      input,
      isStreaming,
      qc,
      reasoningEffort,
      saveToKb,
      selectedLineageIds,
      selectedModel,
      startStream,
      t,
    ],
  );

  // Clean regenerate: delete the old assistant reply (and its paired user message if last) before resending
  const handleRegenerate = useCallback(
    async (prompt: string, assistantMessageId: string) => {
      if (!activeConvId || isStreaming) return;
      if (!assistantMessageId.startsWith("tmp-")) {
        try {
          await api.deleteChatMessage(activeConvId, assistantMessageId);
          const idx = fetchedMessages.findIndex((m) => m.message_id === assistantMessageId);
          if (idx > 0 && fetchedMessages[idx - 1]?.role === "user") {
            const pairedUser = fetchedMessages[idx - 1];
            if (pairedUser.content === prompt && !pairedUser.message_id.startsWith("tmp-")) {
              await api.deleteChatMessage(activeConvId, pairedUser.message_id);
            }
          }
          clearCompletedStream(activeConvId);
          await qc.invalidateQueries({ queryKey: ["chat-messages", activeConvId] });
        } catch {
          // Proceed with regeneration even if cleanup fails
        }
      }
      await handleSend(prompt);
    },
    [activeConvId, clearCompletedStream, fetchedMessages, handleSend, isStreaming, qc],
  );

  const handleRegenerateUser = useCallback(
    async (prompt: string, userMessageId: string) => {
      if (!activeConvId || isStreaming) return;
      const idx = localMessages.findIndex((m) => m.message_id === userMessageId);
      const next = idx >= 0 ? localMessages[idx + 1] : undefined;
      if (next?.role === "assistant") {
        await handleRegenerate(prompt, next.message_id);
        return;
      }
      if (!userMessageId.startsWith("tmp-")) {
        try {
          await api.deleteChatMessage(activeConvId, userMessageId);
          clearCompletedStream(activeConvId);
          await qc.invalidateQueries({ queryKey: ["chat-messages", activeConvId] });
        } catch {
          // Proceed with regeneration even if cleanup fails
        }
      }
      await handleSend(prompt);
    },
    [activeConvId, clearCompletedStream, handleRegenerate, handleSend, isStreaming, localMessages, qc],
  );

  const registerMessageRef = useCallback((id: string, el: HTMLDivElement | null) => {
    messageRefs.current[id] = el;
  }, []);

  const handleDeleteMsgRequest = useCallback((id: string, preview: string) => {
    setDeleteConfirm({ kind: "message", id, preview });
  }, []);

  const handleOpenCitation = useCallback(
    (citation: KbDocumentCitation) => {
      setPreviewDoc({
        collection: citation.collection || effectiveCollections[0] || activeCollection,
        lineageId: citation.lineageId,
        version: citation.version,
        sectionPath: citation.sectionPath,
        title: citation.label,
      });
    },
    [activeCollection, effectiveCollections],
  );

  const effortOptions: { id: ReasoningEffort; label: string }[] = [
    { id: "default", label: t("chat.effortDefault") },
    { id: "off", label: t("chat.thinkOff") },
    { id: "low", label: t("chat.thinkLow") },
    { id: "medium", label: t("chat.thinkMedium") },
    { id: "high", label: t("chat.thinkHigh") },
  ];

  const deepThinkActive = reasoningEffort !== "off" && reasoningEffort !== "default";
  const webSearchConfigured = Boolean(chatMeta?.web_search_configured);
  const activeToolsAndSkillsCount =
    enabledTools.filter((name) => chatMeta?.tools?.find((tool) => tool.name === name)?.configured !== false).length +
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

  const activeConvTitle = useMemo(() => {
    const found = conversations.find((c) => c.conversation_id === activeConvId);
    return found?.title || t("chat.newChat");
  }, [conversations, activeConvId, t]);

  const disclosureRoute = syncDisclosureRoute({
    session: `${activeConvId ?? ""}:${locationKey}`,
    conversationId: activeConvId,
    activeUserMessageId: activeStream?.userMsg.message_id ?? null,
    activeAssistantMessageId: activeStream?.assistantMsg.message_id ?? null,
  });

  if (activeConvId && messagesError) {
    const unavailable = messagesError instanceof ApiError && [403, 404].includes(messagesError.status);
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 p-6 text-center">
        <p role="alert" className="text-sm text-fg-secondary">{t(unavailable ? "chat.conversationUnavailable" : "chat.conversationLoadFailed")}</p>
        <Button variant="secondary" onClick={() => unavailable ? navigate("/chat", { replace: true }) : void refetchMessages()}>
          {t(unavailable ? "chat.conversations" : "common.retry")}
        </Button>
      </div>
    );
  }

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
        addAttachments(files);
      }}
    >
      {/* Main Flat Chat Stream Surface */}
      <div className="group/chat relative flex min-w-0 flex-1 flex-col overflow-hidden bg-canvas">
        <div className="pointer-events-none absolute left-2 top-2 z-20 flex items-center gap-1 opacity-0 transition-opacity duration-150 group-hover/chat:pointer-events-auto group-hover/chat:opacity-100 focus-within:pointer-events-auto focus-within:opacity-100 [@media(hover:none)]:pointer-events-auto [@media(hover:none)]:opacity-100">
          <button
            type="button"
            onClick={() => handleNewChat()}
            disabled={createConvMutation.isPending || isStreaming}
            aria-label={t("chat.newChat")}
            title={t("chat.newChat")}
            className="inline-flex h-8 w-8 items-center justify-center rounded-full bg-card/90 text-fg-secondary shadow-sm ring-1 ring-hairline backdrop-blur-sm hover:bg-muted hover:text-fg disabled:opacity-45"
          >
            <Plus className="h-4 w-4" />
          </button>
          <button
            type="button"
            onClick={() => setExportOpen(true)}
            disabled={!activeConvId || localMessages.length === 0}
            aria-label={t("chat.export")}
            title={t("chat.export")}
            className="inline-flex h-8 w-8 items-center justify-center rounded-full bg-card/90 text-fg-secondary shadow-sm ring-1 ring-hairline backdrop-blur-sm hover:bg-muted hover:text-fg disabled:opacity-45"
          >
            <Download className="h-4 w-4" />
          </button>
          {!demoMode && (
            <button
              type="button"
              onClick={() => setShareOpen(true)}
              disabled={!activeConvId || localMessages.length === 0}
              aria-label={t("share.button")}
              title={t("share.button")}
              className="inline-flex h-8 w-8 items-center justify-center rounded-full bg-card/90 text-fg-secondary shadow-sm ring-1 ring-hairline backdrop-blur-sm hover:bg-muted hover:text-fg disabled:opacity-45"
            >
              <Share2 className="h-4 w-4" />
            </button>
          )}
        </div>
        {userTurns.length > 0 && (
          <div className="pointer-events-none absolute right-2 top-2 z-20 opacity-0 transition-opacity duration-150 group-hover/chat:pointer-events-auto group-hover/chat:opacity-100 focus-within:pointer-events-auto focus-within:opacity-100 [@media(hover:none)]:pointer-events-auto [@media(hover:none)]:opacity-100 xl:hidden">
            <button
              type="button"
              onClick={() => setMobileJumpOpen(true)}
              aria-label={t("chat.quickJump")}
              title={t("chat.quickJump")}
              className="inline-flex h-8 w-8 items-center justify-center rounded-full bg-card/90 text-fg-secondary shadow-sm ring-1 ring-hairline backdrop-blur-sm hover:bg-muted hover:text-fg"
            >
              <ListTree className="h-4 w-4" />
            </button>
          </div>
        )}

        {/* Top subtle notice if chat LLM not configured */}
        {chatMeta && !chatMeta.llm_configured && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline bg-sidebar/60 py-1.5 pl-28 pr-3.5 text-xs text-fg-secondary sm:pl-32 sm:pr-4">
            <span>{demoMode ? t("demo.chatNotice") : t("chat.noLlmNotice")}</span>
            {!demoMode && (
              <Button variant="secondary" size="sm" onClick={() => navigate("/settings/models")}>
                {t("chat.goSettings")}
              </Button>
            )}
          </div>
        )}

        {/* Messages Viewport */}
        <div
          ref={viewportRef}
          onScroll={handleViewportScroll}
          className="relative min-h-0 flex-1 overflow-y-auto overscroll-y-contain px-3 sm:px-4 pt-4 sm:pt-6 pb-4 sm:pb-8"
        >
          <div
            className={cn(
              "mx-auto max-w-[780px]",
              localMessages.length === 0 ? "flex min-h-full flex-col justify-center" : "space-y-5 sm:space-y-6",
            )}
          >
            {activeConvId && messagesPending ? (
              <p role="status" className="text-center text-sm text-fg-muted">{t("common.loading")}</p>
            ) : localMessages.length === 0 ? (
              <div className="flex flex-col items-center justify-center pt-4 sm:pt-16 pb-4 sm:pb-6 text-center">
                <div className="mb-3 sm:mb-4 flex h-12 w-12 sm:h-14 sm:w-14 items-center justify-center rounded-2xl border border-hairline bg-card shadow-sm">
                  <BrandLogo className="h-8 w-8 sm:h-9 sm:w-9" />
                </div>
                <h2 className="text-base sm:text-lg font-semibold tracking-tight text-fg">
                  {t("chat.emptyTitle")}
                </h2>
                <p className="mt-1.5 max-w-md text-xs sm:text-[13px] leading-relaxed text-fg-muted">
                  {t("chat.emptyDesc")}
                </p>

                <div className="mt-5 sm:mt-7 grid w-full max-w-2xl grid-cols-1 gap-2 sm:gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
                  {visiblePrompts.map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      onClick={() => void handleSend(prompt)}
                      className="rounded-xl sm:rounded-2xl border border-hairline bg-card/85 p-3 sm:p-3.5 text-left text-xs leading-relaxed text-fg-secondary hover:border-hairline-strong hover:bg-card hover:text-fg hover:shadow-xs transition-all cursor-pointer"
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
                <button
                  type="button"
                  onClick={() => setPromptBatch((batch) => batch + 1)}
                  className="mt-3 text-xs font-medium text-fg-muted hover:text-fg"
                >
                  {t("chat.shufflePrompts")}
                </button>
              </div>
            ) : (
              localMessages.map((msg, idx) => {
                const isLast = idx === localMessages.length - 1;
                const isLastStreaming = isStreaming && isLast;
                const elapsedSec = isLastStreaming
                  ? tickSec || (activeStream?.thinkDurationSec ?? 0)
                  : activeStream && msg.message_id === activeStream.assistantMsg.message_id
                    ? activeStream.thinkDurationSec
                    : 0;

                const timeline = assistantTimelineIdentity(
                  activeConvId ?? "",
                  msg.message_id,
                  activeStream?.userMsg.message_id ?? null,
                  activeStream?.assistantMsg.message_id ?? null,
                  disclosureRoute,
                );
                return (
                  <ChatMessageItem
                    key={timeline.key}
                    msg={msg}
                    isLast={isLast}
                    isStreaming={isStreaming}
                    isLastStreaming={isLastStreaming}
                    elapsedSec={elapsedSec}
                    prevUserPrompt={prevUserPromptByIdx[idx]}
                    followUps={isLast && chatMeta?.model_purposes?.follow_ups !== false
                      ? (followUps.length ? followUps : msg.follow_ups ?? EMPTY_FOLLOW_UPS) : EMPTY_FOLLOW_UPS}
                    onRegisterRef={registerMessageRef}
                    onRegenerate={handleRegenerate}
                    onRegenerateUser={handleRegenerateUser}
                    onDeleteRequest={handleDeleteMsgRequest}
                    onSelectFollowUp={handleSend}
                    onOpenCitation={handleOpenCitation}
                    disclosureSession={disclosureRoute.session}
                    watchedLive={timeline.watchedLive}
                  />
                );
              })
            )}
            <div ref={scrollBottomRef} />
          </div>
        </div>

        {/* Sticky Floating DeepSeek / ChatGPT Desktop Capsule Composer */}
        <div className="relative z-10 bg-gradient-to-t from-canvas via-canvas/95 to-transparent px-2.5 sm:px-4 pt-1.5 sm:pt-2 pb-2.5 sm:pb-4">
          {/* Scroll-to-Bottom Floating Pill (absolute above composer so it never shifts viewport height) */}
          {showScrollBtn && localMessages.length > 0 && (
            <div className="pointer-events-none absolute -top-11 left-0 right-0 z-20 flex justify-center">
              <button
                type="button"
                onClick={() => scrollToBottom(true)}
                aria-label={t("chat.scrollToBottom")}
                title={t("chat.scrollToBottom")}
                className="pointer-events-auto flex h-8 w-8 items-center justify-center rounded-full border border-hairline-strong bg-card/95 text-fg-secondary shadow-md hover:bg-muted hover:text-fg transition-all cursor-pointer"
              >
                <ArrowDown className="h-4 w-4" />
              </button>
            </div>
          )}

          <div className="@container/composer mx-auto max-w-[780px]">
            <div
              onClick={(e) => {
                if (e.target === e.currentTarget) textareaRef.current?.focus();
              }}
              className="rounded-[20px] sm:rounded-[24px] border border-hairline-strong/80 bg-card/95 shadow-[0_6px_24px_rgba(0,0,0,0.05)] dark:shadow-[0_8px_28px_rgba(0,0,0,0.4)] transition-shadow focus-within:border-hairline-strong focus-within:shadow-[0_8px_30px_rgba(0,0,0,0.08)]"
            >
              {/* Thumbnail Attachment Strip */}
              {attachmentPreviews.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 px-3 sm:px-3.5 pt-2.5 sm:pt-3">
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
                          aria-label={`Remove ${file.name}`}
                          onClick={() =>
                            setAttachedFiles((prev) => prev.filter((_, i) => i !== idx))
                          }
                          className="absolute right-1 top-1 flex h-5 w-5 sm:h-4 sm:w-4 items-center justify-center rounded-full bg-fg/85 text-canvas opacity-100 sm:opacity-0 sm:group-hover:opacity-100 transition-opacity cursor-pointer"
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
                          aria-label={`Remove ${file.name}`}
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
                      <Switch
                        size="sm"
                        checked={saveToKb}
                        onChange={(e) => setSaveToKb(e.target.checked)}
                      />
                      {t("chat.saveToKb")}
                    </label>
                  )}
                </div>
              )}

              {demoMode && activeConvId === "demo-showcase-conversation" && (
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline bg-sidebar/70 px-3.5 py-2 text-xs text-fg-secondary">
                  <span>{t("demo.showcaseReadOnly")}</span>
                  <Button
                    type="button"
                    variant="primary"
                    size="sm"
                    onClick={() => handleNewChat()}
                    className="h-7 rounded-lg px-2.5 text-[11.5px]"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    {t("demo.startNewChat")}
                  </Button>
                </div>
              )}

              {/* Auto-Growing Mirror Textarea */}
              <div className="relative w-full">
                <textarea
                  ref={textareaRef}
                  rows={1}
                  value={input}
                  disabled={demoMode && activeConvId === "demo-showcase-conversation"}
                  onChange={(e) => setInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                      e.preventDefault();
                      void handleSend();
                    }
                  }}
                  onPaste={(e) => {
                    if (demoMode) return;
                    const files = Array.from(e.clipboardData.files || []);
                    if (files.length > 0) {
                      e.preventDefault();
                      addAttachments(files);
                    }
                  }}
                  placeholder={t("chat.placeholder")}
                  className="absolute inset-0 h-full w-full resize-none bg-transparent px-3.5 sm:px-4 pt-3 sm:pt-3.5 pb-1 text-base sm:text-[14px] leading-6 text-fg placeholder:text-fg-muted focus:outline-none"
                />
                <div
                  aria-hidden="true"
                  className="pointer-events-none invisible min-h-[44px] sm:min-h-[52px] max-h-[160px] sm:max-h-[220px] w-full overflow-y-auto whitespace-pre-wrap break-words px-3.5 sm:px-4 pt-3 sm:pt-3.5 pb-1 text-base sm:text-[14px] leading-6"
                >
                  {`${input || " "}\n`}
                </div>
              </div>

              {/* Bottom Pill Controls Row (Horizontally scrollable pills on mobile so Send stays pinned right) */}
              <div className="flex items-center justify-between gap-1.5 sm:gap-2 px-2.5 sm:px-3 pt-1 pb-2 sm:pt-1.5 sm:pb-2.5">
                <div className="flex min-w-0 flex-1 items-center gap-1 @min-[650px]/composer:gap-1.5 flex-wrap">
                  {/* DeepThink Pill Switcher */}
                  <DropdownMenu.Root>
                    <DropdownMenu.Trigger asChild>
                      <button
                        type="button"
                        aria-label={t("chat.deepThinking")}
                        title={t("chat.deepThinking")}
                        className={cn(
                          "inline-flex h-8 shrink-0 items-center justify-center gap-1.5 rounded-full border w-8 @min-[650px]/composer:w-auto @min-[650px]/composer:px-3 text-xs font-medium whitespace-nowrap transition-colors cursor-pointer",
                          deepThinkActive
                            ? "border-delta-shifted/40 bg-delta-shifted/10 text-delta-shifted hover:bg-delta-shifted/15"
                            : "border-hairline bg-transparent text-fg-secondary hover:bg-muted hover:text-fg",
                        )}
                      >
                        <Brain className="h-3.5 w-3.5 shrink-0" />
                        <span className="hidden @min-[650px]/composer:inline">{t("chat.deepThinking")}</span>
                        {(
                          <span className="hidden @min-[650px]/composer:inline text-[10.5px] opacity-80">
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
                        aria-label={selectedModel || chatMeta?.models?.[0]?.id || t("chat.configuredModels")}
                        title={selectedModel || chatMeta?.models?.[0]?.id || t("chat.configuredModels")}
                        className="inline-flex h-8 shrink-0 items-center justify-center gap-1.5 rounded-full border border-hairline bg-transparent w-8 @min-[650px]/composer:w-auto @min-[650px]/composer:px-3 text-xs text-fg-secondary hover:border-hairline-strong hover:bg-muted hover:text-fg transition-colors cursor-pointer"
                      >
                        <AiModelIcon
                          model={selectedModel || chatMeta?.models?.[0]?.id}
                          size={14}
                        />
                        <span className="hidden @min-[650px]/composer:inline max-w-[160px] truncate font-mono text-[11.5px]">
                          {selectedModel ||
                            chatMeta?.models?.[0]?.id ||
                            t("chat.modelUnconfigured")}
                        </span>
                        <ChevronDown className="hidden @min-[650px]/composer:block h-3 w-3 shrink-0 text-fg-muted" />
                      </button>
                    </DropdownMenu.Trigger>
                    <DropdownMenu.Portal>
                      <DropdownMenu.Content
                        align="start"
                        sideOffset={6}
                        className="popover-anim z-50 w-[min(18rem,calc(100vw-1.5rem))] rounded-xl border border-hairline-strong bg-elevated p-1.5 shadow-xl space-y-1"
                      >
                        <div className="px-2 py-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                          {t("chat.configuredModels")}
                        </div>
                        {(chatMeta?.models ?? []).length === 0 ? (
                          <div className="px-2.5 py-2 text-xs text-fg-muted">
                            {t("chat.noConfiguredModels")}
                          </div>
                        ) : (
                          <div className="max-h-60 overflow-y-auto space-y-0.5">
                            {(chatMeta?.models ?? []).map((m) => (
                              <DropdownMenu.Item
                                key={m.id}
                                onSelect={() => setSelectedModel(m.id)}
                                className="flex items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                              >
                                <span className="flex items-center gap-2 min-w-0">
                                  <AiModelIcon model={m.id} size={14} />
                                  <span className="truncate font-mono text-[11.5px]">{m.label}</span>
                                </span>
                                {selectedModel === m.id && (
                                  <Check className="h-3.5 w-3.5 shrink-0 text-delta-reused" />
                                )}
                              </DropdownMenu.Item>
                            ))}
                          </div>
                        )}
                        <div className="border-t border-hairline pt-1">
                          <DropdownMenu.Item
                            onSelect={() => navigate("/settings/models")}
                            className="flex items-center justify-between rounded-lg px-2.5 py-1.5 text-xs text-fg-secondary outline-none hover:bg-muted hover:text-fg cursor-pointer"
                          >
                            <span>{t("chat.manageModelsInSettings")}</span>
                            <ExternalLink className="h-3 w-3" />
                          </DropdownMenu.Item>
                        </div>
                      </DropdownMenu.Content>
                    </DropdownMenu.Portal>
                  </DropdownMenu.Root>

                  {/* Search Scope Pill */}
                  <button
                    type="button"
                    onClick={() => setScopeModalOpen(true)}
                    aria-label={scopeBadgeLabel}
                    title={scopeBadgeLabel}
                    className={cn(
                      "inline-flex h-8 shrink-0 items-center justify-center gap-1.5 rounded-full border w-8 @min-[650px]/composer:w-auto @min-[650px]/composer:px-3 text-xs font-medium whitespace-nowrap transition-colors cursor-pointer",
                      effectiveCollections.length > 1 || selectedLineageIds.length > 0
                        ? "border-delta-shifted/40 bg-delta-shifted/10 text-delta-shifted hover:bg-delta-shifted/15"
                        : "border-hairline bg-transparent text-fg-secondary hover:border-hairline-strong hover:bg-muted hover:text-fg",
                    )}
                  >
                    <Database className="h-3.5 w-3.5 shrink-0" />
                    <span className="hidden @min-[650px]/composer:inline max-w-[120px] truncate">{scopeBadgeLabel}</span>
                  </button>

                  {/* Unified Tools & Skills Pill */}
                  <button
                    type="button"
                    onClick={() => setToolsModalOpen(true)}
                    aria-label={t("chat.toolsSkills")}
                    title={t("chat.toolsSkills")}
                    className={cn(
                      "inline-flex h-8 shrink-0 items-center justify-center gap-1.5 rounded-full border w-8 @min-[650px]/composer:w-auto @min-[650px]/composer:px-3 text-xs font-medium whitespace-nowrap transition-colors cursor-pointer",
                      activeToolsAndSkillsCount > 0
                        ? "border-hairline bg-sidebar/80 text-fg hover:border-hairline-strong"
                        : "border-hairline bg-transparent text-fg-secondary hover:bg-muted hover:text-fg",
                    )}
                  >
                    <Wrench className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                    <span className="hidden @min-[650px]/composer:inline">{t("chat.toolsSkills")}</span>
                    <span className="hidden @min-[650px]/composer:inline rounded-full bg-muted px-1.5 py-0.2 font-mono text-[10px] text-fg-secondary">
                      {activeToolsAndSkillsCount}
                    </span>
                  </button>
                </div>

                {/* Right Action Icons + Circular Send / Stop Button */}
                <div className="flex shrink-0 items-center gap-1 sm:gap-1.5">
                  {userTurns.length > 0 && (
                    <button
                      type="button"
                      aria-label={t("chat.quickJump")}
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

                  {!demoMode && (
                    <>
                      <input
                        ref={fileInputRef}
                        type="file"
                        multiple
                        accept=".png,.jpg,.jpeg,.webp,.gif,.bmp,.pdf,.md,.markdown,.txt,.docx,.csv"
                        className="hidden"
                        onChange={(e) => {
                          const picked = Array.from(e.target.files || []);
                          addAttachments(picked);
                          e.target.value = "";
                        }}
                      />
                      <button
                        type="button"
                        onClick={() => fileInputRef.current?.click()}
                        aria-label={t("chat.attach")}
                        title={t("chat.attach")}
                        className="inline-flex h-8 w-8 items-center justify-center rounded-full text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
                      >
                        <Paperclip className="h-4 w-4" />
                      </button>
                    </>
                  )}

                  {isStreaming ? (
                    <button
                      type="button"
                      onClick={handleStop}
                      aria-label={t("chat.stop")}
                      title={t("chat.stop")}
                      className="flex h-8 w-8 items-center justify-center rounded-full bg-delta-danger text-white shadow-xs hover:opacity-90 transition-opacity cursor-pointer"
                    >
                      <Square className="h-3 w-3 fill-current" />
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={!input.trim() && attachedFiles.length === 0}
                      onClick={() => void handleSend()}
                      aria-label={t("chat.send")}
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

      {/* Cited Knowledge Base Document Side Preview Panel (Desktop split-pane + Mobile slide-over) */}
      {previewDoc && (
        <>
          <div
            className="fixed inset-0 z-40 bg-black/45 backdrop-blur-[2px] lg:hidden"
            onClick={() => setPreviewDoc(null)}
          />
          <aside className="fixed inset-y-0 right-0 z-50 flex w-full max-w-full sm:max-w-[440px] flex-col border-l border-hairline bg-canvas shadow-2xl lg:static lg:z-auto lg:w-[420px] lg:shrink-0 lg:shadow-none">
            <DocumentReaderBody target={previewDoc} onClose={() => setPreviewDoc(null)} />
          </aside>
        </>
      )}

      {/* Mobile / Tablet Quick Jump Outline Slide-Over */}
      {mobileJumpOpen && userTurns.length > 0 && (
        <div className="fixed inset-0 z-40 flex justify-end xl:hidden">
          <div
            className="fixed inset-0 bg-black/45 backdrop-blur-[2px]"
            onClick={() => setMobileJumpOpen(false)}
          />
          <aside className="relative z-10 flex h-full w-[min(280px,84vw)] flex-col border-l border-hairline bg-card p-3 pt-safe pb-safe shadow-2xl">
            <div className="mb-2 flex items-center justify-between pt-2 text-[11px] font-medium uppercase tracking-wider text-fg-muted">
              <span className="flex items-center gap-1.5">
                <ListTree className="h-3.5 w-3.5" />
                {t("chat.quickJump")} ({userTurns.length})
              </span>
              <button
                type="button"
                aria-label="Close outline"
                onClick={() => setMobileJumpOpen(false)}
                className="rounded-lg p-1.5 hover:bg-muted hover:text-fg cursor-pointer"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="flex-1 space-y-1 overflow-y-auto">
              {userTurns.map((turn, idx) => (
                <button
                  key={`m-jump-${turn.message_id}`}
                  type="button"
                  onClick={() => {
                    setMobileJumpOpen(false);
                    messageRefs.current[turn.message_id]?.scrollIntoView({
                      behavior: "smooth",
                      block: "start",
                    });
                  }}
                  className="flex w-full items-start gap-2 rounded-lg px-2.5 py-2 text-left text-xs text-fg-secondary hover:bg-muted/70 hover:text-fg transition-colors cursor-pointer"
                >
                  <span className="shrink-0 font-mono text-[10.5px] text-fg-muted">
                    {idx + 1}.
                  </span>
                  <span className="line-clamp-2 leading-snug">{turn.content}</span>
                </button>
              ))}
            </div>
          </aside>
        </div>
      )}

      {/* Animated Flat Right Quick Jump Outline Rail */}
      <aside
        aria-hidden={!(showJumpRail && userTurns.length > 0 && !previewDoc)}
        className={cn(
          "hidden xl:flex shrink-0 flex-col bg-sidebar/30 overflow-hidden transition-[width,opacity] duration-200 ease-out",
          showJumpRail && userTurns.length > 0 && !previewDoc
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
              aria-label="Close outline"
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
      <ConfirmDialog
        open={Boolean(deleteConfirm)}
        onOpenChange={(open) => {
          if (!open) setDeleteConfirm(null);
        }}
        title={
          deleteConfirm?.kind === "conversation"
            ? t("chat.confirmDeleteChatTitle")
            : t("chat.confirmDeleteMsgTitle")
        }
        description={
          deleteConfirm?.kind === "conversation"
            ? t("chat.confirmDeleteChatDesc")
            : t("chat.confirmDeleteMsgDesc")
        }
        preview={deleteConfirm?.preview}
        cancelLabel={t("shell.cancel")}
        confirmLabel={t("chat.confirmDeleteBtn")}
        pending={deleteConvMutation.isPending || deleteMsgMutation.isPending}
        onConfirm={() => {
          if (!deleteConfirm) return;
          if (deleteConfirm.kind === "conversation") {
            deleteConvMutation.mutate(deleteConfirm.id);
          } else if (activeConvId) {
            deleteMsgMutation.mutate({ convId: activeConvId, msgId: deleteConfirm.id });
          }
        }}
      />

      {/* Unified Tools & Skills Modal */}
      <ToolsSkillsModal
        open={toolsModalOpen}
        onOpenChange={setToolsModalOpen}
        chatMeta={chatMeta}
        webSearchConfigured={webSearchConfigured}
        enabledTools={enabledTools}
        enabledSkills={enabledSkills}
        onToggleTool={toggleTool}
        onToggleSkill={toggleSkill}
      />

      {/* Search Scope Modal */}
      <SearchScopeModal
        open={scopeModalOpen}
        onOpenChange={setScopeModalOpen}
        activeCollection={activeCollection}
        allCollections={allCollections}
        effectiveCollections={effectiveCollections}
        scopedDocuments={scopedDocuments}
        selectedLineageIds={selectedLineageIds}
        onSelectAllCollections={() => {
          setScopeCustomized(true);
          setSelectedCollections(allCollections.map((c) => c.name));
        }}
        onResetCurrentCollection={() => {
          setScopeCustomized(false);
          setSelectedCollections([activeCollection]);
          setSelectedLineageIds([]);
        }}
        onToggleCollection={(name) => {
          setScopeCustomized(true);
          setSelectedCollections((prev) => {
            const exists = prev.includes(name);
            if (exists) {
              const next = prev.filter((n) => n !== name);
              return next.length > 0 ? next : [name];
            }
            return [...prev, name];
          });
        }}
        onToggleLineageId={toggleLineageId}
        onClearLineageIds={() => setSelectedLineageIds([])}
      />
      <ShareConversationDialog
        conversationId={activeConvId}
        title={activeConvTitle}
        open={shareOpen}
        onOpenChange={setShareOpen}
      />
      <ExportConversationDialog
        open={exportOpen}
        onOpenChange={setExportOpen}
        title={activeConvTitle}
        messages={localMessages}
      />
    </div>
  );
}
