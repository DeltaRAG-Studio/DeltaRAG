import { CheckCircle2, ChevronDown, ExternalLink, Loader2, XCircle } from "lucide-react";
import { useState } from "react";
import type { ChatToolCallRecord } from "@/api/types";
import type { KbDocumentCitation } from "@/components/chat/MarkdownRenderer";
import { DialogMarkdown } from "@/components/ui/DialogMarkdown";
import { useI18n } from "@/i18n";
import { cn, formatMs } from "@/lib/utils";

export function ToolCallsTimeline({ toolCalls, isStreaming, onOpenCitation }: {
  toolCalls: ChatToolCallRecord[];
  isStreaming: boolean;
  onOpenCitation?: (citation: KbDocumentCitation) => void;
}) {
  const { t } = useI18n();
  const [expandedTools, setExpandedTools] = useState<Record<string, boolean>>({});
  return (
    <div className="relative space-y-2 pl-4 before:absolute before:left-[5px] before:top-2 before:bottom-2 before:w-px before:bg-hairline-strong/70">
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
                aria-expanded={expanded}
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
                  <span className="truncate font-mono text-[11px] font-medium text-fg">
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

              {expanded && (
                <div className="space-y-2 border-t border-hairline/70 px-3 py-2.5 text-[11px]">
                  <div className="font-mono text-[10.5px] text-fg-muted break-all">
                    {JSON.stringify(tool.arguments)}
                  </div>
                  {hits.length > 0 ? (
                    <div className="space-y-1.5">
                      {hits.slice(0, 5).map((h, idx) => {
                        const lineageId =
                          typeof h.lineage_id === "string" ? h.lineage_id : "";
                        const canPreview = Boolean(lineageId && onOpenCitation);
                        return (
                          <div
                            key={idx}
                            onClick={() => {
                              if (!canPreview) return;
                              onOpenCitation?.({
                                collection:
                                  typeof h.collection === "string" ? h.collection : undefined,
                                lineageId,
                                version: typeof h.version === "number" ? h.version : undefined,
                                sectionPath:
                                  typeof h.section === "string" ? h.section : undefined,
                                label: String(h.doc_title ?? ""),
                              });
                            }}
                            className={cn(
                              "rounded-md bg-canvas/80 px-2.5 py-2 space-y-1 transition-colors",
                              canPreview && "hover:bg-muted/70 cursor-pointer",
                            )}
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
                                src={`/${h.blob_uri.replace(/^\//, "")}`}
                                alt="Retrieved visual"
                                loading="lazy"
                                className="max-h-24 rounded border border-hairline object-contain"
                              />
                            )}
                            <div className="line-clamp-4 text-fg-secondary">
                              <DialogMarkdown text={String(h.text ?? "")} />
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  ) : webResults.length > 0 ? (
                    <div className="space-y-1.5">
                      {webResults.slice(0, 5).map((r, idx) => (
                        <a
                          key={idx}
                          href={String(r.url ?? "#")}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="block rounded-md bg-canvas/80 px-2.5 py-2 hover:bg-muted/70 transition-colors space-y-0.5"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium text-fg truncate">
                              {String(r.title ?? r.url ?? "")}
                            </span>
                            <ExternalLink className="h-3 w-3 shrink-0 text-fg-muted" />
                          </div>
                          <div className="line-clamp-4 text-fg-secondary">
                            <DialogMarkdown text={String(r.snippet ?? "")} />
                          </div>
                        </a>
                      ))}
                    </div>
                  ) : tool.result ? (
                    <pre className="max-h-40 overflow-auto rounded-md bg-canvas/80 p-2 font-mono text-[10.5px] text-fg-secondary">
                      {JSON.stringify(tool.result, null, 2)}
                    </pre>
                  ) : null}
                </div>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
