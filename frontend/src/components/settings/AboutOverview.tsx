import { RepositoryStarLink } from "@/components/ui/RepositoryStarLink";
import {
  ArrowUpRight,
  CheckCircle2,
  Compass,
  Download,
  Globe,
  Loader2,
  RefreshCw,
} from "lucide-react";
import { useState } from "react";
import { Switch } from "@/components/ui/Switch";
import { BrandLogo } from "@/components/ui/BrandLogo";
import { Badge, Button } from "@/components/ui/primitives";
import { toBcp47Locale, useI18n, type Locale } from "@/i18n";
import { usePwaStore } from "@/stores/pwaStore";
import { useUpdateStore } from "@/stores/updateStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { APP_VERSION } from "./aboutContent";

const technologies = ["FastAPI", "React 19", "PostgreSQL / SQLite", "Docling", "MCP", "PWA"];

function formatCheckedAt(value: number, locale: Locale): string {
  return new Date(value).toLocaleString(toBcp47Locale(locale), {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function AboutOverview() {
  const { locale, t } = useI18n();
  const openTour = useWorkspaceStore((state) => state.openTour);
  const isStandalone = usePwaStore((state) => state.isStandalone);
  const deferredPrompt = usePwaStore((state) => state.deferredPrompt);
  const isIosSafari = usePwaStore((state) => state.isIosSafari);
  const promptInstall = usePwaStore((state) => state.promptInstall);
  const canInstallPwa = !isStandalone && (Boolean(deferredPrompt) || isIosSafari);

  const result = useUpdateStore((state) => state.result);
  const checking = useUpdateStore((state) => state.checking);
  const lastCheckedAt = useUpdateStore((state) => state.lastCheckedAt);
  const autoCheck = useUpdateStore((state) => state.autoCheck);
  const setAutoCheck = useUpdateStore((state) => state.setAutoCheck);
  const checkNow = useUpdateStore((state) => state.checkNow);
  const [checkFailed, setCheckFailed] = useState(false);

  const runCheck = async () => {
    setCheckFailed(false);
    const next = await checkNow({ force: true });
    setCheckFailed(!next);
  };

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
            href="https://deltarag.org"
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex min-h-8 items-center gap-1.5 rounded-lg border border-hairline bg-card/80 px-3 text-xs font-medium text-fg-secondary transition-colors hover:border-hairline-strong hover:text-fg"
          >
            <Globe className="size-3.5" aria-hidden="true" />
            deltarag.org
            <ArrowUpRight className="size-3 opacity-70" aria-hidden="true" />
          </a>
          <RepositoryStarLink detailed />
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
      <div className="space-y-2.5 border-t border-hairline bg-sidebar/40 px-4 py-3 sm:px-6">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={checking}
            onClick={() => void runCheck()}
          >
            {checking ? <Loader2 className="size-3.5 animate-spin" /> : <RefreshCw className="size-3.5" />}
            {checking ? t("about.checkingUpdate") : t("about.checkUpdate")}
          </Button>
          <div aria-live="polite" className="min-w-0 break-words text-xs text-fg-muted">
            {checkFailed || result?.status === "error" ? (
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
            {result?.stale && <span className="ml-2">{t("about.cachedUpdateResult")}</span>}
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 border-t border-hairline/70 pt-2.5">
          <label className="inline-flex items-start gap-2 text-xs text-fg-secondary">
            <Switch
              checked={autoCheck}
              onChange={(event) => setAutoCheck(event.target.checked)}
              className="mt-0.5"
            />
            <span>
              {t("about.autoCheck")}
              <span className="mt-0.5 block text-[11px] leading-relaxed text-fg-muted">
                {t("about.autoCheckHint")}
              </span>
            </span>
          </label>
          <span className="text-[11px] text-fg-muted">
            {lastCheckedAt
              ? t("about.lastChecked", { time: formatCheckedAt(lastCheckedAt, locale) })
              : t("about.neverChecked")}
          </span>
        </div>
      </div>
    </section>
  );
}
