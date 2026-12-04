import {
  ArrowRight,
  Clock,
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
import { useEffect, useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import { BrandLogo } from "@/components/ui/BrandLogo";
import { Button, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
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
    sessionTtlHours,
    allowedEmailDomains,
    allowWorkspaceCreation,
    currentUser,
    refresh,
  } = useAuthStore();

  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [tenantName, setTenantName] = useState("");
  const [rememberMe, setRememberMe] = useState(true);
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // If workspace is not yet initialized, force admin bootstrap mode
  const isBootstrap = loaded && !initialized;
  const effectiveMode: "login" | "register" = isBootstrap
    ? "register"
    : allowOpenSignup
      ? mode
      : "login";

  if (loaded && currentUser) {
    return <Navigate to="/overview" replace />;
  }

  const cycleTheme = () => {
    const order: ThemePreference[] = ["system", "light", "dark"];
    setTheme(order[(order.indexOf(theme) + 1) % order.length]);
  };

  const ThemeIcon = theme === "light" ? Sun : theme === "dark" ? Moon : Monitor;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (effectiveMode === "register") {
      if (password.length < minPasswordLength) {
        toast.error(t("auth.passwordTooShort", { min: minPasswordLength }));
        return;
      }
      if (password !== confirmPassword) {
        toast.error(t("auth.passwordMismatch"));
        return;
      }
    }

    setSubmitting(true);
    try {
      if (effectiveMode === "register") {
        const res = await api.register({
          email: email.trim(),
          username: username.trim(),
          password,
          tenant_name: allowWorkspaceCreation || isBootstrap ? tenantName.trim() : "",
        });
        await refresh();
        toast.success(
          t("auth.registerSuccess", { name: res.user.username, role: res.user.role }),
        );
      } else {
        const res = await api.login({
          email: email.trim(),
          password,
          remember_me: rememberMe,
        });
        await refresh();
        toast.success(t("auth.loginSuccess", { name: res.user.username }));
      }
      navigate("/overview", { replace: true });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen w-full grid grid-cols-1 lg:grid-cols-[1.06fr_1fr] bg-canvas text-fg">
      {/* ==================== LEFT: Modern Dark Prism Showcase ==================== */}
      <aside className="relative hidden lg:flex flex-col justify-between overflow-hidden bg-[#06070a] p-10 text-neutral-100 border-r border-white/[0.08]">
        {/* Subtle Ambient Spectrum Glow */}
        <div className="pointer-events-none absolute inset-0 overflow-hidden">
          <div
            className="absolute -top-32 left-1/2 h-[440px] w-[720px] -translate-x-1/2 rounded-full opacity-[0.16] blur-[120px]"
            style={{
              background:
                "conic-gradient(from 90deg at 50% 50%, #ef4444, #f59e0b, #10b981, #3b82f6, #8b5cf6, #ef4444)",
            }}
          />
          <div
            className="absolute inset-0 opacity-[0.03]"
            style={{
              backgroundImage:
                "linear-gradient(to right, #fff 1px, transparent 1px), linear-gradient(to bottom, #fff 1px, transparent 1px)",
              backgroundSize: "44px 44px",
            }}
          />
        </div>

        {/* Top Brand Mark */}
        <div className="relative z-10 flex items-center gap-2.5">
          <BrandLogo className="h-7 w-7 invert" />
          <span className="text-[15px] font-semibold tracking-tight text-white">DeltaRAG</span>
          <span className="rounded-full border border-white/12 bg-white/[0.05] px-2 py-0.5 font-mono text-[10px] text-neutral-400">
            v0.2
          </span>
        </div>

        {/* Centerpiece: Animated Light Beam -> 3D Prism -> Rainbow + Flipping Docs + Lens */}
        <div className="relative z-10 mx-auto w-full max-w-[490px] space-y-6">
          <div className="overflow-hidden rounded-3xl border border-white/10 bg-[#040507]/90 p-3 shadow-[0_24px_80px_rgba(0,0,0,0.7)]">
            <svg
              viewBox="0 0 520 320"
              className="w-full h-auto select-none"
              fill="none"
              xmlns="http://www.w3.org/2000/svg"
            >
              <defs>
                <linearGradient id="login-beam-in" x1="0" y1="142" x2="205" y2="184" gradientUnits="userSpaceOnUse">
                  <stop offset="0%" stopColor="#ffffff" stopOpacity="0.12" />
                  <stop offset="72%" stopColor="#ffffff" stopOpacity="0.92" />
                  <stop offset="100%" stopColor="#ffffff" stopOpacity="1" />
                </linearGradient>
                <linearGradient id="login-prism-fill" x1="255" y1="46" x2="255" y2="246" gradientUnits="userSpaceOnUse">
                  <stop offset="0%" stopColor="#ffffff" stopOpacity="0.12" />
                  <stop offset="100%" stopColor="#ffffff" stopOpacity="0.02" />
                </linearGradient>
                <filter id="login-glow" x="-20%" y="-20%" width="140%" height="140%">
                  <feGaussianBlur stdDeviation="3.5" result="blur" />
                  <feMerge>
                    <feMergeNode in="blur" />
                    <feMergeNode in="SourceGraphic" />
                  </feMerge>
                </filter>
              </defs>

              {/* Incoming White Light Beam */}
              <line
                x1="8"
                y1="136"
                x2="204"
                y2="184"
                stroke="url(#login-beam-in)"
                strokeWidth="2.4"
                filter="url(#login-glow)"
              />
              <line
                x1="8"
                y1="136"
                x2="204"
                y2="184"
                stroke="#ffffff"
                strokeWidth="1.5"
                className="anim-beam-dash"
              />

              {/* 7-Band Refracted Rainbow Spectrum */}
              <g className="anim-spectrum">
                <polygon points="300,184 518,140 518,154 302,186" fill="#ef4444" opacity="0.9" />
                <polygon points="302,186 518,154 518,168 303,188" fill="#f97316" opacity="0.9" />
                <polygon points="303,188 518,168 518,182 304,190" fill="#eab308" opacity="0.9" />
                <polygon points="304,190 518,182 518,196 304,192" fill="#22c55e" opacity="0.9" />
                <polygon points="304,192 518,196 518,210 303,194" fill="#06b6d4" opacity="0.9" />
                <polygon points="303,194 518,210 518,224 302,196" fill="#3b82f6" opacity="0.9" />
                <polygon points="302,196 518,224 518,238 300,198" fill="#8b5cf6" opacity="0.9" />
              </g>

              {/* Internal Dispersion Ray */}
              <polygon points="204,184 301,184 301,198" fill="#ffffff" opacity="0.2" />

              {/* 3D Triangular Prism (Δ) */}
              <polygon
                points="255,44 152,248 358,248"
                fill="url(#login-prism-fill)"
                stroke="#ffffff"
                strokeWidth="3.2"
                strokeLinejoin="round"
                filter="url(#login-glow)"
              />
              <line x1="255" y1="44" x2="255" y2="248" stroke="#ffffff" strokeOpacity="0.1" strokeWidth="1" />

              {/* Flipping Document Stack inside Prism */}
              <g transform="translate(219, 128)">
                <rect x="14" y="0" width="44" height="54" rx="7" fill="#ffffff" opacity="0.24" />
                <rect x="7" y="5" width="44" height="54" rx="7" fill="#ffffff" opacity="0.52" />
                <g className="anim-doc-flip">
                  <rect x="0" y="10" width="44" height="54" rx="7" fill="#ffffff" />
                  <rect x="9" y="24" width="24" height="4.2" rx="2.1" fill="#0a0c10" />
                  <rect x="9" y="34" width="17" height="4.2" rx="2.1" fill="#0a0c10" />
                  <rect x="9" y="44" width="21" height="3.2" rx="1.6" fill="#64748b" />
                </g>
              </g>

              {/* Sweeping Magnifying Lens */}
              <g className="anim-lens-orbit">
                <circle
                  cx="296"
                  cy="196"
                  r="20"
                  fill="#06070a"
                  fillOpacity="0.52"
                  stroke="#ffffff"
                  strokeWidth="3.5"
                />
                <circle cx="290" cy="190" r="4" fill="#ffffff" fillOpacity="0.35" />
                <line
                  x1="311"
                  y1="211"
                  x2="325"
                  y2="225"
                  stroke="#ffffff"
                  strokeWidth="5"
                  strokeLinecap="round"
                />
              </g>

              {/* Minimal Merkle Tree Motif below Prism */}
              <g opacity="0.52" stroke="#94a3b8" strokeWidth="1.2">
                <circle cx="255" cy="272" r="3" fill="#ffffff" />
                <line x1="255" y1="275" x2="220" y2="294" />
                <line x1="255" y1="275" x2="290" y2="294" />
                <circle cx="220" cy="296" r="2.6" fill="#22c55e" stroke="none" />
                <circle cx="290" cy="296" r="2.6" fill="#3b82f6" stroke="none" />
              </g>
            </svg>
          </div>

          <div className="space-y-2.5 text-center">
            <h2 className="text-xl font-semibold tracking-tight text-white">
              {t("auth.showcaseTagline")}
            </h2>
            <p className="text-xs leading-relaxed text-neutral-400">
              {t("auth.showcaseSub")}
            </p>
          </div>

          <div className="grid grid-cols-3 gap-2.5 pt-1">
            {[
              { value: "89.71%", label: "BEIR SciFact" },
              { value: "89.52%", label: "ViDoRe Vision" },
              { value: "93.33%", label: t("landing.statReuse") },
            ].map((item) => (
              <div
                key={item.label}
                className="rounded-xl border border-white/[0.08] bg-white/[0.025] px-3 py-2.5 text-center"
              >
                <div className="font-mono text-sm font-semibold text-white">{item.value}</div>
                <div className="mt-0.5 text-[10.5px] text-neutral-400">{item.label}</div>
              </div>
            ))}
          </div>
        </div>

        {/* Footer Caption */}
        <div className="relative z-10 flex items-center justify-between text-[11px] text-neutral-500">
          <span>DeltaRAG Studio · Multi-Tenant RBAC</span>
          <span className="font-mono">0 LLM Indexing Tokens</span>
        </div>
      </aside>

      {/* ==================== RIGHT: Clean SaaS Login / Admin Bootstrap Panel ==================== */}
      <main className="relative flex flex-col justify-between px-6 py-6 sm:px-10">
        {/* Top Utility Controls */}
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 lg:invisible">
            <BrandLogo className="h-6 w-6 dark:invert" />
            <span className="text-sm font-semibold tracking-tight text-fg">DeltaRAG</span>
          </div>

          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setLocale(locale === "zh" ? "en" : "zh")}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-hairline bg-card px-2.5 text-xs text-fg-secondary hover:bg-muted hover:text-fg transition-colors cursor-pointer"
            >
              <Globe className="h-3.5 w-3.5" />
              <span>{locale === "zh" ? "中文" : "EN"}</span>
            </button>
            <button
              type="button"
              onClick={cycleTheme}
              title={`Theme: ${theme}`}
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-hairline bg-card text-fg-secondary hover:bg-muted hover:text-fg transition-colors cursor-pointer"
            >
              <ThemeIcon className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>

        {/* Centered Auth Card */}
        <div className="mx-auto my-auto w-full max-w-[380px] py-10">
          {!loaded ? (
            <div className="flex flex-col items-center justify-center gap-3 py-16 text-fg-muted">
              <Loader2 className="h-5 w-5 animate-spin" />
              <span className="text-xs">{locale === "zh" ? "正在加载…" : "Loading…"}</span>
            </div>
          ) : (
            <div className="space-y-6">
              {/* Header */}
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
                    : effectiveMode === "login"
                      ? t("auth.loginTitle")
                      : t("auth.registerTitle")}
                </h1>
                <p className="text-[13px] leading-relaxed text-fg-muted">
                  {isBootstrap
                    ? t("auth.bootstrapAdminDesc")
                    : effectiveMode === "login"
                      ? t("auth.loginDesc")
                      : t("auth.registerDesc")}
                </p>
              </div>

              {/* Login / Sign Up Segmented Switcher (only after Admin bootstrap & if open signup enabled) */}
              {!isBootstrap && allowOpenSignup && (
                <div className="grid grid-cols-2 rounded-xl border border-hairline bg-sidebar p-1">
                  <button
                    type="button"
                    onClick={() => setMode("login")}
                    className={cn(
                      "rounded-lg py-1.5 text-xs font-medium transition-all cursor-pointer",
                      effectiveMode === "login"
                        ? "bg-card text-fg shadow-2xs"
                        : "text-fg-muted hover:text-fg",
                    )}
                  >
                    {t("auth.signIn")}
                  </button>
                  <button
                    type="button"
                    onClick={() => setMode("register")}
                    className={cn(
                      "rounded-lg py-1.5 text-xs font-medium transition-all cursor-pointer",
                      effectiveMode === "register"
                        ? "bg-card text-fg shadow-2xs"
                        : "text-fg-muted hover:text-fg",
                    )}
                  >
                    {t("auth.signUp")}
                  </button>
                </div>
              )}

              {/* Form */}
              <form onSubmit={handleSubmit} className="space-y-3.5">
                {effectiveMode === "register" && (
                  <div className="space-y-1.5">
                    <label className="text-xs font-medium text-fg-secondary">
                      {t("auth.username")}
                    </label>
                    <Input
                      required
                      autoComplete="username"
                      value={username}
                      onChange={(e) => setUsername(e.target.value)}
                      placeholder={isBootstrap ? "admin" : "alice"}
                      className="h-9.5"
                    />
                  </div>
                )}

                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-fg-secondary">
                    {t("auth.email")}
                  </label>
                  <Input
                    required
                    type="email"
                    autoComplete="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="name@company.com"
                    className="h-9.5"
                  />
                  {effectiveMode === "register" &&
                    !isBootstrap &&
                    allowedEmailDomains.length > 0 && (
                      <p className="text-[11px] text-fg-muted">
                        {t("auth.allowedDomainsHint", {
                          domains: allowedEmailDomains.join(", "),
                        })}
                      </p>
                    )}
                </div>

                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-fg-secondary">
                    {t("auth.password", { min: minPasswordLength })}
                  </label>
                  <div className="relative">
                    <Input
                      required
                      minLength={effectiveMode === "register" ? minPasswordLength : 1}
                      type={showPassword ? "text" : "password"}
                      autoComplete={
                        effectiveMode === "register" ? "new-password" : "current-password"
                      }
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      placeholder="••••••••"
                      className="h-9.5 pr-9"
                    />
                    <button
                      type="button"
                      tabIndex={-1}
                      onClick={() => setShowPassword((v) => !v)}
                      className="absolute right-2.5 top-1/2 -translate-y-1/2 text-fg-muted hover:text-fg transition-colors cursor-pointer"
                    >
                      {showPassword ? (
                        <EyeOff className="h-3.5 w-3.5" />
                      ) : (
                        <Eye className="h-3.5 w-3.5" />
                      )}
                    </button>
                  </div>
                </div>

                {effectiveMode === "register" && (
                  <div className="space-y-1.5">
                    <label className="text-xs font-medium text-fg-secondary">
                      {t("auth.confirmPassword")}
                    </label>
                    <Input
                      required
                      minLength={minPasswordLength}
                      type={showPassword ? "text" : "password"}
                      autoComplete="new-password"
                      value={confirmPassword}
                      onChange={(e) => setConfirmPassword(e.target.value)}
                      placeholder="••••••••"
                      className="h-9.5"
                    />
                  </div>
                )}

                {effectiveMode === "register" && (isBootstrap || allowWorkspaceCreation) && (
                  <div className="space-y-1.5">
                    <label className="text-xs font-medium text-fg-secondary">
                      {t("auth.workspaceName")}
                    </label>
                    <Input
                      value={tenantName}
                      onChange={(e) => setTenantName(e.target.value)}
                      placeholder={t("auth.workspacePlaceholder")}
                      className="h-9.5"
                    />
                  </div>
                )}

                {effectiveMode === "login" && (
                  <div className="flex items-center justify-between pt-0.5">
                    <label className="inline-flex items-center gap-2 text-xs text-fg-secondary cursor-pointer select-none">
                      <input
                        type="checkbox"
                        checked={rememberMe}
                        onChange={(e) => setRememberMe(e.target.checked)}
                        className="h-3.5 w-3.5 rounded accent-fg"
                      />
                      <span>{t("auth.rememberMe")}</span>
                    </label>
                    <span className="inline-flex items-center gap-1 font-mono text-[10.5px] text-fg-muted">
                      <Clock className="h-3 w-3" />
                      {t("auth.sessionDuration", {
                        hours: rememberMe ? sessionTtlHours : Math.min(24, sessionTtlHours),
                      })}
                    </span>
                  </div>
                )}

                {effectiveMode === "register" &&
                  !isBootstrap &&
                  defaultSignupRole === "pending" && (
                    <div className="rounded-lg border border-delta-inserted/30 bg-delta-inserted/8 px-3 py-2 text-[11.5px] text-fg-secondary">
                      {t("auth.pendingApprovalNote")}
                    </div>
                  )}

                <Button
                  type="submit"
                  variant="primary"
                  size="lg"
                  disabled={submitting}
                  className="mt-1 w-full h-10 rounded-xl text-[13px]"
                >
                  {submitting ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : isBootstrap ? (
                    <Sparkles className="h-4 w-4" />
                  ) : (
                    <Lock className="h-3.5 w-3.5" />
                  )}
                  <span>
                    {isBootstrap
                      ? t("auth.bootstrapBtn")
                      : effectiveMode === "login"
                        ? t("auth.signIn")
                        : t("auth.signUp")}
                  </span>
                  {!submitting && <ArrowRight className="h-3.5 w-3.5 ml-0.5" />}
                </Button>
              </form>

              {!isBootstrap && !allowOpenSignup && (
                <p className="rounded-lg border border-hairline bg-sidebar/60 px-3 py-2 text-center text-[11.5px] text-fg-muted">
                  {t("auth.inviteOnlyHint")}
                </p>
              )}
            </div>
          )}
        </div>

        {/* Minimal Footer */}
        <div className="text-center text-[11px] text-fg-muted">
          DeltaRAG · Incremental Multimodal RAG Studio
        </div>
      </main>
    </div>
  );
}
