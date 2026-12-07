import { Building2 } from "lucide-react";
import { BrandLogo } from "@/components/ui/BrandLogo";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

/** Static global-scope marker. It labels every workspace and does not switch the active tenant. */
export function GlobalScopeBadge({ variant }: { variant: "sidebar" | "header" }) {
  const { t } = useI18n();
  const label = t("shell.allDeltaRag");
  if (variant === "sidebar") {
    return (
      <div
        role="status"
        data-testid="global-scope-sidebar"
        className="flex w-full items-center gap-2 rounded-xl border border-hairline bg-sidebar/70 px-2.5 py-2 text-xs"
      >
        <Building2 className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
        <span className="truncate font-medium text-fg">{label}</span>
      </div>
    );
  }
  return (
    <span
      data-testid="global-scope-header"
      className={cn("inline-flex min-w-0 items-center gap-1.5 px-1.5 font-medium text-fg sm:px-2")}
    >
      <BrandLogo className="size-4 shrink-0" />
      <span className="max-w-[32vw] truncate sm:max-w-[180px]">{label}</span>
    </span>
  );
}
