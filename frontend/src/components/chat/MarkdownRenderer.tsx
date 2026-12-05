import * as DialogPrimitive from "@radix-ui/react-dialog";
import "katex/dist/katex.min.css";
import { Check, Code2, Copy, Eye, FileText, Loader2, Maximize2, X } from "lucide-react";
import React, { useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown, { defaultUrlTransform, type Components } from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import { useThrottleMarkdownRender } from "@/hooks/useThrottleMarkdownRender";
import { useI18n } from "@/i18n";
import { renderMermaidSafe } from "@/lib/mermaid";
import { cn, copyToClipboard } from "@/lib/utils";

type RemarkPlugins = React.ComponentProps<typeof ReactMarkdown>["remarkPlugins"];
type RehypePlugins = React.ComponentProps<typeof ReactMarkdown>["rehypePlugins"];

const REMARK_PLUGINS: RemarkPlugins = [remarkGfm, remarkMath];
const REHYPE_PLUGINS: RehypePlugins = [
  rehypeKatex,
  [rehypeHighlight, { detect: false, plainText: ["mermaid"] }],
];

export interface KbDocumentCitation {
  collection?: string;
  lineageId: string;
  version?: number;
  sectionPath?: string;
  label?: string;
}

/**
 * Parse Markdown citation links pointing to a DeltaRAG knowledge base document:
 * - `/kb/doc/<collection>/<lineageId>?v=<version>&section=<section>`
 * - `kb://doc/<collection>/<lineageId>?v=<version>&section=<section>`
 * - `doc://<lineageId>?collection=<col>&v=<version>&section=<section>`
 */
export function parseKbCitationHref(
  href: string | undefined,
  label?: string,
): KbDocumentCitation | null {
  if (!href) return null;
  const trimmed = href.trim();

  try {
    if (trimmed.startsWith("/kb/doc/")) {
      const url = new URL(trimmed, "https://deltarag.local");
      const parts = url.pathname.replace(/^\/kb\/doc\//, "").split("/").filter(Boolean);
      if (parts.length >= 2) {
        const vRaw = url.searchParams.get("v");
        return {
          collection: decodeURIComponent(parts[0]),
          lineageId: decodeURIComponent(parts[1]),
          version: vRaw ? Number(vRaw) || undefined : undefined,
          sectionPath: url.searchParams.get("section") || undefined,
          label,
        };
      }
      if (parts.length === 1) {
        const vRaw = url.searchParams.get("v");
        return {
          lineageId: decodeURIComponent(parts[0]),
          version: vRaw ? Number(vRaw) || undefined : undefined,
          sectionPath: url.searchParams.get("section") || undefined,
          label,
        };
      }
    }

    if (trimmed.startsWith("kb://doc/")) {
      const normalized = trimmed.replace(/^kb:\/\/doc\//, "/kb/doc/");
      return parseKbCitationHref(normalized, label);
    }

    if (trimmed.startsWith("doc://")) {
      const url = new URL(trimmed.replace(/^doc:\/\//, "https://deltarag.local/"));
      const lineageId = decodeURIComponent(url.pathname.replace(/^\//, ""));
      if (lineageId) {
        const vRaw = url.searchParams.get("v");
        return {
          collection: url.searchParams.get("collection") || undefined,
          lineageId,
          version: vRaw ? Number(vRaw) || undefined : undefined,
          sectionPath: url.searchParams.get("section") || undefined,
          label,
        };
      }
    }
  } catch {
    return null;
  }

  return null;
}

function normalizeMediaSrc(src: string | undefined): string | null {
  if (!src) return null;
  const trimmed = src.trim();
  if (!trimmed) return null;
  if (trimmed.startsWith("blobs/")) return `/${trimmed}`;
  if (trimmed.startsWith("./blobs/")) return `/${trimmed.slice(2)}`;
  return trimmed;
}

const IMAGE_EXT_RE = /\.(png|jpe?g|webp|gif|svg|bmp|avif)(\?.*)?$/i;

/**
 * Unwrap LLM-emitted backtick-wrapped media/doc citations outside fenced code blocks
 * (e.g. `` `![Figure 2](blobs/...)` `` or `` `[Doc · v2](/kb/doc/...)` ``) and normalize
 * relative `blobs/...` paths to `/blobs/...` so ReactMarkdown renders them natively.
 */
function preprocessMarkdownCitations(markdown: string): string {
  if (!markdown) return markdown;
  const segments = markdown.split(/(^```[\s\S]*?^```|^~~~[\s\S]*?^~~~)/gm);
  return segments
    .map((seg, idx) => {
      if (idx % 2 === 1) return seg; // keep fenced code blocks intact
      // 1. Unwrap inline-code wrapped Markdown images pointing to KB blobs or image URLs
      let out = seg.replace(
        /`(!\[[^\]]*\]\((?:\.?\/?blobs\/[^)\s]+|https?:\/\/[^)\s]+\.(?:png|jpe?g|webp|gif|svg|avif)(?:\?[^)\s]*)?)\))`/gi,
        "$1",
      );
      // 2. Unwrap inline-code wrapped KB document citation links
      out = out.replace(
        /`(\[[^\]]+\]\((?:\/kb\/doc\/|kb:\/\/doc\/|doc:\/\/)[^)\s]+\))`/gi,
        "$1",
      );
      // 3. Ensure relative blobs/... image/link paths have a leading slash
      out = out.replace(/(!?\[[^\]]*\]\()(?:\.\/)?(blobs\/[^)\s]+\))/g, "$1/$2");
      return out;
    })
    .join("");
}

function customUrlTransform(url: string): string {
  const trimmed = url.trim();
  if (trimmed.startsWith("kb://") || trimmed.startsWith("doc://")) {
    return trimmed;
  }
  return defaultUrlTransform(url);
}

function extractText(node: React.ReactNode): string {
  if (typeof node === "string") return node;
  if (typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(extractText).join("");
  if (React.isValidElement<{ children?: React.ReactNode }>(node)) {
    return extractText(node.props.children);
  }
  return "";
}

function findUnclosedMermaidBody(markdown: string): string | null {
  const lines = markdown.split(/\r?\n/);
  let openChar: "`" | "~" | null = null;
  let openLen = 0;
  let openLang = "";
  let bodyLines: string[] = [];

  for (const line of lines) {
    if (openChar === null) {
      const m = /^[ \t]{0,3}(`{3,}|~{3,})[ \t]*([^\s`~]*)/.exec(line);
      if (m) {
        openChar = m[1][0] as "`" | "~";
        openLen = m[1].length;
        openLang = (m[2] || "").toLowerCase();
        bodyLines = [];
      }
    } else {
      const closeRe = new RegExp(`^[ \\t]{0,3}${openChar}{${openLen},}[ \\t]*$`);
      if (closeRe.test(line)) {
        openChar = null;
        openLen = 0;
        openLang = "";
        bodyLines = [];
      } else {
        bodyLines.push(line);
      }
    }
  }

  if (openChar !== null && openLang === "mermaid") {
    return bodyLines.join("\n").replace(/\n$/, "");
  }
  return null;
}

function useDocumentDark(): boolean {
  const [dark, setDark] = useState(() =>
    typeof document !== "undefined"
      ? document.documentElement.classList.contains("dark")
      : false,
  );

  useEffect(() => {
    const el = document.documentElement;
    const sync = () => setDark(el.classList.contains("dark"));
    sync();
    const obs = new MutationObserver(sync);
    obs.observe(el, { attributes: true, attributeFilter: ["class"] });
    return () => obs.disconnect();
  }, []);

  return dark;
}

function MarkdownImage({ src, alt }: { src?: string; alt?: string }) {
  const [zoomed, setZoomed] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const resolved = normalizeMediaSrc(src);
  if (!resolved) return null;

  if (loadFailed) {
    return (
      <figure className="my-3 inline-flex max-w-full flex-col gap-1 rounded-xl border border-hairline bg-sidebar/70 px-3 py-2 text-xs text-fg-muted">
        <span className="font-medium text-fg-secondary">{alt || "Media"}</span>
        <span className="font-mono text-[10.5px] opacity-80 break-all">{resolved}</span>
      </figure>
    );
  }

  return (
    <>
      <figure className="my-3 inline-block max-w-full overflow-hidden rounded-xl border border-hairline bg-card">
        <div className="group relative bg-canvas/70">
          <img
            src={resolved}
            alt={alt || "Media"}
            loading="lazy"
            onClick={() => setZoomed(true)}
            onError={() => setLoadFailed(true)}
            className="max-h-72 max-w-full cursor-zoom-in object-contain"
          />
          <button
            type="button"
            aria-label="Zoom image"
            onClick={() => setZoomed(true)}
            className="absolute right-2 top-2 rounded-md border border-hairline bg-elevated/90 p-1.5 text-fg-secondary opacity-90 sm:opacity-0 shadow-sm transition-opacity sm:group-hover:opacity-100 hover:text-fg cursor-pointer"
          >
            <Maximize2 className="h-3.5 w-3.5" />
          </button>
        </div>
        {alt && (
          <figcaption className="border-t border-hairline bg-sidebar/60 px-3 py-1.5 text-[11px] text-fg-muted">
            {alt}
          </figcaption>
        )}
      </figure>

      <DialogPrimitive.Root open={zoomed} onOpenChange={setZoomed}>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className="dialog-overlay-anim fixed inset-0 z-50 bg-black/80 backdrop-blur-xs" />
          <DialogPrimitive.Content className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-8 focus:outline-none pointer-events-none">
            <DialogPrimitive.Title className="sr-only">{alt || "Image Preview"}</DialogPrimitive.Title>
            <DialogPrimitive.Close
              aria-label="Close"
              className="pointer-events-auto absolute right-3 top-3 sm:right-5 sm:top-5 rounded-full bg-white/15 p-2.5 sm:p-2 text-white hover:bg-white/25 transition-colors cursor-pointer"
            >
              <X className="h-5 w-5" />
            </DialogPrimitive.Close>
            <img
              src={resolved}
              alt={alt || "Full view"}
              className="pointer-events-auto max-h-[88dvh] max-w-[94vw] sm:max-w-[90vw] rounded-lg border border-white/15 object-contain shadow-2xl"
            />
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
    </>
  );
}

const MermaidBlock = React.memo(function MermaidBlock({
  code,
  isClosed,
}: {
  code: string;
  isClosed: boolean;
}) {
  const { t } = useI18n();
  const dark = useDocumentDark();
  const [state, setState] = useState<{
    status: "waiting" | "rendering" | "ready" | "error";
    svg: string;
  }>({ status: isClosed ? "rendering" : "waiting", svg: "" });
  const [showCode, setShowCode] = useState(false);
  const [copied, setCopied] = useState(false);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    };
  }, []);

  useEffect(() => {
    if (!isClosed) {
      setState({ status: "waiting", svg: "" });
      return;
    }
    if (!code.trim()) {
      setState({ status: "error", svg: "" });
      return;
    }

    let cancelled = false;
    setState((prev) => (prev.svg ? prev : { status: "rendering", svg: "" }));

    renderMermaidSafe(code, dark, () => cancelled).then((svg) => {
      if (cancelled) return;
      if (svg) {
        setState({ status: "ready", svg });
      } else {
        setState({ status: "error", svg: "" });
      }
    });

    return () => {
      cancelled = true;
    };
  }, [code, dark, isClosed]);

  if (isClosed && state.status === "error") {
    return null;
  }

  const copyCode = async () => {
    const ok = await copyToClipboard(code);
    if (!ok) return;
    setCopied(true);
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    copyTimerRef.current = window.setTimeout(() => setCopied(false), 1400);
  };

  if (!isClosed || state.status === "waiting" || (state.status === "rendering" && !state.svg)) {
    return (
      <div className="my-3 overflow-hidden rounded-xl border border-hairline bg-card/80">
        <div className="flex items-center justify-between border-b border-hairline bg-sidebar/70 px-3 py-1.5 text-[11px] text-fg-muted">
          <span className="inline-flex items-center gap-1.5 font-mono font-medium">
            <Loader2 className="h-3 w-3 animate-spin" />
            mermaid · {t("chat.mermaidDrawing")}
          </span>
        </div>
        <pre className="max-h-40 overflow-x-auto p-3 font-mono text-[11.5px] leading-relaxed text-fg-muted">
          <code>{code}</code>
        </pre>
      </div>
    );
  }

  return (
    <div className="my-3 overflow-hidden rounded-xl border border-hairline bg-card">
      <div className="flex items-center justify-between border-b border-hairline bg-sidebar/70 px-2.5 py-1.5 text-[11px] text-fg-muted">
        <div className="inline-flex items-center rounded-lg bg-muted/70 p-0.5">
          <button
            type="button"
            onClick={() => setShowCode(false)}
            className={cn(
              "inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-medium transition-colors cursor-pointer",
              !showCode
                ? "bg-card text-fg shadow-2xs"
                : "text-fg-muted hover:text-fg",
            )}
          >
            <Eye className="h-3 w-3" />
            {t("chat.diagramView")}
          </button>
          <button
            type="button"
            onClick={() => setShowCode(true)}
            className={cn(
              "inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] font-medium transition-colors cursor-pointer",
              showCode
                ? "bg-card text-fg shadow-2xs"
                : "text-fg-muted hover:text-fg",
            )}
          >
            <Code2 className="h-3 w-3" />
            {t("chat.codeView")}
          </button>
        </div>

        <button
          type="button"
          onClick={() => void copyCode()}
          className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 hover:bg-muted hover:text-fg transition-colors cursor-pointer"
        >
          {copied ? (
            <Check className="h-3 w-3 text-delta-reused" />
          ) : (
            <Copy className="h-3 w-3" />
          )}
          {copied ? t("chat.copied") : t("chat.copyCode")}
        </button>
      </div>

      {!showCode ? (
        <div
          className="flex justify-center overflow-x-auto p-4 [&_svg]:max-w-full"
          dangerouslySetInnerHTML={{ __html: state.svg }}
        />
      ) : (
        <pre className="overflow-x-auto p-3.5 font-mono text-xs leading-relaxed text-fg-secondary">
          <code>{code}</code>
        </pre>
      )}
    </div>
  );
});

function CodeBlock({
  className,
  children,
  unclosedMermaidBody,
}: {
  className?: string;
  children?: React.ReactNode;
  unclosedMermaidBody: string | null;
}) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    };
  }, []);

  const match = /language-([\w-]+)/.exec(className || "");
  const lang = match?.[1]?.toLowerCase() || "";
  const rawCode = useMemo(() => extractText(children).replace(/\n$/, ""), [children]);

  if (lang === "mermaid") {
    const isClosed = unclosedMermaidBody === null || rawCode !== unclosedMermaidBody;
    return <MermaidBlock code={rawCode} isClosed={isClosed} />;
  }

  const copyCode = async () => {
    const ok = await copyToClipboard(rawCode);
    if (!ok) return;
    setCopied(true);
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    copyTimerRef.current = window.setTimeout(() => setCopied(false), 1400);
  };

  return (
    <div className="my-3 overflow-hidden rounded-xl border border-hairline bg-card">
      <div className="flex items-center justify-between border-b border-hairline bg-sidebar/70 px-3 py-1.5 text-[11px] text-fg-muted">
        <span className="font-mono">{lang || "code"}</span>
        <button
          type="button"
          onClick={() => void copyCode()}
          className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 hover:bg-muted hover:text-fg transition-colors cursor-pointer"
        >
          {copied ? (
            <Check className="h-3 w-3 text-delta-reused" />
          ) : (
            <Copy className="h-3 w-3" />
          )}
          {copied ? t("chat.copied") : t("chat.copyCode")}
        </button>
      </div>
      <pre className="overflow-x-auto p-3.5 font-mono text-[12px] leading-relaxed">
        <code className={cn("hljs", className)}>{children}</code>
      </pre>
    </div>
  );
}

