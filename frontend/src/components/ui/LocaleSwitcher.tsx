import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { Check, Globe } from "lucide-react";
import { LOCALE_META, SUPPORTED_LOCALES, useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

interface LocaleSwitcherProps {
  variant?: "ghost" | "bordered";
  className?: string;
}

export function LocaleSwitcher({ variant = "ghost", className }: LocaleSwitcherProps) {
  const { locale, setLocale, t } = useI18n();
  const current = LOCALE_META[locale];

  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <button
          type="button"
          title={t("locale.switchLabel")}
          aria-label={t("locale.switchLabel")}
          className={cn(
            "inline-flex cursor-pointer items-center gap-1.5 rounded-lg font-medium transition-colors",
            variant === "bordered"
              ? "h-9 sm:h-8 border border-hairline bg-card px-2.5 text-xs text-fg-secondary hover:bg-muted hover:text-fg"
              : "h-8 sm:h-7 px-2 text-[11px] text-fg-secondary hover:bg-muted hover:text-fg",
            className,
          )}
        >
          <Globe className="h-3.5 w-3.5 shrink-0" />
          <span className={variant === "ghost" ? "hidden sm:inline" : ""}>
            {current.shortLabel}
          </span>
        </button>
      </DropdownMenu.Trigger>

      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="end"
          sideOffset={6}
          className="z-50 min-w-[168px] rounded-xl border border-hairline-strong bg-elevated p-1 shadow-xl animate-in fade-in-0 zoom-in-95"
        >
          {SUPPORTED_LOCALES.map((loc) => {
            const meta = LOCALE_META[loc];
            const active = locale === loc;
            return (
              <DropdownMenu.Item
                key={loc}
                onSelect={() => setLocale(loc)}
                className={cn(
                  "flex cursor-pointer items-center justify-between gap-3 rounded-lg px-2.5 py-1.5 text-xs outline-none transition-colors",
                  active
                    ? "bg-muted font-medium text-fg"
                    : "text-fg-secondary hover:bg-muted/70 hover:text-fg",
                )}
              >
                <span className="flex items-center gap-2">
                  <span className="w-7 font-mono text-[10px] text-fg-muted">
                    {meta.shortLabel}
                  </span>
                  <span>{meta.label}</span>
                </span>
                {active && <Check className="h-3.5 w-3.5 text-accent" />}
              </DropdownMenu.Item>
            );
          })}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}
