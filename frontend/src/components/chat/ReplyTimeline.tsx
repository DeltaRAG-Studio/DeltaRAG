import { Brain, ChevronDown, Loader2, Wrench } from "lucide-react";
import React, { useEffect, useRef, useState } from "react";
import type { ChatToolCallRecord } from "@/api/types";
import type { KbDocumentCitation } from "@/components/chat/MarkdownRenderer";
import { ToolCallsTimeline } from "@/components/chat/ToolCallsTimeline";
import { Collapsible } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

const disclosureClass =
  "inline-flex items-center gap-1.5 rounded-full bg-muted/60 px-3 py-1 text-xs text-fg-secondary hover:bg-muted hover:text-fg transition-colors cursor-pointer";

export const ReplyTimeline = React.memo(function ReplyTimeline({
  thinking,
  toolCalls,
  isThinkingLive,
  isStreaming,
  elapsedSec,
  onOpenCitation,
}: {
  thinking: string;
  toolCalls: ChatToolCallRecord[];
  isThinkingLive: boolean;
  isStreaming: boolean;
  elapsedSec: number;
  onOpenCitation?: (citation: KbDocumentCitation) => void;
}) {
  const { t } = useI18n();
  const thinkingLive = Boolean(thinking) && isThinkingLive;
  const toolsLive = isStreaming && toolCalls.some((tool) => tool.status === "running");

  const [thinkingOpen, setThinkingOpen] = useState(thinkingLive);
  const [toolsOpen, setToolsOpen] = useState(toolsLive);

  const prevThinkingLiveRef = useRef(thinkingLive);
  const prevToolsLiveRef = useRef(toolsLive);
  const userToggledThinkingWhileLiveRef = useRef(false);
  const userToggledToolsWhileLiveRef = useRef(false);
  const thinkingBoxRef = useRef<HTMLDivElement | null>(null);

  // Auto-open while deep thinking streams; auto-collapse as soon as deep thinking finishes.
  useEffect(() => {
    const wasLive = prevThinkingLiveRef.current;
    if (thinkingLive && !wasLive) {
      userToggledThinkingWhileLiveRef.current = false;
      setThinkingOpen(true);
    } else if (thinkingLive && !userToggledThinkingWhileLiveRef.current) {
      setThinkingOpen(true);
    } else if (!thinkingLive && wasLive) {
      userToggledThinkingWhileLiveRef.current = false;
      setThinkingOpen(false);
    }
    prevThinkingLiveRef.current = thinkingLive;
  }, [thinkingLive]);

  // Auto-open while tool calls are running; auto-collapse once all tool calls complete.
  useEffect(() => {
    const wasLive = prevToolsLiveRef.current;
    if (toolsLive && !wasLive) {
      userToggledToolsWhileLiveRef.current = false;
      setToolsOpen(true);
    } else if (toolsLive && !userToggledToolsWhileLiveRef.current) {
      setToolsOpen(true);
    } else if (!toolsLive && wasLive) {
      userToggledToolsWhileLiveRef.current = false;
      setToolsOpen(false);
    }
    prevToolsLiveRef.current = toolsLive;
  }, [toolsLive]);

  // Keep live thinking output scrolled to the latest tokens while open.
  useEffect(() => {
    if (!thinkingLive || !thinkingOpen || !thinkingBoxRef.current) return;
    thinkingBoxRef.current.scrollTop = thinkingBoxRef.current.scrollHeight;
  }, [thinking, thinkingLive, thinkingOpen]);

  if (!thinking && toolCalls.length === 0) return null;

  const thinkingLabel = thinkingLive
    ? elapsedSec > 0
      ? t("chat.thinkingElapsed", { sec: elapsedSec })
      : t("chat.thinkingLive")
    : elapsedSec > 0
      ? t("chat.thoughtFor", { sec: elapsedSec })
      : t("chat.thinkingProcess");

  return (
    <div className="mb-3 space-y-2">
      {thinking && (
        <div className="space-y-1.5">
          <button
            type="button"
            aria-expanded={thinkingOpen}
            onClick={() => {
              if (thinkingLive) userToggledThinkingWhileLiveRef.current = true;
              setThinkingOpen((open) => !open);
            }}
            className={disclosureClass}
          >
            <Brain className={cn("h-3.5 w-3.5 text-fg-muted", thinkingLive && "animate-pulse")} />
            <span className={cn("font-medium", thinkingLive && "thinking-shimmer")}>{thinkingLabel}</span>
            <ChevronDown className={cn("h-3.5 w-3.5 transition-transform duration-200", !thinkingOpen && "-rotate-90")} />
          </button>
          <Collapsible open={thinkingOpen}>
            <div
              ref={thinkingBoxRef}
              className="max-h-64 overflow-y-auto whitespace-pre-wrap rounded-lg bg-sidebar/55 px-3 py-2 text-[12.5px] leading-relaxed text-fg-muted"
            >
              {thinking}
            </div>
          </Collapsible>
        </div>
      )}

      {toolCalls.length > 0 && (
        <div className="space-y-1.5">
          <button
            type="button"
            aria-expanded={toolsOpen}
            onClick={() => {
              if (toolsLive) userToggledToolsWhileLiveRef.current = true;
              setToolsOpen((open) => !open);
            }}
            className={disclosureClass}
          >
            {toolsLive ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin text-delta-shifted" />
            ) : (
              <Wrench className="h-3.5 w-3.5 text-fg-muted" />
            )}
            <span className="font-medium">{t("chat.toolCalls", { count: toolCalls.length })}</span>
            <ChevronDown className={cn("h-3.5 w-3.5 transition-transform duration-200", !toolsOpen && "-rotate-90")} />
          </button>
          <Collapsible open={toolsOpen}>
            <div className="pt-0.5">
              <ToolCallsTimeline toolCalls={toolCalls} isStreaming={isStreaming} onOpenCitation={onOpenCitation} />
            </div>
          </Collapsible>
        </div>
      )}
    </div>
  );
});
