import { useEffect, useRef } from "react";
import { cn } from "@/lib/utils";

const SPECTRUM_RGB_DARK: [number, number, number][] = [
  [239, 68, 68], // red
  [249, 115, 22], // orange
  [234, 179, 8], // yellow
  [34, 197, 94], // emerald
  [6, 182, 212], // cyan
  [59, 130, 246], // blue
  [139, 92, 246], // violet
];

// Slightly deeper saturation calibrated for crisp legibility on light porcelain surfaces
const SPECTRUM_RGB_LIGHT: [number, number, number][] = [
  [220, 38, 38],
  [234, 88, 12],
  [202, 138, 4],
  [22, 163, 74],
  [8, 145, 178],
  [37, 99, 235],
  [124, 58, 237],
];

const BEAM_GLYPHS = ["─", "═", "━", "›", "»", "·"];
const RAINBOW_GLYPHS = ["@", "#", "%", "=", "+", "*", "~", "·"];
const MATRIX_GLYPHS = [".", "·", ":", "-", "0", "1", "a", "f", "Δ", "░"];
const PRISM_SCALE = 0.7;

interface AsciiPrismCanvasProps {
  className?: string;
}

/**
 * Interactive high-DPI ASCII Prism & Spectral Dispersion animation for the Landing/Login page.
 * Adapts natively to both Light Mode (dark slate ink on porcelain glass) and Dark Mode (luminous white on obsidian).
 * Respects `prefers-reduced-motion` and pauses automatically when the tab is hidden.
 */
