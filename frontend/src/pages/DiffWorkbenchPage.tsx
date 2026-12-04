import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, GitBranch, Upload } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Panel, PanelGroup, PanelResizeHandle } from "react-resizable-panels";
import { useNavigate, useParams } from "react-router-dom";
import { api } from "@/api/client";
import type { DiffAction, DiffEvent, Modality } from "@/api/types";
import { ChunkDiffCard } from "@/components/diff/ChunkDiffCard";
import { DeltaReceiptBanner } from "@/components/diff/DeltaReceiptBanner";
import { ProvenanceDrawer } from "@/components/diff/ProvenanceDrawer";
import { Badge, Button } from "@/components/ui/primitives";
import { useI18n, type MessageKey } from "@/i18n";
import { cn, formatDateTime, formatPercent } from "@/lib/utils";
import { useWorkspaceStore } from "@/stores/workspaceStore";

const ACTION_FILTER_KEYS: Record<DiffAction | "all", MessageKey> = {
  all: "diff.filterAll",
  inserted: "diff.filterInserted",
  shifted: "diff.filterShifted",
  reused: "diff.filterReused",
  expired: "diff.filterExpired",
};

export function DiffWorkbenchPage() {
  const { lineageId } = useParams<{ lineageId: string }>();
  const navigate = useNavigate();
  const { t } = useI18n();
  const { activeCollection, openUploadModal } = useWorkspaceStore();

  const [selectedVer, setSelectedVer] = useState<number | null>(null);
  const [actionFilter, setActionFilter] = useState<DiffAction | "all">("all");
  const [modalityFilter, setModalityFilter] = useState<Modality | "all">("all");
  const [selectedEvent, setSelectedEvent] = useState<DiffEvent | null>(null);

  const { data: docs = [] } = useQuery({
    queryKey: ["documents", activeCollection],
    queryFn: () => api.listDocuments(activeCollection, true),
  });

  const lineage = docs.find((d) => d.lineage_id === lineageId);

  const { data: versions = [], isLoading } = useQuery({
    queryKey: ["versions", activeCollection, lineageId],
    queryFn: () => api.listVersions(activeCollection, lineageId!),
    enabled: Boolean(lineageId),
  });

  useEffect(() => {
    if (versions.length > 0 && selectedVer === null) {
      setSelectedVer(versions[0].version);
    }
  }, [versions, selectedVer]);

  const activeVersion = useMemo(
    () => versions.find((v) => v.version === selectedVer) ?? versions[0] ?? null,
    [versions, selectedVer],
  );

  const filteredEvents = useMemo(() => {
    if (!activeVersion) return [];
    return activeVersion.diff_events.filter((e) => {
      if (actionFilter !== "all" && e.action !== actionFilter) return false;
      if (modalityFilter !== "all" && e.modality !== modalityFilter) return false;
      return true;
    });
  }, [activeVersion, actionFilter, modalityFilter]);

  useEffect(() => {
    if (filteredEvents.length > 0 && !selectedEvent) {
      const firstChange =
        filteredEvents.find((e) => e.action === "inserted" || e.action === "shifted") ??
        filteredEvents[0];
      setSelectedEvent(firstChange);
    }
  }, [filteredEvents, selectedEvent]);

  if (!lineageId) {
    return (
      <div className="p-8 text-center text-xs text-fg-muted">{t("diff.selectPrompt")}</div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      {/* Sub-header Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline bg-sidebar/50 px-4 py-2">
        <div className="flex items-center gap-2.5 min-w-0">
          <Button variant="ghost" size="sm" onClick={() => navigate("/documents")}>
            <ArrowLeft className="h-3.5 w-3.5" />
            {t("diff.backDocs")}
          </Button>
          <span className="h-4 w-px bg-hairline" />
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span className="truncate text-[13px] font-semibold text-fg">
                {lineage?.title ?? t("page.diff")}
              </span>
              {lineage && (
                <Badge className="font-mono text-[10px]">{lineage.external_id}</Badge>
              )}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => navigate(`/tree/${lineageId}`)}
          >
            <GitBranch className="h-3.5 w-3.5" />
            {t("diff.tocDiff")}
          </Button>
          {lineage && (
            <Button
              variant="primary"
              size="sm"
              onClick={() => openUploadModal(lineage.external_id, lineage.title)}
            >
              <Upload className="h-3.5 w-3.5" />
              {t("diff.uploadNext", { ver: lineage.current_version + 1 })}
            </Button>
          )}
        </div>
      </div>

      {/* 3-Column Resizable Workbench */}
      <div className="min-h-0 flex-1">
        <PanelGroup direction="horizontal" autoSaveId="deltarag-diff-workbench">
          {/* Left Panel: Version Rail & Filters */}
          <Panel
            defaultSize={20}
            minSize={15}
            maxSize={30}
            className="border-r border-hairline bg-sidebar/40"
          >
            <div className="flex h-full flex-col overflow-y-auto p-3 space-y-4">
              <div>
                <div className="mb-2 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                  {t("diff.versions", { count: versions.length })}
                </div>
                <div className="space-y-1.5">
                  {versions.map((v) => {
                    const active = v.version === activeVersion?.version;
                    return (
                      <button
                        key={v.version_id}
                        type="button"
                        onClick={() => {
                          setSelectedVer(v.version);
                          setSelectedEvent(null);
                        }}
                        className={cn(
                          "flex w-full flex-col gap-1 rounded-md border px-2.5 py-2 text-left transition-colors cursor-pointer",
                          active
                            ? "border-hairline-strong bg-card shadow-2xs"
                            : "border-transparent hover:bg-muted/60",
                        )}
                      >
                        <div className="flex items-center justify-between">
                          <span className="font-mono text-xs font-semibold text-fg">
                            v{v.version}
                          </span>
                          <span className="font-mono text-[10px] text-delta-reused tabular-nums">
                            {t("diff.reusedPct", {
                              pct: formatPercent(v.diff_summary.reuse_ratio),
                            })}
                          </span>
                        </div>
                        <div className="font-mono text-[10px] text-fg-muted">
                          {formatDateTime(v.committed_at)}
                        </div>
                        <div className="font-mono text-[10px] text-fg-secondary tabular-nums">
                          {v.diff_summary.reused}R · {v.diff_summary.shifted}S ·{" "}
                          {v.diff_summary.inserted}E · {v.diff_summary.expired}A
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="h-px bg-hairline" />

              <div>
                <div className="mb-2 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                  {t("diff.stateFilter")}
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {(["all", "inserted", "shifted", "reused", "expired"] as const).map(
                    (act) => (
                      <button
                        key={act}
                        type="button"
                        onClick={() => setActionFilter(act)}
                        className={cn(
                          "rounded-md border px-2 py-1 text-[11px] font-medium transition-colors cursor-pointer",
                          actionFilter === act
                            ? "border-hairline-strong bg-card text-fg"
                            : "border-hairline bg-transparent text-fg-muted hover:text-fg",
                        )}
                      >
                        {t(ACTION_FILTER_KEYS[act])}
                      </button>
                    ),
                  )}
                </div>
              </div>

              <div>
                <div className="mb-2 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                  {t("diff.modality")}
                </div>
                <div className="flex gap-1.5">
                  {(["all", "text", "visual_region"] as const).map((mod) => (
                    <button
                      key={mod}
                      type="button"
                      onClick={() => setModalityFilter(mod)}
                      className={cn(
                        "rounded-md border px-2 py-1 text-[11px] font-medium transition-colors cursor-pointer",
                        modalityFilter === mod
                          ? "border-hairline-strong bg-card text-fg"
                          : "border-hairline bg-transparent text-fg-muted hover:text-fg",
                      )}
                    >
                      {mod === "all"
                        ? t("diff.modAll")
                        : mod === "text"
                          ? t("diff.modText")
                          : t("diff.modVisual")}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </Panel>

          <PanelResizeHandle className="w-1 bg-transparent" />

          {/* Center Panel */}
          <Panel defaultSize={54} minSize={35}>
            <div className="flex h-full flex-col overflow-y-auto p-4 space-y-4">
              {isLoading ? (
                <div className="py-12 text-center text-xs text-fg-muted">
                  {t("diff.loading")}
                </div>
              ) : activeVersion ? (
                <>
                  <DeltaReceiptBanner
                    summary={activeVersion.diff_summary}
                    version={activeVersion.version}
                  />

                  <div className="space-y-2.5">
                    {filteredEvents.length === 0 ? (
                      <div className="rounded-lg border border-hairline bg-card py-10 text-center text-xs text-fg-muted">
                        {t("diff.noMatch")}
                      </div>
                    ) : (
                      filteredEvents.map((ev) => (
                        <ChunkDiffCard
                          key={`${ev.action}-${ev.chunk_id}`}
                          event={ev}
                          selected={
                            selectedEvent?.chunk_id === ev.chunk_id &&
                            selectedEvent?.action === ev.action
                          }
                          onSelect={() => setSelectedEvent(ev)}
                        />
                      ))
                    )}
                  </div>
                </>
              ) : (
                <div className="py-12 text-center text-xs text-fg-muted">
                  {t("diff.noVersions")}
                </div>
              )}
            </div>
          </Panel>

          <PanelResizeHandle className="w-1 bg-transparent" />

          {/* Right Panel */}
          <Panel
            defaultSize={26}
            minSize={20}
            maxSize={40}
            className="border-l border-hairline bg-sidebar/30"
          >
            <ProvenanceDrawer collection={activeCollection} event={selectedEvent} />
          </Panel>
        </PanelGroup>
      </div>
    </div>
  );
}
