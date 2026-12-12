import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createColumnHelper,
  flexRender,
  getCoreRowModel,
  getFilteredRowModel,
  getSortedRowModel,
  useReactTable,
  type SortingState,
} from "@tanstack/react-table";
import {
  Archive,
  ArrowUpDown,
  BookOpen,
  Database,
  FileDiff,
  FileText,
  GitBranch,
  Image as ImageIcon,
  Pencil,
  Search,
  Trash2,
  Type,
  Upload,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { DocLineage } from "@/api/types";
import { ConnectorProviderBadge } from "@/components/connectors/ConnectorProviderBadge";
import { DatabaseVisualization } from "@/components/documents/DatabaseVisualization";
import {
  DocumentPreviewDrawer,
  type DocumentReaderTarget,
} from "@/components/documents/DocumentReaderPanel";
import { Badge, Button, Card, ConfirmDialog, Dialog, DialogContent, DialogHeader, DialogTitle, Input } from "@/components/ui/primitives";
import { TableRowsSkeleton } from "@/components/ui/Skeleton";
import { useI18n } from "@/i18n";
import { cn, formatDateTime } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";

const colHelper = createColumnHelper<DocLineage>();
const EDITABLE_FORMATS = new Set(["md", "markdown", "txt", "text", "plain"]);
const isEditableDoc = (doc: DocLineage) => EDITABLE_FORMATS.has((doc.source_format || "").toLowerCase());
const editorPath = (collection: string, externalId: string) =>
  `/editor?collection=${encodeURIComponent(collection)}&doc=${encodeURIComponent(externalId)}`;
type DocStatusFilter = "all" | "active" | "archived";

export function DocumentsPage() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const qc = useQueryClient();
  const { t } = useI18n();
  const { activeCollection, openUploadModal } = useWorkspaceStore();
  const canWrite = useAuthStore(
    (s) => (s.currentUser?.effective_role ?? s.currentUser?.role) !== "viewer",
  );

  const canPurge = useAuthStore(
    (s) => s.loaded && !s.demoMode && (!s.initialized || s.currentUser?.permissions.includes("settings:write") === true),
  );

  const [globalFilter, setGlobalFilter] = useState("");
  const [atlasOpen, setAtlasOpen] = useState(false);
  useEffect(() => {
    if (searchParams.get("atlas") !== "1") return;
    setAtlasOpen(true);
    const next = new URLSearchParams(searchParams);
    next.delete("atlas");
    setSearchParams(next, { replace: true });
  }, [searchParams, setSearchParams]);
  const [statusFilter, setStatusFilter] = useState<DocStatusFilter>("all");
  const [sorting, setSorting] = useState<SortingState>([
    { id: "updated_at", desc: true },
  ]);
  const [deleteTarget, setDeleteTarget] = useState<DocLineage | null>(null);
  useEffect(() => {
    setDeleteTarget(null);
  }, [activeCollection, canPurge]);
  const [previewTarget, setPreviewTarget] = useState<DocumentReaderTarget | null>(null);

  const { data: docs = [], isLoading } = useQuery({
    queryKey: ["documents", activeCollection],
    queryFn: () => api.listDocuments(activeCollection, true),
  });

  const deleteMutation = useMutation({
    mutationFn: ({ externalId, hard }: { externalId: string; hard: boolean }) =>
      api.deleteDocument(activeCollection, externalId, hard),
    onSuccess: (res) => {
      setDeleteTarget(null);
      qc.invalidateQueries({ queryKey: ["collections"] });
      qc.invalidateQueries({ queryKey: ["documents", activeCollection] });
      qc.invalidateQueries({ queryKey: ["commits", activeCollection] });
      qc.invalidateQueries({ queryKey: ["system-health"] });
      toast.success(
        res.hard_delete
          ? t("docs.deletedToast", { id: res.external_id })
          : t("docs.archivedToast", { id: res.external_id }),
      );
    },
    onError: (err: Error) => toast.error(err.message),
  });
  const triggerDelete = deleteMutation.mutate;

  const filteredDocs = useMemo(() => {
    if (statusFilter === "active") return docs.filter((d) => !d.is_deleted);
    if (statusFilter === "archived") return docs.filter((d) => d.is_deleted);
    return docs;
  }, [docs, statusFilter]);

  const stats = useMemo(() => {
    let activeDocs = 0;
    let archivedDocs = 0;
    let totalText = 0;
    let totalVisual = 0;
    for (const d of docs) {
      if (d.is_deleted) archivedDocs += 1;
      else activeDocs += 1;
      totalText += d.active_text_chunks ?? 0;
      totalVisual += d.active_visual_chunks ?? 0;
    }
    return { activeDocs, archivedDocs, totalText, totalVisual };
  }, [docs]);

  const columns = useMemo(
    () => [
      colHelper.accessor("title", {
        header: t("docs.colDoc"),
        cell: (info) => {
          const row = info.row.original;
          const isPdf = row.source_format.toLowerCase() === "pdf";
          return (
            <div className="flex items-center gap-3 min-w-0 max-w-[380px] xl:max-w-[460px]">
              <div
                className={cn(
                  "flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border font-mono text-[10px] font-semibold uppercase",
                  isPdf
                    ? "border-delta-danger/25 bg-delta-danger/8 text-delta-danger"
                    : "border-hairline bg-sidebar text-fg-secondary",
                )}
              >
                {row.source_format.slice(0, 4)}
              </div>
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2 min-w-0">
                  <button
                    type="button"
                    title={row.title}
                    onClick={() =>
                      setPreviewTarget({
                        collection: activeCollection,
                        lineageId: row.lineage_id,
                        version: row.current_version,
                        title: row.title,
                      })
                    }
                    className="block max-w-full truncate text-[13px] font-medium text-fg hover:text-delta-shifted hover:underline text-left cursor-pointer"
                  >
                    {row.title}
                  </button>
                  {row.is_deleted && (
                    <Badge className="border-delta-expired/30 text-delta-expired text-[10px] shrink-0">
                      {t("docs.archived")}
                    </Badge>
                  )}
                  <ConnectorProviderBadge doc={row} />
                </div>
                <div
                  title={row.external_id}
                  className="mt-0.5 max-w-full font-mono text-[11px] text-fg-muted truncate"
                >
                  {row.external_id}
                </div>
              </div>
            </div>
          );
        },
      }),
      colHelper.accessor("current_version", {
        header: t("docs.colVersion"),
        cell: (info) => (
          <Badge className="font-mono text-[11px] font-medium text-fg whitespace-nowrap">
            v{info.getValue()}
          </Badge>
        ),
      }),
      colHelper.display({
        id: "chunks",
        header: t("docs.colChunks"),
        cell: (info) => {
          const row = info.row.original;
          return (
            <div className="flex flex-nowrap items-center gap-1.5 whitespace-nowrap font-mono text-[11.5px] tabular-nums">
              <span
                className="inline-flex items-center gap-1 rounded-md border border-hairline bg-sidebar/60 px-2 py-0.5 text-fg-secondary"
                title={t("docs.textChunks")}
              >
                <Type className="h-3 w-3 text-fg-muted" />
                {row.active_text_chunks}
                <span className="font-sans text-[10.5px] text-fg-muted">{t("docs.unitText")}</span>
              </span>
              <span
                className={cn(
                  "inline-flex items-center gap-1 rounded-md border px-2 py-0.5",
                  row.active_visual_chunks > 0
                    ? "border-delta-inserted/30 bg-delta-inserted/10 text-delta-inserted"
                    : "border-hairline bg-sidebar/40 text-fg-muted",
                )}
                title={t("docs.visualChunks")}
              >
                <ImageIcon className="h-3 w-3" />
                {row.active_visual_chunks}
                <span className="font-sans text-[10.5px] opacity-80">{t("docs.unitVisual")}</span>
              </span>
            </div>
          );
        },
      }),
      colHelper.accessor("updated_at", {
        header: t("docs.colUpdated"),
        cell: (info) => {
          const timestamp = info.getValue();
          const display = formatDateTime(timestamp);
          return (
            <time dateTime={timestamp} title={display} className="block truncate font-mono text-[11px] text-fg-muted tabular-nums">
              {display}
            </time>
          );
        },
      }),
      colHelper.display({
        id: "actions",
        header: "",
        cell: (info) => {
          const row = info.row.original;
          return (
            <div className="flex flex-nowrap items-center justify-end gap-1 whitespace-nowrap [&>button]:shrink-0">
              <Button
                variant="secondary"
                size="sm"
                aria-label={t("reader.open")}
                title={t("reader.open")}
                onClick={() =>
                  setPreviewTarget({
                    collection: activeCollection,
                    lineageId: row.lineage_id,
                    version: row.current_version,
                    title: row.title,
                  })
                }
                className="h-7 px-2.5 text-[11.5px]"
              >
                <BookOpen className="h-3.5 w-3.5" />
                <span>{t("reader.open")}</span>
              </Button>
              {canWrite && isEditableDoc(row) && !row.is_deleted && (
                <Button
                  variant="secondary"
                  size="sm"
                  aria-label={t("docs.actionEdit")}
                  title={t("docs.actionEdit")}
                  onClick={() => navigate(editorPath(activeCollection, row.external_id))}
                  className="h-7 px-2 text-[11.5px]"
                >
                  <Pencil className="h-3.5 w-3.5" />
                  <span>{t("docs.actionEdit")}</span>
                </Button>
              )}
              {canWrite && (
                <Button
                  variant="ghost"
                  size="sm"
                  aria-label={t("docs.actionNextVer")}
                  title={t("docs.actionNextVer")}
                  onClick={() => openUploadModal(row.external_id, row.title)}
                  className="h-7 px-2 text-[11.5px]"
                >
                  <Upload className="h-3.5 w-3.5" />
                  <span className="font-mono">v{row.current_version + 1}</span>
                </Button>
              )}
              <Button
                variant="ghost"
                size="sm"
                aria-label={t("docs.actionDiff")}
                title={t("docs.actionDiff")}
                onClick={() => navigate(`/diff/${row.lineage_id}`)}
                className="h-7 px-2 text-[11.5px]"
              >
                <FileDiff className="h-3.5 w-3.5" />
                <span className="hidden xl:inline">{t("docs.actionDiff")}</span>
              </Button>
              <Button
                variant="ghost"
                size="sm"
                aria-label={t("docs.actionTree")}
                title={t("docs.actionTree")}
                onClick={() => navigate(`/tree/${row.lineage_id}`)}
                className="h-7 w-7 p-0"
              >
                <GitBranch className="h-3.5 w-3.5" />
              </Button>
              {canWrite && !row.is_deleted && (
                <Button
                  variant="ghost"
                  size="sm"
                  aria-label={t("docs.actionArchive")}
                  title={t("docs.actionArchive")}
                  onClick={() => triggerDelete({ externalId: row.external_id, hard: false })}
                  className="h-7 w-7 p-0"
                >
                  <Archive className="h-3.5 w-3.5 text-fg-muted" />
                </Button>
              )}
              {canPurge && (
                <Button
                  variant="ghost"
                  size="sm"
                  aria-label={t("docs.actionDelete")}
                  title={t("docs.actionDelete")}
                  onClick={() => setDeleteTarget(row)}
                  className="h-7 w-7 p-0"
                >
                  <Trash2 className="h-3.5 w-3.5 text-delta-danger" />
                </Button>
              )}
            </div>
          );
        },
      }),
    ],
    [activeCollection, navigate, openUploadModal, triggerDelete, canWrite, canPurge, t],
  );

  const table = useReactTable({
    data: filteredDocs,
    columns,
    state: { globalFilter, sorting },
    onGlobalFilterChange: setGlobalFilter,
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });

  return (
    <div className="mx-auto w-full max-w-[1600px] space-y-4 sm:space-y-5 px-3.5 py-4 sm:px-6 sm:py-5">
      {/* Header Row (No duplicate Upload button — uses clean status filter + search) */}
      <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
        <div>
          <h1 className="text-lg sm:text-xl font-semibold text-fg">{t("docs.title")}</h1>
          <p className="mt-0.5 text-xs text-fg-muted">{t("docs.subtitle")}</p>
        </div>

        <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => setAtlasOpen(true)}
          >
            <Database className="h-3.5 w-3.5" />
            {t("docs.viewVisualize")}
          </Button>

          <>
              <div className="grid grid-cols-3 sm:inline-flex rounded-lg border border-hairline bg-sidebar p-0.5 text-xs">
                {(
                  [
                    { id: "all", label: t("docs.filterAll"), count: docs.length },
                    { id: "active", label: t("docs.filterActive"), count: stats.activeDocs },
                    { id: "archived", label: t("docs.filterArchived"), count: stats.archivedDocs },
                  ] as const
                ).map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setStatusFilter(tab.id)}
                    className={cn(
                      "inline-flex items-center justify-center gap-1.5 rounded-md px-2.5 py-1.5 sm:py-1 font-medium transition-colors cursor-pointer",
                      statusFilter === tab.id
                        ? "bg-card text-fg shadow-2xs"
                        : "text-fg-muted hover:text-fg",
                    )}
                  >
                    <span>{tab.label}</span>
                    <span className="font-mono text-[10px] opacity-70">{tab.count}</span>
                  </button>
                ))}
              </div>

              <div className="relative w-full sm:w-72">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-muted" />
                <Input
                  placeholder={t("docs.searchPlaceholder")}
                  value={globalFilter}
                  onChange={(e) => setGlobalFilter(e.target.value)}
                  className="pl-8"
                />
              </div>
            </>
        </div>
      </div>

          {/* Summary Metrics Strip */}
      <div className="grid grid-cols-2 gap-2.5 sm:gap-3 sm:grid-cols-4">
        <Card className="flex items-center justify-between px-3.5 py-2.5 sm:px-4 sm:py-3">
          <div>
            <div className="text-[11px] text-fg-muted">{t("docs.statActive")}</div>
            <div className="mt-1 font-mono text-lg sm:text-xl font-semibold text-fg tabular-nums">
              {stats.activeDocs}
            </div>
          </div>
          <FileText className="h-4 w-4 text-fg-muted/60" />
        </Card>
        <Card className="flex items-center justify-between px-3.5 py-2.5 sm:px-4 sm:py-3">
          <div>
            <div className="text-[11px] text-fg-muted">{t("docs.statTextChunks")}</div>
            <div className="mt-1 font-mono text-lg sm:text-xl font-semibold text-fg tabular-nums">
              {stats.totalText}
            </div>
          </div>
          <Type className="h-4 w-4 text-fg-muted/60" />
        </Card>
        <Card className="flex items-center justify-between px-3.5 py-2.5 sm:px-4 sm:py-3">
          <div>
            <div className="text-[11px] text-fg-muted">{t("docs.statVisualChunks")}</div>
            <div className="mt-1 font-mono text-lg sm:text-xl font-semibold text-delta-inserted tabular-nums">
              {stats.totalVisual}
            </div>
          </div>
          <ImageIcon className="h-4 w-4 text-delta-inserted/60" />
        </Card>
        <Card className="flex items-center justify-between px-3.5 py-2.5 sm:px-4 sm:py-3">
          <div>
            <div className="text-[11px] text-fg-muted">{t("docs.statArchived")}</div>
            <div className="mt-1 font-mono text-lg sm:text-xl font-semibold text-fg-muted tabular-nums">
              {stats.archivedDocs}
            </div>
          </div>
          <Archive className="h-4 w-4 text-fg-muted/60" />
        </Card>
      </div>

      {/* Mobile Native Card List (< md) — Zero Horizontal Scrolling */}
      <div className="space-y-2.5 md:hidden">
        {isLoading ? (
          <Card className="overflow-hidden">
            <TableRowsSkeleton rows={5} />
          </Card>
        ) : table.getRowModel().rows.length === 0 ? (
          <Card className="px-4 py-12 text-center text-xs text-fg-muted">{t("docs.empty")}</Card>
        ) : (
          table.getRowModel().rows.map((rowModel) => {
            const row = rowModel.original;
            const isPdf = row.source_format.toLowerCase() === "pdf";
            return (
              <Card key={rowModel.id} className="p-3.5 space-y-3">
                <div className="flex items-start gap-2.5">
                  <div
                    className={cn(
                      "flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border font-mono text-[10px] font-semibold uppercase",
                      isPdf
                        ? "border-delta-danger/25 bg-delta-danger/8 text-delta-danger"
                        : "border-hairline bg-sidebar text-fg-secondary",
                    )}
                  >
                    {row.source_format.slice(0, 4)}
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-start justify-between gap-2">
                      <button
                        type="button"
                        onClick={() =>
                          setPreviewTarget({
                            collection: activeCollection,
                            lineageId: row.lineage_id,
                            version: row.current_version,
                            title: row.title,
                          })
                        }
                        className="text-left text-[13.5px] font-semibold leading-snug text-fg line-clamp-2 hover:text-delta-shifted cursor-pointer"
                      >
                        {row.title}
                      </button>
                      <Badge className="shrink-0 font-mono text-[10.5px] font-medium text-fg">
                        v{row.current_version}
                      </Badge>
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-1.5 font-mono text-[10.5px] text-fg-muted">
                      <span className="truncate max-w-[200px]">{row.external_id}</span>
                      {row.is_deleted && (
                        <Badge className="border-delta-expired/30 text-delta-expired text-[9.5px]">
                          {t("docs.archived")}
                        </Badge>
                      )}
                      <ConnectorProviderBadge doc={row} />
                    </div>
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px] tabular-nums">
                  <div className="flex items-center gap-1.5">
                    <span className="inline-flex items-center gap-1 rounded-md border border-hairline bg-sidebar/60 px-2 py-0.5 text-fg-secondary">
                      <Type className="h-3 w-3 text-fg-muted" />
                      {row.active_text_chunks}
                      <span className="font-sans text-[10px] text-fg-muted">{t("docs.unitText")}</span>
                    </span>
                    <span
                      className={cn(
                        "inline-flex items-center gap-1 rounded-md border px-2 py-0.5",
                        row.active_visual_chunks > 0
                          ? "border-delta-inserted/30 bg-delta-inserted/10 text-delta-inserted"
                          : "border-hairline bg-sidebar/40 text-fg-muted",
                      )}
                    >
                      <ImageIcon className="h-3 w-3" />
                      {row.active_visual_chunks}
                      <span className="font-sans text-[10px] opacity-80">{t("docs.unitVisual")}</span>
                    </span>
                  </div>
                  <span className="text-[10.5px] text-fg-muted">
                    {formatDateTime(row.updated_at)}
                  </span>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-1.5 border-t border-hairline pt-2.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() =>
                        setPreviewTarget({
                          collection: activeCollection,
                          lineageId: row.lineage_id,
                          version: row.current_version,
                          title: row.title,
                        })
                      }
                      className="h-8 px-2.5 text-xs"
                    >
                      <BookOpen className="h-3.5 w-3.5" />
                      <span>{t("reader.open")}</span>
                    </Button>
                    {canWrite && isEditableDoc(row) && !row.is_deleted && (
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => navigate(editorPath(activeCollection, row.external_id))}
                        className="h-8 px-2.5 text-xs"
                      >
                        <Pencil className="h-3.5 w-3.5" />
                        <span>{t("docs.actionEdit")}</span>
                      </Button>
                    )}
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => navigate(`/diff/${row.lineage_id}`)}
                      className="h-8 px-2.5 text-xs"
                    >
                      <FileDiff className="h-3.5 w-3.5" />
                      <span>{t("docs.actionDiff")}</span>
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={t("docs.actionTree")}
                      onClick={() => navigate(`/tree/${row.lineage_id}`)}
                      className="h-8 w-8 p-0"
                    >
                      <GitBranch className="h-3.5 w-3.5" />
                    </Button>
                  </div>

                  {canWrite && (
                    <div className="flex items-center gap-1">
                      <Button
                        variant="ghost"
                        size="sm"
                        aria-label={t("docs.actionNextVer")}
                        onClick={() => openUploadModal(row.external_id, row.title)}
                        className="h-8 px-2 text-xs"
                      >
                        <Upload className="h-3.5 w-3.5" />
                        <span className="font-mono">v{row.current_version + 1}</span>
                      </Button>
                      {!row.is_deleted && (
                        <Button
                          variant="ghost"
                          size="sm"
                          aria-label={t("docs.actionArchive")}
                          onClick={() => triggerDelete({ externalId: row.external_id, hard: false })}
                          className="h-8 w-8 p-0"
                        >
                          <Archive className="h-3.5 w-3.5 text-fg-muted" />
                        </Button>
                      )}
                      {canPurge && (
                        <Button
                          variant="ghost"
                          size="sm"
                          aria-label={t("docs.actionDelete")}
                          onClick={() => setDeleteTarget(row)}
                          className="h-8 w-8 p-0"
                        >
                          <Trash2 className="h-3.5 w-3.5 text-delta-danger" />
                        </Button>
                      )}
                    </div>
                  )}
                </div>
              </Card>
            );
          })
        )}
      </div>

      {/* Desktop Full-Width Document Table (>= md) */}
      <Card className="hidden md:block overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[980px] table-fixed border-collapse text-left">
            <thead>
              {table.getHeaderGroups().map((hg) => (
                <tr
                  key={hg.id}
                  className="border-b border-hairline bg-sidebar/70 text-[11px] font-medium uppercase tracking-wider text-fg-muted"
                >
                  {hg.headers.map((header) => (
                    <th
                      key={header.id}
                      className={cn(
                        "px-3 py-2.5 whitespace-nowrap",
                        header.id === "title" && "w-auto",
                        header.id === "current_version" && "w-[88px]",
                        header.id === "chunks" && "w-[200px]",
                        header.id === "updated_at" && "w-[172px]",
                        header.id === "actions" && "w-[360px] xl:w-[410px] text-right",
                      )}
                    >
                      {header.isPlaceholder ? null : (
                        <button
                          type="button"
                          onClick={header.column.getToggleSortingHandler()}
                          className={cn(
                            "inline-flex items-center gap-1 whitespace-nowrap",
                            header.column.getCanSort() && "cursor-pointer hover:text-fg",
                          )}
                        >
                          {flexRender(header.column.columnDef.header, header.getContext())}
                          {header.column.getCanSort() && (
                            <ArrowUpDown className="h-3 w-3 opacity-50" />
                          )}
                        </button>
                      )}
                    </th>
                  ))}
                </tr>
              ))}
            </thead>
            <tbody className="divide-y divide-hairline">
              {isLoading ? (
                <tr>
                  <td colSpan={5} className="p-0">
                    <TableRowsSkeleton rows={6} />
                  </td>
                </tr>
              ) : table.getRowModel().rows.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-4 py-14 text-center text-xs text-fg-muted">
                    {t("docs.empty")}
                  </td>
                </tr>
              ) : (
                table.getRowModel().rows.map((row) => (
                  <tr key={row.id} className="hover:bg-elevated/55 transition-colors">
                    {row.getVisibleCells().map((cell) => (
                      <td
                        key={cell.id}
                        className={cn(
                          "px-3 py-3 align-middle",
                          cell.column.id === "title"
                            ? "overflow-hidden"
                            : "whitespace-nowrap",
                        )}
                      >
                        {flexRender(cell.column.columnDef.cell, cell.getContext())}
                      </td>
                    ))}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </Card>

      <Dialog open={atlasOpen} onOpenChange={setAtlasOpen}>
        <DialogContent
          aria-describedby={undefined}
          className="flex h-[94dvh] max-h-none max-w-[calc(100vw-1.5rem)] flex-col gap-3 overflow-hidden p-3 sm:p-4"
        >
          <DialogHeader className="shrink-0 pr-8">
            <DialogTitle>{t("viz.modeAtlas3d")}</DialogTitle>
          </DialogHeader>
          <DatabaseVisualization
            key={activeCollection}
            collection={activeCollection}
            onOpenReader={(target) => {
              setAtlasOpen(false);
              setPreviewTarget(target);
            }}
          />
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={canPurge && Boolean(deleteTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
        title={t("docs.confirmDeleteTitle", { title: deleteTarget?.title ?? "" })}
        description={t("docs.confirmDeleteDesc")}
        preview={deleteTarget?.external_id}
        cancelLabel={t("shell.cancel")}
        confirmLabel={t("chat.confirmDeleteBtn")}
        pending={deleteMutation.isPending}
        onConfirm={() => {
          if (canPurge && deleteTarget) {
            triggerDelete({ externalId: deleteTarget.external_id, hard: true });
          }
        }}
      />
      <DocumentPreviewDrawer target={previewTarget} onClose={() => setPreviewTarget(null)} />
    </div>
  );
}
