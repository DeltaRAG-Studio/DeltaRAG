import { Check, Database, FileText, Search } from "lucide-react";
import { useMemo, useState } from "react";
import type { CollectionInfo, DocLineage } from "@/api/types";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Input,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

type ScopedDocument = DocLineage & { _collection: string };

interface SearchScopeModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  activeCollection: string;
  allCollections: CollectionInfo[];
  effectiveCollections: string[];
  scopedDocuments: ScopedDocument[];
  selectedLineageIds: string[];
  onSelectAllCollections: () => void;
  onResetCurrentCollection: () => void;
  onToggleCollection: (name: string) => void;
  onToggleLineageId: (lineageId: string) => void;
  onClearLineageIds: () => void;
}

export function SearchScopeModal({
  open,
  onOpenChange,
  allCollections,
  effectiveCollections,
  scopedDocuments,
  selectedLineageIds,
  onSelectAllCollections,
  onResetCurrentCollection,
  onToggleCollection,
  onToggleLineageId,
  onClearLineageIds,
}: SearchScopeModalProps) {
  const { t } = useI18n();
  const [filter, setFilter] = useState("");

  const filteredDocs = useMemo(() => {
    const q = filter.trim().toLowerCase();
    if (!q) return scopedDocuments;
    return scopedDocuments.filter(
      (d) =>
        d.title.toLowerCase().includes(q) ||
        d.external_id.toLowerCase().includes(q) ||
        d._collection.toLowerCase().includes(q),
    );
  }, [scopedDocuments, filter]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl rounded-2xl">
        <DialogHeader>
          <DialogTitle>{t("chat.scopeModalTitle")}</DialogTitle>
          <DialogDescription>{t("chat.scopeModalDesc")}</DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          <div className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-medium text-fg-secondary">
                {t("chat.scopeCollections")}
              </span>
              <div className="flex items-center gap-2 text-[11px]">
                <button
                  type="button"
                  onClick={onSelectAllCollections}
                  className="text-fg-muted hover:text-fg transition-colors cursor-pointer"
                >
                  {t("chat.scopeSelectAll")}
                </button>
                <span className="text-hairline-strong">·</span>
                <button
                  type="button"
                  onClick={onResetCurrentCollection}
                  className="text-fg-muted hover:text-fg transition-colors cursor-pointer"
                >
                  {t("chat.scopeCurrentOnly")}
                </button>
              </div>
            </div>

            <div className="flex flex-wrap gap-1.5">
              {allCollections.map((col) => {
                const checked = effectiveCollections.includes(col.name);
                return (
                  <button
                    key={col.collection_id}
                    type="button"
                    onClick={() => onToggleCollection(col.name)}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs transition-colors cursor-pointer",
                      checked
                        ? "border-accent bg-accent text-accent-fg font-medium"
                        : "border-hairline bg-sidebar/50 text-fg-secondary hover:bg-muted hover:text-fg",
                    )}
                  >
                    <Database className="h-3 w-3" />
                    <span className="font-mono">{col.name}</span>
                    <span className="opacity-70 text-[10px]">({col.document_count})</span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="space-y-2 border-t border-hairline pt-3">
            <div className="flex items-center justify-between">
              <div>
                <div className="text-xs font-medium text-fg-secondary">
                  {t("chat.scopeFiles")}
                </div>
                <div className="text-[11px] text-fg-muted">{t("chat.scopeFilesHint")}</div>
              </div>
              {selectedLineageIds.length > 0 && (
                <button
                  type="button"
                  onClick={onClearLineageIds}
                  className="text-[11px] text-delta-shifted hover:underline cursor-pointer"
                >
                  {t("chat.scopeClearFiles")} ({selectedLineageIds.length})
                </button>
              )}
            </div>

            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-muted" />
              <Input
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                placeholder={t("chat.scopeFilesPlaceholder")}
                className="pl-8"
              />
            </div>

            {filteredDocs.length === 0 ? (
              <div className="rounded-xl border border-dashed border-hairline py-6 text-center text-xs text-fg-muted">
                {t("chat.scopeNoDocs")}
              </div>
            ) : (
              <div className="max-h-56 space-y-1 overflow-y-auto pr-1">
                {filteredDocs.map((doc) => {
                  const checked = selectedLineageIds.includes(doc.lineage_id);
                  return (
                    <button
                      key={`${doc._collection}-${doc.lineage_id}`}
                      type="button"
                      onClick={() => onToggleLineageId(doc.lineage_id)}
                      className={cn(
                        "flex w-full items-center justify-between gap-2 rounded-lg border px-2.5 py-2 text-left transition-colors cursor-pointer",
                        checked
                          ? "border-delta-shifted/50 bg-delta-shifted/10"
                          : "border-hairline bg-card hover:bg-muted/40",
                      )}
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <FileText className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                        <div className="min-w-0">
                          <div className="truncate text-xs font-medium text-fg">
                            {doc.title}
                          </div>
                          <div className="truncate font-mono text-[10px] text-fg-muted">
                            {doc._collection} · {doc.external_id} · v{doc.current_version}
                          </div>
                        </div>
                      </div>
                      <span
                        className={cn(
                          "flex h-4 w-4 shrink-0 items-center justify-center rounded border",
                          checked
                            ? "border-accent bg-accent text-accent-fg"
                            : "border-hairline-strong",
                        )}
                      >
                        {checked && <Check className="h-3 w-3" />}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          <div className="flex justify-end pt-1">
            <Button
              type="button"
              variant="primary"
              size="sm"
              onClick={() => onOpenChange(false)}
            >
              {t("chat.scopeDone")}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
