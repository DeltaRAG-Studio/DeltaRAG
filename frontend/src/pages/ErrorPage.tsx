import {
  AlertTriangle,
  ArrowLeft,
  Compass,
  Home,
  Lock,
  LogIn,
  RefreshCw,
  ShieldAlert,
} from "lucide-react";
import { useLocation, useNavigate } from "react-router-dom";
import { BrandLogo } from "@/components/ui/BrandLogo";
import { Badge, Button } from "@/components/ui/primitives";
import { useI18n, type MessageKey } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";

export type ErrorStatusCode = 401 | 403 | 404 | 500;

interface ErrorPageProps {
  status: ErrorStatusCode;
  title?: string;
  description?: string;
  detail?: string;
  compact?: boolean;
  onRetry?: () => void;
}

const STATUS_META: Record<
  ErrorStatusCode,
  {
    badgeKey: MessageKey;
    titleKey: MessageKey;
    descKey: MessageKey;
    hintKey: MessageKey;
    accentClass: string;
    iconBgClass: string;
    Icon: typeof Compass;
  }
> = {
  401: {
    badgeKey: "error.badge401",
    titleKey: "error.title401",
    descKey: "error.desc401",
    hintKey: "error.hint401",
    accentClass: "text-delta-inserted",
    iconBgClass: "border-delta-inserted/25 bg-delta-inserted/10 text-delta-inserted",
    Icon: Lock,
  },
  403: {
    badgeKey: "error.badge403",
    titleKey: "error.title403",
    descKey: "error.desc403",
    hintKey: "error.hint403",
    accentClass: "text-delta-danger",
    iconBgClass: "border-delta-danger/25 bg-delta-danger/10 text-delta-danger",
    Icon: ShieldAlert,
  },
  404: {
    badgeKey: "error.badge404",
    titleKey: "error.title404",
    descKey: "error.desc404",
    hintKey: "error.hint404",
    accentClass: "text-delta-shifted",
    iconBgClass: "border-delta-shifted/25 bg-delta-shifted/10 text-delta-shifted",
    Icon: Compass,
  },
  500: {
    badgeKey: "error.badge500",
    titleKey: "error.title500",
    descKey: "error.desc500",
    hintKey: "error.hint500",
    accentClass: "text-delta-danger",
    iconBgClass: "border-delta-danger/25 bg-delta-danger/10 text-delta-danger",
    Icon: AlertTriangle,
  },
};

export function ErrorPage({
  status,
  title,
  description,
  detail,
  compact = false,
  onRetry,
}: ErrorPageProps) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const location = useLocation();
  const currentUser = useAuthStore((s) => s.currentUser);
  const meta = STATUS_META[status];
  const Icon = meta.Icon;

  const homePath = currentUser ? "/overview" : "/login";
  const nextParam = encodeURIComponent(`${location.pathname}${location.search}`);

  return (
    <div
      role="alert"
      className={cn(
        "relative flex w-full items-center justify-center overflow-hidden px-4 py-12 text-fg",
        compact ? "min-h-[60vh]" : "min-h-dvh bg-canvas pt-safe pb-safe",
      )}
    >
      {/* Subtle optical ambient wash */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute left-1/2 top-1/2 h-80 w-80 -translate-x-1/2 -translate-y-1/2 rounded-full opacity-[0.09] blur-[100px] dark:opacity-[0.14]"
        style={{
          background:
            "conic-gradient(from 120deg at 50% 50%, #3b82f6, #10b981, #f59e0b, #ef4444, #8b5cf6, #3b82f6)",
        }}
      />

      <div className="relative z-10 w-full max-w-lg rounded-2xl border border-hairline-strong bg-card/95 p-6 sm:p-8 shadow-xl backdrop-blur-sm">
        {!compact && (
          <div className="mb-6 flex items-center justify-between border-b border-hairline pb-4">
            <button
              type="button"
              onClick={() => navigate(homePath)}
              className="inline-flex items-center gap-2 text-xs font-semibold tracking-tight text-fg hover:opacity-80 cursor-pointer"
            >
              <BrandLogo className="h-5 w-5" />
              <span>DeltaRAG Studio</span>
            </button>
            <Badge className="font-mono text-[10px]">HTTP {status}</Badge>
          </div>
        )}

        <div className="flex flex-col items-start gap-5">
          <div className="flex items-center gap-4">
            <div
              className={cn(
                "flex h-12 w-12 shrink-0 items-center justify-center rounded-xl border",
                meta.iconBgClass,
              )}
            >
              <Icon className="h-6 w-6" />
            </div>
            <div className="space-y-1">
              <div className="flex items-center gap-2">
                <span className={cn("font-mono text-3xl font-bold tracking-tight tabular-nums", meta.accentClass)}>
                  {status}
                </span>
                <Badge className="font-mono text-[10px]">{t(meta.badgeKey)}</Badge>
              </div>
              <h1 className="text-base sm:text-lg font-semibold tracking-tight text-fg">
                {title ?? t(meta.titleKey)}
              </h1>
            </div>
          </div>

          <p className="text-xs sm:text-[13px] leading-relaxed text-fg-secondary">
            {description ?? t(meta.descKey)}
          </p>

          <div className="w-full rounded-xl border border-hairline bg-sidebar/60 px-3.5 py-2.5 space-y-1">
            <div className="flex items-center justify-between gap-2 font-mono text-[11px] text-fg-muted">
              <span>{t("error.pathLabel")}</span>
              <span className="truncate text-fg-secondary">{location.pathname}</span>
            </div>
            <p className="text-[11px] leading-relaxed text-fg-muted">
              {detail ?? t(meta.hintKey)}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2 pt-1 w-full">
            {status === 401 ? (
              <Button
                variant="primary"
                size="md"
                onClick={() => navigate(`/login?next=${nextParam}`, { replace: true })}
              >
                <LogIn className="h-3.5 w-3.5" />
                {t("error.actionSignIn")}
              </Button>
            ) : status === 500 ? (
              <Button
                variant="primary"
                size="md"
                onClick={() => (onRetry ? onRetry() : window.location.reload())}
              >
                <RefreshCw className="h-3.5 w-3.5" />
                {t("error.actionReload")}
              </Button>
            ) : (
              <Button variant="primary" size="md" onClick={() => navigate(homePath)}>
                <Home className="h-3.5 w-3.5" />
                {currentUser ? t("error.actionOverview") : t("error.actionHome")}
              </Button>
            )}

            <Button variant="secondary" size="md" onClick={() => navigate(-1)}>
              <ArrowLeft className="h-3.5 w-3.5" />
              {t("error.actionBack")}
            </Button>

            {status === 403 && currentUser && (
              <Button variant="ghost" size="md" onClick={() => navigate("/settings/profile")}>
                {t("error.actionProfile")}
              </Button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
