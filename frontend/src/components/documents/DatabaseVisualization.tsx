import { useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  BookOpen,
  Box,
  Database,
  FileDiff,
  GitBranch,
  Image as ImageIcon,
  Info,
  Layers,
  RotateCcw,
  Type,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "@/api/client";
import type {
  CollectionVisualizationResponse,
  VisualizationChunkPoint,
  VisualizationLineage,
} from "@/api/types";
import { Badge, Button, Card } from "@/components/ui/primitives";
import { VisualizationSkeleton } from "@/components/ui/Skeleton";
import { useI18n } from "@/i18n";
import { cn, formatDateTime, formatPercent } from "@/lib/utils";

type VizMode = "matrix" | "atlas3d";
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
  const dragRef = useRef<{ active: boolean; x: number; y: number; moved: number }>({
    active: false,
    x: 0,
    y: 0,
    moved: 0,
  });

  const [yaw, setYaw] = useState(-0.62);
  const [pitch, setPitch] = useState(0.42);
  const [zoom, setZoom] = useState(1.0);
  const [resizeTick, setResizeTick] = useState(0);
  const [hovered, setHovered] = useState<{ point: VisualizationChunkPoint; x: number; y: number } | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      setZoom((z) =>
        Math.max(0.65, Math.min(1.8, Number((z - Math.sign(e.deltaY) * 0.08).toFixed(2)))),
      );
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    const observer =
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(() => setResizeTick((n) => n + 1))
        : null;
    observer?.observe(canvas);
    return () => {
      canvas.removeEventListener("wheel", onWheel);
      observer?.disconnect();
    };
  }, []);

  const normalizedCoords = useMemo(() => {
    const lineageOrder = new Map<string, number>();
    data.lineages.forEach((l, idx) => lineageOrder.set(l.lineage_id, idx));
    const totalLineages = Math.max(1, data.lineages.length);

    const times = points.map((p) => {
      const ts = Date.parse(p.valid_from || p.tx_from);
      return Number.isFinite(ts) ? ts : p.version * 86400_000;
    });
    const minT = times.length ? Math.min(...times) : 0;
    const maxT = times.length ? Math.max(...times) : 1;
    const spanT = Math.max(1, maxT - minT);

    const maxVer = Math.max(1, ...points.map((p) => p.version));
    const maxDepth = Math.max(1, ...points.map((p) => p.section_depth));

    return points.map((p, i) => {
      // X: Bi-temporal timeline (blend valid_from and version progression for clean spread)
      const tNorm = spanT > 1 ? (times[i] - minT) / spanT : (p.version - 1) / Math.max(1, maxVer - 1 || 1);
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
  }, [data.lineages, points]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const rect = canvas.getBoundingClientRect();
    const width = Math.max(320, Math.floor(rect.width));
    const height = Math.max(340, Math.floor(rect.height));
    canvas.width = width * dpr;
    canvas.height = height * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const isDark = document.documentElement.classList.contains("dark");
    ctx.clearRect(0, 0, width, height);

    const cx = width * 0.5;
    const cy = height * 0.52;
    const scale = Math.min(width, height) * 0.34 * zoom;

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
    for (const item of normalizedCoords) {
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
    const projected: ProjectedPoint[] = normalizedCoords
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
      const isHovered = hovered?.point.chunk_id === item.point.chunk_id;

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
  }, [normalizedCoords, yaw, pitch, zoom, resizeTick, selectedPointId, hovered, t]);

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
      if (dist <= bestDist) {
        best = item;
        bestDist = dist;
      }
    }
    return best ? { point: best.point, x, y } : null;
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => { setYaw(-0.62); setPitch(0.42); setZoom(1.0); }}
            className="h-7 px-2.5 text-[11px]"
          >
            {t("viz.presetIso")}
          </Button>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => { setYaw(0); setPitch(1.38); setZoom(1.05); }}
            className="h-7 px-2.5 text-[11px]"
          >
            {t("viz.presetTop")}
          </Button>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => { setYaw(0); setPitch(0.08); setZoom(1.05); }}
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
            onClick={() => setZoom((z) => Math.max(0.65, Number((z - 0.15).toFixed(2))))}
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
            onClick={() => setZoom((z) => Math.min(1.8, Number((z + 0.15).toFixed(2))))}
            className="h-7 w-7 p-0"
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </Button>
          <Button
            variant="ghost"
            size="sm"
            aria-label="Reset camera"
            onClick={() => { setYaw(-0.62); setPitch(0.42); setZoom(1.0); }}
            className="h-7 w-7 p-0"
          >
            <RotateCcw className="h-3.5 w-3.5" />
          </Button>
        </div>
      </div>

      <div className="relative overflow-hidden rounded-xl border border-hairline bg-gradient-to-b from-sidebar/60 via-canvas to-sidebar/40">
        <canvas
          ref={canvasRef}
          className="block h-[420px] w-full cursor-grab active:cursor-grabbing touch-none"
          onPointerDown={(e) => {
            dragRef.current = { active: true, x: e.clientX, y: e.clientY, moved: 0 };
            e.currentTarget.setPointerCapture(e.pointerId);
          }}
          onPointerMove={(e) => {
            if (dragRef.current.active) {
              const dx = e.clientX - dragRef.current.x;
              const dy = e.clientY - dragRef.current.y;
              dragRef.current.x = e.clientX;
              dragRef.current.y = e.clientY;
              dragRef.current.moved += Math.hypot(dx, dy);
              setYaw((prev) => prev + dx * 0.008);
              setPitch((prev) => Math.max(-1.35, Math.min(1.45, prev + dy * 0.007)));
              setHovered(null);
            } else {
              setHovered(hitTest(e.clientX, e.clientY));
            }
          }}
          onPointerUp={(e) => {
            const wasClick = dragRef.current.active && dragRef.current.moved < 5;
            dragRef.current.active = false;
            if (e.currentTarget.hasPointerCapture(e.pointerId)) {
              e.currentTarget.releasePointerCapture(e.pointerId);
            }
            if (wasClick) {
              const hit = hitTest(e.clientX, e.clientY);
              if (hit) onSelectPoint(hit.point);
            }
          }}
          onPointerLeave={() => {
            dragRef.current.active = false;
            setHovered(null);
          }}
        />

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

        <div className="pointer-events-none absolute right-3 top-3 rounded-md border border-hairline bg-card/80 px-2 py-1 text-[10px] text-fg-muted backdrop-blur-sm">
          {t("viz.orbitHint")}
        </div>

        {/* Hover Tooltip */}
        {hovered && (
          <div
            className="pointer-events-none absolute z-20 w-64 rounded-xl border border-hairline-strong bg-card/95 p-3 shadow-lg backdrop-blur-md space-y-1"
            style={{
              left: Math.min(hovered.x + 14, (canvasRef.current?.clientWidth ?? 480) - 270),
              top: Math.max(10, hovered.y - 12),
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

  const [mode, setMode] = useState<VizMode>("matrix");
  const [partitionFilter, setPartitionFilter] = useState<PartitionFilter>("all");
  const [modalityFilter, setModalityFilter] = useState<ModalityFilter>("all");
  const [selectedLineageId, setSelectedLineageId] = useState<string | null>(null);
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null);
  const [selectedPoint, setSelectedPoint] = useState<VisualizationChunkPoint | null>(null);

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: ["collection-visualize", collection],
    queryFn: () => api.visualizeCollection(collection, 450),
  });

  const filteredPoints = useMemo(() => {
    if (!data) return [];
    return data.points.filter((p) => {
      if (partitionFilter !== "all" && p.partition !== partitionFilter) return false;
      if (modalityFilter !== "all" && p.modality !== modalityFilter) return false;
      return true;
    });
  }, [data, partitionFilter, modalityFilter]);

  const activeLineage: VisualizationLineage | null = useMemo(() => {
    if (!data || data.lineages.length === 0) return null;
    return (
      data.lineages.find((l) => l.lineage_id === selectedLineageId) ?? data.lineages[0]
    );
  }, [data, selectedLineageId]);

  const inspectedChunks = useMemo(() => {
    if (!activeLineage) return [];
    return filteredPoints.filter(
      (p) =>
        p.lineage_id === activeLineage.lineage_id &&
        (selectedVersion === null || p.version === selectedVersion),
    );
  }, [filteredPoints, activeLineage, selectedVersion]);

  const groupedBySection = useMemo(() => {
    const map = new Map<string, VisualizationChunkPoint[]>();
    for (const pt of inspectedChunks) {
      const key = pt.section_path || t("viz.unsectioned");
      const list = map.get(key) ?? [];
      list.push(pt);
      map.set(key, list);
    }
    return [...map.entries()];
  }, [inspectedChunks, t]);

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

  const totalPartitionChunks = Math.max(
    1,
    data.collection.active_chunks + data.collection.staged_chunks + data.collection.history_chunks,
  );
  const totalModalityChunks = Math.max(1, data.summary.text_chunks + data.summary.visual_chunks);

  if (data.lineages.length === 0) {
    return (
      <Card className="p-10 text-center space-y-2">
        <Database className="mx-auto h-6 w-6 text-fg-muted/70" />
        <div className="text-sm font-medium text-fg">{t("viz.emptyTitle")}</div>
        <p className="text-xs text-fg-muted">{t("viz.emptyDesc")}</p>
      </Card>
    );
  }

  return (
    <div className="space-y-4">
      {/* 1. Storage Topology KPI Strip */}
      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
        <Card className="p-3.5 space-y-2">
          <div className="flex items-center justify-between text-[11px] text-fg-muted">
            <span>{t("viz.kpiPartitions")}</span>
            <Layers className="h-3.5 w-3.5" />
          </div>
          <div className="flex items-baseline gap-2 font-mono tabular-nums">
            <span className="text-lg font-semibold text-delta-reused">
              {data.collection.active_chunks}
            </span>
            <span className="text-[11px] text-fg-muted">
              / {data.collection.staged_chunks} / {data.collection.history_chunks}
            </span>
          </div>
          <div className="flex h-1.5 w-full overflow-hidden rounded-full bg-muted">
            <div
              className="bg-delta-reused"
              style={{ width: `${(data.collection.active_chunks / totalPartitionChunks) * 100}%` }}
            />
            <div
              className="bg-delta-inserted"
              style={{ width: `${(data.collection.staged_chunks / totalPartitionChunks) * 100}%` }}
            />
            <div
              className="bg-delta-shifted"
              style={{ width: `${(data.collection.history_chunks / totalPartitionChunks) * 100}%` }}
            />
          </div>
          <div className="flex items-center justify-between text-[10px] text-fg-muted">
            <span>{t("viz.partitionActive")}</span>
            <span>{t("viz.partitionStaged")}</span>
            <span>{t("viz.partitionHistory")}</span>
          </div>
        </Card>

        <Card className="p-3.5 space-y-1.5">
          <div className="flex items-center justify-between text-[11px] text-fg-muted">
            <span>{t("viz.kpiLineages")}</span>
            <GitBranch className="h-3.5 w-3.5" />
          </div>
          <div className="flex items-baseline gap-2 font-mono tabular-nums">
            <span className="text-lg font-semibold text-fg">{data.summary.total_lineages}</span>
            <span className="text-[11px] text-fg-muted">
              · {t("viz.versionsCount", { count: data.summary.total_versions })}
            </span>
          </div>
          <p className="text-[11px] text-fg-muted">
            {data.summary.avg_reuse_ratio !== null
              ? t("viz.avgReuse", { pct: formatPercent(data.summary.avg_reuse_ratio) })
              : t("viz.singleVersionOnly")}
          </p>
        </Card>

        <Card className="p-3.5 space-y-2">
          <div className="flex items-center justify-between text-[11px] text-fg-muted">
            <span>{t("viz.kpiModality")}</span>
            <ImageIcon className="h-3.5 w-3.5 text-delta-inserted" />
          </div>
          <div className="flex items-baseline gap-2 font-mono tabular-nums">
            <span className="text-lg font-semibold text-fg">{data.summary.text_chunks}</span>
            <span className="text-[11px] text-fg-muted">{t("viz.modalityText")}</span>
            <span className="text-sm font-semibold text-delta-inserted">
              {data.summary.visual_chunks}
            </span>
            <span className="text-[11px] text-fg-muted">{t("viz.modalityVisual")}</span>
          </div>
          <div className="flex h-1.5 w-full overflow-hidden rounded-full bg-muted">
            <div
              className="bg-fg/65"
              style={{ width: `${(data.summary.text_chunks / totalModalityChunks) * 100}%` }}
            />
            <div
              className="bg-delta-inserted"
              style={{ width: `${(data.summary.visual_chunks / totalModalityChunks) * 100}%` }}
            />
          </div>
        </Card>

        <Card className="p-3.5 space-y-1.5">
          <div className="flex items-center justify-between text-[11px] text-fg-muted">
            <span>{t("viz.kpiStructure")}</span>
            <Database className="h-3.5 w-3.5" />
          </div>
          <div className="flex items-baseline gap-2 font-mono tabular-nums">
            <span className="text-lg font-semibold text-fg">{data.summary.total_toc_nodes}</span>
            <span className="text-[11px] text-fg-muted">{t("viz.tocNodes")}</span>
          </div>
          <p className="truncate font-mono text-[10.5px] text-fg-muted">
            {data.collection.storage_backend} · {data.collection.embedding_dim}d · {data.collection.embed_model}
          </p>
        </Card>
      </div>

      {/* 2. Mode & Filter Toolbar */}
      <Card className="p-4 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="inline-flex rounded-lg border border-hairline bg-sidebar p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setMode("matrix")}
              className={cn(
                "inline-flex cursor-pointer items-center gap-1.5 rounded-[6px] px-3 py-1.5 font-medium transition-colors",
                mode === "matrix" ? "bg-card text-fg shadow-2xs" : "text-fg-muted hover:text-fg",
              )}
            >
              <Layers className="h-3.5 w-3.5" />
              <span>{t("viz.modeMatrix")}</span>
            </button>
            <button
              type="button"
              onClick={() => setMode("atlas3d")}
              className={cn(
                "inline-flex cursor-pointer items-center gap-1.5 rounded-[6px] px-3 py-1.5 font-medium transition-colors",
                mode === "atlas3d" ? "bg-card text-fg shadow-2xs" : "text-fg-muted hover:text-fg",
              )}
            >
              <Box className="h-3.5 w-3.5" />
              <span>{t("viz.modeAtlas3d")}</span>
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* Partition Filter */}
            <div className="inline-flex rounded-full border border-hairline bg-sidebar/60 p-0.5 text-[11px]">
              {(
                [
                  { id: "all", label: t("docs.filterAll") },
                  { id: "active", label: t("viz.partitionActive") },
                  { id: "staged", label: t("viz.partitionStaged") },
                  { id: "history", label: t("viz.partitionHistory") },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setPartitionFilter(opt.id)}
                  className={cn(
                    "cursor-pointer rounded-full px-2.5 py-0.5 font-medium transition-colors",
                    partitionFilter === opt.id
                      ? "bg-card text-fg shadow-2xs"
                      : "text-fg-muted hover:text-fg",
                  )}
                >
                  {opt.label}
                </button>
              ))}
            </div>

            {/* Modality Filter */}
            <div className="inline-flex rounded-full border border-hairline bg-sidebar/60 p-0.5 text-[11px]">
              {(
                [
                  { id: "all", label: t("docs.filterAll") },
                  { id: "text", label: t("viz.modalityText") },
                  { id: "visual_region", label: t("viz.modalityVisual") },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setModalityFilter(opt.id)}
                  className={cn(
                    "cursor-pointer rounded-full px-2.5 py-0.5 font-medium transition-colors",
                    modalityFilter === opt.id
                      ? "bg-card text-fg shadow-2xs"
                      : "text-fg-muted hover:text-fg",
                  )}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Research Rationale Banner */}
        <div className="flex items-start gap-2 rounded-lg border border-hairline bg-sidebar/50 px-3 py-2 text-[11.5px] text-fg-secondary">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-fg-muted" />
          <p className="leading-relaxed">
            {mode === "matrix" ? t("viz.matrixDesc") : t("viz.atlas3dDesc")}
            {data.truncated && (
              <span className="ml-1.5 font-mono text-[10.5px] text-fg-muted">
                ({t("viz.sampledNotice", { count: data.points.length })})
              </span>
            )}
          </p>
        </div>

        {mode === "matrix" ? (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-[1.35fr_1fr]">
            {/* Left: Bi-Temporal Lineage Swimlanes */}
            <div className="space-y-2.5 max-h-[540px] overflow-y-auto pr-1">
              {data.lineages.map((lineage) => {
                const isSelected = activeLineage?.lineage_id === lineage.lineage_id;
                return (
                  <div
                    key={lineage.lineage_id}
                    onClick={() => {
                      setSelectedLineageId(lineage.lineage_id);
                      setSelectedVersion(null);
                    }}
                    className={cn(
                      "rounded-xl border p-3.5 transition-colors cursor-pointer space-y-3",
                      isSelected
                        ? "border-fg/35 bg-elevated/70 ring-1 ring-fg/10"
                        : "border-hairline bg-canvas hover:bg-elevated/40",
                    )}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span className="truncate text-[13px] font-semibold text-fg">
                            {lineage.title}
                          </span>
                          <Badge className="font-mono text-[10px] uppercase">
                            {lineage.source_format}
                          </Badge>
                          {lineage.is_deleted && (
                            <Badge className="border-delta-expired/30 text-delta-expired text-[10px]">
                              {t("docs.archived")}
                            </Badge>
                          )}
                        </div>
                        <div className="mt-0.5 truncate font-mono text-[10.5px] text-fg-muted">
                          {lineage.external_id}
                        </div>
                      </div>
                      <div className="flex items-center gap-1">
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-7 px-2 text-[11px]"
                          onClick={(e) => {
                            e.stopPropagation();
                            onOpenReader({
                              collection,
                              lineageId: lineage.lineage_id,
                              version: lineage.current_version,
                              title: lineage.title,
                            });
                          }}
                        >
                          <BookOpen className="h-3 w-3" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-7 px-2 text-[11px]"
                          onClick={(e) => {
                            e.stopPropagation();
                            navigate(`/diff/${lineage.lineage_id}`);
                          }}
                        >
                          <FileDiff className="h-3 w-3" />
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-7 px-2 text-[11px]"
                          onClick={(e) => {
                            e.stopPropagation();
                            navigate(`/tree/${lineage.lineage_id}`);
                          }}
                        >
                          <GitBranch className="h-3 w-3" />
                        </Button>
                      </div>
                    </div>

                    {/* Version Evolution Timeline */}
                    <div className="flex items-stretch gap-2 overflow-x-auto pb-1">
                      {lineage.versions.map((ver, idx) => {
                        const verSelected = isSelected && selectedVersion === ver.version;
                        const totalDiff = Math.max(
                          1,
                          ver.reused + ver.shifted + ver.inserted + ver.expired,
                        );
                        return (
                          <div key={ver.version_id} className="flex items-center gap-1.5 shrink-0">
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                setSelectedLineageId(lineage.lineage_id);
                                setSelectedVersion(verSelected ? null : ver.version);
                              }}
                              className={cn(
                                "w-44 rounded-lg border p-2.5 text-left transition-colors cursor-pointer space-y-1.5",
                                verSelected
                                  ? "border-accent bg-accent/8 ring-1 ring-accent/25"
                                  : "border-hairline bg-card hover:border-hairline-strong",
                              )}
                            >
                              <div className="flex items-center justify-between gap-1">
                                <span className="font-mono text-xs font-semibold text-fg">
                                  v{ver.version}
                                </span>
                                <span className="font-mono text-[10px] text-delta-reused">
                                  {formatPercent(ver.reuse_ratio)}
                                </span>
                              </div>
                              <div className="font-mono text-[10px] text-fg-muted">
                                {ver.valid_from.slice(0, 10)}
                              </div>
                              {/* 4-state delta micro-bar */}
                              <div className="flex h-1.5 w-full overflow-hidden rounded-full bg-muted">
                                <div
                                  className="bg-delta-reused"
                                  style={{ width: `${(ver.reused / totalDiff) * 100}%` }}
                                />
                                <div
                                  className="bg-delta-shifted"
                                  style={{ width: `${(ver.shifted / totalDiff) * 100}%` }}
                                />
                                <div
                                  className="bg-delta-inserted"
                                  style={{ width: `${(ver.inserted / totalDiff) * 100}%` }}
                                />
                                <div
                                  className="bg-delta-expired"
                                  style={{ width: `${(ver.expired / totalDiff) * 100}%` }}
                                />
                              </div>
                              <div className="flex flex-wrap items-center gap-1 font-mono text-[9.5px]">
                                {ver.active_count > 0 && (
                                  <span className="rounded bg-delta-reused/12 px-1 py-0.5 text-delta-reused">
                                    A:{ver.active_count}
                                  </span>
                                )}
                                {ver.staged_count > 0 && (
                                  <span className="rounded bg-delta-inserted/15 px-1 py-0.5 text-delta-inserted">
                                    S:{ver.staged_count}
                                  </span>
                                )}
                                {ver.history_count > 0 && (
                                  <span className="rounded bg-delta-shifted/12 px-1 py-0.5 text-delta-shifted">
                                    H:{ver.history_count}
                                  </span>
                                )}
                                {ver.toc_node_count > 0 && (
                                  <span className="ml-auto text-fg-muted">
                                    TOC:{ver.toc_node_count}
                                  </span>
                                )}
                              </div>
                            </button>
                            {idx < lineage.versions.length - 1 && (
                              <ArrowRight className="h-3.5 w-3.5 shrink-0 text-fg-muted/60" />
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Right: TOC & Partition Chunk Inspector */}
            <div className="rounded-xl border border-hairline bg-sidebar/30 p-3.5 flex flex-col max-h-[540px]">
              <div className="flex items-center justify-between gap-2 border-b border-hairline pb-2.5">
                <div className="min-w-0">
                  <div className="truncate text-xs font-semibold text-fg">
                    {activeLineage?.title}
                  </div>
                  <div className="text-[11px] text-fg-muted">
                    {selectedVersion !== null
                      ? `v${selectedVersion} · ${t("viz.chunksCount", { count: inspectedChunks.length })}`
                      : t("viz.allVersionsChunks", { count: inspectedChunks.length })}
                  </div>
                </div>
                {selectedVersion !== null && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setSelectedVersion(null)}
                    className="h-6 px-2 text-[10.5px]"
                  >
                    {t("docs.filterAll")}
                  </Button>
                )}
              </div>

              <div className="mt-2.5 flex-1 space-y-2.5 overflow-y-auto pr-1">
                {groupedBySection.length === 0 ? (
                  <div className="py-10 text-center text-xs text-fg-muted">
                    {t("viz.noMatchingChunks")}
                  </div>
                ) : (
                  groupedBySection.map(([section, chunks]) => (
                    <div
                      key={section}
                      className="rounded-lg border border-hairline bg-card p-2.5 space-y-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate font-mono text-[11px] font-medium text-fg">
                          {section}
                        </span>
                        <Badge className="shrink-0 font-mono text-[10px]">
                          {chunks.length}
                        </Badge>
                      </div>
                      <div className="space-y-1.5">
                        {chunks.slice(0, 8).map((pt) => (
                          <div
                            key={pt.chunk_id}
                            className="rounded-md border border-hairline/70 bg-sidebar/40 px-2 py-1.5 space-y-1"
                          >
                            <div className="flex flex-wrap items-center gap-1.5 font-mono text-[10px]">
                              <span
                                className={cn(
                                  "h-1.5 w-1.5 rounded-full",
                                  pt.partition === "active"
                                    ? "bg-delta-reused"
                                    : pt.partition === "staged"
                                      ? "bg-delta-inserted"
                                      : "bg-delta-shifted",
                                )}
                              />
                              <span className="text-fg">v{pt.version}</span>
                              <span className="text-fg-muted">{pt.partition}</span>
                              <span className="inline-flex items-center gap-0.5 text-fg-muted">
                                {pt.modality === "visual_region" ? (
                                  <ImageIcon className="h-2.5 w-2.5 text-delta-inserted" />
                                ) : (
                                  <Type className="h-2.5 w-2.5" />
                                )}
                                {pt.modality === "visual_region"
                                  ? t("viz.modalityVisual")
                                  : t("viz.modalityText")}
                              </span>
                              {pt.page_num != null && (
                                <span className="ml-auto text-fg-muted">p.{pt.page_num}</span>
                              )}
                            </div>
                            {pt.text_preview && (
                              <p className="line-clamp-2 text-[11px] leading-snug text-fg-secondary">
                                {pt.text_preview}
                              </p>
                            )}
                          </div>
                        ))}
                        {chunks.length > 8 && (
                          <p className="text-right font-mono text-[10px] text-fg-muted">
                            +{chunks.length - 8} more
                          </p>
                        )}
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>
        ) : (
          <div className="space-y-3">
            <SpaceTimeAtlas3D
              data={data}
              points={filteredPoints}
              selectedPointId={selectedPoint?.chunk_id ?? null}
              onSelectPoint={setSelectedPoint}
            />

            {selectedPoint && (
              <div className="rounded-xl border border-hairline-strong bg-sidebar/50 p-3.5 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs font-semibold text-fg">
                      {selectedPoint.doc_title}
                    </span>
                    <Badge className="font-mono text-[10px]">v{selectedPoint.version}</Badge>
                    <Badge className="font-mono text-[10px]">{selectedPoint.partition}</Badge>
                    <Badge className="font-mono text-[10px]">{selectedPoint.modality}</Badge>
                    {selectedPoint.page_num != null && (
                      <span className="font-mono text-[11px] text-fg-muted">
                        p.{selectedPoint.page_num}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5">
                    <Button
                      variant="secondary"
                      size="sm"
                      className="h-7 px-2 text-[11px]"
                      onClick={() =>
                        onOpenReader({
                          collection,
                          lineageId: selectedPoint.lineage_id,
                          version: selectedPoint.version,
                          title: selectedPoint.doc_title,
                        })
                      }
                    >
                      <BookOpen className="h-3 w-3" />
                      {t("reader.open")}
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-7 px-2 text-[11px]"
                      onClick={() => navigate(`/tree/${selectedPoint.lineage_id}`)}
                    >
                      <GitBranch className="h-3 w-3" />
                      {t("docs.actionTree")}
                    </Button>
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-[10.5px] text-fg-muted">
                  <span>{selectedPoint.section_path || t("viz.unsectioned")}</span>
                  <span>valid_from: {formatDateTime(selectedPoint.valid_from)}</span>
                  <span>embed: {selectedPoint.embed_status}</span>
                </div>
                {selectedPoint.text_preview && (
                  <p className="text-xs leading-relaxed text-fg-secondary">
                    {selectedPoint.text_preview}
                  </p>
                )}
              </div>
            )}
          </div>
        )}
      </Card>
    </div>
  );
}
