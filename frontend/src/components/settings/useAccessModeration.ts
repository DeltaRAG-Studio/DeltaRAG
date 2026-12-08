import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { AccessStatus } from "@/components/access/accessBlock";
import { useI18n } from "@/i18n";
import { useAuthStore } from "@/stores/authStore";

export function useAccessModeration() {
  const { t } = useI18n();
  const qc = useQueryClient();
  const refresh = useAuthStore((s) => s.refresh);

  const sync = async () => {
    await refresh();
    await qc.invalidateQueries({ queryKey: ["tenants"] });
    await qc.invalidateQueries({ queryKey: ["admin-users"] });
  };

  const userAccess = useMutation({
    mutationFn: (input: { userId: string; status: AccessStatus; reason: string }) =>
      api.setUserAccess(input.userId, { status: input.status, reason: input.reason }),
    onSuccess: async () => {
      await sync();
      toast.success(t("access.saved"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const workspaceAccess = useMutation({
    mutationFn: (input: { tenantId: string; status: AccessStatus; reason: string }) =>
      api.setWorkspaceAccess(input.tenantId, { status: input.status, reason: input.reason }),
    onSuccess: async () => {
      await sync();
      toast.success(t("access.saved"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const appealContact = useMutation({
    mutationFn: (userId: string | null) => api.setAppealContact(userId),
    onSuccess: async () => {
      await sync();
      toast.success(t("access.contactSaved"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  return { userAccess, workspaceAccess, appealContact };
}
