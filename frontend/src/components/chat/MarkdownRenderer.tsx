import "katex/dist/katex.min.css";
import { Check, Code2, Copy, Eye, Loader2 } from "lucide-react";
import React, { useEffect, useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import { useThrottleMarkdownRender } from "@/hooks/useThrottleMarkdownRender";
import { useI18n } from "@/i18n";
import { renderMermaidSafe } from "@/lib/mermaid";
import { cn } from "@/lib/utils";

function extractText(node: React.ReactNode): string {
  if (typeof node === "string") return node;
  if (typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(extractText).join("");
  if (React.isValidElement<{ children?: React.ReactNode }>(node)) {
    return extractText(node.props.children);
  }
  return "";
}

/**
 * Scan raw Markdown fences line-by-line to detect if the trailing ```mermaid block
 * is still open (unclosed) during streaming. Returns the body of an unclosed mermaid
 * block if present, or `null` when all mermaid fences are properly closed.
 */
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

/**
 * Streaming-safe Mermaid block:
 * 1. Does NOT invoke Mermaid until the fenced ```mermaid block is CLOSED (`isClosed === true`).
 * 2. Uses serialized queue + `suppressErrorRendering: true`.
 * 3. If rendering fails after closing, hides itself completely (returns `null`, zero error UI!).
 */
function MermaidBlock({ code, isClosed }: { code: string; isClosed: boolean }) {
  const { t } = useI18n();
  const dark = useDocumentDark();
  const [state, setState] = useState<{
    status: "waiting" | "rendering" | "ready" | "error";
    svg: string;
  }>({ status: isClosed ? "rendering" : "waiting", svg: "" });
  const [showCode, setShowCode] = useState(false);
  const [copied, setCopied] = useState(false);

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

  // User requirement: hide completely if rendering fails after block closure!
  if (isClosed && state.status === "error") {
    return null;
  }

  const copyCode = () => {
    navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 1400);
  };

  // While fence is still open (streaming), show a quiet drawing status without calling Mermaid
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
        {/* DeepSeek-style Diagram / Code segmented toggle */}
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
          onClick={copyCode}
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
}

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

  const match = /language-([\w-]+)/.exec(className || "");
  const lang = match?.[1]?.toLowerCase() || "";
  const rawCode = useMemo(() => extractText(children).replace(/\n$/, ""), [children]);

  if (lang === "mermaid") {
    const isClosed = unclosedMermaidBody === null || rawCode !== unclosedMermaidBody;
    return <MermaidBlock code={rawCode} isClosed={isClosed} />;
  }

  const copyCode = () => {
    navigator.clipboard.writeText(rawCode);
    setCopied(true);
    setTimeout(() => setCopied(false), 1400);
  };

  return (
    <div className="my-3 overflow-hidden rounded-xl border border-hairline bg-card">
      <div className="flex items-center justify-between border-b border-hairline bg-sidebar/70 px-3 py-1.5 text-[11px] text-fg-muted">
        <span className="font-mono">{lang || "code"}</span>
        <button
          type="button"
          onClick={copyCode}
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
}: {
  content: string;
  isStreaming?: boolean;
  className?: string;
}) {
  const renderedContent = useThrottleMarkdownRender(content, isStreaming);
  const unclosedMermaidBody = useMemo(
    () => (isStreaming ? findUnclosedMermaidBody(renderedContent) : null),
    [renderedContent, isStreaming],
  );

  return (
    <div className={cn("chat-markdown break-words", className)}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkMath]}
        rehypePlugins={[
          rehypeKatex,
          [rehypeHighlight, { detect: true, ignoreMissing: true }],
        ]}
        components={{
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
          a({ href, children }) {
            return (
              <a href={href} target="_blank" rel="noopener noreferrer">
                {children}
              </a>
            );
          },
        }}
      >
        {renderedContent}
      </ReactMarkdown>
    </div>
  );
});
