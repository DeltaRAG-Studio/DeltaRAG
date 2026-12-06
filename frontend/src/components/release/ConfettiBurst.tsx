import { useEffect, useRef } from "react";
import { createPortal } from "react-dom";

const COLORS = ["#ef4444", "#f59e0b", "#facc15", "#22c55e", "#3b82f6", "#8b5cf6", "#ec4899", "#fb7185"];
const BURST_DURATION_MS = 3000;
const EMIT_DURATION_MS = 1400;
const FADE_DURATION_MS = 450;

interface Particle {
  x: number;
  y: number;
  vx: number;
  vy: number;
  w: number;
  h: number;
  color: string;
  rot: number;
  spin: number;
  life: number;
}

function shoot(particles: Particle[], originX: number, originY: number, direction: 1 | -1) {
  for (let i = 0; i < 4; i += 1) {
    const rise = (32 + Math.random() * 22) * (Math.PI / 180);
    const speed = 14 + Math.random() * 8;
    particles.push({
      x: originX,
      y: originY,
      vx: direction * Math.cos(rise) * speed,
      vy: -Math.sin(rise) * speed,
      w: 8 + Math.random() * 7,
      h: 4 + Math.random() * 3,
      color: COLORS[Math.floor(Math.random() * COLORS.length)] ?? COLORS[0],
      rot: Math.random() * Math.PI,
      spin: (Math.random() - 0.5) * 0.28,
      life: 1,
    });
  }
}

export function ConfettiBurst({ active }: { active: boolean }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    if (!active) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;

    const particles: Particle[] = [];
    let frame = 0;
    let width = 0;
    let height = 0;
    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      width = rect.width;
      height = rect.height;
      const scale = window.devicePixelRatio || 1;
      canvas.width = Math.round(width * scale);
      canvas.height = Math.round(height * scale);
      ctx.setTransform(scale, 0, 0, scale, 0, 0);
    };
    resize();
    window.addEventListener("resize", resize);
    const started = performance.now();

    const tick = (now: number) => {
      const elapsed = now - started;
      ctx.clearRect(0, 0, width, height);
      if (elapsed >= BURST_DURATION_MS) return;

      if (elapsed < EMIT_DURATION_MS) {
        const inset = 8;
        shoot(particles, inset, height - inset, 1);
        shoot(particles, width - inset, height - inset, -1);
      }
      const opacity = Math.min(1, (BURST_DURATION_MS - elapsed) / FADE_DURATION_MS);
      for (const particle of particles) {
        particle.vy += 0.11;
        particle.vx *= 0.994;
        particle.x += particle.vx;
        particle.y += particle.vy;
        particle.rot += particle.spin;
        particle.life -= 0.006;
        ctx.save();
        ctx.translate(particle.x, particle.y);
        ctx.rotate(particle.rot);
        ctx.globalAlpha = Math.max(0, particle.life) * opacity;
        ctx.fillStyle = particle.color;
        ctx.fillRect(-particle.w / 2, -particle.h / 2, particle.w, particle.h);
        ctx.restore();
      }
      for (let index = particles.length - 1; index >= 0; index -= 1) {
        const particle = particles[index];
        if (!particle || particle.life <= 0 || particle.y > height + 30) particles.splice(index, 1);
      }
      frame = window.requestAnimationFrame(tick);
    };
    frame = window.requestAnimationFrame(tick);
    return () => {
      window.cancelAnimationFrame(frame);
      window.removeEventListener("resize", resize);
    };
  }, [active]);

  if (!active) return null;
  return createPortal(
    <canvas ref={canvasRef} aria-hidden className="pointer-events-none fixed inset-0 z-[80] h-full w-full" />,
    document.body,
  );
}
