import { diffWordsWithSpace } from "diff";
import { ArrowRight, Image as ImageIcon, Link2, Type } from "lucide-react";
import React, { useMemo } from "react";
import type { DiffEvent } from "@/api/types";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { Badge, DeltaBadge } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn, shortHash } from "@/lib/utils";
import { VisualRegionCanvas } from "./VisualRegionCanvas";

export const ChunkDiffCard = React.memo(function ChunkDiffCard({
  event,
  selected,
  onSelect,
}: {
  event: DiffEvent;
  selected: boolean;
  onSelect: () => void;
}) {
  const { t } = useI18n();
  const isModifiedText =
    event.action === "inserted" &&
    event.modality === "text" &&
    Boolean(event.prev_text_preview);

  const wordDiff = useMemo(
    () =>
      isModifiedText
        ? diffWordsWithSpace(event.prev_text_preview || "", event.text_preview || "")
        : null,
    [isModifiedText, event.prev_text_preview, event.text_preview],
  );

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={onSelect}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect();
        }
      }}
      className={cn(
        "rounded-lg border p-3.5 transition-all cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-fg/20",
        selected
          ? "border-hairline-strong bg-elevated ring-1 ring-fg/10"
          : "border-hairline bg-card hover:border-hairline-strong/80",
      )}
    >
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <DeltaBadge state={event.action} />
          {event.relation_type && (
            <Badge className="font-mono text-[10px] uppercase border-delta-shifted/30 bg-delta-shifted/10 text-delta-shifted">
              {event.relation_type}
            </Badge>
          )}
          <Badge>
            {event.modality === "visual_region" ? (
              <>
                <ImageIcon className="h-3 w-3" /> {t("diff.modVisual")}
              </>
            ) : (
              <>
                <Type className="h-3 w-3" /> {t("diff.modText")}
              </>
            )}
          </Badge>
          {event.section_path && (
            <span className="truncate max-w-full sm:max-w-[320px] text-xs font-medium text-fg-secondary">
              {event.section_path}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] text-fg-muted tabular-nums">
          {event.action === "shifted" && event.prev_page_num != null && event.page_num != null ? (
            <span className="inline-flex items-center gap-1 text-delta-shifted">
              p.{event.prev_page_num} <ArrowRight className="h-3 w-3" /> p.{event.page_num}
            </span>
          ) : event.page_num != null ? (
            <span>p.{event.page_num}</span>
          ) : null}

          {event.anchor_match_score != null && (
            <span className="inline-flex items-center gap-1 text-fg-secondary">
              <Link2 className="h-3 w-3" />
              {shortHash(event.anchor_id, 6)}
            </span>
          )}
          <span>#{shortHash(event.exact_hash, 8)}</span>
        </div>
      </div>

      {event.modality === "visual_region" && (
        <div className="mb-2.5">
          <VisualRegionCanvas
            currentUri={event.blob_uri}
            prevUri={event.prev_blob_uri}
            caption={event.text_preview}
            phashDistance={event.phash_distance}
            matchScore={event.anchor_match_score}
          />
        </div>
      )}

      {wordDiff ? (
        <div className="rounded-md border border-hairline bg-canvas p-2.5 text-[12.5px] leading-relaxed whitespace-pre-wrap">
          {wordDiff.map((part, i) => (
            <span
              key={i}
              className={cn(
                part.added && "rounded bg-delta-reused/20 px-0.5 text-fg",
                part.removed && "rounded bg-delta-danger/18 px-0.5 text-delta-danger line-through",
              )}
            >
              {part.value}
            </span>
          ))}
        </div>
      ) : (
        <div
          className={cn(
            event.action === "expired" && "line-through opacity-75 text-fg-muted",
          )}
        >
          <MarkdownRenderer
            content={event.text_preview || "—"}
            className="text-[12.5px] text-fg-secondary"
          />
        </div>
      )}
    </div>
  );
});
