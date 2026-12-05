import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Camera,
  Check,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  Save,
  ShieldCheck,
  Trash2,
  User,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import { OfficialMark } from "@/components/auth/OfficialMarks";
import { Badge, Button, Input } from "@/components/ui/primitives";
import { passkeySupported, registerPasskey } from "@/lib/passkey";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";

const AVATAR_SWATCHES = [
  "#18181b",
  "#1d4ed8",
  "#0f766e",
  "#6d28d9",
  "#be123c",
  "#b45309",
  "#0369a1",
  "#3f6212",
];

export function ProfileTab() {
  const { t } = useI18n();
  const {
    currentUser,
    activeTenant,
    minPasswordLength,
    refresh: refreshAuth,
  } = useAuthStore();

  const providers = useQuery({ queryKey: ["auth-providers"], queryFn: () => api.getAuthProviders() });
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [searchParams] = useSearchParams();
  const announced = useRef("");

  const [username, setUsername] = useState("");
  const [title, setTitle] = useState("");
  const [bio, setBio] = useState("");
  const [avatarColor, setAvatarColor] = useState("#18181b");
  const [profilePublic, setProfilePublic] = useState(false);
  const [peopleBusy, setPeopleBusy] = useState(false);

  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [revokeOthers, setRevokeOthers] = useState(false);
  const [showPw, setShowPw] = useState(false);

  useEffect(() => {
    const marker = `${searchParams.get("oauth_error") || ""}|${searchParams.get("linked") || ""}`;
    if (!marker.replace("|", "") || announced.current === marker) return;
    announced.current = marker;
    const err = searchParams.get("oauth_error");
    const linked = searchParams.get("linked");
    if (err) toast.error(err);
    if (linked) {
      void refreshAuth();
      toast.success(t("profile.connected"));
    }
  }, [refreshAuth, searchParams, t]);

  useEffect(() => {
    if (!currentUser) return;
    setUsername(currentUser.username || "");
    setTitle(currentUser.title || "");
    setBio(currentUser.bio || "");
    setAvatarColor(currentUser.avatar_color || "#18181b");
    setProfilePublic(currentUser.profile_visibility === "public");
  }, [currentUser]);

  const updateProfileMutation = useMutation({
    mutationFn: (payload: {
      username?: string;
      title?: string;
      bio?: string;
      avatar_color?: string;
      avatar_url?: string;
      profile_visibility?: "public" | "private";
    }) => api.updateProfile(payload),
    onSuccess: async () => {
      await refreshAuth();
      toast.success(t("profile.savedToast"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const uploadAvatarMutation = useMutation({
    mutationFn: (file: File) => api.uploadAvatar(file),
    onSuccess: async () => {
      await refreshAuth();
      toast.success(t("profile.avatarUpdated"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const changePasswordMutation = useMutation({
    mutationFn: () =>
      api.changePassword({
        current_password: currentPassword,
        new_password: newPassword,
        revoke_other_sessions: revokeOthers,
      }),
    onSuccess: (res) => {
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setRevokeOthers(false);
      toast.success(
        res.revoked_sessions > 0
          ? t("profile.passwordChangedRevoked", { count: res.revoked_sessions })
          : t("profile.passwordChanged"),
      );
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const oauthRows = [
    ...(providers.data?.github
      ? [{ id: "github", name: "GitHub", mark: "github" as const, hasIcon: false }]
      : []),
    ...(providers.data?.google
      ? [{ id: "google", name: "Google", mark: "google" as const, hasIcon: false }]
      : []),
    ...(providers.data?.custom ?? []).map((item) => ({
      id: item.id,
      name: item.name,
      mark: undefined,
      hasIcon: Boolean(item.has_icon),
    })),
  ];

  if (!currentUser) {
    return (
      <div className="rounded-xl border border-dashed border-hairline px-6 py-10 text-center text-xs text-fg-muted">
        {t("profile.notSignedIn")}
      </div>
    );
  }

  const effectiveRole = currentUser.effective_role ?? currentUser.role;
  const profileDirty =
    username.trim() !== currentUser.username ||
    title.trim() !== (currentUser.title || "") ||
    bio.trim() !== (currentUser.bio || "") ||
    avatarColor !== (currentUser.avatar_color || "#18181b") ||
    profilePublic !== (currentUser.profile_visibility === "public");

  return (
    <div className="flex flex-col gap-6 divide-y divide-hairline">
      {/* Section 1: Identity & Avatar */}
      <section className="space-y-5">
        <div>
          <h2 className="text-sm font-semibold text-fg flex items-center gap-1.5">
            <User className="h-4 w-4 text-fg-muted" />
            {t("profile.title")}
          </h2>
          <p className="mt-0.5 text-xs text-fg-muted">{t("profile.subtitle")}</p>
        </div>

        {/* Avatar Editor */}
        <div className="flex flex-wrap items-center gap-5 rounded-xl border border-hairline bg-sidebar/30 p-4">
          <div className="relative">
            {currentUser.avatar_url ? (
              <img
                src={currentUser.avatar_url}
                alt={currentUser.username}
                className="h-16 w-16 rounded-full border border-hairline-strong object-cover shadow-xs"
              />
            ) : (
              <div
                className="flex h-16 w-16 items-center justify-center rounded-full text-lg font-semibold text-white shadow-xs"
                style={{ backgroundColor: avatarColor }}
              >
                {username.trim().slice(0, 2).toUpperCase() || "U"}
              </div>
            )}
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={uploadAvatarMutation.isPending}
              title={t("profile.uploadAvatar")}
              className="absolute -bottom-1 -right-1 flex h-7 w-7 items-center justify-center rounded-full border border-hairline-strong bg-card text-fg shadow-sm hover:bg-muted transition-colors cursor-pointer"
            >
              {uploadAvatarMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Camera className="h-3.5 w-3.5" />
              )}
            </button>
            <input
              ref={fileInputRef}
              type="file"
              accept="image/png,image/jpeg,image/webp,image/gif"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) uploadAvatarMutation.mutate(f);
                e.target.value = "";
              }}
            />
          </div>

          <div className="flex-1 min-w-0 space-y-2.5">
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={uploadAvatarMutation.isPending}
                onClick={() => fileInputRef.current?.click()}
              >
                <Camera className="h-3.5 w-3.5" />
                {t("profile.uploadAvatar")}
              </Button>
              {currentUser.avatar_url && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={updateProfileMutation.isPending}
                  onClick={() => updateProfileMutation.mutate({ avatar_url: "" })}
                >
                  <Trash2 className="h-3.5 w-3.5 text-delta-danger" />
                  {t("profile.removeAvatar")}
                </Button>
              )}
              <span className="text-[11px] text-fg-muted">{t("profile.avatarHint")}</span>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <span className="text-[11px] text-fg-muted">{t("profile.avatarColor")}</span>
              <div className="flex flex-wrap items-center gap-1.5">
                {AVATAR_SWATCHES.map((hex) => (
                  <button
                    key={hex}
                    type="button"
                    aria-label={hex}
                    onClick={() => setAvatarColor(hex)}
                    style={{ backgroundColor: hex }}
                    className={cn(
                      "flex h-6 w-6 sm:h-5 sm:w-5 items-center justify-center rounded-full transition-transform cursor-pointer",
                      avatarColor === hex
                        ? "ring-2 ring-fg ring-offset-2 ring-offset-canvas scale-110"
                        : "opacity-80 hover:opacity-100",
                    )}
                  >
                    {avatarColor === hex && <Check className="h-3 w-3 text-white" />}
                  </button>
                ))}
              </div>
            </div>
          </div>
        </div>

        {/* Profile Form */}
        <form
          className="space-y-4 max-w-2xl"
          onSubmit={(e) => {
            e.preventDefault();
            if (username.trim().length < 2) {
              toast.error(t("profile.usernameTooShort"));
              return;
            }
            updateProfileMutation.mutate({
              username: username.trim(),
              title: title.trim(),
              bio: bio.trim(),
              avatar_color: avatarColor,
              profile_visibility: profilePublic ? "public" : "private",
            });
          }}
        >
          <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-fg-secondary">
                {t("auth.username")}
              </label>
              <Input
                required
                minLength={2}
                maxLength={48}
                value={username}
                onChange={(e) => setUsername(e.target.value)}
              />
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-fg-secondary">
                {t("profile.jobTitle")}
              </label>
              <Input
                maxLength={64}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder={t("profile.jobTitlePlaceholder")}
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <label className="text-xs font-medium text-fg-secondary">{t("auth.email")}</label>
            <Input value={currentUser.email} disabled className="opacity-70" />
          </div>

          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <label className="text-xs font-medium text-fg-secondary">{t("profile.bio")}</label>
              <span className="font-mono text-[10.5px] text-fg-muted">{bio.length}/280</span>
            </div>
            <textarea
              rows={3}
              maxLength={280}
              value={bio}
              onChange={(e) => setBio(e.target.value)}
              placeholder={t("profile.bioPlaceholder")}
              className="w-full rounded-md border border-hairline bg-canvas px-3 py-2 text-[13px] text-fg placeholder:text-fg-muted focus:border-hairline-strong focus:outline-none focus:ring-2 focus:ring-fg/10 resize-none"
            />
          </div>

          <label className="flex items-start gap-2 text-xs text-fg-secondary">
            <input
              type="checkbox"
              checked={profilePublic}
              onChange={(e) => setProfilePublic(e.target.checked)}
              className="mt-0.5 h-3.5 w-3.5 rounded accent-fg"
            />
            <span>
              <span className="font-medium text-fg">{t("profile.visibility")}</span>
              <span className="mt-0.5 block text-[11px] leading-relaxed text-fg-muted">
                {t("profile.visibilityHint")}
              </span>
            </span>
          </label>

          <label className="flex items-start gap-2 text-xs text-fg-secondary">
            <input
              type="checkbox"
              checked={currentUser.people_enabled !== false}
              disabled={peopleBusy}
              onChange={(event) => {
                const next = event.target.checked;
                setPeopleBusy(true);
                api
                  .updateProfile({ people_enabled: next })
                  .then(() => refreshAuth())
                  .catch((err: Error) => toast.error(err.message))
                  .finally(() => setPeopleBusy(false));
              }}
              className="mt-0.5 h-3.5 w-3.5 rounded accent-fg"
            />
            <span>
              <span className="font-medium text-fg">{t("profile.peopleEnabled")}</span>
              <span className="mt-0.5 block text-[11px] leading-relaxed text-fg-muted">
                {t("profile.peopleEnabledHint")}
              </span>
            </span>
          </label>

          <div className="flex items-center gap-2 pt-1">
            <Button
              type="submit"
              variant="primary"
              size="sm"
              disabled={!profileDirty || updateProfileMutation.isPending}
            >
              {updateProfileMutation.isPending ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Save className="h-3.5 w-3.5" />
              )}
              {t("profile.saveBtn")}
            </Button>
          </div>
        </form>
      </section>

      {/* Section 2: Password Security */}
      <section className="pt-6 space-y-4">
        <div>
          <h2 className="text-sm font-semibold text-fg flex items-center gap-1.5">
            <KeyRound className="h-4 w-4 text-fg-muted" />
            {t("profile.passwordTitle")}
          </h2>
          <p className="mt-0.5 text-xs text-fg-muted">{t("profile.passwordSub")}</p>
        </div>

        <form
          className="space-y-3.5 max-w-md"
          onSubmit={(e) => {
            e.preventDefault();
            if (newPassword.length < minPasswordLength) {
              toast.error(t("auth.passwordTooShort", { min: minPasswordLength }));
              return;
            }
            if (newPassword !== confirmPassword) {
              toast.error(t("auth.passwordMismatch"));
              return;
            }
            changePasswordMutation.mutate();
          }}
        >
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-fg-secondary">
              {t("profile.currentPassword")}
            </label>
            <div className="relative">
              <Input
                required
                type={showPw ? "text" : "password"}
                autoComplete="current-password"
                value={currentPassword}
                onChange={(e) => setCurrentPassword(e.target.value)}
                className="pr-9"
              />
              <button
                type="button"
                aria-label={showPw ? "Hide password" : "Show password"}
                onClick={() => setShowPw((v) => !v)}
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-fg-muted hover:text-fg cursor-pointer"
              >
                {showPw ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-fg-secondary">
                {t("profile.newPassword")}
              </label>
              <Input
                required
                minLength={minPasswordLength}
                type={showPw ? "text" : "password"}
                autoComplete="new-password"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-fg-secondary">
                {t("auth.confirmPassword")}
              </label>
              <Input
                required
                minLength={minPasswordLength}
                type={showPw ? "text" : "password"}
                autoComplete="new-password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
              />
            </div>
          </div>

          <label className="inline-flex items-center gap-2 text-xs text-fg-secondary cursor-pointer select-none">
            <input
              type="checkbox"
              checked={revokeOthers}
              onChange={(e) => setRevokeOthers(e.target.checked)}
              className="h-3.5 w-3.5 rounded accent-fg"
            />
            <span>{t("profile.revokeOtherSessions")}</span>
          </label>

          <div>
            <Button
              type="submit"
              variant="secondary"
              size="sm"
              disabled={!currentPassword || !newPassword || changePasswordMutation.isPending}
            >
              {changePasswordMutation.isPending && (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              )}
              {t("profile.updatePasswordBtn")}
            </Button>
          </div>
        </form>
      </section>

      <section className="space-y-4 pt-6">
        <div>
          <h2 className="text-sm font-semibold text-fg flex items-center gap-1.5">
            <ShieldCheck className="h-4 w-4 text-fg-muted" />
            {t("profile.signInMethods")}
          </h2>
          <p className="mt-0.5 text-xs text-fg-muted">{t("profile.signInMethodsSub")}</p>
        </div>
        {oauthRows.length > 0 && (
          <div className="space-y-2">
            {oauthRows.map((provider) => {
              const linked = (currentUser.oauth_accounts ?? []).find(
                (item) => item.provider === provider.id,
              );
              return (
                <div
                  key={provider.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-hairline bg-sidebar/30 px-3 py-2.5"
                >
                  <div className="flex items-center gap-2 text-sm text-fg">
                    {provider.mark ? (
                      <OfficialMark name={provider.mark} className="h-5 w-5" />
                    ) : provider.hasIcon ? (
                      <img
                        src={`/api/v1/auth/oauth/${provider.id}/icon`}
                        alt=""
                        className="h-5 w-5 rounded-sm object-cover"
                      />
                    ) : (
                      <span className="flex h-5 w-5 items-center justify-center rounded-sm bg-sidebar text-[10px] text-fg-muted">
                        {provider.name.slice(0, 1)}
                      </span>
                    )}
                    <span className="font-medium">{provider.name}</span>
                    <span className="text-[11px] text-fg-muted">
                      {linked ? linked.email || t("profile.connected") : t("profile.notConnected")}
                    </span>
                  </div>
                  {linked ? (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() =>
                        api
                          .unlinkOauth(provider.id)
                          .then(() => refreshAuth())
                          .then(() => toast.success(t("profile.unbound")))
                          .catch((err: Error) => toast.error(err.message))
                      }
                    >
                      {t("profile.unbind")}
                    </Button>
                  ) : (
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      onClick={() => {
                        window.location.href = `/api/v1/auth/oauth/${provider.id}/start?mode=bind`;
                      }}
                    >
                      {t("profile.bind")}
                    </Button>
                  )}
                </div>
              );
            })}
          </div>
        )}
        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-fg-secondary">{t("profile.passkeyTitle")}</span>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={!passkeySupported()}
              onClick={() => {
                void registerPasskey("Passkey")
                  .then(() => refreshAuth())
                  .then(() => toast.success(t("profile.passkeyAdded")))
                  .catch((err: Error) => toast.error(err.message));
              }}
            >
              {t("profile.addPasskey")}
            </Button>
          </div>
          {(currentUser.passkeys ?? []).length === 0 ? (
            <p className="text-[11px] text-fg-muted">{t("profile.noPasskeys")}</p>
          ) : (
            (currentUser.passkeys ?? []).map((item) => (
              <div
                key={item.credential_id}
                className="flex items-center justify-between rounded-xl border border-hairline px-3 py-2"
              >
                <span className="flex items-center gap-2 text-xs text-fg">
                  <OfficialMark name="passkey" />
                  {item.name}
                </span>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() =>
                    api
                      .deletePasskey(item.credential_id)
                      .then(() => refreshAuth())
                      .catch((err: Error) => toast.error(err.message))
                  }
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </Button>
              </div>
            ))
          )}
        </div>
      </section>

      {/* Section 3: Current Role & Workspace Permissions Summary */}
      <section className="pt-6 space-y-3">
        <div>
          <h2 className="text-sm font-semibold text-fg flex items-center gap-1.5">
            <ShieldCheck className="h-4 w-4 text-fg-muted" />
            {t("profile.accessTitle")}
          </h2>
          <p className="mt-0.5 text-xs text-fg-muted">{t("profile.accessSub")}</p>
        </div>

        <div className="rounded-xl border border-hairline bg-sidebar/30 p-4 space-y-3">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="text-fg-muted">{t("profile.currentWorkspace")}:</span>
            <Badge className="font-medium text-fg">{activeTenant?.name ?? "default"}</Badge>
            <span className="text-fg-muted">{t("profile.effectiveRole")}:</span>
            <Badge className="border-delta-shifted/30 bg-delta-shifted/10 font-mono uppercase text-delta-shifted">
              {effectiveRole}
            </Badge>
          </div>

          <div className="flex flex-wrap gap-1.5">
            {(currentUser.permissions ?? []).map((perm) => (
              <Badge key={perm} className="font-mono text-[10.5px]">
                {perm}
              </Badge>
            ))}
          </div>
        </div>
      </section>
    </div>
  );
}
