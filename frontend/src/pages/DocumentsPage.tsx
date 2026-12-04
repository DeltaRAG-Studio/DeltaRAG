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
  FileDiff,
  GitBranch,
  Image as ImageIcon,
  Search,
  Trash2,
  Type,
  Upload,
} from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { DocLineage } from "@/api/types";
import { Badge, Button, Card, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn, formatDateTime } from "@/lib/utils";
import { useWorkspaceStore } from "@/stores/workspaceStore";

const colHelper = createColumnHelper<DocLineage>();

export function DocumentsPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { t } = useI18n();
  const { activeCollection, openUploadModal } = useWorkspaceStore();

  const [globalFilter, setGlobalFilter] = useState("");
  const [sorting, setSorting] = useState<SortingState>([
    { id: "updated_at", desc: true },
  ]);

  const { data: docs = [], isLoading } = useQuery({
    queryKey: ["documents", activeCollection],
    queryFn: () => api.listDocuments(activeCollection, true),
  });

  const deleteMutation = useMutation({
    mutationFn: ({ externalId, hard }: { externalId: string; hard: boolean }) =>
      api.deleteDocument(activeCollection, externalId, hard),
    onSuccess: (res) => {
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

  const columns = useMemo(
    () => [
      colHelper.accessor("title", {
        header: t("docs.colDoc"),
        cell: (info) => {
          const row = info.row.original;
          return (
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => navigate(`/diff/${row.lineage_id}`)}
                  className="truncate text-[13px] font-medium text-fg hover:underline text-left cursor-pointer"
                >
                  {row.title}
                </button>
                <Badge className="font-mono text-[10px] uppercase">{row.source_format}</Badge>
                {row.is_deleted && (
                  <Badge className="border-delta-expired/30 text-delta-expired text-[10px]">
                    {t("docs.archived")}
                  </Badge>
                )}
              </div>
              <div className="font-mono text-[11px] text-fg-muted truncate">
                {row.external_id}
              </div>
            </div>
          );
        },
      }),
      colHelper.accessor("current_version", {
        header: t("docs.colVersion"),
        cell: (info) => (
          <Badge className="font-mono text-[11px] text-fg">v{info.getValue()}</Badge>
        ),
      }),
      colHelper.display({
        id: "chunks",
        header: t("docs.colChunks"),
        cell: (info) => {
          const row = info.row.original;
          return (
            <div className="flex items-center gap-2 font-mono text-xs tabular-nums text-fg-secondary">
              <span className="inline-flex items-center gap-1" title={t("docs.textChunks")}>
                <Type className="h-3 w-3 text-fg-muted" />
                {row.active_text_chunks}
              </span>
              <span className="inline-flex items-center gap-1" title={t("docs.visualChunks")}>
                <ImageIcon className="h-3 w-3 text-fg-muted" />
                {row.active_visual_chunks}
              </span>
            </div>
          );
        },
      }),
      colHelper.accessor("updated_at", {
        header: t("docs.colUpdated"),
        cell: (info) => (
          <span className="font-mono text-[11px] text-fg-muted tabular-nums">
            {formatDateTime(info.getValue())}
          </span>
        ),
      }),
      colHelper.display({
        id: "actions",
        header: "",
        cell: (info) => {
          const row = info.row.original;
          return (
            <div className="flex items-center justify-end gap-1">
              <Button
                variant="ghost"
                size="sm"
                title={t("docs.actionNextVer")}
                onClick={() => openUploadModal(row.external_id, row.title)}
              >
                <Upload className="h-3.5 w-3.5" />
                <span className="hidden xl:inline">v{row.current_version + 1}</span>
              </Button>
              <Button
                variant="ghost"
                size="sm"
                title={t("docs.actionDiff")}
                onClick={() => navigate(`/diff/${row.lineage_id}`)}
              >
                <FileDiff className="h-3.5 w-3.5" />
                <span className="hidden lg:inline">{t("docs.actionDiff")}</span>
              </Button>
              <Button
                variant="ghost"
                size="sm"
                title={t("docs.actionTree")}
                onClick={() => navigate(`/tree/${row.lineage_id}`)}
              >
                <GitBranch className="h-3.5 w-3.5" />
              </Button>
              {!row.is_deleted && (
                <Button
                  variant="ghost"
                  size="sm"
                  title={t("docs.actionArchive")}
                  onClick={() =>
                    deleteMutation.mutate({ externalId: row.external_id, hard: false })
                  }
                >
                  <Archive className="h-3.5 w-3.5 text-fg-muted" />
                </Button>
              )}
              <Button
                variant="ghost"
                size="sm"
                title={t("docs.actionDelete")}
                onClick={() =>
                  deleteMutation.mutate({ externalId: row.external_id, hard: true })
                }
              >
                <Trash2 className="h-3.5 w-3.5 text-delta-danger" />
              </Button>
            </div>
          );
        },
      }),
    ],
    [navigate, openUploadModal, deleteMutation, t],
  );

  const table = useReactTable({
    data: docs,
    columns,
    state: { globalFilter, sorting },
    onGlobalFilterChange: setGlobalFilter,
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-fg">{t("docs.title")}</h1>
          <p className="mt-0.5 text-xs text-fg-muted">{t("docs.subtitle")}</p>
        </div>
        <div className="flex items-center gap-2">
          <div className="relative w-64">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-fg-muted" />
            <Input
              placeholder={t("docs.searchPlaceholder")}
              value={globalFilter}
              onChange={(e) => setGlobalFilter(e.target.value)}
              className="pl-8"
            />
          </div>
          <Button variant="primary" size="sm" onClick={() => openUploadModal()}>
            <Upload className="h-3.5 w-3.5" />
            {t("shell.uploadDoc")}
          </Button>
        </div>
      </div>

      <Card className="overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left">
            <thead>
              {table.getHeaderGroups().map((hg) => (
                <tr
                  key={hg.id}
                  className="border-b border-hairline bg-sidebar/70 text-[11px] font-medium uppercase tracking-wider text-fg-muted"
                >
                  {hg.headers.map((header) => (
                    <th key={header.id} className="px-4 py-2.5">
                      {header.isPlaceholder ? null : (
                        <button
                          type="button"
                          onClick={header.column.getToggleSortingHandler()}
                          className={cn(
                            "inline-flex items-center gap-1",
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
                  <td colSpan={5} className="px-4 py-10 text-center text-xs text-fg-muted">
                    {t("docs.loading")}
                  </td>
                </tr>
              ) : table.getRowModel().rows.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-4 py-12 text-center text-xs text-fg-muted">
                    {t("docs.empty")}
                  </td>
                </tr>
              ) : (
                table.getRowModel().rows.map((row) => (
                  <tr key={row.id} className="hover:bg-elevated/50 transition-colors">
                    {row.getVisibleCells().map((cell) => (
                      <td key={cell.id} className="px-4 py-3 align-middle">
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
    </div>
  );
}
