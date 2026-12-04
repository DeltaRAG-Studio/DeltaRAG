import {
  ArrowRight,
  CheckCircle2,
  Clock,
  FileImage,
  FileSpreadsheet,
  FileText,
  GitBranch,
  Globe,
  History,
  Layers,
  Loader2,
  Lock,
  LogIn,
  Search,
  Shield,
  Sparkles,
  UserPlus,
  Zap,
} from "lucide-react";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import { BrandLogo } from "@/components/ui/BrandLogo";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Input,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";

type TimelineStage = "v1" | "v2" | "v3";

export function LandingPage() {
  const navigate = useNavigate();
  const { locale, setLocale, t } = useI18n();
  const { initialized, currentUser, refresh } = useAuthStore();

  const [timelineStage, setTimelineStage] = useState<TimelineStage>("v2");
  const [authModal, setAuthModal] = useState<"login" | "register" | null>(null);
  const [email, setEmail] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [tenantName, setTenantName] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // Gently cycle the bi-temporal timeline demo unless user clicks
  useEffect(() => {
    const order: TimelineStage[] = ["v1", "v2", "v3"];
    const id = window.setInterval(() => {
      setTimelineStage((cur) => order[(order.indexOf(cur) + 1) % order.length]);
    }, 3600);
    return () => window.clearInterval(id);
  }, []);

  const handleAuthSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!authModal) return;
    setSubmitting(true);
    try {
      if (authModal === "register") {
        const res = await api.register({
          email: email.trim(),
          username: username.trim(),
          password,
          tenant_name: tenantName.trim(),
        });
        await refresh();
        toast.success(
          t("auth.registerSuccess", { name: res.user.username, role: res.user.role }),
        );
      } else {
        const res = await api.login({ email: email.trim(), password });
        await refresh();
        toast.success(t("auth.loginSuccess", { name: res.user.username }));
      }
      setAuthModal(null);
      navigate("/overview");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  const timelineInfo: Record<
    TimelineStage,
    { label: string; badge: string; desc: string; ghostRate: string }
  > = {
    v1: {
      label: "v1 · 2026-01",
      badge: "HISTORY",
      desc: t("landing.tlV1"),
      ghostRate: "0.0%",
    },
    v2: {
      label: "v2 · 2026-06 (CURRENT)",
      badge: "ACTIVE",
      desc: t("landing.tlV2"),
      ghostRate: "0.0%",
    },
    v3: {
      label: "v3 · 2027-01 (STAGED)",
      badge: "FUTURE",
      desc: t("landing.tlV3"),
      ghostRate: "0.0%",
    },
  };

  return (
    <div className="min-h-screen w-full overflow-x-hidden bg-[#06070a] text-neutral-100 selection:bg-white/20">
      {/* Ambient Prism Aura Background */}
      <div className="pointer-events-none fixed inset-0 overflow-hidden">
        <div
          className="absolute -top-40 left-1/2 h-[540px] w-[960px] -translate-x-1/2 rounded-full opacity-20 blur-[120px]"
          style={{
            background:
              "conic-gradient(from 90deg at 50% 50%, #ef4444, #f59e0b, #10b981, #3b82f6, #8b5cf6, #ef4444)",
          }}
        />
        <div
          className="absolute inset-0 opacity-[0.035]"
          style={{
            backgroundImage:
              "linear-gradient(to right, #fff 1px, transparent 1px), linear-gradient(to bottom, #fff 1px, transparent 1px)",
            backgroundSize: "48px 48px",
          }}
        />
      </div>

      {/* Top Glass Navigation */}
      <header className="sticky top-0 z-30 border-b border-white/[0.07] bg-[#06070a]/75 backdrop-blur-xl">
        <div className="mx-auto flex h-14 max-w-6xl items-center justify-between px-6">
          <div className="flex items-center gap-2.5">
            <BrandLogo className="h-7 w-7 invert" />
            <span className="text-[15px] font-semibold tracking-tight text-white">DeltaRAG</span>
            <span className="hidden sm:inline-flex rounded-full border border-white/12 bg-white/[0.05] px-2 py-0.5 font-mono text-[10px] text-neutral-400">
              v0.2 · Multi-Tenant
            </span>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setLocale(locale === "zh" ? "en" : "zh")}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-xs text-neutral-300 hover:bg-white/8 hover:text-white transition-colors cursor-pointer"
            >
              <Globe className="h-3.5 w-3.5" />
              <span>{locale === "zh" ? "中文" : "EN"}</span>
            </button>

            {currentUser ? (
              <button
                type="button"
                onClick={() => navigate("/overview")}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-white px-3.5 text-xs font-medium text-neutral-950 hover:bg-neutral-200 transition-colors cursor-pointer"
              >
                <span>{t("landing.enterStudio")}</span>
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            ) : (
              <>
                <button
                  type="button"
                  onClick={() => setAuthModal("login")}
                  className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/12 px-3 text-xs font-medium text-neutral-200 hover:bg-white/10 transition-colors cursor-pointer"
                >
                  <LogIn className="h-3.5 w-3.5" />
                  <span>{t("auth.signIn")}</span>
                </button>
                <button
                  type="button"
                  onClick={() => setAuthModal("register")}
                  className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-white px-3.5 text-xs font-medium text-neutral-950 hover:bg-neutral-200 transition-colors cursor-pointer"
                >
                  <UserPlus className="h-3.5 w-3.5" />
                  <span>{initialized ? t("auth.signUp") : t("auth.createAdmin")}</span>
                </button>
              </>
            )}
          </div>
        </div>
      </header>

      {/* Hero Section with Animated Light Beam, 3D Prism Refraction, Rainbow Spectrum & Floating Motifs */}
      <section className="relative z-10 mx-auto max-w-6xl px-6 pt-14 pb-16 sm:pt-20 sm:pb-22">
        <div className="grid grid-cols-1 items-center gap-12 lg:grid-cols-[1.08fr_1fr]">
          {/* Left Copy & CTAs */}
          <div className="space-y-6">
            <div className="inline-flex items-center gap-2 rounded-full border border-white/12 bg-white/[0.04] px-3 py-1 text-xs text-neutral-300">
              <Sparkles className="h-3.5 w-3.5 text-emerald-400" />
              <span>{t("landing.badge")}</span>
            </div>

            <h1 className="text-3xl sm:text-5xl font-semibold tracking-tight leading-[1.12] text-white">
              {t("landing.heroTitle1")}
              <span className="block mt-1 bg-gradient-to-r from-white via-neutral-200 to-neutral-400 bg-clip-text text-transparent">
                {t("landing.heroTitle2")}
              </span>
            </h1>

            <p className="max-w-xl text-sm sm:text-[15px] leading-relaxed text-neutral-400">
              {t("landing.heroSub")}
            </p>

            <div className="flex flex-wrap items-center gap-3 pt-1">
              <button
                type="button"
                onClick={() => navigate("/overview")}
                className="inline-flex h-10 items-center gap-2 rounded-xl bg-white px-5 text-[13.5px] font-medium text-neutral-950 shadow-[0_0_30px_rgba(255,255,255,0.18)] hover:bg-neutral-200 transition-all cursor-pointer"
              >
                <span>{t("landing.launchWorkspace")}</span>
                <ArrowRight className="h-4 w-4" />
              </button>

              <button
                type="button"
                onClick={() => navigate("/chat")}
                className="inline-flex h-10 items-center gap-2 rounded-xl border border-white/15 bg-white/[0.04] px-5 text-[13.5px] font-medium text-white hover:bg-white/10 transition-colors cursor-pointer"
              >
                <Sparkles className="h-4 w-4 text-sky-400" />
                <span>{t("landing.tryAiChat")}</span>
              </button>
            </div>

            {/* Verified Real Industry Benchmark Strip */}
            <div className="grid grid-cols-2 gap-3 pt-4 sm:grid-cols-4 border-t border-white/10">
              {[
                { val: "89.71%", label: "BEIR SciFact NDCG@10" },
                { val: "89.52%", label: "ViDoRe Zero-OCR" },
                { val: "93.33%", label: t("landing.statReuse") },
                { val: "7.53×", label: t("landing.statSpeedup") },
              ].map((s) => (
                <div key={s.label} className="space-y-0.5">
                  <div className="font-mono text-lg font-semibold text-white">{s.val}</div>
                  <div className="text-[11px] text-neutral-400">{s.label}</div>
                </div>
              ))}
            </div>
          </div>

          {/* Right Animated Prism Refraction Interactive SVG Stage */}
          <div className="relative flex items-center justify-center">
            <div className="relative w-full max-w-[520px] overflow-hidden rounded-3xl border border-white/10 bg-[#040507] p-4 shadow-[0_20px_80px_rgba(0,0,0,0.75)]">
              {/* Animated SVG: Light Beam -> Triangular Prism -> Rainbow Spectrum + Magnifying Lens + Flipping Docs */}
              <svg
                viewBox="0 0 520 340"
                className="w-full h-auto select-none"
                fill="none"
                xmlns="http://www.w3.org/2000/svg"
              >
                <defs>
                  <linearGradient id="beam-in" x1="0" y1="150" x2="210" y2="195" gradientUnits="userSpaceOnUse">
                    <stop offset="0%" stopColor="#ffffff" stopOpacity="0.15" />
                    <stop offset="70%" stopColor="#ffffff" stopOpacity="0.95" />
                    <stop offset="100%" stopColor="#ffffff" stopOpacity="1" />
                  </linearGradient>
                  <linearGradient id="prism-fill" x1="255" y1="52" x2="255" y2="258" gradientUnits="userSpaceOnUse">
                    <stop offset="0%" stopColor="#ffffff" stopOpacity="0.12" />
                    <stop offset="100%" stopColor="#ffffff" stopOpacity="0.02" />
                  </linearGradient>
                  <filter id="glow-soft" x="-20%" y="-20%" width="140%" height="140%">
                    <feGaussianBlur stdDeviation="4" result="blur" />
                    <feMerge>
                      <feMergeNode in="blur" />
                      <feMergeNode in="SourceGraphic" />
                    </feMerge>
                  </filter>
                </defs>

                {/* Incoming White Light Beam */}
                <line
                  x1="10"
                  y1="142"
                  x2="205"
                  y2="192"
                  stroke="url(#beam-in)"
                  strokeWidth="2.6"
                  filter="url(#glow-soft)"
                />
                <line
                  x1="10"
                  y1="142"
                  x2="205"
                  y2="192"
                  stroke="#ffffff"
                  strokeWidth="1.6"
                  className="anim-beam-dash"
                />

                {/* Refracted Rainbow Spectrum (7 spectral bands) */}
                <g className="anim-spectrum">
                  <polygon points="300,192 518,148 518,162 302,194" fill="#ef4444" opacity="0.92" />
                  <polygon points="302,194 518,162 518,176 303,196" fill="#f97316" opacity="0.92" />
                  <polygon points="303,196 518,176 518,190 304,198" fill="#eab308" opacity="0.92" />
                  <polygon points="304,198 518,190 518,204 304,200" fill="#22c55e" opacity="0.92" />
                  <polygon points="304,200 518,204 518,218 303,202" fill="#06b6d4" opacity="0.92" />
                  <polygon points="303,202 518,218 518,232 302,204" fill="#3b82f6" opacity="0.92" />
                  <polygon points="302,204 518,232 518,246 300,206" fill="#8b5cf6" opacity="0.92" />
                </g>

                {/* Internal Dispersion Ray inside Prism */}
                <polygon
                  points="204,192 301,192 301,206"
                  fill="#ffffff"
                  opacity="0.22"
                />

                {/* 3D Triangular Prism (Δ) */}
                <polygon
                  points="256,52 152,256 360,256"
                  fill="url(#prism-fill)"
                  stroke="#ffffff"
                  strokeWidth="2.4"
                  strokeLinejoin="round"
                  filter="url(#glow-soft)"
                />
                {/* Subtle 3D inner edge */}
                <line x1="256" y1="52" x2="256" y2="256" stroke="#ffffff" strokeOpacity="0.12" strokeWidth="1" />

                {/* Animated Flipping Layered Documents inside the Prism */}
                <g transform="translate(216, 122)">
                  <rect x="14" y="-8" width="54" height="68" rx="8" fill="#18181b" stroke="#ffffff" strokeOpacity="0.35" strokeWidth="1.5" />
                  <rect x="7" y="-3" width="54" height="68" rx="8" fill="#111216" stroke="#ffffff" strokeOpacity="0.55" strokeWidth="1.5" />
                  <g className="anim-doc-flip">
                    <rect x="0" y="2" width="54" height="68" rx="8" fill="#ffffff" />
                    <rect x="10" y="18" width="32" height="5" rx="2.5" fill="#09090b" />
                    <rect x="10" y="30" width="24" height="5" rx="2.5" fill="#09090b" opacity="0.7" />
                    <rect x="10" y="42" width="30" height="4" rx="2" fill="#10b981" />
                    <rect x="10" y="51" width="18" height="4" rx="2" fill="#3b82f6" />
                  </g>
                </g>

                {/* Animated Precision Magnifying Lens sweeping the refraction focal point */}
                <g className="anim-lens-orbit">
                  <circle cx="294" cy="198" r="21" fill="#06070a" fillOpacity="0.72" stroke="#ffffff" strokeWidth="3.2" />
                  <circle cx="294" cy="198" r="14" stroke="#38bdf8" strokeOpacity="0.45" strokeWidth="1.2" strokeDasharray="4 3" />
                  <line x1="309" y1="213" x2="326" y2="230" stroke="#ffffff" strokeWidth="4.2" strokeLinecap="round" />
                </g>

                {/* Bottom Subtle Label */}
                <text
                  x="256"
                  y="304"
                  textAnchor="middle"
                  fill="#ffffff"
                  fontSize="24"
                  fontWeight="700"
                  letterSpacing="0.06em"
                  fontFamily="system-ui, -apple-system, sans-serif"
                >
                  DeltaRAG
                </text>
                <text
                  x="256"
                  y="324"
                  textAnchor="middle"
                  fill="#71717a"
                  fontSize="10"
                  letterSpacing="0.18em"
                  fontFamily="ui-monospace, monospace"
                >
                  DIFF · MULTIMODAL · BI-TEMPORAL · TREE
                </text>
              </svg>
            </div>
          </div>
        </div>
      </section>

      {/* 4 Animated Feature Modules: Flipping Docs, Multimodal, Bi-Temporal Timeline, Merkle TOC Tree */}
      <section className="relative z-10 mx-auto max-w-6xl px-6 pb-20">
        <div className="mb-10 max-w-2xl space-y-2">
          <h2 className="text-2xl font-semibold tracking-tight text-white">
            {t("landing.pillarsTitle")}
          </h2>
          <p className="text-sm text-neutral-400">{t("landing.pillarsSub")}</p>
        </div>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {/* Card 1: Document Page-Flipping + BLAKE3 Delta Diff */}
          <div className="group rounded-2xl border border-white/10 bg-white/[0.025] p-6 hover:border-white/20 transition-colors">
            <div className="flex items-center justify-between mb-4">
              <div className="flex items-center gap-2 text-sm font-semibold text-white">
                <Zap className="h-4 w-4 text-emerald-400" />
                <span>{t("landing.cardDiffTitle")}</span>
              </div>
              <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 font-mono text-[10.5px] text-emerald-300">
                93.3% Reused
              </span>
            </div>
            <p className="text-xs leading-relaxed text-neutral-400 mb-5">
              {t("landing.cardDiffDesc")}
            </p>
            <div className="relative flex items-center justify-center gap-4 rounded-xl border border-white/8 bg-black/50 py-5 px-4 overflow-hidden">
              <div className="relative h-20 w-16 shrink-0">
                <div className="absolute inset-0 translate-x-2 -translate-y-1 rounded-lg border border-white/15 bg-neutral-900" />
                <div className="anim-doc-flip absolute inset-0 rounded-lg border border-white/30 bg-neutral-950 p-2 flex flex-col justify-between">
                  <div className="space-y-1">
                    <div className="h-1.5 w-9 rounded bg-white/80" />
                    <div className="h-1 w-11 rounded bg-white/30" />
                    <div className="h-1 w-8 rounded bg-emerald-400/80" />
                  </div>
                  <div className="font-mono text-[8px] text-emerald-400">BLAKE3</div>
                </div>
              </div>
              <div className="space-y-1.5 text-[11px] font-mono">
                <div className="flex items-center gap-2 text-emerald-400">
                  <CheckCircle2 className="h-3.5 w-3.5" /> 53 chunks REUSED · 0 API calls
                </div>
                <div className="flex items-center gap-2 text-sky-400">
                  <Layers className="h-3.5 w-3.5" /> 3 chunks SHIFTED · 0 re-embed
                </div>
                <div className="flex items-center gap-2 text-amber-300">
                  <Sparkles className="h-3.5 w-3.5" /> 4 chunks INSERTED · 7.53× faster
                </div>
              </div>
            </div>
          </div>

          {/* Card 2: Native Multimodal Spectrum (Zero OCR) */}
          <div className="group rounded-2xl border border-white/10 bg-white/[0.025] p-6 hover:border-white/20 transition-colors">
            <div className="flex items-center justify-between mb-4">
              <div className="flex items-center gap-2 text-sm font-semibold text-white">
                <FileImage className="h-4 w-4 text-sky-400" />
                <span>{t("landing.cardMultiTitle")}</span>
              </div>
              <span className="rounded-full bg-sky-500/15 px-2.5 py-0.5 font-mono text-[10.5px] text-sky-300">
                89.52% ViDoRe
              </span>
            </div>
            <p className="text-xs leading-relaxed text-neutral-400 mb-5">
              {t("landing.cardMultiDesc")}
            </p>
            <div className="flex items-center justify-between gap-2 rounded-xl border border-white/8 bg-black/50 py-5 px-4">
              <div className="grid grid-cols-2 gap-2">
                {[
                  { icon: FileText, label: "Text", color: "text-neutral-200" },
                  { icon: FileSpreadsheet, label: "Tables", color: "text-emerald-300" },
                  { icon: FileImage, label: "Charts", color: "text-sky-300" },
                  { icon: Search, label: "Vision", color: "text-violet-300" },
                ].map((m) => (
                  <div
                    key={m.label}
                    className="anim-float-slow flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.04] px-2.5 py-1.5 text-[11px]"
                  >
                    <m.icon className={cn("h-3.5 w-3.5", m.color)} />
                    <span className="text-neutral-200">{m.label}</span>
                  </div>
                ))}
              </div>
              <div className="h-px flex-1 bg-gradient-to-r from-white/20 via-sky-400 to-violet-400" />
              <div className="rounded-xl border border-white/15 bg-gradient-to-br from-white/10 to-white/[0.02] px-3 py-2.5 text-center">
                <div className="font-mono text-xs font-semibold text-white">1024d MRL</div>
                <div className="text-[10px] text-neutral-400 mt-0.5">0 OCR · 0 VLM</div>
              </div>
            </div>
          </div>

          {/* Card 3: Interactive Bi-Temporal Timeline */}
          <div className="group rounded-2xl border border-white/10 bg-white/[0.025] p-6 hover:border-white/20 transition-colors">
            <div className="flex items-center justify-between mb-4">
              <div className="flex items-center gap-2 text-sm font-semibold text-white">
                <History className="h-4 w-4 text-amber-300" />
                <span>{t("landing.cardTimeTitle")}</span>
              </div>
              <span className="rounded-full bg-amber-500/15 px-2.5 py-0.5 font-mono text-[10.5px] text-amber-300">
                0.0% Ghost Recall
              </span>
            </div>
            <p className="text-xs leading-relaxed text-neutral-400 mb-5">
              {t("landing.cardTimeDesc")}
            </p>
            <div className="rounded-xl border border-white/8 bg-black/50 p-4 space-y-3">
              <div className="relative flex items-center justify-between px-2">
                <div className="absolute left-4 right-4 top-1/2 h-px bg-white/15 -translate-y-1/2" />
                {(["v1", "v2", "v3"] as TimelineStage[]).map((st) => {
                  const active = timelineStage === st;
                  return (
                    <button
                      key={st}
                      type="button"
                      onClick={() => setTimelineStage(st)}
                      className={cn(
                        "relative z-10 flex items-center gap-1.5 rounded-full border px-3 py-1 font-mono text-[11px] transition-all cursor-pointer",
                        active
                          ? "border-white bg-white text-black font-semibold shadow-[0_0_20px_rgba(255,255,255,0.3)]"
                          : "border-white/15 bg-neutral-950 text-neutral-400 hover:text-white",
                      )}
                    >
                      <Clock className={cn("h-3 w-3", active && "anim-timeline-pulse")} />
                      <span>{st}</span>
                    </button>
                  );
                })}
              </div>
              <div className="flex items-center justify-between rounded-lg bg-white/[0.04] px-3 py-2 text-xs">
                <span className="text-neutral-200">{timelineInfo[timelineStage].desc}</span>
                <span className="shrink-0 ml-2 rounded bg-white/10 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300">
                  {timelineInfo[timelineStage].badge}
                </span>
              </div>
            </div>
          </div>

          {/* Card 4: Merkle TOC Tree + Magnifying Glass + Multi-Tenant RBAC */}
          <div className="group rounded-2xl border border-white/10 bg-white/[0.025] p-6 hover:border-white/20 transition-colors">
            <div className="flex items-center justify-between mb-4">
              <div className="flex items-center gap-2 text-sm font-semibold text-white">
                <GitBranch className="h-4 w-4 text-violet-400" />
                <span>{t("landing.cardTreeTitle")}</span>
              </div>
              <span className="rounded-full bg-violet-500/15 px-2.5 py-0.5 font-mono text-[10.5px] text-violet-300">
                RBAC · Multi-Tenant
              </span>
            </div>
            <p className="text-xs leading-relaxed text-neutral-400 mb-5">
              {t("landing.cardTreeDesc")}
            </p>
            <div className="flex items-center justify-between gap-4 rounded-xl border border-white/8 bg-black/50 p-4 font-mono text-[11px]">
              <div className="space-y-1.5">
                <div className="flex items-center gap-2 text-white">
                  <span className="h-2 w-2 rounded-full bg-violet-400" />
                  <span>1. SLA &amp; Pricing</span>
                  <span className="text-[10px] text-neutral-500">#8f2a</span>
                </div>
                <div className="flex items-center gap-2 pl-4 text-emerald-300">
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                  <span>1.1 Enterprise Tier</span>
                  <span className="text-[10px] text-emerald-400/70">MATCH</span>
                </div>
                <div className="flex items-center gap-2 pl-4 text-neutral-400">
                  <span className="h-1.5 w-1.5 rounded-full bg-neutral-600" />
                  <span>1.2 Audit Credits</span>
                  <span className="text-[10px] text-neutral-600">#c41e</span>
                </div>
              </div>
              <div className="flex flex-col items-end gap-1.5 text-[10.5px]">
                <span className="inline-flex items-center gap-1 rounded-md border border-white/10 bg-white/[0.04] px-2 py-1 text-neutral-200">
                  <Shield className="h-3 w-3 text-emerald-400" /> Admin / Member / Viewer
                </span>
                <span className="inline-flex items-center gap-1 rounded-md border border-white/10 bg-white/[0.04] px-2 py-1 text-neutral-400">
                  <Lock className="h-3 w-3 text-sky-400" /> PG · RustFS · Qdrant · Redis
                </span>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Footer */}
      <footer className="relative z-10 border-t border-white/[0.07] py-8">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-6 text-xs text-neutral-500">
          <div className="flex items-center gap-2">
            <BrandLogo className="h-4 w-4 invert opacity-80" />
            <span>DeltaRAG · LLM-Free Incremental Multimodal RAG Engine</span>
          </div>
          <div className="flex items-center gap-4">
            <button
              type="button"
              onClick={() => navigate("/overview")}
              className="hover:text-white transition-colors cursor-pointer"
            >
              {t("landing.enterStudio")}
            </button>
            <button
              type="button"
              onClick={() => navigate("/settings")}
              className="hover:text-white transition-colors cursor-pointer"
            >
              {t("nav.settings")}
            </button>
          </div>
        </div>
      </footer>

      {/* Multi-Tenant Sign In / Sign Up Dialog */}
      <Dialog
        open={authModal !== null}
        onOpenChange={(open) => {
          if (!open) setAuthModal(null);
        }}
      >
        <DialogContent className="max-w-md rounded-2xl">
          <DialogHeader>
            <DialogTitle>
              {authModal === "register"
                ? initialized
                  ? t("auth.registerTitle")
                  : t("auth.bootstrapAdminTitle")
                : t("auth.loginTitle")}
            </DialogTitle>
            <DialogDescription>
              {authModal === "register"
                ? initialized
                  ? t("auth.registerDesc")
                  : t("auth.bootstrapAdminDesc")
                : t("auth.loginDesc")}
            </DialogDescription>
          </DialogHeader>

          <form onSubmit={handleAuthSubmit} className="space-y-3">
            {authModal === "register" && (
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-fg-secondary">
                  {t("auth.username")}
                </label>
                <Input
                  required
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="Alex Chen"
                />
              </div>
            )}

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-fg-secondary">{t("auth.email")}</label>
              <Input
                required
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@company.com"
              />
            </div>

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-fg-secondary">{t("auth.password")}</label>
              <Input
                required
                type="password"
                minLength={6}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••"
              />
            </div>

            {authModal === "register" && (
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-fg-secondary">
                  {t("auth.workspaceName")}
                </label>
                <Input
                  value={tenantName}
                  onChange={(e) => setTenantName(e.target.value)}
                  placeholder={t("auth.workspacePlaceholder")}
                />
              </div>
            )}

            <div className="flex items-center justify-between pt-2">
              <button
                type="button"
                onClick={() =>
                  setAuthModal((m) => (m === "login" ? "register" : "login"))
                }
                className="text-xs text-fg-muted hover:text-fg underline underline-offset-2 cursor-pointer"
              >
                {authModal === "login" ? t("auth.switchToRegister") : t("auth.switchToLogin")}
              </button>
              <Button type="submit" variant="primary" disabled={submitting}>
                {submitting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {authModal === "register" ? t("auth.signUp") : t("auth.signIn")}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
