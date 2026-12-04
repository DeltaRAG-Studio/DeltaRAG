import { useQuery } from "@tanstack/react-query";
import { Clock, Fingerprint, GitCommitHorizontal, Hash, Layers } from "lucide-react";
import { api } from "@/api/client";
import type { DiffEvent } from "@/api/types";
import { Badge, DeltaBadge } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn, formatDateTime, shortHash } from "@/lib/utils";

export function ProvenanceDrawer({
  collection,
  event,
}: {
  collection: string;
  event: DiffEvent | null;
}) {
  const { t } = useI18n();
  const { data: chain = [], isLoading } = useQuery({
    queryKey: ["anchor-chain", collection, event?.anchor_id],
    queryFn: () => api.getAnchorChain(collection, event!.anchor_id),
    enabled: Boolean(event?.anchor_id),
  });

  if (!event) {
    return (
      <div className="flex h-full flex-col items-center justify-center p-6 text-center text-xs text-fg-muted">
        <Fingerprint className="mb-2 h-6 w-6 opacity-40" />
        <p>{t("diff.selectChunkHint")}</p>
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col overflow-y-auto p-4 space-y-5">
      <div>
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-medium uppercase tracking-wider text-fg-muted">
            {t("diff.inspector")}
          </span>
          <DeltaBadge state={event.action} />
        </div>
        <h3 className="mt-1.5 text-sm font-semibold text-fg">
          {event.section_path || t("diff.unit")}
        </h3>
      </div>

      <div className="space-y-2 rounded-lg border border-hairline bg-canvas p-3 font-mono text-[11px]">
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 text-fg-muted">
            <Hash className="h-3 w-3" /> hash
          </span>
          <span className="truncate text-fg">{shortHash(event.exact_hash, 16)}</span>
        </div>
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 text-fg-muted">
            <Layers className="h-3 w-3" /> anchor
          </span>
          <span className="truncate text-fg">{shortHash(event.anchor_id, 14)}</span>
        </div>
        <div className="flex items-center justify-between gap-2">
          <span className="text-fg-muted">chunk</span>
          <span className="truncate text-fg-secondary">{shortHash(event.chunk_id, 14)}</span>
        </div>
        {event.bbox && (
          <div className="flex items-center justify-between gap-2">
            <span className="text-fg-muted">bbox</span>
            <span className="text-fg-secondary">
              [{event.bbox.l}, {event.bbox.t}, {event.bbox.r}, {event.bbox.b}]
            </span>
          </div>
        )}
      </div>

      <div className="space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-fg-muted">
            <GitCommitHorizontal className="h-3.5 w-3.5" />
            {t("diff.evolution", { count: chain.length })}
          </span>
        </div>

        {isLoading ? (
          <div className="text-xs text-fg-muted">{t("diff.loadingTimeline")}</div>
        ) : chain.length === 0 ? (
          <div className="text-xs text-fg-muted">{t("diff.singleVersion")}</div>
        ) : (
          <div className="relative space-y-2.5 pl-4 before:absolute before:left-[5px] before:top-2 before:bottom-2 before:w-px before:bg-hairline-strong">
            {chain.map((ch) => (
              <div
                key={ch.chunk_id}
                className="relative rounded-md border border-hairline bg-card p-2.5 text-xs"
              >
                <span
                  className={cn(
                    "absolute -left-[15px] top-3 h-2 w-2 rounded-full ring-2 ring-sidebar",
                    ch.status === "CURRENT" ? "bg-delta-reused" : "bg-delta-expired",
                  )}
                />
                <div className="mb-1 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5">
                    <span className="font-mono font-semibold text-fg">v{ch.version}</span>
                    <Badge
                      className={cn(
                        "text-[10px]",
                        ch.status === "CURRENT"
                          ? "border-delta-reused/30 bg-delta-reused/10 text-delta-reused"
                          : "text-fg-muted",
                      )}
                    >
                      {ch.status === "CURRENT"
                        ? t("search.statusCurrent")
                        : ch.status === "STAGED"
                          ? t("search.statusStaged")
                          : t("search.statusSuperseded")}
                    </Badge>
                  </div>
                  <span className="font-mono text-[10px] text-fg-muted">
                    #{shortHash(ch.exact_hash, 6)}
                  </span>
                </div>
                <div className="mb-1.5 flex items-center gap-1 font-mono text-[10px] text-fg-muted">
                  <Clock className="h-2.5 w-2.5" />
                  <span>{formatDateTime(ch.valid_from)}</span>
                  <span>→</span>
                  <span>{ch.valid_to ? formatDateTime(ch.valid_to) : t("diff.present")}</span>
                </div>
                {ch.blob_uri && (
                  <img
                    src={`/${ch.blob_uri}`}
                    alt={`v${ch.version}`}
                    className="mb-1.5 max-h-24 w-full rounded border border-hairline bg-canvas object-contain"
                  />
                )}
                <p className="line-clamp-3 text-[11.5px] text-fg-secondary">{ch.text_content}</p>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
