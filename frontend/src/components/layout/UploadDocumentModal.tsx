import { EffectiveDate, PublicationConfirmation, useFormalPublication } from "@/components/kb/FormalPublication";
import { Switch } from "@/components/ui/Switch";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  CheckCircle2,
  Cloud,
  FileText,
  FileUp,
  GitBranch,
  Loader2,
  Plus,
  RotateCcw,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { DiffReceipt, IngestJobStatusView } from "@/api/types";
import { ConnectorImportTab } from "@/components/connectors/ConnectorImportTab";
import { GitRemotePanel } from "./GitRemotePanel";
import { showConnectorImportTab } from "@/components/connectors/contract";
import { useConnectorText } from "@/components/connectors/copy";
import { waitForIngestCommit } from "./ingestJob";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Input,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Textarea,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn, formatBytes, formatMs, formatPercent } from "@/lib/utils";
import { useWorkspaceStore } from "@/stores/workspaceStore";

const SUPPORTED_EXT_RE = /\.(pdf|md|markdown|txt|docx|pptx|png|jpe?g|webp)$/i;
const ACCEPT_ATTR = ".pdf,.md,.markdown,.txt,.docx,.pptx,.png,.jpg,.jpeg,.webp";

type QueueStatus = "pending" | "uploading" | "queued" | "done" | "error";

interface UploadQueueItem {
  id: string;
  file: File;
  status: QueueStatus;
  receipt?: DiffReceipt;
  error?: string;
}

function fileFingerprint(file: File): string {
  return `${file.name}::${file.size}::${file.lastModified}`;
}

function stripExtension(name: string): string {
  return name.replace(/\.[^.]+$/, "");
}

