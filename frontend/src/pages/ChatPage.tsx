import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowUp,
  Brain,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Cpu,
  FileText,
  Image as ImageIcon,
  ListTree,
  Loader2,
  MessageSquare,
  Paperclip,
  Pencil,
  Plus,
  Sparkles,
  Square,
  Trash2,
  Wrench,
  X,
  XCircle,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import type {
  ChatMessage,
  ChatToolCallRecord,
  ReasoningEffort,
} from "@/api/types";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { Badge, Button, Card, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn, formatMs } from "@/lib/utils";
import { useWorkspaceStore } from "@/stores/workspaceStore";

function ThinkingCard({
  thinking,
  isStreaming,
}: {
  thinking: string;
  isStreaming: boolean;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(isStreaming);

  useEffect(() => {
    if (isStreaming) setOpen(true);
  }, [isStreaming]);

  if (!thinking) return null;

  return (
    <div className="mb-2.5 overflow-hidden rounded-lg border border-hairline bg-sidebar/60">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center justify-between px-3 py-1.5 text-[11.5px] text-fg-secondary hover:bg-muted/50 transition-colors cursor-pointer"
      >
        <span className="flex items-center gap-1.5 font-medium">
          <Brain className={cn("h-3.5 w-3.5 text-fg-muted", isStreaming && "animate-pulse")} />
          {isStreaming ? t("chat.thinkingLive") : t("chat.thinkingProcess")}
        </span>
        {open ? (
          <ChevronDown className="h-3.5 w-3.5 text-fg-muted" />
        ) : (
          <ChevronRight className="h-3.5 w-3.5 text-fg-muted" />
        )}
      </button>
      {open && (
        <div className="max-h-60 overflow-y-auto border-t border-hairline px-3 py-2.5 text-xs leading-relaxed text-fg-muted whitespace-pre-wrap">
          {thinking}
        </div>
      )}
    </div>
  );
}

function ToolCallItem({ tool }: { tool: ChatToolCallRecord }) {
  const { t } = useI18n();
  const [expanded, setExpanded] = useState(false);

  const hits = Array.isArray(tool.result?.hits)
    ? (tool.result?.hits as Array<Record<string, unknown>>)
    : [];
  const summary =
    typeof tool.result?.summary === "string"
      ? tool.result.summary
      : typeof tool.result?.error === "string"
        ? tool.result.error
        : "";

  return (
    <div className="overflow-hidden rounded-lg border border-hairline bg-card">
      <button
        type="button"
        onClick={() => setExpanded((e) => !e)}
        className="flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left text-[11.5px] hover:bg-muted/50 transition-colors cursor-pointer"
      >
        <div className="flex items-center gap-2 min-w-0">
          {tool.status === "running" ? (
            <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-delta-shifted" />
          ) : tool.status === "error" ? (
            <XCircle className="h-3.5 w-3.5 shrink-0 text-delta-danger" />
          ) : (
            <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-delta-reused" />
          )}
          <span className="font-mono text-[11px] font-medium text-fg">
            {tool.status === "running"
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
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5 text-fg-muted" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 text-fg-muted" />
          )}
        </div>
      </button>

      {expanded && (
        <div className="space-y-2 border-t border-hairline bg-canvas/70 p-2.5 text-[11px]">
          <div className="font-mono text-[10.5px] text-fg-muted break-all">
            {JSON.stringify(tool.arguments)}
          </div>
          {hits.length > 0 ? (
            <div className="space-y-1.5">
              {hits.slice(0, 5).map((h, idx) => (
                <div
                  key={idx}
                  className="rounded border border-hairline bg-card p-2 space-y-1"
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
                  <p className="line-clamp-2 text-fg-secondary">{String(h.text ?? "")}</p>
                </div>
              ))}
            </div>
          ) : tool.result ? (
            <pre className="max-h-40 overflow-auto rounded border border-hairline bg-card p-2 font-mono text-[10.5px] text-fg-secondary">
              {JSON.stringify(tool.result, null, 2)}
            </pre>
          ) : null}
        </div>
      )}
    </div>
  );
}

