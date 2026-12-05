import { useQuery } from "@tanstack/react-query";
import { ChevronDown, FileText, GitCompare, Image as ImageIcon, LayoutGrid } from "lucide-react";
import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { api } from "@/api/client";
import type { TocDiffNode, TocNode } from "@/api/types";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { MerkleTopologyCanvas } from "@/components/tree/MerkleTopologyCanvas";
import { Badge, Card, Collapsible, DeltaBadge } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { useWorkspaceStore } from "@/stores/workspaceStore";

function TocTreeItem({
  node,
  selectedPath,
  onSelect,
  depth = 0,
}: {
  node: TocNode;
  selectedPath: string;
  onSelect: (sectionPath: string) => void;
  depth?: number;
}) {
  const [open, setOpen] = useState(true);
  const hasChildren = node.children.length > 0;
  const active = selectedPath === node.section_path;

  return (
    <div>
      <div
        onClick={() => onSelect(node.section_path)}
        style={{ paddingLeft: `${Math.min(depth, 5) * 12 + 8}px` }}
        className={cn(
          "flex items-center justify-between gap-2 rounded-md py-1.5 pr-2 text-xs transition-colors cursor-pointer",
          active
            ? "bg-card text-fg border border-hairline shadow-2xs"
            : "text-fg-secondary hover:bg-muted/60",
        )}
      >
        <div className="flex items-center gap-1 min-w-0">
          {hasChildren ? (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setOpen((o) => !o);
              }}
              className="p-0.5 text-fg-muted hover:text-fg cursor-pointer"
            >
              <ChevronDown
                className={cn(
                  "h-3 w-3 transition-transform duration-200",
                  !open && "-rotate-90",
                )}
              />
            </button>
          ) : (
            <span className="w-4" />
          )}
          <span className="truncate font-medium">{node.title}</span>
        </div>
        <div className="flex items-center gap-1.5 shrink-0 font-mono text-[10px] text-fg-muted">
          {node.visual_count > 0 && (
            <span className="inline-flex items-center gap-0.5">
              <ImageIcon className="h-2.5 w-2.5" />
              {node.visual_count}
            </span>
          )}
          {node.page_num != null && <span>p.{node.page_num}</span>}
        </div>
      </div>

      {hasChildren && (
        <Collapsible open={open}>
          <div className="mt-0.5 space-y-0.5">
            {node.children.map((ch) => (
              <TocTreeItem
                key={ch.section_path}
                node={ch}
                selectedPath={selectedPath}
                onSelect={onSelect}
                depth={depth + 1}
              />
            ))}
          </div>
        </Collapsible>
      )}
    </div>
  );
}

function TocDiffItem({ node, depth = 0 }: { node: TocDiffNode; depth?: number }) {
  return (
    <div>
      <div
        style={{ paddingLeft: `${Math.min(depth, 5) * 12 + 8}px` }}
        className="flex items-center justify-between gap-2 rounded-md border border-transparent py-1.5 pr-3 text-xs hover:bg-muted/50"
      >
        <div className="flex items-center gap-2 min-w-0">
          <DeltaBadge state={node.status} />
          <span className="truncate font-medium text-fg">{node.title}</span>
        </div>
        <div className="font-mono text-[10px] text-fg-muted tabular-nums">
          {node.page_a != null && node.page_b != null && node.page_a !== node.page_b
            ? `p.${node.page_a} → p.${node.page_b}`
            : node.page_b != null
              ? `p.${node.page_b}`
              : node.page_a != null
                ? `p.${node.page_a}`
                : ""}
        </div>
      </div>
      {node.children.length > 0 && (
        <div className="space-y-0.5">
          {node.children.map((ch) => (
            <TocDiffItem key={ch.section_path} node={ch} depth={depth + 1} />
          ))}
        </div>
      )}
    </div>
  );
}