export function AsciiPrismCanvas({ className }: AsciiPrismCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const pointerRef = useRef<{ x: number; y: number; active: boolean }>({
    x: 0.5,
    y: 0.5,
    active: false,
  });

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let isDark = document.documentElement.classList.contains("dark");

    const cols = 90;
    const rows = 38;
    const cellW = 8.4;
    const cellH = 12.2;
    const logicalW = Math.ceil(cols * cellW);
    const logicalH = Math.ceil(rows * cellH);

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(logicalW * dpr);
    canvas.height = Math.round(logicalH * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const apexX = 0.5;
    const centerY = 0.48;
    const halfWidth = 0.21 * PRISM_SCALE;
    const halfHeight = 0.38 * PRISM_SCALE;
    const apexY = centerY - halfHeight;
    const leftX = apexX - halfWidth;
    const rightX = apexX + halfWidth;
    const baseY = centerY + halfHeight;

    const pointToSegDist = (
      px: number,
      py: number,
      ax: number,
      ay: number,
      bx: number,
      by: number,
    ) => {
      const dx = bx - ax;
      const dy = by - ay;
      const lenSq = dx * dx + dy * dy || 1;
      const t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / lenSq));
      return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
    };

    const isInsideTriangle = (px: number, py: number) => {
      const d1 = (px - rightX) * (apexY - baseY) - (apexX - rightX) * (py - baseY);
      const d2 = (px - leftX) * (baseY - apexY) - (apexX - leftX) * (py - apexY);
      const d3 = (px - leftX) * (baseY - baseY) - (rightX - leftX) * (py - baseY);
      const hasNeg = d1 < 0 || d2 < 0 || d3 < 0;
      const hasPos = d1 > 0 || d2 > 0 || d3 > 0;
      return !(hasNeg && hasPos);
    };

    const renderFrame = (timeSec: number) => {
      ctx.clearRect(0, 0, logicalW, logicalH);
      ctx.font = '500 10.5px "JetBrains Mono", ui-monospace, SFMono-Regular, monospace';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";

      const inkRgb = isDark ? "255, 255, 255" : "15, 23, 42";
      const mutedRgb = isDark ? "148, 163, 184" : "71, 85, 105";
      const hexRgb = isDark ? "186, 200, 224" : "51, 65, 85";
      const spectrum = isDark ? SPECTRUM_RGB_DARK : SPECTRUM_RGB_LIGHT;

      const ptr = pointerRef.current;
      const tiltY = ptr.active ? (ptr.y - 0.5) * 0.08 : Math.sin(timeSec * 0.7) * 0.015;

      for (let r = 0; r < rows; r++) {
        const ny = (r + 0.5) / rows;
        const py = (r + 0.5) * cellH;

        for (let c = 0; c < cols; c++) {
          const nx = (c + 0.5) / cols;
          const px = (c + 0.5) * cellW;

          const dLeftEdge = pointToSegDist(nx, ny, apexX, apexY, leftX, baseY);
          const dRightEdge = pointToSegDist(nx, ny, apexX, apexY, rightX, baseY);
          const dBaseEdge = pointToSegDist(nx, ny, leftX, baseY, rightX, baseY);
          const minEdge = Math.min(dLeftEdge, dRightEdge, dBaseEdge);
          const inside = isInsideTriangle(nx, ny);

          // 1. Prism wireframe border
          if (minEdge < 0.022) {
            const pulse = 0.75 + 0.25 * Math.sin(timeSec * 2.4 + (nx + ny) * 10);
            let ch = "─";
            if (minEdge === dLeftEdge) ch = "/";
            else if (minEdge === dRightEdge) ch = "\\";
            else ch = "═";
            if (Math.hypot(nx - apexX, ny - apexY) < 0.032) ch = "▲";
            ctx.fillStyle = `rgba(${inkRgb}, ${pulse.toFixed(2)})`;
            ctx.fillText(ch, px, py);
            continue;
          }

          // 2. Incoming light beam
          if (nx < apexX - 0.03 && !inside) {
            const beamY = 0.44 + (nx / 0.37) * 0.14 + tiltY * (1 - nx);
            const distBeam = Math.abs(ny - beamY);
            if (distBeam < 0.038) {
              const flow = Math.floor((nx * 36 - timeSec * 14) % BEAM_GLYPHS.length);
              const idx = (flow + BEAM_GLYPHS.length) % BEAM_GLYPHS.length;
              const intensity = (1 - distBeam / 0.038) * (0.45 + 0.55 * (nx / 0.38));
              ctx.fillStyle = `rgba(${inkRgb}, ${Math.min(1, intensity + 0.15).toFixed(2)})`;
              ctx.fillText(BEAM_GLYPHS[idx], px, py);
              continue;
            }
          }

          // 3. Refracted 7-band rainbow ASCII spectrum
          if (nx > apexX + 0.05 && !inside) {
            const t = Math.max(0, (nx - 0.57) / 0.43);
            const fanCenter = 0.56 + tiltY * 1.4;
            const halfSpread = 0.025 + t * 0.34;
            const rel = (ny - (fanCenter - halfSpread)) / (2 * halfSpread);

            if (rel >= 0 && rel <= 1) {
              const bandIdx = Math.min(6, Math.floor(rel * 7));
              const [rr, gg, bb] = spectrum[bandIdx];
              const wave = Math.sin(nx * 24 - timeSec * 6.5 + bandIdx * 0.7);
              const glyphIdx = Math.min(
                RAINBOW_GLYPHS.length - 1,
                Math.max(
                  0,
                  Math.floor((1 - t * 0.45 + wave * 0.22) * (RAINBOW_GLYPHS.length - 1)),
                ),
              );
              const edgeFade = (1 - Math.abs(rel - 0.5) * 0.45) * (1 - 0.30 * t);
              const alpha = Math.max(0.32, Math.min(0.96, (0.72 + wave * 0.2) * edgeFade));
              ctx.fillStyle = `rgba(${rr}, ${gg}, ${bb}, ${alpha.toFixed(2)})`;
              ctx.fillText(RAINBOW_GLYPHS[RAINBOW_GLYPHS.length - 1 - glyphIdx], px, py);
              continue;
            }
          }

          // 4. Inside prism: Delta symbol + Merkle hash shimmer
          if (inside) {
            const distCenter = Math.hypot(nx - apexX, ny - 0.54);
            if (distCenter < 0.042) {
              ctx.fillStyle = `rgba(${inkRgb}, 0.96)`;
              ctx.fillText("Δ", px, py);
              continue;
            }
            const internalRayY = 0.56 + (nx - 0.36) * 0.06;
            const dRay = Math.abs(ny - internalRayY);
            if (dRay < 0.05) {
              const shimmer = 0.24 + 0.34 * Math.sin(nx * 30 - timeSec * 8);
              ctx.fillStyle = `rgba(${inkRgb}, ${shimmer.toFixed(2)})`;
              ctx.fillText(dRay < 0.02 ? "▒" : "░", px, py);
              continue;
            }
            const hashIdx = Math.abs(Math.floor(c * 7 + r * 13 + timeSec * 2.2)) % 16;
            const hexChar = hashIdx.toString(16);
            const alpha = (isDark ? 0.16 : 0.2) + 0.14 * Math.sin(timeSec * 1.8 + c * 0.5 + r * 0.7);
            ctx.fillStyle = `rgba(${hexRgb}, ${alpha.toFixed(2)})`;
            ctx.fillText(hexChar, px, py);
            continue;
          }

          // 5. Ambient ASCII background field with cursor ripple
          const pointerDist = ptr.active ? Math.hypot(nx - ptr.x, ny - ptr.y) : 1;
          const pointerBoost = ptr.active ? Math.max(0, 0.22 - pointerDist) * 1.15 : 0;
          const wave =
            Math.sin(nx * 9 + timeSec * 0.9) * Math.cos(ny * 7 - timeSec * 0.7) * 0.5 + 0.5;
          if (wave > 0.58 || pointerBoost > 0.05) {
            const mIdx = Math.abs(Math.floor((c * 3 + r * 5 + timeSec * 1.2) % MATRIX_GLYPHS.length));
            const baseA = isDark ? 0.06 : 0.08;
            const alpha = Math.min(0.45, baseA + (wave - 0.5) * 0.18 + pointerBoost);
            ctx.fillStyle = `rgba(${mutedRgb}, ${alpha.toFixed(2)})`;
            ctx.fillText(MATRIX_GLYPHS[mIdx], px, py);
          }
        }
      }
    };

    const obs = new MutationObserver(() => {
      const nextDark = document.documentElement.classList.contains("dark");
      if (nextDark !== isDark) {
        isDark = nextDark;
        if (reducedMotion) renderFrame(1.2);
      }
    });
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });

    let rafId = 0;
    let lastFrameTime = 0;
    const frameIntervalMs = 1000 / 30;

    if (reducedMotion) {
      renderFrame(1.2);
      return () => obs.disconnect();
    }

    const loop = (now: number) => {
      rafId = window.requestAnimationFrame(loop);
      if (document.hidden) return;
      if (now - lastFrameTime < frameIntervalMs) return;
      lastFrameTime = now;
      renderFrame(now / 1000);
    };

    rafId = window.requestAnimationFrame(loop);
    return () => {
      obs.disconnect();
      window.cancelAnimationFrame(rafId);
    };
  }, []);

  return (
    <div
      className={cn("relative w-full select-none", className)}
      onMouseMove={(e) => {
        const rect = e.currentTarget.getBoundingClientRect();
        pointerRef.current = {
          x: (e.clientX - rect.left) / rect.width,
          y: (e.clientY - rect.top) / rect.height,
          active: true,
        };
      }}
      onMouseLeave={() => {
        pointerRef.current.active = false;
      }}
    >
      <canvas
        ref={canvasRef}
        aria-label="Animated ASCII DeltaRAG Prism"
        className="block w-full h-auto"
      />
    </div>
  );
}
