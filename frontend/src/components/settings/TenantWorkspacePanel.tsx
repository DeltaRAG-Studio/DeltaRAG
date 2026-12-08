import { Building2, Pencil, Plus, Search, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { Badge, Button, Input } from "@/components/ui/primitives";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { SettingsQueryState } from "./SettingsQueryState";
import { TenantWorkspaceDialogs } from "./TenantWorkspaceDialogs";
import { canDeleteTenant, filterTenants, TENANT_PLANS, type TenantPlan } from "./tenantDirectory";
import { useTenantDirectory } from "./useTenantDirectory";
import { WorkspaceAccessControl } from "./WorkspaceAccessControl";

const PLAN_OPTIONS = TENANT_PLANS.map((value) => ({ value, label: value }));

export function TenantWorkspacePanel({ className }: { className?: string }) {
  const { t } = useI18n();
  const directory = useTenantDirectory();
  const [tenantSearch, setTenantSearch] = useState("");
  const filteredTenants = useMemo(
    () => filterTenants(directory.tenants, tenantSearch),
    [directory.tenants, tenantSearch],
  );

  return (
    <section className={cn("space-y-3.5", className)} data-testid="tenant-workspaces">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-fg flex items-center gap-1.5">
            <Building2 className="h-4 w-4 text-fg-muted" />
            {t("rbac.workspaces")} ({directory.tenants.length})
          </h2>
          <p className="mt-0.5 text-xs text-fg-muted">{t("rbac.workspacesSub")}</p>
        </div>
        <div className="relative w-full sm:w-64">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-muted" />
          <Input
            value={tenantSearch}
            onChange={(e) => setTenantSearch(e.target.value)}
            placeholder={t("rbac.searchWorkspaces")}
            className="pl-8"
            aria-label={t("rbac.searchWorkspaces")}
          />
        </div>
      </div>

      <SettingsQueryState loading={directory.loading} error={directory.error} onRetry={directory.refetch}>
        {filteredTenants.length === 0 ? (
          <div className="rounded-xl border border-dashed border-hairline px-4 py-6 text-center text-xs text-fg-muted">
            {t("rbac.noWorkspacesMatch")}
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {filteredTenants.map((tn) => {
              const isCurrent = directory.activeTenantId === tn.tenant_id;
              return (
                <div
                  key={tn.tenant_id}
                  data-testid="tenant-row"
                  data-tenant-id={tn.tenant_id}
                  className={cn(
                    "group flex items-center justify-between gap-2 rounded-xl border px-3.5 py-2.5 transition-colors",
                    isCurrent
                      ? "border-delta-reused/40 bg-delta-reused/5"
                      : "border-hairline bg-sidebar/25 hover:border-hairline-strong",
                  )}
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="truncate text-[13px] font-medium text-fg">{tn.name}</span>
                      {isCurrent && <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-delta-reused" />}
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                      <span className="truncate font-mono text-[10.5px] text-fg-muted">{tn.slug}</span>
                      <Badge className="font-mono text-[9.5px] uppercase">{tn.plan}</Badge>
                      <span className="font-mono text-[10px] text-fg-muted">
                        {t("rbac.workspaceStats", {
                          members: tn.member_count ?? 0,
                          kbs: tn.collection_count ?? 0,
                        })}
                      </span>
                      <WorkspaceAccessControl tenant={tn} />
                    </div>
                  </div>
                  <div className="flex items-center gap-0.5 shrink-0">
                    <button
                      type="button"
                      aria-label={t("rbac.editTenant")}
                      title={t("rbac.editTenant")}
                      onClick={() => directory.openEditTenant(tn)}
                      className="rounded-md p-1.5 text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
                    >
                      <Pencil className="h-3.5 w-3.5" />
                    </button>
                    {canDeleteTenant(tn, directory.tenants) && (
                      <button
                        type="button"
                        aria-label={t("rbac.deleteTenant")}
                        title={t("rbac.deleteTenant")}
                        onClick={() => directory.setDeleteTenantTarget(tn)}
                        className="rounded-md p-1.5 text-fg-muted hover:bg-delta-danger/10 hover:text-delta-danger transition-colors cursor-pointer"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}

        <form
          className="flex flex-wrap items-center gap-2 pt-1"
          onSubmit={(e) => {
            e.preventDefault();
            directory.submitCreate();
          }}
        >
          <Input
            value={directory.newTenantName}
            onChange={(e) => directory.setNewTenantName(e.target.value)}
            placeholder={t("rbac.newTenantPlaceholder")}
            className="w-full sm:max-w-xs"
            aria-label={t("rbac.newTenantPlaceholder")}
          />
          <OptionSelect
            className="w-36"
            value={directory.newTenantPlan}
            onValueChange={(next) => directory.setNewTenantPlan(next as TenantPlan)}
            options={PLAN_OPTIONS}
          />
          <Button type="submit" variant="primary" size="sm" disabled={!directory.newTenantName.trim() || directory.createPending}>
            <Plus className="h-3.5 w-3.5" />
            {t("rbac.createTenant")}
          </Button>
        </form>
      </SettingsQueryState>
      <TenantWorkspaceDialogs directory={directory} />
    </section>
  );
}
