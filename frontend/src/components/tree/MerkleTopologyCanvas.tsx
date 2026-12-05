import {
  CircleDot,
  Hash,
  Image as ImageIcon,
  LayoutGrid,
  Pause,
  Play,
  Type,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { DocLineage, TocDiffNode, TocDiffStatus, TocNode } from "@/api/types";
import { Badge, DeltaBadge } from "@/components/ui/primitives";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { useI18n } from "@/i18n";
import { cn, formatPercent, shortHash } from "@/lib/utils";

interface RectBox {
  x: number;
  y: number;
  w: number;
  h: number;
}

interface WeightedItem<T> {
  value: number;
  data: T;
}

function layoutTreemap<T>(
  items: WeightedItem<T>[],
  bounds: RectBox,
): Array<RectBox & { data: T; value: number }> {
  if (items.length === 0 || bounds.w <= 0 || bounds.h <= 0) return [];
  const sorted = [...items].sort((a, b) => b.value - a.value);

  const partition = (
    list: WeightedItem<T>[],
    box: RectBox,
  ): Array<RectBox & { data: T; value: number }> => {
    if (list.length === 0) return [];
    if (list.length === 1) {
      return [{ ...box, data: list[0].data, value: list[0].value }];
    }
    const total = list.reduce((s, it) => s + it.value, 0) || 1;
    let acc = 0;
    let splitIdx = 1;
    for (let i = 0; i < list.length - 1; i++) {
      acc += list[i].value;
      splitIdx = i + 1;
      if (acc >= total * 0.45) break;
    }
    const left = list.slice(0, splitIdx);
    const right = list.slice(splitIdx);
    const ratio = left.reduce((s, it) => s + it.value, 0) / total;

    if (box.w >= box.h) {
      const lw = box.w * ratio;
      return [
        ...partition(left, { x: box.x, y: box.y, w: lw, h: box.h }),
        ...partition(right, { x: box.x + lw, y: box.y, w: box.w - lw, h: box.h }),
      ];
    }
    const lh = box.h * ratio;
    return [
      ...partition(left, { x: box.x, y: box.y, w: box.w, h: lh }),
      ...partition(right, { x: box.x, y: box.y + lh, w: box.w, h: box.h - lh }),
    ];
  };

  return partition(sorted, bounds);
}

const DOC_PALETTE = [
  "#3b82f6",
  "#10b981",
  "#8b5cf6",
  "#06b6d4",
  "#f59e0b",
  "#f43f5e",
  "#ec4899",
  "#6366f1",
] as const;

const DIFF_SVG_COLOR: Record<TocDiffStatus, string> = {
  unchanged: "#10b981",
  shifted: "#3b82f6",
  added: "#f59e0b",
  modified: "#f59e0b",
  removed: "#ef4444",
};

function flattenTocLeaves(nodes: TocNode[]): TocNode[] {
  const out: TocNode[] = [];
  for (const n of nodes) {
    if (!n.children || n.children.length === 0) out.push(n);
    else out.push(...flattenTocLeaves(n.children));
  }
  return out;
}

function flattenDiffNodes(nodes: TocDiffNode[]): Array<{ node: TocDiffNode; weight: number }> {
  const out: Array<{ node: TocDiffNode; weight: number }> = [];
  for (const n of nodes) {
    if (!n.children || n.children.length === 0) out.push({ node: n, weight: 1 });
    else out.push(...flattenDiffNodes(n.children));
  }
  return out;
}

/**
 * Describe an SVG donut sector where angle 0 starts at 12 o'clock and increases clockwise.
 */
function describeArcSector(
  cx: number,
  cy: number,
  innerR: number,
  outerR: number,
  startAngle: number,
  endAngle: number,
): string {
  const span = Math.min(Math.PI * 1.999, Math.max(0.012, endAngle - startAngle));
  const a0 = startAngle - Math.PI / 2;
  const a1 = a0 + span;
  const largeArc = span > Math.PI ? 1 : 0;

  const x0 = cx + outerR * Math.cos(a0);
  const y0 = cy + outerR * Math.sin(a0);
  const x1 = cx + outerR * Math.cos(a1);
  const y1 = cy + outerR * Math.sin(a1);
  const x2 = cx + innerR * Math.cos(a1);
  const y2 = cy + innerR * Math.sin(a1);
  const x3 = cx + innerR * Math.cos(a0);
  const y3 = cy + innerR * Math.sin(a0);

  return [
    `M ${x0.toFixed(2)} ${y0.toFixed(2)}`,
    `A ${outerR} ${outerR} 0 ${largeArc} 1 ${x1.toFixed(2)} ${y1.toFixed(2)}`,
    `L ${x2.toFixed(2)} ${y2.toFixed(2)}`,
    `A ${innerR} ${innerR} 0 ${largeArc} 0 ${x3.toFixed(2)} ${y3.toFixed(2)}`,
    "Z",
  ].join(" ");
}

function normalizeDeg(deg: number): number {
  return ((deg % 360) + 360) % 360;
}

function shortestDeltaDeg(fromDeg: number, toDeg: number): number {
  let d = normalizeDeg(toDeg) - normalizeDeg(fromDeg);
  if (d > 180) d -= 360;
  if (d < -180) d += 360;
  return d;
}

interface FocusItem {
  key: string;
  title: string;
  subtitle?: string;
  sharePct: number;
  chunks?: number;
  visuals?: number;
  page?: number | null;
  hash?: string | null;
  status?: TocDiffStatus;
  color: string;
  /** Sunburst midpoint angle in degrees (0 = 12 o'clock, 90 = 3 o'clock) & outer radius */
  midDeg?: number;
  outerR?: number;
  /** Treemap anchor point in SVG viewBox coordinates */
  anchorX?: number;
  anchorY?: number;
  selected: boolean;
  onClick: () => void;
}

interface MerkleTopologyCanvasProps {
  scope: "collection" | "doc_diff";
  collectionName: string;
  docs: DocLineage[];
  activeDoc?: DocLineage;
  tocDiff?: TocDiffNode[];
  verA?: number;
  verB?: number;
  selectedLineageId?: string;
  selectedSectionPath?: string;
  onSelectNode: (payload: { lineageId?: string; sectionPath?: string }) => void;
}

const SB_W = 540;
const SB_H = 400;
const SB_CX = 212;
const SB_CY = 200;
const SB_TARGET_Y = 92; // Aligns cleanly with the top Focus Callout card in Right 50%

const TM_W = 540;
const TM_H = 384;
const TM_PAD = 14;
const TM_PLOT_W = 426;
const TM_PLOT_H = TM_H - TM_PAD * 2;
const TM_TARGET_Y = 92;

/**
 * 50/50 Visual Showcase (Left 50% Pure Animated Chart | Right 50% Structured Text & Legend):
 * - Zero cluttered text labels inside chart sectors or treemap blocks.
 * - Sunburst smoothly orbits when idle and eases the hovered/selected sector right to
 *   3 o'clock (90°), routing a non-crossing SVG leader line straight into the right-side
 *   50% detail callout card.
 * - Hovering any item in the right 50% breakdown list smoothly rotates the left Sunburst
 *   or illuminates the left Treemap block bi-directionally.
 */
export function MerkleTopologyCanvas({
  scope,
  collectionName,
  docs,
  activeDoc,
  tocDiff = [],
  verA,
  verB,
  selectedLineageId,
  selectedSectionPath,
  onSelectNode,
}: MerkleTopologyCanvasProps) {
  const { t } = useI18n();
  const isWideSplit = useMediaQuery("(min-width: 1024px)", true);
  const [visualMode, setVisualMode] = useState<"sunburst" | "treemap">("sunburst");
  const [hoveredKey, setHoveredKey] = useState<string | null>(null);
  const [autoSpin, setAutoSpin] = useState(true);
  const [isPointerInside, setIsPointerInside] = useState(false);

  const [rotationDeg, setRotationDeg] = useState(0);
  const rotationRef = useRef(0);
  const targetRotRef = useRef<number | null>(null);

  const activeDocs = useMemo(() => docs.filter((d) => !d.is_deleted), [docs]);

  const collectionStats = useMemo(() => {
    let textChunks = 0;
    let visualChunks = 0;
    for (const d of activeDocs) {
      textChunks += d.active_text_chunks ?? 0;
      visualChunks += d.active_visual_chunks ?? 0;
    }
    return {
      textChunks,
      visualChunks,
      total: Math.max(1, textChunks + visualChunks),
    };
  }, [activeDocs]);

  const diffLeaves = useMemo(() => flattenDiffNodes(tocDiff), [tocDiff]);
  const diffStats = useMemo(() => {
    const counts: Record<TocDiffStatus, number> = {
      unchanged: 0,
      shifted: 0,
      added: 0,
      modified: 0,
      removed: 0,
    };
    for (const item of diffLeaves) {
      counts[item.node.status] = (counts[item.node.status] ?? 0) + 1;
    }
    const total = Math.max(1, diffLeaves.length);
    return { counts, total, reuseRatio: counts.unchanged / total };
  }, [diffLeaves]);

  // --- Treemap Geometry (pure geometric SVG rects, zero text inside tiles) ---
  const treemapTiles = useMemo(() => {
    const items: Array<{
      key: string;
      x: number;
      y: number;
      w: number;
      h: number;
      color: string;
      hasVisual: boolean;
      selected: boolean;
      focus: FocusItem;
      onClick: () => void;
    }> = [];

    if (scope === "collection") {
      const docWeighted = activeDocs.map((doc, idx) => ({
        value: Math.max(1, (doc.active_text_chunks ?? 0) + (doc.active_visual_chunks ?? 0)),
        data: { doc, palIdx: idx },
      }));
      const boxes = layoutTreemap(docWeighted, {
        x: TM_PAD,
        y: TM_PAD,
        w: TM_PLOT_W,
        h: TM_PLOT_H,
      });

      for (const box of boxes) {
        const { doc, palIdx } = box.data;
        const color = DOC_PALETTE[palIdx % DOC_PALETTE.length];
        const sharePct = Math.max(1, Math.round((box.value / collectionStats.total) * 100));
        const key = doc.lineage_id;
        const selected = doc.lineage_id === selectedLineageId;
        const onClick = () => onSelectNode({ lineageId: doc.lineage_id, sectionPath: "" });
        items.push({
          key,
          x: box.x + 2.5,
          y: box.y + 2.5,
          w: Math.max(5, box.w - 5),
          h: Math.max(5, box.h - 5),
          color,
          hasVisual: (doc.active_visual_chunks ?? 0) > 0,
          selected,
          focus: {
            key,
            title: doc.title,
            subtitle: `v${doc.current_version} · ${doc.source_format.toUpperCase()}`,
            sharePct,
            chunks: doc.active_text_chunks,
            visuals: doc.active_visual_chunks,
            color,
            anchorX: box.x + box.w * 0.72,
            anchorY: box.y + box.h / 2,
            selected,
            onClick,
          },
          onClick,
        });
      }
    } else {
      const diffWeighted = diffLeaves.map((d) => ({ value: d.weight, data: d.node }));
      const boxes = layoutTreemap(diffWeighted, {
        x: TM_PAD,
        y: TM_PAD,
        w: TM_PLOT_W,
        h: TM_PLOT_H,
      });
      for (const box of boxes) {
        const node = box.data;
        const color = DIFF_SVG_COLOR[node.status];
        const key = node.section_path;
        const selected = selectedSectionPath === node.section_path;
        const onClick = () =>
          onSelectNode({ lineageId: activeDoc?.lineage_id, sectionPath: node.section_path });
        items.push({
          key,
          x: box.x + 2.5,
          y: box.y + 2.5,
          w: Math.max(5, box.w - 5),
          h: Math.max(5, box.h - 5),
          color,
          hasVisual: false,
          selected,
          focus: {
            key,
            title: node.title || node.section_path,
            subtitle: node.section_path,
            sharePct: Math.max(1, Math.round((1 / diffStats.total) * 100)),
            page: node.page_b ?? node.page_a,
            hash: node.hash_b ?? node.hash_a,
            status: node.status,
            color,
            anchorX: box.x + box.w * 0.72,
            anchorY: box.y + box.h / 2,
            selected,
            onClick,
          },
          onClick,
        });
      }
    }

    return items;
  }, [
    scope,
    activeDocs,
    collectionStats.total,
    selectedLineageId,
    diffLeaves,
    diffStats.total,
    selectedSectionPath,
    activeDoc?.lineage_id,
    onSelectNode,
  ]);

  // --- Sunburst Geometry (clean concentric rings, zero text clutter on chart) ---
  const sunburst = useMemo(() => {
    type SectorItem = {
      key: string;
      path: string;
      color: string;
      selected: boolean;
      hasVisual?: boolean;
      focus: FocusItem;
      onClick: () => void;
    };
    const inner: SectorItem[] = [];
    const outer: SectorItem[] = [];

    if (scope === "collection") {
      const total = collectionStats.total;
      let cursor = 0;
      activeDocs.forEach((doc, idx) => {
        const docVal = Math.max(1, (doc.active_text_chunks ?? 0) + (doc.active_visual_chunks ?? 0));
        const span = (docVal / total) * Math.PI * 2;
        const start = cursor;
        const end = cursor + span;
        cursor = end;
        const color = DOC_PALETTE[idx % DOC_PALETTE.length];
        const sharePct = Math.max(1, Math.round((docVal / total) * 100));
        const midDeg = (((start + end) / 2) * 180) / Math.PI;
        const leaves = flattenTocLeaves(doc.active_toc ?? []);
        const selected = doc.lineage_id === selectedLineageId && !selectedSectionPath;
        const onClick = () => onSelectNode({ lineageId: doc.lineage_id, sectionPath: "" });

        inner.push({
          key: doc.lineage_id,
          path: describeArcSector(
            SB_CX,
            SB_CY,
            66,
            118,
            start + 0.008,
            Math.max(start + 0.02, end - 0.008),
          ),
          color,
          selected,
          hasVisual: (doc.active_visual_chunks ?? 0) > 0,
          focus: {
            key: doc.lineage_id,
            title: doc.title,
            subtitle: `v${doc.current_version} · ${doc.source_format.toUpperCase()}`,
            sharePct,
            chunks: doc.active_text_chunks,
            visuals: doc.active_visual_chunks,
            color,
            midDeg,
            outerR: leaves.length > 0 ? 164 : 118,
            selected: doc.lineage_id === selectedLineageId,
            onClick,
          },
          onClick,
        });

        if (leaves.length > 0) {
          const leafSum = leaves.reduce((s, l) => s + Math.max(1, l.chunk_count ?? 1), 0) || 1;
          let sCursor = start;
          leaves.forEach((sec, sIdx) => {
            const w = Math.max(1, sec.chunk_count ?? 1);
            const sSpan = (w / leafSum) * span;
            const sStart = sCursor;
            const sEnd = sCursor + sSpan;
            sCursor = sEnd;
            const sMidDeg = (((sStart + sEnd) / 2) * 180) / Math.PI;
            const sKey = `${doc.lineage_id}::${sec.section_path}::${sIdx}`;
            const sSelected =
              doc.lineage_id === selectedLineageId && selectedSectionPath === sec.section_path;
            const sClick = () =>
              onSelectNode({ lineageId: doc.lineage_id, sectionPath: sec.section_path });
            outer.push({
              key: sKey,
              path: describeArcSector(
                SB_CX,
                SB_CY,
                124,
                164,
                sStart + 0.005,
                Math.max(sStart + 0.014, sEnd - 0.005),
              ),
              color,
              selected: sSelected,
              hasVisual: (sec.visual_count ?? 0) > 0,
              focus: {
                key: sKey,
                title: sec.title || sec.section_path,
                subtitle: `${doc.title} · p.${sec.page_num ?? 1}`,
                sharePct: Math.max(1, Math.round((w / total) * 100)),
                chunks: sec.chunk_count ?? 1,
                visuals: sec.visual_count ?? 0,
                page: sec.page_num,
                color,
                midDeg: sMidDeg,
                outerR: 164,
                selected: sSelected,
                onClick: sClick,
              },
              onClick: sClick,
            });
          });
        }
      });
    } else {
      const total = diffStats.total;
      let cursor = 0;
      diffLeaves.forEach((item, idx) => {
        const span = (item.weight / total) * Math.PI * 2;
        const start = cursor;
        const end = cursor + span;
        cursor = end;
        const color = DIFF_SVG_COLOR[item.node.status];
        const midDeg = (((start + end) / 2) * 180) / Math.PI;
        const key = `${item.node.section_path}::${idx}`;
        const selected = selectedSectionPath === item.node.section_path;
        const onClick = () =>
          onSelectNode({
            lineageId: activeDoc?.lineage_id,
            sectionPath: item.node.section_path,
          });
        inner.push({
          key,
          path: describeArcSector(
            SB_CX,
            SB_CY,
            72,
            158,
            start + 0.008,
            Math.max(start + 0.02, end - 0.008),
          ),
          color,
          selected,
          focus: {
            key,
            title: item.node.title || item.node.section_path,
            subtitle: item.node.section_path,
            sharePct: Math.max(1, Math.round((1 / total) * 100)),
            page: item.node.page_b ?? item.node.page_a,
            hash: item.node.hash_b ?? item.node.hash_a,
            status: item.node.status,
            color,
            midDeg,
            outerR: 158,
            selected,
            onClick,
          },
          onClick,
        });
      });
    }

    return { inner, outer };
  }, [
    scope,
    activeDocs,
    collectionStats.total,
    selectedLineageId,
    selectedSectionPath,
    diffLeaves,
    diffStats.total,
    activeDoc?.lineage_id,
    onSelectNode,
  ]);

  // Right-side 50% interactive breakdown list items
  const breakdownItems: FocusItem[] = useMemo(() => {
    if (visualMode === "sunburst") {
      return sunburst.inner.map((s) => s.focus);
    }
    return treemapTiles.map((tItem) => tItem.focus);
  }, [visualMode, sunburst.inner, treemapTiles]);

  // Resolve current focused item (hovered > selected > first item)
  const activeSunburstFocus: FocusItem | null = useMemo(() => {
    const all = [...sunburst.outer, ...sunburst.inner];
    if (hoveredKey) {
      const hit = all.find((s) => s.key === hoveredKey);
      if (hit) return hit.focus;
    }
    const sel = all.find((s) => s.selected || s.focus.selected);
    if (sel) return sel.focus;
    return sunburst.inner[0]?.focus ?? null;
  }, [sunburst, hoveredKey]);

  const activeTreemapFocus: FocusItem | null = useMemo(() => {
    if (hoveredKey) {
      const hit = treemapTiles.find((s) => s.key === hoveredKey);
      if (hit) return hit.focus;
    }
    const sel = treemapTiles.find((s) => s.selected);
    if (sel) return sel.focus;
    return treemapTiles[0]?.focus ?? null;
  }, [treemapTiles, hoveredKey]);

  const activeFocus = visualMode === "sunburst" ? activeSunburstFocus : activeTreemapFocus;

  // Align hovered/selected slice smoothly to 3 o'clock (90°) facing the Right 50% panel
  useEffect(() => {
    if (visualMode !== "sunburst") return;
    if (hoveredKey || !autoSpin) {
      const focusMid = activeSunburstFocus?.midDeg;
      if (focusMid !== undefined) {
        targetRotRef.current = normalizeDeg(90 - focusMid);
      }
    } else {
      targetRotRef.current = null;
    }
  }, [
    visualMode,
    hoveredKey,
    autoSpin,
    activeSunburstFocus?.midDeg,
    selectedLineageId,
    selectedSectionPath,
  ]);

  // Smooth 60fps orbital rotation / target easing for Sunburst
  useEffect(() => {
    if (visualMode !== "sunburst") return;
    let rafId = 0;
    let lastTs = performance.now();

    const tick = (now: number) => {
      const dt = Math.min(0.05, (now - lastTs) / 1000);
      lastTs = now;

      if (targetRotRef.current !== null) {
        const delta = shortestDeltaDeg(rotationRef.current, targetRotRef.current);
        if (Math.abs(delta) > 0.08) {
          rotationRef.current = normalizeDeg(rotationRef.current + delta * Math.min(1, dt * 8.5));
          setRotationDeg(rotationRef.current);
        }
      } else if (autoSpin && !isPointerInside) {
        // Gentle calm orbital rotation (~7 deg/s)
        rotationRef.current = normalizeDeg(rotationRef.current + dt * 7);
        setRotationDeg(rotationRef.current);
      }

      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [visualMode, autoSpin, isPointerInside]);

  // Non-crossing Sunburst leader line: smoothly exits slice rim -> routes cleanly to Right 50% card
  const sunburstLeader = useMemo(() => {
    if (!activeSunburstFocus || activeSunburstFocus.midDeg === undefined) return null;
    const rad = ((activeSunburstFocus.midDeg + rotationDeg - 90) * Math.PI) / 180;
    const cosA = Math.cos(rad);
    const sinA = Math.sin(rad);
    const rOuter = (activeSunburstFocus.outerR ?? 164) + 3;
    const x0 = SB_CX + rOuter * cosA;
    const y0 = SB_CY + rOuter * sinA;
    const endX = SB_W - 2;
    const targetY = SB_TARGET_Y;

    let path: string;
    if (cosA >= 0.12) {
      // Right hemisphere (1 o'clock -> 5 o'clock): crisp angled elbow right into the callout card
      const rStep = rOuter + 24;
      const ex = Math.max(SB_CX + 188, SB_CX + rStep * cosA);
      const ey = Math.max(36, Math.min(SB_H - 36, SB_CY + rStep * sinA));
      const midX = Math.min(endX - 46, ex + 26);
      path = `M ${x0.toFixed(1)} ${y0.toFixed(1)} L ${ex.toFixed(1)} ${ey.toFixed(1)} L ${midX.toFixed(1)} ${targetY.toFixed(1)} L ${endX.toFixed(1)} ${targetY.toFixed(1)}`;
    } else {
      // Left hemisphere during free orbital spin: hug outer perimeter arc (never cross donut!)
      const rOrbit = 179;
      const ox = SB_CX + rOrbit * cosA;
      const oy = SB_CY + rOrbit * sinA;
      const goTop = sinA <= 0;
      const exitAngle = goTop ? -Math.PI * 0.28 : Math.PI * 0.28;
      const ax = SB_CX + rOrbit * Math.cos(exitAngle);
      const ay = SB_CY + rOrbit * Math.sin(exitAngle);
      const sweep = goTop ? 1 : 0;
      const midX = SB_CX + 218;
      path = `M ${x0.toFixed(1)} ${y0.toFixed(1)} L ${ox.toFixed(1)} ${oy.toFixed(1)} A ${rOrbit} ${rOrbit} 0 0 ${sweep} ${ax.toFixed(1)} ${ay.toFixed(1)} L ${midX.toFixed(1)} ${targetY.toFixed(1)} L ${endX.toFixed(1)} ${targetY.toFixed(1)}`;
    }

    return {
      x0,
      y0,
      endX,
      endY: targetY,
      path,
      color: activeSunburstFocus.color,
    };
  }, [activeSunburstFocus, rotationDeg]);

  // Halo-cased Treemap leader line connecting focused tile cleanly to Right 50% card
  const treemapLeader = useMemo(() => {
    if (
      !activeTreemapFocus ||
      activeTreemapFocus.anchorX === undefined ||
      activeTreemapFocus.anchorY === undefined
    ) {
      return null;
    }
    const x0 = activeTreemapFocus.anchorX;
    const y0 = activeTreemapFocus.anchorY;
    const channelX = TM_PAD + TM_PLOT_W + 28;
    const elbowX = channelX + 26;
    const endX = TM_W - 2;
    const targetY = TM_TARGET_Y;
    return {
      x0,
      y0,
      endX,
      endY: targetY,
      path: `M ${x0.toFixed(1)} ${y0.toFixed(1)} L ${channelX.toFixed(1)} ${y0.toFixed(1)} L ${elbowX.toFixed(1)} ${targetY.toFixed(1)} L ${endX.toFixed(1)} ${targetY.toFixed(1)}`,
      color: activeTreemapFocus.color,
    };
  }, [activeTreemapFocus]);

  const isEmpty =
    (scope === "collection" && activeDocs.length === 0) ||
    (scope === "doc_diff" && diffLeaves.length === 0);

  return (
    <div
      className="flex flex-col overflow-hidden rounded-xl border border-hairline bg-card"
      onMouseEnter={() => setIsPointerInside(true)}
      onMouseLeave={() => {
        setIsPointerInside(false);
        setHoveredKey(null);
      }}
    >
      {/* Header Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline bg-sidebar/55 px-4 py-2.5">
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-xs font-semibold text-fg">
            {scope === "collection" ? t("atlas.merkleTitle") : t("atlas.scopeDocDiff")}
          </span>
          <Badge className="font-mono text-[10px]">
            {scope === "collection"
              ? `${collectionName} · ${t("atlas.docsCount", { count: activeDocs.length })}`
              : `v${verA ?? 1} → v${verB ?? 1}`}
          </Badge>
        </div>

        <div className="flex items-center gap-1.5">
          {visualMode === "sunburst" && (
            <button
              type="button"
              onClick={() => setAutoSpin((s) => !s)}
              title={autoSpin ? t("atlas.pauseOrbit") : t("atlas.resumeOrbit")}
              className="inline-flex h-7 items-center gap-1 rounded-md border border-hairline bg-card px-2 text-[11px] text-fg-muted hover:border-hairline-strong hover:text-fg transition-colors cursor-pointer"
            >
              {autoSpin ? <Pause className="h-3 w-3" /> : <Play className="h-3 w-3" />}
              <span className="hidden sm:inline">
                {autoSpin ? t("atlas.orbitOn") : t("atlas.orbitOff")}
              </span>
            </button>
          )}
          <div className="inline-flex rounded-md border border-hairline bg-canvas p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => {
                setVisualMode("sunburst");
                setHoveredKey(null);
              }}
              className={cn(
                "flex items-center gap-1 rounded px-2.5 py-1 font-medium cursor-pointer transition-colors",
                visualMode === "sunburst"
                  ? "bg-card text-fg shadow-2xs"
                  : "text-fg-muted hover:text-fg",
              )}
            >
              <CircleDot className="h-3 w-3" />
              <span>{t("atlas.viewSunburst")}</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setVisualMode("treemap");
                setHoveredKey(null);
              }}
              className={cn(
                "flex items-center gap-1 rounded px-2.5 py-1 font-medium cursor-pointer transition-colors",
                visualMode === "treemap"
                  ? "bg-card text-fg shadow-2xs"
                  : "text-fg-muted hover:text-fg",
              )}
            >
              <LayoutGrid className="h-3 w-3" />
              <span>{t("atlas.viewTreemap")}</span>
            </button>
          </div>
        </div>
      </div>

      {/* Compact Meta Strip */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline/70 bg-sidebar/25 px-4 py-1.5 text-[11px] text-fg-muted">
        {scope === "collection" ? (
          <>
            <span>{t("atlas.cleanChartHint")}</span>
            <div className="flex items-center gap-3 font-mono tabular-nums">
              <span className="inline-flex items-center gap-1 text-fg-secondary">
                <Type className="h-3 w-3 text-fg-muted" />
                {collectionStats.textChunks}
              </span>
              <span className="inline-flex items-center gap-1 text-amber-600 dark:text-amber-400">
                <ImageIcon className="h-3 w-3" />
                {collectionStats.visualChunks}
              </span>
            </div>
          </>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-3">
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full bg-delta-reused" />
                {t("diff.filterReused")} ({diffStats.counts.unchanged})
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full bg-delta-shifted" />
                {t("diff.filterShifted")} ({diffStats.counts.shifted})
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full bg-delta-inserted" />
                {t("diff.filterInserted")} ({diffStats.counts.added + diffStats.counts.modified})
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full bg-delta-danger" />
                {t("diff.filterExpired")} ({diffStats.counts.removed})
              </span>
            </div>
            <span className="font-mono font-medium text-delta-reused tabular-nums">
              {t("diff.reusedPct", { pct: formatPercent(diffStats.reuseRatio) })}
            </span>
          </>
        )}
      </div>

      {/* Balanced 50% Left Clean Visual Chart | 50% Right Text Detail & Interactive Legend */}
      {isEmpty ? (
        <div className="py-20 text-center text-xs text-fg-muted">{t("tree.empty")}</div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 items-stretch">
          {/* LEFT 50%: Pure Animated Chart (Centered on stacked mobile/tablet; 50/50 leader-lined on lg+) */}
          <div className="relative flex items-center justify-center bg-canvas/35 px-3 py-3 sm:py-4 lg:pr-0 select-none min-h-[260px] sm:min-h-[330px] lg:min-h-[380px]">
            {visualMode === "sunburst" ? (
              <svg
                viewBox={isWideSplit ? `0 0 ${SB_W} ${SB_H}` : "16 8 392 384"}
                className="h-[250px] sm:h-[310px] lg:h-[360px] w-full max-w-[360px] lg:max-w-[540px]"
                aria-label={t("atlas.viewSunburst")}
              >
                {/* Subtle orbital guide rings */}
                <circle
                  cx={SB_CX}
                  cy={SB_CY}
                  r={179}
                  fill="none"
                  stroke="currentColor"
                  strokeOpacity="0.06"
                  strokeDasharray="3 6"
                />
                <circle
                  cx={SB_CX}
                  cy={SB_CY}
                  r={60}
                  fill="none"
                  stroke="currentColor"
                  strokeOpacity="0.08"
                />

                {/* Smoothly Rotating Concentric Dual Rings */}
                <g transform={`rotate(${rotationDeg.toFixed(3)} ${SB_CX} ${SB_CY})`}>
                  {sunburst.outer.map((s) => {
                    const isFocused = activeSunburstFocus?.key === s.key;
                    return (
                      <path
                        key={s.key}
                        d={s.path}
                        fill={s.color}
                        fillOpacity={isFocused ? 0.94 : s.selected ? 0.82 : 0.38}
                        stroke="var(--bg-card)"
                        strokeWidth={isFocused ? 2.2 : 1.1}
                        className="cursor-pointer transition-[fill-opacity] duration-150"
                        onMouseEnter={() => setHoveredKey(s.key)}
                        onClick={() => {
                          setHoveredKey(s.key);
                          s.onClick();
                        }}
                      />
                    );
                  })}

                  {sunburst.inner.map((s) => {
                    const isFocused = activeSunburstFocus?.key === s.key;
                    return (
                      <path
                        key={s.key}
                        d={s.path}
                        fill={s.color}
                        fillOpacity={isFocused ? 0.96 : s.selected ? 0.86 : 0.66}
                        stroke="var(--bg-card)"
                        strokeWidth={isFocused ? 2.5 : 1.5}
                        className="cursor-pointer transition-[fill-opacity] duration-150"
                        onMouseEnter={() => setHoveredKey(s.key)}
                        onClick={() => {
                          setHoveredKey(s.key);
                          s.onClick();
                        }}
                      />
                    );
                  })}
                </g>

                {/* Minimal Center Focal Percentage */}
                <circle cx={SB_CX} cy={SB_CY} r={54} className="fill-card" />
                <text
                  x={SB_CX}
                  y={SB_CY + 5}
                  textAnchor="middle"
                  className="fill-fg font-mono text-[22px] font-semibold"
                >
                  {activeSunburstFocus ? `${activeSunburstFocus.sharePct}%` : `${activeDocs.length}`}
                </text>
                <text
                  x={SB_CX}
                  y={SB_CY + 22}
                  textAnchor="middle"
                  className="fill-fg-muted font-mono text-[9.5px] uppercase tracking-wider"
                >
                  {scope === "collection"
                    ? t("atlas.shareLabel")
                    : formatPercent(diffStats.reuseRatio)}
                </text>

                {/* Crisp Non-Crossing SVG Leader Line -> Right 50% Detail Card (Desktop 50/50 only) */}
                {isWideSplit && sunburstLeader && (
                  <g className="pointer-events-none">
                    <path
                      d={sunburstLeader.path}
                      fill="none"
                      stroke="var(--bg-card)"
                      strokeWidth={4.5}
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      strokeOpacity={0.85}
                    />
                    <path
                      d={sunburstLeader.path}
                      fill="none"
                      stroke={sunburstLeader.color}
                      strokeWidth={1.85}
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      strokeOpacity={0.92}
                    />
                    <circle
                      cx={sunburstLeader.x0}
                      cy={sunburstLeader.y0}
                      r={4.2}
                      fill={sunburstLeader.color}
                      stroke="var(--bg-card)"
                      strokeWidth={1.6}
                    />
                    <circle
                      cx={sunburstLeader.endX}
                      cy={sunburstLeader.endY}
                      r={4.5}
                      fill={sunburstLeader.color}
                    />
                    <circle
                      cx={sunburstLeader.endX}
                      cy={sunburstLeader.endY}
                      r={9}
                      fill={sunburstLeader.color}
                      fillOpacity={0.22}
                    />
                  </g>
                )}
              </svg>
            ) : (
              <svg
                viewBox={isWideSplit ? `0 0 ${TM_W} ${TM_H}` : "4 4 446 376"}
                className="h-[250px] sm:h-[310px] lg:h-[360px] w-full max-w-[440px] lg:max-w-[540px]"
                aria-label={t("atlas.viewTreemap")}
              >
                {/* Clean Proportional Geometric Blocks — ZERO text labels inside blocks */}
                {treemapTiles.map((tile) => {
                  const isFocused = activeTreemapFocus?.key === tile.key;
                  return (
                    <g
                      key={tile.key}
                      className="cursor-pointer"
                      onMouseEnter={() => setHoveredKey(tile.key)}
                      onClick={() => {
                        setHoveredKey(tile.key);
                        tile.onClick();
                      }}
                    >
                      <rect
                        x={tile.x}
                        y={tile.y}
                        width={tile.w}
                        height={tile.h}
                        rx={7}
                        ry={7}
                        fill={tile.color}
                        fillOpacity={isFocused ? 0.88 : tile.selected ? 0.7 : 0.34}
                        stroke={isFocused ? tile.color : "var(--bg-card)"}
                        strokeWidth={isFocused ? 2.4 : 1.5}
                        className="transition-all duration-150"
                      />
                      {tile.hasVisual && tile.w > 20 && tile.h > 20 && (
                        <circle
                          cx={tile.x + tile.w - 10}
                          cy={tile.y + 10}
                          r={3.5}
                          fill="#f59e0b"
                          stroke="var(--bg-card)"
                          strokeWidth={1.2}
                        />
                      )}
                    </g>
                  );
                })}

                {/* Halo-Cased SVG Leader Line -> Right 50% Detail Card (Desktop 50/50 only) */}
                {isWideSplit && treemapLeader && (
                  <g className="pointer-events-none">
                    <path
                      d={treemapLeader.path}
                      fill="none"
                      stroke="var(--bg-card)"
                      strokeWidth={4.8}
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      strokeOpacity={0.9}
                    />
                    <path
                      d={treemapLeader.path}
                      fill="none"
                      stroke={treemapLeader.color}
                      strokeWidth={1.9}
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      strokeOpacity={0.95}
                    />
                    <circle
                      cx={treemapLeader.x0}
                      cy={treemapLeader.y0}
                      r={4.5}
                      fill={treemapLeader.color}
                      stroke="var(--bg-card)"
                      strokeWidth={1.8}
                    />
                    <circle
                      cx={treemapLeader.endX}
                      cy={treemapLeader.endY}
                      r={4.5}
                      fill={treemapLeader.color}
                    />
                    <circle
                      cx={treemapLeader.endX}
                      cy={treemapLeader.endY}
                      r={9}
                      fill={treemapLeader.color}
                      fillOpacity={0.22}
                    />
                  </g>
                )}
              </svg>
            )}
          </div>

          {/* RIGHT 50%: Structured Active Callout + Interactive Legend Breakdown */}
          <div className="flex flex-col justify-between gap-3.5 border-t border-hairline lg:border-t-0 lg:border-l bg-sidebar/20 p-4 sm:p-5 min-w-0">
            {/* Active Focus Detail Callout (Leader line lands cleanly beside this card) */}
            {activeFocus && (
              <div
                className="rounded-xl border border-hairline-strong bg-card p-4 shadow-2xs transition-colors"
                style={{ borderLeftWidth: 3.5, borderLeftColor: activeFocus.color }}
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex items-center gap-1.5 text-[10px] font-medium uppercase tracking-wider text-fg-muted">
                      <span
                        className="h-2 w-2 rounded-full shrink-0"
                        style={{ backgroundColor: activeFocus.color }}
                      />
                      <span>{t("atlas.focusedItem")}</span>
                      {activeFocus.status && <DeltaBadge state={activeFocus.status} />}
                    </div>
                    <h3
                      className="text-sm font-semibold leading-snug text-fg line-clamp-2"
                      title={activeFocus.title}
                    >
                      {activeFocus.title}
                    </h3>
                    {activeFocus.subtitle && (
                      <p
                        className="truncate font-mono text-[11px] text-fg-muted"
                        title={activeFocus.subtitle}
                      >
                        {activeFocus.subtitle}
                      </p>
                    )}
                  </div>
                  <div className="shrink-0 text-right font-mono tabular-nums">
                    <div className="text-xl font-semibold text-fg leading-none">
                      {activeFocus.sharePct}%
                    </div>
                    <div className="mt-1 text-[10px] text-fg-muted uppercase">
                      {t("atlas.shareLabel")}
                    </div>
                  </div>
                </div>

                <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-hairline/70 pt-2.5 font-mono text-[11px] text-fg-secondary tabular-nums">
                  {activeFocus.chunks != null && (
                    <span className="inline-flex items-center gap-1 rounded-md border border-hairline bg-sidebar/60 px-2 py-0.5">
                      <Type className="h-3 w-3 text-fg-muted" />
                      {activeFocus.chunks} {t("docs.unitText")}
                    </span>
                  )}
                  {activeFocus.visuals != null && activeFocus.visuals > 0 && (
                    <span className="inline-flex items-center gap-1 rounded-md border border-delta-inserted/30 bg-delta-inserted/10 px-2 py-0.5 text-delta-inserted">
                      <ImageIcon className="h-3 w-3" />
                      {activeFocus.visuals} {t("docs.unitVisual")}
                    </span>
                  )}
                  {activeFocus.page != null && (
                    <Badge className="font-mono text-[10px]">p.{activeFocus.page}</Badge>
                  )}
                  {activeFocus.hash && (
                    <span className="inline-flex items-center gap-0.5 text-fg-muted">
                      <Hash className="h-3 w-3" />
                      {shortHash(activeFocus.hash, 8)}
                    </span>
                  )}
                </div>
              </div>
            )}

            {/* Scrollable Interactive Breakdown List (bi-directionally spins/highlights chart!) */}
            <div className="flex min-h-0 flex-1 flex-col space-y-2">
              <div className="flex items-center justify-between text-[10.5px] font-medium uppercase tracking-wider text-fg-muted">
                <span>{t("atlas.breakdownList")}</span>
                <span className="font-mono tabular-nums">{breakdownItems.length}</span>
              </div>
              <div className="max-h-[216px] space-y-1 overflow-y-auto pr-1">
                {breakdownItems.map((item) => {
                  const isFocused = activeFocus?.key === item.key;
                  return (
                    <button
                      key={item.key}
                      type="button"
                      onMouseEnter={() => setHoveredKey(item.key)}
                      onClick={item.onClick}
                      className={cn(
                        "group flex w-full items-center gap-2.5 rounded-lg border px-2.5 py-2 text-left transition-all cursor-pointer",
                        isFocused
                          ? "border-hairline-strong bg-card shadow-2xs"
                          : "border-transparent bg-transparent hover:bg-muted/55",
                      )}
                    >
                      <span
                        className="h-2.5 w-2.5 shrink-0 rounded-full transition-transform group-hover:scale-110"
                        style={{ backgroundColor: item.color }}
                      />
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center justify-between gap-2">
                          <span
                            className="truncate text-xs font-medium text-fg"
                            title={item.title}
                          >
                            {item.title}
                          </span>
                          <span className="shrink-0 font-mono text-[11px] font-semibold text-fg-secondary tabular-nums">
                            {item.sharePct}%
                          </span>
                        </div>
                        <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-muted/80">
                          <div
                            className="h-full rounded-full transition-all duration-300"
                            style={{
                              width: `${Math.max(4, Math.min(100, item.sharePct))}%`,
                              backgroundColor: item.color,
                              opacity: isFocused ? 0.95 : 0.6,
                            }}
                          />
                        </div>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
