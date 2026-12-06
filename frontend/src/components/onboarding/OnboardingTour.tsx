import { ArrowLeft, ArrowRight, Check, Compass, Sparkles, X } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { STUDIO_NAV_ITEMS } from "@/components/layout/studioNavigation";
import { Button } from "@/components/ui/primitives";
import { useI18n, type MessageKey } from "@/i18n";
import { cn } from "@/lib/utils";
import { APP_VERSION } from "@/components/settings/aboutContent";
import { hasSeenRelease, RELEASE_SEEN_EVENT } from "@/lib/releaseSeen";
import { useAuthStore } from "@/stores/authStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";

interface TourStep {
  id: string;
  /** Matches [data-tour="..."]; omit for centered welcome/intro step */
  target?: string;
  titleKey: MessageKey;
  descKey: MessageKey;
  placement?: "right" | "bottom" | "left" | "center";
}

const TOUR_STEPS: TourStep[] = [
  {
    id: "welcome",
    titleKey: "tour.welcomeTitle",
    descKey: "tour.welcomeDesc",
    placement: "center",
  },
  {
    id: "workspace",
    target: "sidebar-workspace",
    titleKey: "tour.stepWorkspaceTitle",
    descKey: "tour.stepWorkspaceDesc",
    placement: "right",
  },
  ...STUDIO_NAV_ITEMS.map(({ tourId, tourTitle, tourDescription }): TourStep => ({
    id: tourId,
    target: tourId,
    titleKey: tourTitle,
    descKey: tourDescription,
    placement: "right",
  })),
  {
    id: "upload",
    target: "header-upload",
    titleKey: "tour.stepUploadTitle",
    descKey: "tour.stepUploadDesc",
    placement: "bottom",
  },
];

interface RectBox {
  top: number;
  left: number;
  width: number;
  height: number;
}

function findTourTarget(target: string, vw: number, vh: number): Element | null {
  const candidates = document.querySelectorAll(`[data-tour="${target}"]`);
  for (const el of candidates) {
    const rect = el.getBoundingClientRect();
    if (!rect.width || !rect.height || rect.right <= 0 || rect.left >= vw) continue;
    // The link may sit below the fold of a short, scrollable sidebar.
    const nav = el.closest("nav");
    const scrollable = nav && nav.scrollHeight > nav.clientHeight;
    const bounds = scrollable ? nav.getBoundingClientRect() : rect;
    if (bounds.bottom > 0 && bounds.top < vh) return el;
  }
  return null;
}

