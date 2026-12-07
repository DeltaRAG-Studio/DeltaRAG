import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { UserRole, UserView } from "@/api/types";
import { useI18n } from "@/i18n";
import { useAuthStore } from "@/stores/authStore";

export type PendingUserChange = {
  user: UserView;
  role?: UserRole;
  is_active?: boolean;
};

export function adminUsersQueryKey(userId: string | undefined) {
  return ["admin-users", userId ?? ""] as const;
}

export function useAdminUsers() {
  const qc = useQueryClient();
  const { t } = useI18n();
  const refreshAuth = useAuthStore((s) => s.refresh);
  const currentUser = useAuthStore((s) => s.currentUser);
  const activeTenant = useAuthStore((s) => s.activeTenant);
  const tenants = useAuthStore((s) => s.tenants);
  const minPasswordLength = useAuthStore((s) => s.minPasswordLength);

  const [pendingUserChange, setPendingUserChange] = useState<PendingUserChange | null>(null);
  const [deleteUserTarget, setDeleteUserTarget] = useState<UserView | null>(null);
  const [addMemberOpen, setAddMemberOpen] = useState(false);
  const [newMemberEmail, setNewMemberEmail] = useState("");
  const [newMemberName, setNewMemberName] = useState("");
  const [newMemberPassword, setNewMemberPassword] = useState("");
  const [newMemberRole, setNewMemberRole] = useState<UserRole>("member");
  const [newMemberTenants, setNewMemberTenants] = useState<string[]>(["default"]);
  const [wsAccessUser, setWsAccessUser] = useState<UserView | null>(null);
  const [wsDraftIds, setWsDraftIds] = useState<string[]>([]);
  const [wsDraftRoles, setWsDraftRoles] = useState<Record<string, UserRole>>({});

  const usersQuery = useQuery({
    queryKey: adminUsersQueryKey(currentUser?.user_id),
    queryFn: api.listAdminUsers,
    enabled: true,
    retry: false,
  });
  const adminUsers = usersQuery.data ?? [];
  const platformAdmin = currentUser?.role === "admin";

  const syncUsers = async () => {
    await qc.invalidateQueries({ queryKey: ["admin-users"] });
    await refreshAuth();
  };

  const createMemberMutation = useMutation({
    mutationFn: () =>
      api.createAdminUser({
        email: newMemberEmail.trim(),
        username: newMemberName.trim(),
        password: newMemberPassword,
        role: newMemberRole,
        tenant_ids: newMemberTenants.length > 0 ? newMemberTenants : [tenants[0]?.tenant_id ?? "default"],
      }),
    onSuccess: async (u) => {
      setAddMemberOpen(false);
      setNewMemberEmail("");
      setNewMemberName("");
      setNewMemberPassword("");
      setNewMemberRole("member");
      await syncUsers();
      toast.success(t("rbac.memberCreated", { name: u.username }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const updateUserMutation = useMutation({
    mutationFn: (payload: {
      userId: string;
      role?: UserRole;
      is_active?: boolean;
      tenant_ids?: string[];
      tenant_roles?: Record<string, UserRole>;
    }) => {
      const { userId, ...patch } = payload;
      return api.updateAdminUser(userId, patch);
    },
    onSuccess: async () => {
      setPendingUserChange(null);
      setWsAccessUser(null);
      await syncUsers();
      toast.success(t("rbac.userUpdated"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const deleteMemberMutation = useMutation({
    mutationFn: (userId: string) => api.deleteAdminUser(userId),
    onSuccess: async (res) => {
      setDeleteUserTarget(null);
      await syncUsers();
      toast.success(t("rbac.memberDeleted", { name: res.username }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const openAddMember = () => {
    setNewMemberTenants([activeTenant?.tenant_id ?? tenants[0]?.tenant_id ?? "default"]);
    setAddMemberOpen(true);
  };

  const openWsAccess = (u: UserView) => {
    setWsAccessUser(u);
    setWsDraftIds(u.tenant_ids?.length ? [...u.tenant_ids] : [u.tenant_id]);
    setWsDraftRoles({ ...(u.tenant_roles ?? {}) });
  };

  return {
    currentUser,
    tenants,
    minPasswordLength,
    adminUsers,
    loading: platformAdmin && usersQuery.isLoading,
    error: platformAdmin && usersQuery.isError ? (usersQuery.error?.message ?? "") : null,
    refetch: () => void usersQuery.refetch(),
    pendingUserChange,
    setPendingUserChange,
    deleteUserTarget,
    setDeleteUserTarget,
    addMemberOpen,
    setAddMemberOpen,
    newMemberEmail,
    setNewMemberEmail,
    newMemberName,
    setNewMemberName,
    newMemberPassword,
    setNewMemberPassword,
    newMemberRole,
    setNewMemberRole,
    newMemberTenants,
    setNewMemberTenants,
    createPending: createMemberMutation.isPending,
    submitCreate: () => {
      if (!newMemberEmail.trim() || !newMemberName.trim() || !newMemberPassword) return;
      createMemberMutation.mutate();
    },
    wsAccessUser,
    setWsAccessUser,
    wsDraftIds,
    setWsDraftIds,
    wsDraftRoles,
    setWsDraftRoles,
    openAddMember,
    openWsAccess,
    updatePending: updateUserMutation.isPending,
    submitAccess: () => {
      if (!wsAccessUser || wsDraftIds.length === 0) return;
      updateUserMutation.mutate({
        userId: wsAccessUser.user_id,
        tenant_ids: wsDraftIds,
        tenant_roles: wsDraftRoles,
      });
    },
    submitPendingChange: () => {
      if (!pendingUserChange) return;
      updateUserMutation.mutate({
        userId: pendingUserChange.user.user_id,
        role: pendingUserChange.role,
        is_active: pendingUserChange.is_active,
      });
    },
    deletePending: deleteMemberMutation.isPending,
    confirmDeleteUser: () => {
      if (deleteUserTarget) deleteMemberMutation.mutate(deleteUserTarget.user_id);
    },
  };
}

export type AdminUsersModel = ReturnType<typeof useAdminUsers>;
