import { useEffect, useState } from "react";

/** Matches the v0.2.4 release celebration: three seconds from both bottom corners. */
export const CONFETTI_DURATION_MS = 3000;
export const CONFETTI_PER_CORNER = 36;

export const CONFETTI_COLORS = [
  "#f87171",
  "#fb923c",
  "#facc15",
  "#34d399",
  "#22d3ee",
  "#60a5fa",
  "#a78bfa",
] as const;

export interface ConfettiParticle {
  x: number;
  y: number;
  vx: number;
  vy: number;
  width: number;
  height: number;
  color: string;
  rotation: number;
  spin: number;
}

/**
 * Pieces launch inward and upward from the two viewport bottom corners.
 * Left origin has positive vx; right origin has negative vx; vy is always upward.
 */
export function spawnConfettiBurst(
  viewportWidth: number,
  viewportHeight: number,
  random: () => number = Math.random,
): ConfettiParticle[] {
  const particles: ConfettiParticle[] = [];
  const origins = [
    { x: 12, inward: 1 },
    { x: Math.max(12, viewportWidth - 12), inward: -1 },
  ] as const;
  for (const origin of origins) {
    for (let index = 0; index < CONFETTI_PER_CORNER; index += 1) {
      const speed = 3.2 + random() * 5.4;
      const spread = 0.18 + random() * 1.2;
      const colorIndex = Math.floor(random() * CONFETTI_COLORS.length) % CONFETTI_COLORS.length;
      particles.push({
        x: origin.x,
        y: Math.max(12, viewportHeight - 12),
        vx: origin.inward * Math.abs(Math.cos(spread)) * speed,
        vy: -Math.abs(Math.sin(spread)) * speed - random() * 1.6,
        width: 6 + random() * 7,
        height: 3 + random() * 4,
        color: CONFETTI_COLORS[colorIndex],
        rotation: random() * Math.PI * 2,
        spin: (random() - 0.5) * 0.28,
      });
    }
  }
  return particles;
}

export function stepConfetti(particles: ConfettiParticle[], dt: number): void {
  for (const particle of particles) {
    particle.vy += 0.11 * dt;
    particle.x += particle.vx * dt;
    particle.y += particle.vy * dt;
    particle.rotation += particle.spin * dt;
  }
}

interface ConfettiFrame {
  (time: number): void;
}

export interface ConfettiHost {
  reducedMotion: boolean;
  width: number;
  height: number;
  random?: () => number;
  requestFrame: (frame: ConfettiFrame) => number;
  cancelFrame: (id: number) => void;
  paint: (particles: ConfettiParticle[], opacity: number) => void;
  clear: () => void;
  now?: () => number;
}

/** Starts one burst. `stop` cancels the frame and clears the surface. Reduced motion never schedules a frame. */
export function playConfettiBurst(host: ConfettiHost): { started: boolean; stop: () => void } {
  if (host.reducedMotion) {
    host.clear();
    return { started: false, stop: () => host.clear() };
  }

  const particles = spawnConfettiBurst(host.width, host.height, host.random);
  const startedAt = host.now?.() ?? 0;
  let last = startedAt;
  let frameId = 0;
  let stopped = false;

  const frame: ConfettiFrame = (time) => {
    if (stopped) return;
    const elapsed = time - startedAt;
    if (elapsed >= CONFETTI_DURATION_MS) {
      stopped = true;
      host.clear();
      return;
    }
    const dt = Math.min(2.4, Math.max(0.4, (time - last) / 16.67));
    last = time;
    stepConfetti(particles, dt);
    host.paint(particles, 1 - elapsed / CONFETTI_DURATION_MS);
    frameId = host.requestFrame(frame);
  };

  frameId = host.requestFrame(frame);

  return {
    started: true,
    stop: () => {
      if (stopped) return;
      stopped = true;
      host.cancelFrame(frameId);
      host.clear();
    },
  };
}

function ConfettiCanvas() {
  const [node, setNode] = useState<HTMLCanvasElement | null>(null);

  useEffect(() => {
    if (!node) return;
    const context = node.getContext("2d");
    if (!context) return;

    let width = window.innerWidth;
    let height = window.innerHeight;

    const resize = () => {
      width = window.innerWidth;
      height = window.innerHeight;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      node.width = Math.max(1, Math.floor(width * dpr));
      node.height = Math.max(1, Math.floor(height * dpr));
      node.style.width = `${width}px`;
      node.style.height = `${height}px`;
      context.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();

    const burst = playConfettiBurst({
      reducedMotion: false,
      width,
      height,
      now: () => performance.now(),
      requestFrame: (callback) => window.requestAnimationFrame(callback),
      cancelFrame: (id) => window.cancelAnimationFrame(id),
      clear: () => context.clearRect(0, 0, width, height),
      paint: (particles, opacity) => {
        context.clearRect(0, 0, width, height);
        context.globalAlpha = Math.max(0, opacity);
        for (const particle of particles) {
          context.save();
          context.translate(particle.x, particle.y);
          context.rotate(particle.rotation);
          context.fillStyle = particle.color;
          context.fillRect(-particle.width / 2, -particle.height / 2, particle.width, particle.height);
          context.restore();
        }
        context.globalAlpha = 1;
      },
    });

    window.addEventListener("resize", resize);
    return () => {
      burst.stop();
      window.removeEventListener("resize", resize);
    };
  }, [node]);

  return (
    <canvas
      ref={setNode}
      aria-hidden="true"
      className="pointer-events-none fixed inset-0 z-[60]"
    />
  );
}

/** Viewport confetti. Renders nothing when the user prefers reduced motion. Unmounting stops the burst. */
export function ConfettiBurst() {
  const [reduced, setReduced] = useState(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  });

  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => setReduced(media.matches);
    sync();
    media.addEventListener("change", sync);
    return () => media.removeEventListener("change", sync);
  }, []);

  if (reduced) return null;
  return <ConfettiCanvas />;
}
