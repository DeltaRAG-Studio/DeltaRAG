import { cn } from "@/lib/utils";

interface PrismHeroArtProps {
  className?: string;
}

const RAINBOW_BANDS = [
  {
    color: "#ef4444",
    poly: "331,165 548,120 548,132 332,167.5",
    ray: { x1: 331, y1: 166.2, x2: 548, y2: 126 },
    delay: "0s",
  },
  {
    color: "#f97316",
    poly: "332,167.5 548,132 548,144 333,170",
    ray: { x1: 332, y1: 168.7, x2: 548, y2: 138 },
    delay: "-0.32s",
  },
  {
    color: "#eab308",
    poly: "333,170 548,144 548,156 333.5,172.8",
    ray: { x1: 333, y1: 171.4, x2: 548, y2: 150 },
    delay: "-0.64s",
  },
  {
    color: "#22c55e",
    poly: "333.5,172.8 548,156 548,168 333.5,175.6",
    ray: { x1: 333.5, y1: 174.2, x2: 548, y2: 162 },
    delay: "-0.96s",
  },
  {
    color: "#06b6d4",
    poly: "333.5,175.6 548,168 548,180 333,178.4",
    ray: { x1: 333, y1: 177.0, x2: 548, y2: 174 },
    delay: "-1.28s",
  },
  {
    color: "#3b82f6",
    poly: "333,178.4 548,180 548,192 332,181",
    ray: { x1: 332, y1: 179.7, x2: 548, y2: 186 },
    delay: "-1.60s",
  },
  {
    color: "#8b5cf6",
    poly: "332,181 548,192 548,204 331,183.5",
    ray: { x1: 331, y1: 182.2, x2: 548, y2: 198 },
    delay: "-1.92s",
  },
] as const;

/**
 * Clean, theme-aware DeltaRAG Prism + Stacked Documents + Magnifying Lens + Flowing Rainbow Dispersion SVG.
 * Adapts natively to both Light Mode (deep slate ink) and Dark Mode (luminous white ink).
 */