export function ChatPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { locale, t } = useI18n();
  const { activeCollection } = useWorkspaceStore();

  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameText, setRenameText] = useState("");

  const [input, setInput] = useState("");
  const [selectedModel, setSelectedModel] = useState("");
  const [customModelInput, setCustomModelInput] = useState("");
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
  const [showJumpRail, setShowJumpRail] = useState(true);

  const [localMessages, setLocalMessages] = useState<ChatMessage[]>([]);
  const [isStreaming, setIsStreaming] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const scrollBottomRef = useRef<HTMLDivElement>(null);
  const messageRefs = useRef<Record<string, HTMLDivElement | null>>({});

  const { data: chatMeta } = useQuery({
    queryKey: ["chat-meta"],
    queryFn: api.getChatMeta,
  });

  const { data: conversations = [] } = useQuery({
    queryKey: ["chat-conversations"],
    queryFn: api.listConversations,
  });

  const { data: fetchedMessages } = useQuery({
    queryKey: ["chat-messages", activeConvId],
    queryFn: () => api.listChatMessages(activeConvId!),
    enabled: Boolean(activeConvId) && !isStreaming,
  });

  useEffect(() => {
    if (chatMeta?.default_model && !selectedModel) {
      setSelectedModel(chatMeta.default_model);
    }
  }, [chatMeta?.default_model, selectedModel]);

  useEffect(() => {
    if (!activeConvId && conversations.length > 0) {
      setActiveConvId(conversations[0].conversation_id);
    }
  }, [conversations, activeConvId]);

  useEffect(() => {
    if (fetchedMessages && !isStreaming) {
      setLocalMessages(fetchedMessages);
    }
  }, [fetchedMessages, isStreaming]);

  useEffect(() => {
    scrollBottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [localMessages.length, isStreaming]);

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
      setLocalMessages([]);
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
        setLocalMessages([]);
      }
    },
  });

  const userTurns = useMemo(
    () => localMessages.filter((m) => m.role === "user"),
    [localMessages],
  );

  const toggleItem = (list: string[], id: string, setter: (v: string[]) => void) => {
    setter(list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);
  };

  const handleStop = () => {
    abortRef.current?.abort();
    setIsStreaming(false);
  };

  const handleSend = async (presetPrompt?: string) => {
    const text = (presetPrompt ?? input).trim();
    if ((!text && attachedFiles.length === 0) || isStreaming) return;

    let convId = activeConvId;
    if (!convId) {
      const created = await api.createConversation({
        collection_name: activeCollection,
        title: text.slice(0, 36) || t("chat.newChat"),
        model: selectedModel || chatMeta?.default_model || "",
      });
      convId = created.conversation_id;
      setActiveConvId(convId);
      qc.invalidateQueries({ queryKey: ["chat-conversations"] });
    }

    const filesToSend = [...attachedFiles];
    setInput("");
    setAttachedFiles([]);

    const nowIso = new Date().toISOString();
    const optimisticUser: ChatMessage = {
      message_id: `tmp-u-${Date.now()}`,
      conversation_id: convId,
      role: "user",
      content: text,
      thinking: "",
      tool_calls: [],
      attachments: filesToSend.map((f) => ({
        name: f.name,
        mime_type: f.type,
        kind: f.type.startsWith("image/") ? "image" : "document",
        preview_uri: f.type.startsWith("image/") ? URL.createObjectURL(f) : undefined,
        size: f.size,
      })),
      model: selectedModel,
      reasoning_effort: reasoningEffort,
      created_at: nowIso,
    };

    const tempAsstId = `tmp-a-${Date.now()}`;
    const optimisticAsst: ChatMessage = {
      message_id: tempAsstId,
      conversation_id: convId,
      role: "assistant",
      content: "",
      thinking: "",
      tool_calls: [],
      attachments: [],
      model: selectedModel,
      reasoning_effort: reasoningEffort,
      created_at: nowIso,
    };

    setLocalMessages((prev) => [...prev, optimisticUser, optimisticAsst]);
    setIsStreaming(true);

    const fd = new FormData();
    fd.append("message", text || "Analyze the attached files.");
    fd.append("collection_name", activeCollection);
    fd.append("model", selectedModel || chatMeta?.default_model || "");
    fd.append("reasoning_effort", reasoningEffort);
    fd.append("enabled_tools", JSON.stringify(enabledTools));
    fd.append("enabled_skills", JSON.stringify(enabledSkills));
    fd.append("save_attachments_to_kb", String(saveToKb));
    for (const f of filesToSend) {
      fd.append("files", f);
    }

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const resp = await fetch(`/api/v1/chat/conversations/${encodeURIComponent(convId)}/stream`, {
        method: "POST",
        body: fd,
        signal: controller.signal,
      });

      if (!resp.ok || !resp.body) {
        throw new Error(`HTTP ${resp.status}`);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";

        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (!line.startsWith("data:")) continue;
          const jsonStr = line.slice(5).trim();
          if (!jsonStr) continue;
          try {
            const ev = JSON.parse(jsonStr);
            if (ev.type === "thinking") {
              setLocalMessages((prev) =>
                prev.map((m) =>
                  m.message_id === tempAsstId
                    ? { ...m, thinking: m.thinking + String(ev.delta || "") }
                    : m,
                ),
              );
            } else if (ev.type === "content") {
              setLocalMessages((prev) =>
                prev.map((m) =>
                  m.message_id === tempAsstId
                    ? { ...m, content: m.content + String(ev.delta || "") }
                    : m,
                ),
              );
            } else if (ev.type === "tool_call") {
              const tc: ChatToolCallRecord = {
                id: ev.id,
                name: ev.name,
                arguments: ev.arguments || {},
                status: "running",
              };
              setLocalMessages((prev) =>
                prev.map((m) =>
                  m.message_id === tempAsstId
                    ? { ...m, tool_calls: [...m.tool_calls, tc] }
                    : m,
                ),
              );
            } else if (ev.type === "tool_result") {
              setLocalMessages((prev) =>
                prev.map((m) =>
                  m.message_id === tempAsstId
                    ? {
                        ...m,
                        tool_calls: m.tool_calls.map((tc) =>
                          tc.id === ev.id
                            ? {
                                ...tc,
                                result: ev.result,
                                latency_ms: ev.result?.latency_ms,
                                status: ev.result?.ok === false ? "error" : "done",
                              }
                            : tc,
                        ),
                      }
                    : m,
                ),
              );
            } else if (ev.type === "error") {
              toast.error(String(ev.message || "Chat error"));
              setLocalMessages((prev) =>
                prev.map((m) =>
                  m.message_id === tempAsstId
                    ? {
                        ...m,
                        content:
                          m.content || `> Error: ${String(ev.message || "Request failed")}`,
                      }
                    : m,
                ),
              );
            } else if (ev.type === "done" && ev.message) {
              setLocalMessages((prev) =>
                prev.map((m) => (m.message_id === tempAsstId ? ev.message : m)),
              );
            }
          } catch {
            // ignore malformed SSE fragment
          }
        }
      }
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        toast.error(err instanceof Error ? err.message : String(err));
      }
    } finally {
      setIsStreaming(false);
      abortRef.current = null;
      qc.invalidateQueries({ queryKey: ["chat-conversations"] });
      if (saveToKb) {
        qc.invalidateQueries({ queryKey: ["documents", activeCollection] });
        qc.invalidateQueries({ queryKey: ["collections"] });
      }
    }
  };

  const effortOptions: { id: ReasoningEffort; label: string }[] = [
    { id: "off", label: t("chat.thinkOff") },
    { id: "low", label: t("chat.thinkLow") },
    { id: "medium", label: t("chat.thinkMedium") },
    { id: "high", label: t("chat.thinkHigh") },
  ];

  return (
    <div className="flex h-full min-h-0 overflow-hidden bg-canvas">
      {/* Left Conversation History Sidebar */}
      <aside className="hidden md:flex w-[228px] shrink-0 flex-col border-r border-hairline bg-sidebar/55">
        <div className="p-2.5 border-b border-hairline">
          <Button
            variant="secondary"
            size="sm"
            className="w-full justify-start"
            onClick={() => createConvMutation.mutate()}
            disabled={createConvMutation.isPending}
          >
            <Plus className="h-3.5 w-3.5" />
            {t("chat.newChat")}
          </Button>
        </div>

        <div className="px-3 pt-2.5 pb-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
          {t("chat.conversations")}
        </div>

        <div className="flex-1 overflow-y-auto p-1.5 space-y-0.5">
          {conversations.length === 0 ? (
            <div className="px-2.5 py-6 text-center text-[11px] text-fg-muted">
              {t("chat.noConversations")}
            </div>
          ) : (
            conversations.map((conv) => {
              const active = conv.conversation_id === activeConvId;
              const isEditing = renamingId === conv.conversation_id;
              return (
                <div
                  key={conv.conversation_id}
                  onClick={() => {
                    if (!isStreaming) setActiveConvId(conv.conversation_id);
                  }}
                  className={cn(
                    "group flex items-center justify-between gap-1 rounded-md px-2.5 py-2 text-xs transition-colors cursor-pointer",
                    active
                      ? "bg-card text-fg border border-hairline shadow-2xs"
                      : "text-fg-secondary hover:bg-muted/60 border border-transparent",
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
                      className="w-full rounded border border-hairline-strong bg-canvas px-1.5 py-0.5 text-xs text-fg focus:outline-none"
                    />
                  ) : (
                    <>
                      <div className="flex items-center gap-2 min-w-0">
                        <MessageSquare className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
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
                          className="rounded p-1 text-fg-muted hover:bg-muted hover:text-fg cursor-pointer"
                        >
                          <Pencil className="h-3 w-3" />
                        </button>
                        <button
                          type="button"
                          title={t("chat.deleteChat")}
                          onClick={(e) => {
                            e.stopPropagation();
                            deleteConvMutation.mutate(conv.conversation_id);
                          }}
                          className="rounded p-1 text-fg-muted hover:bg-muted hover:text-delta-danger cursor-pointer"
                        >
                          <Trash2 className="h-3 w-3" />
                        </button>
                      </div>
                    </>
                  )}
                </div>
              );
            })
          )}
        </div>
      </aside>

      {/* Main Chat Stream + Composer */}
      <div className="flex min-w-0 flex-1 flex-col">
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
        <div className="relative min-h-0 flex-1 overflow-y-auto px-4 py-6">
          <div className="mx-auto max-w-3xl space-y-6">
            {localMessages.length === 0 ? (
              <div className="flex flex-col items-center justify-center py-16 text-center">
                <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-xl border border-hairline bg-sidebar">
                  <Sparkles className="h-5 w-5 text-fg" />
                </div>
                <h2 className="text-base font-semibold text-fg">{t("chat.emptyTitle")}</h2>
                <p className="mt-1.5 max-w-md text-xs leading-relaxed text-fg-muted">
                  {t("chat.emptyDesc")}
                </p>

                <div className="mt-6 grid w-full max-w-2xl grid-cols-1 gap-2 sm:grid-cols-3">
                  {[t("chat.prompt1"), t("chat.prompt2"), t("chat.prompt3")].map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      onClick={() => handleSend(prompt)}
                      className="rounded-lg border border-hairline bg-card p-3 text-left text-xs leading-relaxed text-fg-secondary hover:border-hairline-strong hover:bg-elevated/60 hover:text-fg transition-colors cursor-pointer"
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              localMessages.map((msg, idx) => {
                const isUser = msg.role === "user";
                const isLastStreaming = isStreaming && idx === localMessages.length - 1;
                return (
                  <div
                    key={msg.message_id}
                    ref={(el) => {
                      messageRefs.current[msg.message_id] = el;
                    }}
                    className={cn("flex flex-col", isUser ? "items-end" : "items-start")}
                  >
                    {isUser ? (
                      <div className="max-w-[85%] space-y-2 rounded-2xl rounded-tr-sm border border-hairline bg-elevated px-4 py-2.5 text-[13.5px] leading-relaxed text-fg">
                        {msg.attachments.length > 0 && (
                          <div className="flex flex-wrap gap-2 pb-1">
                            {msg.attachments.map((att, i) =>
                              att.kind === "image" && att.preview_uri ? (
                                <img
                                  key={i}
                                  src={att.preview_uri}
                                  alt={att.name}
                                  className="max-h-36 rounded-md border border-hairline object-contain"
                                />
                              ) : (
                                <Badge key={i} className="font-mono text-[10.5px]">
                                  <FileText className="h-3 w-3" /> {att.name}
                                </Badge>
                              ),
                            )}
                          </div>
                        )}
                        <div className="whitespace-pre-wrap">{msg.content}</div>
                      </div>
                    ) : (
                      <div className="w-full space-y-2">
                        {/* Thinking Process */}
                        <ThinkingCard
                          thinking={msg.thinking}
                          isStreaming={isLastStreaming && !msg.content}
                        />

                        {/* Real MCP Tool Calls */}
                        {msg.tool_calls.length > 0 && (
                          <div className="space-y-1.5">
                            {msg.tool_calls.map((tc) => (
                              <ToolCallItem key={tc.id} tool={tc} />
                            ))}
                          </div>
                        )}

                        {/* Rendered Markdown / LaTeX / Code / Mermaid */}
                        {msg.content ? (
                          <div className="pt-0.5">
                            <MarkdownRenderer content={msg.content} />
                          </div>
                        ) : isLastStreaming ? (
                          <div className="flex items-center gap-2 py-2 text-xs text-fg-muted">
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            <span>...</span>
                          </div>
                        ) : null}
                      </div>
                    )}
                  </div>
                );
              })
            )}
            <div ref={scrollBottomRef} />
          </div>
        </div>

        {/* Bottom Composer */}
        <div className="border-t border-hairline bg-canvas px-4 py-3">
          <div className="mx-auto max-w-3xl">
            <Card className="p-2.5 space-y-2 shadow-xs">
              {/* Attached Files Preview Strip */}
              {attachedFiles.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 px-1">
                  {attachedFiles.map((f, idx) => (
                    <div
                      key={`${f.name}-${idx}`}
                      className="inline-flex items-center gap-1.5 rounded-md border border-hairline bg-sidebar px-2 py-1 text-[11px] text-fg-secondary"
                    >
                      {f.type.startsWith("image/") ? (
                        <ImageIcon className="h-3 w-3 text-fg-muted" />
                      ) : (
                        <FileText className="h-3 w-3 text-fg-muted" />
                      )}
                      <span className="max-w-[140px] truncate">{f.name}</span>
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
                  ))}
                  {attachedFiles.some((f) => !f.type.startsWith("image/")) && (
                    <label className="inline-flex items-center gap-1.5 text-[11px] text-fg-muted cursor-pointer">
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

              {/* Textarea */}
              <textarea
                rows={2}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                    e.preventDefault();
                    handleSend();
                  }
                }}
                placeholder={t("chat.placeholder")}
                className="w-full resize-none bg-transparent px-1.5 py-1 text-[13.5px] leading-relaxed text-fg placeholder:text-fg-muted focus:outline-none"
              />

              {/* Controls Toolbar */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-hairline pt-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  {/* Attach File/Image */}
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
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => fileInputRef.current?.click()}
                    title={t("chat.attach")}
                    className="h-7 px-2 text-xs"
                  >
                    <Paperclip className="h-3.5 w-3.5" />
                  </Button>

                  {/* Model Switcher */}
                  <DropdownMenu.Root>
                    <DropdownMenu.Trigger asChild>
                      <button
                        type="button"
                        className="inline-flex h-7 items-center gap-1.5 rounded-md border border-hairline bg-sidebar px-2 text-[11.5px] text-fg-secondary hover:border-hairline-strong hover:text-fg cursor-pointer"
                      >
                        <Cpu className="h-3 w-3 text-fg-muted" />
                        <span className="max-w-[130px] truncate font-mono">
                          {selectedModel || chatMeta?.default_model || "qwen-plus"}
                        </span>
                        <ChevronDown className="h-3 w-3 text-fg-muted" />
                      </button>
                    </DropdownMenu.Trigger>
                    <DropdownMenu.Portal>
                      <DropdownMenu.Content
                        align="start"
                        sideOffset={6}
                        className="z-50 w-60 rounded-lg border border-hairline-strong bg-elevated p-1.5 shadow-xl space-y-1"
                      >
                        <div className="px-2 py-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                          {t("chat.model")}
                        </div>
                        {(chatMeta?.models ?? []).map((m) => (
                          <DropdownMenu.Item
                            key={m.id}
                            onSelect={() => setSelectedModel(m.id)}
                            className="flex items-center justify-between rounded-md px-2 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
                          >
                            <span className="truncate font-mono">{m.label}</span>
                            {selectedModel === m.id && (
                              <Check className="h-3.5 w-3.5 text-delta-reused" />
                            )}
                          </DropdownMenu.Item>
                        ))}
                        <div className="border-t border-hairline pt-1.5 px-1">
                          <form
                            onSubmit={(e) => {
                              e.preventDefault();
                              if (customModelInput.trim()) {
                                setSelectedModel(customModelInput.trim());
                                setCustomModelInput("");
                              }
                            }}
                          >
                            <Input
                              value={customModelInput}
                              onChange={(e) => setCustomModelInput(e.target.value)}
                              placeholder={t("chat.customModel")}
                              className="h-7 font-mono text-[11px]"
                            />
                          </form>
                        </div>
                      </DropdownMenu.Content>
                    </DropdownMenu.Portal>
                  </DropdownMenu.Root>

                  {/* Thinking Effort Switcher */}
                  <DropdownMenu.Root>
                    <DropdownMenu.Trigger asChild>
                      <button
                        type="button"
                        className="inline-flex h-7 items-center gap-1.5 rounded-md border border-hairline bg-sidebar px-2 text-[11.5px] text-fg-secondary hover:border-hairline-strong hover:text-fg cursor-pointer"
                      >
                        <Brain className="h-3 w-3 text-fg-muted" />
                        <span>
                          {t("chat.thinking")}:{" "}
                          {effortOptions.find((o) => o.id === reasoningEffort)?.label}
                        </span>
                      </button>
                    </DropdownMenu.Trigger>
                    <DropdownMenu.Portal>
                      <DropdownMenu.Content
                        align="start"
                        sideOffset={6}
                        className="z-50 w-40 rounded-lg border border-hairline-strong bg-elevated p-1 shadow-xl"
                      >
                        {effortOptions.map((opt) => (
                          <DropdownMenu.Item
                            key={opt.id}
                            onSelect={() => setReasoningEffort(opt.id)}
                            className="flex items-center justify-between rounded-md px-2 py-1.5 text-xs text-fg outline-none hover:bg-muted cursor-pointer"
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

                  {/* MCP Tools & Skills Selector */}
                  <DropdownMenu.Root>
                    <DropdownMenu.Trigger asChild>
                      <button
                        type="button"
                        className="inline-flex h-7 items-center gap-1.5 rounded-md border border-hairline bg-sidebar px-2 text-[11.5px] text-fg-secondary hover:border-hairline-strong hover:text-fg cursor-pointer"
                      >
                        <Wrench className="h-3 w-3 text-fg-muted" />
                        <span>{t("chat.toolsSkills")}</span>
                        <Badge className="px-1 py-0 text-[10px]">
                          {enabledTools.length + enabledSkills.length}
                        </Badge>
                      </button>
                    </DropdownMenu.Trigger>
                    <DropdownMenu.Portal>
                      <DropdownMenu.Content
                        align="start"
                        sideOffset={6}
                        className="z-50 w-72 rounded-lg border border-hairline-strong bg-elevated p-2 shadow-xl space-y-2"
                      >
                        <div>
                          <div className="px-1.5 pb-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                            {t("chat.mcpTools")}
                          </div>
                          <div className="space-y-0.5">
                            {(chatMeta?.tools ?? []).map((tool) => {
                              const on = enabledTools.includes(tool.name);
                              return (
                                <button
                                  key={tool.name}
                                  type="button"
                                  onClick={() =>
                                    toggleItem(enabledTools, tool.name, setEnabledTools)
                                  }
                                  className="flex w-full items-center justify-between rounded-md px-2 py-1.5 text-left text-xs hover:bg-muted cursor-pointer"
                                >
                                  <span className="font-mono text-[11.5px] text-fg">
                                    {tool.name}
                                  </span>
                                  <span
                                    className={cn(
                                      "h-3.5 w-3.5 rounded border flex items-center justify-center",
                                      on
                                        ? "border-fg bg-accent text-accent-fg"
                                        : "border-hairline-strong",
                                    )}
                                  >
                                    {on && <Check className="h-2.5 w-2.5" />}
                                  </span>
                                </button>
                              );
                            })}
                          </div>
                        </div>

                        <div className="border-t border-hairline pt-2">
                          <div className="px-1.5 pb-1 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                            {t("chat.skills")}
                          </div>
                          <div className="space-y-0.5">
                            {(chatMeta?.skills ?? []).map((skill) => {
                              const on = enabledSkills.includes(skill.id);
                              return (
                                <button
                                  key={skill.id}
                                  type="button"
                                  onClick={() =>
                                    toggleItem(enabledSkills, skill.id, setEnabledSkills)
                                  }
                                  className="flex w-full items-start justify-between gap-2 rounded-md px-2 py-1.5 text-left hover:bg-muted cursor-pointer"
                                >
                                  <div className="min-w-0">
                                    <div className="text-xs font-medium text-fg">
                                      {locale === "zh" ? skill.name_zh : skill.name_en}
                                    </div>
                                    <div className="text-[10.5px] text-fg-muted">
                                      {locale === "zh" ? skill.desc_zh : skill.desc_en}
                                    </div>
                                  </div>
                                  <span
                                    className={cn(
                                      "mt-0.5 h-3.5 w-3.5 shrink-0 rounded border flex items-center justify-center",
                                      on
                                        ? "border-fg bg-accent text-accent-fg"
                                        : "border-hairline-strong",
                                    )}
                                  >
                                    {on && <Check className="h-2.5 w-2.5" />}
                                  </span>
                                </button>
                              );
                            })}
                          </div>
                        </div>
                      </DropdownMenu.Content>
                    </DropdownMenu.Portal>
                  </DropdownMenu.Root>
                </div>

                <div className="flex items-center gap-1.5">
                  {userTurns.length > 0 && (
                    <Button
                      type="button"
                      variant="ghost"
                      size="icon"
                      className="hidden xl:inline-flex h-7 w-7"
                      title={t("chat.quickJump")}
                      onClick={() => setShowJumpRail((v) => !v)}
                    >
                      <ListTree className="h-3.5 w-3.5" />
                    </Button>
                  )}

                  {isStreaming ? (
                    <Button
                      type="button"
                      variant="danger"
                      size="sm"
                      onClick={handleStop}
                      className="h-7 px-2.5"
                    >
                      <Square className="h-3 w-3 fill-current" />
                      {t("chat.stop")}
                    </Button>
                  ) : (
                    <Button
                      type="button"
                      variant="primary"
                      size="sm"
                      disabled={!input.trim() && attachedFiles.length === 0}
                      onClick={() => handleSend()}
                      className="h-7 px-2.5"
                    >
                      <ArrowUp className="h-3.5 w-3.5" />
                      {t("chat.send")}
                    </Button>
                  )}
                </div>
              </div>
            </Card>
          </div>
        </div>
      </div>

      {/* Right Quick Jump Outline Rail (for fast navigation across long conversations) */}
      {showJumpRail && userTurns.length > 0 && (
        <aside className="hidden xl:flex w-[200px] shrink-0 flex-col border-l border-hairline bg-sidebar/35 p-3">
          <div className="mb-2 flex items-center gap-1.5 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
            <ListTree className="h-3 w-3" />
            {t("chat.quickJump")} ({userTurns.length})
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
                className="flex w-full items-start gap-1.5 rounded-md px-2 py-1.5 text-left text-[11.5px] text-fg-secondary hover:bg-muted/70 hover:text-fg transition-colors cursor-pointer"
              >
                <span className="shrink-0 font-mono text-[10px] text-fg-muted">
                  {idx + 1}.
                </span>
                <span className="line-clamp-2 leading-snug">{turn.content}</span>
              </button>
            ))}
          </div>
        </aside>
      )}
    </div>
  );
}
