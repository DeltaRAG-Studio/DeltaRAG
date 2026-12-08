import type { UserView } from "@/api/types";
import { useI18n } from "@/i18n";
import { useAuthStore } from "@/stores/authStore";
import { useAccessModeration } from "./useAccessModeration";

export function AppealContactPicker({ users }: { users: UserView[] }) {
  const { t } = useI18n();
  const selected = useAuthStore((s) => s.appealContactUserId);
  const { appealContact } = useAccessModeration();
  const admins = users.filter(
    (user) => user.role === "admin" && user.is_active && user.email_verified !== false && user.email.includes("@"),
  );

  return (
    <label className="flex min-w-[16rem] flex-col gap-1 text-[11px] text-fg-muted">
      <span className="font-medium text-fg-secondary">{t("access.contactHeading")}</span>
      <select
        className="h-8 rounded-lg border border-hairline bg-canvas px-2 text-xs text-fg"
        aria-label={t("access.contactHeading")}
        value={selected}
        disabled={appealContact.isPending}
        onChange={(event) => appealContact.mutate(event.target.value || null)}
      >
        <option value="">{t("access.contactNone")}</option>
        {admins.map((user) => (
          <option key={user.user_id} value={user.user_id}>
            {user.username} · {user.email}
          </option>
        ))}
      </select>
      <span>{t("access.contactHelp")}</span>
    </label>
  );
}