export function TreeExplorerPage() {
  const { lineageId: paramLineageId } = useParams<{ lineageId?: string }>();
  const navigate = useNavigate();
  const { t } = useI18n();
  const { activeCollection } = useWorkspaceStore();

  const [mode, setMode] = useState<"atlas" | "diff" | "browse">("atlas");
  const [atlasScope, setAtlasScope] = useState<"collection" | "doc_diff">("collection");
  const [selectedSection, setSelectedSection] = useState("");
  const [verA, setVerA] = useState<number>(1);
  const [verB, setVerB] = useState<number>(1);

  const { data: docs = [] } = useQuery({
    queryKey: ["documents", activeCollection],
    queryFn: () => api.listDocuments(activeCollection, true),
  });

  const activeLineageId = paramLineageId || docs[0]?.lineage_id || "";
  const activeDoc = docs.find((d) => d.lineage_id === activeLineageId);

  useEffect(() => {
    if (activeDoc) {
      setVerB(activeDoc.current_version);
      setVerA(Math.max(1, activeDoc.current_version - 1));
      setSelectedSection("");
    }
  }, [activeDoc?.lineage_id, activeDoc?.current_version]);

  const effectiveVerB = activeDoc ? Math.min(verB, activeDoc.current_version) : 1;
  const effectiveVerA = activeDoc ? Math.min(verA, activeDoc.current_version) : 1;

  const {
    data: treeData,
    isLoading: treeLoading,
    error: treeError,
  } = useQuery({
    queryKey: ["browse-tree", activeCollection, activeLineageId, effectiveVerB, selectedSection],
    queryFn: () =>
      api.browseTree(activeCollection, activeLineageId, effectiveVerB, selectedSection),
    enabled:
      Boolean(activeDoc && activeLineageId) &&
      (mode === "browse" || (mode === "atlas" && atlasScope === "collection")),
  });

  const {
    data: diffData,
    isLoading: diffLoading,
    error: diffError,
  } = useQuery({
    queryKey: ["tree-diff", activeCollection, activeLineageId, effectiveVerA, effectiveVerB],
    queryFn: () =>
      api.compareVersions(activeCollection, activeLineageId, effectiveVerA, effectiveVerB),
    enabled:
      Boolean(activeDoc && activeLineageId) &&
      (mode === "diff" || (mode === "atlas" && atlasScope === "doc_diff")) &&
      effectiveVerB >= 1,
  });

  return (
    <div className="mx-auto w-full max-w-[1440px] space-y-4 sm:space-y-5 px-3.5 py-4 sm:px-6 sm:py-5">
      {/* Header & Controls */}
      <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
        <div>
          <h1 className="text-lg sm:text-xl font-semibold text-fg">{t("tree.title")}</h1>
          <p className="mt-0.5 text-xs text-fg-muted">{t("tree.subtitle")}</p>
        </div>

        <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
          <select
            value={activeLineageId}
            onChange={(e) => navigate(`/tree/${e.target.value}`)}
            className="h-9 sm:h-8 w-full sm:w-auto sm:max-w-[340px] truncate rounded-md border border-hairline bg-card px-2.5 text-sm sm:text-xs text-fg"
          >
            {docs.map((d) => (
              <option key={d.lineage_id} value={d.lineage_id}>
                {d.title} (v{d.current_version})
              </option>
            ))}
          </select>

          <div className="grid w-full grid-cols-3 sm:inline-flex sm:w-auto rounded-md border border-hairline bg-sidebar p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setMode("atlas")}
              className={cn(
                "flex items-center justify-center gap-1 rounded px-2 sm:px-2.5 py-1.5 sm:py-1 font-medium cursor-pointer",
                mode === "atlas" ? "bg-card text-fg shadow-2xs" : "text-fg-muted",
              )}
            >
              <LayoutGrid className="h-3.5 w-3.5 shrink-0" />
              <span className="truncate">{t("atlas.modeAtlas")}</span>
            </button>
            <button
              type="button"
              onClick={() => setMode("diff")}
              className={cn(
                "flex items-center justify-center gap-1 rounded px-2 sm:px-2.5 py-1.5 sm:py-1 font-medium cursor-pointer",
                mode === "diff" ? "bg-card text-fg shadow-2xs" : "text-fg-muted",
              )}
            >
              <GitCompare className="h-3.5 w-3.5 shrink-0" />
              <span className="truncate">{t("tree.modeDiff")}</span>
            </button>
            <button
              type="button"
              onClick={() => setMode("browse")}
              className={cn(
                "flex items-center justify-center gap-1 rounded px-2 sm:px-2.5 py-1.5 sm:py-1 font-medium cursor-pointer",
                mode === "browse" ? "bg-card text-fg shadow-2xs" : "text-fg-muted",
              )}
            >
              <FileText className="h-3.5 w-3.5 shrink-0" />
              <span className="truncate">{t("tree.modeBrowse")}</span>
            </button>
          </div>
        </div>
      </div>

      {!activeLineageId ? (
        <Card className="py-12 text-center text-xs text-fg-muted">{t("tree.empty")}</Card>
      ) : mode === "atlas" ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="inline-flex rounded-md border border-hairline bg-sidebar p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setAtlasScope("collection")}
                className={cn(
                  "rounded px-2.5 py-1 font-medium cursor-pointer",
                  atlasScope === "collection" ? "bg-card text-fg shadow-2xs" : "text-fg-muted",
                )}
              >
                {t("atlas.scopeCollection")}
              </button>
              <button
                type="button"
                onClick={() => setAtlasScope("doc_diff")}
                className={cn(
                  "rounded px-2.5 py-1 font-medium cursor-pointer",
                  atlasScope === "doc_diff" ? "bg-card text-fg shadow-2xs" : "text-fg-muted",
                )}
              >
                {t("atlas.scopeDocDiff")}
              </button>
            </div>

            {atlasScope === "doc_diff" && activeDoc && (
              <div className="flex items-center gap-1.5 font-mono text-xs">
                <select
                  value={verA}
                  onChange={(e) => setVerA(Number(e.target.value))}
                  className="rounded border border-hairline bg-card px-1.5 py-1"
                >
                  {Array.from({ length: activeDoc.current_version }, (_, i) => i + 1).map((v) => (
                    <option key={v} value={v}>
                      v{v}
                    </option>
                  ))}
                </select>
                <span className="text-fg-muted">→</span>
                <select
                  value={verB}
                  onChange={(e) => setVerB(Number(e.target.value))}
                  className="rounded border border-hairline bg-card px-1.5 py-1"
                >
                  {Array.from({ length: activeDoc.current_version }, (_, i) => i + 1).map((v) => (
                    <option key={v} value={v}>
                      v{v}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>

          {/* Full-Width 50% Left Animated Chart / 50% Right Text Breakdown Showcase */}
          <MerkleTopologyCanvas
            scope={atlasScope}
            collectionName={activeCollection}
            docs={docs}
            activeDoc={activeDoc}
            tocDiff={diffData?.toc_diff}
            verA={effectiveVerA}
            verB={effectiveVerB}
            selectedLineageId={activeLineageId}
            selectedSectionPath={selectedSection}
            onSelectNode={({ lineageId, sectionPath }) => {
              if (lineageId && lineageId !== activeLineageId) {
                navigate(`/tree/${lineageId}`);
              }
              setSelectedSection(sectionPath ?? "");
            }}
          />

          {/* Selected Document / Section Content Preview */}
          <Card className="min-w-0 flex flex-col p-4 space-y-3">
            <div className="flex items-center justify-between border-b border-hairline pb-2">
              <span className="truncate text-xs font-semibold text-fg">
                {selectedSection || activeDoc?.title || t("tree.allSections")}
              </span>
              {selectedSection && (
                <button
                  type="button"
                  onClick={() => setSelectedSection("")}
                  className="text-[11px] text-fg-muted hover:text-fg cursor-pointer shrink-0"
                >
                  {t("tree.showAll")}
                </button>
              )}
            </div>

            <div className="max-h-[460px] space-y-2.5 overflow-y-auto pr-1">
              {atlasScope === "doc_diff" ? (
                diffLoading ? (
                  <div className="py-10 text-center text-xs text-fg-muted">
                    {t("tree.loading")}
                  </div>
                ) : (
                  (diffData?.anchor_changes ?? [])
                    .filter(
                      (pair) =>
                        !selectedSection ||
                        pair.section_path.startsWith(selectedSection),
                    )
                    .map((pair) => (
                      <div
                        key={`${pair.anchor_id}-${pair.change_type}`}
                        className="rounded-md border border-hairline bg-canvas p-2.5 space-y-1.5 text-xs"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <DeltaBadge state={pair.change_type} />
                          <span className="truncate font-medium text-fg-secondary">
                            {pair.section_path}
                          </span>
                        </div>
                        {pair.after?.text_content && (
                          <MarkdownRenderer
                            content={pair.after.text_content}
                            className="text-[12px] text-fg"
                          />
                        )}
                      </div>
                    ))
                )
              ) : treeLoading ? (
                <div className="py-10 text-center text-xs text-fg-muted">
                  {t("tree.loading")}
                </div>
              ) : !treeData || treeData.chunks.length === 0 ? (
                <div className="py-10 text-center text-xs text-fg-muted">
                  {t("atlas.clickNodeHint")}
                </div>
              ) : (
                treeData.chunks.map((ch) => (
                  <div
                    key={ch.chunk_id}
                    className="rounded-md border border-hairline bg-canvas p-3 space-y-2 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium text-fg-secondary">
                        {ch.section_path}
                      </span>
                      <Badge className="font-mono text-[10px] shrink-0">
                        {ch.modality === "visual_region"
                          ? t("diff.modVisual")
                          : t("diff.modText")}{" "}
                        · p.{ch.page_num ?? 1}
                      </Badge>
                    </div>
                    {ch.blob_uri && (
                      <img
                        src={`/${ch.blob_uri}`}
                        alt={ch.section_path}
                        loading="lazy"
                        className="max-h-40 w-full rounded border border-hairline object-contain"
                      />
                    )}
                    <MarkdownRenderer
                      content={ch.text_content}
                      className="text-[12px] text-fg"
                    />
                  </div>
                ))
              )}
            </div>
          </Card>
        </div>
      ) : mode === "diff" ? (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <Card className="lg:col-span-5 p-4 space-y-3">
            <div className="flex items-center justify-between border-b border-hairline pb-2.5">
              <span className="text-xs font-semibold text-fg">{t("tree.tocDiffTitle")}</span>
              {activeDoc && (
                <div className="flex items-center gap-1.5 font-mono text-xs">
                  <select
                    value={verA}
                    onChange={(e) => setVerA(Number(e.target.value))}
                    className="rounded border border-hairline bg-canvas px-1.5 py-0.5"
                  >
                    {Array.from({ length: activeDoc.current_version }, (_, i) => i + 1).map(
                      (v) => (
                        <option key={v} value={v}>
                          v{v}
                        </option>
                      ),
                    )}
                  </select>
                  <span className="text-fg-muted">→</span>
                  <select
                    value={verB}
                    onChange={(e) => setVerB(Number(e.target.value))}
                    className="rounded border border-hairline bg-canvas px-1.5 py-0.5"
                  >
                    {Array.from({ length: activeDoc.current_version }, (_, i) => i + 1).map(
                      (v) => (
                        <option key={v} value={v}>
                          v{v}
                        </option>
                      ),
                    )}
                  </select>
                </div>
              )}
            </div>

            <div className="space-y-0.5">
              {diffLoading ? (
                <div className="py-8 text-center text-xs text-fg-muted">{t("tree.loading")}</div>
              ) : diffError ? (
                <div className="py-8 text-center text-xs text-delta-danger">
                  {t("tree.loadError", {
                    msg: diffError instanceof Error ? diffError.message : String(diffError),
                  })}
                </div>
              ) : (
                diffData?.toc_diff.map((n, idx) => (
                  <TocDiffItem key={`${n.section_path}-${idx}`} node={n} />
                ))
              )}
            </div>
          </Card>

          <Card className="lg:col-span-7 p-4 space-y-3">
            <div className="flex items-center justify-between border-b border-hairline pb-2.5">
              <span className="text-xs font-semibold text-fg">
                {t("tree.changesTitle", { count: diffData?.anchor_changes.length ?? 0 })}
              </span>
              {diffData?.summary && (
                <div className="flex gap-2 font-mono text-[10px] text-fg-muted">
                  <span>{diffData.summary.modified ?? 0} mod</span>
                  <span>{diffData.summary.added ?? 0} add</span>
                  <span>{diffData.summary.removed ?? 0} rem</span>
                  <span>{diffData.summary.shifted ?? 0} shift</span>
                </div>
              )}
            </div>

            <div className="space-y-3 max-h-[600px] overflow-y-auto pr-1">
              {diffData?.anchor_changes.length === 0 ? (
                <div className="py-10 text-center text-xs text-fg-muted">
                  {t("tree.noChanges", { a: verA, b: verB })}
                </div>
              ) : (
                diffData?.anchor_changes.map((pair) => (
                  <div
                    key={`${pair.anchor_id}-${pair.change_type}`}
                    className="rounded-md border border-hairline bg-canvas p-3 space-y-2 text-xs"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex min-w-0 items-center gap-2">
                        <DeltaBadge state={pair.change_type} />
                        <span className="truncate font-medium text-fg">{pair.section_path}</span>
                      </div>
                      <Badge className="text-[10px]">
                        {pair.modality === "visual_region"
                          ? t("diff.modVisual")
                          : t("diff.modText")}
                      </Badge>
                    </div>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      {pair.before && (
                        <div className="rounded border border-hairline bg-card p-2">
                          <div className="mb-1 font-mono text-[10px] text-fg-muted">
                            v{verA} · {t("diff.before")}
                          </div>
                          {pair.before.blob_uri && (
                            <img
                              src={`/${pair.before.blob_uri}`}
                              alt={t("diff.before")}
                              className="mb-1.5 max-h-32 w-full rounded object-contain"
                            />
                          )}
                          <div className="max-h-40 overflow-y-auto">
                            <MarkdownRenderer
                              content={pair.before.text_content}
                              className="text-[12px] text-fg-secondary"
                            />
                          </div>
                        </div>
                      )}
                      {pair.after && (
                        <div className="rounded border border-hairline bg-card p-2">
                          <div className="mb-1 font-mono text-[10px] text-delta-inserted">
                            v{verB} · {t("diff.after")}
                          </div>
                          {pair.after.blob_uri && (
                            <img
                              src={`/${pair.after.blob_uri}`}
                              alt={t("diff.after")}
                              className="mb-1.5 max-h-32 w-full rounded object-contain"
                            />
                          )}
                          <div className="max-h-40 overflow-y-auto">
                            <MarkdownRenderer
                              content={pair.after.text_content}
                              className="text-[12px] text-fg-secondary"
                            />
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                ))
              )}
            </div>
          </Card>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
          <Card className="lg:col-span-4 p-3 space-y-2">
            <div className="flex items-center justify-between px-2 pb-1 text-xs font-semibold text-fg">
              <span>{t("tree.docToc", { ver: verB })}</span>
              <button
                type="button"
                onClick={() => setSelectedSection("")}
                className="text-[11px] font-normal text-fg-muted hover:text-fg cursor-pointer"
              >
                {t("tree.showAll")}
              </button>
            </div>
            <div className="space-y-0.5">
              {treeLoading ? (
                <div className="py-8 text-center text-xs text-fg-muted">{t("tree.loading")}</div>
              ) : treeError ? (
                <div className="py-8 text-center text-xs text-delta-danger">
                  {t("tree.loadError", {
                    msg: treeError instanceof Error ? treeError.message : String(treeError),
                  })}
                </div>
              ) : (
                treeData?.toc_tree.map((n) => (
                  <TocTreeItem
                    key={n.node_id || n.section_path}
                    node={n}
                    selectedPath={selectedSection}
                    onSelect={setSelectedSection}
                  />
                ))
              )}
            </div>
          </Card>

          <Card className="lg:col-span-8 p-4 space-y-3">
            <div className="flex items-center justify-between border-b border-hairline pb-2">
              <span className="text-xs font-semibold text-fg">
                {selectedSection || t("tree.allSections")} ·{" "}
                {t("tree.chunksCount", { count: treeData?.chunks.length ?? 0 })}
              </span>
            </div>
            <div className="space-y-2.5 max-h-[600px] overflow-y-auto">
              {treeData?.chunks.map((ch) => (
                <div
                  key={ch.chunk_id}
                  className="rounded-md border border-hairline bg-canvas p-3 space-y-2 text-xs"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-medium text-fg-secondary">{ch.section_path}</span>
                    <Badge className="font-mono text-[10px]">
                      {ch.modality === "visual_region" ? t("diff.modVisual") : t("diff.modText")} ·
                      p.{ch.page_num ?? 1}
                    </Badge>
                  </div>
                  {ch.blob_uri && (
                    <img
                      src={`/${ch.blob_uri}`}
                      alt={ch.section_path}
                      className="max-h-48 w-full rounded border border-hairline object-contain"
                    />
                  )}
                  <MarkdownRenderer
                    content={ch.text_content}
                    className="text-[12.5px] text-fg"
                  />
                </div>
              ))}
            </div>
          </Card>
        </div>
      )}
    </div>
  );
}
