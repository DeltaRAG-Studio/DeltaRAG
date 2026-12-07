import { ArrowUpRight, ChevronDown, Clock, GitBranch, Layers, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { Badge, Collapsible } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { AboutAvailableRelease } from "./AboutAvailableRelease";
import { OpenSourceCredits } from "./OpenSourceCredits";
import { AboutOverview } from "./AboutOverview";
import { GITHUB_REPO_URL, RELEASE_NOTES } from "./aboutContent";

export function AboutTab() {
  const { locale, t } = useI18n();
  const notes = RELEASE_NOTES[locale === "zh" || locale === "zh-TW" ? "zh" : "en"];
  const [expandedVersions, setExpandedVersions] = useState<Record<string, boolean>>(
    () => Object.fromEntries(notes.map((release) => [release.version, release.tag === "Current"])),
  );

  const features = [
    { icon: GitBranch, title: t("about.pillarDiffTitle"), description: t("about.pillarDiffDesc") },
    { icon: Clock, title: t("about.pillarTemporalTitle"), description: t("about.pillarTemporalDesc") },
    { icon: Layers, title: t("about.pillarMultiTitle"), description: t("about.pillarMultiDesc") },
    { icon: ShieldCheck, title: t("about.pillarRbacTitle"), description: t("about.pillarRbacDesc") },
  ];

  return (
    <div className="min-w-0 space-y-6 pb-6">
      <AboutOverview />
      <AboutAvailableRelease />
      <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,13rem),1fr))] gap-3">
        {features.map(({ icon: Icon, title, description }) => (
          <div key={title} className="min-w-0 rounded-xl border border-hairline bg-card p-4">
            <h3 className="flex items-start gap-2 text-sm font-medium text-fg">
              <Icon className="mt-0.5 size-4 shrink-0 text-fg-muted" />
              <span>{title}</span>
            </h3>
            <p className="mt-2 text-xs leading-relaxed text-fg-secondary">{description}</p>
          </div>
        ))}
      </div>
      <section className="space-y-3 border-t border-hairline pt-5">
        <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
          <div className="min-w-0">
            <h3 className="text-sm font-semibold text-fg">{t("about.whatsNewTitle")}</h3>
            <p className="mt-0.5 text-xs text-fg-muted">{t("about.whatsNewSub")}</p>
          </div>
          <a
            href={`${GITHUB_REPO_URL}/blob/main/CHANGELOG.md`}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 text-xs text-fg-muted transition-colors hover:text-fg"
          >
            CHANGELOG.md <ArrowUpRight className="size-3" />
          </a>
        </header>
        <div className="overflow-hidden rounded-xl border border-hairline bg-card">
          {notes.map((release, index) => {
            const isOpen = Boolean(expandedVersions[release.version]);
            const panelId = `release-notes-${index}`;
            return (
              <div key={release.version} className="border-hairline [&+div]:border-t">
                <button
                  type="button"
                  aria-expanded={isOpen}
                  aria-controls={panelId}
                  onClick={() => setExpandedVersions((previous) => ({
                    ...previous,
                    [release.version]: !previous[release.version],
                  }))}
                  className="flex w-full flex-wrap items-center justify-between gap-x-4 gap-y-1.5 px-4 py-3 text-left transition-colors hover:bg-muted/40"
                >
                  <span className="flex items-center gap-2 text-sm font-semibold text-fg">
                    <ChevronDown className={cn("size-4 shrink-0 text-fg-muted transition-transform", !isOpen && "-rotate-90")} />
                    <span className="font-mono">{release.version}</span>
                    {release.tag === "Current" && (
                      <Badge>{locale === "zh" ? "当前版本" : "Current"}</Badge>
                    )}
                  </span>
                  <time dateTime={release.date} className="pl-6 font-mono text-xs text-fg-muted">
                    {release.date}
                  </time>
                </button>
                <div id={panelId} aria-hidden={!isOpen}>
                  <Collapsible open={isOpen}>
                    <ul className="list-disc space-y-2 pb-4 pl-10 pr-4 text-xs leading-relaxed text-fg-secondary [overflow-wrap:anywhere]">
                      {release.items.map((item) => <li key={item}>{item}</li>)}
                    </ul>
                  </Collapsible>
                </div>
              </div>
            );
          })}
        </div>
      </section>
      <OpenSourceCredits />
    </div>
  );
}
