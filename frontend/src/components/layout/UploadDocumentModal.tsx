import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FileText, FileUp, Loader2, Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { DiffReceipt } from "@/api/types";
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
import { formatMs, formatPercent } from "@/lib/utils";
import { useWorkspaceStore } from "@/stores/workspaceStore";

export function UploadDocumentModal() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { t } = useI18n();
  const {
    activeCollection,
    uploadOpen,
    uploadPresetExternalId,
    uploadPresetTitle,
    closeUploadModal,
  } = useWorkspaceStore();

  const [tab, setTab] = useState<"file" | "markdown">("file");
  const [externalId, setExternalId] = useState("");
  const [title, setTitle] = useState("");
  const [validFrom, setValidFrom] = useState("");
  const [asyncEmbed, setAsyncEmbed] = useState(false);
  const [markdown, setMarkdown] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (uploadOpen) {
      setExternalId(uploadPresetExternalId ?? "");
      setTitle(uploadPresetTitle ?? "");
      setValidFrom("");
      setAsyncEmbed(false);
      setFile(null);
      setMarkdown("");
      setTab(uploadPresetExternalId?.endsWith(".md") ? "markdown" : "file");
    }
  }, [uploadOpen, uploadPresetExternalId, uploadPresetTitle]);

  const onSuccess = (receipt: DiffReceipt) => {
    qc.invalidateQueries({ queryKey: ["collections"] });
    qc.invalidateQueries({ queryKey: ["documents", activeCollection] });
    qc.invalidateQueries({ queryKey: ["commits", activeCollection] });
    qc.invalidateQueries({ queryKey: ["versions", activeCollection, receipt.lineage_id] });
    qc.invalidateQueries({ queryKey: ["system-health"] });
    closeUploadModal();
    toast.success(
      t("upload.done", {
        version: receipt.version,
        reuse: formatPercent(receipt.summary.reuse_ratio),
        ms: formatMs(receipt.summary.timings.total_ms),
      }),
    );
    navigate(`/diff/${receipt.lineage_id}`);
  };

  const fileMutation = useMutation({
    mutationFn: () => {
      if (!file) throw new Error(t("upload.errNoFile"));
      return api.upsertFile(
        activeCollection,
        file,
        externalId.trim() || file.name,
        title.trim() || undefined,
        validFrom.trim() || null,
        asyncEmbed,
      );
    },
    onSuccess,
    onError: (err: Error) => toast.error(err.message),
  });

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
        async_embed: asyncEmbed,
      });
    },
    onSuccess,
    onError: (err: Error) => toast.error(err.message),
  });

  const isPending = fileMutation.isPending || textMutation.isPending;

  return (
    <Dialog open={uploadOpen} onOpenChange={(o) => !o && closeUploadModal()}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>
            {uploadPresetExternalId ? t("upload.titleVersion") : t("upload.titleNew")}
          </DialogTitle>
          <DialogDescription>
            {t("upload.desc", { collection: activeCollection })}
          </DialogDescription>
        </DialogHeader>

        <Tabs value={tab} onValueChange={(v) => setTab(v as "file" | "markdown")}>
          <TabsList className="mb-4">
            <TabsTrigger value="file">
              <FileUp className="h-3.5 w-3.5" />
              {t("upload.tabFile")}
            </TabsTrigger>
            <TabsTrigger value="markdown">
              <FileText className="h-3.5 w-3.5" />
              {t("upload.tabMarkdown")}
            </TabsTrigger>
          </TabsList>

          <div className="mb-3 grid grid-cols-2 gap-3">
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-fg-secondary">
                {t("upload.docKey")}
              </label>
              <Input
                placeholder={t("upload.docKeyPlaceholder")}
                value={externalId}
                onChange={(e) => setExternalId(e.target.value)}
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
              />
            </div>
          </div>

          <div className="mb-3 grid grid-cols-2 items-end gap-3">
            <div className="space-y-1">
              <label className="text-[11px] font-medium text-fg-secondary">
                {t("upload.effectiveAt")}
              </label>
              <Input
                placeholder={t("upload.effectiveAtPlaceholder")}
                value={validFrom}
                onChange={(e) => setValidFrom(e.target.value)}
                className="font-mono text-[11px]"
              />
            </div>
            <label className="flex h-8 items-center gap-2 rounded-md border border-hairline bg-sidebar/50 px-2.5 text-xs text-fg-secondary cursor-pointer">
              <input
                type="checkbox"
                checked={asyncEmbed}
                onChange={(e) => setAsyncEmbed(e.target.checked)}
                className="rounded"
              />
              <span className="truncate">{t("upload.fastWrite")}</span>
            </label>
          </div>

          <TabsContent value="file" className="space-y-4">
            <div
              onClick={() => fileInputRef.current?.click()}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                const dropped = e.dataTransfer.files?.[0];
                if (dropped) {
                  setFile(dropped);
                  if (!externalId) setExternalId(dropped.name);
                  if (!title) setTitle(dropped.name.replace(/\.[^.]+$/, ""));
                }
              }}
              className="flex flex-col items-center justify-center rounded-lg border border-dashed border-hairline-strong bg-canvas/60 px-6 py-8 text-center hover:bg-muted/40 transition-colors cursor-pointer"
            >
              <Upload className="mb-2 h-6 w-6 text-fg-muted" />
              {file ? (
                <div className="space-y-0.5">
                  <div className="text-[13px] font-medium text-fg">{file.name}</div>
                  <div className="font-mono text-[11px] text-fg-muted">
                    {(file.size / 1024).toFixed(1)} KB · {t("upload.fileReplace")}
                  </div>
                </div>
              ) : (
                <div className="space-y-0.5">
                  <div className="text-[13px] font-medium text-fg">
                    {t("upload.dropTitle")}
                  </div>
                  <div className="text-xs text-fg-muted">{t("upload.dropHint")}</div>
                </div>
              )}
              <input
                ref={fileInputRef}
                type="file"
                className="hidden"
                accept=".pdf,.md,.markdown,.txt,.docx,.pptx,.png,.jpg,.jpeg,.webp"
                onChange={(e) => {
                  const chosen = e.target.files?.[0];
                  if (chosen) {
                    setFile(chosen);
                    if (!externalId) setExternalId(chosen.name);
                    if (!title) setTitle(chosen.name.replace(/\.[^.]+$/, ""));
                  }
                }}
              />
            </div>

            <div className="flex items-center justify-end gap-2">
              <Button variant="ghost" onClick={closeUploadModal} disabled={isPending}>
                {t("shell.cancel")}
              </Button>
              <Button
                variant="primary"
                disabled={!file || isPending}
                onClick={() => fileMutation.mutate()}
              >
                {isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {isPending ? t("upload.submitting") : t("upload.submitFile")}
              </Button>
            </div>
          </TabsContent>

          <TabsContent value="markdown" className="space-y-4">
            <Textarea
              rows={10}
              placeholder={t("upload.mdPlaceholder")}
              value={markdown}
              onChange={(e) => setMarkdown(e.target.value)}
              className="font-mono text-xs leading-relaxed"
            />
            <div className="flex items-center justify-end gap-2">
              <Button variant="ghost" onClick={closeUploadModal} disabled={isPending}>
                {t("shell.cancel")}
              </Button>
              <Button
                variant="primary"
                disabled={!markdown.trim() || !externalId.trim() || isPending}
                onClick={() => textMutation.mutate()}
              >
                {isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {isPending ? t("upload.submitting") : t("upload.submitText")}
              </Button>
            </div>
          </TabsContent>
        </Tabs>
      </DialogContent>
    </Dialog>
  );
}
