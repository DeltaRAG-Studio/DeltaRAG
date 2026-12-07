import { FolderKey, Trash2, UserPlus, Users } from "lucide-react";
import { Badge, Button } from "@/components/ui/primitives";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Switch } from "@/components/ui/Switch";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import type { UserRole } from "@/api/types";
import { AdminUserDialogs } from "./AdminUserDialogs";
import { SettingsQueryState } from "./SettingsQueryState";
import { useAdminUsers } from "./useAdminUsers";

export function AdminUsersPanel({ className }: { className?: string }) {
  const { t } = useI18n();
  const model = useAdminUsers();
  const { currentUser, adminUsers } = model;

  return (
    <section className={cn("space-y-3", className)} data-testid="admin-users">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-fg flex items-center gap-1.5">
          <Users className="h-4 w-4 text-fg-muted" />
          {t("rbac.usersTitle")} ({adminUsers.length})
        </h2>
        <Button type="button" variant="primary" size="sm" onClick={model.openAddMember}>
          <UserPlus className="h-3.5 w-3.5" />
          {t("rbac.addMember")}
        </Button>
      </div>

      <SettingsQueryState loading={model.loading} error={model.error} onRetry={model.refetch}>
        {adminUsers.length === 0 ? (
          <div className="rounded-xl border border-dashed border-hairline px-4 py-6 text-center text-xs text-fg-muted">
            {t("rbac.usersEmpty")}
          </div>
        ) : (
          <div className="space-y-2">
            {adminUsers.map((u) => {
              const isSelf = currentUser?.user_id === u.user_id;
              const overrideCount = Object.keys(u.tenant_roles ?? {}).length;
              return (
                <div
                  key={u.user_id}
                  data-testid="admin-user-row"
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-hairline bg-sidebar/25 px-3.5 py-2.5"
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    {u.avatar_url ? (
                      <img src={u.avatar_url} alt={u.username} className="h-8 w-8 shrink-0 rounded-full border border-hairline object-cover" />
                    ) : (
                      <div
                        className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-xs font-semibold text-white"
                        style={{ backgroundColor: u.avatar_color }}
                      >
                        {u.username.slice(0, 2).toUpperCase()}
                      </div>
                    )}
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[13px] font-medium text-fg truncate">{u.username}</span>
                        <Badge className="font-mono text-[9.5px]">
                          {u.role === "admin"
                            ? t("rbac.allWorkspacesAccess")
                            : t("rbac.assignedWorkspacesCount", { count: u.tenant_ids?.length || 1 })}
                        </Badge>
                        {overrideCount > 0 && (
                          <Badge className="border-delta-shifted/30 bg-delta-shifted/10 font-mono text-[9.5px] text-delta-shifted">
                            +{overrideCount} role
                          </Badge>
                        )}
                      </div>
                      <div className="text-[11px] text-fg-muted truncate">{u.email}</div>
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    {u.role !== "admin" && (
                      <Button type="button" variant="secondary" size="sm" onClick={() => model.openWsAccess(u)} className="h-7 px-2 text-[11px]">
                        <FolderKey className="h-3 w-3" />
                        {t("rbac.manageWorkspaces")}
                      </Button>
                    )}
                    <OptionSelect
                      className="w-40"
                      size="sm"
                      value={u.role}
                      onValueChange={(next) => {
                        const nextRole = next as UserRole;
                        if (nextRole !== u.role) model.setPendingUserChange({ user: u, role: nextRole });
                      }}
                      options={[
                        { value: "admin", label: t("rbac.rolePlatformAdmin") },
                        { value: "member", label: "member" },
                        { value: "viewer", label: "viewer" },
                        { value: "pending", label: "pending" },
                      ]}
                    />
                    <label className="inline-flex items-center gap-1.5 text-xs text-fg-secondary cursor-pointer">
                      <Switch
                        aria-label={u.username}
                        checked={u.is_active}
                        onChange={(e) => model.setPendingUserChange({ user: u, is_active: e.target.checked })}
                      />
                      <span>{u.is_active ? t("common.enabled") : t("common.disabled")}</span>
                    </label>
                    {!isSelf && (
                      <button
                        type="button"
                        aria-label={t("rbac.deleteMember")}
                        title={t("rbac.deleteMember")}
                        onClick={() => model.setDeleteUserTarget(u)}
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
      </SettingsQueryState>
      <AdminUserDialogs model={model} />
    </section>
  );
}
