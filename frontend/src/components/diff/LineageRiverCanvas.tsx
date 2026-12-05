import { GitCommitHorizontal, Image as ImageIcon } from "lucide-react";
import { useMemo } from "react";
import type { DiffAction, DiffEvent, DocVersion } from "@/api/types";
import { Badge } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { formatDateTime, formatPercent, shortHash } from "@/lib/utils";

const ACTION_COLOR: Record<DiffAction, string> = {
  reused: "var(--delta-reused)",
  shifted: "var(--delta-shifted)",
  inserted: "var(--delta-inserted)",
  expired: "var(--delta-expired)",
};

interface LineageRiverCanvasProps {
  versions: DocVersion[];
  activeVersionNum: number | null;
  selectedEvent: DiffEvent | null;
  onSelectVersion: (version: number) => void;
  onSelectEvent: (version: number, event: DiffEvent) => void;
}

/**
 * DeltaAtlas #2: Cross-Version Anchor Lineage River DAG & Interactive Timeline Scrubber.
 * Visualizes anchor reuse (green), page drift (blue), edits/splits/merges (amber),
 * and expiry (gray) flowing across document versions.
 */
export function LineageRiverCanvas({
  versions,
  activeVersionNum,
  selectedEvent,
  onSelectVersion,
  onSelectEvent,
}: LineageRiverCanvasProps) {
  const { t } = useI18n();

  // Chronological order left -> right (v1 -> v2 -> ... -> vN)
  const orderedVersions = useMemo(
    () => [...versions].sort((a, b) => a.version - b.version),
    [versions],
  );

  const { lanes, nodesByVer, ribbons, svgWidth, svgHeight } = useMemo(() => {
    // Collect top anchor lanes prioritized by interesting changes (inserted/shifted first)
    const anchorScore = new Map<string, { score: number; label: string; modality: string }>();
    for (const v of orderedVersions) {
      for (const ev of v.diff_events) {
        const cur = anchorScore.get(ev.anchor_id) ?? {
          score: 0,
          label: ev.section_path || shortHash(ev.anchor_id, 6),
          modality: ev.modality,
        };
        const deltaScore =
          ev.action === "inserted" ? 4 : ev.action === "shifted" ? 3 : ev.action === "expired" ? 2 : 1;
        anchorScore.set(ev.anchor_id, {
          score: cur.score + deltaScore,
          label: ev.section_path || cur.label,
          modality: ev.modality,
        });
      }
    }

    const sortedLanes = Array.from(anchorScore.entries())
      .sort((a, b) => b[1].score - a[1].score)
      .slice(0, 14)
      .map(([anchorId, meta], rowIdx) => ({
        anchorId,
        label: meta.label,
        modality: meta.modality,
        rowIdx,
      }));

    const laneIndex = new Map(sortedLanes.map((l) => [l.anchorId, l.rowIdx]));
    const leftPad = 148;
    const colGap = Math.max(120, Math.min(180, 560 / Math.max(1, orderedVersions.length)));
    const rowGap = 32;
    const topPad = 48;

    type PlacedEvent = {
      version: number;
      event: DiffEvent;
      x: number;
      y: number;
      laneIdx: number;
    };

    const byVer = new Map<number, PlacedEvent[]>();
    const byAnchorAndVer = new Map<string, PlacedEvent>();

    orderedVersions.forEach((v, colIdx) => {
      const x = leftPad + colIdx * colGap + 36;
      const placed: PlacedEvent[] = [];
      for (const ev of v.diff_events) {
        const lIdx = laneIndex.get(ev.anchor_id);
        if (lIdx === undefined) continue;
        // If multiple events share an anchor in one version (e.g. expired + inserted), prefer inserted/shifted
        const key = `${ev.anchor_id}@${v.version}`;
        const existing = byAnchorAndVer.get(key);
        if (existing && existing.event.action === "inserted") continue;
        const item: PlacedEvent = {
          version: v.version,
          event: ev,
          x,
          y: topPad + lIdx * rowGap,
          laneIdx: lIdx,
        };
        byAnchorAndVer.set(key, item);
      }
      for (const lane of sortedLanes) {
        const hit = byAnchorAndVer.get(`${lane.anchorId}@${v.version}`);
        if (hit) placed.push(hit);
      }
      byVer.set(v.version, placed);
    });

    // Build Bezier evolution ribbons connecting consecutive appearances of each anchor
    const builtRibbons: {
      key: string;
      from: PlacedEvent;
      to: PlacedEvent;
      action: DiffAction;
      relation?: string | null;
    }[] = [];

    for (const lane of sortedLanes) {
      let prev: PlacedEvent | null = null;
      for (const v of orderedVersions) {
        const cur = byAnchorAndVer.get(`${lane.anchorId}@${v.version}`) ?? null;
        if (cur && prev) {
          builtRibbons.push({
            key: `${lane.anchorId}:${prev.version}->${cur.version}`,
            from: prev,
            to: cur,
            action: cur.event.action,
            relation: cur.event.relation_type,
          });
        }
        if (cur) prev = cur;
      }
    }

    return {
      lanes: sortedLanes,
      nodesByVer: byVer,
      ribbons: builtRibbons,
      svgWidth: Math.max(540, leftPad + orderedVersions.length * colGap + 60),
      svgHeight: Math.max(170, topPad + sortedLanes.length * rowGap + 24),
    };
  }, [orderedVersions]);

  if (orderedVersions.length === 0) return null;

  const activeIdx = Math.max(
    0,
    orderedVersions.findIndex((v) => v.version === activeVersionNum),
  );
  const activeVerObj = orderedVersions[activeIdx] ?? orderedVersions[orderedVersions.length - 1];

  return (
    <div className="overflow-hidden rounded-xl border border-hairline bg-card">
      {/* Header + Interactive Timeline Scrubber */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 sm:gap-3 border-b border-hairline bg-sidebar/55 px-3 sm:px-4 py-2.5">
        <div className="flex items-center gap-2 min-w-0">
          <GitCommitHorizontal className="h-4 w-4 shrink-0 text-delta-shifted" />
          <span className="text-xs font-semibold text-fg">{t("atlas.lineageTitle")}</span>
          <Badge className="font-mono text-[10px]">
            v{orderedVersions[0].version} → v{orderedVersions[orderedVersions.length - 1].version}
          </Badge>
        </div>

        {orderedVersions.length > 1 && (
          <div className="flex items-center gap-2.5 text-[11px]">
            <span className="text-fg-muted">{t("atlas.scrubberLabel")}</span>
            <input
              type="range"
              min={0}
              max={orderedVersions.length - 1}
              step={1}
              value={activeIdx}
              aria-label={t("atlas.scrubberLabel")}
              onChange={(e) => {
                const target = orderedVersions[Number(e.target.value)];
                if (target) onSelectVersion(target.version);
              }}
              className="h-1.5 w-28 cursor-pointer accent-fg"
            />
            <span className="font-mono font-semibold text-fg tabular-nums">
              v{activeVerObj.version}
            </span>
            <span className="hidden sm:inline font-mono text-[10px] text-fg-muted">
              {formatDateTime(activeVerObj.committed_at)}
            </span>
          </div>
        )}
      </div>

      {/* Scrollable River SVG */}
      <div className="overflow-x-auto bg-canvas/40 px-2 py-2">
        <svg
          width={svgWidth}
          height={svgHeight}
          viewBox={`0 0 ${svgWidth} ${svgHeight}`}
          className="block select-none"
          role="img"
          aria-label={t("atlas.lineageTitle")}
        >
          {/* Version column headers & active column highlight */}
          {orderedVersions.map((v, colIdx) => {
            const x = 148 + colIdx * Math.max(120, Math.min(180, 560 / Math.max(1, orderedVersions.length))) + 36;
            const isActive = v.version === activeVerObj.version;
            return (
              <g
                key={v.version_id}
                className="cursor-pointer"
                onClick={() => onSelectVersion(v.version)}
              >
                {isActive && (
                  <rect
                    x={x - 38}
                    y={6}
                    width={76}
                    height={svgHeight - 12}
                    rx={10}
                    fill="var(--brand-accent)"
                    opacity={0.07}
                  />
                )}
                <line
                  x1={x}
                  y1={30}
                  x2={x}
                  y2={svgHeight - 12}
                  stroke={isActive ? "var(--brand-accent)" : "var(--border-hairline)"}
                  strokeDasharray={isActive ? undefined : "3 4"}
                  strokeWidth={isActive ? 1.4 : 1}
                  opacity={isActive ? 0.5 : 0.7}
                />
                <text
                  x={x}
                  y={20}
                  textAnchor="middle"
                  fill={isActive ? "var(--text-primary)" : "var(--text-muted)"}
                  fontSize={11}
                  fontWeight={isActive ? 700 : 500}
                  fontFamily="JetBrains Mono, monospace"
                >
                  v{v.version} · {formatPercent(v.diff_summary.reuse_ratio)}
                </text>
              </g>
            );
          })}

          {/* Horizontal swimlane labels */}
          {lanes.map((lane) => {
            const y = 48 + lane.rowIdx * 32;
            const trimmed =
              lane.label.length > 18 ? `${lane.label.slice(0, 17)}…` : lane.label;
            return (
              <g key={lane.anchorId}>
                <line
                  x1={142}
                  y1={y}
                  x2={svgWidth - 16}
                  y2={y}
                  stroke="var(--border-hairline)"
                  strokeWidth={0.75}
                />
                <text
                  x={136}
                  y={y + 3.5}
                  textAnchor="end"
                  fill="var(--text-secondary)"
                  fontSize={10}
                >
                  {lane.modality === "visual_region" ? "▣ " : ""}
                  {trimmed}
                </text>
              </g>
            );
          })}

          {/* Evolution Ribbons — calm tracks for reused chunks, flowing pulses for shifted/inserted deltas */}
          <g fill="none">
            {ribbons.map((r) => {
              const cx1 = r.from.x + (r.to.x - r.from.x) * 0.45;
              const cx2 = r.from.x + (r.to.x - r.from.x) * 0.55;
              const color = ACTION_COLOR[r.action];
              const isChange = r.action === "inserted" || r.action === "shifted";
              const pathD = `M ${r.from.x} ${r.from.y} C ${cx1} ${r.from.y}, ${cx2} ${r.to.y}, ${r.to.x} ${r.to.y}`;
              return (
                <g key={r.key}>
                  <path
                    d={pathD}
                    stroke={color}
                    strokeWidth={isChange ? 2.6 : 1.5}
                    strokeDasharray={r.action === "expired" ? "4 3" : undefined}
                    opacity={isChange ? 0.35 : 0.42}
                  />
                  {isChange && (
                    <path
                      d={pathD}
                      stroke={color}
                      strokeWidth={2.2}
                      opacity={0.92}
                      className="anim-beam-dash"
                    />
                  )}
                </g>
              );
            })}
          </g>

          {/* Versioned Chunk Block Pills (rectangular chunk cards, not circular graph nodes) */}
          {orderedVersions.map((v) =>
            (nodesByVer.get(v.version) ?? []).map((item) => {
              const isSelected =
                selectedEvent?.chunk_id === item.event.chunk_id &&
                v.version === activeVerObj.version;
              const color = ACTION_COLOR[item.event.action];
              const isVisual = item.event.modality === "visual_region";
              const w = isVisual ? 15 : 22;
              const h = isVisual ? 13 : 10;
              return (
                <g
                  key={`${v.version}-${item.event.chunk_id}`}
                  className="cursor-pointer"
                  onClick={() => onSelectEvent(v.version, item.event)}
                >
                  {isSelected && (
                    <rect
                      x={item.x - w / 2 - 4}
                      y={item.y - h / 2 - 4}
                      width={w + 8}
                      height={h + 8}
                      rx={5}
                      fill={color}
                      opacity={0.22}
                    />
                  )}
                  <rect
                    x={item.x - w / 2}
                    y={item.y - h / 2}
                    width={w}
                    height={h}
                    rx={isVisual ? 2.5 : 3.5}
                    fill={color}
                    stroke="var(--surface-card)"
                    strokeWidth={isSelected ? 2.2 : 1.4}
                  />
                  {/* Micro document/image interior detail */}
                  {isVisual ? (
                    <rect
                      x={item.x - 3.5}
                      y={item.y - 2.5}
                      width={7}
                      height={5}
                      rx={1}
                      fill="var(--surface-card)"
                      opacity={0.65}
                    />
                  ) : (
                    <line
                      x1={item.x - 6}
                      y1={item.y}
                      x2={item.x + 6}
                      y2={item.y}
                      stroke="var(--surface-card)"
                      strokeWidth={1.4}
                      strokeLinecap="round"
                      opacity={0.75}
                    />
                  )}
                  {item.event.relation_type && (
                    <text
                      x={item.x + w / 2 + 5}
                      y={item.y - 5}
                      fill={color}
                      fontSize={8.5}
                      fontWeight={600}
                      fontFamily="JetBrains Mono, monospace"
                    >
                      {item.event.relation_type.toUpperCase()}
                    </text>
                  )}
                </g>
              );
            }),
          )}
        </svg>
      </div>

      {/* Footer legend */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-hairline bg-sidebar/35 px-4 py-1.5 text-[10.5px] text-fg-muted">
        <span>{t("atlas.lineageHint")}</span>
        <span className="inline-flex items-center gap-1 font-mono text-[10px]">
          <ImageIcon className="h-3 w-3" /> ▣ = {t("diff.modVisual")}
        </span>
      </div>
    </div>
  );
}
