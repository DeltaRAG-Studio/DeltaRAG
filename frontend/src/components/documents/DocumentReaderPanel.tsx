import * as DialogPrimitive from "@radix-ui/react-dialog";
import { useQuery } from "@tanstack/react-query";
import { BookOpen, FileDiff, GitBranch, Loader2, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import type { TocNode } from "@/api/types";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { VisualRegionCanvas } from "@/components/diff/VisualRegionCanvas";
import { Badge, Button } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

function flattenToc(nodes: TocNode[], out: TocNode[] = []): TocNode[] {
  for (const n of nodes) {
    out.push(n);
    if (n.children.length > 0) flattenToc(n.children, out);
  }
  return out;
}

export interface DocumentReaderTarget {
  collection: string;
  lineageId: string;
  version?: number;
  sectionPath?: string;
  title?: string;
}

interface DocumentReaderBodyProps {
  target: DocumentReaderTarget;
  onClose: () => void;
  className?: string;
}

/**
 * Reusable full-featured Document Reader panel (Markdown + LaTeX + Mermaid + Visual Regions + TOC filter + Version switcher).
 * Used both as an embedded right side-panel in AI Chat and as a slide-over drawer in Documents / Search pages.
 */
export function DocumentReaderBody({ target, onClose, className }: DocumentReaderBodyProps) {
  const navigate = useNavigate();
  const { t } = useI18n();

  const [selectedVersion, setSelectedVersion] = useState<number | undefined>(target.version);
  const [selectedSection, setSelectedSection] = useState<string>(target.sectionPath || "");

  useEffect(() => {
    setSelectedVersion(target.version);
    setSelectedSection(target.sectionPath || "");
  }, [target.collection, target.lineageId, target.version, target.sectionPath]);

  const { data: versions = [] } = useQuery({
    queryKey: ["versions", target.collection, target.lineageId],
    queryFn: () => api.listVersions(target.collection, target.lineageId),
    enabled: Boolean(target.collection && target.lineageId),
  });

  const { data: treeData, isLoading, error } = useQuery({
    queryKey: [
      "reader-tree",
      target.collection,
      target.lineageId,
      selectedVersion ?? "latest",
      selectedSection,
    ],
    queryFn: () =>
      api.browseTree(target.collection, target.lineageId, selectedVersion, selectedSection),
    enabled: Boolean(target.collection && target.lineageId),
  });

  const flatSections = useMemo(
    () => flattenToc(treeData?.toc_tree ?? []),
    [treeData?.toc_tree],
  );

  const displayTitle = treeData?.title || target.title || t("reader.title");
  const displayVersion = treeData?.version ?? selectedVersion ?? versions[0]?.version;

  return (
    <div className={cn("flex h-full flex-col bg-canvas text-fg pt-safe pb-safe", className)}>
      {/* Reader Header */}
      <div className="flex items-start justify-between gap-2 border-b border-hairline bg-sidebar/60 px-3.5 sm:px-4 py-3">
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex items-center gap-1.5">
            <BookOpen className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
            <h2 className="truncate text-[13.5px] font-semibold text-fg">{displayTitle}</h2>
          </div>
          <div className="flex flex-wrap items-center gap-1.5 font-mono text-[10.5px] text-fg-muted">
            <span>{target.collection}</span>
            {treeData?.external_id && (
              <>
                <span>·</span>
                <span className="truncate max-w-[160px] sm:max-w-[180px]">{treeData.external_id}</span>
              </>
            )}
            {displayVersion != null && (
              <Badge className="font-mono text-[10px]">v{displayVersion}</Badge>
            )}
          </div>
        </div>

        <button
          type="button"
          aria-label={t("reader.closePanel")}
          title={t("reader.closePanel")}
          onClick={onClose}
          className="rounded-lg p-2 sm:p-1.5 text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Controls Bar: Version Picker, Section Filter, Quick Actions */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline bg-canvas px-3.5 sm:px-4 py-2">
        <div className="flex flex-wrap items-center gap-1.5 min-w-0 flex-1">
          {versions.length > 0 && (
            <select
              aria-label="Document version"
              value={displayVersion ?? versions[0].version}
              onChange={(e) => setSelectedVersion(Number(e.target.value))}
              className="h-8 sm:h-7 rounded-md border border-hairline bg-card px-2 font-mono text-xs sm:text-[11px] text-fg"
            >
              {versions.map((v) => (
                <option key={v.version_id} value={v.version}>
                  v{v.version}
                </option>
              ))}
            </select>
          )}

          {flatSections.length > 0 && (
            <select
              aria-label={t("reader.sections")}
              value={selectedSection}
              onChange={(e) => setSelectedSection(e.target.value)}
              className="h-8 sm:h-7 min-w-0 flex-1 sm:flex-initial sm:max-w-[210px] truncate rounded-md border border-hairline bg-card px-2 text-xs sm:text-[11px] text-fg"
            >
              <option value="">{t("reader.allSections")}</option>
              {flatSections.map((sec, idx) => (
                <option key={`${sec.node_id}-${idx}`} value={sec.section_path}>
                  {"  ".repeat(Math.max(0, sec.level - 1))}
                  {sec.title}
                </option>
              ))}
            </select>
          )}
        </div>

        <div className="flex items-center gap-1 shrink-0">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 px-2 text-[11px]"
            onClick={() => {
              onClose();
              navigate(`/diff/${target.lineageId}`);
            }}
          >
            <FileDiff className="h-3 w-3" />
            <span>{t("reader.openDiff")}</span>
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 px-2 text-[11px]"
            onClick={() => {
              onClose();
              navigate(`/tree/${target.lineageId}`);
            }}
          >
            <GitBranch className="h-3 w-3" />
            <span>{t("reader.openTree")}</span>
          </Button>
        </div>
      </div>

      {/* Document Content Stream */}
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
        {isLoading ? (
          <div className="flex items-center justify-center gap-2 py-16 text-xs text-fg-muted">
            <Loader2 className="h-4 w-4 animate-spin" />
            <span>{t("reader.loading")}</span>
          </div>
        ) : error ? (
          <div className="rounded-xl border border-delta-danger/30 bg-delta-danger/8 p-4 text-xs text-delta-danger">
            {error instanceof Error ? error.message : String(error)}
          </div>
        ) : !treeData || treeData.chunks.length === 0 ? (
          <div className="py-16 text-center text-xs text-fg-muted">{t("reader.empty")}</div>
        ) : (
          <div className="space-y-4">
            {treeData.chunks.map((ch) => (
              <article
                key={ch.chunk_id}
                className="rounded-xl border border-hairline bg-card/85 p-3.5 space-y-2.5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline/70 pb-1.5">
                  <span className="text-[11.5px] font-medium text-fg-secondary truncate">
                    {ch.section_path || displayTitle}
                  </span>
                  <div className="flex items-center gap-1.5 font-mono text-[10px] text-fg-muted shrink-0">
                    <Badge className="text-[10px]">
                      {ch.modality === "visual_region" ? t("diff.modVisual") : t("diff.modText")}
                    </Badge>
                    {ch.page_num != null && <span>p.{ch.page_num}</span>}
                  </div>
                </div>

                {ch.modality === "visual_region" && ch.blob_uri && (
                  <VisualRegionCanvas currentUri={ch.blob_uri} caption={ch.text_content} />
                )}

                {ch.text_content && (
                  <MarkdownRenderer content={ch.text_content} className="text-[13px]" />
                )}
              </article>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

/**
 * Slide-over Right Drawer wrapper for DocumentReaderBody (used in DocumentsPage, SearchPlaygroundPage, etc.).
 */
export function DocumentPreviewDrawer({
  target,
  onClose,
}: {
  target: DocumentReaderTarget | null;
  onClose: () => void;
}) {
  return (
    <DialogPrimitive.Root
      open={Boolean(target)}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="dialog-overlay-anim fixed inset-0 z-50 bg-black/45 backdrop-blur-[2px]" />
        <DialogPrimitive.Content className="fixed inset-y-0 right-0 z-50 flex w-full max-w-2xl flex-col border-l border-hairline-strong bg-canvas shadow-2xl focus:outline-none">
          <DialogPrimitive.Title className="sr-only">Document Reader</DialogPrimitive.Title>
          {target && <DocumentReaderBody target={target} onClose={onClose} />}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
