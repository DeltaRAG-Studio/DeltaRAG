import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { TenantView } from "@/api/types";
import { useI18n } from "@/i18n";
import { useAuthStore } from "@/stores/authStore";
import { tenantMutations, tenantQueryKey, type TenantPlan } from "./tenantDirectory";

export function useTenantDirectory() {
  const qc = useQueryClient();
  const { t } = useI18n();
  const refreshAuth = useAuthStore((s) => s.refresh);
  const currentUser = useAuthStore((s) => s.currentUser);
  const activeTenant = useAuthStore((s) => s.activeTenant);
  const storeTenants = useAuthStore((s) => s.tenants);

  const [newTenantName, setNewTenantName] = useState("");
  const [newTenantPlan, setNewTenantPlan] = useState<TenantPlan>("team");
  const [editTenant, setEditTenant] = useState<TenantView | null>(null);
  const [editTenantName, setEditTenantName] = useState("");
  const [editTenantPlan, setEditTenantPlan] = useState<TenantPlan>("team");
  const [deleteTenantTarget, setDeleteTenantTarget] = useState<TenantView | null>(null);

  const tenantsQuery = useQuery({
    queryKey: tenantQueryKey(currentUser?.user_id),
    queryFn: () => api.listTenants(),
    enabled: true,
    placeholderData: storeTenants,
  });

  const tenants = tenantsQuery.data ?? storeTenants;
  const platformAdmin = currentUser?.role === "admin";

  const syncList = async (invalidateAll = false) => {
    await refreshAuth();
    if (invalidateAll) await qc.invalidateQueries();
    else await qc.invalidateQueries({ queryKey: ["tenants"] });
  };

  const createTenantMutation = useMutation({
    mutationFn: () => tenantMutations.create(newTenantName, newTenantPlan),
    onSuccess: async (tn) => {
      setNewTenantName("");
      await syncList();
      toast.success(t("rbac.tenantCreated", { name: tn.name }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const updateTenantMutation = useMutation({
    mutationFn: () => {
      if (!editTenant) throw new Error("missing tenant");
      return tenantMutations.update(editTenant.tenant_id, editTenantName, editTenantPlan);
    },
    onSuccess: async (updated) => {
      setEditTenant(null);
      await syncList();
      toast.success(t("rbac.tenantUpdated", { name: updated.name }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const deleteTenantMutation = useMutation({
    mutationFn: (tenantId: string) => tenantMutations.remove(tenantId),
    onSuccess: async (res) => {
      setDeleteTenantTarget(null);
      await syncList(true);
      toast.success(t("rbac.tenantDeleted", { name: res.name }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const openEditTenant = (tn: TenantView) => {
    setEditTenant(tn);
    setEditTenantName(tn.name);
    setEditTenantPlan(tn.plan);
  };

  return {
    tenants,
    activeTenantId: activeTenant?.tenant_id,
    loading: platformAdmin && tenantsQuery.isLoading && tenants.length === 0,
    error:
      platformAdmin && tenantsQuery.isError && tenants.length === 0
        ? (tenantsQuery.error?.message ?? "")
        : null,
    refetch: () => void tenantsQuery.refetch(),
    newTenantName,
    setNewTenantName,
    newTenantPlan,
    setNewTenantPlan,
    createPending: createTenantMutation.isPending,
    submitCreate: () => {
      if (newTenantName.trim()) createTenantMutation.mutate();
    },
    editTenant,
    setEditTenant,
    editTenantName,
    setEditTenantName,
    editTenantPlan,
    setEditTenantPlan,
    updatePending: updateTenantMutation.isPending,
    submitUpdate: () => {
      if (editTenant && editTenantName.trim()) updateTenantMutation.mutate();
    },
    openEditTenant,
    deleteTenantTarget,
    setDeleteTenantTarget,
    deletePending: deleteTenantMutation.isPending,
    confirmDelete: () => {
      if (deleteTenantTarget) deleteTenantMutation.mutate(deleteTenantTarget.tenant_id);
    },
  };
}

export type TenantDirectory = ReturnType<typeof useTenantDirectory>;
