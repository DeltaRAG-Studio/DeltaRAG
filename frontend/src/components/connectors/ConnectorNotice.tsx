import { Button } from "@/components/ui/primitives";

export function ConnectorNotice({
  message,
  action,
  onAction,
  tone = "muted",
  variant = "secondary",
}: {
  message: string;
  action?: string;
  onAction?: () => void;
  tone?: "muted" | "danger";
  variant?: "primary" | "secondary";
}) {
  return (
    <div className="rounded-xl border border-dashed border-hairline px-4 py-6 text-center">
      <p className={tone === "danger" ? "text-xs text-delta-danger" : "text-xs text-fg-muted"}>{message}</p>
      {action && onAction ? (
        <Button type="button" className="mt-3" size="sm" variant={variant} onClick={onAction}>
          {action}
        </Button>
      ) : null}
    </div>
  );
}
