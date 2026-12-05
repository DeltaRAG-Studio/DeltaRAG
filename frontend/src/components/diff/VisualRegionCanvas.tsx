import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Columns2, Maximize2, SlidersHorizontal, X } from "lucide-react";
import { useState } from "react";
import { Badge } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

interface VisualRegionCanvasProps {
  currentUri: string | null;
  prevUri?: string | null;
  caption?: string;
  phashDistance?: number | null;
  matchScore?: number | null;
}

export function VisualRegionCanvas({
  currentUri,
  prevUri,
  caption,
  phashDistance,
  matchScore,
}: VisualRegionCanvasProps) {
  const { t } = useI18n();
  const [compareMode, setCompareMode] = useState<"side" | "slider">("side");
  const [sliderPos, setSliderPos] = useState(50);
  const [lightboxUri, setLightboxUri] = useState<string | null>(null);

  const curSrc = currentUri ? `/${currentUri.replace(/^\//, "")}` : null;
  const prevSrc = prevUri ? `/${prevUri.replace(/^\//, "")}` : null;
  const hasPair = Boolean(curSrc && prevSrc && curSrc !== prevSrc);

  return (
    <div className="space-y-2">
      {hasPair && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            {matchScore != null && (
              <Badge className="font-mono text-[10px]">
                sim {(matchScore * 100).toFixed(1)}%
              </Badge>
            )}
            {phashDistance != null && (
              <Badge className="font-mono text-[10px]">Δ={phashDistance}/64</Badge>
            )}
          </div>
          <div className="inline-flex rounded-md border border-hairline bg-sidebar p-0.5 text-[11px]">
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setCompareMode("side");
              }}
              className={cn(
                "flex items-center gap-1 rounded px-2 py-0.5 cursor-pointer",
                compareMode === "side" ? "bg-card text-fg shadow-2xs" : "text-fg-muted",
              )}
            >
              <Columns2 className="h-3 w-3" /> {t("diff.sideBySide")}
            </button>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setCompareMode("slider");
              }}
              className={cn(
                "flex items-center gap-1 rounded px-2 py-0.5 cursor-pointer",
                compareMode === "slider" ? "bg-card text-fg shadow-2xs" : "text-fg-muted",
              )}
            >
              <SlidersHorizontal className="h-3 w-3" /> {t("diff.curtain")}
            </button>
          </div>
        </div>
      )}

      {hasPair && compareMode === "side" ? (
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <div className="overflow-hidden rounded-md border border-hairline bg-canvas">
            <div className="flex items-center justify-between border-b border-hairline bg-sidebar px-2 py-1 text-[10px] font-medium text-fg-muted">
              <span>{t("diff.before")}</span>
              <button
                type="button"
                aria-label="Inspect before image"
                onClick={(e) => {
                  e.stopPropagation();
                  setLightboxUri(prevSrc);
                }}
                className="hover:text-fg cursor-pointer"
              >
                <Maximize2 className="h-3 w-3" />
              </button>
            </div>
            <img
              src={prevSrc!}
              alt={t("diff.before")}
              loading="lazy"
              className="w-full object-contain max-h-56"
            />
          </div>
          <div className="overflow-hidden rounded-md border border-delta-inserted/35 bg-canvas">
            <div className="flex items-center justify-between border-b border-hairline bg-sidebar px-2 py-1 text-[10px] font-medium text-delta-inserted">
              <span>{t("diff.after")}</span>
              <button
                type="button"
                aria-label="Inspect after image"
                onClick={(e) => {
                  e.stopPropagation();
                  setLightboxUri(curSrc);
                }}
                className="hover:text-fg cursor-pointer"
              >
                <Maximize2 className="h-3 w-3" />
              </button>
            </div>
            <img
              src={curSrc!}
              alt={t("diff.after")}
              loading="lazy"
              className="w-full object-contain max-h-56"
            />
          </div>
        </div>
      ) : hasPair && compareMode === "slider" ? (
        <div
          className="relative overflow-hidden rounded-md border border-hairline bg-canvas select-none"
          onClick={(e) => e.stopPropagation()}
        >
          <img
            src={curSrc!}
            alt={t("diff.after")}
            loading="lazy"
            className="block w-full max-h-64 object-contain"
          />
          <div
            className="pointer-events-none absolute inset-0 overflow-hidden"
            style={{ clipPath: `inset(0 ${100 - sliderPos}% 0 0)` }}
          >
            <img
              src={prevSrc!}
              alt={t("diff.before")}
              loading="lazy"
              className="block h-full w-full object-contain"
            />
          </div>
          <div
            className="pointer-events-none absolute inset-y-0 w-0.5 bg-delta-inserted"
            style={{ left: `${sliderPos}%` }}
          >
            <div className="absolute left-1/2 top-1/2 flex h-7 w-7 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border border-delta-inserted bg-elevated/95 text-delta-inserted shadow-md">
              <SlidersHorizontal className="h-3.5 w-3.5" />
            </div>
          </div>
          <input
            type="range"
            min={0}
            max={100}
            value={sliderPos}
            onChange={(e) => setSliderPos(Number(e.target.value))}
            aria-label={t("diff.curtain")}
            className="absolute inset-0 h-full w-full cursor-ew-resize opacity-0 touch-pan-y"
          />
          <div className="pointer-events-none absolute left-2 top-2 rounded bg-black/65 px-1.5 py-0.5 text-[10px] text-white">
            {t("diff.before")}
          </div>
          <div className="pointer-events-none absolute right-2 top-2 rounded bg-black/65 px-1.5 py-0.5 text-[10px] text-amber-300">
            {t("diff.after")}
          </div>
        </div>
      ) : curSrc ? (
        <div className="group relative overflow-hidden rounded-md border border-hairline bg-canvas">
          <img
            src={curSrc}
            alt={caption || "Visual"}
            loading="lazy"
            className="max-h-56 w-full object-contain"
          />
          <button
            type="button"
            aria-label="Full view"
            onClick={(e) => {
              e.stopPropagation();
              setLightboxUri(curSrc);
            }}
            className="absolute right-2 top-2 rounded-md border border-hairline bg-elevated/90 p-1.5 text-fg-secondary opacity-90 sm:opacity-0 shadow-sm transition-opacity sm:group-hover:opacity-100 hover:text-fg cursor-pointer"
          >
            <Maximize2 className="h-3.5 w-3.5" />
          </button>
        </div>
      ) : null}

      <DialogPrimitive.Root
        open={Boolean(lightboxUri)}
        onOpenChange={(open) => {
          if (!open) setLightboxUri(null);
        }}
      >
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay
            className="dialog-overlay-anim fixed inset-0 z-50 bg-black/80 backdrop-blur-xs"
            onClick={(e) => e.stopPropagation()}
          />
          <DialogPrimitive.Content
            onClick={(e) => e.stopPropagation()}
            className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-8 focus:outline-none pointer-events-none"
          >
            <DialogPrimitive.Title className="sr-only">Visual Preview</DialogPrimitive.Title>
            <DialogPrimitive.Close
              aria-label="Close"
              className="pointer-events-auto absolute right-3 top-3 sm:right-5 sm:top-5 rounded-full bg-white/15 p-2.5 sm:p-2 text-white hover:bg-white/25 transition-colors cursor-pointer"
            >
              <X className="h-5 w-5" />
            </DialogPrimitive.Close>
            {lightboxUri && (
              <img
                src={lightboxUri}
                alt="Full view"
                className="pointer-events-auto max-h-[88dvh] max-w-[94vw] sm:max-w-[90vw] rounded-lg border border-white/15 object-contain shadow-2xl"
              />
            )}
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
    </div>
  );
}
