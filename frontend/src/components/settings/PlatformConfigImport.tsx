import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, Upload } from "lucide-react";
import { useRef, useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { PlatformConfigImportPlan } from "@/api/types";
import { Button, Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { useAuthStore } from "@/stores/authStore";

export function PlatformConfigImport() {
  const { t } = useI18n();
  const client = useQueryClient();
  const refreshAuth = useAuthStore((state) => state.refresh);
  const inputRef = useRef<HTMLInputElement>(null);
  const [preview, setPreview] = useState<{ snapshot: Record<string, unknown>; plan: PlatformConfigImportPlan } | null>(null);
  const read = useMutation({
    mutationFn: async (file: File) => {
      if (file.size >= 1024 * 1024) throw new Error(t("about.configImportInvalid"));
      let snapshot: unknown;
      try {
        snapshot = JSON.parse((await file.text()).replace(/^\uFEFF/, ""));
      } catch {
        throw new Error(t("about.configImportInvalid"));
      }
      if (!snapshot || typeof snapshot !== "object" || Array.isArray(snapshot)) {
        throw new Error(t("about.configImportInvalid"));
      }
      const payload = snapshot as Record<string, unknown>;
      return { snapshot: payload, plan: await api.importPlatformConfig(payload) };
    },
    onSuccess: setPreview,
    onError: (error) => toast.error(error.message),
  });
  const apply = useMutation({
    mutationFn: ({ snapshot, plan }: NonNullable<typeof preview>) =>
      api.importPlatformConfig(snapshot, plan.revision),
    onSuccess: async () => {
      setPreview(null);
      toast.success(t("about.configImportApplied"));
      await Promise.all([client.invalidateQueries(), refreshAuth()]);
    },
    onError: (error) => toast.error(error.message),
  });

  return (
    <>
      <input
        ref={inputRef}
        type="file"
        accept=".json,application/json"
        className="hidden"
        onChange={(event) => {
          const file = event.currentTarget.files?.[0];
          event.currentTarget.value = "";
          if (file) read.mutate(file);
        }}
      />
      <Button variant="secondary" size="sm" disabled={read.isPending || apply.isPending} onClick={() => inputRef.current?.click()}>
        {read.isPending ? <Loader2 className="size-4 animate-spin" /> : <Upload className="size-4" />}
        {t("about.configImportAction")}
      </Button>
      <Dialog open={preview !== null} onOpenChange={(open) => {
        if (!open && !apply.isPending) setPreview(null);
      }}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>{t("about.configImportPreview")}</DialogTitle>
            <DialogDescription>{t("about.configImportDescription")}</DialogDescription>
          </DialogHeader>
          <div className="max-h-[45vh] space-y-3 overflow-auto text-xs">
            {preview?.plan.changes.length ? (
              <ul className="space-y-2">
                {preview.plan.changes.map((change) => (
                  <li key={change.path} className="break-all rounded-md border border-hairline p-2">
                    <div className="font-mono text-fg">{change.path}</div>
                    <div className="text-fg-muted line-through">{JSON.stringify(change.before)}</div>
                    <div className="text-fg">{JSON.stringify(change.after)}</div>
                  </li>
                ))}
              </ul>
            ) : <p className="text-fg-muted">{t("about.configImportNoChanges")}</p>}
            {preview?.plan.skipped.length ? (
              <section>
                <h3 className="font-medium">{t("about.configImportManual")}</h3>
                <ul className="mt-1 break-all font-mono text-fg-muted">
                  {preview.plan.skipped.map((path) => <li key={path}>{path}</li>)}
                </ul>
              </section>
            ) : null}
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="secondary" size="sm" disabled={apply.isPending} onClick={() => setPreview(null)}>
              {t("about.configImportClose")}
            </Button>
            <Button
              variant="primary"
              size="sm"
              disabled={apply.isPending || !preview?.plan.changes.length}
              onClick={() => { if (preview) apply.mutate(preview); }}
            >
              {apply.isPending && <Loader2 className="size-4 animate-spin" />}
              {t("about.configImportConfirm")}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
