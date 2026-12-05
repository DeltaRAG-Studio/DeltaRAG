import { Download, Loader2 } from "lucide-react";
import type { SampleDatasetInfo } from "@/api/types";
import { Badge, Button } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";

export function DatasetCard({
  dataset,
  locale,
  importing,
  disabled,
  onImport,
}: {
  dataset: SampleDatasetInfo;
  locale: "zh" | "en";
  importing: boolean;
  disabled: boolean;
  onImport: () => void;
}) {
  const { t } = useI18n();
  const unavailable = dataset.unavailable_reason;
  return (
    <div className="flex flex-col justify-between gap-3 rounded-lg border border-hairline bg-canvas p-3.5">
      <div className="space-y-1.5">
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <span className="text-[13px] font-medium text-fg">
            {locale === "zh" ? dataset.title_zh : dataset.title_en}
          </span>
        </div>
        <p className="text-[11.5px] leading-relaxed text-fg-muted">
          {locale === "zh" ? dataset.desc_zh : dataset.desc_en}
        </p>
        <a
          href={dataset.source_url}
          target="_blank"
          rel="noreferrer"
          className="text-xs font-medium text-fg-secondary underline underline-offset-2"
        >{t("datasets.source")}</a>
        <div className="flex flex-wrap items-center gap-1 pt-0.5">
          {dataset.tags.map((tag) => (
            <Badge key={tag} className="text-[10px]">
              {tag}
            </Badge>
          ))}
        </div>
      </div>

      {dataset.cases.length > 0 && (
        <details className="min-w-0 rounded-md border border-hairline px-2.5 py-2 text-xs text-fg-secondary">
          <summary className="cursor-pointer font-medium text-fg">{t("datasets.examples")}</summary>
          <ul className="mt-2 max-h-56 space-y-3 overflow-y-auto">
            {dataset.cases.map((example, index) => (
              <li key={index} className="space-y-1 break-words">
                <p className="select-text text-fg">{example.query}</p>
                {example.at_time && <p>{t("datasets.asOf", { date: example.at_time.slice(0, 10) })}</p>}
                {example.expected_sources.length > 0 && (
                  <p>{t("datasets.expectedSources")}{example.expected_sources.join(" · ")}</p>
                )}
                {example.answer && <p>{t("datasets.referenceAnswer")}{example.answer}</p>}
              </li>
            ))}
          </ul>
        </details>
      )}
      {unavailable && (
        <p className="text-xs text-fg-muted">
          {t(unavailable === "vision" ? "datasets.requireVision" : "datasets.prepare")}
        </p>
      )}
      <div className="flex items-center justify-between border-t border-hairline pt-2.5">
        <span className="text-[11px] text-fg-muted">
          {t("datasets.meta", { docs: dataset.docs_count, commits: dataset.commits_count })}
        </span>
        <Button variant="secondary" size="sm" disabled={disabled || Boolean(unavailable)} onClick={onImport}>
          {importing ? (
            <Loader2 className="h-3 w-3 animate-spin" />
          ) : (
            <Download className="h-3 w-3" />
          )}
          {importing ? t("datasets.importing") : t("datasets.import")}
        </Button>
      </div>
    </div>
  );
}
