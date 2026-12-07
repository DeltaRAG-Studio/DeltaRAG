import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, Loader2, Search, Users } from "lucide-react";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { PeopleInvite, PeopleMember, PublicProfile } from "@/api/types";
import { InviteLinksPanel } from "@/components/people/InviteLinksPanel";
import { Button, Card, Input } from "@/components/ui/primitives";
import { TableRowsSkeleton } from "@/components/ui/Skeleton";
import { useI18n, type MessageKey } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";

const ROLE_KEY: Record<string, MessageKey> = {
  admin: "people.admin",
  member: "people.member",
  viewer: "people.viewer",
};

export function PeoplePage() {
  const { t } = useI18n();
  const qc = useQueryClient();
  const refresh = useAuthStore((s) => s.refresh);
  const currentUser = useAuthStore((s) => s.currentUser);
  const activeTenant = useAuthStore((s) => s.activeTenant);
  const canInvite =
    currentUser?.role === "admin" ||
    currentUser?.tenant_roles?.[activeTenant?.tenant_id || ""] === "admin" ||
    currentUser?.effective_role === "admin";
  const peopleOn = currentUser?.people_enabled !== false;
  const [enabling, setEnabling] = useState(false);
  const directory = useQuery({
    queryKey: ["people"],
    queryFn: () => api.getPeople(),
    enabled: peopleOn,
  });
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [openDecline, setOpenDecline] = useState<string | null>(null);
  const [searchParams] = useSearchParams();
  const joinToken = searchParams.get("join") || "";
  const joinPreview = useQuery({
    queryKey: ["join-preview", joinToken],
    queryFn: () => api.previewJoinLink(joinToken),
    enabled: peopleOn && joinToken.length > 16,
    retry: false,
  });
  const [query, setQuery] = useState("");
  const [debounced, setDebounced] = useState("");
  const [openProfile, setOpenProfile] = useState<string | null>(null);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(query.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [query]);
  const found = useQuery({
    queryKey: ["people-search", debounced],
    queryFn: () => api.searchPeople(debounced),
    enabled: peopleOn && debounced.length >= 2,
  });
  const memberIds = new Set((directory.data?.members ?? []).map((member) => member.user_id));

  const respond = useMutation({
    mutationFn: async (input: { invite: PeopleInvite; accept: boolean }) => {
      if (input.accept) return api.acceptInvite(input.invite.invite_id);
      return api.declineInvite(input.invite.invite_id, reasons[input.invite.invite_id] ?? "");
    },
    onSuccess: async () => {
      setOpenDecline(null);
      await Promise.all([qc.invalidateQueries({ queryKey: ["people"] }), refresh()]);
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const invitePerson = useMutation({
    mutationFn: (person: PublicProfile) =>
      api.createInvitation(activeTenant!.tenant_id, { email: person.email, role: "member" }),
    onSuccess: async () => {
      toast.success(t("people.inviteSent"));
      await qc.invalidateQueries({ queryKey: ["people"] });
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const redeem = useMutation({
    mutationFn: () => api.redeemJoinLink(joinToken),
    onSuccess: async () => {
      toast.success(t("people.joinAction"));
      await Promise.all([qc.invalidateQueries({ queryKey: ["people"] }), refresh()]);
    },
    onError: (err: Error) => toast.error(err.message),
  });

  if (!peopleOn) {
    return (
      <div className="mx-auto flex w-full max-w-3xl flex-col gap-4 px-4 py-10 sm:px-6">
        <h1 className="flex items-center gap-2 text-lg font-semibold text-fg">
          <Users className="h-5 w-5 text-fg-muted" />
          {t("page.people")}
        </h1>
        <section className="rounded-xl border border-hairline bg-card px-4 py-4">
          <p className="text-sm font-medium text-fg">{t("people.disabledTitle")}</p>
          <p className="mt-1 text-xs leading-relaxed text-fg-muted">{t("people.disabledHint")}</p>
          <Button
            className="mt-3"
            type="button"
            size="sm"
            variant="primary"
            disabled={enabling}
            onClick={() => {
              setEnabling(true);
              api
                .updateProfile({ people_enabled: true })
                .then(() => refresh())
                .catch((err: Error) => toast.error(err.message))
                .finally(() => setEnabling(false));
            }}
          >
            {enabling ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
            {t("people.enableNow")}
          </Button>
        </section>
      </div>
    );
  }

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-8 px-4 py-6 sm:px-6">
      <div>
        <h1 className="flex items-center gap-2 text-lg font-semibold text-fg">
          <Users className="h-5 w-5 text-fg-muted" />
          {t("page.people")}
        </h1>
      </div>

      {joinToken && (
        <section className="rounded-xl border border-hairline bg-card px-3 py-3">
          {joinPreview.isLoading ? (
            <Loader2 className="h-4 w-4 animate-spin text-fg-muted" />
          ) : joinPreview.isError ? (
            <p className="text-xs text-fg-muted">{(joinPreview.error as Error).message}</p>
          ) : joinPreview.data ? (
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <p className="text-sm font-medium text-fg">
                  {t("people.joinTitle", { workspace: joinPreview.data.workspace })}
                </p>
                <p className="mt-0.5 text-[11px] text-fg-muted">
                  {t("people.joinReady", {
                    role: t(ROLE_KEY[joinPreview.data.role] ?? "people.member"),
                    count: joinPreview.data.remaining_uses,
                  })}
                </p>
              </div>
              <Button type="button" size="sm" variant="primary" disabled={redeem.isPending} onClick={() => redeem.mutate()}>
                {t("people.joinAction")}
              </Button>
            </div>
          ) : null}
        </section>
      )}

      <section className="space-y-3">
        <div>
          <h2 className="text-sm font-semibold text-fg">{t("people.search")}</h2>
          <p className="mt-0.5 text-xs text-fg-muted">{t("people.searchHint")}</p>
        </div>
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-fg-muted" />
          <Input value={query} onChange={(e) => setQuery(e.target.value)} className="pl-8" />
        </div>
        {debounced.length >= 2 && found.isLoading ? (
          <Loader2 className="h-4 w-4 animate-spin text-fg-muted" />
        ) : debounced.length >= 2 && (found.data?.length ?? 0) === 0 ? (
          <p className="text-xs text-fg-muted">{t("people.noResults")}</p>
        ) : (
          <ul className="space-y-2">
            {(found.data ?? []).map((person) => {
              const open = openProfile === person.user_id;
              return (
                <li key={person.user_id} className="rounded-xl border border-hairline bg-card px-3 py-2.5">
                  <div className="flex items-center gap-3">
                    <Avatar name={person.username} url={person.avatar_url} color={person.avatar_color} />
                    <button
                      type="button"
                      className="min-w-0 flex-1 text-left"
                      onClick={() => setOpenProfile(open ? null : person.user_id)}
                    >
                      <p className="truncate text-sm text-fg">{person.username}</p>
                      <p className="truncate text-[11px] text-fg-muted">{person.email}</p>
                    </button>
                    <ChevronDown className={cn("h-4 w-4 text-fg-muted transition-transform", open && "rotate-180")} />
                    {canInvite && !memberIds.has(person.user_id) && (
                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        disabled={invitePerson.isPending || !activeTenant}
                        onClick={() => invitePerson.mutate(person)}
                      >
                        {t("people.invite")}
                      </Button>
                    )}
                  </div>
                  {open && (
                    <div className="mt-2 space-y-1 pl-11 text-[12px] text-fg-secondary">
                      {person.title && <p>{person.title}</p>}
                      {person.bio && <p className="leading-relaxed">{person.bio}</p>}
                      {!person.title && !person.bio && <p className="text-fg-muted">{person.email}</p>}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section className="space-y-3">
        <h2 className="text-sm font-semibold text-fg">{t("people.members")}</h2>
        {directory.isLoading ? (
          <Card className="overflow-hidden">
            <TableRowsSkeleton rows={4} />
          </Card>
        ) : (directory.data?.members.length ?? 0) === 0 ? (
          <p className="text-xs text-fg-muted">{t("people.emptyMembers")}</p>
        ) : (
          <ul className="divide-y divide-hairline rounded-xl border border-hairline bg-card">
            {directory.data?.members.map((member) => (
              <MemberRow key={member.user_id} member={member} roleLabel={t(ROLE_KEY[member.role] ?? "people.member")} />
            ))}
          </ul>
        )}
      </section>

      <section className="space-y-3">
        <h2 className="text-sm font-semibold text-fg">{t("people.invites")}</h2>
        {directory.isLoading ? (
          <Card className="overflow-hidden">
            <TableRowsSkeleton rows={2} withAvatar={false} />
          </Card>
        ) : (directory.data?.incoming.length ?? 0) === 0 ? (
          <p className="text-xs text-fg-muted">{t("people.emptyInvites")}</p>
        ) : (
          <ul className="space-y-2">
            {directory.data?.incoming.map((invite) => (
              <li key={invite.invite_id} className="rounded-xl border border-hairline bg-card px-3 py-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="text-sm font-medium text-fg">{t("people.from", { workspace: invite.workspace })}</p>
                    <p className="mt-0.5 text-[11px] text-fg-muted">
                      {t(ROLE_KEY[invite.role] ?? "people.member")}
                      {invite.inviter ? ` · ${t("people.inviter", { name: invite.inviter })}` : ""}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <Button
                      type="button"
                      size="sm"
                      variant="primary"
                      disabled={respond.isPending}
                      onClick={() => respond.mutate({ invite, accept: true })}
                    >
                      {t("people.accept")}
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={respond.isPending}
                      onClick={() => setOpenDecline(openDecline === invite.invite_id ? null : invite.invite_id)}
                    >
                      {t("people.decline")}
                    </Button>
                  </div>
                </div>
                {openDecline === invite.invite_id && (
                  <div className="mt-3 flex flex-col gap-2 sm:flex-row">
                    <input
                      value={reasons[invite.invite_id] ?? ""}
                      onChange={(e) => setReasons((prev) => ({ ...prev, [invite.invite_id]: e.target.value }))}
                      placeholder={t("people.reason")}
                      maxLength={280}
                      className="h-9 flex-1 rounded-lg border border-hairline bg-canvas px-2 text-xs text-fg"
                    />
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={respond.isPending}
                      onClick={() => respond.mutate({ invite, accept: false })}
                    >
                      {t("people.decline")}
                    </Button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      {canInvite && <InviteLinksPanel />}
    </div>
  );
}

function MemberRow({ member, roleLabel }: { member: PeopleMember; roleLabel: string }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const label = member.username || member.email;
  const detail = [member.title, member.bio].filter(Boolean).join(" · ");
  return (
    <li className="px-3 py-2.5">
      <div className="flex items-center gap-3">
        <Avatar name={label} url={member.avatar_url} color={member.avatar_color} />
        <button type="button" className="min-w-0 flex-1 text-left" onClick={() => setOpen((value) => !value)}>
          <p className="truncate text-sm text-fg">{label}</p>
          <p className="truncate text-[11px] text-fg-muted">
            {member.email || t("people.privateProfile")}
          </p>
        </button>
        <span className="text-[11px] text-fg-muted">{roleLabel}</span>
      </div>
      {open && detail && <p className="mt-2 pl-11 text-[12px] leading-relaxed text-fg-secondary">{detail}</p>}
    </li>
  );
}

function Avatar({ name, url, color }: { name: string; url?: string; color?: string }) {
  if (url) return <img src={url} alt="" className="h-8 w-8 rounded-full object-cover" />;
  return (
    <span
      className="flex h-8 w-8 items-center justify-center rounded-full text-xs font-medium text-white"
      style={{ background: color || "#18181b" }}
    >
      {(name || "?").slice(0, 1).toUpperCase()}
    </span>
  );
}
