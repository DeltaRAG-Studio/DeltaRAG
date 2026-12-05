import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link2, Loader2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Button, Input } from "@/components/ui/primitives";
import { useI18n, type MessageKey } from "@/i18n";
import { useAuthStore } from "@/stores/authStore";

const ROLE_KEY: Record<string, MessageKey> = {
  admin: "people.admin",
  member: "people.member",
  viewer: "people.viewer",
};

export function InviteLinksPanel() {
  const { t } = useI18n();
  const tenantId = useAuthStore((s) => s.activeTenant?.tenant_id || "");
  const qc = useQueryClient();
  const [role, setRole] = useState("member");
  const [days, setDays] = useState(7);
  const [uses, setUses] = useState(1);
  const links = useQuery({
    queryKey: ["join-links", tenantId],
    queryFn: () => api.listJoinLinks(tenantId),
    enabled: Boolean(tenantId),
  });

  const create = useMutation({
    mutationFn: () =>
      api.createJoinLink(tenantId, {
        role,
        expires_in_days: clamp(days, 1, 30),
        max_uses: clamp(uses, 1, 100),
      }),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: ["join-links", tenantId] });
    },
    onError: (err: Error) => toast.error(err.message),
  });

  return (
    <section className="space-y-3">
      <div>
        <h2 className="flex items-center gap-1.5 text-sm font-semibold text-fg">
          <Link2 className="h-4 w-4 text-fg-muted" />
          {t("people.links")}
        </h2>
        <p className="mt-0.5 text-xs text-fg-muted">{t("people.linksHint")}</p>
      </div>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          create.mutate();
        }}
      >
        <label className="space-y-1">
          <span className="text-[11px] font-medium text-fg-secondary">{t("people.linkRole")}</span>
          <OptionSelect
            className="w-36"
            value={role}
            onValueChange={setRole}
            options={[
              { value: "member", label: t("people.member") },
              { value: "viewer", label: t("people.viewer") },
            ]}
          />
        </label>
        <label className="space-y-1">
          <span className="text-[11px] font-medium text-fg-secondary">{t("people.linkDays")}</span>
          <Input
            type="number"
            min={1}
            max={30}
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
            className="w-24"
          />
        </label>
        <label className="space-y-1">
          <span className="text-[11px] font-medium text-fg-secondary">{t("people.linkUses")}</span>
          <Input
            type="number"
            min={1}
            max={100}
            value={uses}
            onChange={(e) => setUses(Number(e.target.value))}
            className="w-24"
          />
        </label>
        <Button type="submit" size="sm" variant="primary" disabled={create.isPending || !tenantId}>
          {create.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          {t("people.createLink")}
        </Button>
      </form>
      <ul className="space-y-2">
        {(links.data ?? []).map((link) => (
          <li key={link.link_id} className="rounded-lg border border-hairline px-3 py-2 text-xs text-fg-secondary">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span>
                {t(ROLE_KEY[link.role] ?? "people.member")}
                {" · "}
                {t("people.usesLeft", { used: link.use_count, max: link.max_uses })}
                {link.expired ? ` · ${link.expires_at.slice(0, 10)}` : ""}
              </span>
              <span className="flex items-center gap-2">
                <button
                  type="button"
                  className="text-fg"
                  onClick={() => {
                    void navigator.clipboard.writeText(link.url).then(
                      () => toast.success(t("people.linkCopied")),
                      () => toast.error(link.url),
                    );
                  }}
                >
                  {t("people.copyLink")}
                </button>
                <button
                  type="button"
                  className="text-delta-danger"
                  onClick={() =>
                    api
                      .deleteJoinLink(tenantId, link.link_id)
                      .then(() => qc.invalidateQueries({ queryKey: ["join-links", tenantId] }))
                      .catch((err: Error) => toast.error(err.message))
                  }
                >
                  {t("people.deleteLink")}
                </button>
              </span>
            </div>
            <p className="mt-1 break-all font-mono text-[11px] text-fg-muted">{link.url}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}

function clamp(value: number, min: number, max: number) {
  if (!Number.isFinite(value)) return min;
  return Math.min(max, Math.max(min, Math.round(value)));
}
