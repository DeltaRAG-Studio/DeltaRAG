import type { KeyboardEvent } from "react";

export function activateChartTarget(event: KeyboardEvent<SVGElement>, activate: () => void) {
  if (event.key === "Enter" || event.key === " ") {
    event.preventDefault();
    activate();
  }
}

export function formatChartShare(value: number) {
  if (value > 0 && value < 0.1) return "<0.1%";
  return `${Number(value.toFixed(1))}%`;
}

export function TreemapLabel({
  x, y, width, height, title, share,
}: {
  x: number;
  y: number;
  width: number;
  height: number;
  title: string;
  share: number;
}) {
  if (width < 55 || height < 26) return null;
  const maxChars = Math.floor((width - 16) / 6.5);
  const label = title.length > maxChars ? `${title.slice(0, maxChars - 1)}…` : title;
  return (
    <svg x={x + 7} y={y + 6} width={width - 14} height={height - 12} className="pointer-events-none overflow-hidden" aria-hidden="true">
      <text x={0} y={12} className="fill-fg text-[11px] font-semibold">{label}</text>
      {height >= 45 && <text x={0} y={29} className="fill-fg font-mono text-[10px]">{formatChartShare(share)}</text>}
    </svg>
  );
}
