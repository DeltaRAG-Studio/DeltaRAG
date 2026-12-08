import { useState } from "react";
import { api } from "@/api/client";
import { BrandLogo } from "@/components/ui/BrandLogo";
import { Button, Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { useAuthStore } from "@/stores/authStore";

export function OAuthTermsGate({ version }: { version: string }) {
  const { t } = useI18n();
  const { refresh, logout } = useAuthStore();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  const submit = async (accept: boolean) => {
    setBusy(true);
    setFailed(false);
    try {
      if (accept) {
        await api.acceptOAuthTerms(version);
        if (!await refresh()) setFailed(true);
      } else {
        await logout();
      }
    } catch {
      setFailed(true);
      if (accept) await refresh();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-dvh bg-canvas text-fg">
      <header className="flex h-12 items-center gap-2 border-b border-hairline bg-card px-5 text-sm font-semibold">
        <BrandLogo alt="" className="size-6" />
        DeltaRAG
      </header>
      <Dialog open>
        <DialogContent
          className="max-w-sm space-y-3"
          showCloseButton={false}
          onEscapeKeyDown={(event) => event.preventDefault()}
          onInteractOutside={(event) => event.preventDefault()}
        >
          <DialogTitle>{t("auth.oauthTermsTitle")}</DialogTitle>
          <DialogDescription className="leading-relaxed">
            {t("auth.oauthTermsDesc")}
          </DialogDescription>
          <div className="flex flex-wrap gap-x-4 gap-y-2 text-sm">
            <a className="text-accent underline underline-offset-4" href="/legal/terms" target="_blank" rel="noopener noreferrer">
              {t("auth.termsOfService")}
            </a>
            <a className="text-accent underline underline-offset-4" href="/legal/privacy" target="_blank" rel="noopener noreferrer">
              {t("auth.privacyPolicy")}
            </a>
          </div>
          {failed && <p role="alert" className="text-xs text-delta-danger">{t("auth.oauthTermsRetry")}</p>}
          <div className="flex flex-wrap justify-end gap-2 pt-2">
            <Button variant="ghost" disabled={busy} onClick={() => void submit(false)}>
              {t("auth.signOut")}
            </Button>
            <Button disabled={busy} onClick={() => void submit(true)}>
              {t("auth.oauthTermsAccept")}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
