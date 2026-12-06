import {
  ArrowRight,
  Eye,
  EyeOff,
  Globe,
  Loader2,
  Lock,
  Monitor,
  Moon,
  ShieldCheck,
  Sparkles,
  Sun,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { ApiError, api } from "@/api/client";
import type { AuthProviders } from "@/api/types";
import { OfficialMark } from "@/components/auth/OfficialMarks";
import { AsciiPrismCanvas } from "@/components/landing/AsciiPrismCanvas";
import { OfflineBanner } from "@/components/layout/PwaManager";
import { BrandLogo } from "@/components/ui/BrandLogo";
import { Button, Dialog, DialogContent, DialogHeader, DialogTitle, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { TERMS_VERSION } from "@/lib/legal";
import { loginWithPasskey } from "@/lib/passkey";
import { useAuthStore } from "@/stores/authStore";
import { useWorkspaceStore, type ThemePreference } from "@/stores/workspaceStore";

export function LandingPage() {
  const navigate = useNavigate();
  const { locale, setLocale, t } = useI18n();
  const { theme, setTheme } = useWorkspaceStore();
  const {
    loaded,
    initialized,
    allowOpenSignup,
    defaultSignupRole,
    minPasswordLength,
    allowedEmailDomains,
    allowWorkspaceCreation,
    currentUser,
    refresh,
  } = useAuthStore();

  const [email, setEmail] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [tenantName, setTenantName] = useState("");
  const [rememberMe, setRememberMe] = useState(true);
  const [showPassword, setShowPassword] = useState(false);
  const [bootstrapToken, setBootstrapToken] = useState("");
  const [agree, setAgree] = useState(false);
  const [needsRegistration, setNeedsRegistration] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [verifyNotice, setVerifyNotice] = useState("");
  const [verifyCooldown, setVerifyCooldown] = useState(0);
  const [inviteToken, setInviteToken] = useState("");
  const [providers, setProviders] = useState<AuthProviders>({
    github: false,
    google: false,
    passkey: true,
    email_verification: false,
    password_reset: false,
    custom: [],
  });
  const [forgotOpen, setForgotOpen] = useState(false);
  const [resetAccount, setResetAccount] = useState("");
  const [resetCode, setResetCode] = useState("");
  const [resetPassword, setResetPassword] = useState("");
  const [resetSent, setResetSent] = useState(false);
  const [resetCooldown, setResetCooldown] = useState(0);
  const [resetBusy, setResetBusy] = useState(false);
  const [searchParams] = useSearchParams();
  const nextParam = searchParams.get("next") || "";
  const joinToken =
    searchParams.get("join") ||
    new URLSearchParams(nextParam.includes("?") ? nextParam.slice(nextParam.indexOf("?") + 1) : "").get("join") ||
    "";
  const handledQuery = useRef("");

  const goNext = () => {
    const next = searchParams.get("next");
    const dest = next && next.startsWith("/") && !next.startsWith("//") ? next : "/overview";
    navigate(dest, { replace: true });
  };

  useEffect(() => {
    void refresh();
    void api.getAuthProviders().then(setProviders).catch(() => undefined);
  }, [refresh]);

  useEffect(() => {
    if (resetCooldown <= 0) return;
    const timer = window.setTimeout(() => setResetCooldown((value) => value - 1), 1000);
    return () => window.clearTimeout(timer);
  }, [resetCooldown]);

  useEffect(() => {
    if (verifyCooldown <= 0) return;
    const timer = window.setTimeout(() => setVerifyCooldown((value) => value - 1), 1000);
    return () => window.clearTimeout(timer);
  }, [verifyCooldown]);

  useEffect(() => {
    const oauthError = searchParams.get("oauth_error");
    const verify = searchParams.get("verify");
    const invite = searchParams.get("invite");
    const marker = `${oauthError || ""}|${verify || ""}|${invite || ""}`;
    if (!marker.replace(/\|/g, "") || handledQuery.current === marker) return;
    handledQuery.current = marker;
    if (oauthError) toast.error(oauthError);
    if (verify) {
      void api
        .verifyEmail(verify)
        .then(async () => {
          await refresh();
          toast.success(t("auth.verifySuccess"));
          goNext();
        })
        .catch((err: Error) => toast.error(err.message));
    }
    if (invite) {
      void api
        .previewInvite(invite)
        .then((preview) => {
          setInviteToken(invite);
          setEmail(preview.email);
        })
        .catch((err: Error) => toast.error(err.message));
    }
  }, [navigate, refresh, searchParams, t]);

  // If workspace is not yet initialized, force admin bootstrap mode
  const isBootstrap = loaded && !initialized;
  const canRegister = allowOpenSignup || Boolean(inviteToken) || Boolean(joinToken);

  if (loaded && currentUser) {
    const dest = nextParam.startsWith("/") && !nextParam.startsWith("//") ? nextParam : "/overview";
    return <Navigate to={dest} replace />;
  }

  const cycleTheme = () => {
    const order: ThemePreference[] = ["system", "light", "dark"];
    setTheme(order[(order.indexOf(theme) + 1) % order.length]);
  };

  const ThemeIcon = theme === "light" ? Sun : theme === "dark" ? Moon : Monitor;

  const startRegistration = () => {
    setNeedsRegistration(true);
    setAgree(false);
    setUsername((previous) => {
      if (previous.trim()) return previous;
      const local = email.split("@")[0] || "user";
      return local.replace(/[^\w.-]+/g, "").slice(0, 48) || "user";
    });
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!email.trim() || !password) {
      toast.error(t("auth.emailFirst"));
      return;
    }
    if (isBootstrap) {
      if (!agree) {
        toast.error(t("auth.mustAcceptTerms"));
        return;
      }
      if (password.length < minPasswordLength) {
        toast.error(t("auth.passwordTooShort", { min: minPasswordLength }));
        return;
      }
      setSubmitting(true);
      try {
        const res = await api.register(
          {
            email: email.trim(),
            username: username.trim(),
            password,
            tenant_name: tenantName.trim(),
            accept_terms: true,
            terms_version: TERMS_VERSION,
          },
          bootstrapToken.trim() || undefined,
        );
        if (res.verification_required) {
          setVerifyNotice(email.trim());
          setVerifyCooldown(60);
          toast.success(t("auth.verifySent"));
          return;
        }
        try {
          localStorage.setItem(`deltarag-tour-pending-${res.user.user_id}`, "1");
        } catch {
          // ignore storage errors
        }
        await refresh();
        toast.success(t("auth.registerSuccess", { name: res.user.username, role: res.user.role }));
        goNext();
      } catch (err) {
        toast.error(err instanceof Error ? err.message : String(err));
      } finally {
        setSubmitting(false);
      }
      return;
    }

    if (needsRegistration && !agree) {
      toast.error(t("auth.mustAcceptTerms"));
      return;
    }
    if (needsRegistration && password.length < minPasswordLength) {
      toast.error(t("auth.passwordTooShort", { min: minPasswordLength }));
      return;
    }

    setSubmitting(true);
    try {
      const credentials = {
        email: email.trim(),
        password,
        remember_me: rememberMe,
      };
      const res = needsRegistration
        ? await api.loginOrRegister({
            ...credentials,
            username: username.trim(),
            tenant_name: allowWorkspaceCreation ? tenantName.trim() : "",
            invite_token: inviteToken,
            join_token: joinToken,
            accept_terms: true,
            terms_version: TERMS_VERSION,
          })
        : { ...await api.login(credentials), created: false, verification_required: false };
      if (res.verification_required) {
        setVerifyNotice(email.trim());
        setVerifyCooldown(60);
        toast.success(t("auth.verifySent"));
        return;
      }
      if (res.created) {
        try {
          localStorage.setItem(`deltarag-tour-pending-${res.user.user_id}`, "1");
        } catch {
          // ignore storage errors
        }
      }
      await refresh();
      toast.success(
        res.created
          ? t("auth.registerSuccess", { name: res.user.username, role: res.user.role })
          : t("auth.loginSuccess", { name: res.user.username }),
      );
      goNext();
    } catch (err) {
      if (!needsRegistration && err instanceof ApiError && err.status === 401) {
        toast.error(t("auth.invalidCredentials"));
        return;
      }
      toast.error(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  const oauthChoices: {
    id: string;
    label: string;
    mark?: "github" | "google";
    iconUrl?: string;
  }[] = [
    ...(providers.github ? [{ id: "github", label: "GitHub", mark: "github" as const }] : []),
    ...(providers.google ? [{ id: "google", label: "Google", mark: "google" as const }] : []),
    ...(providers.custom ?? []).map((item) => ({
      id: item.id,
      label: item.name,
      iconUrl: item.has_icon ? `/api/v1/auth/oauth/${item.id}/icon` : undefined,
    })),
  ];

  const startOauth = (provider: string) => {
    const params = new URLSearchParams({ mode: "login" });
    if (agree) {
      params.set("terms", "1");
      params.set("terms_version", TERMS_VERSION);
    }
    if (inviteToken) params.set("invite", inviteToken);
    if (joinToken) params.set("join", joinToken);
    const target = `/api/v1/auth/oauth/${encodeURIComponent(provider)}/start?${params.toString()}`;
    window.location.href = target;
  };

  const consentBox = (
    <label className="flex cursor-pointer select-none items-start gap-2 text-[11.5px] leading-relaxed text-fg-muted">
      <input
        type="checkbox"
        checked={agree}
        onChange={(event) => setAgree(event.target.checked)}
        className="mt-0.5 h-3.5 w-3.5 shrink-0 rounded accent-fg"
      />
      <span>
        {t("auth.termsAgree")}{" "}
        <a
          href="/legal/terms"
          target="_blank"
          rel="noreferrer"
          onClick={(event) => event.stopPropagation()}
          className="font-medium text-fg underline decoration-hairline-strong underline-offset-2 hover:decoration-fg"
        >
          {t("auth.termsOfService")}
        </a>{" "}
        {t("auth.termsAnd")}{" "}
        <a
          href="/legal/privacy"
          target="_blank"
          rel="noreferrer"
          onClick={(event) => event.stopPropagation()}
          className="font-medium text-fg underline decoration-hairline-strong underline-offset-2 hover:decoration-fg"
        >
          {t("auth.privacyPolicy")}
        </a>
      </span>
    </label>
  );

  return (
    <div className="flex min-h-dvh w-full flex-col bg-canvas text-fg">
      <OfflineBanner />
      <div className="grid w-full flex-1 grid-cols-1 lg:grid-cols-[1.06fr_1fr]">
        {/* ==================== LEFT: Adaptive Light/Dark Prism Showcase ==================== */}
        <aside className="relative hidden flex-col justify-between overflow-hidden border-r border-hairline bg-gradient-to-br from-[#f8fafd] via-[#f1f5fb] to-[#e9effa] px-8 py-7 text-fg dark:border-white/[0.08] dark:from-[#080a0f] dark:via-[#06070a] dark:to-[#0b0e16] dark:text-neutral-100 lg:flex xl:px-10">
          {/* Subtle Ambient Spectrum Glow */}
          <div className="pointer-events-none absolute inset-0 overflow-hidden">
            <div
              className="absolute -top-32 left-1/2 h-[440px] w-[720px] -translate-x-1/2 rounded-full opacity-[0.14] blur-[120px] dark:opacity-[0.18]"
              style={{
                background:
                  "conic-gradient(from 90deg at 50% 50%, #ef4444, #f59e0b, #10b981, #3b82f6, #8b5cf6, #ef4444)",
              }}
            />
            <div
              className="absolute inset-0 opacity-[0.04] dark:opacity-[0.03]"
              style={{
                backgroundImage:
                  "linear-gradient(to right, currentColor 1px, transparent 1px), linear-gradient(to bottom, currentColor 1px, transparent 1px)",
                backgroundSize: "44px 44px",
              }}
            />
          </div>

          {/* Top Brand Mark */}
          <div className="relative z-10 flex items-center gap-2.5">
            <BrandLogo className="h-7 w-7" />
            <span className="text-[15px] font-semibold tracking-tight text-fg dark:text-white">
              DeltaRAG
            </span>
            <span className="rounded-full border border-hairline-strong bg-card/80 px-2 py-0.5 font-mono text-[10px] text-fg-muted dark:border-white/12 dark:bg-white/[0.05] dark:text-neutral-400">
              v0.2
            </span>
          </div>

          {/* Centerpiece: Live Interactive ASCII Optical Prism & Spectral Dispersion */}
          <div className="relative z-10 mx-auto flex w-full flex-1 flex-col justify-center gap-7 py-5">
            <AsciiPrismCanvas className="-mb-10 self-center !w-[calc(100%+4rem)] max-w-[960px] xl:!w-[calc(100%+5rem)]" />

            <div className="mx-auto max-w-md space-y-2.5 text-center">
              <h2 className="text-xl font-semibold tracking-tight text-fg dark:text-white">
                {t("auth.showcaseTagline")}
              </h2>
              <p className="text-xs leading-relaxed text-fg-secondary dark:text-neutral-400">
                {t("auth.showcaseSub")}
              </p>
            </div>

            <div className="mx-auto grid w-full max-w-[460px] grid-cols-3 gap-2.5">
              {[
                { value: "89.71%", label: "BEIR SciFact" },
                { value: "89.52%", label: "ViDoRe Vision" },
                { value: "93.33%", label: t("landing.statReuse") },
              ].map((item) => (
                <div
                  key={item.label}
                  className="rounded-xl border border-hairline bg-card/75 px-3 py-2.5 text-center shadow-2xs backdrop-blur-xs dark:border-white/[0.08] dark:bg-white/[0.025] dark:shadow-none"
                >
                  <div className="font-mono text-sm font-semibold text-fg dark:text-white">
                    {item.value}
                  </div>
                  <div className="mt-0.5 text-[10.5px] text-fg-muted dark:text-neutral-400">
                    {item.label}
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* Footer Caption */}
          <div className="relative z-10 flex items-center justify-between text-[11px] text-fg-muted dark:text-neutral-500">
            <span>DeltaRAG Studio · Multi-Tenant RBAC</span>
            <span className="font-mono">0 LLM Indexing Tokens</span>
          </div>
        </aside>

        {/* ==================== RIGHT: Clean SaaS Unified Auth Panel ==================== */}
        <main className="relative flex flex-col justify-between px-4 pb-[max(1rem,env(safe-area-inset-bottom))] pt-[max(1rem,env(safe-area-inset-top))] sm:px-10 sm:py-6">
          {/* Top Utility Controls */}
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 lg:invisible">
              <BrandLogo className="h-6 w-6" />
              <span className="text-sm font-semibold tracking-tight text-fg">DeltaRAG</span>
              <span className="rounded-full border border-hairline bg-sidebar px-1.5 py-0.2 font-mono text-[9.5px] text-fg-muted">
                v0.2
              </span>
            </div>

            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => setLocale(locale === "zh" ? "en" : "zh")}
                className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-lg border border-hairline bg-card px-2.5 text-xs text-fg-secondary transition-colors hover:bg-muted hover:text-fg sm:h-8"
              >
                <Globe className="h-3.5 w-3.5" />
                <span>{locale === "zh" ? "中文" : "EN"}</span>
              </button>
              <button
                type="button"
                onClick={cycleTheme}
                aria-label={`Theme: ${theme}`}
                title={`Theme: ${theme}`}
                className="inline-flex h-9 w-9 cursor-pointer items-center justify-center rounded-lg border border-hairline bg-card text-fg-secondary transition-colors hover:bg-muted hover:text-fg sm:h-8 sm:w-8"
              >
                <ThemeIcon className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          {/* Centered Auth Form */}
          <div className="mx-auto my-auto w-full max-w-[380px] py-6 sm:py-10">
            {!loaded ? (
              <div className="flex flex-col items-center justify-center gap-3 py-16 text-fg-muted">
                <Loader2 className="h-5 w-5 animate-spin" />
                <span className="text-xs">{locale === "zh" ? "正在加载…" : "Loading…"}</span>
              </div>
            ) : (
              <div className="space-y-5">
                <div className="space-y-2">
                  {isBootstrap && (
                    <div className="inline-flex items-center gap-1.5 rounded-full border border-delta-reused/30 bg-delta-reused/10 px-2.5 py-0.5 text-[11px] font-medium text-delta-reused">
                      <ShieldCheck className="h-3.5 w-3.5" />
                      <span>{t("auth.bootstrapBadge")}</span>
                    </div>
                  )}
                  <h1 className="text-2xl font-semibold tracking-tight text-fg">
                    {isBootstrap
                      ? t("auth.bootstrapAdminTitle")
                      : needsRegistration
                        ? t("auth.registerTitle")
                        : t("auth.loginTitle")}
                  </h1>
                  <p className="text-[13px] leading-relaxed text-fg-muted">
                    {isBootstrap
                      ? t("auth.bootstrapAdminDesc")
                      : needsRegistration
                        ? t("auth.newAccountDesc")
                        : t("auth.loginDesc")}
                  </p>
                </div>

                <form onSubmit={handleSubmit} className="space-y-3.5">
                  {(needsRegistration || isBootstrap) && (
                    <div className="space-y-1.5">
                      <label htmlFor="auth-username" className="text-xs font-medium text-fg-secondary">
                        {isBootstrap ? t("auth.username") : t("auth.usernameShort")}
                      </label>
                      <Input
                        id="auth-username"
                        required
                        autoComplete="username"
                        value={username}
                        onChange={(e) => setUsername(e.target.value)}
                        placeholder={isBootstrap ? "admin" : "alice"}
                        className="h-10 bg-card"
                      />
                    </div>
                  )}

                  <div className="space-y-1.5">
                    <label htmlFor="auth-email" className="text-xs font-medium text-fg-secondary">{t("auth.email")}</label>
                    <Input
                      id="auth-email"
                      required
                      type="email"
                      autoComplete="email"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      placeholder="name@company.com"
                      className="h-10 bg-card"
                    />
                    {!isBootstrap && needsRegistration && allowedEmailDomains.length > 0 && (
                      <p className="text-[11px] text-fg-muted">
                        {t("auth.allowedDomainsHint", { domains: allowedEmailDomains.join(", ") })}
                      </p>
                    )}
                  </div>

                  <div className="space-y-1.5">
                    <label htmlFor="auth-password" className="text-xs font-medium text-fg-secondary">
                      {needsRegistration || isBootstrap
                        ? t("auth.password", { min: minPasswordLength })
                        : t("auth.passwordLabel")}
                    </label>
                    <div className="relative">
                      <Input
                        id="auth-password"
                        required
                        minLength={needsRegistration || isBootstrap ? minPasswordLength : 1}
                        type={showPassword ? "text" : "password"}
                        autoComplete={needsRegistration || isBootstrap ? "new-password" : "current-password"}
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                        placeholder="••••••••"
                        className="h-10 bg-card pr-9"
                      />
                      <button
                        type="button"
                        tabIndex={-1}
                        aria-label={showPassword ? "Hide password" : "Show password"}
                        onClick={() => setShowPassword((v) => !v)}
                        className="absolute right-1.5 top-1/2 -translate-y-1/2 cursor-pointer rounded-md p-1.5 text-fg-muted transition-colors hover:text-fg"
                      >
                        {showPassword ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                      </button>
                    </div>
                    {needsRegistration && password.length > 0 && password.length < minPasswordLength && (
                      <p className="text-[11px] text-delta-danger">
                        {t("auth.passwordTooShort", { min: minPasswordLength })}
                      </p>
                    )}
                  </div>

                  {isBootstrap && (
                    <div className="space-y-1.5">
                      <label className="text-xs font-medium text-fg-secondary">
                        {t("auth.workspaceName")}
                      </label>
                      <Input
                        value={tenantName}
                        onChange={(e) => setTenantName(e.target.value)}
                        placeholder={t("auth.workspacePlaceholder")}
                        className="h-10 bg-card"
                      />
                    </div>
                  )}

                  {isBootstrap && (
                    <label className="block space-y-1.5 text-xs font-medium text-fg-secondary">
                      <span>{t("auth.bootstrapToken")}</span>
                      <Input
                        type="password"
                        autoComplete="off"
                        value={bootstrapToken}
                        onChange={(event) => setBootstrapToken(event.target.value)}
                        className="h-10 bg-card"
                      />
                      <span className="block text-[11px] font-normal text-fg-muted">
                        {t("auth.bootstrapTokenHint")}
                      </span>
                    </label>
                  )}

                  {!isBootstrap && !needsRegistration && (
                    <div className="flex items-center justify-between gap-3 pt-0.5">
                      <label className="inline-flex cursor-pointer select-none items-center gap-2 text-xs text-fg-secondary">
                        <input
                          type="checkbox"
                          checked={rememberMe}
                          onChange={(e) => setRememberMe(e.target.checked)}
                          className="h-3.5 w-3.5 rounded accent-fg"
                        />
                        <span>{t("auth.rememberMe")}</span>
                      </label>
                      {providers.password_reset && (
                        <button
                          type="button"
                          className="cursor-pointer text-xs text-accent hover:underline"
                          onClick={() => setForgotOpen(true)}
                        >
                          {t("auth.forgot")}
                        </button>
                      )}
                    </div>
                  )}

                  {(isBootstrap || needsRegistration) && consentBox}

                  {needsRegistration && !isBootstrap && defaultSignupRole === "pending" && (
                    <div className="rounded-lg border border-delta-inserted/30 bg-delta-inserted/8 px-3 py-2 text-[11.5px] text-fg-secondary">
                      {t("auth.pendingApprovalNote")}
                    </div>
                  )}

                  <Button
                    type="submit"
                    variant="primary"
                    size="lg"
                    disabled={submitting}
                    className="h-10 w-full rounded-xl text-[13px]"
                  >
                    {submitting ? (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    ) : isBootstrap || needsRegistration ? (
                      <Sparkles className="h-4 w-4" />
                    ) : (
                      <Lock className="h-3.5 w-3.5" />
                    )}
                    <span>
                      {isBootstrap
                        ? t("auth.bootstrapBtn")
                        : needsRegistration
                          ? t("auth.creatingAccount")
                          : t("auth.signIn")}
                    </span>
                    {!submitting && <ArrowRight className="ml-0.5 h-3.5 w-3.5" />}
                  </Button>

                  {needsRegistration && (
                    <button
                      type="button"
                      disabled={submitting}
                      onClick={() => {
                        setNeedsRegistration(false);
                        setAgree(false);
                      }}
                      className="w-full cursor-pointer text-center text-[11.5px] text-fg-muted transition-colors hover:text-fg"
                    >
                      {t("auth.backToLogin")}
                    </button>
                  )}
                </form>

                {!isBootstrap && !needsRegistration && canRegister && (
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={startRegistration}
                    className="w-full cursor-pointer text-center text-xs font-medium text-accent hover:underline"
                  >
                    {t("auth.switchToRegister")}
                  </button>
                )}

                {!isBootstrap && !needsRegistration && oauthChoices.length > 0 && (
                  <div className="space-y-2">
                    <div className="flex items-center gap-3 text-[11px] text-fg-muted">
                      <span className="h-px flex-1 bg-hairline" />
                      <span>{t("auth.orWith")}</span>
                      <span className="h-px flex-1 bg-hairline" />
                    </div>
                    <div className="flex flex-wrap gap-2">
                      {oauthChoices.map((item) => (
                        <AltSignIn
                          key={item.id}
                          label={item.label}
                          mark={item.mark}
                          iconUrl={item.iconUrl}
                          onClick={() => startOauth(item.id)}
                        />
                      ))}
                      <AltSignIn
                        label={t("auth.passkey")}
                        mark="passkey"
                        onClick={() => {
                          void loginWithPasskey()
                            .then(() => refresh())
                            .then(() => goNext())
                            .catch((err: Error) => toast.error(err.message));
                        }}
                      />
                    </div>
                    {canRegister && (
                      <>
                        {consentBox}
                        <p className="text-[10.5px] text-fg-muted">{t("auth.oauthNeedsTerms")}</p>
                      </>
                    )}
                  </div>
                )}

                {verifyNotice && (
                  <div className="space-y-2 rounded-xl border border-hairline bg-card px-3 py-3 text-xs text-fg-secondary">
                    <p>{t("auth.verifySentDetail", { email: verifyNotice })}</p>
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      disabled={verifyCooldown > 0}
                      onClick={() =>
                        api
                          .resendVerification(verifyNotice)
                          .then(() => {
                            setVerifyCooldown(60);
                            toast.success(t("auth.verifySent"));
                          })
                          .catch((err: Error) => toast.error(err.message))
                      }
                    >
                      {verifyCooldown > 0
                        ? t("auth.forgotWait", { seconds: verifyCooldown })
                        : t("auth.resend")}
                    </Button>
                  </div>
                )}

                {!isBootstrap && !canRegister && !needsRegistration && (
                  <p className="rounded-lg border border-hairline bg-sidebar/50 px-3 py-2 text-center text-[11.5px] text-fg-muted">
                    {t("auth.inviteOnlyHint")}
                  </p>
                )}
              </div>
            )}
          </div>

          {/* Bottom Legal & Studio Footer */}
          <div className="flex flex-wrap items-center justify-center gap-x-2.5 gap-y-1 text-center text-[11px] text-fg-muted">
            <span>DeltaRAG · Incremental Multimodal RAG Studio</span>
            <span aria-hidden="true" className="opacity-45">·</span>
            <Link to="/legal/terms" className="transition-colors hover:text-fg">
              {t("legal.termsTitle")}
            </Link>
            <span aria-hidden="true" className="opacity-45">·</span>
            <Link to="/legal/privacy" className="transition-colors hover:text-fg">
              {t("legal.privacyTitle")}
            </Link>
            <span aria-hidden="true" className="opacity-45">·</span>
            <span>Apache-2.0</span>
          </div>
        </main>
      </div>

      <Dialog open={forgotOpen} onOpenChange={setForgotOpen}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>{t("auth.forgotTitle")}</DialogTitle>
          </DialogHeader>
          <p className="mb-3 text-xs text-fg-muted">{t("auth.forgotHint")}</p>
          <div className="space-y-3">
            <Input
              value={resetAccount}
              placeholder={t("auth.forgotAccount")}
              onChange={(e) => setResetAccount(e.target.value)}
            />
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={resetBusy || resetCooldown > 0 || resetAccount.trim().length < 2}
              onClick={() => {
                setResetBusy(true);
                void api
                  .sendPasswordReset(resetAccount.trim())
                  .then(() => {
                    setResetSent(true);
                    setResetCooldown(60);
                    toast.success(t("auth.forgotSent"));
                  })
                  .catch((err: Error) => toast.error(err.message))
                  .finally(() => setResetBusy(false));
              }}
            >
              {resetCooldown > 0 ? t("auth.forgotWait", { seconds: resetCooldown }) : t("auth.forgotSend")}
            </Button>
            {resetSent && (
              <>
                <Input
                  value={resetCode}
                  inputMode="numeric"
                  maxLength={6}
                  placeholder={t("auth.forgotCode")}
                  onChange={(e) => setResetCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
                />
                <Input
                  type="password"
                  value={resetPassword}
                  placeholder={t("auth.forgotNewPassword")}
                  onChange={(e) => setResetPassword(e.target.value)}
                />
                <div className="flex gap-2">
                  <Button
                    type="button"
                    variant="primary"
                    size="sm"
                    disabled={resetBusy || resetCode.length !== 6 || resetPassword.length < 6}
                    onClick={() => {
                      setResetBusy(true);
                      void api
                        .confirmPasswordReset({
                          account: resetAccount.trim(),
                          code: resetCode,
                          new_password: resetPassword,
                        })
                        .then(() => refresh())
                        .then(() => goNext())
                        .catch((err: Error) => toast.error(err.message))
                        .finally(() => setResetBusy(false));
                    }}
                  >
                    {t("auth.forgotUpdate")}
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={resetBusy || resetCode.length !== 6}
                    onClick={() => {
                      setResetBusy(true);
                      void api
                        .confirmPasswordReset({ account: resetAccount.trim(), code: resetCode })
                        .then(() => refresh())
                        .then(() => goNext())
                        .catch((err: Error) => toast.error(err.message))
                        .finally(() => setResetBusy(false));
                    }}
                  >
                    {t("auth.forgotSignIn")}
                  </Button>
                </div>
              </>
            )}
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function AltSignIn({
  label,
  mark,
  iconUrl,
  disabled,
  onClick,
}: {
  label: string;
  mark?: "github" | "google" | "passkey";
  iconUrl?: string;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className="flex h-10 min-w-[8.5rem] flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-xl border border-hairline bg-card px-3 text-xs font-medium text-fg transition-colors hover:border-hairline-strong hover:bg-elevated disabled:cursor-not-allowed disabled:opacity-40"
    >
      {iconUrl ? (
        <img src={iconUrl} alt="" className="h-4 w-4 rounded-sm object-cover" />
      ) : mark ? (
        <OfficialMark name={mark} />
      ) : null}
      <span className="truncate">{label}</span>
    </button>
  );
}
