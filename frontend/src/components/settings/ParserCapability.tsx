import type { SystemHealth } from "@/api/types";
import { useI18n } from "@/i18n";

export function ParserCapability({ health }: { health: SystemHealth }) {
  const { t } = useI18n();
  const parser =
    health.parser_backend === "docling-serve"
      ? "Docling Serve"
      : health.docling_available
        ? "Docling"
        : "PyMuPDF";

  return (
    <p className="mt-2 text-xs text-fg-muted">
      {t("settings.pdfParserActive", { parser })}
      {health.parser_backend === "mineru" && ` · ${t("settings.mineruFallback")}`}
    </p>
  );
}
