import { useQuery } from "@tanstack/react-query";
import {
  BookOpen,
  Database,
  GitBranch,
  RotateCcw,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import type {
  CollectionVisualizationResponse,
  VisualizationChunkPoint,
} from "@/api/types";
import { Badge, Button, Card } from "@/components/ui/primitives";
import { VisualizationSkeleton } from "@/components/ui/Skeleton";
import { useI18n } from "@/i18n";
import { cn, formatDateTime } from "@/lib/utils";

import { useAtlasCamera } from "./useAtlasCamera";

type PartitionFilter = "all" | "active" | "staged" | "history";
type ModalityFilter = "all" | "text" | "visual_region";

interface ProjectedPoint {
  point: VisualizationChunkPoint;
  sx: number;
  sy: number;
  depth: number;
  radius: number;
}

const PARTITION_COLORS = {
  active: { fill: "#10b981", glow: "rgba(16, 185, 129, 0.28)", plane: "rgba(16, 185, 129, 0.08)", stroke: "rgba(16, 185, 129, 0.45)" },
  staged: { fill: "#f59e0b", glow: "rgba(245, 158, 11, 0.28)", plane: "rgba(245, 158, 11, 0.08)", stroke: "rgba(245, 158, 11, 0.45)" },
  history: { fill: "#6366f1", glow: "rgba(99, 102, 241, 0.25)", plane: "rgba(99, 102, 241, 0.07)", stroke: "rgba(99, 102, 241, 0.4)" },
} as const;

const PARTITION_Z: Record<"history" | "active" | "staged", number> = {
  history: -0.78,
  active: 0,
  staged: 0.78,
};

function SpaceTimeAtlas3D({
  data,
  points,
  selectedPointId,
  onSelectPoint,
}: {
  data: CollectionVisualizationResponse;
  points: VisualizationChunkPoint[];
  selectedPointId: string | null;
  onSelectPoint: (point: VisualizationChunkPoint) => void;
}) {
  const { t } = useI18n();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const projectedRef = useRef<ProjectedPoint[]>([]);
  const [resizeTick, setResizeTick] = useState(0);
  const [hovered, setHovered] = useState<{ point: VisualizationChunkPoint; x: number; y: number } | null>(null);
  const clearHover = useCallback(() => setHovered(null), []);
  const controls = useAtlasCamera(canvasRef, clearHover);
  const { yaw, pitch, zoom, x: panX, y: panY } = controls.camera;
  const hoveredId = hovered?.point.chunk_id;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const observer = new ResizeObserver(() => {
      clearHover();
      setResizeTick((n) => n + 1);
    });
    observer.observe(canvas);
    return () => observer.disconnect();
  }, [clearHover]);

  const normalizedCoords = useMemo(() => {
    const lineageOrder = new Map<string, number>();
    data.lineages.forEach((l, idx) => lineageOrder.set(l.lineage_id, idx));
    const totalLineages = Math.max(1, data.lineages.length);

    const times = data.points.map((p) => {
      const ts = Date.parse(p.valid_from || p.tx_from);
      return Number.isFinite(ts) ? ts : p.version * 86400_000;
    });
    const minT = times.length ? Math.min(...times) : 0;
    const maxT = times.length ? Math.max(...times) : 1;
    const spanT = Math.max(1, maxT - minT);

    const maxVer = Math.max(1, ...data.points.map((p) => p.version));
    const maxDepth = Math.max(1, ...data.points.map((p) => p.section_depth));

    return data.points.map((p, i) => {
      // Use valid time for X, falling back to version order when all times coincide.
      const tNorm = spanT > 1 ? (times[i] - minT) / spanT : maxVer > 1 ? (p.version - 1) / (maxVer - 1) : 0.5;
      const x = (tNorm * 2 - 1) * 1.15;

      // Y: Lineage lane + TOC section structural depth
      const lIdx = lineageOrder.get(p.lineage_id) ?? 0;
      const laneBase = totalLineages === 1 ? 0 : (lIdx / (totalLineages - 1)) * 1.6 - 0.8;
      const depthOffset = ((p.section_depth / maxDepth) - 0.5) * (1.2 / Math.max(2, totalLineages));
      const orderJitter = (((p.reading_order % 7) - 3) / 3) * 0.04;
      const y = Math.max(-1.05, Math.min(1.05, laneBase + depthOffset + orderJitter));

      // Z: Three-partition bi-temporal layer (History bottom, Active mid, Staged top)
      const z = PARTITION_Z[p.partition] + (p.modality === "visual_region" ? 0.08 : 0);

      return { point: p, x, y, z };
    });
  }, [data.lineages, data.points]);

  const visibleCoords = useMemo(() => {
    const visible = new Set(points);
    return normalizedCoords.filter(({ point }) => visible.has(point));
  }, [normalizedCoords, points]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width || !height) return;
    const pixelWidth = Math.round(width * dpr);
    const pixelHeight = Math.round(height * dpr);
    if (canvas.width !== pixelWidth) canvas.width = pixelWidth;
    if (canvas.height !== pixelHeight) canvas.height = pixelHeight;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const isDark = document.documentElement.classList.contains("dark");
    ctx.clearRect(0, 0, width, height);

    const cx = width / 2 + panX;
    const cy = height / 2 + panY;
    const scale = Math.min(Math.max(1, width - 48) / 3.45, Math.max(1, height - 90) / 2.85) * zoom;

    const cosY = Math.cos(yaw);
    const sinY = Math.sin(yaw);
    const cosP = Math.cos(pitch);
    const sinP = Math.sin(pitch);

    const project = (x: number, y: number, z: number) => {
      // Rotate around Z (yaw), then tilt (pitch)
      const rx = x * cosY - y * sinY;
      const ry = x * sinY + y * cosY;
      const rz = z;
      const py = ry * cosP - rz * sinP;
      const pz = ry * sinP + rz * cosP;
      const perspective = 3.8 / (3.8 - py * 0.72);
      return {
        sx: cx + rx * scale * perspective,
        sy: cy - pz * scale * perspective,
        depth: py,
        perspective,
      };
    };

    // Draw three translucent partition planes (History, Active, Staged) for clear spatial reference
    const planes: Array<{ key: "history" | "active" | "staged"; z: number; label: string }> = [
      { key: "history", z: PARTITION_Z.history, label: t("viz.partitionHistory") },
      { key: "active", z: PARTITION_Z.active, label: t("viz.partitionActive") },
      { key: "staged", z: PARTITION_Z.staged, label: t("viz.partitionStaged") },
    ];

    // Sort planes back-to-front by center depth
    const sortedPlanes = [...planes].sort(
      (a, b) => project(0, 0, a.z).depth - project(0, 0, b.z).depth,
    );

    for (const plane of sortedPlanes) {
      const c = PARTITION_COLORS[plane.key];
      const corners = [
        project(-1.25, -1.1, plane.z),
        project(1.25, -1.1, plane.z),
        project(1.25, 1.1, plane.z),
        project(-1.25, 1.1, plane.z),
      ];
      ctx.beginPath();
      ctx.moveTo(corners[0].sx, corners[0].sy);
      corners.slice(1).forEach((pt) => ctx.lineTo(pt.sx, pt.sy));
      ctx.closePath();
      ctx.fillStyle = c.plane;
      ctx.fill();
      ctx.strokeStyle = c.stroke;
      ctx.lineWidth = 1;
      ctx.stroke();

      // Subtle grid lines on Active plane
      if (plane.key === "active") {
        ctx.strokeStyle = isDark ? "rgba(255,255,255,0.06)" : "rgba(15,23,42,0.06)";
        ctx.lineWidth = 0.75;
        for (let g = -1; g <= 1; g += 0.5) {
          const a = project(g * 1.25, -1.1, plane.z);
          const b = project(g * 1.25, 1.1, plane.z);
          ctx.beginPath();
          ctx.moveTo(a.sx, a.sy);
          ctx.lineTo(b.sx, b.sy);
          ctx.stroke();

          const d1 = project(-1.25, g * 1.1, plane.z);
          const d2 = project(1.25, g * 1.1, plane.z);
          ctx.beginPath();
          ctx.moveTo(d1.sx, d1.sy);
          ctx.lineTo(d2.sx, d2.sy);
          ctx.stroke();
        }
      }

      // Plane label on right edge
      const labelPos = project(1.3, -1.0, plane.z);
      ctx.font = "600 10px ui-monospace, SFMono-Regular, monospace";
      ctx.fillStyle = c.fill;
      ctx.fillText(plane.label.toUpperCase(), labelPos.sx + 4, labelPos.sy + 3);
    }

    // Draw primary axes (X = Timeline, Y = Lineage/TOC Depth, Z = Partition Layer)
    const origin = project(-1.25, -1.1, -0.92);
    const xEnd = project(1.38, -1.1, -0.92);
    const yEnd = project(-1.25, 1.25, -0.92);
    const zEnd = project(-1.25, -1.1, 1.02);

    ctx.strokeStyle = isDark ? "rgba(255,255,255,0.28)" : "rgba(15,23,42,0.28)";
    ctx.lineWidth = 1.2;
    for (const end of [xEnd, yEnd, zEnd]) {
      ctx.beginPath();
      ctx.moveTo(origin.sx, origin.sy);
      ctx.lineTo(end.sx, end.sy);
      ctx.stroke();
    }

    ctx.font = "500 10.5px Inter, system-ui, sans-serif";
    ctx.fillStyle = isDark ? "rgba(255,255,255,0.7)" : "rgba(15,23,42,0.7)";
    ctx.fillText(`X · ${t("viz.axisTimeline")}`, xEnd.sx + 4, xEnd.sy + 3);
    ctx.fillText(`Y · ${t("viz.axisTocDepth")}`, yEnd.sx - 18, yEnd.sy - 6);
    ctx.fillText(`Z · ${t("viz.axisPartition")}`, zEnd.sx - 8, zEnd.sy - 8);

    // Draw subtle evolution filaments connecting same-lineage consecutive versions
    const byLineage = new Map<string, Array<{ x: number; y: number; z: number; version: number }>>();
    for (const item of visibleCoords) {
      const list = byLineage.get(item.point.lineage_id) ?? [];
      list.push({ x: item.x, y: item.y, z: item.z, version: item.point.version });
      byLineage.set(item.point.lineage_id, list);
    }

    ctx.save();
    ctx.setLineDash([3, 3]);
    ctx.lineWidth = 1;
    ctx.strokeStyle = isDark ? "rgba(255,255,255,0.14)" : "rgba(15,23,42,0.14)";
    for (const list of byLineage.values()) {
      const centroids = new Map<number, { sx: number; sy: number; n: number }>();
      for (const p of list) {
        const proj = project(p.x, p.y, p.z);
        const cur = centroids.get(p.version) ?? { sx: 0, sy: 0, n: 0 };
        cur.sx += proj.sx;
        cur.sy += proj.sy;
        cur.n += 1;
        centroids.set(p.version, cur);
      }
      const orderedVers = [...centroids.entries()].sort((a, b) => a[0] - b[0]);
      if (orderedVers.length > 1) {
        ctx.beginPath();
        orderedVers.forEach(([, c], idx) => {
          const px = c.sx / c.n;
          const py = c.sy / c.n;
          if (idx === 0) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        });
        ctx.stroke();
      }
    }
    ctx.restore();

    // Project and depth-sort chunk points
    const projected: ProjectedPoint[] = visibleCoords
      .map(({ point, x, y, z }) => {
        const p = project(x, y, z);
        const baseRadius = point.modality === "visual_region" ? 5.6 : 4.2;
        return {
          point,
          sx: p.sx,
          sy: p.sy,
          depth: p.depth,
          radius: baseRadius * Math.max(0.75, Math.min(1.4, p.perspective)),
        };
      })
      .sort((a, b) => a.depth - b.depth);

    projectedRef.current = projected;

    // Render points: Circle for text, Diamond + Halo for visual_region
    for (const item of projected) {
      const c = PARTITION_COLORS[item.point.partition];
      const isSelected = item.point.chunk_id === selectedPointId;
      const isHovered = hoveredId === item.point.chunk_id;

      if (isSelected || isHovered || item.point.modality === "visual_region") {
        ctx.beginPath();
        ctx.arc(item.sx, item.sy, item.radius + (isSelected || isHovered ? 4.5 : 2.5), 0, Math.PI * 2);
        ctx.fillStyle = c.glow;
        ctx.fill();
      }

      ctx.fillStyle = c.fill;
      ctx.strokeStyle = isSelected || isHovered
        ? isDark ? "#ffffff" : "#0f172a"
        : isDark ? "rgba(0,0,0,0.55)" : "rgba(255,255,255,0.85)";
      ctx.lineWidth = isSelected || isHovered ? 2 : 1;

      if (item.point.modality === "visual_region") {
        const r = item.radius * 1.15;
        ctx.beginPath();
        ctx.moveTo(item.sx, item.sy - r);
        ctx.lineTo(item.sx + r, item.sy);
        ctx.lineTo(item.sx, item.sy + r);
        ctx.lineTo(item.sx - r, item.sy);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
      } else {
        ctx.beginPath();
        ctx.arc(item.sx, item.sy, item.radius, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      }
    }
  }, [visibleCoords, yaw, pitch, zoom, panX, panY, resizeTick, selectedPointId, hoveredId, t]);

  const hitTest = (clientX: number, clientY: number) => {
    const canvas = canvasRef.current;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const x = clientX - rect.left;
    const y = clientY - rect.top;
    let best: ProjectedPoint | null = null;
    let bestDist = 14;
    for (let i = projectedRef.current.length - 1; i >= 0; i--) {
      const item = projectedRef.current[i];
      const dist = Math.hypot(item.sx - x, item.sy - y);
      if (dist < bestDist) {
        best = item;
        bestDist = dist;
      }
    }
    return best ? { point: best.point, x, y } : null;
  };

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => controls.preset("iso")}
            className="h-7 px-2.5 text-[11px]"
          >
            {t("viz.presetIso")}
          </Button>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => controls.preset("top")}
            className="h-7 px-2.5 text-[11px]"
          >
            {t("viz.presetTop")}
          </Button>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => controls.preset("front")}
            className="h-7 px-2.5 text-[11px]"
          >
            {t("viz.presetFront")}
          </Button>
        </div>
        <div className="flex items-center gap-1">
          <Button
            variant="ghost"
            size="sm"
            aria-label="Zoom out"
            onClick={() => controls.zoomBy(1 / 1.2)}
            className="h-7 w-7 p-0"
          >
            <ZoomOut className="h-3.5 w-3.5" />
          </Button>
          <span className="w-10 text-center font-mono text-[11px] text-fg-muted">
            {Math.round(zoom * 100)}%
          </span>
          <Button
            variant="ghost"
            size="sm"
            aria-label="Zoom in"
            onClick={() => controls.zoomBy(1.2)}
            className="h-7 w-7 p-0"
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </Button>
          <Button
            variant="ghost"
            size="sm"
            aria-label="Reset camera"
            onClick={() => controls.preset("iso")}
            className="h-7 w-7 p-0"
          >
            <RotateCcw className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>

      <div className="relative min-h-24 flex-1 overflow-hidden rounded-xl border border-hairline bg-sidebar/45">
        <canvas
          ref={canvasRef}
          tabIndex={0}
          aria-label={t("viz.modeAtlas3d")}
          aria-describedby="atlas-controls"
          className="absolute inset-0 block h-full w-full cursor-grab touch-none select-none active:cursor-grabbing focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent"
          onContextMenu={(event) => event.preventDefault()}
          onKeyDown={controls.keyDown}
          onPointerDown={controls.pointerDown}
          onPointerMove={(event) => {
            if (!controls.pointerMove(event) && event.pointerType !== "touch") {
              setHovered(hitTest(event.clientX, event.clientY));
            }
          }}
          onPointerUp={(event) => {
            if (controls.finishPointer(event)) {
              const hit = hitTest(event.clientX, event.clientY);
              if (hit) onSelectPoint(hit.point);
            }
          }}
          onPointerCancel={controls.finishPointer}
          onLostPointerCapture={controls.finishPointer}
          onPointerLeave={clearHover}
        />
        {points.length === 0 && (
          <p className="pointer-events-none absolute inset-x-0 top-3 text-center text-xs text-fg-muted">
            {t("viz.noMatchingChunks")}
          </p>
        )}

        {/* Legend Overlay */}
        <div className="pointer-events-none absolute bottom-3 left-3 flex flex-wrap items-center gap-2 rounded-lg border border-hairline bg-card/85 px-2.5 py-1.5 text-[10.5px] text-fg-secondary backdrop-blur-sm">
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-[#10b981]" />
            {t("viz.partitionActive")}
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-[#f59e0b]" />
            {t("viz.partitionStaged")}
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-[#6366f1]" />
            {t("viz.partitionHistory")}
          </span>
          <span className="text-fg-muted">·</span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rounded-full border border-fg-secondary" />
            {t("viz.modalityText")}
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rotate-45 border border-fg-secondary" />
            {t("viz.modalityVisual")}
          </span>
        </div>

        {/* Hover Tooltip */}
        {hovered && (
          <div
            className="pointer-events-none absolute z-20 hidden w-64 max-w-[calc(100%-1rem)] sm:block rounded-xl border border-hairline-strong bg-card/95 p-3 shadow-lg backdrop-blur-md space-y-1"
            style={{
              left: Math.max(8, Math.min(hovered.x + 14, (canvasRef.current?.clientWidth ?? 480) - 264)),
              top: Math.max(8, Math.min(hovered.y - 12, (canvasRef.current?.clientHeight ?? 360) - 132)),
            }}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="truncate text-xs font-semibold text-fg">{hovered.point.doc_title}</span>
              <Badge className="shrink-0 font-mono text-[10px]">v{hovered.point.version}</Badge>
            </div>
            <div className="flex flex-wrap items-center gap-1 text-[10px]">
              <Badge className="font-mono">{hovered.point.partition}</Badge>
              <Badge className="font-mono">{hovered.point.modality}</Badge>
              {hovered.point.page_num != null && (
                <span className="font-mono text-fg-muted">p.{hovered.point.page_num}</span>
              )}
            </div>
            {hovered.point.section_path && (
              <div className="truncate font-mono text-[10px] text-fg-secondary">
                {hovered.point.section_path}
              </div>
            )}
            {hovered.point.text_preview && (
              <p className="line-clamp-2 text-[10.5px] leading-snug text-fg-muted">
                {hovered.point.text_preview}
              </p>
            )}
          </div>
        )}
      </div>
      <p id="atlas-controls" className="text-[11px] leading-snug text-fg-muted">
        <span className="hidden sm:inline">{t("viz.orbitHint")}</span>
        <span className="sm:hidden">{t("viz.touchHelp")}</span>
        <span className="sr-only"> {t("viz.keyboardHelp")}</span>
      </p>
    </div>
  );
}

export function DatabaseVisualization({
  collection,
  onOpenReader,
}: {
  collection: string;
  onOpenReader: (target: {
    collection: string;
    lineageId: string;
    version: number;
    title: string;
  }) => void;
}) {
  const { t } = useI18n();
  const navigate = useNavigate();

  const [partitionFilter, setPartitionFilter] = useState<PartitionFilter>("all");
  const [modalityFilter, setModalityFilter] = useState<ModalityFilter>("all");
  const [selectedLineageId, setSelectedLineageId] = useState<string | null>(null);
  const [selectedPoint, setSelectedPoint] = useState<string | null>(null);

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ["collection-visualize", collection],
    queryFn: () => api.visualizeCollection(collection, 450),
  });

  const points = useMemo(() => (data?.points ?? []).filter((point) =>
    (partitionFilter === "all" || point.partition === partitionFilter)
      && (modalityFilter === "all" || point.modality === modalityFilter)
      && (!selectedLineageId || point.lineage_id === selectedLineageId),
  ), [data, partitionFilter, modalityFilter, selectedLineageId]);
  const selectedChunk = points.find((point) => point.chunk_id === selectedPoint);

  if (isLoading) {
    return <VisualizationSkeleton />;
  }

  if (isError || !data) {
    return (
      <Card className="p-8 text-center space-y-3">
        <p className="text-xs text-delta-danger">
          {error instanceof Error ? error.message : t("settings.loadErrorTitle")}
        </p>
        <Button variant="secondary" size="sm" onClick={() => void refetch()}>
          {t("common.retry")}
        </Button>
      </Card>
    );
  }

  if (data.lineages.length === 0) {
    return (
      <Card className="p-10 text-center space-y-2">
        <Database className="mx-auto h-6 w-6 text-fg-muted/70" />
        <div className="text-sm font-medium text-fg">{t("viz.emptyTitle")}</div>
        <p className="text-xs text-fg-muted">{t("viz.emptyDesc")}</p>
      </Card>
    );
  }

  const selectClass = "h-8 min-w-0 rounded-md border border-hairline bg-card px-2 text-xs text-fg";

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label={t("viz.axisPartition")}
          className={selectClass}
          value={partitionFilter}
          onChange={(event) => { setPartitionFilter(event.target.value as PartitionFilter); setSelectedPoint(null); }}
        >
          <option value="all">{t("viz.allPartitions")}</option>
          <option value="active">{t("viz.partitionActive")}</option>
          <option value="staged">{t("viz.partitionStaged")}</option>
          <option value="history">{t("viz.partitionHistory")}</option>
        </select>
        <select
          aria-label={t("viz.allModalities")}
          className={selectClass}
          value={modalityFilter}
          onChange={(event) => { setModalityFilter(event.target.value as ModalityFilter); setSelectedPoint(null); }}
        >
          <option value="all">{t("viz.allModalities")}</option>
          <option value="text">{t("viz.modalityText")}</option>
          <option value="visual_region">{t("viz.modalityVisual")}</option>
        </select>
        <select
          aria-label={t("viz.allDocuments")}
          className={cn(selectClass, "max-w-full sm:max-w-64")}
          value={selectedLineageId ?? ""}
          onChange={(event) => { setSelectedLineageId(event.target.value || null); setSelectedPoint(null); }}
        >
          <option value="">{t("viz.allDocuments")}</option>
          {data.lineages.map((lineage) => (
            <option key={lineage.lineage_id} value={lineage.lineage_id}>{lineage.title}</option>
          ))}
        </select>
        <span className="text-[11px] tabular-nums text-fg-muted sm:ml-auto">
          {data.truncated
            ? t("viz.filteredSample", { count: points.length, total: data.points.length })
            : t("viz.visibleChunks", { count: points.length })}
        </span>
      </div>

      <div className="flex min-h-0 flex-1 flex-col gap-2 lg:flex-row">
        <SpaceTimeAtlas3D
          data={data}
          points={points}
          selectedPointId={selectedChunk?.chunk_id ?? null}
          onSelectPoint={(point) => setSelectedPoint(point.chunk_id)}
        />
        {selectedChunk && (
          <aside className="max-h-[28dvh] space-y-3 overflow-auto rounded-xl border border-hairline bg-card p-3 lg:max-h-none lg:w-64 lg:shrink-0">
            <div className="flex items-start justify-between gap-2">
              <h3 className="text-sm font-semibold text-fg">{selectedChunk.doc_title}</h3>
              <Button variant="ghost" size="sm" className="h-6 w-6 shrink-0 p-0" aria-label={t("viz.closeDetails")} onClick={() => setSelectedPoint(null)}>
                <X className="h-3.5 w-3.5" />
              </Button>
            </div>
            <div className="flex flex-wrap items-center gap-1">
              <Badge>v{selectedChunk.version}</Badge>
              <Badge>{t(selectedChunk.partition === "active" ? "viz.partitionActive" : selectedChunk.partition === "staged" ? "viz.partitionStaged" : "viz.partitionHistory")}</Badge>
              <Badge>{t(selectedChunk.modality === "visual_region" ? "viz.modalityVisual" : "viz.modalityText")}</Badge>
              {selectedChunk.page_num != null && <Badge>p.{selectedChunk.page_num}</Badge>}
            </div>
            <p className="break-words text-xs text-fg-muted">{selectedChunk.section_path || t("viz.unsectioned")}</p>
            <dl className="space-y-1 text-[11px] text-fg-muted">
              <div><dt className="inline">{t("viz.validFrom")} </dt><dd className="inline">{formatDateTime(selectedChunk.valid_from)}</dd></div>
              <div><dt className="inline">{t("viz.recordedFrom")} </dt><dd className="inline">{formatDateTime(selectedChunk.tx_from)}</dd></div>
            </dl>
            {selectedChunk.text_preview && <p className="break-words text-xs leading-relaxed text-fg-secondary">{selectedChunk.text_preview}</p>}
            <div className="flex flex-wrap items-center gap-1.5">
              <Button
                variant="secondary"
                size="sm"
                onClick={() => onOpenReader({
                  collection,
                  lineageId: selectedChunk.lineage_id,
                  version: selectedChunk.version,
                  title: selectedChunk.doc_title,
                })}
              >
                <BookOpen className="h-3 w-3" />
                {t("reader.open")}
              </Button>
              <Button variant="ghost" size="sm" onClick={() => navigate(`/tree/${selectedChunk.lineage_id}`)}>
                <GitBranch className="h-3 w-3" />
                {t("docs.actionTree")}
              </Button>
            </div>
          </aside>
        )}
      </div>
    </div>
  );
}
