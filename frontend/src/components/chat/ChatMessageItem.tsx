import { Check, Copy, FileText, RotateCcw, Sparkles, Trash2 } from "lucide-react";
import React, { useEffect, useRef, useState } from "react";
import type { ChatMessage } from "@/api/types";
import { Badge } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn, copyToClipboard } from "@/lib/utils";
import { MarkdownRenderer, type KbDocumentCitation } from "./MarkdownRenderer";
import { ReplyTimeline } from "./ReplyTimeline";

function MessageActions({
  content,
  canRegenerate,
  onRegenerate,
  onDelete,
  align = "start",
}: {
  content: string;
  canRegenerate: boolean;
  onRegenerate: () => void;
  onDelete?: () => void;
  align?: "start" | "end";
}) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    };
  }, []);

  const handleCopy = async () => {
    const ok = await copyToClipboard(content);
    if (!ok) return;
    setCopied(true);
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    copyTimerRef.current = window.setTimeout(() => setCopied(false), 1400);
  };

  return (
    <div
      className={cn(
        "mt-2 flex flex-wrap items-center gap-1 text-fg-muted",
        align === "end" && "justify-end",
      )}
    >
      <button
        type="button"
        onClick={() => void handleCopy()}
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

interface ChatMessageItemProps {
  msg: ChatMessage;
  isLast: boolean;
  isStreaming: boolean;
  isLastStreaming: boolean;
  elapsedSec: number;
  prevUserPrompt?: string;
  followUps: string[];
  onRegisterRef: (id: string, el: HTMLDivElement | null) => void;
  onRegenerate: (prompt: string, assistantMessageId: string) => void;
  onRegenerateUser: (prompt: string, userMessageId: string) => void;
  onDeleteRequest: (id: string, preview: string) => void;
  onSelectFollowUp: (prompt: string) => void;
  onOpenCitation?: (citation: KbDocumentCitation) => void;
  disclosureSession: string;
  watchedLive: boolean;
}

export const ChatMessageItem = React.memo(function ChatMessageItem({
  msg,
  isLast,
  isStreaming,
  isLastStreaming,
  elapsedSec,
  prevUserPrompt,
  followUps,
  onRegisterRef,
  onRegenerate,
  onRegenerateUser,
  onDeleteRequest,
  onSelectFollowUp,
  onOpenCitation,
  disclosureSession,
  watchedLive,
}: ChatMessageItemProps) {
  const isUser = msg.role === "user";

  return (
    <div
      ref={(el) => onRegisterRef(msg.message_id, el)}
      className={cn("group flex flex-col", isUser ? "items-end" : "items-start")}
    >
      {isUser ? (
        <div className="flex flex-col items-end max-w-[90%] sm:max-w-[82%]">
          <div className="w-full space-y-2 rounded-[18px] sm:rounded-[20px] rounded-tr-md border border-hairline bg-elevated/90 px-3.5 sm:px-4 py-2.5 text-[14px] leading-relaxed text-fg shadow-2xs overflow-hidden">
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
            <div className="whitespace-pre-wrap break-words [overflow-wrap:anywhere]">{msg.content}</div>
          </div>
          {!msg.message_id.startsWith("tmp-") && (
            <MessageActions
              content={msg.content}
              canRegenerate={!isStreaming && Boolean(msg.content.trim())}
              onRegenerate={() => onRegenerateUser(msg.content, msg.message_id)}
              onDelete={() => onDeleteRequest(msg.message_id, msg.content.slice(0, 80))}
              align="end"
            />
          )}
        </div>
      ) : (
        <div className="w-full">
          <ReplyTimeline
            thinking={msg.thinking}
            toolCalls={msg.tool_calls}
            isThinkingLive={
              watchedLive &&
              isLastStreaming &&
              !msg.content &&
              !msg.tool_calls.some((tool) => tool.status === "running")
            }
            isStreaming={isLastStreaming}
            elapsedSec={elapsedSec}
            disclosureSession={disclosureSession}
            messageId={msg.message_id}
            watchedLive={watchedLive}
            onOpenCitation={onOpenCitation}
          />

          {msg.content ? (
            <div className="pt-0.5">
              <MarkdownRenderer
                content={msg.content}
                isStreaming={isLastStreaming}
                onOpenCitation={onOpenCitation}
              />
            </div>
          ) : isLastStreaming && !msg.thinking && msg.tool_calls.length === 0 ? (
            <div className="flex items-center gap-1.5 py-2.5">
              <span className="h-1.5 w-1.5 rounded-full bg-fg-muted animate-bounce [animation-delay:-0.3s]" />
              <span className="h-1.5 w-1.5 rounded-full bg-fg-muted animate-bounce [animation-delay:-0.15s]" />
              <span className="h-1.5 w-1.5 rounded-full bg-fg-muted animate-bounce" />
            </div>
          ) : null}

          {!isLastStreaming && msg.content && (
            <MessageActions
              content={msg.content}
              canRegenerate={Boolean(prevUserPrompt) && !isStreaming}
              onRegenerate={() => {
                if (prevUserPrompt) onRegenerate(prevUserPrompt, msg.message_id);
              }}
              onDelete={
                !msg.message_id.startsWith("tmp-")
                  ? () => onDeleteRequest(msg.message_id, msg.content.slice(0, 80))
                  : undefined
              }
            />
          )}

          {isLast && !isStreaming && followUps.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-1.5">
              {followUps.map((q, qIdx) => (
                <button
                  key={qIdx}
                  type="button"
                  onClick={() => onSelectFollowUp(q)}
                  className="inline-flex max-w-full items-start gap-1.5 rounded-2xl sm:rounded-full border border-hairline bg-sidebar/60 px-3 py-1.5 text-left text-xs text-fg-secondary hover:border-hairline-strong hover:bg-muted hover:text-fg transition-colors cursor-pointer"
                >
                  <Sparkles className="mt-0.5 h-3 w-3 shrink-0 text-fg-muted" />
                  <span className="break-words">{q}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
});
