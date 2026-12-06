import { useEffect, useRef } from "react";
import { cn } from "@/lib/utils";

const SPECTRUM_RGB_DARK: [number, number, number][] = [
  [248, 113, 113], // coral red
  [251, 146, 60], // orange
  [250, 204, 21], // yellow
  [52, 211, 153], // emerald
  [34, 211, 238], // cyan
  [96, 165, 250], // blue
  [167, 139, 250], // violet
];

const SPECTRUM_RGB_LIGHT: [number, number, number][] = [
  [220, 38, 38],
  [234, 88, 12],
  [202, 138, 4],
  [16, 163, 74],
  [8, 145, 178],
  [37, 99, 235],
  [124, 58, 237],
];

const BEAM_GLYPHS = ["─", "═", "━", "›", "»", "·"];
const RAINBOW_GLYPHS = ["@", "#", "%", "=", "+", "*", "~", "·"];
const MATRIX_GLYPHS = [".", "·", ":", "-", "0", "1", "a", "f", "Δ", "░"];

const ALPHA_STEPS = 6;
const RAINBOW_ALPHA_LEVELS = [0.16, 0.30, 0.46, 0.62, 0.78, 0.92];
const INK_ALPHA_LEVELS = [0.22, 0.38, 0.56, 0.72, 0.86, 0.96];
const HEX_ALPHA_LEVELS = [0.10, 0.16, 0.22, 0.28];
const MUTED_ALPHA_LEVELS = [0.06, 0.12, 0.20, 0.28];

interface CanvasPalette {
  spectrum: string[][];
  ink: string[];
  hex: string[];
  muted: string[];
}

function buildPalette(isDark: boolean): CanvasPalette {
  const rgbList = isDark ? SPECTRUM_RGB_DARK : SPECTRUM_RGB_LIGHT;
  const inkRgb = isDark ? "255,255,255" : "15,23,42";
  const hexRgb = isDark ? "186,200,224" : "51,65,85";
  const mutedRgb = isDark ? "148,163,184" : "71,85,105";
  const lightScale = isDark ? 1 : 0.88;

  return {
    spectrum: rgbList.map(([r, g, b]) =>
      RAINBOW_ALPHA_LEVELS.map((a) => `rgba(${r},${g},${b},${(a * lightScale).toFixed(2)})`),
    ),
    ink: INK_ALPHA_LEVELS.map((a) => `rgba(${inkRgb},${a.toFixed(2)})`),
    hex: HEX_ALPHA_LEVELS.map((a) => `rgba(${hexRgb},${(isDark ? a : a * 1.15).toFixed(2)})`),
    muted: MUTED_ALPHA_LEVELS.map((a) => `rgba(${mutedRgb},${(isDark ? a : a * 1.15).toFixed(2)})`),
  };
}

function quantizeBucket(alpha: number, maxBuckets: number): number {
  const idx = Math.floor(Math.max(0, Math.min(0.999, alpha)) * maxBuckets);
  return idx;
}

function easeOutCubic(x: number): number {
  const t = Math.max(0, Math.min(1, x));
  return 1 - (1 - t) * (1 - t) * (1 - t);
}

function smoothstep(edge0: number, edge1: number, x: number): number {
  const t = Math.max(0, Math.min(1, (x - edge0) / (edge1 - edge0 || 1)));
  return t * t * (3 - 2 * t);
}

function pointToSegDistSq(
  px: number,
  py: number,
  ax: number,
  ay: number,
  bx: number,
  by: number,
): number {
  const dx = bx - ax;
  const dy = by - ay;
  const lenSq = dx * dx + dy * dy || 1;
  const t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / lenSq));
  const rx = px - (ax + t * dx);
  const ry = py - (ay + t * dy);
  return rx * rx + ry * ry;
}

function isInsideTriangle(
  px: number,
  py: number,
  ax: number,
  ay: number,
  lx: number,
  rx: number,
  by: number,
): boolean {
  const d1 = (px - rx) * (ay - by) - (ax - rx) * (py - by);
  const d2 = (px - lx) * (by - ay) - (ax - lx) * (py - ay);
  const d3 = (rx - lx) * (by - py);
  const hasNeg = d1 < 0 || d2 < 0 || d3 < 0;
  const hasPos = d1 > 0 || d2 > 0 || d3 > 0;
  return !(hasNeg && hasPos);
}

