import { describe, expect, it, vi } from "vitest";
import {
  CONFETTI_COLORS,
  CONFETTI_DURATION_MS,
  CONFETTI_PER_CORNER,
  playConfettiBurst,
  spawnConfettiBurst,
  type ConfettiHost,
} from "./ConfettiBurst";

function sequenceRandom(values: number[]) {
  let index = 0;
  return () => {
    const value = values[index % values.length];
    index += 1;
    return value;
  };
}

function host(overrides: Partial<ConfettiHost> = {}) {
  const frames: Array<(time: number) => void> = [];
  const cancelled: number[] = [];
  let nextId = 1;
  const paint = vi.fn();
  const clear = vi.fn();
  const base: ConfettiHost = {
    reducedMotion: false,
    width: 1280,
    height: 800,
    random: () => 0.4,
    now: () => 1_000,
    requestFrame: (frame) => {
      frames.push(frame);
      return nextId++;
    },
    cancelFrame: (id) => {
      cancelled.push(id);
    },
    paint,
    clear,
  };
  return { frames, cancelled, paint, clear, api: { ...base, ...overrides } };
}

describe("confetti burst", () => {
  it("launches colorful pieces inward and upward from both bottom corners for three seconds", () => {
    expect(CONFETTI_DURATION_MS).toBe(3000);
    const random = sequenceRandom([0.05, 0.2, 0.35, 0.55, 0.7, 0.85, 0.95]);
    const particles = spawnConfettiBurst(1280, 800, random);
    expect(particles).toHaveLength(CONFETTI_PER_CORNER * 2);

    const left = particles.slice(0, CONFETTI_PER_CORNER);
    const right = particles.slice(CONFETTI_PER_CORNER);
    expect(left.every((piece) => piece.x === 12 && piece.vx > 0)).toBe(true);
    expect(right.every((piece) => piece.x === 1268 && piece.vx < 0)).toBe(true);
    expect(particles.every((piece) => piece.y === 788 && piece.vy < 0)).toBe(true);
    expect(new Set(particles.map((piece) => piece.color)).size).toBeGreaterThan(1);
    expect(particles.every((piece) => (CONFETTI_COLORS as readonly string[]).includes(piece.color))).toBe(true);
  });

  it("skips scheduling when reduced motion is requested", () => {
    const fixture = host({ reducedMotion: true });
    const run = playConfettiBurst(fixture.api);
    expect(run.started).toBe(false);
    expect(fixture.frames).toHaveLength(0);
    expect(fixture.paint).not.toHaveBeenCalled();
    expect(fixture.clear).toHaveBeenCalledTimes(1);
    run.stop();
    expect(fixture.cancelled).toHaveLength(0);
  });

  it("clears the burst on close and can start again the next time the dialog opens", () => {
    const first = host();
    const run = playConfettiBurst(first.api);
    expect(run.started).toBe(true);
    expect(first.frames).toHaveLength(1);

    run.stop();
    expect(first.cancelled).toEqual([1]);
    expect(first.clear).toHaveBeenCalledTimes(1);
    first.frames[0](1_000);
    expect(first.paint).not.toHaveBeenCalled();

    const second = host();
    const again = playConfettiBurst(second.api);
    expect(again.started).toBe(true);
    expect(second.frames).toHaveLength(1);
    second.frames[0](1_000);
    expect(second.paint).toHaveBeenCalledTimes(1);

    const pending = second.frames.at(-1);
    expect(pending).toBeTypeOf("function");
    pending?.(1_000 + CONFETTI_DURATION_MS);
    expect(second.clear).toHaveBeenCalled();
    expect(second.paint).toHaveBeenCalledTimes(1);
  });
});