export function PrismHeroArt({ className }: PrismHeroArtProps) {
  return (
    <svg
      viewBox="0 0 560 264"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      role="img"
      aria-label="DeltaRAG Prism Spectrum"
      className={cn("select-none text-slate-900 dark:text-white", className)}
    >
      <defs>
        <linearGradient
          id="prism-beam-in"
          x1="12"
          y1="124"
          x2="207"
          y2="152"
          gradientUnits="userSpaceOnUse"
        >
          <stop offset="0%" stopColor="currentColor" stopOpacity="0.12" />
          <stop offset="70%" stopColor="currentColor" stopOpacity="0.86" />
          <stop offset="100%" stopColor="currentColor" stopOpacity="1" />
        </linearGradient>
        <linearGradient
          id="prism-glass"
          x1="274"
          y1="26"
          x2="274"
          y2="232"
          gradientUnits="userSpaceOnUse"
        >
          <stop offset="0%" stopColor="currentColor" stopOpacity="0.08" />
          <stop offset="100%" stopColor="currentColor" stopOpacity="0.015" />
        </linearGradient>
        <linearGradient id="prism-rainbow-shimmer" x1="0%" y1="0%" x2="100%" y2="0%">
          <stop offset="0%" stopColor="#ffffff" stopOpacity="0" />
          <stop offset="35%" stopColor="#ffffff" stopOpacity="0.16" />
          <stop offset="50%" stopColor="#ffffff" stopOpacity="0.52" />
          <stop offset="65%" stopColor="#ffffff" stopOpacity="0.16" />
          <stop offset="100%" stopColor="#ffffff" stopOpacity="0" />
        </linearGradient>
        <clipPath id="prism-rainbow-fan-clip">
          <polygon points="331,165 548,120 548,204 331,183.5" />
        </clipPath>
      </defs>

      {/* Incoming Light Beam hitting the left prism edge cleanly */}
      <line
        x1="12"
        y1="124"
        x2="207"
        y2="152"
        stroke="url(#prism-beam-in)"
        strokeWidth="2.6"
        strokeLinecap="round"
      />
      <line
        x1="12"
        y1="124"
        x2="207"
        y2="152"
        stroke="currentColor"
        strokeOpacity="0.65"
        strokeWidth="1.4"
        className="anim-beam-dash"
      />

      {/* 7-Band Refracted Rainbow Spectrum with Flowing Light Waves */}
      <g className="anim-spectrum">
        {RAINBOW_BANDS.map((band) => (
          <polygon key={band.color} points={band.poly} fill={band.color} opacity="0.88" />
        ))}
      </g>

      {/* Flowing Optical Pulses & Specular Wave Clipped Inside the Rainbow Fan */}
      <g clipPath="url(#prism-rainbow-fan-clip)">
        {RAINBOW_BANDS.map((band) => (
          <line
            key={`flow-${band.color}`}
            x1={band.ray.x1}
            y1={band.ray.y1}
            x2={band.ray.x2}
            y2={band.ray.y2}
            stroke="#ffffff"
            strokeOpacity="0.55"
            strokeWidth="3.2"
            strokeLinecap="round"
            className="anim-rainbow-ray"
            style={{ animationDelay: band.delay }}
          />
        ))}
        <rect
          x="320"
          y="112"
          width="110"
          height="104"
          fill="url(#prism-rainbow-shimmer)"
          className="anim-rainbow-wave"
        />
        <rect
          x="320"
          y="112"
          width="110"
          height="104"
          fill="url(#prism-rainbow-shimmer)"
          className="anim-rainbow-wave"
          style={{ animationDelay: "-1.6s" }}
        />
      </g>

      {/* Subtle Internal Dispersion Ray */}
      <polygon points="207,152 316,166 316,182" fill="currentColor" opacity="0.09" />

      {/* Outer Triangular Prism (Δ) */}
      <polygon
        points="274,24 166,232 382,232"
        fill="url(#prism-glass)"
        stroke="currentColor"
        strokeWidth="4"
        strokeLinejoin="round"
      />

      {/* Balanced Stacked Versioned Documents centered inside Prism */}
      <g transform="translate(236, 128)">
        <rect
          x="18"
          y="-12"
          width="48"
          height="60"
          rx="9"
          fill="currentColor"
          opacity="0.18"
        />
        <rect
          x="9"
          y="-6"
          width="48"
          height="60"
          rx="9"
          fill="currentColor"
          opacity="0.44"
        />
        <rect x="0" y="0" width="48" height="60" rx="9" fill="currentColor" />
        {/* Clean theme-aware cutout lines */}
        <rect
          x="11"
          y="17"
          width="26"
          height="4.5"
          rx="2.25"
          className="fill-white dark:fill-[#07090e]"
        />
        <rect
          x="11"
          y="28"
          width="19"
          height="4.5"
          rx="2.25"
          className="fill-white dark:fill-[#07090e]"
        />
        <rect
          x="11"
          y="39"
          width="22"
          height="3.5"
          rx="1.75"
          opacity="0.65"
          className="fill-white dark:fill-[#07090e]"
        />
      </g>

      {/* Crisp Magnifying Lens positioned close beside the Stacked Documents */}
      <g>
        <circle
          cx="316"
          cy="174"
          r="19"
          className="fill-white/92 dark:fill-[#07090e]/92"
          stroke="currentColor"
          strokeWidth="4.2"
        />
        <circle cx="310" cy="168" r="3.4" fill="currentColor" opacity="0.22" />
        <line
          x1="329.5"
          y1="187.5"
          x2="345"
          y2="203"
          stroke="currentColor"
          strokeWidth="5.4"
          strokeLinecap="round"
        />
      </g>
    </svg>
  );
}