export function UploadDocumentModal() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { t } = useI18n();
  const connectorText = useConnectorText();
  const {
    activeCollection,
    uploadOpen,
    uploadPresetExternalId,
    uploadPresetTitle,
    closeUploadModal,
  } = useWorkspaceStore();

  const publication = useFormalPublication(activeCollection, uploadOpen);
  const { formalOnly, validFrom, setValidFrom, needsConfirmation, publicationStatus, setConfirmed } = publication;
  const isVersionUpdate = Boolean(uploadPresetExternalId);

  const [tab, setTab] = useState<"file" | "markdown" | "import" | "git">("file");
  const [externalId, setExternalId] = useState("");
  const [title, setTitle] = useState("");
  const [asyncEmbed, setAsyncEmbed] = useState(false);
  const [markdown, setMarkdown] = useState("");

  const [queue, setQueue] = useState<UploadQueueItem[]>([]);
  const [isDragOver, setIsDragOver] = useState(false);
  const [isUploadingBatch, setIsUploadingBatch] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<{ done: number; total: number } | null>(
    null,
  );

  const fileInputRef = useRef<HTMLInputElement>(null);
  const dragDepthRef = useRef(0);

  useEffect(() => {
    if (uploadOpen) {
      setExternalId(uploadPresetExternalId ?? "");
      setTitle(uploadPresetTitle ?? "");
      setValidFrom("");
      setAsyncEmbed(false);
      setQueue([]);
      setMarkdown("");
      setIsDragOver(false);
      setIsUploadingBatch(false);
      setUploadProgress(null);
      dragDepthRef.current = 0;
      setTab(uploadPresetExternalId?.endsWith(".md") ? "markdown" : "file");
    }
  }, [uploadOpen, uploadPresetExternalId, uploadPresetTitle]);

  useEffect(() => {
    setConfirmed(false);
  }, [uploadOpen, activeCollection, tab, uploadPresetExternalId, markdown, externalId, title, setConfirmed]);

  const invalidateAfterUpload = (receipts: { lineage_id: string }[]) => {
    qc.invalidateQueries({ queryKey: ["collections"] });
    qc.invalidateQueries({ queryKey: ["documents", activeCollection] });
    qc.invalidateQueries({ queryKey: ["commits", activeCollection] });
    for (const r of receipts) {
      qc.invalidateQueries({ queryKey: ["versions", activeCollection, r.lineage_id] });
    }
    qc.invalidateQueries({ queryKey: ["system-health"] });
  };

  const monitorIngest = async (job: IngestJobStatusView, filename: string) => {
    try {
      const result = await waitForIngestCommit(job, () => api.getIngestJob(activeCollection, job.job_id));
      if (result.status === "FAILED") {
        toast.error(t("upload.ingestFailed", { file: filename, error: result.error_message }));
      } else if (result.lineage_id) {
        invalidateAfterUpload([{ lineage_id: result.lineage_id }]);
        toast.success(t("upload.ingestCommitted", { file: filename, version: result.version ?? "" }));
      }
    } catch {
      toast.warning(t("upload.ingestStatusUnavailable", { file: filename, id: job.job_id }));
    }
  };

  const addFilesToQueue = (incoming: File[]) => {
    if (incoming.length === 0) return;

    const valid: File[] = [];
    let skipped = 0;
    for (const f of incoming) {
      // Ignore folder entries (0 bytes with no extension) and unsupported types
      if (SUPPORTED_EXT_RE.test(f.name) || f.type.startsWith("image/") || f.type === "application/pdf") {
        valid.push(f);
      } else {
        skipped += 1;
      }
    }

    if (skipped > 0) {
      toast.warning(t("upload.unsupportedSkipped", { count: skipped }));
    }
    if (valid.length === 0) return;
    setConfirmed(false);

    if (isVersionUpdate) {
      const picked = valid[0];
      setQueue([{ id: fileFingerprint(picked), file: picked, status: "pending" }]);
      if (!externalId) setExternalId(picked.name);
      if (!title) setTitle(stripExtension(picked.name));
      return;
    }

    setQueue((prev) => {
      const seen = new Set(prev.map((item) => item.id));
      const additions: UploadQueueItem[] = [];
      for (const f of valid) {
        const id = fileFingerprint(f);
        if (!seen.has(id)) {
          seen.add(id);
          additions.push({ id, file: f, status: "pending" });
        }
      }
      const next = [...prev, ...additions];
      if (next.length === 1) {
        if (!externalId) setExternalId(next[0].file.name);
        if (!title) setTitle(stripExtension(next[0].file.name));
      }
      return next;
    });
  };

  const removeQueueItem = (id: string) => {
    if (isUploadingBatch) return;
    setQueue((prev) => {
      const next = prev.filter((item) => item.id !== id);
      if (next.length === 0 && !isVersionUpdate) {
        setExternalId("");
        setTitle("");
      } else if (next.length === 1 && !isVersionUpdate) {
        setExternalId(next[0].file.name);
        setTitle(stripExtension(next[0].file.name));
      }
      return next;
    });
  };

  const clearQueue = () => {
    if (isUploadingBatch) return;
    setQueue([]);
    if (!isVersionUpdate) {
      setExternalId("");
      setTitle("");
    }
  };

  const runBatchUpload = async (mode: "pending" | "retry-failed") => {
    const targets = queue.filter((item) =>
      mode === "retry-failed" ? item.status === "error" : item.status === "pending",
    );
    if (needsConfirmation || targets.length === 0) return;

    const isSingleTotal = queue.length === 1;
    setIsUploadingBatch(true);
    setUploadProgress({ done: 0, total: targets.length });

    const succeededReceipts: DiffReceipt[] = [];
    let failedCount = 0;
    let queuedCount = 0;

    for (let i = 0; i < targets.length; i += 1) {
      const current = targets[i];
      setQueue((prev) =>
        prev.map((it) =>
          it.id === current.id ? { ...it, status: "uploading", error: undefined } : it,
        ),
      );

      try {
        const docExternalId = isSingleTotal
          ? externalId.trim() || current.file.name
          : current.file.name;
        const docTitle = isSingleTotal
          ? title.trim() || undefined
          : stripExtension(current.file.name);

        const receipt = await api.upsertFile(
          activeCollection,
          current.file,
          docExternalId,
          docTitle,
          validFrom.trim() || null,
          asyncEmbed,
          publicationStatus,
        );
        if ("job_id" in receipt) {
          queuedCount += 1;
          setQueue((prev) => prev.map((item) =>
            item.id === current.id ? { ...item, status: "queued" } : item,
          ));
          void monitorIngest(receipt, current.file.name);
          continue;
        }
        succeededReceipts.push(receipt);
        setQueue((prev) =>
          prev.map((it) => (it.id === current.id ? { ...it, status: "done", receipt } : it)),
        );
      } catch (err) {
        failedCount += 1;
        const message = err instanceof Error ? err.message : String(err);
        setQueue((prev) =>
          prev.map((it) => (it.id === current.id ? { ...it, status: "error", error: message } : it)),
        );
      } finally {
        setUploadProgress({ done: i + 1, total: targets.length });
      }
    }

    setIsUploadingBatch(false);
    setUploadProgress(null);

    if (succeededReceipts.length > 0) {
      invalidateAfterUpload(succeededReceipts);
    }

    if (queuedCount > 0) {
      toast.info(t("upload.ingestQueued", { count: queuedCount }));
      if (failedCount === 0) {
        closeUploadModal();
        navigate("/documents");
        return;
      }
    }

    if (failedCount === 0 && succeededReceipts.length > 0) {
      closeUploadModal();
      if (isSingleTotal && succeededReceipts.length === 1) {
        const receipt = succeededReceipts[0];
        toast.success(
          t("upload.done", {
            version: receipt.version,
            reuse: formatPercent(receipt.summary.reuse_ratio),
            ms: formatMs(receipt.summary.timings.total_ms),
          }),
        );
        navigate(`/diff/${receipt.lineage_id}`);
      } else {
        const avgReuse =
          succeededReceipts.reduce((acc, r) => acc + (r.summary.reuse_ratio || 0), 0) /
          succeededReceipts.length;
        toast.success(
          t("upload.batchDone", {
            count: succeededReceipts.length,
            reuse: formatPercent(avgReuse),
          }),
        );
        navigate("/documents");
      }
    } else if (failedCount > 0) {
      if (succeededReceipts.length === 0 && targets.length === 1) {
        // Single-file failure: show exact toast as well
        toast.error(t("upload.batchPartial", { ok: 0, failed: 1 }));
      } else {
        toast.warning(
          t("upload.batchPartial", { ok: succeededReceipts.length, failed: failedCount }),
        );
      }
    }
  };

  const textMutation = useMutation({
    mutationFn: () => {
      if (!externalId.trim()) throw new Error(t("upload.errNoKey"));
      if (!markdown.trim()) throw new Error(t("upload.errNoContent"));
      return api.upsertText(activeCollection, {
        external_id: externalId.trim(),
        title: title.trim() || externalId.trim(),
        content: markdown,
        source_format: "md",
        valid_from: validFrom.trim() || null,
        publication_status: publicationStatus,
        async_embed: asyncEmbed,
      });
    },
    onSuccess: (receipt) => {
      invalidateAfterUpload([receipt]);
      closeUploadModal();
      toast.success(
        t("upload.done", {
          version: receipt.version,
          reuse: formatPercent(receipt.summary.reuse_ratio),
          ms: formatMs(receipt.summary.timings.total_ms),
        }),
      );
      navigate(`/diff/${receipt.lineage_id}`);
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const isPending = isUploadingBatch || textMutation.isPending;
  const showImport = !formalOnly && showConnectorImportTab(isVersionUpdate);
  const showGit = !formalOnly && !isVersionUpdate;
  const visibleTab = (!showImport && tab === "import") || (!showGit && tab === "git") ? "file" : tab;
  const isBatchMode = tab === "file" && queue.length > 1;
  const pendingCount = useMemo(
    () => queue.filter((it) => it.status === "pending").length,
    [queue],
  );
  const failedCount = useMemo(() => queue.filter((it) => it.status === "error").length, [queue]);
  const doneCount = useMemo(() => queue.filter((it) => it.status === "done").length, [queue]);
  const totalBytes = useMemo(
    () => queue.reduce((sum, item) => sum + item.file.size, 0),
    [queue],
  );

  return (
    <Dialog
      open={uploadOpen}
      onOpenChange={(open) => {
        if (!open && !isPending) closeUploadModal();
      }}
    >
      <DialogContent className={cn("max-w-xl", visibleTab === "git" && "max-w-2xl")}>
        <DialogHeader>
          <DialogTitle>
            {isVersionUpdate ? t("upload.titleVersion") : t("upload.titleNew")}
          </DialogTitle>
          <DialogDescription>
            {t("upload.desc", { collection: activeCollection })}
          </DialogDescription>
        </DialogHeader>

        <Tabs value={visibleTab} onValueChange={(v) => setTab(v as "file" | "markdown" | "import" | "git")}>
          <TabsList className="mb-4">
            <TabsTrigger value="file" disabled={isPending}>
              <FileUp className="h-3.5 w-3.5" />
              {t("upload.tabFile")}
            </TabsTrigger>
            <TabsTrigger value="markdown" disabled={isPending}>
              <FileText className="h-3.5 w-3.5" />
              {t("upload.tabMarkdown")}
            </TabsTrigger>
            {showImport ? (
              <TabsTrigger value="import" disabled={isPending}>
                <Cloud className="h-3.5 w-3.5" />
                {connectorText("importTab")}
              </TabsTrigger>
            ) : null}
            {showGit ? (
              <TabsTrigger value="git" disabled={isPending}>
                <GitBranch className="h-3.5 w-3.5" />
                {t("upload.tabGit")}
              </TabsTrigger>
            ) : null}
          </TabsList>

          {visibleTab === "git" ? null : isBatchMode ? (
            <div className="mb-3 rounded-lg border border-hairline bg-sidebar/55 px-3 py-2 text-[11.5px] leading-relaxed text-fg-secondary">
              {t("upload.batchMetaHint")}
            </div>
          ) : (
            <div className="mb-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1">
                <label className="text-[11px] font-medium text-fg-secondary">
                  {t("upload.docKey")}
                </label>
                <Input
                  placeholder={t("upload.docKeyPlaceholder")}
                  value={externalId}
                  onChange={(e) => setExternalId(e.target.value)}
                  disabled={isPending}
                  className="font-mono text-xs"
                />
              </div>
              <div className="space-y-1">
                <label className="text-[11px] font-medium text-fg-secondary">
                  {t("upload.docTitle")}
                </label>
                <Input
                  placeholder={t("upload.docTitlePlaceholder")}
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  disabled={isPending}
                />
              </div>
            </div>
          )}

          {visibleTab === "git" ? null : (
          <div className="mb-3 grid grid-cols-1 items-end gap-3 sm:grid-cols-2">
            <EffectiveDate publication={publication} disabled={isPending} />
            <label className="flex h-9 sm:h-8 items-center gap-2 rounded-md border border-hairline bg-sidebar/50 px-2.5 text-xs text-fg-secondary cursor-pointer">
              <Switch
                checked={asyncEmbed}
                disabled={isPending}
                onChange={(e) => setAsyncEmbed(e.target.checked)}
                className="rounded"
              />
              <span className="truncate">{t("upload.fastWrite")}</span>
            </label>
          </div>
          )}

          {formalOnly && (
            <div className="mb-3">
              <PublicationConfirmation publication={publication} disabled={isPending} />
            </div>
          )}

          <TabsContent value="file" className="space-y-3.5">
            <input
              ref={fileInputRef}
              type="file"
              multiple={!isVersionUpdate}
              className="hidden"
              accept={ACCEPT_ATTR}
              onChange={(e) => {
                const picked = Array.from(e.target.files ?? []);
                if (picked.length > 0) addFilesToQueue(picked);
                e.target.value = "";
              }}
            />

            {/* Multi-File Drag-and-Drop Zone */}
            <div
              onClick={() => !isPending && fileInputRef.current?.click()}
              onDragEnter={(e) => {
                e.preventDefault();
                e.stopPropagation();
                dragDepthRef.current += 1;
                if (!isPending) setIsDragOver(true);
              }}
              onDragOver={(e) => {
                e.preventDefault();
                e.stopPropagation();
              }}
              onDragLeave={(e) => {
                e.preventDefault();
                e.stopPropagation();
                dragDepthRef.current -= 1;
                if (dragDepthRef.current <= 0) {
                  dragDepthRef.current = 0;
                  setIsDragOver(false);
                }
              }}
              onDrop={(e) => {
                e.preventDefault();
                e.stopPropagation();
                dragDepthRef.current = 0;
                setIsDragOver(false);
                if (isPending) return;
                const dropped = Array.from(e.dataTransfer.files ?? []);
                if (dropped.length > 0) addFilesToQueue(dropped);
              }}
              className={cn(
                "flex flex-col items-center justify-center rounded-xl border border-dashed text-center transition-all cursor-pointer",
                queue.length > 0 ? "px-4 py-4" : "px-4 py-7 sm:px-6 sm:py-8",
                isDragOver
                  ? "border-accent bg-accent/8 ring-2 ring-accent/20"
                  : "border-hairline-strong bg-canvas/60 hover:bg-muted/40",
                isPending && "pointer-events-none opacity-60",
              )}
            >
              <Upload
                className={cn(
                  "mb-1.5 transition-transform",
                  queue.length > 0 ? "h-5 w-5" : "h-6 w-6",
                  isDragOver ? "scale-110 text-accent" : "text-fg-muted",
                )}
              />
              <div className="space-y-0.5">
                <div className="text-[13px] font-medium text-fg">
                  {isDragOver
                    ? t("upload.dropActive")
                    : isVersionUpdate
                      ? t("upload.dropTitleSingle")
                      : t("upload.dropTitle")}
                </div>
                <div className="text-xs text-fg-muted">{t("upload.dropHint")}</div>
              </div>
            </div>

            {/* File Queue List */}
            {queue.length > 0 && (
              <div className="space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11.5px]">
                  <span className="font-medium text-fg-secondary tabular-nums">
                    {t("upload.selectedCount", {
                      count: queue.length,
                      size: formatBytes(totalBytes),
                    })}
                  </span>
                  <div className="flex items-center gap-2">
                    {!isVersionUpdate && !isPending && (
                      <button
                        type="button"
                        onClick={() => fileInputRef.current?.click()}
                        className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-medium text-delta-shifted hover:bg-delta-shifted/10 transition-colors cursor-pointer"
                      >
                        <Plus className="h-3 w-3" />
                        {t("upload.addMore")}
                      </button>
                    )}
                    {!isPending && (
                      <button
                        type="button"
                        onClick={clearQueue}
                        className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] text-fg-muted hover:bg-muted hover:text-delta-danger transition-colors cursor-pointer"
                      >
                        <Trash2 className="h-3 w-3" />
                        {t("upload.clearAll")}
                      </button>
                    )}
                  </div>
                </div>

                {/* Live Batch Progress Bar */}
                {uploadProgress && uploadProgress.total > 1 && (
                  <div className="space-y-1">
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
                      <div
                        className="h-full rounded-full bg-accent transition-all duration-300"
                        style={{
                          width: `${Math.round((uploadProgress.done / uploadProgress.total) * 100)}%`,
                        }}
                      />
                    </div>
                  </div>
                )}

                <div className="max-h-52 space-y-1.5 overflow-y-auto pr-0.5">
                  {queue.map((item) => (
                    <div
                      key={item.id}
                      className={cn(
                        "flex items-center justify-between gap-2.5 rounded-lg border px-2.5 py-2 text-xs transition-colors",
                        item.status === "done"
                          ? "border-delta-reused/30 bg-delta-reused/6"
                          : item.status === "error"
                            ? "border-delta-danger/35 bg-delta-danger/6"
                            : item.status === "uploading"
                              ? "border-delta-shifted/40 bg-delta-shifted/6"
                              : "border-hairline bg-card",
                      )}
                    >
                      <div className="flex min-w-0 flex-1 items-center gap-2">
                        {item.status === "uploading" ? (
                          <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-delta-shifted" />
                        ) : item.status === "done" ? (
                          <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-delta-reused" />
                        ) : item.status === "error" ? (
                          <AlertCircle className="h-3.5 w-3.5 shrink-0 text-delta-danger" />
                        ) : (
                          <FileText className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                        )}
                        <div className="min-w-0 flex-1">
                          <div className="truncate font-medium text-fg" title={item.file.name}>
                            {item.file.name}
                          </div>
                          <div className="flex flex-wrap items-center gap-x-2 text-[10.5px] text-fg-muted">
                            <span className="font-mono tabular-nums">
                              {formatBytes(item.file.size)}
                            </span>
                            {item.status === "uploading" && (
                              <span className="text-delta-shifted">{t("upload.statusUploading")}</span>
                            )}
                            {item.status === "queued" && <span>{t("upload.ingestAwaiting")}</span>}
                            {item.status === "done" && item.receipt && (
                              <span className="font-mono text-delta-reused tabular-nums">
                                v{item.receipt.version} ·{" "}
                                {formatPercent(item.receipt.summary.reuse_ratio)} ·{" "}
                                {formatMs(item.receipt.summary.timings.total_ms)}
                              </span>
                            )}
                            {item.status === "error" && item.error && (
                              <span className="text-delta-danger break-all">{item.error}</span>
                            )}
                          </div>
                        </div>
                      </div>

                      {!isPending && item.status !== "done" && (
                        <button
                          type="button"
                          aria-label={`Remove ${item.file.name}`}
                          onClick={() => removeQueueItem(item.id)}
                          className="shrink-0 rounded-md p-1.5 text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
              <Button variant="ghost" onClick={closeUploadModal} disabled={isPending}>
                {doneCount > 0 && pendingCount === 0 && failedCount === 0
                  ? t("upload.closeDone")
                  : t("shell.cancel")}
              </Button>
              {failedCount > 0 && !isPending && (
                <Button
                  variant="secondary"
                  disabled={needsConfirmation}
                  onClick={() => void runBatchUpload("retry-failed")}
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  {t("upload.retryFailed", { count: failedCount })}
                </Button>
              )}
              {(pendingCount > 0 || queue.length === 0 || isUploadingBatch) && (
                <Button
                  variant="primary"
                  disabled={needsConfirmation || pendingCount === 0 || isPending}
                  onClick={() => void runBatchUpload("pending")}
                >
                  {isUploadingBatch && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  {isUploadingBatch && uploadProgress
                    ? uploadProgress.total > 1
                      ? t("upload.batchProgress", {
                          done: Math.min(uploadProgress.done + 1, uploadProgress.total),
                          total: uploadProgress.total,
                        })
                      : t("upload.submitting")
                    : pendingCount > 1
                      ? t("upload.submitBatch", { count: pendingCount })
                      : t("upload.submitFile")}
                </Button>
              )}
            </div>
          </TabsContent>

          <TabsContent value="markdown" className="space-y-4">
            <Textarea
              rows={10}
              placeholder={t("upload.mdPlaceholder")}
              value={markdown}
              onChange={(e) => setMarkdown(e.target.value)}
              disabled={isPending}
              className="font-mono text-xs leading-relaxed"
            />
            <div className="flex items-center justify-end gap-2">
              <Button variant="ghost" onClick={closeUploadModal} disabled={isPending}>
                {t("shell.cancel")}
              </Button>
              <Button
                variant="primary"
                disabled={needsConfirmation || !markdown.trim() || !externalId.trim() || isPending}
                onClick={() => textMutation.mutate()}
              >
                {textMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {textMutation.isPending ? t("upload.submitting") : t("upload.submitText")}
              </Button>
            </div>
          </TabsContent>
          {showImport ? (
            <TabsContent value="import" className="space-y-4">
              <ConnectorImportTab collectionId={activeCollection} active={visibleTab === "import"} disabled={isPending} />
            </TabsContent>
          ) : null}
          {showGit ? (
            <TabsContent value="git">
              <GitRemotePanel collection={activeCollection} active={visibleTab === "git"} />
            </TabsContent>
          ) : null}
        </Tabs>
      </DialogContent>
    </Dialog>
  );
}
