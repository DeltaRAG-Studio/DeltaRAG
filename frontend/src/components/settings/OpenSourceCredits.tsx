import { ArrowUpRight } from "lucide-react";
import { useI18n } from "@/i18n";

const projects = [
  ["React", "https://react.dev", "about.creditsInterface"],
  ["FastAPI", "https://github.com/fastapi/fastapi", "about.creditsApi"],
  ["Docling", "https://github.com/docling-project/docling", "about.creditsParsing"],
  ["Tiptap", "https://github.com/ueberdosis/tiptap", "about.creditsEditing"],
  ["Model Context Protocol", "https://github.com/modelcontextprotocol/python-sdk", "about.creditsMcp"],
  ["Mermaid", "https://mermaid.js.org", "about.creditsDiagrams"],
  ["PostgreSQL", "https://www.postgresql.org", "about.creditsStorage"],
  ["SQLite", "https://sqlite.org", "about.creditsStorage"],
] as const;

export function OpenSourceCredits() {
  const { t } = useI18n();
  return (
    <section aria-labelledby="open-source-title" className="space-y-3 border-t border-hairline pt-5">
      <h3 id="open-source-title" className="text-sm font-semibold text-fg">{t("about.creditsTitle")}</h3>
      <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {projects.map(([name, url, description]) => (
          <li key={name} className="min-w-0 rounded-lg border border-hairline bg-card p-3">
            <a href={url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-xs font-medium text-fg hover:underline">
              {name}<ArrowUpRight className="size-3 shrink-0" />
            </a>
            <p className="mt-1 text-[11px] text-fg-muted">{t(description)}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}
