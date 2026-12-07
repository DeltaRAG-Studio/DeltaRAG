import { api } from "@/api/client";
import type { TenantView } from "@/api/types";

export type TenantPlan = TenantView["plan"];

export const TENANT_PLANS: TenantPlan[] = ["personal", "team", "enterprise"];

export function tenantQueryKey(userId: string | undefined) {
  return ["tenants", userId ?? ""] as const;
}

export function filterTenants(tenants: TenantView[], query: string): TenantView[] {
  const q = query.trim().toLowerCase();
  if (!q) return tenants;
  return tenants.filter(
    (tn) =>
      tn.name.toLowerCase().includes(q) ||
      tn.slug.toLowerCase().includes(q) ||
      tn.plan.toLowerCase().includes(q),
  );
}

/** Default workspace stays, and the last remaining workspace cannot be removed. */
export function canDeleteTenant(tenant: TenantView, tenants: TenantView[]): boolean {
  return tenant.tenant_id !== "default" && tenants.length > 1;
}

export const tenantMutations = {
  create(name: string, plan: TenantPlan) {
    return api.createTenant({ name: name.trim(), plan });
  },
  update(tenantId: string, name: string, plan: TenantPlan) {
    return api.updateTenant(tenantId, { name: name.trim(), plan });
  },
  remove(tenantId: string) {
    return api.deleteTenant(tenantId);
  },
};
