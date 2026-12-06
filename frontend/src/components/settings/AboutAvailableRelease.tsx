import { ArrowUpRight } from "lucide-react";
import { ReleaseNoteBody } from "@/components/release/ReleaseNoteBody";
import { Badge } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { useUpdateStore } from "@/stores/updateStore";

export function AboutAvailableRelease() {
  const { t } = useI18n();
  const release = useUpdateStore((state) => state.availableRelease);
  if (!release) return null;

  return (
    <section aria-labelledby="available-release-title" className="min-w-0 space-y-3 rounded-xl border border-hairline bg-card p-4 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="available-release-title" className="flex flex-wrap items-center gap-2 text-sm font-semibold text-fg">
          {t("about.availableReleaseNotes")}
          <Badge className="font-mono">v{release.latest_version}</Badge>
        </h3>
        <a href={release.release_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-xs text-fg-muted hover:text-fg">
          {t("update.viewDetails")} <ArrowUpRight className="size-3" />
        </a>
      </div>
      <ReleaseNoteBody body={release.release_body} />
    </section>
  );
}
