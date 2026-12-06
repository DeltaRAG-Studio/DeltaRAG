import { FileJson, History, Upload } from "lucide-react";
import { useRef } from "react";
import { toast } from "sonner";
import type { BenchmarkCustomDataset, BenchmarkRun } from "@/api/types";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Badge, Button } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";

export function BenchmarkRunPicker({
  runs,
  selected,
  onSelect,
}: {
  runs: BenchmarkRun[];
  selected?: string;
  onSelect: (runId: string) => void;
}) {
  const { t } = useI18n();
  if (runs.length === 0) return null;

  const options = runs.map((run) => ({
    value: run.run_id,
    label: `${run.collection ?? run.dataset} · ${run.mode}`,
    description: `${new Date(run.created_at).toLocaleString()} · ${run.status}`,
  }));

  return (
    <div className="flex flex-wrap items-center gap-2.5 rounded-xl border border-hairline bg-card px-3.5 py-2.5">
      <div className="inline-flex items-center gap-1.5 text-xs font-medium text-fg-secondary">
        <History className="h-3.5 w-3.5 text-fg-muted" />
        <span>{t("benchmark.recent")}</span>
      </div>
      <div className="min-w-[240px] flex-1 sm:max-w-sm">
        <OptionSelect
          ariaLabel={t("benchmark.recent")}
          size="sm"
          value={selected || ""}
          onValueChange={onSelect}
          options={options}
        />
      </div>
    </div>
  );
}

export function BenchmarkFilePicker({
  fileName,
  onLoad,
}: {
  fileName: string;
  onLoad: (dataset: BenchmarkCustomDataset | Omit<BenchmarkCustomDataset, "documents"> | null, name: string) => void;
}) {
  const { t } = useI18n();
  const inputRef = useRef<HTMLInputElement | null>(null);

  return (
    <div className="mt-3.5 flex flex-wrap items-center gap-2.5 rounded-xl border border-dashed border-hairline-strong/80 bg-sidebar/35 px-3.5 py-2.5">
      <input
        ref={inputRef}
        type="file"
        className="sr-only"
        accept="application/json,.json"
        onChange={async (event) => {
          const file = event.target.files?.[0];
          if (!file) return;
          event.target.value = "";
          try {
            if (file.size > 4_000_000) throw new Error();
            const data = JSON.parse(await file.text()) as Partial<BenchmarkCustomDataset>;
            if (!Array.isArray(data?.queries) || (data.documents !== undefined && !Array.isArray(data.documents))) throw new Error();
            if (data.documents !== undefined) {
              onLoad({ documents: data.documents, queries: data.queries }, file.name);
              return;
            }
            onLoad({ queries: data.queries }, file.name);
          } catch {
            onLoad(null, "");
            toast.error(t("benchmark.customInvalid"));
          }
        }}
      />
      <Button
        type="button"
        variant="secondary"
        size="sm"
        onClick={() => inputRef.current?.click()}
        className="h-7 rounded-lg"
      >
        <Upload className="h-3.5 w-3.5" />
        {t("benchmark.customUpload")}
      </Button>
      {fileName ? (
        <div className="flex min-w-0 flex-wrap items-center gap-2 text-xs">
          <Badge className="border-delta-shifted/30 bg-delta-shifted/10 font-mono text-[10.5px] text-delta-shifted">
            <FileJson className="h-3 w-3" />
            <span className="max-w-[220px] truncate">{fileName}</span>
          </Badge>
          <span className="text-[11px] text-fg-muted">{t("benchmark.noComparison")}</span>
        </div>
      ) : (
        <span className="text-[11px] text-fg-muted">JSON · max 4 MB</span>
      )}
    </div>
  );
}
