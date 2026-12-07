import { useMutation } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import { Button, Input } from "@/components/ui/primitives";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Switch } from "@/components/ui/Switch";
import { useI18n } from "@/i18n";
import { useAuthStore } from "@/stores/authStore";

/** Login and signup policy. Stays on the workspace teams page. */
export function RbacPolicySection() {
  const { t } = useI18n();
  const {
    initialized: rbacInitialized,
    currentUser,
    allowOpenSignup,
    defaultSignupRole,
    minPasswordLength,
    sessionTtlHours,
    allowedEmailDomains,
    allowWorkspaceCreation,
    refresh: refreshAuth,
  } = useAuthStore();
  const isAdmin = !rbacInitialized || currentUser?.role === "admin";
  const [domainsDraft, setDomainsDraft] = useState("");

  useEffect(() => {
    setDomainsDraft(allowedEmailDomains.join(", "));
  }, [allowedEmailDomains]);

  const updatePolicyMutation = useMutation({
    mutationFn: (payload: {
      allow_open_signup?: boolean;
      default_signup_role?: string;
      min_password_length?: number;
      session_ttl_hours?: number;
      allowed_email_domains?: string[];
      allow_workspace_creation?: boolean;
    }) => api.updateAdminPolicy(payload),
    onSuccess: async () => {
      await refreshAuth();
      toast.success(t("settings.savedToast"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  return (
    <section className="pt-6 space-y-4">
      <h2 className="text-sm font-semibold text-fg">{t("rbac.policyTitle")}</h2>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
        <label className="inline-flex items-center gap-2 text-xs text-fg-secondary cursor-pointer">
          <Switch
            checked={allowOpenSignup}
            disabled={updatePolicyMutation.isPending}
            onChange={(e) => updatePolicyMutation.mutate({ allow_open_signup: e.target.checked })}
          />
          {t("rbac.allowOpenSignup")}
        </label>
        <label className="inline-flex items-center gap-2 text-xs text-fg-secondary cursor-pointer">
          <Switch
            checked={allowWorkspaceCreation}
            disabled={updatePolicyMutation.isPending}
            onChange={(e) => updatePolicyMutation.mutate({ allow_workspace_creation: e.target.checked })}
          />
          {t("rbac.allowWorkspaceCreation")}
        </label>
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div className="space-y-1">
          <label className="text-xs text-fg-secondary">{t("rbac.defaultRole")}</label>
          <OptionSelect
            value={defaultSignupRole}
            disabled={!isAdmin}
            onValueChange={(next) => updatePolicyMutation.mutate({ default_signup_role: next })}
            options={[
              { value: "member", label: "member" },
              { value: "viewer", label: "viewer" },
              { value: "pending", label: "pending", description: "approval" },
            ]}
          />
        </div>
        <div className="space-y-1">
          <label className="text-xs text-fg-secondary">{t("rbac.minPasswordLen")}</label>
          <OptionSelect
            value={String(minPasswordLength)}
            disabled={!isAdmin}
            onValueChange={(next) => updatePolicyMutation.mutate({ min_password_length: Number(next) })}
            options={["6", "8", "10", "12"].map((item) => ({ value: item, label: item }))}
          />
        </div>
        <div className="space-y-1">
          <label className="text-xs text-fg-secondary">{t("rbac.sessionTtl")}</label>
          <OptionSelect
            value={String(sessionTtlHours)}
            disabled={!isAdmin}
            onValueChange={(next) => updatePolicyMutation.mutate({ session_ttl_hours: Number(next) })}
            options={[
              { value: "24", label: "24h (1d)" },
              { value: "72", label: "72h (3d)" },
              { value: "168", label: "168h (7d)" },
              { value: "720", label: "720h (30d)" },
            ]}
          />
        </div>
      </div>
      <form
        id="registration-domains-form"
        onSubmit={(e) => {
          e.preventDefault();
          const domains = domainsDraft
            .split(",")
            .map((d) => d.trim().toLowerCase().replace(/^@/, ""))
            .filter(Boolean);
          updatePolicyMutation.mutate({ allowed_email_domains: domains });
        }}
        className="space-y-1.5"
      >
        <label className="text-xs text-fg-secondary">{t("rbac.allowedDomains")}</label>
        <div className="flex flex-wrap items-center gap-2">
          <Input
            value={domainsDraft}
            disabled={!isAdmin}
            onChange={(e) => setDomainsDraft(e.target.value)}
            placeholder={t("rbac.allowedDomainsPlaceholder")}
            className="w-full sm:max-w-md"
          />
          <Button
            type="submit"
            variant="secondary"
            size="sm"
            disabled={!isAdmin || updatePolicyMutation.isPending || domainsDraft === allowedEmailDomains.join(", ")}
          >
            {t("rbac.saveDomains")}
          </Button>
        </div>
      </form>
    </section>
  );
}