interface AsciiPrismCanvasProps {
  className?: string;
  /**
   * - `"classic"` (default): compact left-panel ASCII prism matching v0.2.4.
   * - `"experimental"`: full-viewport optical stage with straight ASCII rainbow rays crossing into the right auth card.
   */
  mode?: "classic" | "experimental";
  /** Fired once when the experimental rainbow dispersion sweeps into the right auth zone. */
  onBeamReachRight?: () => void;
}

export function AsciiPrismCanvas({
  className,
  mode = "classic",
  onBeamReachRight,
}: AsciiPrismCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const pointerRef = useRef<{ x: number; y: number; active: boolean; tilt: number }>({
    x: 0.5,
    y: 0.5,
    active: false,
    tilt: 0,
  });
  const onBeamReachRightRef = useRef(onBeamReachRight);
  onBeamReachRightRef.current = onBeamReachRight;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d", { alpha: true });
    if (!ctx) return;

    const isExp = mode === "experimental";
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let isDark = document.documentElement.classList.contains("dark");
    let palette = buildPalette(isDark);

    const cellW = isExp ? 10.6 : 8.6;
    const cellH = isExp ? 15.2 : 12.6;
    let logicalW = isExp ? 1280 : Math.ceil(88 * cellW);
    let logicalH = isExp ? 800 : Math.ceil(36 * cellH);
    let cols = isExp ? 120 : 88;
    let rows = isExp ? 52 : 36;

    const configureSize = () => {
      // Cap DPR at 1.5 to prevent massive Retina backing-store allocations & Safari memory bloat
      const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      if (isExp) {
        const rect = canvas.getBoundingClientRect();
        if (rect.width < 40 || rect.height < 40) return;
        logicalW = Math.round(rect.width);
        logicalH = Math.round(rect.height);
        cols = Math.max(54, Math.floor(logicalW / cellW));
        rows = Math.max(26, Math.floor(logicalH / cellH));
      } else {
        cols = 88;
        rows = 36;
        logicalW = Math.ceil(cols * cellW);
        logicalH = Math.ceil(rows * cellH);
      }
      const targetW = Math.round(logicalW * dpr);
      const targetH = Math.round(logicalH * dpr);
      if (canvas.width !== targetW || canvas.height !== targetH) {
        canvas.width = targetW;
        canvas.height = targetH;
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.font = '500 10.5px "JetBrains Mono", ui-monospace, SFMono-Regular, monospace';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
    };

    let beamNotified = false;
    const startWallTime = performance.now();

    const renderFrame = (timeSec: number, introElapsedSec: number) => {
      ctx.clearRect(0, 0, logicalW, logicalH);
      if (logicalW < 60 || logicalH < 60) return;

      const inProgress = !isExp || reducedMotion ? 1 : easeOutCubic(introElapsedSec / 0.40);
      const prismProgress = !isExp || reducedMotion ? 1 : easeOutCubic((introElapsedSec - 0.08) / 0.42);
      const rainbowProgress = !isExp || reducedMotion ? 1 : easeOutCubic((introElapsedSec - 0.24) / 1.05);

      if (isExp && !beamNotified && (reducedMotion || rainbowProgress >= 0.34)) {
        beamNotified = true;
        onBeamReachRightRef.current?.();
      }

      const ptr = pointerRef.current;
      const targetTilt = ptr.active
        ? (ptr.y - 0.5) * (isExp ? 0.045 : 0.07)
        : Math.sin(timeSec * 0.65) * 0.012;
      ptr.tilt += (targetTilt - ptr.tilt) * (reducedMotion ? 1 : 0.1);
      const tiltY = ptr.tilt;

      // Prism geometry (pixel space)
      const apexPxX = isExp ? logicalW * 0.258 : logicalW * 0.5;
      const triH = isExp
        ? Math.min(logicalH * 0.38, logicalW * 0.22, 316)
        : logicalH * 0.54;
      const triHalfBase = triH / Math.sqrt(3);
      const apexPxY = isExp
        ? Math.max(logicalH * 0.16, logicalH * 0.43 - triH * 0.5)
        : logicalH * 0.48 - triH * 0.5;
      const basePxY = apexPxY + triH;
      const leftPxX = apexPxX - triHalfBase;
      const rightPxX = apexPxX + triHalfBase;

      const entryFrac = 0.58;
      const entryPxX = apexPxX + (leftPxX - apexPxX) * entryFrac;
      const entryPxY = apexPxY + (basePxY - apexPxY) * entryFrac;
      const exitFrac = 0.60;
      const exitPxX = apexPxX + (rightPxX - apexPxX) * exitFrac;
      const exitPxY = apexPxY + (basePxY - apexPxY) * exitFrac;

      const edgeBandPx = isExp ? 9.5 : 8.5;
      const edgeBandSq = edgeBandPx * edgeBandPx;
      const bboxMinX = leftPxX - edgeBandPx - 2;
      const bboxMaxX = rightPxX + edgeBandPx + 2;
      const bboxMinY = apexPxY - edgeBandPx - 2;
      const bboxMaxY = basePxY + edgeBandPx + 2;

      const beamEndPxX = entryPxX * inProgress;
      const rainbowReachPxX = exitPxX + (logicalW - exitPxX) * rainbowProgress;
      const beamStartY = entryPxY - triH * 0.22 + tiltY * logicalH * 0.75;
      const beamHalfH = isExp ? 16 : 14;

      // Strictly straight-line rainbow fan parameters (linear in t -> zero curvature!)
      const targetCenterY = isExp
        ? logicalH * 0.50 + tiltY * logicalH * 0.65
        : exitPxY + triH * 0.08 + tiltY * logicalH * 0.65;
      const rainbowSpanX = Math.max(1, logicalW - exitPxX);
      const rainbowStartHalf = isExp ? 14 : 10;
      const rainbowExpandHalf = isExp ? logicalH * 0.66 : logicalH * 0.34;

      const centerDeltaX = apexPxX;
      const centerDeltaY = apexPxY + triH * 0.60;

      const spectrumPalette = palette.spectrum;
      const inkPalette = palette.ink;
      const hexPalette = palette.hex;
      const mutedPalette = palette.muted;

      let lastStyle = "";
      const setStyle = (style: string) => {
        if (style !== lastStyle) {
          ctx.fillStyle = style;
          lastStyle = style;
        }
      };

      for (let r = 0; r < rows; r++) {
        const py = (r + 0.5) * cellH;
        const ny = py / logicalH;
        const inTriBboxY = py >= bboxMinY && py <= bboxMaxY;

        for (let c = 0; c < cols; c++) {
          const px = (c + 0.5) * cellW;
          const nx = px / logicalW;

          // Only run triangle geometry checks inside the triangle's tight bounding box
          let inside = false;
          if (inTriBboxY && px >= bboxMinX && px <= bboxMaxX) {
            const dLeftSq = pointToSegDistSq(px, py, apexPxX, apexPxY, leftPxX, basePxY);
            const dRightSq = pointToSegDistSq(px, py, apexPxX, apexPxY, rightPxX, basePxY);
            const dBaseSq = pointToSegDistSq(px, py, leftPxX, basePxY, rightPxX, basePxY);
            const minSq = dLeftSq < dRightSq ? (dLeftSq < dBaseSq ? dLeftSq : dBaseSq) : (dRightSq < dBaseSq ? dRightSq : dBaseSq);

            if (minSq < edgeBandSq && prismProgress > 0.01) {
              const pulse = (0.70 + 0.30 * Math.sin(timeSec * 2.2 + (nx + ny) * 10)) * prismProgress;
              let ch = "═";
              if (minSq === dLeftSq) ch = "/";
              else if (minSq === dRightSq) ch = "\\";
              if ((px - apexPxX) * (px - apexPxX) + (py - apexPxY) * (py - apexPxY) < 196) ch = "▲";
              setStyle(inkPalette[quantizeBucket(pulse, ALPHA_STEPS)]);
              ctx.fillText(ch, px, py);
              continue;
            }

            inside = isInsideTriangle(px, py, apexPxX, apexPxY, leftPxX, rightPxX, basePxY);
            if (inside && prismProgress > 0.05) {
              const dxCenter = px - centerDeltaX;
              const dyCenter = py - centerDeltaY;
              if (dxCenter * dxCenter + dyCenter * dyCenter < 225) {
                setStyle(inkPalette[ALPHA_STEPS - 1]);
                ctx.fillText("Δ", px, py);
                continue;
              }
              const uIn = Math.max(0, Math.min(1, (px - entryPxX) / Math.max(1, exitPxX - entryPxX)));
              const internalRayY = entryPxY + (exitPxY - entryPxY) * uIn;
              const dRay = Math.abs(py - internalRayY);
              if (dRay < 14 && inProgress > 0.7) {
                const shimmer = (0.28 + 0.32 * Math.sin(nx * 36 - timeSec * 7.5)) * prismProgress;
                setStyle(inkPalette[quantizeBucket(shimmer, ALPHA_STEPS)]);
                ctx.fillText(dRay < 6 ? "▒" : "░", px, py);
                continue;
              }
              const hashIdx = ((c * 7 + r * 13 + Math.floor(timeSec * 2.1)) & 15);
              const alpha = (0.45 + 0.45 * Math.sin(timeSec * 1.8 + c * 0.5 + r * 0.7)) * prismProgress;
              setStyle(hexPalette[quantizeBucket(alpha, HEX_ALPHA_LEVELS.length)]);
              ctx.fillText(hashIdx.toString(16), px, py);
              continue;
            }
          }

          // 2. Incoming straight white/ink beam from left edge into prism
          if (px < entryPxX + 2 && px <= beamEndPxX) {
            const u = px / Math.max(1, entryPxX);
            const beamY = beamStartY + (entryPxY - beamStartY) * u;
            const distBeam = Math.abs(py - beamY);
            if (distBeam < beamHalfH) {
              const flow = Math.floor((c * 0.7 - timeSec * 14) % BEAM_GLYPHS.length);
              const idx = (flow + BEAM_GLYPHS.length) % BEAM_GLYPHS.length;
              const fadeIn = smoothstep(0.0, 0.16, u);
              const crest = isExp && !reducedMotion && inProgress < 1 && Math.abs(px - beamEndPxX) < 34 ? 0.32 : 0;
              const intensity = (1 - distBeam / beamHalfH) * (0.42 + 0.58 * u) * fadeIn + crest;
              setStyle(inkPalette[quantizeBucket(intensity, ALPHA_STEPS)]);
              ctx.fillText(BEAM_GLYPHS[idx], px, py);
              continue;
            }
          }

          // 3. Strictly STRAIGHT-LINE 7-band ASCII rainbow stream
          if (px > exitPxX - 4 && px <= rainbowReachPxX) {
            const t = (px - exitPxX) / rainbowSpanX;
            const fanCenterY = exitPxY + (targetCenterY - exitPxY) * t;
            const halfSpread = rainbowStartHalf + t * rainbowExpandHalf;
            const topY = fanCenterY - halfSpread;
            if (py >= topY && py <= fanCenterY + halfSpread) {
              const rel = (py - topY) / (2 * halfSpread);
              const bandIdx = rel >= 1 ? 6 : Math.floor(rel * 7);
              const wave = Math.sin(nx * 26 - timeSec * 5.6 + bandIdx * 0.72);

              const rightSoften = isExp ? 1 - 0.28 * smoothstep(0.50, 0.76, nx) : 1;
              const rightFade = 1 - smoothstep(isExp ? 0.90 : 0.84, 1.0, nx);
              const edgeFade = (1 - Math.abs(rel - 0.5) * 0.34) * rightSoften * rightFade;

              const crestDist = rainbowReachPxX - px;
              const crestBoost =
                isExp && !reducedMotion && rainbowProgress < 0.99 && crestDist >= 0 && crestDist < 68
                  ? (1 - crestDist / 68) * 0.36
                  : 0;

              const alpha = (0.74 + wave * 0.18 + crestBoost) * edgeFade;
              if (alpha > 0.08) {
                const glyphIdx = Math.min(
                  RAINBOW_GLYPHS.length - 1,
                  Math.max(
                    0,
                    Math.floor((1 - t * 0.45 + wave * 0.20 + crestBoost * 0.35) * (RAINBOW_GLYPHS.length - 1)),
                  ),
                );
                setStyle(spectrumPalette[bandIdx][quantizeBucket(alpha, ALPHA_STEPS)]);
                ctx.fillText(RAINBOW_GLYPHS[RAINBOW_GLYPHS.length - 1 - glyphIdx], px, py);
                continue;
              }
            }
          }

          // 4. Subtle ambient ASCII texture localized around the prism
          if (!isExp || nx < 0.54) {
            const dxP = (px - apexPxX) / (triH * 1.35);
            const dyP = (py - (apexPxY + triH * 0.55)) / (triH * 1.15);
            const distSqP = dxP * dxP + dyP * dyP;
            if (distSqP < 1.65) {
              const wave = Math.sin(nx * 12 + timeSec * 0.85) * Math.cos(ny * 9 - timeSec * 0.65) * 0.5 + 0.5;
              if (wave > 0.66) {
                const mIdx = (c * 3 + r * 5 + Math.floor(timeSec * 1.1)) % MATRIX_GLYPHS.length;
                const proxFade = 1 - smoothstep(0.45, 1.65, distSqP);
                const strength = (wave - 0.55) * 1.8 * proxFade;
                if (strength > 0.08) {
                  setStyle(mutedPalette[quantizeBucket(strength, MUTED_ALPHA_LEVELS.length)]);
                  ctx.fillText(MATRIX_GLYPHS[mIdx], px, py);
                }
              }
            }
          }
        }
      }
    };

    const onPointerMove = (e: PointerEvent) => {
      if (isExp) {
        pointerRef.current.x = e.clientX / Math.max(1, window.innerWidth);
        pointerRef.current.y = e.clientY / Math.max(1, window.innerHeight);
      } else {
        const rect = canvas.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) return;
        pointerRef.current.x = (e.clientX - rect.left) / rect.width;
        pointerRef.current.y = (e.clientY - rect.top) / rect.height;
      }
      pointerRef.current.active = true;
    };
    const onPointerLeave = () => {
      pointerRef.current.active = false;
    };

    const obs = new MutationObserver(() => {
      const nextDark = document.documentElement.classList.contains("dark");
      if (nextDark !== isDark) {
        isDark = nextDark;
        palette = buildPalette(isDark);
        if (reducedMotion) renderFrame(1.2, 5);
      }
    });
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });

    configureSize();
    let ro: ResizeObserver | null = null;
    if (isExp) {
      ro = new ResizeObserver(() => {
        configureSize();
        if (reducedMotion) renderFrame(1.2, 5);
      });
      ro.observe(canvas);
    }

    const pointerTarget: EventTarget = isExp ? window : canvas;
    pointerTarget.addEventListener("pointermove", onPointerMove as EventListener, { passive: true });
    if (isExp) {
      document.addEventListener("mouseleave", onPointerLeave);
    } else {
      canvas.addEventListener("pointerleave", onPointerLeave);
    }

    if (reducedMotion) {
      renderFrame(1.2, 5);
      return () => {
        obs.disconnect();
        ro?.disconnect();
        pointerTarget.removeEventListener("pointermove", onPointerMove as EventListener);
        if (isExp) document.removeEventListener("mouseleave", onPointerLeave);
        else canvas.removeEventListener("pointerleave", onPointerLeave);
        canvas.width = 0;
        canvas.height = 0;
      };
    }

    let rafId = 0;
    let lastFrameTime = 0;
    // 18 FPS (~56ms): authentic crisp ASCII motion with ~50% lower CPU/GPU & memory pressure
    const frameIntervalMs = 56;

    const loop = (now: number) => {
      rafId = window.requestAnimationFrame(loop);
      if (document.hidden) return;
      if (now - lastFrameTime < frameIntervalMs) return;
      lastFrameTime = now;
      renderFrame(now / 1000, (now - startWallTime) / 1000);
    };

    rafId = window.requestAnimationFrame(loop);
    return () => {
      window.cancelAnimationFrame(rafId);
      obs.disconnect();
      ro?.disconnect();
      pointerTarget.removeEventListener("pointermove", onPointerMove as EventListener);
      if (isExp) document.removeEventListener("mouseleave", onPointerLeave);
      else canvas.removeEventListener("pointerleave", onPointerLeave);
      // Explicitly release canvas GPU backing buffer on unmount
      canvas.width = 0;
      canvas.height = 0;
    };
  }, [mode]);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      className={cn(
        mode === "experimental"
          ? "pointer-events-none block h-full w-full select-none"
          : "block h-auto w-full select-none",
        className,
      )}
    />
  );
}
