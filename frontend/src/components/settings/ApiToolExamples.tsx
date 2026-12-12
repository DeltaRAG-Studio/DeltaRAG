import { Check, Copy } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Badge, Button, Card } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { copyToClipboard } from "@/lib/utils";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { buildApiUsagePrompt } from "./apiUsagePrompt";

function shellQuote(value: string) {
  return "'" + value.replaceAll("'", "'\"'\"'") + "'";
}

export function ApiToolExamples() {
  const { t, locale } = useI18n();
  const collection = useWorkspaceStore((state) => state.activeCollection) || "default";
  const [copied, setCopied] = useState("");
  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(""), 1600);
    return () => window.clearTimeout(timer);
  }, [copied]);
  const origin = window.location.origin;
  const params = new URLSearchParams({ collection });
  const docParams = new URLSearchParams({ collection, external_id: "handbook.md" });
  const endpoints = [
    { method: "GET", path: "/api/v1/tools", scope: "" },
    { method: "GET", path: "/api/v1/tools/collections", scope: "docs:read" },
    { method: "GET", path: `/api/v1/tools/files?${params}`, scope: "docs:read" },
    { method: "POST", path: "/api/v1/tools/search", scope: "search:read", body: { collection, query: "rollback drill", top_k: 5 } },
    { method: "POST", path: "/api/v1/tools/time-travel", scope: "time_travel:read", body: { collection, query: "pricing", at_time: "2025-06-01T00:00:00Z" } },
    { method: "GET", path: `/api/v1/tools/documents?${params}`, scope: "docs:read" },
    { method: "GET", path: `/api/v1/tools/tree?${docParams}`, scope: "tree:read" },
    { method: "GET", path: `/api/v1/tools/compare-versions?${docParams}`, scope: "docs:read" },
    { method: "POST", path: "/api/v1/tools/ingest-text", scope: "ingest:write", body: { collection, external_id: "note.md", content: "# Note\n\nBody" } },
    { method: "POST", path: "/api/v1/tools/ingest-file", scope: "ingest:write", form: [`collection=${collection}`, "file=@./note.md"] },
    { method: "DELETE", path: `/api/v1/tools/documents?${docParams}`, scope: "docs:delete" },
    { method: "POST", path: "/api/v1/tools/web-fetch", scope: "web:fetch", body: { url: "https://www.example.com" } },
    { method: "GET", path: "/api/v1/benchmark/datasets", scope: "benchmark:run" },
    { method: "POST", path: "/api/v1/tools/benchmark", scope: "benchmark:run", body: { dataset: "deltarag_core", mode: "full" } },
    { method: "GET", path: "/api/v1/benchmark/runs", scope: "benchmark:run" },
    { method: "GET", path: "/api/v1/usage/summary?days=30", scope: "usage:read" },
  ];
  const examples = endpoints.map((endpoint) => {
    const lines = [
      `curl -fsS -X ${endpoint.method} ${shellQuote(origin + endpoint.path)}`,
      '-H "Authorization: Bearer $DELTARAG_API_KEY"',
    ];
    if (endpoint.body) {
      lines.push("-H 'Content-Type: application/json'", `-d ${shellQuote(JSON.stringify(endpoint.body))}`);
    }
    for (const parameter of endpoint.form || []) lines.push(`--form ${shellQuote(parameter)}`);
    return { ...endpoint, curl: lines.join(" \\\n  ") };
  });
  const copy = async (value: string, id: string) => {
    if (await copyToClipboard(value)) setCopied(id);
    else toast.error(t("api.copyFailed"));
  };

  return (
    <Card className="p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold text-fg">{t("api.endpointsTitle")}</h3>
          <p className="mt-1 text-xs leading-relaxed text-fg-muted">{t("api.endpointsHint")}</p>
        </div>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          onClick={() => void copy(buildApiUsagePrompt(locale, origin, examples), "ai-prompt")}
        >
          {copied === "ai-prompt" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
          <span aria-live="polite">{copied === "ai-prompt" ? t("api.copied") : t("api.copyAiPrompt")}</span>
        </Button>
      </div>
      <div className="mt-3 space-y-2">
        {examples.map((endpoint) => {
          const id = `${endpoint.method} ${endpoint.path}`;
          return (
            <div key={id} className="rounded-xl border border-hairline">
              <div className="flex flex-wrap items-center gap-2 px-3 py-2">
                <Badge className="text-[10px]">{endpoint.method}</Badge>
                <code className="min-w-0 break-all text-[11.5px] text-fg">{endpoint.path}</code>
                <Badge className="ml-auto text-[10px] text-fg-muted">{endpoint.scope || t("api.anyKey")}</Badge>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => void copy(endpoint.curl, id)}
                >
                  {copied === id ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                  {copied === id ? t("api.copied") : t("api.copyCurl")}
                </Button>
              </div>
              <pre className="overflow-x-auto border-t border-hairline bg-muted/40 px-3 py-2 font-mono text-[10.5px] leading-relaxed text-fg-secondary">
                {endpoint.curl}
              </pre>
            </div>
          );
        })}
      </div>
      <a className="mt-3 inline-block text-xs text-fg-muted underline" href="/api/v1/interop/manifest" target="_blank" rel="noreferrer">
        {t("api.interopHint")}
      </a>
    </Card>
  );
}
