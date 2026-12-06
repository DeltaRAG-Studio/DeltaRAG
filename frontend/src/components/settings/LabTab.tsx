import { FlaskConical, Info, Sparkles } from "lucide-react";
import { toast } from "sonner";
import { Badge, Card } from "@/components/ui/primitives";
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
    <div className="space-y-5">
      {/* Header Card */}
      <Card className="p-5 sm:p-6">
        <div className="flex items-start gap-3">
          <span className="mt-0.5 inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-hairline bg-sidebar text-fg-secondary">
            <FlaskConical className="h-4 w-4" />
          </span>
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-sm font-semibold text-fg">{t("lab.title")}</h2>
              <Badge className="font-mono text-[10px]">{t("lab.badgeExperimental")}</Badge>
            </div>
            <p className="text-xs leading-relaxed text-fg-muted">{t("lab.subtitle")}</p>
          </div>
        </div>

        <div className="mt-4 flex items-start gap-2 rounded-xl border border-hairline bg-sidebar/50 px-3.5 py-2.5 text-[11.5px] text-fg-secondary">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-fg-muted" />
          <span>{t("lab.notice")}</span>
        </div>
      </Card>

      {/* Feature Toggles */}
      <Card className="divide-y divide-hairline overflow-hidden">
        <div className="flex flex-col gap-3 p-5 sm:flex-row sm:items-center sm:justify-between sm:gap-6">
          <div className="min-w-0 space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <Sparkles className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
              <span className="text-sm font-medium text-fg">{t("lab.loginPrismTitle")}</span>
              <Badge className="font-mono text-[10px]">
                {experimentalLoginPrism ? t("lab.badgeEnabled") : t("lab.badgeDefaultOff")}
              </Badge>
            </div>
            <p className="text-xs leading-relaxed text-fg-muted">{t("lab.loginPrismDesc")}</p>
            <p className="font-mono text-[11px] text-fg-muted/85">{t("lab.loginPrismHint")}</p>
          </div>
          <div className="flex shrink-0 items-center self-start sm:self-center">
            <Switch
              checked={experimentalLoginPrism}
              onChange={(event) => handleToggleLoginPrism(event.target.checked)}
              aria-label={t("lab.loginPrismTitle")}
            />
          </div>
        </div>
      </Card>
    </div>
  );
}
