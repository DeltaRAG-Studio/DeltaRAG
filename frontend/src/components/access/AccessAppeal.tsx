import { LogOut, Mail, ShieldAlert } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/primitives";
import { useI18n, type MessageKey } from "@/i18n";
import { useAuthStore } from "@/stores/authStore";
import type { AccessBlock } from "./accessBlock";

const BODY: Record<AccessBlock["scope"], Record<AccessBlock["status"], MessageKey>> = {
  user: {
    disabled: "access.holdDisabledUser",
    banned: "access.holdBannedUser",
  },
  workspace: {
    disabled: "access.holdDisabledWorkspace",
    banned: "access.holdBannedWorkspace",
  },
};

export function PublicPlatformContact({ email }: { email: string }) {
  const { t } = useI18n();
  return (
    <p className="text-[12px] leading-relaxed text-fg-muted">
      <a className="font-medium text-fg underline-offset-2 hover:underline" href={`mailto:${email}`}>
        {t("access.publicContact", { email })}
      </a>
    </p>
  );
}

export function AccessAppeal({
  block,
  onDismiss,
}: {
  block: AccessBlock;
  onDismiss?: () => void;
}) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const currentUser = useAuthStore((s) => s.currentUser);
  const tenants = useAuthStore((s) => s.tenants);
  const logout = useAuthStore((s) => s.logout);
  const switchTenant = useAuthStore((s) => s.switchTenant);
  const recovery = tenants.filter((tenant) => block.recovery_tenant_ids.includes(tenant.tenant_id));
  const canManage = currentUser?.role === "admin" && block.scope === "workspace";

  return (
    <section
      role="alert"
      aria-live="polite"
      className="w-full max-w-lg space-y-4 rounded-2xl border border-hairline-strong bg-card p-6 text-fg shadow-xl"
      data-testid="access-appeal"
      data-access-scope={block.scope}
      data-access-status={block.status}
    >
      <div className="flex items-start gap-3">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-delta-danger/25 bg-delta-danger/10 text-delta-danger">
          <ShieldAlert className="h-5 w-5" aria-hidden="true" />
        </div>
        <div className="space-y-1">
          <h1 className="text-base font-semibold tracking-tight">{t("access.appealTitle")}</h1>
          <p className="text-xs leading-relaxed text-fg-secondary">{t(BODY[block.scope][block.status])}</p>
        </div>
      </div>
      {block.reason ? (
        <p className="rounded-xl border border-hairline bg-sidebar/60 px-3.5 py-2.5 text-xs leading-relaxed text-fg-secondary">
          <span className="font-medium text-fg">{t("access.reasonShown")}: </span>
          {block.reason}
        </p>
      ) : null}
      {block.appeal_email ? (
        <a
          className="inline-flex items-center gap-1.5 text-xs font-medium text-fg underline-offset-2 hover:underline"
          href={`mailto:${block.appeal_email}`}
        >
          <Mail className="h-3.5 w-3.5" aria-hidden="true" />
          {t("access.contactLine", { email: block.appeal_email })}
        </a>
      ) : (
        <p className="text-xs leading-relaxed text-fg-muted">{t("access.noContact")}</p>
      )}
      <p className="text-[11px] leading-relaxed text-fg-muted">{t("access.savedNote")}</p>
      {recovery.length > 0 ? (
        <div className="space-y-2">
          <p className="text-xs font-medium text-fg">{t("access.recovery")}</p>
          <div className="flex flex-wrap gap-2">
            {recovery.map((tenant) => (
              <Button
                key={tenant.tenant_id}
                type="button"
                variant="primary"
                size="sm"
                onClick={() => void switchTenant(tenant.tenant_id)}
              >
                {t("access.switchTo", { name: tenant.name })}
              </Button>
            ))}
          </div>
        </div>
      ) : null}
      <div className="flex flex-wrap gap-2">
        {canManage ? (
          <Button type="button" variant="secondary" size="sm" onClick={() => navigate("/settings/users")}>
            {t("access.manageUsers")}
          </Button>
        ) : null}
        {currentUser ? (
          <Button type="button" variant="ghost" size="sm" onClick={() => void logout()}>
            <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
            {t("access.signOut")}
          </Button>
        ) : onDismiss ? (
          <Button type="button" variant="ghost" size="sm" onClick={onDismiss}>
            {t("access.backToSignIn")}
          </Button>
        ) : null}
      </div>
    </section>
  );
}