export function OnboardingTour() {
  const { t } = useI18n();
  const currentUser = useAuthStore((s) => s.currentUser);
  const { tourOpen, openTour, closeTour, sidebarCollapsed, toggleSidebar } = useWorkspaceStore();

  const [stepIdx, setStepIdx] = useState(0);
  const [rect, setRect] = useState<RectBox | null>(null);
  const cardRef = useRef<HTMLDivElement>(null);
  const [cardHeight, setCardHeight] = useState(0);
  const [measureTick, setMeasureTick] = useState(0);
  const [vw, setVw] = useState(() => (typeof window !== "undefined" ? window.innerWidth : 1280));
  const [vh, setVh] = useState(() => (typeof window !== "undefined" ? window.innerHeight : 800));

  // Auto-launch once right after first registration
  useEffect(() => {
    const uid = currentUser?.user_id;
    if (!uid) return;
    const launch = () => {
      try {
        const pending = localStorage.getItem(`deltarag-tour-pending-${uid}`);
        const done = localStorage.getItem(`deltarag-tour-done-${uid}`);
        if (pending === "1" && !done && hasSeenRelease(APP_VERSION)) {
          localStorage.removeItem(`deltarag-tour-pending-${uid}`);
          openTour();
        }
      } catch {
        // ignore storage errors
      }
    };
    const timer = window.setTimeout(launch, 500);
    window.addEventListener(RELEASE_SEEN_EVENT, launch);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener(RELEASE_SEEN_EVENT, launch);
    };
  }, [currentUser?.user_id, openTour]);

  // Ensure sidebar is expanded while tour is open on desktop, then re-measure after CSS transition
  useEffect(() => {
    if (!tourOpen) return;
    if (sidebarCollapsed && window.innerWidth >= 768) {
      toggleSidebar();
    }
    const t1 = window.setTimeout(() => setMeasureTick((n) => n + 1), 260);
    return () => window.clearTimeout(t1);
  }, [tourOpen, sidebarCollapsed, toggleSidebar]);

  // Keep scrollable sidebar steps, but skip controls absent in this layout.
  const activeSteps = useMemo(() => {
    if (!tourOpen) return TOUR_STEPS;
    return TOUR_STEPS.filter((st) => {
      if (!st.target) return true;
      return Boolean(findTourTarget(st.target, vw, vh));
    });
  }, [tourOpen, sidebarCollapsed, vw, vh, measureTick]);

  const safeIdx = Math.min(stepIdx, Math.max(0, activeSteps.length - 1));
  const currentStep = activeSteps[safeIdx] ?? null;

  useLayoutEffect(() => {
    const card = cardRef.current;
    if (!tourOpen || !currentStep || !card) return;
    const measure = () => setCardHeight(card.offsetHeight);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(card);
    return () => observer.disconnect();
  }, [tourOpen, currentStep]);

  // Reset to step 0 when opened
  useEffect(() => {
    if (tourOpen) {
      setStepIdx(0);
    }
  }, [tourOpen]);

  const finishTour = useCallback(() => {
    const uid = currentUser?.user_id;
    if (uid) {
      try {
        localStorage.setItem(`deltarag-tour-done-${uid}`, "1");
        localStorage.removeItem(`deltarag-tour-pending-${uid}`);
      } catch {
        // ignore
      }
    }
    closeTour();
  }, [closeTour, currentUser?.user_id]);

  // Track target bounding rect on step change / resize / scroll / ResizeObserver
  useEffect(() => {
    if (!tourOpen || !currentStep) {
      setRect(null);
      return;
    }

    const { target } = currentStep;
    if (!target) {
      setVw(window.innerWidth);
      setVh(window.innerHeight);
      setRect(null);
      return;
    }

    const el = findTourTarget(target, window.innerWidth, window.innerHeight);
    el?.scrollIntoView({ block: "nearest" });

    const measure = () => {
      const nextVw = window.innerWidth;
      const nextVh = window.innerHeight;
      setVw(nextVw);
      setVh(nextVh);
      const targetEl = findTourTarget(target, nextVw, nextVh);
      if (!targetEl) {
        setRect(null);
        return;
      }
      const r = targetEl.getBoundingClientRect();
      const pad = 6;
      setRect({
        top: Math.max(4, r.top - pad),
        left: Math.max(4, r.left - pad),
        width: r.width + pad * 2,
        height: r.height + pad * 2,
      });
    };

    measure();
    const raf = window.requestAnimationFrame(measure);
    const settleTimer = window.setTimeout(measure, 240);
    window.addEventListener("resize", measure);
    window.addEventListener("scroll", measure, true);

    let ro: ResizeObserver | null = null;
    if (el && typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(measure);
      ro.observe(el);
    }

    return () => {
      window.cancelAnimationFrame(raf);
      window.clearTimeout(settleTimer);
      window.removeEventListener("resize", measure);
      window.removeEventListener("scroll", measure, true);
      ro?.disconnect();
    };
  }, [tourOpen, currentStep, measureTick]);

  // Keyboard navigation (ArrowLeft / ArrowRight / Enter / Escape)
  useEffect(() => {
    if (!tourOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        finishTour();
      } else if (e.key === "ArrowRight" || e.key === "Enter") {
        e.preventDefault();
        if (safeIdx >= activeSteps.length - 1) finishTour();
        else setStepIdx((i) => i + 1);
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        setStepIdx((i) => Math.max(0, i - 1));
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [tourOpen, safeIdx, activeSteps.length, finishTour]);

  if (!tourOpen || !currentStep) return null;

  const isCentered = !currentStep.target || !rect;
  const cardW = isCentered ? Math.min(420, vw - 32) : Math.min(348, vw - 24);
  const height = cardHeight || (isCentered ? 228 : 206);
  const gap = 14;

  let cardTop = (vh - height) / 2;
  let cardLeft = Math.max(16, (vw - cardW) / 2);

  if (!isCentered && rect) {
    cardTop = rect.top;
    cardLeft = rect.left + rect.width + gap;

    if (currentStep.placement === "bottom" || cardLeft + cardW > vw - 16) {
      cardTop = rect.top + rect.height + gap;
      cardLeft = Math.min(Math.max(12, rect.left + rect.width - cardW), vw - cardW - 12);
      if (cardTop + height > vh - 12) {
        cardTop = rect.top - height - gap;
      }
    } else {
      cardTop = rect.top - 8;
    }
  }
  cardTop = Math.max(12, Math.min(cardTop, vh - height - 12));

  const isFirst = safeIdx === 0;
  const isLast = safeIdx >= activeSteps.length - 1;

  return createPortal(
    <div
      className="fixed inset-0 z-[100] pointer-events-none"
      role="dialog"
      aria-modal="true"
      aria-label={t("tour.badge")}
    >
      {/* Dimmed Backdrop with Animated Rounded Spotlight Cutout */}
      <svg
        className="fixed inset-0 h-full w-full pointer-events-auto"
        onClick={finishTour}
        aria-hidden="true"
      >
        <defs>
          <mask id="deltarag-tour-mask">
            <rect x="0" y="0" width="100%" height="100%" fill="white" />
            {rect && (
              <rect
                x={rect.left}
                y={rect.top}
                width={rect.width}
                height={rect.height}
                rx={12}
                ry={12}
                fill="black"
                style={{ transition: "all 240ms cubic-bezier(0.22, 1, 0.36, 1)" }}
              />
            )}
          </mask>
        </defs>
        <rect
          x="0"
          y="0"
          width="100%"
          height="100%"
          fill="rgba(9, 11, 16, 0.58)"
          mask="url(#deltarag-tour-mask)"
        />
      </svg>

      {/* Glowing Spotlight Ring around Target */}
      {rect && (
        <div
          className="fixed pointer-events-none rounded-xl border-2 border-blue-500/85 dark:border-blue-400/90 shadow-[0_0_0_4px_rgba(59,130,246,0.18)]"
          style={{
            top: rect.top,
            left: rect.left,
            width: rect.width,
            height: rect.height,
            transition: "all 240ms cubic-bezier(0.22, 1, 0.36, 1)",
          }}
        />
      )}

      {/* Floating Tour Popover Card */}
      <div
        ref={cardRef}
        className="fixed pointer-events-auto overflow-y-auto rounded-2xl border border-hairline-strong bg-elevated p-4 sm:p-5 shadow-2xl"
        style={{
          top: cardTop,
          left: cardLeft,
          width: cardW,
          maxHeight: vh - 24,
          transition: "all 240ms cubic-bezier(0.22, 1, 0.36, 1)",
        }}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-blue-500/25 bg-blue-500/10 px-2.5 py-0.5 text-[10.5px] font-medium text-blue-600 dark:text-blue-400">
            <Compass className="h-3 w-3" />
            {t("tour.badge")} · {safeIdx + 1}/{activeSteps.length}
          </span>
          <button
            type="button"
            onClick={finishTour}
            aria-label={t("tour.skip")}
            className="rounded-lg p-1 text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        <h3 className="mt-3 flex items-center gap-1.5 text-[15px] font-semibold text-fg">
          <Sparkles className="h-4 w-4 text-blue-500 shrink-0" />
          <span>{t(currentStep.titleKey)}</span>
        </h3>
        <p className="mt-1.5 text-xs leading-relaxed text-fg-secondary">
          {t(currentStep.descKey)}
        </p>

        {/* Progress Dots */}
        <div className="mt-4 flex items-center justify-between gap-2">
          <div className="flex items-center gap-1">
            {activeSteps.map((st, idx) => (
              <button
                key={st.id}
                type="button"
                onClick={() => setStepIdx(idx)}
                aria-label={`Step ${idx + 1}`}
                className={cn(
                  "h-1.5 rounded-full transition-all cursor-pointer",
                  idx === safeIdx
                    ? "w-5 bg-blue-500 dark:bg-blue-400"
                    : idx < safeIdx
                      ? "w-2 bg-blue-500/45"
                      : "w-1.5 bg-hairline-strong hover:bg-fg-muted",
                )}
              />
            ))}
          </div>
          <span className="hidden sm:inline font-mono text-[10px] text-fg-muted">
            ← / → · Esc
          </span>
        </div>

        {/* Footer Controls */}
        <div className="mt-4 flex items-center justify-between gap-2 border-t border-hairline pt-3">
          <button
            type="button"
            onClick={finishTour}
            className="text-[11.5px] text-fg-muted hover:text-fg transition-colors cursor-pointer"
          >
            {t("tour.skip")}
          </button>

          <div className="flex items-center gap-1.5">
            {safeIdx > 0 && (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => setStepIdx((i) => Math.max(0, i - 1))}
                className="h-7 px-2.5 text-[11.5px]"
              >
                <ArrowLeft className="h-3 w-3" />
                {t("tour.prev")}
              </Button>
            )}
            <Button
              type="button"
              variant="primary"
              size="sm"
              onClick={() => {
                if (isLast) finishTour();
                else setStepIdx((i) => i + 1);
              }}
              className="h-7 px-3 text-[11.5px]"
            >
              {isLast ? (
                <>
                  <Check className="h-3.5 w-3.5" />
                  {t("tour.finish")}
                </>
              ) : (
                <>
                  {isFirst ? t("tour.start") : t("tour.next")}
                  <ArrowRight className="h-3 w-3" />
                </>
              )}
            </Button>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
}
