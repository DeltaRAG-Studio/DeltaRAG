import { afterEach, expect, test, vi } from "vitest";
import { renderMermaidSafe } from "./mermaid";

const mermaid = vi.hoisted(() => ({
  initialize: vi.fn(),
  parse: vi.fn(),
  render: vi.fn(),
}));

vi.mock("mermaid", () => ({ default: mermaid }));

afterEach(() => {
  vi.resetAllMocks();
  vi.useRealTimers();
});

const diagram = "graph TD\nA --> B";
const isCancelled = () => false;

test("a rejected parse falls back and leaves later diagrams renderable", async () => {
  mermaid.parse.mockRejectedValueOnce(new Error("diagram module unavailable")).mockResolvedValue(true);
  mermaid.render.mockResolvedValue({ svg: "<svg></svg>" });

  await expect(renderMermaidSafe(diagram, false, isCancelled)).resolves.toBeNull();
  await expect(renderMermaidSafe(diagram, false, isCancelled)).resolves.toBe("<svg></svg>");
});

test("a stalled render falls back while Mermaid remains serialized", async () => {
  vi.useFakeTimers();
  let finish: ((result: { svg: string }) => void) | undefined;
  mermaid.parse.mockResolvedValue(true);
  mermaid.render.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
  mermaid.render.mockResolvedValue({ svg: "<svg></svg>" });

  const stalled = renderMermaidSafe(diagram, false, isCancelled);
  await vi.advanceTimersByTimeAsync(8000);
  await expect(stalled).resolves.toBeNull();

  const queued = renderMermaidSafe(diagram, true, isCancelled);
  await vi.advanceTimersByTimeAsync(0);
  expect(mermaid.initialize).toHaveBeenCalledTimes(1);
  finish?.({ svg: "<svg></svg>" });
  await expect(queued).resolves.toBe("<svg></svg>");
});
