import { RefreshCw } from "lucide-react";
import type { ReactNode } from "react";
import { Button, Card } from "@/components/ui/primitives";
import { SettingsSkeleton } from "@/components/ui/Skeleton";
import { useI18n } from "@/i18n";

export function SettingsQueryState({
  loading,
  error,
  onRetry,
  children,
}: {
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  children: ReactNode;
}) {
  const { t } = useI18n();
  if (loading) return <SettingsSkeleton sections={1} />;
  if (error) {
    return (
      <Card className="p-6 text-center space-y-3">
        <div className="text-sm font-medium text-delta-danger">{t("settings.loadErrorTitle")}</div>
        <p className="text-xs text-fg-muted">{error}</p>
        <Button variant="secondary" size="sm" onClick={onRetry}>
          <RefreshCw className="h-3.5 w-3.5" />
          {t("common.retry")}
        </Button>
      </Card>
    );
  }
  return <>{children}</>;
}
