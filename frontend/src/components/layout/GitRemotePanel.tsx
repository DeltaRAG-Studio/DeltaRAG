import { useQuery } from "@tanstack/react-query";
import { Check, Copy, Loader2 } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "@/api/client";
import { Button } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { useWorkspaceStore } from "@/stores/workspaceStore";

export function GitRemotePanel({
  collection,
  active,
}: {
  collection: string;
  active: boolean;
}) {
  const { t } = useI18n();
  const closeUploadModal = useWorkspaceStore((state) => state.closeUploadModal);
  const [copied, setCopied] = useState<"remote" | "commands" | null>(null);
  const remote = useQuery({
    queryKey: ["git-remote", collection],
    queryFn: () => api.gitRemote(collection),
    enabled: active && Boolean(collection),
  });

  const origin = remote.data?.remote_url
    || (typeof window !== "undefined"
      ? `${window.location.origin}/git/${encodeURIComponent(collection)}.git`
      : "");
  const commands = [
    `git clone ${origin}`,
    "git pull",
    "git add .",
    "git commit -m \"Update notes\"",
    "git push origin HEAD:main",
  ].join("\n");

  async function copy(value: string, which: "remote" | "commands") {
    try {
      await navigator.clipboard.writeText(value);
    } catch {
      const area = document.createElement("textarea");
      area.value = value;
      document.body.appendChild(area);
      area.select();
      document.execCommand("copy");
      area.remove();
    }
    setCopied(which);
    window.setTimeout(() => setCopied((current) => (current === which ? null : current)), 1600);
  }

  if (remote.isLoading) {
    return <div className="flex justify-center py-8"><Loader2 className="h-4 w-4 animate-spin text-fg-muted" /></div>;
  }
  if (remote.isError) {
    const message = remote.error instanceof Error ? remote.error.message : t("upload.gitDisabled");
    return <p className="text-xs text-delta-danger">{message}</p>;
  }
  if (remote.data && !remote.data.enabled) {
    return <p className="text-xs leading-relaxed text-fg-muted">{t("upload.gitDemo")}</p>;
  }

  const last = remote.data?.last_sync;
  const errors = Array.isArray(last?.errors) ? last.errors.length : 0;

  return (
    <div className="space-y-3">
      <p className="text-[12px] leading-relaxed text-fg-secondary">{t("upload.gitHint")}</p>
      <div className="space-y-1">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-medium text-fg-secondary">{t("upload.gitRemote")}</span>
          <Button type="button" size="sm" variant="ghost" onClick={() => void copy(origin, "remote")}>
            {copied === "remote" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
            {copied === "remote" ? t("upload.gitCopied") : t("upload.gitCopy")}
          </Button>
        </div>
        <code className="block overflow-x-auto rounded-md border border-hairline bg-sidebar/60 px-2.5 py-2 font-mono text-[11px] text-fg">
          {origin}
        </code>
      </div>
      <p className="text-[11.5px] leading-relaxed text-fg-muted">
        {t("upload.gitAuth")}{" "}
        <Link to="/settings/api" onClick={closeUploadModal} className="text-fg underline-offset-2 hover:underline">
          {t("upload.gitKey")}
        </Link>
      </p>
      <div className="space-y-1">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-medium text-fg-secondary">{t("upload.gitExample")}</span>
          <Button type="button" size="sm" variant="ghost" onClick={() => void copy(commands, "commands")}>
            {copied === "commands" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
            {copied === "commands" ? t("upload.gitCopied") : t("upload.gitCopy")}
          </Button>
        </div>
        <pre className="overflow-x-auto rounded-md border border-hairline bg-sidebar/60 px-2.5 py-2 font-mono text-[11px] leading-relaxed text-fg">
          {commands}
        </pre>
      </div>
      <p className="text-[11px] text-fg-muted">
        {last
          ? t("upload.gitLast", {
            updated: Number(last.updated ?? 0),
            removed: Number(last.removed ?? 0),
            skipped: Number(last.skipped ?? 0),
          })
          : t("upload.gitLastNone")}
        {errors > 0 ? ` · ${t("upload.gitErrors", { count: errors })}` : ""}
      </p>
    </div>
  );
}
