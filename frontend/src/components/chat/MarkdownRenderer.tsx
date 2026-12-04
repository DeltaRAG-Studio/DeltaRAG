import "katex/dist/katex.min.css";
import { Check, Code2, Copy, Eye } from "lucide-react";
import React, { useEffect, useId, useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import { useI18n } from "@/i18n";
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

function MermaidBlock({ code }: { code: string }) {
  const { t } = useI18n();
  const uid = useId().replace(/:/g, "");
  const [svg, setSvg] = useState<string>("");
  const [error, setError] = useState<string>("");
  const [showCode, setShowCode] = useState(false);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const renderDiagram = async () => {
      try {
        const mermaidMod = await import("mermaid");
        const mermaid = mermaidMod.default;
        const isDark = document.documentElement.classList.contains("dark");
        mermaid.initialize({
          startOnLoad: false,
          securityLevel: "strict",
          theme: isDark ? "dark" : "neutral",
          fontFamily: "Inter, system-ui, sans-serif",
        });
        const { svg: rendered } = await mermaid.render(`mmd_${uid}_${Date.now()}`, code.trim());
        if (!cancelled) {
          setSvg(rendered);
          setError("");
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Mermaid syntax pending");
        }
      }
    };

    const timer = setTimeout(renderDiagram, 180);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [code, uid]);

  const copyCode = () => {
    navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 1400);
  };

  return (
    <div className="my-3 overflow-hidden rounded-lg border border-hairline bg-canvas">
      <div className="flex items-center justify-between border-b border-hairline bg-sidebar px-3 py-1.5 text-[11px] text-fg-muted">
        <span className="font-mono font-medium">mermaid</span>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setShowCode((v) => !v)}
            className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 hover:bg-muted hover:text-fg cursor-pointer"
          >
            {showCode ? <Eye className="h-3 w-3" /> : <Code2 className="h-3 w-3" />}
            {showCode ? t("chat.diagramView") : t("chat.codeView")}
          </button>
          <button
            type="button"
            onClick={copyCode}
            className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 hover:bg-muted hover:text-fg cursor-pointer"
          >
            {copied ? (
              <Check className="h-3 w-3 text-delta-reused" />
            ) : (
              <Copy className="h-3 w-3" />
            )}
            {copied ? t("chat.copied") : t("chat.copyCode")}
          </button>
        </div>
      </div>

      {!showCode && svg && !error ? (
        <div
          className="flex justify-center overflow-x-auto p-4 [&_svg]:max-w-full"
          dangerouslySetInnerHTML={{ __html: svg }}
        />
      ) : (
        <pre className="overflow-x-auto p-3 font-mono text-xs leading-relaxed text-fg-secondary">
          <code>{code}</code>
        </pre>
      )}
    </div>
  );
}

function CodeBlock({
  className,
  children,
}: {
  className?: string;
  children?: React.ReactNode;
}) {
  const { t } = useI18n();
  const [copied, setCopied] = useState(false);

  const match = /language-([\w-]+)/.exec(className || "");
  const lang = match?.[1]?.toLowerCase() || "";
  const rawCode = useMemo(() => extractText(children).replace(/\n$/, ""), [children]);

  if (lang === "mermaid") {
    return <MermaidBlock code={rawCode} />;
  }

  const copyCode = () => {
    navigator.clipboard.writeText(rawCode);
    setCopied(true);
    setTimeout(() => setCopied(false), 1400);
  };

  return (
    <div className="my-3 overflow-hidden rounded-lg border border-hairline bg-canvas">
      <div className="flex items-center justify-between border-b border-hairline bg-sidebar px-3 py-1.5 text-[11px] text-fg-muted">
        <span className="font-mono">{lang || "code"}</span>
        <button
          type="button"
          onClick={copyCode}
          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 hover:bg-muted hover:text-fg cursor-pointer"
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
  className,
}: {
  content: string;
  className?: string;
}) {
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
                <CodeBlock className={child.props.className}>
                  {child.props.children}
                </CodeBlock>
              );
            }
            return <pre>{children}</pre>;
          },
          table({ children }) {
            return (
              <div className="my-3 overflow-x-auto rounded-md border border-hairline">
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
        {content}
      </ReactMarkdown>
    </div>
  );
});
