import { toast } from "sonner";
import { Badge } from "@/components/ui/primitives";
import { Switch } from "@/components/ui/Switch";
import { useI18n } from "@/i18n";
import { useWorkspaceStore } from "@/stores/workspaceStore";

export function LabTab() {
  const { t } = useI18n();
  const experimentalLoginPrism = useWorkspaceStore((s) => s.experimentalLoginPrism);
  const setExperimentalLoginPrism = useWorkspaceStore((s) => s.setExperimentalLoginPrism);

  const handleToggleLoginPrism = (checked: boolean) => {
    setExperimentalLoginPrism(checked);
    toast.success(checked ? t("lab.enabledToast") : t("lab.disabledToast"));
  };

  return (
    <div className="flex flex-col gap-6 divide-y divide-hairline">
      <section className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-sm font-semibold text-fg">{t("lab.title")}</h2>
          <Badge className="font-mono text-[10px]">{t("lab.badgeExperimental")}</Badge>
        </div>
        <p className="max-w-2xl text-xs leading-relaxed text-fg-muted">{t("lab.subtitle")}</p>
        <p className="max-w-2xl text-[11px] leading-relaxed text-fg-muted/85">{t("lab.notice")}</p>
      </section>

      <section className="space-y-4 pt-6">
        <div>
          <h3 className="text-sm font-semibold text-fg">{t("lab.interfaceSectionTitle")}</h3>
          <p className="mt-0.5 text-xs text-fg-muted">{t("lab.interfaceSectionSub")}</p>
        </div>

        <div className="divide-y divide-hairline rounded-xl border border-hairline">
          <div className="flex flex-col gap-3 px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between sm:gap-6">
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-medium text-fg">{t("lab.loginPrismTitle")}</span>
                <Badge className="font-mono text-[10px] text-fg-muted">
                  {t("lab.scopeClient")}
                </Badge>
                <Badge className="font-mono text-[10px]">
                  {experimentalLoginPrism ? t("lab.badgeEnabled") : t("lab.badgeDefaultOff")}
                </Badge>
              </div>
              <p className="text-xs leading-relaxed text-fg-muted">{t("lab.loginPrismDesc")}</p>
              <p className="font-mono text-[11px] text-fg-muted/80">{t("lab.loginPrismHint")}</p>
            </div>
            <div className="flex shrink-0 items-center self-start sm:self-center">
              <Switch
                checked={experimentalLoginPrism}
                onChange={(event) => handleToggleLoginPrism(event.target.checked)}
                aria-label={t("lab.loginPrismTitle")}
              />
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
