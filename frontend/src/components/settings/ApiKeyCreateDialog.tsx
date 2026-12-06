import { Check, KeyRound, Loader2 } from "lucide-react";
import type { ApiKeyScope } from "@/api/types";
import { Button, Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

interface ApiKeyCreateDialogProps {
  open: boolean;
  setOpen: (value: boolean) => void;
  name: string;
  setName: (value: string) => void;
  scopes: string[];
  scopeCatalog: ApiKeyScope[];
  toggleScope: (scope: string) => void;
  pending: boolean;
  onCreate: () => void;
}

export function ApiKeyCreateDialog({
  open, setOpen, name, setName, scopes, scopeCatalog, toggleScope, pending, onCreate,
}: ApiKeyCreateDialogProps) {
  const { t } = useI18n();
  return (
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>{t("api.createTitle")}</DialogTitle>
            <DialogDescription>{t("api.createDesc")}</DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <label className="block space-y-1">
              <span className="text-[11px] font-medium text-fg-secondary">{t("api.name")}</span>
              <Input
                value={name}
                maxLength={100}
                onChange={(event) => setName(event.target.value)}
                placeholder={t("api.namePlaceholder")}
              />
            </label>
            <div className="space-y-2">
              <span className="text-[11px] font-medium text-fg-secondary">{t("api.scopes")}</span>
              <div className="max-h-[45vh] space-y-1.5 overflow-y-auto pr-1">
                {[
                  ...scopeCatalog,
                  { scope: "*", description: t("api.wildcard") } as ApiKeyScope,
                ].map((row) => {
                    const active = scopes.includes(row.scope);
                    return (
                      <button
                        key={row.scope}
                        type="button"
                        onClick={() => toggleScope(row.scope)}
                        className={cn(
                          "flex w-full items-start gap-2 rounded-lg border px-3 py-2 text-left transition",
                          active
                            ? "border-fg/25 bg-muted/60"
                            : "border-hairline hover:bg-muted/40",
                        )}
                      >
                        <span
                          className={cn(
                            "mt-0.5 flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded border",
                            active ? "border-fg bg-fg text-canvas" : "border-hairline",
                          )}
                        >
                          {active && <Check className="h-2.5 w-2.5" />}
                        </span>
                        <span className="min-w-0">
                          <span className="block font-mono text-[11px] text-fg">{row.scope}</span>
                          <span className="block text-[10.5px] leading-relaxed text-fg-muted">
                            {row.description}
                          </span>
                        </span>
                      </button>
                    );
                  })}
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={() => setOpen(false)}>
                {t("api.cancel")}
              </Button>
              <Button
                disabled={!name.trim() || scopes.length === 0 || pending}
                onClick={onCreate}
              >
                {pending ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <KeyRound className="h-4 w-4" />
                )}
                {t("api.createConfirm")}
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

  );
}
