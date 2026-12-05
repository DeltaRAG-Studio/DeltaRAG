import { useMutation } from "@tanstack/react-query";
import {
  ArrowUpRight,
  CheckCircle2,
  Compass,
  Download,
  Loader2,
  RefreshCw,
  Star,
} from "lucide-react";
import { api } from "@/api/client";
import { BrandLogo } from "@/components/ui/BrandLogo";
import { Badge, Button } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { usePwaStore } from "@/stores/pwaStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { APP_VERSION, GITHUB_REPO_URL } from "./aboutContent";

const technologies = ["FastAPI", "React 19", "PostgreSQL / SQLite", "Docling", "MCP", "PWA"];

export function AboutOverview() {
  const { t } = useI18n();
  const openTour = useWorkspaceStore((state) => state.openTour);
  const isStandalone = usePwaStore((state) => state.isStandalone);
  const deferredPrompt = usePwaStore((state) => state.deferredPrompt);
  const isIosSafari = usePwaStore((state) => state.isIosSafari);
  const promptInstall = usePwaStore((state) => state.promptInstall);
  const canInstallPwa = !isStandalone && (Boolean(deferredPrompt) || isIosSafari);
  const update = useMutation({ mutationFn: () => api.checkUpdate() });
  const result = update.data;

  return (
    <section className="overflow-hidden rounded-2xl border border-hairline bg-card">
      <div className="space-y-4 p-4 sm:p-6">
        <div className="flex items-center gap-3">
          <div className="flex size-12 shrink-0 items-center justify-center rounded-xl border border-hairline bg-sidebar">
            <BrandLogo className="size-8" />
          </div>
          <div className="min-w-0">
            <h2 className="text-xl font-semibold tracking-tight text-fg">DeltaRAG Studio</h2>
            <div className="mt-1 flex flex-wrap items-center gap-1.5">
              <Badge className="font-mono">v{APP_VERSION}</Badge>
              <Badge className="font-mono">Apache-2.0</Badge>
            </div>
          </div>
        </div>
        <p className="max-w-prose text-sm leading-relaxed text-fg-secondary">
          {t("about.description")}
        </p>
        <div className="flex flex-wrap items-center gap-1.5">
          {technologies.map((technology) => (
            <Badge key={technology} className="font-mono text-[10px]">
              {technology}
            </Badge>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <a
            href={GITHUB_REPO_URL}
            target="_blank"
            rel="noreferrer"
            className="inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-hairline px-3 text-xs font-medium text-fg-secondary transition-colors hover:border-hairline-strong hover:text-fg"
          >
            <Star className="size-3.5 text-amber-500" />
            {t("about.starOnGithub")}
            <ArrowUpRight className="size-3 shrink-0" />
          </a>
          <Button type="button" variant="secondary" size="sm" onClick={openTour}>
            <Compass className="size-3.5" />
            {t("tour.replay")}
          </Button>
          {isStandalone ? (
            <Badge className="h-7 gap-1.5 border-delta-reused/30 bg-delta-reused/10 px-2.5 text-delta-reused">
              <CheckCircle2 className="size-3.5" />
              {t("pwa.installed")}
            </Badge>
          ) : canInstallPwa ? (
            <Button type="button" variant="secondary" size="sm" onClick={() => void promptInstall()}>
              <Download className="size-3.5 text-delta-shifted" />
              {t("pwa.installApp")}
            </Button>
          ) : null}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-hairline bg-sidebar/40 px-4 py-3 sm:px-6">
        <Button
          type="button"
          variant="secondary"
          size="sm"
          disabled={update.isPending}
          onClick={() => update.mutate()}
        >
          {update.isPending ? (
            <Loader2 className="size-3.5 animate-spin" />
          ) : (
            <RefreshCw className="size-3.5" />
          )}
          {update.isPending ? t("about.checkingUpdate") : t("about.checkUpdate")}
        </Button>
        <div aria-live="polite" className="min-w-0 break-words text-xs text-fg-muted">
          {update.isError || result?.status === "error" ? (
            <span className="text-delta-danger">{t("about.updateCheckFailed")}</span>
          ) : result?.status === "ok" && result.has_update ? (
            <a
              href={result.release_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 font-medium text-delta-shifted hover:underline"
            >
              {t("about.updateAvailable", { version: `v${result.latest_version}` })}
              <ArrowUpRight className="size-3 shrink-0" />
            </a>
          ) : result?.status === "ok" ? (
            <span className="text-delta-reused">
              {t("about.upToDate", { version: `v${result.current_version}` })}
            </span>
          ) : result?.status === "no_releases" ? (
            t("about.noReleasesYet", { version: `v${result.current_version}` })
          ) : (
            t("about.updateRepoBound")
          )}
        </div>
      </div>
    </section>
  );
}
