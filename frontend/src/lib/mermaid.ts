type MermaidApi = typeof import("mermaid").default;

let mermaidPromise: Promise<MermaidApi> | null = null;
let renderQueue: Promise<unknown> = Promise.resolve();
let nextId = 0;
const RENDER_TIMEOUT_MS = 8000;

function loadMermaid(): Promise<MermaidApi> {
  mermaidPromise ??= import("mermaid")
    .then((mod) => mod.default)
    .catch((err: unknown) => {
      mermaidPromise = null;
      throw err;
    });
  return mermaidPromise;
}

/** Escape raw image tags inside Mermaid labels (adapted from deepseek-ai/chat-demo). */
function sanitizeMermaid(code: string): string {
  return code.replace(/<((?:img|image)\s+)/gi, "&lt;$1");
}

/** Remove any stray error DOM element Mermaid may leave behind on failed parses. */
function cleanupMermaidArtifacts(renderId: string): void {
  if (typeof document === "undefined") return;
  const stray = document.getElementById(`d${renderId}`) || document.getElementById(renderId);
  if (stray && stray.parentNode === document.body) {
    stray.remove();
  }
}

/**
 * Serialized Mermaid renderer modeled after deepseek-ai/chat-demo:
 * - Queues renders sequentially so concurrent diagrams never clobber global mermaid.initialize()
 * - Sets `suppressErrorRendering: true` so Mermaid NEVER injects red error SVGs into document.body
 * - Pre-validates with `mermaid.parse(..., { suppressErrors: true })` and returns `null` on error
 */
export function renderMermaidSafe(
  code: string,
  dark: boolean,
  isCancelled: () => boolean,
): Promise<string | null> {
  let expired = false;
  const cancelled = () => expired || isCancelled();
  const result = renderQueue.then(async (): Promise<string | null> => {
    const trimmed = code.trim();
    if (cancelled() || !trimmed) {
      return null;
    }

    const mermaid = await loadMermaid();
    if (cancelled()) {
      return null;
    }

    mermaid.initialize({
      startOnLoad: false,
      securityLevel: "strict",
      theme: dark ? "dark" : "neutral",
      fontFamily: "Inter, -apple-system, BlinkMacSystemFont, sans-serif",
      suppressErrorRendering: true,
    });

    const sanitized = sanitizeMermaid(trimmed);
    const valid = await mermaid.parse(sanitized, { suppressErrors: true });
    if (!valid || cancelled()) {
      return null;
    }

    const renderId = `deltarag-mmd-${nextId++}`;
    try {
      const { svg } = await mermaid.render(renderId, sanitized);
      if (cancelled() || !svg || svg.includes("Syntax error in text")) {
        return null;
      }
      return svg;
    } catch {
      return null;
    } finally {
      cleanupMermaidArtifacts(renderId);
    }
  }).catch(() => null);

  // Keep initialize/parse/render serialized. A slow diagram can time out in the
  // UI without letting another job reconfigure Mermaid while it is still running.
  renderQueue = result;
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      expired = true;
      resolve(null);
    }, RENDER_TIMEOUT_MS);
    void result.then((svg) => {
      clearTimeout(timer);
      resolve(svg);
    });
  });
}