export const MarkdownRenderer = React.memo(function MarkdownRenderer({
  content,
  isStreaming = false,
  className,
  onOpenCitation,
}: {
  content: string;
  isStreaming?: boolean;
  className?: string;
  onOpenCitation?: (citation: KbDocumentCitation) => void;
}) {
  const { t } = useI18n();
  const renderedContent = useThrottleMarkdownRender(content, isStreaming);
  const processedContent = useMemo(
    () => preprocessMarkdownCitations(renderedContent),
    [renderedContent],
  );
  const unclosedMermaidBody = useMemo(
    () => (isStreaming ? findUnclosedMermaidBody(processedContent) : null),
    [processedContent, isStreaming],
  );

  const components = useMemo<Components>(
    () => ({
      pre({ children }) {
        const child = React.Children.toArray(children)[0];
        if (React.isValidElement<{ className?: string; children?: React.ReactNode }>(child)) {
          return (
            <CodeBlock
              className={child.props.className}
              unclosedMermaidBody={unclosedMermaidBody}
            >
              {child.props.children}
            </CodeBlock>
          );
        }
        return <pre>{children}</pre>;
      },
      table({ children }) {
        return (
          <div className="my-3 overflow-x-auto rounded-xl border border-hairline">
            <table className="m-0 border-0">{children}</table>
          </div>
        );
      },
      img({ src, alt }) {
        return <MarkdownImage src={src} alt={alt} />;
      },
      a({ href, children }) {
        const label = extractText(children);
        const kbCitation = parseKbCitationHref(href, label);
        if (kbCitation) {
          return (
            <button
              type="button"
              title={t("reader.previewCitation")}
              onClick={() => onOpenCitation?.(kbCitation)}
              className="mx-0.5 inline-flex items-center gap-1 rounded-md border border-delta-shifted/30 bg-delta-shifted/10 px-1.5 py-0.5 align-baseline text-[11.5px] font-medium text-delta-shifted hover:bg-delta-shifted/18 transition-colors cursor-pointer"
            >
              <FileText className="h-3 w-3 shrink-0" />
              <span>{children}</span>
            </button>
          );
        }

        // Inline image/audio/video player for direct KB media links
        const normalizedHref = normalizeMediaSrc(href);
        if (
          normalizedHref &&
          normalizedHref.startsWith("/blobs/") &&
          IMAGE_EXT_RE.test(normalizedHref)
        ) {
          return <MarkdownImage src={normalizedHref} alt={label} />;
        }
        if (normalizedHref && /\.(mp4|webm|ogg)(\?.*)?$/i.test(normalizedHref)) {
          return (
            <video
              controls
              src={normalizedHref}
              className="my-2 max-h-72 w-full rounded-xl border border-hairline bg-canvas"
            />
          );
        }
        if (normalizedHref && /\.(mp3|wav|m4a|flac)(\?.*)?$/i.test(normalizedHref)) {
          return <audio controls src={normalizedHref} className="my-2 w-full" />;
        }

        return (
          <a href={normalizedHref || href} target="_blank" rel="noopener noreferrer">
            {children}
          </a>
        );
      },
    }),
    [unclosedMermaidBody, onOpenCitation, t],
  );

  return (
    <div className={cn("chat-markdown min-w-0 max-w-full break-words", className)}>
      <ReactMarkdown
        remarkPlugins={REMARK_PLUGINS}
        rehypePlugins={REHYPE_PLUGINS}
        urlTransform={customUrlTransform}
        components={components}
      >
        {processedContent}
      </ReactMarkdown>
    </div>
  );
});
