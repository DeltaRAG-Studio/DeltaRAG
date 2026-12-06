import type { ReactNode } from "react";
import { AsciiRefraction } from "./AsciiRefraction";

interface PrismAuthShellProps {
  children: ReactNode;
  caption?: string;
  highlights?: string[];
  studioLabel?: string;
}

/**
 * Precision two-panel optical auth frame:
 * - Desktop: Left optical chamber showcases the interactive ASCII prism refraction
 *   with editorial caption & capability pills; Right panel provides a distraction-free
 *   high-contrast form surface.
 * - Mobile / Tablet: Collapses into a clean single card topped by a compact optical prism strip.
 */
export function PrismAuthShell({
  children,
  caption,
  highlights = [],
  studioLabel = "DELTARAG STUDIO · PRISM",
}: PrismAuthShellProps) {
  return (
    <div className="relative mx-auto w-full max-w-[440px] lg:max-w-[920px]">
      {/* Whisper-soft ambient prism glow behind the floating card */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -inset-6 -z-10 rounded-[36px] opacity-35 blur-3xl dark:opacity-25"
        style={{
          background:
            "radial-gradient(60% 55% at 28% 50%, rgba(99, 102, 241, 0.16), transparent 70%), radial-gradient(50% 55% at 52% 45%, rgba(14, 165, 233, 0.11), transparent 72%)",
        }}
      />

      <div className="relative overflow-hidden rounded-[22px] border border-hairline-strong/65 bg-card shadow-[0_1px_2px_rgba(15,23,42,0.04),0_20px_50px_-16px_rgba(15,23,42,0.12)] dark:border-white/[0.09] dark:shadow-[0_1px_2px_rgba(0,0,0,0.5),0_28px_64px_-18px_rgba(0,0,0,0.72)] lg:grid lg:min-h-[540px] lg:grid-cols-[1.06fr_1fr]">
        {/* Subtle top specular rim in dark mode */}
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-0 top-0 z-20 hidden h-px bg-gradient-to-r from-transparent via-white/18 to-transparent dark:block"
        />

        {/* Mobile / Tablet compact prism header */}
        <div className="relative h-[116px] overflow-hidden border-b border-hairline bg-gradient-to-b from-[#f5f7fb] to-[#eef2f7] dark:from-[#101218] dark:to-[#0b0d12] lg:hidden">
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 opacity-45 dark:opacity-35"
            style={{
              backgroundImage:
                "radial-gradient(circle, currentColor 0.75px, transparent 0.75px)",
              backgroundSize: "18px 18px",
              maskImage:
                "radial-gradient(ellipse 80% 80% at 50% 50%, black 25%, transparent 100%)",
              WebkitMaskImage:
                "radial-gradient(ellipse 80% 80% at 50% 50%, black 25%, transparent 100%)",
            }}
          />
          <AsciiRefraction className="relative z-10 h-full w-full" interactive={false} />
        </div>

        {/* Desktop Left Panel: Dedicated Optical Prism Chamber */}
        <aside className="relative hidden flex-col justify-between overflow-hidden border-r border-hairline bg-gradient-to-b from-[#f7f9fc] via-[#f2f5fa] to-[#edf1f7] dark:from-[#11131a] dark:via-[#0d0f15] dark:to-[#0a0c11] lg:flex">
          {/* Fine architectural dot-grid recessed in the optical chamber */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 text-slate-900/[0.08] dark:text-white/[0.07]"
            style={{
              backgroundImage:
                "radial-gradient(circle, currentColor 0.85px, transparent 0.85px)",
              backgroundSize: "20px 20px",
              maskImage:
                "radial-gradient(ellipse 85% 78% at 50% 48%, black 35%, transparent 100%)",
              WebkitMaskImage:
                "radial-gradient(ellipse 85% 78% at 50% 48%, black 35%, transparent 100%)",
            }}
          />

          {/* Top optical chamber label */}
          <div className="relative z-10 flex items-center justify-between px-8 pt-7">
            <div className="inline-flex items-center gap-2 font-mono text-[10.5px] font-medium tracking-[0.14em] text-fg-muted uppercase">
              <span
                aria-hidden="true"
                className="h-1.5 w-1.5 rounded-full bg-gradient-to-tr from-indigo-500 via-cyan-400 to-emerald-400"
              />
              <span>{studioLabel}</span>
            </div>
            <span className="font-mono text-[10px] text-fg-muted/70">Δ · λ</span>
          </div>

          {/* Center interactive ASCII optical refraction stage */}
          <div className="relative z-10 flex flex-1 items-center justify-center px-2 py-2">
            <AsciiRefraction className="h-[272px] w-full" />
          </div>

          {/* Bottom editorial caption & capability pills */}
          <div className="relative z-10 space-y-3.5 px-8 pb-8 pt-1">
            <div
              aria-hidden="true"
              className="h-[2px] w-11 rounded-full opacity-80"
              style={{
                background:
                  "linear-gradient(90deg, #e11d48, #f59e0b, #10b981, #06b6d4, #6366f1, #8b5cf6)",
              }}
            />
            {caption && (
              <p className="max-w-[34ch] text-[14.5px] font-medium leading-relaxed tracking-[-0.01em] text-fg">
                {caption}
              </p>
            )}
            {highlights.length > 0 && (
              <div className="flex flex-wrap gap-1.5 pt-0.5">
                {highlights.map((item) => (
                  <span
                    key={item}
                    className="inline-flex items-center rounded-full border border-hairline bg-card/75 px-2.5 py-1 text-[11px] font-medium text-fg-secondary shadow-2xs backdrop-blur-xs dark:bg-white/[0.04] dark:shadow-none"
                  >
                    {item}
                  </span>
                ))}
              </div>
            )}
          </div>
        </aside>

        {/* Right Panel: Crisp Distraction-Free Auth Surface */}
        <section className="relative flex flex-col justify-center bg-card px-6 py-7 sm:px-9 sm:py-9 lg:px-10 lg:py-10">
          <div className="mx-auto w-full max-w-[368px]">{children}</div>
        </section>
      </div>
    </div>
  );
}
