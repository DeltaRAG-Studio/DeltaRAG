import { Check, Code2, Copy, Eye, Loader2 } from "lucide-react";
import React, { useEffect, useRef, useState } from "react";
import { useI18n } from "@/i18n";
import { renderMermaidSafe } from "@/lib/mermaid";
import { cn, copyToClipboard } from "@/lib/utils";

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

export const MermaidBlock = React.memo(function MermaidBlock({
  code,
  isClosed,
}: {
  code: string;
  isClosed: boolean;
}) {
  const { t } = useI18n();
  const dark = useDocumentDark();
  const [state, setState] = useState<{
    status: "rendering" | "ready" | "error";
    svg: string;
  }>({ status: "rendering", svg: "" });
  const [showCode, setShowCode] = useState(false);
  const [copied, setCopied] = useState(false);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    };
  }, []);

  useEffect(() => {
    if (!isClosed) return;
    if (!code.trim()) {
      setState({ status: "error", svg: "" });
      return;
    }

    let cancelled = false;
    setState({ status: "rendering", svg: "" });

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

  const copyCode = async () => {
    const ok = await copyToClipboard(code);
    if (!ok) return;
    setCopied(true);
    if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
    copyTimerRef.current = window.setTimeout(() => setCopied(false), 1400);
  };

  if (!isClosed || state.status === "rendering") {
    return (
      <div className="my-3 overflow-hidden rounded-xl border border-hairline bg-card/80">
        <div className="flex items-center justify-between border-b border-hairline bg-sidebar/70 px-3 py-1.5 text-[11px] text-fg-muted">
          <span className="inline-flex items-center gap-1.5 font-mono font-medium">
            {isClosed && <Loader2 className="h-3 w-3 animate-spin" />}
            mermaid · {t(isClosed ? "chat.mermaidDrawing" : "chat.mermaidWaiting")}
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
        {state.status === "error" ? (
          <span role="status" className="text-delta-danger">{t("chat.mermaidFailed")}</span>
        ) : (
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
        )}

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

      {!showCode && state.status === "ready" ? (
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

