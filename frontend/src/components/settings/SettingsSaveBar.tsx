import { Loader2, Save } from "lucide-react";
import type { ReactNode } from "react";
import { Button } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";

type Props = {
  label: string;
  pending: boolean;
  disabled?: boolean;
  form?: string;
  onSave?: () => void;
  action?: ReactNode;
  saveLabel?: string;
};

/**
 * Floating/sticky unsaved-changes bar that stays completely out of the way when clean,
 * and glides in with frosted studio styling only while edits are pending.
 */
export function SettingsSaveBar({ label, pending, disabled, form, onSave, action, saveLabel }: Props) {
  const { t } = useI18n();
  if (disabled && !pending) return null;

  return (
    <div className="sticky top-2 z-20 flex flex-wrap items-center justify-between gap-x-3 gap-y-2 rounded-xl border border-hairline-strong bg-elevated/92 px-3.5 py-2 shadow-md backdrop-blur-md">
      <span className="inline-flex min-w-0 items-center gap-2 text-xs font-medium text-fg">
        <span
          aria-hidden="true"
          className="h-2 w-2 shrink-0 rounded-full bg-delta-inserted"
        />
        <span className="truncate">{label}</span>
      </span>
      <div className="ms-auto flex flex-wrap items-center justify-end gap-2">
        {action}
        <Button
          type={onSave ? "button" : "submit"}
          form={form}
          variant="primary"
          size="sm"
          disabled={pending || disabled}
          onClick={onSave}
        >
          {pending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
          {pending ? t("settings.saving") : saveLabel ?? t("settings.save")}
        </Button>
      </div>
    </div>
  );
}
