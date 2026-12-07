import { AdminUsersPanel } from "./AdminUsersPanel";
import { TenantWorkspacePanel } from "./TenantWorkspacePanel";

/** Platform-wide tenants and users. Workspace invites stay on /settings/teams. */
export function PlatformUsersTab() {
  return (
    <div className="flex flex-col gap-6 divide-y divide-hairline" data-testid="platform-users-tab">
      <TenantWorkspacePanel />
      <AdminUsersPanel className="pt-6" />
    </div>
  );
}
