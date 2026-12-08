import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { createImport } from "@/api/connectorApi";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Switch } from "@/components/ui/Switch";
import { Button } from "@/components/ui/primitives";
import { SettingsSkeleton } from "@/components/ui/Skeleton";
import { useAuthStore } from "@/stores/authStore";
import { ConnectorBrowser } from "./ConnectorBrowser";
import { ConnectorNotice } from "./ConnectorNotice";
import { ConnectorDemoBlocked, canStartImport, importInProgress, isForbiddenStatus, toggleSelection } from "./contract";
import { useConnectorText } from "./copy";
import { useImportJob, useImportable } from "./queries";
import type { ImportSelection } from "./types";

export function ConnectorImportTab({ collectionId, active, disabled }: { collectionId: string; active: boolean; disabled?: boolean }) {
  const text = useConnectorText();
  const tenantId = useAuthStore((state) => state.activeTenant?.tenant_id ?? "");
  const demoMode = useAuthStore((state) => state.demoMode);
  const sources = useImportable(tenantId, active && !demoMode);
  const [connectorId, setConnectorId] = useState("");
  const [selection, setSelection] = useState<ImportSelection[]>([]);
  const [watch, setWatch] = useState(false);
  const [acknowledged, setAcknowledged] = useState(false);
  const [jobId, setJobId] = useState("");
  const selected = sources.data?.find((item) => item.id === connectorId && item.scope_type) ?? null;
  const job = useImportJob(tenantId, collectionId, jobId);
  const qc = useQueryClient();
  const reported = useRef("");

  useEffect(() => {
    setSelection([]);
    setAcknowledged(false);
    setWatch(false);
  }, [connectorId]);

  useEffect(() => {
    if (!job.data) return;
    const marker = `${job.data.job_id}:${job.data.status}`;
    if (reported.current === marker || importInProgress(job.data.status)) return;
    reported.current = marker;
    if (job.data.status === "completed" || job.data.status === "partial") {
      void qc.invalidateQueries({ queryKey: ["documents", collectionId] });
    }
    if (job.data.status === "completed") toast.success(text("importDone"));
    else toast.error(job.data.failures[0]?.error || text("importFailed"));
  }, [job.data, collectionId, qc, text]);

  const start = useMutation({
    mutationFn: () => {
      if (!selected) throw new Error(text("pickConnector"));
      return createImport(collectionId, {
        resource_id: selected.id,
        scope_type: selected.scope_type,
        acknowledge_reader_access: true,
        watch,
        selections: selection.map((item) => ({ remote_id: item.remote_id, kind: item.kind })),
      }, useAuthStore.getState().demoMode);
    },
    onSuccess: (created) => setJobId(created.job_id),
    onError: (error: Error) => toast.error(error instanceof ConnectorDemoBlocked ? text("demoLocked") : error.message),
  });

  const ready = canStartImport({ demoMode, resourceId: selected?.id ?? "", collectionId, count: selection.length, acknowledged });
  const busy = disabled || start.isPending || importInProgress(job.data?.status ?? "");

  if (!tenantId) return <ConnectorNotice message={text("noWorkspace")} />;
  if (demoMode) return <ConnectorNotice message={text("demoLocked")} />;
  if (sources.isPending) return <SettingsSkeleton sections={1} />;
  if (sources.isError && !sources.data) {
    const message = isForbiddenStatus(sources.error) ? text("forbidden") : sources.error.message || text("loadError");
    return <ConnectorNotice tone="danger" message={message} action={text("retry")} onAction={() => void sources.refetch()} />;
  }

  return (
    <div className="space-y-3" data-testid="connector-import-tab">
      <p className="text-[11.5px] leading-relaxed text-fg-secondary">{text("importHint")}</p>
      {(sources.data ?? []).length === 0 ? <ConnectorNotice message={text("importEmpty")} /> : (
        <OptionSelect
          value={connectorId}
          onValueChange={setConnectorId}
          placeholder={text("pickConnector")}
          options={(sources.data ?? []).filter((item) => item.scope_type).map((item) => ({ value: item.id, label: `${item.name} · ${item.provider}` }))}
        />
      )}
      {selected?.scope_type ? (
        <ConnectorBrowser
          key={JSON.stringify([tenantId, selected.id, collectionId])}
          scope={selected.scope_type}
          tenantId={tenantId}
          connectorId={selected.id}
          collection={collectionId}
          selected={selection}
          disabled={busy}
          text={text}
          onToggle={(item) => setSelection((current) => toggleSelection(current, item))}
        />
      ) : null}
      <p className="text-[11.5px] leading-relaxed text-fg-secondary">{text("kbNote", { kb: collectionId || "—" })}</p>
      <p className="text-[11px] text-fg-muted">{text("selected", { count: selection.length })}</p>
      <label className="flex items-center gap-2 text-xs text-fg-secondary">
        <Switch checked={watch} disabled={busy} onChange={(event) => setWatch(event.target.checked)} />
        {text("autoUpdate")}
      </label>
      <label className="flex items-start gap-2 text-xs text-fg-secondary">
        <input type="checkbox" className="mt-0.5" checked={acknowledged} disabled={busy} data-testid="connector-share-ack" onChange={(event) => setAcknowledged(event.target.checked)} />
        <span>{text("shareAck")}</span>
      </label>
      {job.data ? (
        <div className="space-y-1" data-testid="import-progress">
          <p className="text-xs text-fg-secondary">
            {text("progress", { status: job.data.status, discovered: job.data.summary.discovered, failed: job.data.summary.failed })}
          </p>
          {job.data.failures.map((failure) => (
            <p key={failure.remote_id} className="text-[11px] text-delta-danger">{failure.error}</p>
          ))}
        </div>
      ) : null}
      {job.error ? <ConnectorNotice tone="danger" message={job.error.message || text("loadError")} action={text("retry")} onAction={() => void job.refetch()} /> : null}
      <div className="flex justify-end">
        <Button type="button" variant="primary" disabled={!ready || busy} data-testid="connector-start-import" onClick={() => ready && start.mutate()}>
          {text("startImport")}
        </Button>
      </div>
    </div>
  );
}
