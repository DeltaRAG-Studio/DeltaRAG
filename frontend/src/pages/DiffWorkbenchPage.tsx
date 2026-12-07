import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { useQuery } from "@tanstack/react-query";
import {
  ArrowLeft,
  Check,
  ChevronDown,
  FileText,
  Fingerprint,
  GitBranch,
  GitCommitHorizontal,
  LayoutList,
  Search,
  SlidersHorizontal,
  Upload,
  X,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Panel, PanelGroup, PanelResizeHandle } from "react-resizable-panels";
import { useNavigate, useParams } from "react-router-dom";
import { api } from "@/api/client";
import type { DiffAction, DiffEvent, Modality } from "@/api/types";
import { ChunkDiffCard } from "@/components/diff/ChunkDiffCard";
import { DeltaReceiptBanner } from "@/components/diff/DeltaReceiptBanner";
import { LineageRiverCanvas } from "@/components/diff/LineageRiverCanvas";
import { ProvenanceDrawer } from "@/components/diff/ProvenanceDrawer";
import { Badge, Button, Collapsible } from "@/components/ui/primitives";
import { Skeleton, SkeletonText } from "@/components/ui/Skeleton";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { useI18n, type MessageKey } from "@/i18n";
import { cn, formatDateTime, formatPercent } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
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
  const canWrite = useAuthStore(
    (s) => (s.currentUser?.effective_role ?? s.currentUser?.role) !== "viewer",
  );

  const [selectedVer, setSelectedVer] = useState<number | null>(null);
  const [viewMode, setViewMode] = useState<"river" | "list">("river");
  const [actionFilter, setActionFilter] = useState<DiffAction | "all">("all");
  const [modalityFilter, setModalityFilter] = useState<Modality | "all">("all");
  const [selectedEvent, setSelectedEvent] = useState<DiffEvent | null>(null);
  const [docSearch, setDocSearch] = useState("");
  const [mobileFiltersOpen, setMobileFiltersOpen] = useState(false);
  const [mobileInspectorOpen, setMobileInspectorOpen] = useState(false);
  const isDesktopWorkbench = useMediaQuery("(min-width: 1024px)", true);

  // Reset per-document selection when navigating between lineages or collections
  useEffect(() => {
    setSelectedVer(null);
    setSelectedEvent(null);
    setActionFilter("all");
    setModalityFilter("all");
  }, [lineageId, activeCollection]);

  const { data: docs = [] } = useQuery({
    queryKey: ["documents", activeCollection],
    queryFn: () => api.listDocuments(activeCollection, true),
  });

  const lineage = docs.find((d) => d.lineage_id === lineageId);
  const filteredDocsForSwitch = useMemo(() => {
    const q = docSearch.trim().toLowerCase();
    if (!q) return docs;
    return docs.filter(
      (d) =>
        d.title.toLowerCase().includes(q) ||
        d.external_id.toLowerCase().includes(q),
    );
  }, [docs, docSearch]);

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
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline bg-sidebar/50 px-3 sm:px-4 py-2">
        <div className="flex items-center gap-1.5 sm:gap-2.5 min-w-0">
          <Button
            variant="ghost"
            size="sm"
            aria-label={t("diff.backDocs")}
            onClick={() => navigate("/documents")}
            className="px-2 sm:px-2.5"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">{t("diff.backDocs")}</span>
          </Button>
          <span className="hidden sm:inline h-4 w-px bg-hairline" />

          {/* Quick Document Switcher Dropdown */}
          <DropdownMenu.Root
            onOpenChange={(open) => {
              if (!open) setDocSearch("");
            }}
          >
            <DropdownMenu.Trigger asChild>
              <button
                type="button"
                title={lineage?.title ?? t("page.diff")}
                className="flex items-center gap-1.5 sm:gap-2 rounded-lg border border-hairline bg-card px-2 sm:px-2.5 py-1.5 text-left hover:border-hairline-strong hover:bg-muted/50 transition-colors cursor-pointer max-w-[calc(100vw-8rem)] sm:max-w-[300px] lg:max-w-[360px]"
              >
                <FileText className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                <span className="truncate text-[12.5px] sm:text-[13px] font-semibold text-fg">
                  {lineage?.title ?? t("page.diff")}
                </span>
                {lineage && (
                  <Badge className="shrink-0 font-mono text-[10px]">
                    v{lineage.current_version}
                  </Badge>
                )}
                <ChevronDown className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
              </button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content
                align="start"
                sideOffset={6}
                className="popover-anim z-50 w-[min(360px,calc(100vw-1.5rem))] sm:w-[400px] rounded-xl border border-hairline-strong bg-elevated p-2 shadow-xl space-y-1.5"
              >
                <div className="px-1.5 pt-0.5 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                  {t("diff.switchDoc")} ({docs.length})
                </div>
                <div className="relative">
                  <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-fg-muted" />
                  <input
                    type="text"
                    value={docSearch}
                    onChange={(e) => setDocSearch(e.target.value)}
                    onKeyDown={(e) => e.stopPropagation()}
                    placeholder={t("diff.switchDocSearch")}
                    className="h-7 w-full rounded-lg border border-hairline bg-canvas pl-8 pr-2.5 text-xs text-fg placeholder:text-fg-muted outline-none focus:border-hairline-strong"
                  />
                </div>
                <div className="max-h-[300px] overflow-y-auto space-y-0.5 pr-0.5">
                  {filteredDocsForSwitch.length === 0 ? (
                    <div className="py-5 text-center text-xs text-fg-muted">
                      {t("docs.empty")}
                    </div>
                  ) : (
                    filteredDocsForSwitch.map((d) => {
                      const isCurrent = d.lineage_id === lineageId;
                      return (
                        <DropdownMenu.Item
                          key={d.lineage_id}
                          onSelect={() => {
                            if (!isCurrent) navigate(`/diff/${d.lineage_id}`);
                          }}
                          className={cn(
                            "flex items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-xs outline-none cursor-pointer transition-colors",
                            isCurrent
                              ? "bg-muted/85 text-fg"
                              : "text-fg-secondary hover:bg-muted/60 hover:text-fg",
                          )}
                        >
                          <div className="min-w-0 flex-1">
                            <div className="truncate font-medium text-fg">{d.title}</div>
                            <div className="truncate font-mono text-[10px] text-fg-muted">
                              {d.external_id}
                            </div>
                          </div>
                          <div className="flex items-center gap-1.5 shrink-0">
                            <span className="rounded bg-sidebar px-1.5 py-0.5 font-mono text-[10px] text-fg-muted">
                              v{d.current_version}
                            </span>
                            {isCurrent && <Check className="h-3.5 w-3.5 text-delta-reused" />}
                          </div>
                        </DropdownMenu.Item>
                      );
                    })
                  )}
                </div>
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>

          {lineage && (
            <Badge className="hidden xl:inline-flex max-w-[200px] truncate font-mono text-[10px]">
              {lineage.external_id}
            </Badge>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
          <div className="inline-flex rounded-md border border-hairline bg-sidebar p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setViewMode("river")}
              className={cn(
                "flex items-center gap-1 rounded px-2 py-1 font-medium cursor-pointer",
                viewMode === "river" ? "bg-card text-fg shadow-2xs" : "text-fg-muted",
              )}
            >
              <GitCommitHorizontal className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">{t("atlas.lineageView")}</span>
            </button>
            <button
              type="button"
              onClick={() => setViewMode("list")}
              className={cn(
                "flex items-center gap-1 rounded px-2 py-1 font-medium cursor-pointer",
                viewMode === "list" ? "bg-card text-fg shadow-2xs" : "text-fg-muted",
              )}
            >
              <LayoutList className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">{t("atlas.listView")}</span>
            </button>
          </div>
          {!isDesktopWorkbench && (
            <>
              <Button
                variant={mobileFiltersOpen || actionFilter !== "all" || modalityFilter !== "all" ? "primary" : "secondary"}
                size="sm"
                onClick={() => setMobileFiltersOpen((v) => !v)}
              >
                <SlidersHorizontal className="h-3.5 w-3.5" />
                <span>{t("diff.filters")}</span>
              </Button>
              <Button
                variant="secondary"
                size="sm"
                disabled={!selectedEvent}
                onClick={() => setMobileInspectorOpen(true)}
              >
                <Fingerprint className="h-3.5 w-3.5" />
                <span>{t("diff.inspectorBtn")}</span>
              </Button>
            </>
          )}
          <Button
            variant="secondary"
            size="sm"
            onClick={() => navigate(`/tree/${lineageId}`)}
          >
            <GitBranch className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">{t("diff.tocDiff")}</span>
          </Button>
          {lineage && canWrite && (
            <Button
              variant="primary"
              size="sm"
              onClick={() => openUploadModal(lineage.external_id, lineage.title)}
            >
              <Upload className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">
                {t("diff.uploadNext", { ver: lineage.current_version + 1 })}
              </span>
              <span className="sm:hidden font-mono">v{lineage.current_version + 1}</span>
            </Button>
          )}
        </div>
      </div>

      {/* Desktop 3-Column Resizable Workbench (>= lg) OR Responsive Mobile Stacked Workbench (< lg) */}
      {isDesktopWorkbench ? (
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
                <div className="space-y-3 py-2">
                  <Skeleton className="h-20 w-full rounded-xl" />
                  <Skeleton className="h-32 w-full rounded-xl" />
                  <SkeletonText lines={4} />
                </div>
              ) : activeVersion ? (
                <>
                  <DeltaReceiptBanner
                    summary={activeVersion.diff_summary}
                    version={activeVersion.version}
                  />

                  {viewMode === "river" && versions.length > 0 && (
                    <LineageRiverCanvas
                      versions={versions}
                      activeVersionNum={activeVersion.version}
                      selectedEvent={selectedEvent}
                      onSelectVersion={(ver) => {
                        setSelectedVer(ver);
                        setSelectedEvent(null);
                      }}
                      onSelectEvent={(ver, ev) => {
                        setSelectedVer(ver);
                        setSelectedEvent(ev);
                      }}
                    />
                  )}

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
      ) : (
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        {/* Horizontal Version Strip */}
        {versions.length > 0 && (
          <div className="shrink-0 border-b border-hairline bg-sidebar/40 px-3 py-2">
            <div className="flex items-center gap-1.5 overflow-x-auto no-scrollbar">
              {versions.map((v) => {
                const active = v.version === activeVersion?.version;
                return (
                  <button
                    key={`m-ver-${v.version_id}`}
                    type="button"
                    onClick={() => {
                      setSelectedVer(v.version);
                      setSelectedEvent(null);
                    }}
                    className={cn(
                      "inline-flex shrink-0 items-center gap-1.5 rounded-lg border px-2.5 py-1.5 font-mono text-xs transition-colors cursor-pointer",
                      active
                        ? "border-hairline-strong bg-card text-fg shadow-2xs"
                        : "border-hairline bg-canvas/60 text-fg-muted hover:text-fg",
                    )}
                  >
                    <span className="font-semibold">v{v.version}</span>
                    <span className="text-[10.5px] text-delta-reused tabular-nums">
                      {formatPercent(v.diff_summary.reuse_ratio)}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {/* Collapsible Mobile Filters */}
        <Collapsible open={mobileFiltersOpen} className="shrink-0">
          <div className="space-y-3 border-b border-hairline bg-sidebar/30 px-3.5 py-3">
            <div>
              <div className="mb-1.5 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                {t("diff.stateFilter")}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {(["all", "inserted", "shifted", "reused", "expired"] as const).map((act) => (
                  <button
                    key={`m-act-${act}`}
                    type="button"
                    onClick={() => setActionFilter(act)}
                    className={cn(
                      "rounded-md border px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer",
                      actionFilter === act
                        ? "border-hairline-strong bg-card text-fg"
                        : "border-hairline bg-transparent text-fg-muted hover:text-fg",
                    )}
                  >
                    {t(ACTION_FILTER_KEYS[act])}
                  </button>
                ))}
              </div>
            </div>
            <div>
              <div className="mb-1.5 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                {t("diff.modality")}
              </div>
              <div className="flex flex-wrap gap-1.5">
                {(["all", "text", "visual_region"] as const).map((mod) => (
                  <button
                    key={`m-mod-${mod}`}
                    type="button"
                    onClick={() => setModalityFilter(mod)}
                    className={cn(
                      "rounded-md border px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer",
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
        </Collapsible>

        {/* Full-Width Diff Stream */}
        <div className="min-h-0 flex-1 overflow-y-auto overscroll-y-contain p-3 sm:p-4 space-y-3.5">
          {isLoading ? (
            <div className="space-y-3 py-2">
              <Skeleton className="h-20 w-full rounded-xl" />
              <Skeleton className="h-32 w-full rounded-xl" />
              <SkeletonText lines={4} />
            </div>
          ) : activeVersion ? (
            <>
              <DeltaReceiptBanner
                summary={activeVersion.diff_summary}
                version={activeVersion.version}
              />

              {viewMode === "river" && versions.length > 0 && (
                <LineageRiverCanvas
                  versions={versions}
                  activeVersionNum={activeVersion.version}
                  selectedEvent={selectedEvent}
                  onSelectVersion={(ver) => {
                    setSelectedVer(ver);
                    setSelectedEvent(null);
                  }}
                  onSelectEvent={(ver, ev) => {
                    setSelectedVer(ver);
                    setSelectedEvent(ev);
                    setMobileInspectorOpen(true);
                  }}
                />
              )}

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
                      onSelect={() => {
                        setSelectedEvent(ev);
                        setMobileInspectorOpen(true);
                      }}
                    />
                  ))
                )}
              </div>
            </>
          ) : (
            <div className="py-12 text-center text-xs text-fg-muted">{t("diff.noVersions")}</div>
          )}
        </div>

        {/* Mobile Slide-Over Provenance Inspector Drawer */}
        {mobileInspectorOpen && (
          <div className="fixed inset-0 z-50 flex justify-end lg:hidden">
            <div
              className="fixed inset-0 bg-black/45 backdrop-blur-[2px]"
              onClick={() => setMobileInspectorOpen(false)}
            />
            <aside className="relative z-10 flex h-full w-full max-w-[380px] flex-col border-l border-hairline bg-card pt-safe pb-safe shadow-2xl">
              <div className="flex items-center justify-between border-b border-hairline px-4 py-2.5">
                <span className="text-xs font-semibold text-fg">{t("diff.inspector")}</span>
                <button
                  type="button"
                  aria-label="Close inspector"
                  onClick={() => setMobileInspectorOpen(false)}
                  className="rounded-lg p-1.5 text-fg-muted hover:bg-muted hover:text-fg cursor-pointer"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
              <div className="min-h-0 flex-1 overflow-hidden">
                <ProvenanceDrawer collection={activeCollection} event={selectedEvent} />
              </div>
            </aside>
          </div>
        )}
      </div>
      )}
    </div>
  );
}
