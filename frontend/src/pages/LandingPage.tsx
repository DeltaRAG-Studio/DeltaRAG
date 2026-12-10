import { RepositoryStarLink } from "@/components/ui/RepositoryStarLink";
import {
  ArrowRight,
  CheckCircle2,
  Eye,
  EyeOff,
  Loader2,
  Lock,
  Monitor,
  Moon,
  Play,
  ShieldCheck,
  Sparkles,
  Sun,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { AuthProviders } from "@/api/types";
import { OfficialMark } from "@/components/auth/OfficialMarks";
import { AsciiPrismCanvas } from "@/components/landing/AsciiPrismCanvas";
import { LandingBenchmarkStats } from "@/components/landing/LandingBenchmarkStats";
import { OfflineBanner } from "@/components/layout/PwaManager";
import { APP_VERSION } from "@/components/settings/aboutContent";
import { BrandLogo } from "@/components/ui/BrandLogo";
import { LoginSkeleton } from "@/components/ui/LoginSkeleton";
import { LocaleSwitcher } from "@/components/ui/LocaleSwitcher";
import { Button, Dialog, DialogContent, DialogHeader, DialogTitle, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { TERMS_VERSION } from "@/lib/legal";
import { loginWithPasskey } from "@/lib/passkey";
import { cn } from "@/lib/utils";
import { ApiError } from "@/api/client";
import { AccessAppeal, PublicPlatformContact } from "@/components/access/AccessAppeal";
import { readAccessBlock } from "@/components/access/accessBlock";
import { useAuthStore } from "@/stores/authStore";
import { useWorkspaceStore, type ThemePreference } from "@/stores/workspaceStore";

type AuthMode = "login" | "register";

export function LandingPage() {
  const navigate = useNavigate();
  const { t } = useI18n();
  const { theme, setTheme } = useWorkspaceStore();
  const {
    loaded,
    initialized,
    demoMode,
    demoInfo,
    loginPrismStage: experimentalLoginPrism,
    allowOpenSignup,
    defaultSignupRole,
    minPasswordLength,
    allowedEmailDomains,
    currentUser,
    accessBlock,
    platformContactEmail,
    refresh,
    enterDemo,
  } = useAuthStore();

  const [demoEntering, setDemoEntering] = useState(false);
  const [loginBlock, setLoginBlock] = useState<ReturnType<typeof readAccessBlock>>(null);

  const [mode, setMode] = useState<AuthMode>("login");
  const [email, setEmail] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [tenantName, setTenantName] = useState("");
  const [rememberMe, setRememberMe] = useState(true);
  const [showPassword, setShowPassword] = useState(false);
  const [bootstrapToken, setBootstrapToken] = useState("");
  const [agree, setAgree] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [verifyNotice, setVerifyNotice] = useState("");
  const [verifyCooldown, setVerifyCooldown] = useState(0);
  const [inviteToken, setInviteToken] = useState("");
  const [ssoInviteToken, setSsoInviteToken] = useState("");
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

  // Experimental optical reveal: auth card materializes as the ASCII rainbow stream sweeps into the right panel
  const [authRevealed, setAuthRevealed] = useState(() => {
    if (!experimentalLoginPrism || typeof window === "undefined") return true;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const desktop = window.matchMedia("(min-width: 1024px)").matches;
    return reduced || !desktop;
  });

  useEffect(() => {
    if (!experimentalLoginPrism) {
      setAuthRevealed(true);
    }
  }, [experimentalLoginPrism]);

  const handleBeamReachRight = useCallback(() => {
    setAuthRevealed(true);
  }, []);

  // Safety fallback so the auth panel is always revealed even if canvas mount is deferred
  useEffect(() => {
    if (!experimentalLoginPrism || authRevealed) return;
    const timer = window.setTimeout(() => setAuthRevealed(true), 1150);
    return () => window.clearTimeout(timer);
  }, [authRevealed, experimentalLoginPrism]);

  const goNext = useCallback(() => {
    const next = searchParams.get("next");
    const dest = next && next.startsWith("/") && !next.startsWith("//") ? next : "/overview";
    navigate(dest, { replace: true });
  }, [navigate, searchParams]);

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
      setInviteToken(invite);
      void api
        .previewInvite(invite)
        .then((preview) => {
          setEmail(preview.email);
          setSsoInviteToken(preview.sso_available ? invite : "");
          setMode("register");
        })
        .catch((err: Error) => toast.error(err.message));
    }
  }, [goNext, refresh, searchParams, t]);

  // If workspace is not yet initialized, force admin bootstrap mode
  const isBootstrap = loaded && !initialized && !demoMode;
  const canRegister = !demoMode && (allowOpenSignup || Boolean(inviteToken) || Boolean(joinToken));
  const effectiveMode: AuthMode = isBootstrap ? "register" : canRegister ? mode : "login";
  const isRegister = effectiveMode === "register";
  const canUseSsoInvite = !demoMode && Boolean(ssoInviteToken && ssoInviteToken === searchParams.get("invite"));

  const handleEnterDemo = async () => {
    setDemoEntering(true);
    try {
      await enterDemo();
      const status = await refresh();
      if (readAccessBlock(status?.access_block)) return;
      toast.success(t("demo.welcomeToast"));
      goNext();
    } catch (err) {
      const block = err instanceof ApiError ? readAccessBlock(err.detail) : null;
      if (block) setLoginBlock(block);
      else toast.error(err instanceof Error ? err.message : String(err));
    } finally {
      setDemoEntering(false);
    }
  };

  if (!loaded) {
    return <LoginSkeleton />;
  }

  if ((currentUser && accessBlock) || loginBlock) {
    const block = accessBlock || loginBlock;
    return (
      <div className="flex min-h-dvh items-center justify-center bg-canvas px-4 py-12">
        {block ? <AccessAppeal block={block} onDismiss={() => setLoginBlock(null)} /> : null}
      </div>
    );
  }

  if (currentUser) {
    const dest = nextParam.startsWith("/") && !nextParam.startsWith("//") ? nextParam : "/overview";
    return <Navigate to={dest} replace />;
  }

  const cycleTheme = () => {
    const order: ThemePreference[] = ["system", "light", "dark"];
    setTheme(order[(order.indexOf(theme) + 1) % order.length]);
  };

  const ThemeIcon = theme === "light" ? Sun : theme === "dark" ? Moon : Monitor;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!email.trim() || !password) {
      toast.error(t("auth.emailFirst"));
      return;
    }

    if (isRegister) {
      if (password.length < minPasswordLength) {
        toast.error(t("auth.passwordTooShort", { min: minPasswordLength }));
        return;
      }
      if (password !== confirmPassword) {
        toast.error(t("auth.passwordMismatch"));
        return;
      }
      if (!agree) {
        toast.error(t("auth.mustAcceptTerms"));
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
            invite_token: inviteToken || undefined,
            join_token: joinToken || undefined,
            accept_terms: true,
            terms_version: TERMS_VERSION,
          },
          isBootstrap ? bootstrapToken.trim() || undefined : undefined,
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

    setSubmitting(true);
    try {
      const res = await api.login({
        email: email.trim(),
        password,
        remember_me: rememberMe,
      });
      const status = await refresh();
      if (readAccessBlock(status?.access_block)) return;
      toast.success(t("auth.loginSuccess", { name: res.user.username }));
      goNext();
    } catch (err) {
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
    const params = new URLSearchParams({ mode: effectiveMode });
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
    <div
      className={cn(
        "relative flex min-h-dvh w-full flex-col bg-canvas text-fg",
        experimentalLoginPrism && "overflow-hidden dark:bg-[#07080d]",
      )}
    >
      <OfflineBanner />

      {/* ==================== EXPERIMENTAL FULL-VIEWPORT OPTICAL STAGE (Lab toggle, default OFF) ==================== */}
      {experimentalLoginPrism && (
        <div aria-hidden="true" className="pointer-events-none absolute inset-0 hidden overflow-hidden lg:block">
          {/* Left showcase tonal wash & subtle architectural grid */}
          <div className="absolute inset-y-0 left-0 w-[51.5%] bg-gradient-to-br from-[#f8fafd] via-[#f1f5fb] to-[#ebf1fa]/75 dark:from-[#080a0f] dark:via-[#06070a] dark:to-[#0a0d16]/90">
            <div
              className="absolute inset-0 opacity-[0.04] dark:opacity-[0.032]"
              style={{
                backgroundImage:
                  "linear-gradient(to right, currentColor 1px, transparent 1px), linear-gradient(to bottom, currentColor 1px, transparent 1px)",
                backgroundSize: "44px 44px",
              }}
            />
            <div className="absolute inset-y-0 right-0 w-px bg-gradient-to-b from-hairline via-hairline/25 to-hairline dark:from-white/[0.08] dark:via-white/[0.03] dark:to-white/[0.08]" />
          </div>

          {/* Continuous full-viewport straight-beam ASCII prism & rainbow stage */}
          <AsciiPrismCanvas
            mode="experimental"
            className="absolute inset-0 z-[2] h-full w-full"
            onBeamReachRight={handleBeamReachRight}
          />
        </div>
      )}

      <div className="relative z-10 grid w-full flex-1 grid-cols-1 lg:grid-cols-[1.06fr_1fr]">
        {/* ==================== LEFT FOREGROUND: Brand, Prism, Tagline & Classic Benchmarks ==================== */}
        <aside
          className={cn(
            "relative hidden flex-col justify-between px-8 py-7 text-fg dark:text-neutral-100 lg:flex xl:px-10",
            !experimentalLoginPrism &&
              "overflow-hidden border-r border-hairline bg-gradient-to-br from-[#f8fafd] via-[#f1f5fb] to-[#e9effa] dark:border-white/[0.08] dark:from-[#080a0f] dark:via-[#06070a] dark:to-[#0b0e16]",
          )}
        >
          {/* Classic Left-Only Ambient Glow & Grid */}
          {!experimentalLoginPrism && (
            <div aria-hidden="true" className="pointer-events-none absolute inset-0 overflow-hidden">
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
          )}

          {/* Top Brand Mark */}
          <div className="relative z-10 flex items-center gap-2.5">
            <BrandLogo className="h-7 w-7" />
            <span className="text-[15px] font-semibold tracking-tight text-fg dark:text-white">
              DeltaRAG
            </span>
            <span className="rounded-full border border-hairline-strong bg-card/80 px-2 py-0.5 font-mono text-[10px] text-fg-muted dark:border-white/12 dark:bg-white/[0.05] dark:text-neutral-400">
              v{APP_VERSION}
            </span>
            <RepositoryStarLink />
          </div>

          {experimentalLoginPrism ? (
            <>
              {/* Upper spacer reserving unobstructed stage for the live full-viewport ASCII Prism */}
              <div aria-hidden="true" className="min-h-[300px] flex-1" />

              <div className="relative z-10 mx-auto w-full space-y-5 pb-3">
                <div className="mx-auto max-w-md space-y-2 text-center">
                  <h2 className="text-xl font-semibold tracking-tight text-fg dark:text-white">
                    {t("auth.showcaseTagline")}
                  </h2>
                  <p className="text-xs leading-relaxed text-fg-secondary dark:text-neutral-400">
                    {t("auth.showcaseSub")}
                  </p>
                </div>

                <LandingBenchmarkStats />
              </div>
            </>
          ) : (
            /* Classic v0.2.4 Centerpiece: Left-Panel Interactive ASCII Prism + Tagline + Classic Benchmark Cards */
            <div className="relative z-10 mx-auto flex w-full flex-1 flex-col justify-center gap-7 py-5">
              <AsciiPrismCanvas
                mode="classic"
                className="-mb-10 self-center !w-[calc(100%+4rem)] max-w-[960px] xl:!w-[calc(100%+5rem)]"
              />

              <div className="mx-auto max-w-md space-y-2.5 text-center">
                <h2 className="text-xl font-semibold tracking-tight text-fg dark:text-white">
                  {t("auth.showcaseTagline")}
                </h2>
                <p className="text-xs leading-relaxed text-fg-secondary dark:text-neutral-400">
                  {t("auth.showcaseSub")}
                </p>
              </div>

              <LandingBenchmarkStats />
            </div>
          )}

          {/* Footer Caption */}
          <div className="relative z-10 flex items-center justify-center text-[11px] text-fg-muted dark:text-neutral-500">
            <a
              href="https://github.com/DeltaRAG-Studio/DeltaRAG/blob/main/benchmarks/BENCHMARK_REPORT.md"
              target="_blank"
              rel="noreferrer"
              className="underline-offset-2 transition-colors hover:text-fg hover:underline dark:hover:text-neutral-300"
            >
              {t("landing.benchmarkReport")}
            </a>
          </div>
        </aside>

        {/* ==================== RIGHT FOREGROUND: Auth Surface ==================== */}
        <main className="relative flex flex-col justify-between px-4 pb-[max(1rem,env(safe-area-inset-bottom))] pt-[max(1rem,env(safe-area-inset-top))] sm:px-10 sm:py-6">
          {/* Top Utility Controls */}
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2 lg:invisible">
              <BrandLogo className="h-6 w-6" />
              <span className="text-sm font-semibold tracking-tight text-fg">DeltaRAG</span>
              <span className="rounded-full border border-hairline bg-sidebar px-1.5 py-0.2 font-mono text-[9.5px] text-fg-muted">
                v{APP_VERSION}
              </span>
              <RepositoryStarLink />
            </div>

            <div className="flex items-center gap-1.5">
              <LocaleSwitcher variant="bordered" />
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

          {/* Centered Auth Panel */}
          <div className={cn("mx-auto my-auto w-full py-6 sm:py-8", experimentalLoginPrism ? "max-w-[416px]" : "max-w-[392px]")}>
              <div className="relative">
                <div
                  className={cn(
                    experimentalLoginPrism
                      ? cn(
                          "relative overflow-hidden rounded-2xl border border-hairline/90 bg-card/90 p-6 shadow-[0_14px_40px_-16px_rgba(15,23,42,0.12)] backdrop-blur-sm sm:p-7",
                          "dark:border-white/[0.10] dark:bg-[#0d1018]/88 dark:shadow-[0_20px_56px_-18px_rgba(0,0,0,0.72)]",
                          "transition-[opacity,transform] duration-[850ms] ease-[cubic-bezier(0.16,1,0.3,1)] motion-reduce:transition-none",
                          authRevealed
                            ? "translate-x-0 scale-100 opacity-100"
                            : "lg:-translate-x-4 lg:scale-[0.985] lg:opacity-0",
                        )
                      : "relative",
                  )}
                >
                  {/* Prismatic light rim along the left edge when experimental optical mode is enabled */}
                  {experimentalLoginPrism && (
                    <span
                      aria-hidden="true"
                      className={cn(
                        "pointer-events-none absolute inset-y-4 left-0 hidden w-[2px] rounded-full transition-opacity duration-1000 lg:block",
                        authRevealed ? "opacity-85" : "opacity-0",
                      )}
                      style={{
                        background:
                          "linear-gradient(180deg, rgba(248,113,113,0) 0%, #f87171 15%, #fb923c 28%, #facc15 41%, #34d399 54%, #22d3ee 67%, #60a5fa 80%, #a78bfa 90%, rgba(167,139,250,0) 100%)",
                      }}
                    />
                  )}

                  {/* One-shot rainbow specular light sheen sweeping across the frosted surface on reveal */}
                  {experimentalLoginPrism && authRevealed && (
                    <span
                      aria-hidden="true"
                      className="anim-prism-sheen pointer-events-none absolute inset-y-0 left-0 hidden w-1/2 opacity-0 lg:block"
                      style={{
                        background:
                          "linear-gradient(90deg, transparent, rgba(56, 189, 248, 0.08), rgba(167, 139, 250, 0.12), rgba(255, 255, 255, 0.14), transparent)",
                      }}
                    />
                  )}

                  <div className="relative z-10 space-y-5">
                    {demoMode ? (
                      <>
                        <div
                          className={cn(
                            "space-y-2.5",
                            experimentalLoginPrism &&
                              cn(
                                "transition-[opacity,transform] duration-700 delay-75 ease-out motion-reduce:transition-none",
                                authRevealed ? "translate-y-0 opacity-100" : "lg:translate-y-1.5 lg:opacity-0",
                              ),
                          )}
                        >
                          <div className="inline-flex items-center gap-1.5 rounded-full border border-delta-reused/35 bg-delta-reused/10 px-2.5 py-0.5 text-[11px] font-medium text-delta-reused">
                            <Sparkles className="h-3.5 w-3.5" />
                            <span>{t("demo.badge")}</span>
                          </div>
                          <h1 className="text-2xl font-semibold tracking-tight text-fg">
                            {t("demo.loginTitle")}
                          </h1>
                          <p className="text-[13px] leading-relaxed text-fg-muted">
                            {t("demo.loginDesc")}
                          </p>
                        </div>

                        <div className="space-y-2 rounded-xl border border-hairline bg-sidebar/70 p-3.5 dark:bg-white/[0.03]">
                          <div className="text-[11px] font-semibold uppercase tracking-wider text-fg-muted">
                            {t("demo.highlightsTitle")}
                          </div>
                          <ul className="space-y-1.5 text-xs text-fg-secondary">
                            {(
                              [
                                "demo.highlightPdf",
                                "demo.highlightDiff",
                                "demo.highlightMultimodal",
                                "demo.highlightBench",
                              ] as const
                            ).map((key) => (
                              <li key={key} className="flex items-start gap-2">
                                <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-delta-reused" />
                                <span>{t(key)}</span>
                              </li>
                            ))}
                          </ul>
                        </div>

                        <Button
                          type="button"
                          variant="primary"
                          size="lg"
                          disabled={demoEntering}
                          onClick={() => void handleEnterDemo()}
                          className="h-11 w-full rounded-xl text-[13.5px] font-medium shadow-sm"
                        >
                          {demoEntering ? (
                            <Loader2 className="h-4 w-4 animate-spin" />
                          ) : (
                            <Play className="h-4 w-4 fill-current" />
                          )}
                          <span>{demoEntering ? t("demo.entering") : t("demo.enterBtn")}</span>
                          {!demoEntering && <ArrowRight className="ml-0.5 h-4 w-4" />}
                        </Button>

                        <p className="text-center text-[11px] leading-relaxed text-fg-muted">
                          {t("demo.resetNote", {
                            hours: demoInfo?.reset_interval_hours ?? 6,
                          })}
                        </p>

                        <details className="rounded-xl border border-hairline bg-card/50 px-3.5 py-2.5 text-xs">
                          <summary className="cursor-pointer select-none font-medium text-fg-muted hover:text-fg">
                            {t("demo.operatorSignIn")}
                          </summary>
                          <form onSubmit={handleSubmit} className="mt-3 space-y-3">
                            <div className="space-y-1">
                              <label className="text-xs font-medium text-fg-secondary">{t("auth.email")}</label>
                              <Input
                                required
                                type="email"
                                autoComplete="email"
                                value={email}
                                onChange={(e) => setEmail(e.target.value)}
                                placeholder="name@company.com"
                                className="h-9 bg-canvas/80 dark:bg-canvas/65"
                              />
                            </div>
                            <div className="space-y-1">
                              <label className="text-xs font-medium text-fg-secondary">{t("auth.passwordLabel")}</label>
                              <Input
                                required
                                minLength={1}
                                type={showPassword ? "text" : "password"}
                                autoComplete="current-password"
                                value={password}
                                onChange={(e) => setPassword(e.target.value)}
                                placeholder="••••••••"
                                className="h-9 bg-canvas/80 dark:bg-canvas/65"
                              />
                            </div>
                            <Button
                              type="submit"
                              variant="secondary"
                              size="sm"
                              disabled={submitting}
                              className="h-9 w-full rounded-lg"
                            >
                              {submitting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Lock className="h-3.5 w-3.5" />}
                              <span>{t("auth.signIn")}</span>
                            </Button>
                          </form>
                        </details>
                      </>
                    ) : (
                      <>
                    <div
                      className={cn(
                        "space-y-2",
                        experimentalLoginPrism &&
                          cn(
                            "transition-[opacity,transform] duration-700 delay-75 ease-out motion-reduce:transition-none",
                            authRevealed ? "translate-y-0 opacity-100" : "lg:translate-y-1.5 lg:opacity-0",
                          ),
                      )}
                    >
                      {isBootstrap && (
                        <div className="inline-flex items-center gap-1.5 rounded-full border border-delta-reused/30 bg-delta-reused/10 px-2.5 py-0.5 text-[11px] font-medium text-delta-reused">
                          <ShieldCheck className="h-3.5 w-3.5" />
                          <span>{t("auth.bootstrapBadge")}</span>
                        </div>
                      )}
                      <h1 className="text-2xl font-semibold tracking-tight text-fg">
                        {isBootstrap
                          ? t("auth.bootstrapAdminTitle")
                          : isRegister
                            ? t("auth.registerTitle")
                            : t("auth.loginTitle")}
                      </h1>
                      <p className="text-[13px] leading-relaxed text-fg-muted">
                        {isBootstrap
                          ? t("auth.bootstrapAdminDesc")
                          : isRegister
                            ? t("auth.registerDesc")
                            : t("auth.loginDesc")}
                      </p>
                      {platformContactEmail ? <PublicPlatformContact email={platformContactEmail} /> : null}
                    </div>

                    {/* Separate Login / Register Segmented Switcher with smooth sliding indicator */}
                    {!isBootstrap && canRegister && (
                      <div
                        role="tablist"
                        className={cn(
                          "relative grid grid-cols-2 rounded-xl border border-hairline bg-sidebar/80 p-1 transition-[opacity,transform] duration-700 delay-100 ease-out motion-reduce:transition-none dark:bg-white/[0.04]",
                          authRevealed ? "translate-y-0 opacity-100" : "lg:translate-y-1.5 lg:opacity-0",
                        )}
                      >
                        <span
                          aria-hidden="true"
                          className={cn(
                            "pointer-events-none absolute bottom-1 top-1 left-1 w-[calc(50%-0.25rem)] rounded-lg border border-hairline/70 bg-card shadow-xs transition-transform duration-200 ease-out dark:border-white/[0.10] dark:bg-white/[0.10]",
                            effectiveMode === "register" ? "translate-x-full" : "translate-x-0",
                          )}
                        />
                        <button
                          type="button"
                          role="tab"
                          aria-selected={effectiveMode === "login"}
                          onClick={() => setMode("login")}
                          className={cn(
                            "relative z-10 h-8 cursor-pointer rounded-lg text-xs font-medium transition-colors",
                            effectiveMode === "login" ? "text-fg" : "text-fg-muted hover:text-fg",
                          )}
                        >
                          {t("auth.signIn")}
                        </button>
                        <button
                          type="button"
                          role="tab"
                          aria-selected={effectiveMode === "register"}
                          onClick={() => setMode("register")}
                          className={cn(
                            "relative z-10 h-8 cursor-pointer rounded-lg text-xs font-medium transition-colors",
                            effectiveMode === "register" ? "text-fg" : "text-fg-muted hover:text-fg",
                          )}
                        >
                          {t("auth.signUp")}
                        </button>
                      </div>
                    )}

                    <form
                      onSubmit={handleSubmit}
                      className={cn(
                        "space-y-3.5 transition-[opacity,transform] duration-700 delay-150 ease-out motion-reduce:transition-none",
                        authRevealed ? "translate-y-0 opacity-100" : "lg:translate-y-2 lg:opacity-0",
                      )}
                    >
                      {isRegister && (
                        <div className="space-y-1.5">
                          <label className="text-xs font-medium text-fg-secondary">{t("auth.username")}</label>
                          <Input
                            required
                            autoComplete="username"
                            value={username}
                            onChange={(e) => setUsername(e.target.value)}
                            placeholder={isBootstrap ? "admin" : "alice"}
                            className="h-10 bg-canvas/80 dark:bg-canvas/65"
                          />
                        </div>
                      )}

                      <div className="space-y-1.5">
                        <label className="text-xs font-medium text-fg-secondary">{t("auth.email")}</label>
                        <Input
                          required
                          type="email"
                          autoComplete="email"
                          value={email}
                          onChange={(e) => setEmail(e.target.value)}
                          placeholder="name@company.com"
                          className="h-10 bg-canvas/80 dark:bg-canvas/65"
                        />
                        {!isBootstrap && isRegister && allowedEmailDomains.length > 0 && (
                          <p className="text-[11px] text-fg-muted">
                            {t("auth.allowedDomainsHint", { domains: allowedEmailDomains.join(", ") })}
                          </p>
                        )}
                      </div>

                      <div className="space-y-1.5">
                        <label className="text-xs font-medium text-fg-secondary">
                          {isRegister ? t("auth.password", { min: minPasswordLength }) : t("auth.passwordLabel")}
                        </label>
                        <div className="relative">
                          <Input
                            required
                            minLength={isRegister ? minPasswordLength : 1}
                            type={showPassword ? "text" : "password"}
                            autoComplete={isRegister ? "new-password" : "current-password"}
                            value={password}
                            onChange={(e) => setPassword(e.target.value)}
                            placeholder="••••••••"
                            className="h-10 bg-canvas/80 pr-9 dark:bg-canvas/65"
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
                        {isRegister && password.length > 0 && password.length < minPasswordLength && (
                          <p className="text-[11px] text-delta-danger">
                            {t("auth.passwordTooShort", { min: minPasswordLength })}
                          </p>
                        )}
                      </div>

                      {isRegister && (
                        <div className="space-y-1.5">
                          <label className="text-xs font-medium text-fg-secondary">
                            {t("auth.confirmPassword")}
                          </label>
                          <Input
                            required
                            type={showPassword ? "text" : "password"}
                            autoComplete="new-password"
                            value={confirmPassword}
                            onChange={(e) => setConfirmPassword(e.target.value)}
                            placeholder="••••••••"
                            className="h-10 bg-canvas/80 dark:bg-canvas/65"
                          />
                          {confirmPassword.length > 0 && confirmPassword !== password && (
                            <p className="text-[11px] text-delta-danger">{t("auth.passwordMismatch")}</p>
                          )}
                        </div>
                      )}

                      {isRegister && (
                        <div className="space-y-1.5">
                          <label className="text-xs font-medium text-fg-secondary">
                            {t("auth.workspaceName")}
                          </label>
                          <Input
                            value={tenantName}
                            onChange={(e) => setTenantName(e.target.value)}
                            placeholder={t("auth.workspacePlaceholder")}
                            className="h-10 bg-canvas/80 dark:bg-canvas/65"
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
                            className="h-10 bg-canvas/80 dark:bg-canvas/65"
                          />
                          <span className="block text-[11px] font-normal text-fg-muted">
                            {t("auth.bootstrapTokenHint")}
                          </span>
                        </label>
                      )}

                      {!isRegister && (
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

                      {isRegister && consentBox}

                      {isRegister && !isBootstrap && defaultSignupRole === "pending" && (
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
                        ) : isRegister ? (
                          <Sparkles className="h-4 w-4" />
                        ) : (
                          <Lock className="h-3.5 w-3.5" />
                        )}
                        <span>
                          {isBootstrap
                            ? t("auth.bootstrapBtn")
                            : isRegister
                              ? t("auth.signUp")
                              : t("auth.signIn")}
                        </span>
                        {!submitting && <ArrowRight className="ml-0.5 h-3.5 w-3.5" />}
                      </Button>
                    </form>

                    {!isBootstrap && (oauthChoices.length > 0 || canUseSsoInvite) && (
                      <div
                        className={cn(
                          "space-y-2.5 transition-[opacity,transform] duration-700 delay-200 ease-out motion-reduce:transition-none",
                          authRevealed ? "translate-y-0 opacity-100" : "lg:translate-y-2 lg:opacity-0",
                        )}
                      >
                        <div className="flex items-center gap-3 text-[11px] text-fg-muted">
                          <span className="h-px flex-1 bg-hairline" />
                          <span>{t("auth.orWith")}</span>
                          <span className="h-px flex-1 bg-hairline" />
                        </div>
                        <div className="flex flex-wrap gap-2">
                          {canUseSsoInvite && (
                            <AltSignIn
                              label={t("sso.invite")}
                              disabled={isRegister && !agree}
                              onClick={() => window.location.assign(
                                `/api/v1/auth/sso/invitation/start?invite=${encodeURIComponent(ssoInviteToken)}`,
                              )}
                            />
                          )}
                          {oauthChoices.map((item) => (
                            <AltSignIn
                              key={item.id}
                              label={item.label}
                              mark={item.mark}
                              iconUrl={item.iconUrl}
                              disabled={isRegister && !agree}
                              onClick={() => startOauth(item.id)}
                            />
                          ))}
                          {!isRegister && (
                            <AltSignIn
                              label={t("auth.passkey")}
                              mark="passkey"
                              onClick={() => {
                                void loginWithPasskey()
                                  .then(() => refresh())
                                  .then((status) => {
                                    if (!readAccessBlock(status?.access_block)) goNext();
                                  })
                                  .catch((err: Error) => {
                                    const block = err instanceof ApiError ? readAccessBlock(err.detail) : null;
                                    if (block) setLoginBlock(block);
                                    else toast.error(err.message);
                                  });
                              }}
                            />
                          )}
                        </div>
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

                    {!isBootstrap && !canRegister && (
                      <p className="rounded-lg border border-hairline bg-sidebar/50 px-3 py-2 text-center text-[11.5px] text-fg-muted">
                        {t("auth.inviteOnlyHint")}
                      </p>
                    )}
                      </>
                    )}
                  </div>
                </div>
              </div>
          </div>

          {/* Bottom Legal Links */}
          <div className="flex flex-wrap items-center justify-center gap-x-2.5 gap-y-1 text-center text-[11px] text-fg-muted">
            <Link to="/legal/terms" className="transition-colors hover:text-fg">
              {t("legal.termsTitle")}
            </Link>
            <span aria-hidden="true" className="opacity-45">·</span>
            <Link to="/legal/privacy" className="transition-colors hover:text-fg">
              {t("legal.privacyTitle")}
            </Link>
          </div>
        </main>
      </div>

      <Dialog open={forgotOpen} onOpenChange={setForgotOpen}>
        <DialogContent className="max-w-md rounded-2xl">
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
      className="flex h-10 min-w-[8.5rem] flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-xl border border-hairline bg-card/85 px-3 text-xs font-medium text-fg transition-colors hover:border-hairline-strong hover:bg-elevated disabled:cursor-not-allowed disabled:opacity-40"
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
