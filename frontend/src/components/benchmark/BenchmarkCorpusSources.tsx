import { Download } from "lucide-react";
import type { BenchmarkDataset } from "@/api/types";
import { useI18n } from "@/i18n";

export function BenchmarkCorpusSources({ datasets }: { datasets: BenchmarkDataset[] }) {
  const { t } = useI18n();
  const missing = datasets.filter((dataset) => !dataset.available && dataset.source_url);
  if (!missing.length) return null;

  return (
    <details className="mt-4 rounded-lg border border-hairline px-3 py-2">
      <summary className="cursor-pointer text-xs font-medium text-fg-secondary">
        {t("datasets.statusDownloadable")}
      </summary>
      <ul className="mt-2 space-y-2">
        {missing.map((dataset) => (
          <li key={dataset.id}>
            <a
              href={dataset.source_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 text-xs text-fg-secondary underline-offset-2 hover:text-fg hover:underline"
            >
              <Download className="size-3" aria-hidden="true" />
              {dataset.label}
            </a>
          </li>
        ))}
      </ul>
    </details>
  );
}
