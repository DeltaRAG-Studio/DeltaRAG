import { conversationPath } from "@/lib/chatRoutes";
import { notePendingLiveReply } from "@/lib/replyDisclosure";
import type { QueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { create } from "zustand";
import { api } from "@/api/client";
import type { ChatMessage, ChatToolCallRecord, ReasoningEffort } from "@/api/types";

/** Global navigation hook registered by App.tsx so background toast actions can SPA-navigate cleanly */
let globalNavigateFn: ((to: string) => void) | null = null;
export function registerGlobalNavigate(fn: (to: string) => void) {
  globalNavigateFn = fn;
}

export interface ActiveStreamState {
  conversationId: string;
  conversationTitle: string;
  userMsg: ChatMessage;
  assistantMsg: ChatMessage;
  isStreaming: boolean;
  thinkingStartedAt: number | null;
  thinkDurationSec: number;
  followUps: string[];
  finishedAt: number | null;
}

interface StartStreamParams {
  conversationId: string;
  conversationTitle: string;
  collectionName: string;
  message: string;
  model: string;
  reasoningEffort: ReasoningEffort;
  enabledTools: string[];
  enabledSkills: string[];
  searchCollections?: string[];
  searchLineageIds?: string[];
  files: File[];
  saveToKb: boolean;
  queryClient: QueryClient;
  toastLabels: {
    replyReadyTitle: string;
    replyReadyDesc: string;
    viewNow: string;
  };
}

interface ChatStreamStore {
  streams: Record<string, ActiveStreamState>;
  activeCount: number;
  startStream: (params: StartStreamParams) => Promise<void>;
  stopStream: (conversationId: string) => Promise<void>;
  clearCompletedStream: (conversationId: string) => void;
  recoverActiveStream: (conversationId: string, queryClient: QueryClient) => Promise<void>;
}

const controllers = new Map<string, AbortController>();

function recountActive(streams: Record<string, ActiveStreamState>): number {
  return Object.values(streams).filter((s) => s.isStreaming).length;
}

function revokeStreamPreviews(entry?: ActiveStreamState) {
  if (!entry) return;
  for (const att of entry.userMsg.attachments) {
    if (att.preview_uri && att.preview_uri.startsWith("blob:")) {
      URL.revokeObjectURL(att.preview_uri);
    }
  }
}

export const useChatStreamStore = create<ChatStreamStore>((set, get) => ({
  streams: {},
  activeCount: 0,

  clearCompletedStream: (conversationId) =>
    set((state) => {
      const entry = state.streams[conversationId];
      if (!entry || entry.isStreaming) return state;
      revokeStreamPreviews(entry);
      const next = { ...state.streams };
      delete next[conversationId];
      return { streams: next, activeCount: recountActive(next) };
    }),

  stopStream: async (conversationId) => {
    controllers.get(conversationId)?.abort();
    controllers.delete(conversationId);
    try {
      await api.stopChatStream(conversationId);
    } catch {
      // ignore
    }
    set((state) => {
      const entry = state.streams[conversationId];
      if (!entry) return state;
      const next = {
        ...state.streams,
        [conversationId]: {
          ...entry,
          isStreaming: false,
          thinkingStartedAt: null,
          finishedAt: Date.now(),
        },
      };
      return { streams: next, activeCount: recountActive(next) };
    });
  },

  recoverActiveStream: async (conversationId, queryClient) => {
    // Skip if we already track an active local stream for this conversation
    if (get().streams[conversationId]?.isStreaming) return;
    try {
      const res = await api.getActiveChatStream(conversationId);
      if (!res.active || !res.snapshot) return;
      // Backend still has an active generation (e.g. after full page reload); refresh messages once it finishes
      const poll = async () => {
        for (let i = 0; i < 60; i++) {
          await new Promise((r) => setTimeout(r, 1500));
          if (get().streams[conversationId]?.isStreaming) return;
          try {
            const check = await api.getActiveChatStream(conversationId);
            if (!check.active) {
              queryClient.invalidateQueries({ queryKey: ["chat-messages", conversationId] });
              queryClient.invalidateQueries({ queryKey: ["chat-conversations"] });
              return;
            }
          } catch {
            return;
          }
        }
      };
      void poll();
    } catch {
      // ignore if endpoint unavailable
    }
  },

  startStream: async (params) => {
    const {
      conversationId,
      conversationTitle,
      collectionName,
      message,
      model,
      reasoningEffort,
      enabledTools,
      enabledSkills,
      searchCollections,
      searchLineageIds,
      files,
      saveToKb,
      queryClient,
      toastLabels,
    } = params;

    // Prevent concurrent duplicate streams on the same conversation
    if (get().streams[conversationId]?.isStreaming) {
      return;
    }

    const nowIso = new Date().toISOString();
    const userMsg: ChatMessage = {
      message_id: `tmp-u-${Date.now()}`,
      conversation_id: conversationId,
      role: "user",
      content: message,
      thinking: "",
      tool_calls: [],
      attachments: files.map((f) => ({
        name: f.name,
        mime_type: f.type,
        kind: f.type.startsWith("image/") ? "image" : "document",
        preview_uri: f.type.startsWith("image/") ? URL.createObjectURL(f) : undefined,
        size: f.size,
      })),
      model,
      reasoning_effort: reasoningEffort,
      created_at: nowIso,
    };

    const tempAsstId = `tmp-a-${Date.now()}`;
    const assistantMsg: ChatMessage = {
      message_id: tempAsstId,
      conversation_id: conversationId,
      role: "assistant",
      content: "",
      thinking: "",
      tool_calls: [],
      attachments: [],
      model,
      reasoning_effort: reasoningEffort,
      created_at: nowIso,
    };

    notePendingLiveReply(conversationId, userMsg.message_id);
    set((state) => {
      revokeStreamPreviews(state.streams[conversationId]);
      const next: Record<string, ActiveStreamState> = {
        ...state.streams,
        [conversationId]: {
          conversationId,
          conversationTitle,
          userMsg,
          assistantMsg,
          isStreaming: true,
          thinkingStartedAt: null,
          thinkDurationSec: 0,
          followUps: [],
          finishedAt: null,
        },
      };
      return { streams: next, activeCount: recountActive(next) };
    });

    const fd = new FormData();
    fd.append("message", message || "Analyze the attached files.");
    fd.append("collection_name", collectionName);
    fd.append("model", model);
    fd.append("reasoning_effort", reasoningEffort);
    fd.append("enabled_tools", JSON.stringify(enabledTools));
    fd.append("enabled_skills", JSON.stringify(enabledSkills));
    if (searchCollections && searchCollections.length > 0) {
      fd.append("search_collections", JSON.stringify(searchCollections));
    }
    if (searchLineageIds && searchLineageIds.length > 0) {
      fd.append("search_lineage_ids", JSON.stringify(searchLineageIds));
    }
    fd.append("save_attachments_to_kb", String(saveToKb));
    for (const f of files) {
      fd.append("files", f);
    }

    const controller = new AbortController();
    controllers.set(conversationId, controller);
    let latestTitle = conversationTitle;
    let completedNormally = false;

    const patchStream = (updater: (cur: ActiveStreamState) => ActiveStreamState) => {
      set((state) => {
        const cur = state.streams[conversationId];
        if (!cur) return state;
        const next = { ...state.streams, [conversationId]: updater(cur) };
        return { streams: next, activeCount: recountActive(next) };
      });
    };

    // Batch high-frequency thinking/content token deltas into animation frames
    let pendingThinking = "";
    let pendingContent = "";
    let flushRafId: number | null = null;

    const flushPendingDeltas = () => {
      if (flushRafId !== null) {
        window.cancelAnimationFrame(flushRafId);
        flushRafId = null;
      }
      if (!pendingThinking && !pendingContent) return;
      const thinkChunk = pendingThinking;
      const contentChunk = pendingContent;
      pendingThinking = "";
      pendingContent = "";

      patchStream((cur) => {
        let thinkingStartedAt = cur.thinkingStartedAt;
        let thinkDurationSec = cur.thinkDurationSec;

        if (thinkChunk) {
          thinkingStartedAt = thinkingStartedAt ?? Date.now();
          thinkDurationSec = Math.max(1, Math.round((Date.now() - thinkingStartedAt) / 1000));
        }
        if (contentChunk && thinkingStartedAt !== null) {
          thinkDurationSec = Math.max(1, Math.round((Date.now() - thinkingStartedAt) / 1000));
          thinkingStartedAt = null;
        }

        return {
          ...cur,
          thinkingStartedAt,
          thinkDurationSec,
          assistantMsg: {
            ...cur.assistantMsg,
            thinking: thinkChunk ? cur.assistantMsg.thinking + thinkChunk : cur.assistantMsg.thinking,
            content: contentChunk ? cur.assistantMsg.content + contentChunk : cur.assistantMsg.content,
          },
        };
      });
    };

    const scheduleDeltaFlush = () => {
      if (flushRafId !== null) return;
      flushRafId = window.requestAnimationFrame(flushPendingDeltas);
    };

    try {
      const resp = await fetch(
        `/api/v1/chat/conversations/${encodeURIComponent(conversationId)}/stream`,
        {
          method: "POST",
          body: fd,
          signal: controller.signal,
        },
      );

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
              pendingThinking += String(ev.delta || "");
              scheduleDeltaFlush();
            } else if (ev.type === "content") {
              pendingContent += String(ev.delta || "");
              scheduleDeltaFlush();
            } else if (ev.type === "tool_call") {
              flushPendingDeltas();
              const tc: ChatToolCallRecord = {
                id: ev.id,
                name: ev.name,
                arguments: ev.arguments || {},
                status: "running",
              };
              patchStream((cur) => ({
                ...cur,
                assistantMsg: {
                  ...cur.assistantMsg,
                  tool_calls: [...cur.assistantMsg.tool_calls, tc],
                },
              }));
            } else if (ev.type === "tool_result") {
              flushPendingDeltas();
              patchStream((cur) => ({
                ...cur,
                assistantMsg: {
                  ...cur.assistantMsg,
                  tool_calls: cur.assistantMsg.tool_calls.map((tc) =>
                    tc.id === ev.id
                      ? {
                          ...tc,
                          result: ev.result,
                          latency_ms: ev.result?.latency_ms,
                          status: ev.result?.ok === false ? "error" : "done",
                        }
                      : tc,
                  ),
                },
              }));
            } else if (ev.type === "title" && typeof ev.title === "string") {
              latestTitle = ev.title;
              patchStream((cur) => ({ ...cur, conversationTitle: ev.title }));
              queryClient.invalidateQueries({ queryKey: ["chat-conversations"] });
            } else if (ev.type === "follow_ups" && Array.isArray(ev.questions)) {
              const qs = ev.questions.filter(
                (q: unknown): q is string => typeof q === "string" && q.trim().length > 0,
              );
              patchStream((cur) => ({ ...cur, followUps: qs }));
            } else if (ev.type === "error") {
              flushPendingDeltas();
              toast.error(String(ev.message || "Chat error"));
              patchStream((cur) => ({
                ...cur,
                assistantMsg: {
                  ...cur.assistantMsg,
                  content:
                    cur.assistantMsg.content ||
                    `> Error: ${String(ev.message || "Request failed")}`,
                },
              }));
            } else if (ev.type === "done" && ev.message) {
              flushPendingDeltas();
              completedNormally = true;
              patchStream((cur) => ({
                ...cur,
                assistantMsg: ev.message,
              }));
            }
          } catch {
            // ignore malformed SSE fragment
          }
        }
      }
      flushPendingDeltas();
    } catch (err) {
      flushPendingDeltas();
      if ((err as Error).name !== "AbortError") {
        toast.error(err instanceof Error ? err.message : String(err));
      }
    } finally {
      flushPendingDeltas();
      controllers.delete(conversationId);
      patchStream((cur) => ({
        ...cur,
        isStreaming: false,
        thinkingStartedAt: null,
        finishedAt: Date.now(),
      }));
      queryClient.invalidateQueries({ queryKey: ["chat-conversations"] });
      queryClient.invalidateQueries({ queryKey: ["chat-messages", conversationId] });
      if (saveToKb) {
        queryClient.invalidateQueries({ queryKey: ["documents", collectionName] });
        queryClient.invalidateQueries({ queryKey: ["collections"] });
      }

      const isCurrentlyOnChat = window.location.pathname.startsWith("/chat");
      if (completedNormally && !isCurrentlyOnChat) {
        toast.success(toastLabels.replyReadyTitle, {
          description: latestTitle || toastLabels.replyReadyDesc,
          duration: 6000,
          action: {
            label: toastLabels.viewNow,
            onClick: () => {
              const dest = conversationPath(conversationId);
              if (globalNavigateFn) {
                globalNavigateFn(dest);
              } else {
                window.location.assign(dest);
              }
            },
          },
        });
      }
    }
  },
}));
